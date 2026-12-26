import hashlib
import tempfile
import unittest
from collections import Counter
from itertools import product
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from ml import prepare_data as data


def measurements():
    rows = []
    for source_id, split in ((801, "train"), (802, "test")):
        for i in range(20):
            x, y = (i % 5) * 192, (i // 5) * 192
            patch_id = f"{source_id}_{x}_{y}"
            for codec, quality in product(data.CODECS, data.QUALITIES):
                rows.append({
                    "source_id": source_id, "patch_id": f"0{patch_id}", "patch_x": x, "patch_y": y,
                    "split": split, "pixel_sha256": hashlib.sha256(patch_id.encode()).hexdigest(),
                    "luma_mean": 100.0, "luma_std": 15.0, "luma_entropy": 5.0,
                    "edge_strength": 6.0, "rgb_range_mean": 18.0, "codec": codec,
                    "quality": quality, "size_bytes": 2048, "ssim": 0.96, "meets_threshold": True,
                })
    return rows


class PrepareDataTest(unittest.TestCase):
    source_groups = {801: "train", 802: "test"}

    def test_lab1_source_split_counts(self):
        groups = data.source_splits()
        self.assertEqual(groups.keys(), set(range(801, 901)))
        self.assertEqual(Counter(groups.values()), {"train": 70, "validation": 15, "test": 15})
        self.assertEqual(groups, data.source_splits())

    def test_features_use_only_allowed_fields_and_one_hot_codec(self):
        row = measurements()[0]
        for codec in data.CODECS:
            row["codec"] = codec
            inputs = data.model_inputs(row)
            self.assertEqual(tuple(inputs), data.MODEL_INPUTS)
            self.assertEqual(inputs["quality"], row["quality"])
            self.assertEqual([inputs[f"codec_{name.lower()}"] for name in data.CODECS],
                             [int(name == codec) for name in data.CODECS])
            self.assertTrue(inputs.keys().isdisjoint({"source_id", "patch_id", "patch_x", "patch_y", "split",
                                                       "pixel_sha256", "ssim", "size_bytes", "meets_threshold"}))

    def test_rejects_source_in_wrong_split_and_cross_split_pixel_duplicate(self):
        rows = measurements()
        rows[0]["split"] = "test"
        with self.assertRaisesRegex(ValueError, "outside its assigned split"):
            data.validate_measurements(rows, self.source_groups)
        rows = measurements()
        for row in rows:
            if row["patch_id"] == "0802_0_0":
                row["pixel_sha256"] = rows[0]["pixel_sha256"]
        with self.assertRaisesRegex(ValueError, "Cross-split leakage"):
            data.validate_measurements(rows, self.source_groups)

    def test_rejects_duplicate_and_incomplete_encoding_grid(self):
        rows = measurements()
        with self.assertRaisesRegex(ValueError, "Duplicate patch"):
            data.validate_measurements(rows + [rows[0]], self.source_groups)
        with self.assertRaisesRegex(ValueError, "all 12 encodings"):
            data.validate_measurements(rows[1:], self.source_groups)

    def test_rejects_missing_nonfinite_and_out_of_range_values(self):
        for name, value in (("luma_mean", ""), ("edge_strength", "nan"), ("luma_entropy", 9),
                            ("size_bytes", 0), ("ssim", 1.1), ("meets_threshold", False)):
            with self.subTest(field=name), self.assertRaisesRegex(ValueError, "Measurement row 2"):
                rows = measurements()
                rows[0][name] = value
                data.validate_measurements(rows, self.source_groups)

    def test_measures_all_codecs_with_real_pillow_encoders(self):
        pixels = np.random.default_rng(42).integers(0, 256, (192, 192, 3), dtype=np.uint8)
        image = Image.fromarray(pixels)
        luma = np.asarray(image.convert("L"))
        self.assertTrue(all(data.codec_versions().values()))
        for codec in data.CODECS:
            with self.subTest(codec=codec):
                size, score = data.measure_encoding(image, luma, codec, 85)
                self.assertGreater(size, 0)
                self.assertTrue(-1 <= score <= 1)

    def test_reuses_csv_and_reproduces_exports_without_reading_images(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            csv = folder / "div2k_measurements.csv"
            data.write_csv(csv, data.MEASUREMENT_COLUMNS, measurements())
            source = csv.read_bytes()
            with patch.object(data, "source_splits", return_value=self.source_groups), \
                    patch.object(data, "measure_archive") as measure, patch("builtins.print"):
                data.prepare(folder / "missing.zip", folder)
                artifacts = {p.name: p.read_bytes() for p in (folder / "lr3").iterdir()}
                data.prepare(folder / "missing.zip", folder)
            self.assertEqual(csv.read_bytes(), source)
            self.assertEqual(artifacts, {p.name: p.read_bytes() for p in (folder / "lr3").iterdir()})
            measure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
