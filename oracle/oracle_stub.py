"""Measure, pin and attest a demo compression result using the compiled FileRegistry ABI."""

import argparse
import os
from pathlib import Path

from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import ContractCustomError, Web3Exception

from .common import FIXTURES, DemoError, digest, json_text, nonzero_bytes32, read_json, read_payload, run_cli
from .deploy_local import DEFAULT_CONFIG, LocalChain
from .images import CODECS, CompressionOptions, StubModel, measure_images, model_input_hash
from .ipfs import Kubo, check_uploaded_bytes


DEFAULT_IPFS_API = "http://127.0.0.1:15001"


def read_file(registry, file_id, *, missing_ok=False):
    function = registry.functions.getFile(file_id)
    try:
        values = function.call()
    except ContractCustomError as exc:
        error = next(item for item in registry.abi if item["type"] == "error" and item["name"] == "UnknownFile")
        signature = error["name"] + "(" + ",".join(field["type"] for field in error["inputs"]) + ")"
        if missing_ok and exc.data == Web3.to_hex(Web3.keccak(text=signature)[:4]):
            return None
        raise DemoError(f"FileRegistry.getFile failed for {Web3.to_hex(file_id)}: {exc}") from exc
    except (Web3Exception, RequestException) as exc:
        raise DemoError(f"Unable to read FileRegistry: {exc}") from exc
    names = (field["name"] for field in function.abi["outputs"][0]["components"])
    return dict(zip(names, values, strict=True))


def prepare_metadata(original, compressed, options, model, owner, request_id=None):
    exact_ssim, actual_ssim, features = measure_images(original, compressed, options)
    if actual_ssim < options.min_ssim:
        raise DemoError(f"Measured SSIM {actual_ssim} is below minSsim {options.min_ssim}")

    original_hash = digest(original)
    compressed_hash = digest(compressed)
    codec_id = CODECS[options.codec]
    canonical_input_hash = model_input_hash(features, codec_id, options.quality)
    if request_id is None:
        request_id = digest(
            b"ChainCompress/demo-request/v1\0" + bytes.fromhex(owner[2:]) + original_hash + compressed_hash
            + model.model_id + options.min_ssim.to_bytes(2, "big") + bytes((codec_id, options.quality))
        )
    return {
        "requestId": request_id, "owner": owner, "originalHash": original_hash, "compressedHash": compressed_hash,
        "sizeBytes": len(compressed), "codec": codec_id, "quality": options.quality, "modelId": model.model_id,
        "minSsim": options.min_ssim, "actualSsim": actual_ssim, "predictedSsim": model.predicted_ssim,
        "predictedSizeBytes": model.predicted_size, "modelInputHash": canonical_input_hash,
    }, exact_ssim


def register(chain, kubo, original_path, compressed_path, metadata_path, model_path, request_id=None):
    options = CompressionOptions.from_json(read_json(metadata_path))
    original = read_payload(original_path)
    compressed = read_payload(compressed_path)
    model = StubModel.load(model_path)
    registry = chain.contract("FileRegistry")
    audit = chain.contract("ModelAudit")
    addresses = chain.config["accounts"]
    model_hash, model_active = chain.call(audit.functions.getModel(model.model_id))
    if model_hash != model.artifact_hash or not model_active:
        raise DemoError("The configured stub artifact is not the active model registered in ModelAudit")
    if not chain.call(registry.functions.hasRole(chain.call(registry.functions.ORACLE_ROLE()), addresses["oracle"])):
        raise DemoError("Configured oracle does not have ORACLE_ROLE")

    expected, measured = prepare_metadata(original, compressed, options, model, addresses["owner"], request_id)
    file_id = expected["requestId"]
    current = read_file(registry, file_id, missing_ok=True)
    receipt = None
    if current is not None:
        expected["cid"] = current["cid"]
        _agree(current, expected)
        check_uploaded_bytes(kubo.get(current["cid"]), compressed)
    else:
        version = kubo.version()
        cid = kubo.add(compressed)
        check_uploaded_bytes(kubo.get(cid), compressed)
        kubo.pin(cid)
        if not kubo.is_pinned(cid):
            raise DemoError(f"Kubo {version} did not retain the recursive pin")
        expected["cid"] = cid
        function = registry.get_function_by_name("registerFile")
        names = [entry["name"] for entry in function.abi["inputs"][0]["components"]]
        if set(names) != expected.keys():
            raise DemoError("Prepared metadata differs from the compiled FileInput ABI")
        try:
            receipt = chain.transact(function(tuple(expected[name] for name in names)), addresses["oracle"])
        except DemoError:
            # A concurrent registration or a receipt timeout may have succeeded on-chain.
            current = read_file(registry, file_id, missing_ok=True)
            if current is None:
                raise
        if receipt is not None:
            emitted = registry.events.FileRegistered().process_receipt(receipt)
            event = {"fileId": file_id, "owner": expected["owner"], "modelId": model.model_id}
            if len(emitted) != 1 or emitted[0]["args"] != event:
                raise DemoError("Transaction receipt does not contain the expected FileRegistered event")
        current = read_file(registry, file_id)
        _agree(current, expected)
    return {
        "status": "registered" if receipt is not None else "already_registered", "record": current,
        "measuredSsim": measured, "predictionSource": "deterministic-stub", "receipt": receipt,
    }


def _agree(current, expected):
    if current != expected:
        differences = ", ".join(sorted(key for key in expected if current.get(key) != expected[key]))
        raise DemoError(f"requestId already exists with different metadata ({differences})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--ipfs-api", default=os.environ.get("IPFS_API_URL", DEFAULT_IPFS_API))
    parser.add_argument("--original", type=Path, default=FIXTURES / "original.png")
    parser.add_argument("--compressed", type=Path, default=FIXTURES / "compressed.jpg")
    parser.add_argument("--metadata", type=Path, default=FIXTURES / "compression.json")
    parser.add_argument("--model-artifact", type=Path, default=FIXTURES / "stub-model.json")
    parser.add_argument("--request-id", type=nonzero_bytes32)
    args = parser.parse_args()
    result = register(LocalChain.from_config(args.config), Kubo(args.ipfs_api), args.original,
                      args.compressed, args.metadata, args.model_artifact, args.request_id)
    print(json_text(result))


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
