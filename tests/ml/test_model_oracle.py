import json
import math
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image
from requests.exceptions import Timeout
from threadpoolctl import threadpool_limits
from web3 import Web3

from ml.predict import CompressionResult, predict_configs
from ml.prepare_data import FEATURE_RANGES
from oracle.common import FIXTURES, DemoError, digest, save_json
from oracle.images import CompressionOptions, measure_images, model_input_hash
from oracle.ipfs import KuboUnavailable
from oracle.model_oracle import (
    ARTIFACT_PATH, ARTIFACT_SHA256, MODEL_ID, QualityRejected, load_hgb, prepare_request, process_request,
)


OWNER = Web3.to_checksum_address("0x" + "11" * 20)
HASH_FIELDS = {"requestId", "originalHash", "compressedHash", "modelId", "modelInputHash"}


@unittest.skipUnless(ARTIFACT_PATH.is_file(), "The pinned HGB artifact is stored locally")
class ModelOracleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        threads = threadpool_limits(limits=1)
        cls.addClassCleanup(threads.restore_original_limits)
        cls.bundle = load_hgb()
        cls.original = (FIXTURES / "original.png").read_bytes()

    def test_hash_verification_rejects_another_artifact(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "untrusted.joblib"
            path.write_bytes(b"not the pinned artifact")
            with self.assertRaisesRegex(DemoError, "SHA-256 mismatch"):
                load_hgb(path)

    def test_real_model_baseline_uses_the_same_features_codec_and_ssim(self):
        content, result = prepare_request(self.bundle, self.original, OWNER, 9500, "jpeg85")
        record = result["record"]
        measured, scaled, features = measure_images(self.original, content, CompressionOptions("JPEG", 85, 9500))
        self.assertEqual(len(content), record["sizeBytes"])
        self.assertEqual(record["compressedHash"], Web3.to_hex(digest(content)))
        self.assertEqual(record["originalHash"], Web3.to_hex(digest(self.original)))
        self.assertEqual((record["codec"], record["quality"], result["encodings"]), (0, 85, 1))
        self.assertEqual(record["modelId"], Web3.to_hex(MODEL_ID))
        self.assertEqual(result["features"], features)
        self.assertEqual(record["modelInputHash"], Web3.to_hex(model_input_hash(features, 0, 85)))
        self.assertEqual((result["measuredSsim"], record["actualSsim"]), (measured, scaled))
        self.assertGreaterEqual(measured, 0.95)
        prediction = predict_configs(self.bundle, dict(zip(FEATURE_RANGES, features, strict=True)))["JPEG", 85]
        self.assertEqual((result["predictedSsim"], result["predictedSizeBytes"]), prediction)
        self.assertEqual(record["predictedSsim"], math.floor(prediction[0] * 10_000))
        self.assertEqual(record["predictedSizeBytes"], round(prediction[1]))

    def test_rejects_undersized_upload_and_exact_score_below_threshold(self):
        with BytesIO() as data:
            Image.new("RGB", (191, 192)).save(data, format="PNG")
            with self.assertRaisesRegex(DemoError, "exactly 192"):
                prepare_request(self.bundle, data.getvalue(), OWNER, 9500, "hgb")
        result = CompressionResult(12, b"wrong", ("JPEG", 85), 0.9499999, 0.99, 500, (0,) * 5)
        with patch("oracle.model_oracle.compress_patch", return_value=result):
            with self.assertRaisesRegex(QualityRejected, "12 encodings"):
                prepare_request(self.bundle, self.original, OWNER, 9500, "hgb")

    @patch("oracle.model_oracle.use_test_signer")
    def test_unreachable_quality_is_replayed_without_encoding_or_transaction(self, signer):
        with TemporaryDirectory() as temporary:
            chain = Mock(config={"accounts": {"owner": OWNER}}, path=Path(temporary) / "state.json")
            kubo = Mock()
            with self.assertRaises(QualityRejected) as first:
                process_request(chain, kubo, self.bundle, self.original, 10_000)
            with patch("oracle.model_oracle.compress_patch") as encode:
                with self.assertRaises(QualityRejected) as replay:
                    process_request(chain, kubo, self.bundle, self.original, 10_000)
                encode.assert_not_called()
            self.assertEqual((first.exception.attempts, replay.exception.attempts), (12, 12))
            chain.transact.assert_not_called()
            kubo.add.assert_not_called()

    @patch("oracle.model_oracle.time.sleep")
    @patch("oracle.model_oracle.use_test_signer")
    @patch("oracle.model_oracle.event")
    @patch("oracle.model_oracle.read_file")
    def test_pinning_retry_and_lost_rpc_response_recover_without_second_send(self, read, event, signer, sleep):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            chain = Mock(config={"accounts": {"owner": OWNER, "oracle": OWNER}, "transactions": {}}, path=path)
            chain.save.side_effect = lambda: save_json(path, chain.config)
            chain.call.side_effect = [(bytes.fromhex(ARTIFACT_SHA256), True), OWNER] * 2
            prepared_content, prepared = prepare_request(self.bundle, self.original, OWNER, 9500, "hgb")
            expected = {**prepared["record"], "cid": "testCID"}
            fields = [{"name": name, "type": "bytes32" if name in HASH_FIELDS else "other"} for name in expected]
            function = chain.contract.return_value.get_function_by_name.return_value
            function.abi = {"inputs": [{"components": fields}]}
            actual = {name: Web3.to_bytes(hexstr=value) if name in HASH_FIELDS else value
                      for name, value in expected.items()}
            read.side_effect = [None, None, actual, actual]
            kubo = Mock()
            kubo.add.side_effect = [KuboUnavailable("offline"), "testCID"]
            kubo.get.return_value = prepared_content
            kubo.is_pinned.return_value = True

            def lost_response(call, sender, *, label):
                chain.config["transactions"][label] = {"txHash": "saved_hash"}
                chain.save()
                raise Timeout("Connection dropped after submission")

            chain.transact.side_effect = lost_response
            chain.resume.return_value = {"status": 1}
            result = process_request(chain, kubo, self.bundle, self.original)
            self.assertEqual(result["record"], actual)
            self.assertEqual(result["receipt"], {"status": 1})
            function.assert_called_once_with(tuple(actual.values()))
            chain.transact.assert_called_once()
            chain.resume.assert_called_once_with(chain.transact.call_args.kwargs["label"])
            self.assertEqual((kubo.add.call_count, sleep.call_count), (2, 2))

            chain.config = json.loads(path.read_text(encoding="utf-8"))
            with patch("oracle.model_oracle.compress_patch") as encode:
                replay = process_request(chain, kubo, self.bundle, self.original)
                encode.assert_not_called()
            self.assertTrue(replay["replayed"])
            self.assertIsNone(replay["receipt"])
            chain.transact.assert_called_once()
