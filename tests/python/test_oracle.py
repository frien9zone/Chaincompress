import socket
import unittest

from oracle.common import FIXTURES, DemoError, digest, loopback_port, read_payload
from oracle.images import CompressionOptions, StubModel, measure_images, model_input_hash
from oracle.ipfs import Kubo, KuboError, check_uploaded_bytes
from oracle.oracle_stub import prepare_metadata
from oracle.verify_integrity import compare_file


class OracleTest(unittest.TestCase):
    def test_sha256_known_vector(self):
        self.assertEqual(digest(b"abc").hex(), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")

    def test_model_input_canonical_vector(self):
        features = (128.0, 12.5, 5.75, 2.0, 18.0)
        self.assertEqual(
            model_input_hash(features, 1, 85).hex(),
            "3d094705b74880df183a573a274b43a2ec514d4d692cf707596e1595577aa18b",
        )
        self.assertEqual(model_input_hash((0, *features[1:]), 1, 85), model_input_hash((-0.0, *features[1:]), 1, 85))
        with self.assertRaises(DemoError):
            model_input_hash((float("nan"), *features[1:]), 1, 85)

    def test_integrity_accepts_exact_bytes(self):
        payload = read_payload(FIXTURES / "compressed.jpg")
        self.assertTrue(compare_file(payload, digest(payload), len(payload))["accepted"])
        check_uploaded_bytes(payload, payload)

    def test_integrity_rejects_modified_file_and_incorrect_size(self):
        payload = read_payload(FIXTURES / "compressed.jpg")
        changed = read_payload(FIXTURES / "tampered.jpg")
        self.assertFalse(compare_file(changed, digest(payload), len(changed))["accepted"])
        self.assertFalse(compare_file(payload, digest(payload), len(payload) + 1)["accepted"])
        with self.assertRaises(KuboError):
            check_uploaded_bytes(changed, payload)

    def test_rejects_invalid_compression_metadata(self):
        base = {"codec": "JPEG", "quality": 85, "minSsim": 9500}
        for change in ({"codec": "PNG"}, {"quality": 84}, {"minSsim": 10001}, {"minSsim": True}, {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(DemoError):
                CompressionOptions.from_json({**base, **change})

    def test_rejects_mismatched_compressed_format(self):
        original = read_payload(FIXTURES / "original.png")
        compressed = read_payload(FIXTURES / "compressed.jpg")
        options = CompressionOptions("WebP", 85, 9500)
        with self.assertRaisesRegex(DemoError, "format disagrees"):
            measure_images(original, compressed, options)

    def test_measures_ssim_and_keeps_stub_prediction_separate(self):
        original = read_payload(FIXTURES / "original.png")
        compressed = read_payload(FIXTURES / "compressed.jpg")
        model = StubModel.load(FIXTURES / "stub-model.json")
        owner = "0x" + "12" * 20
        options = CompressionOptions("JPEG", 85, 9500)
        data, score = prepare_metadata(original, compressed, options, model, owner)
        self.assertEqual(data["actualSsim"], int(score * 10_000))
        self.assertGreaterEqual(data["actualSsim"], 9500)
        self.assertEqual(data["sizeBytes"], len(compressed))
        self.assertEqual(data["predictedSsim"], model.predicted_ssim)
        self.assertNotEqual(data["actualSsim"], data["predictedSsim"])
        with self.assertRaisesRegex(DemoError, "below minSsim"):
            prepare_metadata(original, compressed, CompressionOptions("JPEG", 85, 10000), model, owner)

    def test_handles_unavailable_ipfs(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            kubo = Kubo(f"http://127.0.0.1:{sock.getsockname()[1]}", timeout=0.25)
            with self.assertRaisesRegex(KuboError, "unavailable or timed out"):
                kubo.version()

    def test_requires_literal_loopback_for_local_rpc(self):
        self.assertEqual(loopback_port("http://127.0.0.1:18545"), 18545)
        for endpoint in ("https://rpc.example:443", "http://localhost:18545", "http://127.0.0.1:18545?token=secret"):
            with self.subTest(endpoint=endpoint), self.assertRaises(DemoError):
                loopback_port(endpoint)


if __name__ == "__main__":
    unittest.main()
