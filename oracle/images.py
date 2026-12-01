"""Deterministic fixtures and image measurements matching the LR1 notebook."""

import argparse
import json
import math
import struct
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from skimage.metrics import structural_similarity

from .common import FIXTURES, DemoError, digest, read_payload, run_cli, save_json


CODECS = {"JPEG": 0, "WebP": 1, "AVIF": 2}
QUALITIES = (55, 70, 85, 95)
SSIM_SCALE = 10_000
MODEL_INPUT_PREFIX = b"ChainCompress/model-input/v1\0"
MODEL_VERSION = "chaincompress-stub-v1"


@dataclass(frozen=True)
class CompressionOptions:
    codec: str
    quality: int
    min_ssim: int

    @classmethod
    def from_json(cls, values):
        if not isinstance(values, dict) or values.keys() != {"codec", "quality", "minSsim"}:
            raise DemoError("Compression metadata requires codec, quality and minSsim")
        codec, quality, min_ssim = (values[key] for key in ("codec", "quality", "minSsim"))
        if not isinstance(codec, str) or codec not in CODECS:
            raise DemoError("Codec must be JPEG, WebP or AVIF")
        if type(quality) is not int or quality not in QUALITIES:
            raise DemoError("Quality must be 55, 70, 85 or 95")
        if type(min_ssim) is not int or not 0 <= min_ssim <= SSIM_SCALE:
            raise DemoError("minSsim must be an integer on the 0–10,000 scale")
        return cls(codec, quality, min_ssim)


@dataclass(frozen=True)
class StubModel:
    model_id: bytes
    artifact_hash: bytes
    predicted_ssim: int
    predicted_size: int

    @classmethod
    def load(cls, path):
        artifact = read_payload(path)
        try:
            values = json.loads(artifact)
            version, source, score, size = (
                values[key] for key in ("version", "predictionSource", "predictedSsim", "predictedSizeBytes")
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise DemoError("Invalid stub-model artifact") from exc
        if (
            version != MODEL_VERSION or source != "deterministic-stub"
            or type(score) is not int or not 0 <= score <= SSIM_SCALE
            or type(size) is not int or not 0 < size < 2**64
        ):
            raise DemoError("Invalid stub-model version or prediction")
        return cls(digest(version.encode("ascii")), digest(artifact), score, size)


def model_input_hash(feature_values, codec, quality):
    features = tuple(float(value) for value in feature_values)
    if len(features) != 5 or not all(math.isfinite(value) for value in features):
        raise DemoError("modelInputHash requires five finite binary64 features")
    if type(codec) is not int or codec not in CODECS.values() or type(quality) is not int or quality not in QUALITIES:
        raise DemoError("Unsupported codec or quality in the model input")
    normalized = (0.0 if value == 0.0 else value for value in features)
    return digest(MODEL_INPUT_PREFIX + struct.pack(">5dBB", *normalized, codec, quality))


def _describe_image(original):
    luma = np.asarray(original.convert("L"))
    counts = np.bincount(luma.ravel(), minlength=256)
    probabilities = counts[counts > 0] / luma.size
    numeric = luma.astype(np.float32)
    horizontal = np.abs(np.diff(numeric, axis=1)).mean()
    vertical = np.abs(np.diff(numeric, axis=0)).mean()
    values = (
        float(luma.mean()),
        float(luma.std()),
        float(-(probabilities * np.log2(probabilities)).sum()),
        float((horizontal + vertical) / 2),
        float(np.ptp(np.asarray(original), axis=2).mean()),
    )
    return luma, values


def measure_images(original_bytes, compressed_bytes, options):
    try:
        with Image.open(BytesIO(original_bytes)) as original, Image.open(BytesIO(compressed_bytes)) as decoded:
            width, height = original.size
            if min(width, height) < 11 or width * height > 4_000_000 or decoded.size != original.size:
                raise DemoError("Images must have identical dimensions, at least 11 pixels per side and at most 4 MP")
            if decoded.format != options.codec.upper():
                raise DemoError("Compressed file format disagrees with codec metadata")
            luma, feature_values = _describe_image(original.convert("RGB"))
            compressed_luma = np.asarray(decoded.convert("L"))
            score = float(structural_similarity(
                luma, compressed_luma, data_range=255, gaussian_weights=True,
                sigma=1.5, use_sample_covariance=False,
            ))
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise DemoError("Unable to decode the input images or calculate SSIM") from exc
    if not 0.0 <= score <= 1.0:
        raise DemoError("Measured SSIM is outside the supported 0–1 scale")
    return score, math.floor(score * SSIM_SCALE), feature_values


def generate(directory):
    directory.mkdir(parents=True, exist_ok=True)
    y, x = np.indices((192, 192))
    pixels = np.stack((35 + x // 2, 55 + y // 2, 120 + (x + y) // 4), axis=-1).astype(np.uint8)
    original = Image.fromarray(pixels)
    draw = ImageDraw.Draw(original)
    draw.ellipse((35, 29, 152, 146), fill=(224, 172, 82), outline=(249, 220, 137), width=4)
    draw.rectangle((82, 102, 170, 170), fill=(29, 104, 119), outline=(71, 151, 155), width=3)
    draw.line((18, 164, 170, 44), fill=(232, 241, 238), width=3)
    original.save(directory / "original.png", format="PNG")

    jpeg_options = {"format": "JPEG", "quality": 85, "subsampling": "4:2:0", "optimize": True}
    original.save(directory / "compressed.jpg", **jpeg_options)
    changed = original.copy()
    ImageDraw.Draw(changed).rectangle((28, 28, 73, 73), fill=(174, 27, 86))
    changed.save(directory / "tampered.jpg", **jpeg_options)
    save_json(directory / "compression.json", {"codec": "JPEG", "quality": 85, "minSsim": 9500})
    save_json(directory / "stub-model.json", {
        "version": MODEL_VERSION, "predictionSource": "deterministic-stub",
        "predictedSsim": 9700, "predictedSizeBytes": 5000,
    })


def main():
    parser = argparse.ArgumentParser(description="Generate the deterministic ChainCompress demonstration fixtures")
    parser.add_argument("--output", type=Path, default=FIXTURES)
    args = parser.parse_args()
    generate(args.output)
    print(f"Generated demonstration fixtures in {args.output}")


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
