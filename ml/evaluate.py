"""Evaluate frozen models on Test and produce grouped uncertainty and figures."""

import csv
import json
import platform
from time import perf_counter

import numpy as np
from threadpoolctl import threadpool_limits

from .predict import CONFIGS, MODEL_DIR, candidate_order, load_model, predict_rows
from .prepare_data import FEATURE_RANGES, ROOT, SEED, TARGETS, THRESHOLD, file_sha256
from .train import DATA_DIR, RESULT_DIR, estimator, load_split, regression, simulate, write_json


BOOTSTRAP_RUNS = 2_000
PREDICTION_RUNS = 101


def group_samples(sources, runs=BOOTSTRAP_RUNS):
    groups = np.array([np.flatnonzero(sources == source) for source in np.unique(sources)])
    drawn = np.random.default_rng(SEED).integers(len(groups), size=(runs, len(groups)))
    return groups[drawn].reshape(runs, -1)


def interval(values):
    return np.quantile(values, [0.025, 0.975]).tolist()


def regression_report(actual, predicted, samples):
    scores = regression(actual.ravel(), predicted.ravel())
    sampled = regression(actual[samples].reshape(len(samples), -1), predicted[samples].reshape(len(samples), -1))
    return {name: {"value": value, "ci95": interval(sampled[name])} for name, value in scores.items()}


def compression_report(test, predictions, families, samples):
    observed = test.observed
    count = len(observed)
    baseline = np.full((count, 1), CONFIGS.index(("JPEG", 85)))
    sizes, attempts = {}, {}
    sizes["jpeg85"], attempts["jpeg85"] = simulate(observed, baseline)
    for family, estimates in predictions.items():
        order = candidate_order(estimates, families[family]["policy"]["margin"])
        sizes[family], attempts[family] = simulate(observed, order)
    qualified = np.where(observed[..., 0] >= THRESHOLD, observed[..., 1], np.inf)
    sizes["exhaustive"] = np.where(np.isfinite(qualified.min(axis=1)), qualified.min(axis=1), np.nan)
    attempts["exhaustive"] = np.full(count, len(CONFIGS))
    common = np.isfinite(np.array(list(sizes.values()))).all(axis=0)
    if not common.any():
        raise ValueError("No common successful patches for size comparison")
    common_jpeg = sizes["jpeg85"][common]
    common_reference = sizes["exhaustive"][common]

    def sampled_means(values):
        return np.nanmean(np.where(common, values, np.nan)[samples], axis=1)

    metrics = {}
    for method, size in sizes.items():
        attempts_for_method = attempts[method]
        success = np.isfinite(size)
        common_size = size[common]
        reference_pair = success & np.isfinite(sizes["exhaustive"])
        difference = common_jpeg - common_size
        gap = common_size - common_reference
        metrics[method] = {
            "successful_patches": int(success.sum()), "success_rate": success.mean(),
            "mean_attempts": attempts_for_method.mean(), "total_attempts": int(attempts_for_method.sum()),
            "mean_bytes": common_size.mean(), "total_bytes": int(common_size.sum()),
            "saved_bytes_vs_jpeg85": int(difference.sum()),
            "percent_saved_vs_jpeg85": 100 * difference.sum() / common_jpeg.sum(),
            "larger_than_jpeg85": int((difference < 0).sum()), "smaller_than_jpeg85": int((difference > 0).sum()),
            "mean_excess_bytes_vs_exhaustive": gap.mean(), "total_excess_bytes_vs_exhaustive": int(gap.sum()),
            "exhaustive_pair_count": int(reference_pair.sum()),
            "mean_excess_bytes_on_exhaustive_pair": np.mean(size[reference_pair] - sizes["exhaustive"][reference_pair]),
            "ci95": {
                "success_rate": interval(success[samples].mean(axis=1)),
                "mean_attempts": interval(attempts_for_method[samples].mean(axis=1)),
                "mean_bytes": interval(sampled_means(size)),
                "percent_saved_vs_jpeg85": interval(100 * (1 - sampled_means(size) / sampled_means(sizes["jpeg85"]))),
                "mean_excess_bytes_vs_exhaustive": interval(sampled_means(size - sizes["exhaustive"])),
            },
        }
    return {"patches": count, "common_successful_patches": int(common.sum()), "methods": metrics}


def benchmark(models, rows):
    predict_rows(models, rows)
    seconds = []
    for _ in range(PREDICTION_RUNS):
        start = perf_counter()
        predict_rows(models, rows)
        seconds.append(perf_counter() - start)
    return float(np.median(seconds))


def learning_curves(train, validation, families):
    sources = np.random.default_rng(SEED).permutation(np.unique(train.sources))
    result = {}
    for family, info in families.items():
        result[family] = {target: [] for target in TARGETS}
        for count in (10, 25, 45, 70):
            selected = np.isin(train.sources, sources[:count]).repeat(len(CONFIGS))
            x, y = train.rows[selected], train.targets[selected]
            models = {target: estimator(family, info["selected"][target]["parameters"]).fit(x, y[:, index])
                      for index, target in enumerate(TARGETS)}
            train_predictions = predict_rows(models, x)
            validation_predictions = predict_rows(models, validation.rows)
            for index, target in enumerate(TARGETS):
                result[family][target].append({
                    "sources": count,
                    "train_mae": regression(y[:, index], train_predictions[:, index])["mae"],
                    "validation_mae": regression(validation.targets[:, index],
                                                 validation_predictions[:, index])["mae"],
                })
    return result


def permutation_mae(models, validation):
    """Shuffle feature values across whole patches and codec indicators jointly."""
    base = abs(predict_rows(models, validation.rows) - validation.targets).mean(axis=0)
    rng = np.random.default_rng(SEED)
    blocks = [*(slice(i, i + 1) for i in range(len(FEATURE_RANGES))), slice(5, 6), slice(6, 9)]
    changes = {target: [] for target in TARGETS}
    for block in blocks:
        deltas = []
        for _ in range(5):
            modified = validation.features.copy()
            if block.start < len(FEATURE_RANGES):
                modified[..., block] = validation.features[rng.permutation(len(modified)), :, block]
            else:
                order = np.argsort(rng.random(modified.shape[:2]), axis=1)
                modified[..., block] = np.take_along_axis(modified[..., block], order[..., None], axis=1)
            rows = modified.reshape(validation.rows.shape)
            deltas.append(abs(predict_rows(models, rows) - validation.targets).mean(axis=0) - base)
        for target, delta in zip(TARGETS, np.mean(deltas, axis=0), strict=True):
            changes[target].append(delta)
    return changes


def evaluate():
    selection_path = RESULT_DIR / "selection.json"
    selection = json.loads(selection_path.read_text(encoding="utf-8"))
    if file_sha256(DATA_DIR / "manifest.json") != selection["split_manifest_sha256"]:
        raise ValueError("Data manifest differs from the frozen selection")
    families = selection["families"]
    bundles = {family: load_model(MODEL_DIR / f"{item['version']}.joblib", item["sha256"])
               for family, item in families.items()}
    for family, bundle in bundles.items():
        if bundle["version"] != families[family]["version"] or bundle["margin"] != families[family]["policy"]["margin"]:
            raise ValueError("Artifact and frozen selection disagree")
    # Test targets are used only below, after loading and checking the frozen settings.
    test = load_split(DATA_DIR, "test")
    samples = group_samples(test.sources)
    predictions, metrics = {}, {}
    for family, bundle in bundles.items():
        models = bundle["models"]
        estimate = predict_rows(models, test.rows).reshape(test.observed.shape)
        predictions[family] = estimate
        metrics[family] = {
            target: regression_report(test.observed[..., index], estimate[..., index], samples)
            for index, target in enumerate(TARGETS)
        }
        metrics[family]["prediction_seconds_per_patch"] = benchmark(models, test.features[0])
    train, validation = (load_split(DATA_DIR, split) for split in ("train", "validation"))
    curves = learning_curves(train, validation, families)
    importance = {family: permutation_mae(bundle["models"], validation) for family, bundle in bundles.items()}
    result = dict(
        selection_sha256=file_sha256(selection_path), bootstrap_runs=BOOTSTRAP_RUNS, seed=SEED,
        test_sources=len(np.unique(test.sources)), prediction_runs=PREDICTION_RUNS, batch_rows=len(CONFIGS),
        threads=1, python=platform.python_version(), system=platform.system(), cpu=platform.processor(),
        regression=metrics, compression=compression_report(test, predictions, families, samples),
        learning_curves=curves, permutation_mae=importance,
    )
    write_json(RESULT_DIR / "test-results.json", result)
    from .plot_results import make_figures

    with (RESULT_DIR / "validation-grid.csv").open(encoding="utf-8", newline="") as stream:
        make_figures(ROOT / "docs/lr3/figures", test, predictions, result, list(csv.DictReader(stream)))
    print(f"Evaluated {len(test.sources)} patches from {result['test_sources']} held-out originals. Winner fixed: {selection['winner']}")


if __name__ == "__main__":
    with threadpool_limits(limits=1):
        evaluate()
