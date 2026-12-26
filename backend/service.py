"""Authorize compression requests and expose the existing oracle and chain journal."""

import json
import time
from io import BytesIO
from secrets import token_hex
from threading import Lock

import numpy as np
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_keys.exceptions import BadSignature
from PIL import Image
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3Exception

from ml.predict import CONFIGS, candidate_order, predict_configs
from ml.prepare_data import FEATURE_RANGES, measure_encoding

from oracle.common import DemoError, digest, json_text
from oracle.demo_scenario import RATE
from oracle.images import CODECS, SSIM_SCALE
from oracle.model_oracle import (
    ARTIFACT_SHA256, MODEL_ID, VERSION, QualityRejected, process_request, request_id_for, use_test_signer,
)
from oracle.oracle_stub import read_file
from oracle.verify_integrity import compare_file


API_ERRORS = (DemoError, RequestException, Web3Exception, OSError)
MAX_AUTH_AGE = 300
CODEC_NAMES = {number: name for name, number in CODECS.items()}
EVENT_NAMES = {
    "ModelAudit": ("ModelRegistered", "ModelStatusChanged", "QualityAudited"),
    "FileRegistry": ("FileRegistered", "OracleReplaced", "Paused", "Unpaused"),
    "StorageDeal": ("DealCreated", "DealAccepted", "DealSettled", "DealRefunded", "Withdrawal", "Paused", "Unpaused"),
}
FILE_EVENTS = {"QualityAudited", "FileRegistered", "DealCreated"}
AUTH_TYPES = {
    "EIP712Domain": [{"name": name, "type": kind} for name, kind in (
        ("name", "string"), ("version", "string"), ("chainId", "uint256"),
        ("verifyingContract", "address"), ("salt", "bytes32"),
    )],
    "CompressionRequest": [{"name": name, "type": kind} for name, kind in (
        ("owner", "address"), ("originalSha256", "bytes32"), ("minSsim", "uint16"),
        ("modelId", "bytes32"), ("nonce", "bytes32"), ("expiresAt", "uint64"),
    )],
}


class ApiError(Exception):
    def __init__(self, status, code, message, **context):
        super().__init__(message)
        self.status = status
        self.body = {"error": {"code": code, "message": message, **context}}


def public(value):
    return json.loads(json_text(value))


def authorization_message(domain, owner, original_hash, min_ssim, nonce, expires_at):
    return {
        "types": AUTH_TYPES, "primaryType": "CompressionRequest", "domain": domain,
        "message": {"owner": owner, "originalSha256": Web3.to_hex(original_hash), "minSsim": min_ssim,
                    "modelId": Web3.to_hex(MODEL_ID), "nonce": nonce, "expiresAt": expires_at},
    }


def compare_jpeg85(original, min_ssim, hgb_size):
    with Image.open(BytesIO(original)) as image:
        patch = image.convert("RGB")
        size, score = measure_encoding(patch, np.asarray(patch.convert("L")), "JPEG", 85)
    result = {"sizeBytes": size, "measuredSsim": score, "meetsThreshold": score >= min_ssim, "encodings": 1,
              "referenceRateWeiPerByte": str(RATE), "hgbStorageFeeWei": str(hgb_size * RATE)}
    if result["meetsThreshold"]:
        saved = size - hgb_size
        result.update(jpeg85StorageFeeWei=str(size * RATE), savedBytesWithHgb=saved,
                      savedStorageFeeWeiWithHgb=str(saved * RATE))
    return result


class CompressionService:
    def __init__(self, chain, kubo, bundle):
        self.chain, self.kubo, self.bundle = chain, kubo, bundle
        self.write_lock = Lock()
        config = chain.config
        self.requests = config.setdefault("apiRequests", {})
        self.nonces = config.setdefault("apiNonces", {})
        self.contracts = dict(config["contracts"])
        salt = config.get("apiAuthorizationSalt")
        if salt is None:
            salt = "0x" + token_hex(32)
            config["apiAuthorizationSalt"] = salt
            chain.save()
        self.domain = {"name": "ChainCompress", "version": "1", "chainId": chain.chain_id,
                       "verifyingContract": self.contracts["FileRegistry"], "salt": salt}

    def model(self):
        self.chain.check_network()
        audit = self.chain.contract("ModelAudit")
        artifact, active = self.chain.call(audit.functions.getModel(MODEL_ID))
        return {"version": VERSION, "modelId": Web3.to_hex(MODEL_ID), "artifactSha256": artifact.hex(),
                "active": active, "artifactMatches": artifact.hex() == ARTIFACT_SHA256,
                "validationErrorQ95": self.bundle["validation_error_q95"], "contracts": self.contracts,
                "rpcUrl": self.chain.local.endpoint,
                "authorization": {"domain": self.domain, "types": AUTH_TYPES, "primaryType": "CompressionRequest",
                                  "maxLifetimeSeconds": MAX_AUTH_AGE}}

    def health(self):
        state = {"server": True, "blockchain": False, "ipfs": False, "oracle": False,
                 "chainId": self.chain.chain_id, "oracleAddress": self.chain.config["accounts"]["oracle"]}
        try:
            self.chain.check_network()
            state["blockchain"] = True
            model = self.model()
            registry = self.chain.contract("FileRegistry")
            use_test_signer(self.chain)
            state["oracle"] = (model["artifactMatches"] and model["active"]
                               and self.chain.call(registry.functions.oracle()) == state["oracleAddress"]
                               and not self.chain.call(registry.functions.paused()))
        except API_ERRORS:
            pass
        try:
            state["kuboVersion"] = self.kubo.version()
            state["ipfs"] = True
        except API_ERRORS:
            pass
        state["ready"] = all(state[key] for key in ("oracle", "blockchain", "ipfs"))
        return state

    def _explain(self, result, threshold):
        features = dict(zip(FEATURE_RANGES, result["features"], strict=True))
        predictions = predict_configs(self.bundle, features)
        effective = threshold / SSIM_SCALE + self.bundle["margin"]
        estimates = np.array(list(predictions.values()))
        selected = (CODEC_NAMES[result["record"]["codec"]].upper(), result["record"]["quality"])
        rank = list(candidate_order(estimates, self.bundle["margin"], threshold / SSIM_SCALE)).index(CONFIGS.index(selected))
        return {"scope": "request", "effectivePredictionThreshold": effective,
                "featureValues": features,
                "predictedQualifiers": int((estimates[:, 0] >= effective).sum()), "configurationsPredicted": len(CONFIGS),
                "selectedRank": rank + 1, "selectedPassedPredictedThreshold": bool(predictions[selected][0] >= effective),
                "jpeg85PredictedSsim": float(predictions["JPEG", 85][0]),
                "jpeg85PredictedBytes": float(predictions["JPEG", 85][1]),
                "rule": "Try predicted qualifiers by size, then the rest by predicted SSIM. Verify measured SSIM."}

    def _save_status(self, request_id, **values):
        self.requests[request_id] = {**self.requests.get(request_id, {}), **values}
        self.chain.save()
        return self.requests[request_id]

    def get_request(self, request_id):
        if request_id not in self.requests:
            raise ApiError(404, "unknown_request", "Request not found")
        return self.requests[request_id]

    def submit(self, original, owner, threshold, nonce, expires_at, signature):
        now = int(time.time())
        if not now < expires_at <= now + MAX_AUTH_AGE:
            raise ApiError(401, "authorization_expired", "Use an expiry within the next 300 seconds")
        original_hash = digest(original)
        message = authorization_message(self.domain, owner, original_hash, threshold, nonce, expires_at)
        try:
            signer = Account.recover_message(encode_typed_data(full_message=message), signature=signature)
        except (ValueError, TypeError, BadSignature):
            raise ApiError(401, "invalid_signature", "Wallet signature is invalid") from None
        if signer != owner:
            raise ApiError(401, "invalid_signature", "Wallet signature does not match the owner and request")

        request_id = Web3.to_hex(request_id_for(owner, original_hash, threshold, "hgb"))
        if not self.write_lock.acquire(blocking=False):
            raise ApiError(503, "oracle_busy", "Another request is processing", requestId=request_id)
        try:
            return self._submit_authorized(request_id, original, owner, threshold, nonce, expires_at)
        finally:
            self.write_lock.release()

    def _submit_authorized(self, request_id, original, owner, threshold, nonce, expires_at):
        now = int(time.time())
        for key in list(self.nonces):
            if self.nonces[key]["expiresAt"] <= now:
                del self.nonces[key]
        nonce_key = f"{owner}:{nonce}"
        used = self.nonces.get(nonce_key)
        if used:
            if used != {"requestId": request_id, "expiresAt": expires_at}:
                raise ApiError(409, "nonce_used", "This wallet nonce has already been used")
            return self.get_request(request_id), False
        self.nonces[nonce_key] = {"requestId": request_id, "expiresAt": expires_at}

        saved = self.requests.get(request_id)
        if saved and saved["status"] in {"registered", "rejected"}:
            if saved["status"] == "registered" and "jpeg85Comparison" not in saved:
                comparison = compare_jpeg85(original, threshold / SSIM_SCALE, saved["sizeBytes"])
                return self._save_status(request_id, jpeg85Comparison=comparison), False
            self.chain.save()
            return saved, False
        self._save_status(request_id, requestId=request_id, owner=owner, status="processing", error=None,
                          originalSizeBytes=len(original), minSsim=threshold / SSIM_SCALE)
        try:
            result = process_request(self.chain, self.kubo, self.bundle, original, threshold, owner=owner)
            record = public(result["record"])
            tx = self.chain.config["transactions"].get(f"registerFile.{request_id[2:]}", {})
            receipt = result["receipt"] or tx.get("receipt")
            if not receipt or receipt["status"] != 1:
                raise DemoError("Registration receipt is unavailable")
            decision = self._explain(result, threshold)
            comparison = compare_jpeg85(original, threshold / SSIM_SCALE, record["sizeBytes"])
        except QualityRejected as exc:
            return self._save_status(request_id, status="rejected", encodings=exc.attempts,
                                     error={"code": "threshold_unreachable", "message": str(exc)}), False
        except API_ERRORS:
            return self._save_status(request_id, status="retryable", error={
                "code": "oracle_unavailable", "message": "Retry the same inputs with a fresh wallet authorization",
            }), False

        return self._save_status(
            request_id, status="registered", fileId=record["requestId"], cid=record["cid"],
            originalSha256=record["originalHash"], compressedSha256=record["compressedHash"],
            modelInputHash=record["modelInputHash"], codec=CODEC_NAMES[record["codec"]], quality=record["quality"],
            predictedSsim=result["predictedSsim"], measuredSsim=result["measuredSsim"],
            predictedSizeBytes=result["predictedSizeBytes"], sizeBytes=record["sizeBytes"], encodings=result["encodings"],
            savedBytesVsOriginal=len(original) - record["sizeBytes"], modelVersion=VERSION,
            modelId=record["modelId"], artifactSha256=ARTIFACT_SHA256,
            validationErrorQ95=self.bundle["validation_error_q95"], decision=decision, jpeg85Comparison=comparison,
            transactionHash=Web3.to_hex(receipt["transactionHash"]) if isinstance(receipt["transactionHash"], bytes)
            else receipt["transactionHash"], transactionStatus=receipt["status"],
        ), not result["replayed"]

    def file(self, file_id):
        self.chain.check_network()
        record = read_file(self.chain.contract("FileRegistry"), file_id, missing_ok=True)
        if record is None:
            raise ApiError(404, "unknown_file", "File not found in FileRegistry")
        return record

    def integrity(self, record, data):
        return public(compare_file(data, record["compressedHash"], record["sizeBytes"]))

    def events(self, first_block, last_block, file_id):
        self.chain.check_network()
        tip = self.chain.web3.eth.block_number
        if first_block > tip:
            return {"events": [], "nextBlock": first_block, "headBlock": tip}
        final = min(tip, last_block if last_block is not None else first_block + 499)
        events = []
        for contract, names in EVENT_NAMES.items():
            selected = [name for name in names if file_id is None or name in FILE_EVENTS]
            emitter = self.chain.contract(contract)
            for name in selected:
                logs = getattr(emitter.events, name).get_logs(
                    from_block=first_block, to_block=final, argument_filters={"fileId": file_id} if file_id else None,
                )
                for log in logs:
                    args = dict(log["args"])
                    for field in ("amount", "dealId"):
                        if field in args:
                            args[field] = str(args[field])
                    events.append({"event": name, "contract": contract, "address": log["address"], "args": args,
                                   "blockNumber": log["blockNumber"], "logIndex": log["logIndex"],
                                   "transactionHash": log["transactionHash"]})
        events.sort(key=lambda item: (item["blockNumber"], item["logIndex"]))
        return public({"events": events, "nextBlock": final + 1, "headBlock": tip})
