"""Predict all configurations and verify actual encoded bytes before accepting one."""

from dataclasses import dataclass
from hashlib import file_digest
from itertools import product
from pathlib import Path

import joblib
import numpy as np

from .prepare_data import (
    CODECS, FEATURE_RANGES, MODEL_INPUTS, PATCH_SIZE, QUALITIES, ROOT, TARGETS, THRESHOLD,
    describe_patch, encode_and_measure, file_sha256, model_inputs,
)


CONFIGS = tuple(product(CODECS, QUALITIES))
MODEL_DIR = ROOT / "data/models/lr3"


@dataclass(frozen=True)
class CompressionResult:
    attempts: int
    content: bytes | None = None
    config: tuple[str, int] | None = None
    actual_ssim: float | None = None
    predicted_ssim: float | None = None
    predicted_size_bytes: float | None = None
    features: tuple[float, ...] | None = None


def load_model(path, expected_sha256):
    """Load a locally produced, trusted artifact matching its recorded SHA-256."""
    path = Path(path)
    # Check the same open stream that will be deserialized.
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected_sha256:
            raise ValueError("Model SHA-256 mismatch")
        stream.seek(0)
        bundle = joblib.load(stream)
    if tuple(bundle["inputs"]) != MODEL_INPUTS or tuple(bundle["models"]) != TARGETS:
        raise ValueError("Unexpected model feature or target schema")
    return bundle


def save_model(path, bundle):
    """Store the two target regressors and their shared selection metadata."""
    joblib.dump(bundle, path, compress=3)
    return file_sha256(path)


def predict_rows(models, rows):
    """Return [SSIM, size] for each row in the fixed feature order."""
    estimates = np.column_stack([models[target].predict(rows) for target in TARGETS])
    if not np.isfinite(estimates).all():
        raise ValueError("Non-finite model prediction")
    estimates[:, 0] = np.clip(estimates[:, 0], -1, 1)
    estimates[:, 1] = np.maximum(estimates[:, 1], 1)
    return estimates


def predict_configs(bundle, features):
    """Return all 12 (SSIM, bytes) predictions keyed by (codec, quality)."""
    rows = [model_inputs({**features, "codec": codec, "quality": quality}) for codec, quality in CONFIGS]
    estimates = predict_rows(bundle["models"], np.array([[row[name] for name in MODEL_INPUTS] for row in rows]))
    return dict(zip(CONFIGS, map(tuple, estimates), strict=True))


def candidate_order(estimates, margin, threshold=THRESHOLD):
    """Try predicted qualifiers by size, then the remaining candidates by predicted quality."""
    ssim, size = np.moveaxis(estimates, -1, 0)
    passes = ssim >= threshold + margin
    # lexsort is stable, so exact ties keep CONFIGS order.
    return np.lexsort((size, np.where(passes, 0, -ssim), ~passes), axis=-1)


def compress_patch(bundle, image, threshold=THRESHOLD, *, fixed_config=None):
    """Compress one RGB patch. A result without content is an explicit refusal."""
    if image.size != (PATCH_SIZE, PATCH_SIZE) or not 0 <= threshold <= 1:
        raise ValueError("Expected a 192x192 patch and a threshold in [0, 1]")
    patch = image.convert("RGB")
    luma = np.asarray(patch.convert("L"))
    features = describe_patch(patch, luma)
    predictions = predict_configs(bundle, features)
    estimates = np.array(list(predictions.values()))
    order = ([CONFIGS.index(fixed_config)] if fixed_config is not None
             else candidate_order(estimates, bundle["margin"], threshold))
    for attempts, index in enumerate(order, 1):
        codec, quality = CONFIGS[index]
        content, actual_ssim = encode_and_measure(patch, luma, codec, quality)
        if actual_ssim >= threshold:
            return CompressionResult(attempts, content, (codec, quality), actual_ssim, *estimates[index],
                                     tuple(features[name] for name in FEATURE_RANGES))
    return CompressionResult(len(order))
