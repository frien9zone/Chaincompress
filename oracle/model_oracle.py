"""Run the frozen LR3 model and register verified compression results on local Anvil."""

import json
import math
import os
import time
from io import BytesIO

from eth_account import Account
from PIL import Image
from requests.exceptions import ConnectionError, HTTPError, RequestException, Timeout
from web3 import Web3

from ml.predict import compress_patch, load_model
from ml.prepare_data import PATCH_SIZE

from .common import MAX_FILE_BYTES, ROOT, DemoError, digest, json_text, require
from .demo_chain import UnconfirmedTransaction
from .demo_scenario import event
from .images import CODECS, SSIM_SCALE, model_input_hash
from .ipfs import KuboUnavailable, check_uploaded_bytes
from .oracle_stub import read_file


VERSION = "lr3-hgb-v1"
ARTIFACT_SHA256 = "8c5224baf513c26b217aa5cb6645fd631eb7af8a38b0fbc479e1a24b82a75e29"
MODEL_ID = digest(VERSION.encode("ascii"))
ARTIFACT_PATH = ROOT / "ml/artifacts" / f"{VERSION}.joblib"
ORACLE_KEY_ENV = "CHAINCOMPRESS_ORACLE_PRIVATE_KEY"
METHODS = {"hgb": None, "jpeg85": ("JPEG", 85)}


class QualityRejected(DemoError):
    def __init__(self, min_ssim, attempts):
        self.attempts = attempts
        super().__init__(f"SSIM {min_ssim / SSIM_SCALE:.4f} was not reached after {attempts} encodings")


def load_hgb(path=ARTIFACT_PATH):
    try:
        bundle = load_model(path, ARTIFACT_SHA256)
    except (OSError, ValueError) as exc:
        raise DemoError(f"Unable to load the pinned HGB artifact: {exc}") from None
    require(bundle["version"] == VERSION, "Unexpected HGB version")
    return bundle


def register_hgb(chain):
    require(chain.network == "anvil", "Model registration requires local Anvil")
    bundle = load_hgb()
    audit = chain.contract("ModelAudit")
    artifact_hash = bytes.fromhex(ARTIFACT_SHA256)
    receipt = chain.transact(audit.functions.registerModel(MODEL_ID, artifact_hash), chain.config["accounts"]["admin"],
                             label=f"registerModel.{VERSION}")
    registration = event(receipt, audit.events.ModelRegistered, {"modelId": MODEL_ID, "artifactHash": artifact_hash})
    observed_hash, active = chain.call(audit.functions.getModel(MODEL_ID))
    require(observed_hash == artifact_hash and active, "ModelAudit does not contain the active HGB artifact")
    return bundle, {"version": VERSION, "modelId": MODEL_ID, "artifactSha256": observed_hash,
                    "active": active, "event": registration, "receipt": receipt}


def use_test_signer(chain):
    require(chain.network == "anvil", "The oracle supports local Anvil only")
    chain.check_network()
    try:
        signer = Account.from_key(os.environ.get(ORACLE_KEY_ENV, ""))
    except (TypeError, ValueError):
        raise DemoError(f"Set {ORACLE_KEY_ENV} to the local Anvil oracle key") from None
    require(signer.address == chain.config["accounts"]["oracle"] and signer.address in chain.web3.eth.accounts,
            "The environment key does not match the deployed Anvil oracle role")
    chain.anvil_signer = signer


def request_id_for(owner, original_hash, min_ssim, method):
    return digest(b"ChainCompress/lr3-request/v1\0" + bytes.fromhex(owner[2:]) + original_hash
                  + MODEL_ID + min_ssim.to_bytes(2, "big") + method.encode("ascii"))


def prepare_request(bundle, original, owner, min_ssim, method):
    require(0 < len(original) <= MAX_FILE_BYTES, "Input image exceeds the allowed size or is empty")
    original_hash = digest(original)
    file_id = request_id_for(owner, original_hash, min_ssim, method)
    threshold = min_ssim / SSIM_SCALE
    try:
        with Image.open(BytesIO(original)) as image:
            require(image.size == (PATCH_SIZE, PATCH_SIZE), "Input image must be exactly 192×192 pixels")
            require(getattr(image, "n_frames", 1) == 1, "Input must contain a single image")
            result = compress_patch(bundle, image, threshold, fixed_config=METHODS[method])
    except (OSError, ValueError, Image.DecompressionBombError):
        raise DemoError("Could not decode, compress or measure the input image") from None
    if result.content is None or result.actual_ssim < threshold:
        raise QualityRejected(min_ssim, result.attempts)

    codec, quality = result.config
    codec_id = CODECS["WebP" if codec == "WEBP" else codec]
    metadata = {
        "requestId": Web3.to_hex(file_id), "owner": owner, "originalHash": Web3.to_hex(original_hash),
        "compressedHash": Web3.to_hex(digest(result.content)), "sizeBytes": len(result.content),
        "codec": codec_id, "quality": quality, "modelId": Web3.to_hex(MODEL_ID), "minSsim": min_ssim,
        "actualSsim": math.floor(result.actual_ssim * SSIM_SCALE),
        "predictedSsim": max(0, math.floor(result.predicted_ssim * SSIM_SCALE)),
        "predictedSizeBytes": round(result.predicted_size_bytes),
        "modelInputHash": Web3.to_hex(model_input_hash(result.features, codec_id, quality)),
    }
    return result.content, {"status": "prepared", "method": method, "record": metadata, "features": result.features,
                            "encodings": result.attempts, "measuredSsim": result.actual_ssim,
                            "predictedSsim": float(result.predicted_ssim),
                            "predictedSizeBytes": float(result.predicted_size_bytes)}


def retry_network(operation):
    for attempt in range(3):
        try:
            return operation()
        except (DemoError, RequestException) as exc:
            cause = exc
            while cause.__cause__ is not None and not isinstance(cause, (RequestException, KuboUnavailable)):
                cause = cause.__cause__
            temporary = isinstance(cause, (KuboUnavailable, ConnectionError, Timeout, UnconfirmedTransaction))
            if isinstance(cause, HTTPError) and cause.response is not None:
                temporary = cause.response.status_code in (429, 502, 503, 504)
            if not temporary or attempt == 2:
                raise DemoError(str(exc)) from None
            time.sleep(0.25 * (attempt + 1))


def _register_saved(chain, kubo, entry, cached):
    chain.check_network()
    audit = chain.contract("ModelAudit")
    registry = chain.contract("FileRegistry")
    expected = entry["record"]
    file_id = Web3.to_bytes(hexstr=expected["requestId"])
    label = f"registerFile.{file_id.hex()}"
    current = read_file(registry, file_id, missing_ok=True)
    was_registered = entry["status"] == "registered"
    if current is None:
        require(not was_registered, "Confirmed request disappeared from this chain")
        observed_hash, active = chain.call(audit.functions.getModel(MODEL_ID))
        require(observed_hash.hex() == ARTIFACT_SHA256 and active, "HGB is not the active pinned model")
        require(chain.call(registry.functions.oracle()) == chain.config["accounts"]["oracle"],
                "Configured address is no longer the oracle")

    content = cached.read_bytes()
    require(Web3.to_hex(digest(content)) == expected["compressedHash"], "Cached compression SHA-256 mismatch")
    if "cid" not in expected:
        expected["cid"] = kubo.add(content)
        chain.save()
    cid = expected["cid"]
    check_uploaded_bytes(kubo.get(cid), content)
    if not was_registered:
        kubo.pin(cid)
    require(kubo.is_pinned(cid), "IPFS did not retain the recursive pin")

    receipt = None
    if current is None:
        function = registry.get_function_by_name("registerFile")
        fields = function.abi["inputs"][0]["components"]
        require({f["name"] for f in fields} == expected.keys(), "Metadata differs from the compiled FileInput ABI")
        args = tuple(Web3.to_bytes(hexstr=expected[f["name"]]) if f["type"] == "bytes32" else expected[f["name"]]
                     for f in fields)
        receipt = chain.transact(function(args), chain.config["accounts"]["oracle"], label=label)
        current = read_file(registry, file_id)
    require(json.loads(json_text(current)) == expected, "On-chain file metadata differs from the oracle result")
    if receipt is None and not was_registered and label in chain.config["transactions"]:
        receipt = chain.resume(label)
    if receipt is not None:
        event(receipt, registry.events.FileRegistered, {"fileId": file_id, "owner": expected["owner"], "modelId": MODEL_ID})
    entry["status"] = "registered"
    chain.save()
    return {**entry, "record": current, "replayed": was_registered, "receipt": receipt}


def process_request(chain, kubo, bundle, original, min_ssim=9500, *, owner=None, method="hgb"):
    """Use a configured DemoChain inside its locked_state context. min_ssim uses the contract scale."""
    require(type(min_ssim) is int and 0 <= min_ssim <= SSIM_SCALE, "minSsim must be an integer from 0 to 10,000")
    require(method in METHODS, "Unsupported compression method")
    require(bundle["version"] == VERSION, "Oracle requires the pinned HGB bundle")
    retry_network(lambda: use_test_signer(chain))
    owner = owner or chain.config["accounts"]["owner"]
    require(Web3.is_address(owner) and int(owner, 16) != 0, "Expected a nonzero owner address")
    owner = Web3.to_checksum_address(owner)
    request_key = request_id_for(owner, digest(original), min_ssim, method).hex()
    requests = chain.config.setdefault("oracleRequests", {})
    cached = chain.path.parent / f"{request_key}.compressed"
    if request_key not in requests:
        try:
            content, prepared = prepare_request(bundle, original, owner, min_ssim, method)
        except QualityRejected as exc:
            requests[request_key] = {"status": "rejected", "method": method, "minSsim": min_ssim,
                                     "encodings": exc.attempts}
            chain.save()
            raise
        temporary = cached.with_suffix(".tmp")
        temporary.write_bytes(content)
        temporary.replace(cached)
        requests[request_key] = prepared
        chain.save()
    entry = requests[request_key]
    if entry["status"] == "rejected":
        raise QualityRejected(min_ssim, entry["encodings"])
    return retry_network(lambda: _register_saved(chain, kubo, entry, cached))
