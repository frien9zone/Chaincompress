import asyncio
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from eth_account import Account
from eth_account.messages import encode_typed_data
import httpx
from PIL import Image
from web3 import Web3

from backend.api import create_app
from backend.service import CompressionService, authorization_message
from ml.predict import CONFIGS
from oracle.common import MAX_FILE_BYTES, DemoError, digest, read_json, save_json
from oracle.model_oracle import ARTIFACT_SHA256, MODEL_ID, QualityRejected, request_id_for


def png(size=(192, 192), color="red", format="PNG"):
    with BytesIO() as data:
        Image.new("RGB", size, color).save(data, format=format)
        return data.getvalue()


class ApiTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.owner = Account.create()
        self.chain = Mock(chain_id=31337, path=Path(directory.name) / "state.json", config={
            "accounts": {"oracle": self.owner.address}, "contracts": {"FileRegistry": self.owner.address},
            "transactions": {},
        })
        self.chain.local.endpoint = "http://127.0.0.1:8545"
        self.chain.save.side_effect = lambda: save_json(self.chain.path, self.chain.config)
        self.kubo = Mock()
        self.kubo.get.return_value = b"compressed file"
        self.bundle = {"margin": 0, "validation_error_q95": {"ssim": 0.04, "size_bytes": 1991.85}}
        self.service = CompressionService(self.chain, self.kubo, self.bundle)
        self.app = create_app(self.service)
        self.register_mock = Mock(side_effect=self.register)
        patches = patch.multiple("backend.service", process_request=self.register_mock,
                                 predict_configs=Mock(return_value=dict.fromkeys(CONFIGS, (0.97, 14))),
                                 read_file=Mock(side_effect=lambda *a, **k: self.record), use_test_signer=Mock())
        patches.start()
        self.addCleanup(patches.stop)
        self.record = None
        self.original = png()

    def request(self, method, path, *, app=None, **options):
        async def send():
            transport = httpx.ASGITransport(app=app if app is not None else self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
                return await client.request(method, path, **options)

        return asyncio.run(send())

    def register(self, chain, kubo, bundle, original, threshold, *, owner):
        request_id = request_id_for(owner, digest(original), threshold, "hgb")
        data = self.kubo.get.return_value
        self.record = {"requestId": request_id, "originalHash": digest(original), "compressedHash": digest(data),
                       "cid": "the-registered-cid", "codec": 1, "quality": 85, "modelId": MODEL_ID,
                       "modelInputHash": digest(b"features"), "owner": owner, "sizeBytes": len(data)}
        return {"record": self.record, "replayed": False, "features": [0] * 5, "encodings": 1,
                "predictedSsim": 0.97, "measuredSsim": 0.98, "predictedSizeBytes": 14.0,
                "receipt": {"transactionHash": b"\x05" * 32, "status": 1}}

    def authorization(self, data=None, threshold=9500, nonce="0x" + "ab" * 32, expires=None, signer=None, domain=None):
        expires = int(time.time()) + 120 if expires is None else expires
        typed = authorization_message(domain or self.service.domain, self.owner.address,
                                      digest(self.original if data is None else data), threshold, nonce, expires)
        signed = (signer or self.owner).sign_message(encode_typed_data(full_message=typed))
        return {"owner": self.owner.address, "minSsim": str(threshold), "nonce": nonce, "expiresAt": str(expires),
                "signature": Web3.to_hex(signed.signature)}

    def upload(self, data=None, fields=None):
        return self.request("POST", "/requests", files={"image": ("ignored.png", self.original if data is None else data)},
                                data=fields or self.authorization(data))

    def test_openapi_and_swagger(self):
        schema = self.request("GET", "/openapi.json").json()
        self.assertIn("/files/{file_id}/integrity", schema["paths"])
        self.assertIn("multipart/form-data", schema["paths"]["/requests"]["post"]["requestBody"]["content"])
        self.assertEqual(self.request("GET", "/docs").status_code, 200)

    def test_health_and_active_hgb_are_from_configured_dependencies(self):
        self.chain.call.side_effect = [(bytes.fromhex(ARTIFACT_SHA256), True), self.owner.address, False]
        self.kubo.version.return_value = "0.36.0"
        self.assertTrue(self.request("GET", "/health").json()["ready"])
        self.chain.call.side_effect = None
        self.chain.call.return_value = (bytes.fromhex(ARTIFACT_SHA256), True)
        model = self.request("GET", "/model").json()
        self.assertEqual(model["artifactSha256"], ARTIFACT_SHA256)
        self.assertTrue(model["active"])
        self.assertEqual(model["rpcUrl"], self.chain.local.endpoint)
        self.kubo.version.side_effect = DemoError("offline")
        self.chain.call.side_effect = [(bytes.fromhex(ARTIFACT_SHA256), True), self.owner.address, False]
        self.assertEqual(self.request("GET", "/health").status_code, 503)

    def test_signed_image_returns_real_oracle_fields_and_status_route(self):
        response = self.upload()
        body = response.json()
        self.assertEqual(response.status_code, 201, body)
        self.assertEqual(body["sizeBytes"], len(b"compressed file"))
        self.assertEqual(body["originalSizeBytes"], len(self.original))
        self.assertEqual((body["status"], body["measuredSsim"], body["codec"], body["transactionStatus"]),
                         ("registered", 0.98, "WebP", 1))
        self.assertEqual(body["decision"]["scope"], "request")
        self.assertEqual(len(body["decision"]["featureValues"]), 5)
        self.assertEqual(body["validationErrorQ95"]["ssim"], 0.04)
        comparison = body["jpeg85Comparison"]
        self.assertTrue(comparison["meetsThreshold"])
        self.assertEqual(comparison["encodings"], 1)
        self.assertGreaterEqual(comparison["measuredSsim"], 0.95)
        self.assertEqual(comparison["savedBytesWithHgb"], comparison["sizeBytes"] - body["sizeBytes"])
        self.assertEqual(int(comparison["savedStorageFeeWeiWithHgb"]),
                         int(comparison["jpeg85StorageFeeWei"]) - int(comparison["hgbStorageFeeWei"]))
        self.assertEqual(self.request("GET", response.headers["Location"]).json(), body)
        self.register_mock.assert_called_once()

    @patch("backend.service.measure_encoding", return_value=(17, 0.94999))
    def test_jpeg_failure_keeps_measurements_without_quoting_comparable_savings(self, measure):
        response = self.upload()
        self.assertEqual(response.status_code, 201)
        baseline = response.json()["jpeg85Comparison"]
        self.assertEqual((baseline["sizeBytes"], baseline["measuredSsim"]), (17, 0.94999))
        self.assertFalse(baseline["meetsThreshold"])
        self.assertNotIn("savedBytesWithHgb", baseline)
        self.assertNotIn("jpeg85StorageFeeWei", baseline)
        measure.assert_called_once()
        self.register_mock.assert_called_once()

    def test_damaged_image_is_rejected_before_oracle(self):
        self.assertEqual(self.upload(self.original[:64]).json()["error"]["code"], "invalid_image")
        self.register_mock.assert_not_called()

    def test_wrong_dimensions_and_unsupported_format(self):
        response = self.upload(png((193, 192)))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "unsupported_size")
        self.assertEqual(self.upload(png(format="GIF")).status_code, 415)
        self.register_mock.assert_not_called()

    def test_multiple_frames_are_rejected_before_registration(self):
        with BytesIO() as data, Image.new("RGB", (192, 192), "red") as first, Image.new("RGB", (192, 192), "blue") as second:
            first.save(data, format="PNG", save_all=True, append_images=[second])
            response = self.upload(data.getvalue())
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "multiple_frames")
        self.register_mock.assert_not_called()

    def test_threshold_out_of_range_is_rejected(self):
        fields = self.authorization()
        fields["minSsim"] = "10001"
        self.assertEqual(self.upload(fields=fields).status_code, 422)
        self.register_mock.assert_not_called()

    def test_large_http_body_and_payload_are_rejected(self):
        self.assertEqual(self.upload(b"x" * (MAX_FILE_BYTES + 32 * 1024)).status_code, 413)
        self.assertEqual(self.upload(b"x" * (MAX_FILE_BYTES + 1)).status_code, 413)
        self.register_mock.assert_not_called()

    def test_forged_and_expired_signatures_are_rejected(self):
        wrong_wallet = self.authorization(signer=Account.create())
        self.assertEqual(self.upload(fields=wrong_wallet).status_code, 401)
        malformed = self.authorization()
        malformed["signature"] = "0x" + "ff" * 65
        self.assertEqual(self.upload(fields=malformed).status_code, 401)
        self.assertEqual(self.upload(fields=self.authorization(expires=int(time.time()) - 1)).status_code, 401)
        self.register_mock.assert_not_called()

    def test_signature_binds_file_threshold_and_domain(self):
        signed = self.authorization()
        self.assertEqual(self.upload(png(color="blue"), signed).status_code, 401)
        self.assertEqual(self.upload(fields={**signed, "minSsim": "9499"}).status_code, 401)
        self.assertEqual(self.upload(fields={**signed, "nonce": "0x" + "ac" * 32}).status_code, 401)
        self.assertEqual(self.upload(fields={**signed, "expiresAt": str(int(signed["expiresAt"]) + 1)}).status_code, 401)
        another_domain = {**self.service.domain, "chainId": 1}
        self.assertEqual(self.upload(fields=self.authorization(domain=another_domain)).status_code, 401)
        other_registry = {**self.service.domain, "verifyingContract": Account.create().address}
        self.assertEqual(self.upload(fields=self.authorization(domain=other_registry)).status_code, 401)
        self.register_mock.assert_not_called()

    def test_replay_is_read_only_after_reopening_journal_and_nonce_is_bound(self):
        signed = self.authorization()
        first = self.upload(fields=signed)
        self.assertEqual(first.status_code, 201)
        self.chain.config = read_json(self.chain.path)
        restored = CompressionService(self.chain, self.kubo, self.bundle)
        response = self.request("POST", "/requests", app=create_app(restored),
                                files={"image": ("x.png", self.original)}, data=signed)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), first.json())
        self.assertEqual(self.upload(fields=self.authorization(threshold=9499)).status_code, 409)
        self.register_mock.assert_called_once()
        self.assertNotIn(signed["signature"], self.chain.path.read_text(encoding="utf-8"))

    def test_concurrent_replays_cannot_enter_the_oracle(self):
        entered, release = Event(), Event()
        signed = self.authorization()

        def held_registration(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(10))
            return self.register(*args, **kwargs)

        self.register_mock.side_effect = held_registration
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(self.upload, fields=signed)
            try:
                self.assertTrue(entered.wait(10))
                for fields in (signed, self.authorization(nonce="0x" + "cd" * 32)):
                    busy = self.upload(fields=fields)
                    self.assertEqual(busy.status_code, 503)
                    self.assertEqual(busy.json()["error"]["code"], "oracle_busy")
                    request_id = busy.json()["error"]["requestId"]
                    self.assertEqual(self.request("GET", f"/requests/{request_id}").json()["status"], "processing")
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=10).status_code, 201)
        self.assertEqual(self.upload(fields=signed).status_code, 200)
        self.register_mock.assert_called_once()

    def test_fresh_signature_can_fill_comparison_in_an_older_request(self):
        registered = self.upload().json()
        del self.service.requests[registered["requestId"]]["jpeg85Comparison"]
        response = self.upload(fields=self.authorization(nonce="0x" + "cd" * 32))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), registered)
        self.register_mock.assert_called_once()

    def test_unreachable_quality_returns_attempts_and_persists_status(self):
        self.register_mock.side_effect = QualityRejected(10000, 12)
        response = self.upload(fields=self.authorization(threshold=10000))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["encodings"], 12)
        self.assertEqual(response.json()["status"], "rejected")
        self.assertEqual(self.request("GET", response.headers["Location"]).json()["status"], "rejected")
        self.assertIsNone(self.record)

    def test_temporary_failure_recovers_only_with_fresh_authorization(self):
        self.register_mock.side_effect = DemoError("RPC response lost")
        signed = self.authorization()
        failed = self.upload(fields=signed)
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json()["status"], "retryable")
        self.assertEqual(self.upload(fields=signed).status_code, 503)
        self.register_mock.assert_called_once()
        self.register_mock.side_effect = self.register
        resumed = self.upload(fields=self.authorization(nonce="0x" + "cd" * 32))
        self.assertEqual(resumed.status_code, 201)
        self.assertEqual(resumed.json()["requestId"], failed.json()["requestId"])

    def test_metadata_download_and_integrity_use_registered_cid_and_hash(self):
        registered = self.upload().json()
        path = "/files/" + registered["fileId"]
        metadata = self.request("GET", path).json()
        self.assertEqual(metadata["cid"], registered["cid"])
        download = self.request("GET", f"{path}/content")
        self.assertEqual(download.headers["Content-Type"], "image/webp")
        self.assertEqual(download.content, self.kubo.get.return_value)
        self.kubo.get.assert_called_once_with(registered["cid"])
        genuine = self.request("POST", f"{path}/integrity", files={"file": ("a.webp", download.content)})
        tampered = self.request("POST", f"{path}/integrity", files={"file": ("a.webp", b"tampered")})
        self.assertTrue(genuine.json()["accepted"])
        self.assertFalse(tampered.json()["accepted"])
        self.kubo.get.return_value = b"invalid IPFS result"
        self.assertEqual(self.request("GET", f"{path}/content").status_code, 502)

    def test_unknown_records_and_event_window(self):
        missing = "0x" + "ab" * 32
        self.assertEqual(self.request("GET", f"/files/{missing}").status_code, 404)
        self.assertEqual(self.request("GET", f"/requests/{missing}").status_code, 404)
        self.assertEqual(self.request("GET", "/events?fromBlock=0&toBlock=500").status_code, 422)

    def test_cors_preflight_allows_only_configured_origins(self):
        cors = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"}
        self.assertEqual(self.request("OPTIONS", "/requests", headers=cors).status_code, 200)
        self.assertEqual(self.request("OPTIONS", "/requests", headers={**cors, "Origin": "https://example.org"}).status_code, 400)
