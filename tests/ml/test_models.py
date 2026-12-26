import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image
from sklearn.dummy import DummyRegressor
from threadpoolctl import threadpool_limits

from ml import train
from ml.evaluate import group_samples
from ml.predict import CONFIGS, candidate_order, compress_patch, load_model, predict_configs, save_model
from ml.prepare_data import FEATURE_RANGES, MODEL_INPUTS, TARGETS


class ModelTest(unittest.TestCase):
    def setUp(self):
        threads = threadpool_limits(limits=1)
        self.addCleanup(threads.restore_original_limits)
        self.image = Image.new("RGB", (192, 192), (90, 90, 90))
        self.addCleanup(self.image.close)
        self.bundle = {"inputs": MODEL_INPUTS, "margin": 0, "models": {
            target: DummyRegressor(strategy="constant", constant=value).fit(np.zeros((2, 9)), [value, value])
            for target, value in zip(TARGETS, (0.97, 1000), strict=True)
        }}

    def test_artifact_round_trip_and_hash_mismatch(self):
        features = dict.fromkeys(FEATURE_RANGES, 0)
        expected = predict_configs(self.bundle, features)
        self.assertEqual(list(expected), list(CONFIGS))
        self.assertEqual(set(expected.values()), {(0.97, 1000)})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "model.joblib"
            digest = save_model(path, self.bundle)
            self.assertEqual(predict_configs(load_model(path, digest), features), expected)
            with path.open("ab") as stream:
                stream.write(b"tampered")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                load_model(path, digest)

    def test_candidate_order_prioritizes_predicted_qualifiers_then_quality(self):
        estimates = np.array([[0.979, 700], [0.98, 900], [0.94, 1], [0.955, 100]])
        np.testing.assert_array_equal(candidate_order(estimates, 0.02), [0, 1, 3, 2])
        np.testing.assert_array_equal(candidate_order(estimates, 0), [3, 0, 1, 2])

    @patch("ml.predict.encode_and_measure", side_effect=[(b"first", 0.949), (b"second", 0.95)])
    def test_real_ssim_controls_acceptance_after_failed_prediction(self, encode):
        result = compress_patch(self.bundle, self.image)
        self.assertEqual((result.config, result.content, result.attempts), (CONFIGS[1], b"second", 2))
        self.assertEqual((result.actual_ssim, result.predicted_ssim), (0.95, 0.97))
        self.assertEqual([call.args[-2:] for call in encode.call_args_list], list(CONFIGS[:2]))

    @patch("ml.predict.encode_and_measure", return_value=(b"inadequate", 0.8))
    def test_exhausted_threshold_refuses_and_counts_every_encoding(self, encode):
        result = compress_patch(self.bundle, self.image)
        self.assertIsNone(result.content)
        self.assertIsNone(result.config)
        self.assertEqual(result.attempts, 12)
        self.assertEqual([call.args[-2:] for call in encode.call_args_list], list(CONFIGS))

    def test_real_compression_returns_decodable_bytes(self):
        from io import BytesIO

        result = compress_patch(self.bundle, self.image)
        self.assertGreaterEqual(result.actual_ssim, 0.95)
        self.assertEqual(result.attempts, 1)
        with Image.open(BytesIO(result.content)) as decoded:
            self.assertEqual(decoded.size, self.image.size)
            self.assertEqual(decoded.format, "JPEG")

    def test_group_bootstrap_resamples_entire_originals(self):
        source = np.array([3, 2, 3, 2])
        sampled = group_samples(source, runs=20)
        np.testing.assert_array_equal(sampled, group_samples(source, runs=20))
        groups = {tuple(group) for group in sampled.reshape(-1, 2)}
        self.assertEqual(groups, {(1, 3), (0, 2)})
        self.assertTrue(any(np.array_equal(row[:2], row[2:]) for row in sampled))

    def test_training_reads_only_train_and_validation_and_scales_only_train(self):
        rng = np.random.default_rng(42)
        x = rng.random((4, 12, 9))
        y = np.stack((0.95 + 0.02 * x[..., 0], 500 + 50 * x[..., 1]), axis=-1)
        source = np.array([1, 1, 2, 2])
        splits = {"train": train.Split(x, y, source), "validation": train.Split(x + 10, y, source + 2)}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_text("{}", encoding="utf-8")
            with patch.multiple(train, DATA_DIR=root, RESULT_DIR=root, MODEL_DIR=root,
                                GRIDS={"ridge": [{"alpha": 1}]}), patch.object(
                train, "load_split", side_effect=lambda _, split: splits[split]
            ) as load:
                train.train()
            self.assertEqual([args.args[1] for args in load.call_args_list], ["train", "validation"])
            item = json.loads((root / "selection.json").read_text(encoding="utf-8"))["families"]["ridge"]
            model = load_model(root / "lr3-ridge-v1.joblib", item["sha256"])["models"]["ssim"]
            fitted_mean = model.named_steps["columntransformer"].named_transformers_["numeric"].mean_
            np.testing.assert_allclose(fitted_mean, x.reshape(-1, 9)[:, :6].mean(axis=0))


if __name__ == "__main__":
    unittest.main()
