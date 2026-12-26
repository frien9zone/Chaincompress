"""Reproduce the lab 1 DIV2K measurements and prepare leakage-checked lab 3 splits."""

import argparse
import csv
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from io import BytesIO
from itertools import combinations, product
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image, features
from skimage.metrics import structural_similarity


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_SHA256 = "20dd31fd84d777bc1cf5d6b7654a3f569c0aec74458ae094122ad1d0489900fc"
SOURCE_IDS = range(801, 901)
SEED = 42
PATCH_SIZE = 192
PATCHES_PER_SOURCE = 20
THRESHOLD = 0.95
QUALITIES = (55, 70, 85, 95)
ENCODER_OPTIONS = {
    "JPEG": {"subsampling": "4:2:0", "optimize": True},
    "WEBP": {"method": 4},
    "AVIF": {"codec": "aom", "speed": 8, "max_threads": 1, "subsampling": "4:2:0"},
}
CODECS = tuple(ENCODER_OPTIONS)
CONFIGURATIONS = set(product(CODECS, QUALITIES))
FEATURE_RANGES = {
    "luma_mean": (0, 255), "luma_std": (0, 127.5), "luma_entropy": (0, 8),
    "edge_strength": (0, 255), "rgb_range_mean": (0, 255),
}
MODEL_INPUTS = (*FEATURE_RANGES, "quality", *(f"codec_{codec.lower()}" for codec in CODECS))
TARGETS = ("ssim", "size_bytes")
MEASUREMENT_COLUMNS = (
    "source_id", "patch_id", "patch_x", "patch_y", "split", "pixel_sha256",
    *FEATURE_RANGES, "codec", "quality", "size_bytes", "ssim", "meets_threshold",
)


def source_splits():
    shuffled = np.random.default_rng(SEED).permutation(list(SOURCE_IDS))
    return {
        int(source_id): split
        for split, group in zip(("train", "validation", "test"), np.split(shuffled, [70, 85]), strict=True)
        for source_id in group
    }


def describe_patch(patch, luma):
    counts = np.bincount(luma.ravel(), minlength=256)
    probabilities = counts[counts > 0] / luma.size
    numeric_luma = luma.astype(np.float32)
    horizontal_edge = np.abs(np.diff(numeric_luma, axis=1)).mean()
    vertical_edge = np.abs(np.diff(numeric_luma, axis=0)).mean()
    rgb = np.asarray(patch)
    return {
        "pixel_sha256": hashlib.sha256(rgb.tobytes()).hexdigest(),
        "luma_mean": float(luma.mean()),
        "luma_std": float(luma.std()),
        "luma_entropy": float(-(probabilities * np.log2(probabilities)).sum()),
        "edge_strength": float((horizontal_edge + vertical_edge) / 2),
        "rgb_range_mean": float(np.ptp(rgb, axis=2).mean()),
    }


def encode_and_measure(patch, luma, codec, quality):
    with BytesIO() as encoded:
        patch.save(encoded, format=codec, quality=quality, **ENCODER_OPTIONS[codec])
        content = encoded.getvalue()
        encoded.seek(0)
        with Image.open(encoded) as decoded:
            decoded_luma = np.asarray(decoded.convert("L"))
    ssim = structural_similarity(
        luma, decoded_luma, data_range=255, gaussian_weights=True,
        sigma=1.5, use_sample_covariance=False,
    )
    return content, float(ssim)


def measure_encoding(patch, luma, codec, quality):
    content, ssim = encode_and_measure(patch, luma, codec, quality)
    return len(content), ssim


def measure_source(archive, member, source_id, split):
    with Image.open(BytesIO(archive.read(member))) as photo:
        rgb = photo.convert("RGB")
    positions = [
        (x, y)
        for y in range(0, rgb.height - PATCH_SIZE + 1, PATCH_SIZE)
        for x in range(0, rgb.width - PATCH_SIZE + 1, PATCH_SIZE)
    ]
    generator = np.random.default_rng([SEED, source_id])
    samples = sorted(generator.choice(len(positions), PATCHES_PER_SOURCE, replace=False))
    rows = []
    for index in samples:
        x, y = positions[index]
        patch = rgb.crop((x, y, x + PATCH_SIZE, y + PATCH_SIZE))
        luma = np.asarray(patch.convert("L"))
        metadata = {
            "source_id": source_id, "patch_id": f"{source_id:04d}_{x}_{y}",
            "patch_x": x, "patch_y": y, "split": split, **describe_patch(patch, luma),
        }
        for codec, quality in product(CODECS, QUALITIES):
            size, ssim = measure_encoding(patch, luma, codec, quality)
            rows.append({**metadata, "codec": codec, "quality": quality, "size_bytes": size,
                         "ssim": ssim, "meets_threshold": ssim >= THRESHOLD})
    return rows


def measure_archive(path, split_by_source):
    rows = []
    with ZipFile(path) as archive, ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 1)) as workers:
        members = {}
        for name in archive.namelist():
            member = PurePosixPath(name)
            if member.suffix.lower() == ".png" and member.stem.isascii() and member.stem.isdecimal():
                source_id = int(member.stem)
                if source_id in members:
                    raise ValueError(f"Duplicate DIV2K archive member for source {source_id}")
                members[source_id] = name
        if members.keys() != split_by_source.keys():
            raise ValueError("Expected the 100 DIV2K Validation HR sources 0801–0900")
        jobs = [workers.submit(measure_source, archive, members[i], i, split_by_source[i]) for i in sorted(members)]
        for job in jobs:
            rows.extend(job.result())
    return rows


def model_inputs(row):
    """Encode the fixed codec vocabulary without fitting a transform to the data."""
    codec, quality = row["codec"], int(row["quality"])
    if (codec, quality) not in CONFIGURATIONS:
        raise ValueError("Unexpected codec or quality")
    return {
        **{name: float(row[name]) for name in FEATURE_RANGES},
        "quality": quality,
        **{f"codec_{name.lower()}": int(codec == name) for name in CODECS},
    }


def validate_measurements(rows, split_by_source):
    metadata = {}
    configs = defaultdict(set)
    hashes_by_split = defaultdict(set)
    sources_by_split = defaultdict(set)
    counts = Counter()
    for line, row in enumerate(rows, start=2):
        try:
            if row.keys() != set(MEASUREMENT_COLUMNS) or any(row[name] in (None, "") for name in MEASUREMENT_COLUMNS):
                raise ValueError("Missing or unexpected fields")
            source_id, x, y = (int(row[name]) for name in ("source_id", "patch_x", "patch_y"))
            patch_id, split, pixel_hash = (row[name] for name in ("patch_id", "split", "pixel_sha256"))
            if split_by_source.get(source_id) != split:
                raise ValueError(f"Source {source_id} is outside its assigned split")
            if min(x, y) < 0 or x % PATCH_SIZE or y % PATCH_SIZE or patch_id != f"{source_id:04d}_{x}_{y}":
                raise ValueError("Invalid patch coordinates or identifier")
            if not re.fullmatch(r"[a-f0-9]{64}", pixel_hash):
                raise ValueError("Invalid pixel SHA-256")
            inputs = model_inputs(row)
            if any(not low <= inputs[name] <= high for name, (low, high) in FEATURE_RANGES.items()):
                raise ValueError("Image feature outside its valid range")
            size, ssim = int(row["size_bytes"]), float(row["ssim"])
            if size <= 0 or not -1 <= ssim <= 1 or str(row["meets_threshold"]) != str(ssim >= THRESHOLD):
                raise ValueError("Invalid target or threshold label")
            identity = (source_id, pixel_hash, *(inputs[name] for name in FEATURE_RANGES))
            if metadata.setdefault(patch_id, identity) != identity:
                raise ValueError("Inconsistent metadata for the same patch")
            config = (row["codec"], inputs["quality"])
            if config in configs[patch_id]:
                raise ValueError("Duplicate patch, codec and quality measurement")
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Measurement row {line}: {exc}") from exc
        configs[patch_id].add(config)
        sources_by_split[split].add(source_id)
        hashes_by_split[split].add(pixel_hash)
        counts[split] += 1

    patches_per_source = Counter(value[0] for value in metadata.values())
    expected_patches = {source: PATCHES_PER_SOURCE for source in split_by_source}
    if patches_per_source != expected_patches or any(grid != CONFIGURATIONS for grid in configs.values()):
        raise ValueError("Expected 20 patches per source and all 12 encodings per patch")
    splits = {}
    for split in dict.fromkeys(split_by_source.values()):
        sources = sorted(sources_by_split[split])
        splits[split] = {
            "source_ids": sources, "sources": len(sources),
            "patches": sum(patches_per_source[i] for i in sources), "measurements": counts[split],
        }
    overlaps = {}
    for first, second in combinations(splits, 2):
        sources = sources_by_split[first] & sources_by_split[second]
        hashes = hashes_by_split[first] & hashes_by_split[second]
        if sources or hashes:
            raise ValueError(f"Cross-split leakage between {first} and {second}: {len(sources)} sources, {len(hashes)} pixel hashes")
        overlaps[f"{first}/{second}"] = {"source_ids": len(sources), "pixel_sha256": len(hashes)}
    return {"splits": splits, "pairwise_overlaps": overlaps}


def file_sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_measurements(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or len(reader.fieldnames) != len(MEASUREMENT_COLUMNS) or set(reader.fieldnames) != set(MEASUREMENT_COLUMNS):
            raise ValueError("Unexpected measurement CSV header")
        return list(reader)


def write_csv(path, columns, rows):
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def codec_versions():
    versions = {codec: features.version(codec) for codec in ("jpg", "webp", "avif")}
    if not all(versions.values()):
        raise ValueError("Pillow must support JPEG, WebP and AVIF")
    return versions


def prepare(archive, processed):
    codecs = codec_versions()
    measurements = processed / "div2k_measurements.csv"
    archive_hash = file_sha256(archive) if archive.is_file() else None
    if archive_hash and archive_hash != ARCHIVE_SHA256:
        raise ValueError("DIV2K archive SHA-256 differs from the lab 1 archive")
    existing = measurements.is_file()
    if not existing and not archive_hash:
        raise ValueError(f"Neither {measurements} nor {archive} exists; see docs/lr3/PLAN.md")
    split_by_source = source_splits()
    rows = read_measurements(measurements) if existing else measure_archive(archive, split_by_source)
    report = validate_measurements(rows, split_by_source)
    output = processed / "lr3"
    output.mkdir(parents=True, exist_ok=True)
    if not existing:
        write_csv(measurements, MEASUREMENT_COLUMNS, rows)

    for split, summary in report["splits"].items():
        path = output / f"{split}.csv"
        write_csv(path, (*MODEL_INPUTS, *TARGETS), (
            {**model_inputs(row), "ssim": float(row["ssim"]), "size_bytes": int(row["size_bytes"])}
            for row in rows if row["split"] == split
        ))
        summary["sha256"] = file_sha256(path)
    report.update({
        "seed": SEED, "patch_size": PATCH_SIZE, "patches_per_source": PATCHES_PER_SOURCE,
        "ssim_threshold": THRESHOLD, "measurements_sha256": file_sha256(measurements),
        "archive_sha256": archive_hash, "pillow_codecs": codecs, "model_inputs": MODEL_INPUTS,
        "targets": TARGETS,
        "packages": {name: version(name) for name in ("Pillow", "numpy", "scipy", "scikit-image")},
    })
    manifest = output / "manifest.json"
    manifest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{'Reused' if existing else 'Measured'} {len(rows):,} rows. Manifest: {manifest}")
    for split, summary in report["splits"].items():
        print(f"{split}: {summary['sources']} sources, {summary['patches']} patches, {summary['measurements']} measurements")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "data/raw/DIV2K_valid_HR.zip")
    parser.add_argument("--processed-dir", type=Path, default=ROOT / "data/processed")
    args = parser.parse_args()
    try:
        prepare(args.archive, args.processed_dir)
    except (ValueError, OSError, BadZipFile, csv.Error) as exc:
        parser.exit(1, f"Data preparation failed: {exc}\n")


if __name__ == "__main__":
    main()
