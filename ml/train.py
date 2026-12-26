"""Fit the fixed grids on Train and freeze model and policy settings using Validation."""

import csv
import json
from dataclasses import dataclass
from itertools import product
from time import perf_counter

import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from .predict import CONFIGS, MODEL_DIR, candidate_order, predict_rows, save_model
from .prepare_data import (
    FEATURE_RANGES, MODEL_INPUTS, ROOT, SEED, TARGETS, THRESHOLD,
    file_sha256, model_inputs, source_splits, write_csv,
)


DATA_DIR = ROOT / "data/processed/lr3"
RESULT_DIR = ROOT / "docs/lr3/results"
MARGINS = (0, 0.0025, 0.005, 0.01, 0.02)
RULE = "Lowest mean attempts within 1% of the smallest mean accepted size, then size, then fixed grid order."
GRIDS = {
    "ridge": [{"alpha": alpha} for alpha in (0.01, 0.1, 1, 10, 100)],
    "hgb": [dict(max_iter=i, learning_rate=r, max_leaf_nodes=l)
            for i, r, l in product((100, 200), (0.05, 0.1), (15, 31))],
}


@dataclass(frozen=True)
class Split:
    features: np.ndarray  # patches × configurations × features
    observed: np.ndarray  # patches × configurations × (SSIM, bytes)
    sources: np.ndarray  # one source ID per patch

    @property
    def rows(self):
        return self.features.reshape(-1, len(MODEL_INPUTS))

    @property
    def targets(self):
        return self.observed.reshape(-1, len(TARGETS))


def load_split(directory, split):
    """Match one exported split to its source groups and configuration grid."""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    path = directory / f"{split}.csv"
    summary = manifest["splits"][split]
    if file_sha256(path) != summary["sha256"]:
        raise ValueError(f"{split} export SHA-256 mismatch")
    assignments = source_splits()
    with path.open(newline="", encoding="utf-8") as exported, (
        directory.parent / "div2k_measurements.csv"
    ).open(newline="", encoding="utf-8-sig") as canonical:
        reader = csv.DictReader(exported)
        if reader.fieldnames != [*MODEL_INPUTS, *TARGETS]:
            raise ValueError("Unexpected split schema")
        selected = (row for row in csv.DictReader(canonical) if row["split"] == split)
        patches = {}
        for row, exported_row in zip(selected, reader, strict=True):
            source = int(row["source_id"])
            config = (row["codec"], int(row["quality"]))
            expected = {**model_inputs(row), **{target: float(row[target]) for target in TARGETS}}
            if assignments[source] != split or any(float(exported_row[k]) != v for k, v in expected.items()):
                raise ValueError(f"Export and grouped measurements disagree in {split}")
            patch = patches.setdefault((source, row["patch_id"]), {})
            if config in patch:
                raise ValueError("Repeated patch configuration")
            patch[config] = list(expected.values())
    sources = np.array([source for source, _ in patches])
    ids, counts = np.unique(sources, return_counts=True)
    if ids.tolist() != summary["source_ids"] or np.any(counts != manifest["patches_per_source"]):
        raise ValueError(f"Unexpected source groups in {split}")
    rows = np.array([[patch[config] for config in CONFIGS] for patch in patches.values()])
    return Split(rows[..., :len(MODEL_INPUTS)], rows[..., len(MODEL_INPUTS):], sources)


def estimator(family, parameters):
    if family == "ridge":
        scale = ColumnTransformer([("numeric", StandardScaler(), list(range(len(FEATURE_RANGES) + 1)))],
                                  remainder="passthrough")
        return make_pipeline(scale, Ridge(**parameters))
    return HistGradientBoostingRegressor(**parameters, early_stopping=False, random_state=SEED)


def regression(actual, predicted):
    error = actual - predicted
    mse = np.mean(error ** 2, axis=-1)
    return {"mae": np.mean(abs(error), axis=-1), "rmse": np.sqrt(mse),
            "r2": 1 - mse / np.var(actual, axis=-1)}


def simulate(observed, order):
    """Replay measured configurations until the first verified success for each patch."""
    ordered = np.take_along_axis(observed, order[..., None], axis=1)
    passes = ordered[..., 0] >= THRESHOLD
    success = passes.any(axis=1)
    first = passes.argmax(axis=1)
    return np.where(success, ordered[np.arange(len(order)), first, 1], np.nan), np.where(
        success, first + 1, order.shape[1])


def choose_policy(options):
    smallest = min(row["mean_bytes"] for row in options)
    eligible = (row for row in options if row["mean_bytes"] <= smallest * 1.01)
    return min(eligible, key=lambda row: (row["mean_attempts"], row["mean_bytes"]))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def train():
    train_set = load_split(DATA_DIR, "train")
    validation = load_split(DATA_DIR, "validation")
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    grid, policies, families = [], [], {}
    for family, options in GRIDS.items():
        models, selected = {}, {}
        for index, target in enumerate(TARGETS):
            best_rmse = np.inf
            for parameters in options:
                model = estimator(family, parameters)
                start = perf_counter()
                model.fit(train_set.rows, train_set.targets[:, index])
                elapsed = perf_counter() - start
                raw = model.predict(validation.rows)
                estimates = np.clip(raw, -1, 1) if target == "ssim" else np.maximum(raw, 1)
                row = {"family": family, "target": target, "parameters": parameters, "fit_seconds": elapsed,
                       **regression(validation.targets[:, index], estimates)}
                grid.append(row)
                if row["rmse"] < best_rmse:
                    models[target], selected[target], best_rmse = model, row, row["rmse"]
        predictions = predict_rows(models, validation.rows).reshape(validation.observed.shape)
        options = []
        for margin in MARGINS:
            sizes, attempts = simulate(validation.observed, candidate_order(predictions, margin))
            options.append(dict(family=family, margin=margin, mean_bytes=np.nanmean(sizes),
                                mean_attempts=attempts.mean(), success=int(np.isfinite(sizes).sum())))
        policies.extend(options)
        policy = choose_policy(options)
        # Descriptive, two-sided absolute error and one-sided SSIM overprediction.
        residuals = predictions - validation.observed
        uncertainty = dict(zip(TARGETS, np.quantile(abs(residuals), 0.95, axis=(0, 1)), strict=True))
        uncertainty["ssim_overestimate"] = max(0, np.quantile(residuals[..., 0], 0.95))
        bundle = {"version": f"lr3-{family}-v1", "models": models, "inputs": MODEL_INPUTS,
                  "margin": policy["margin"], "validation_error_q95": uncertainty}
        path = MODEL_DIR / f"{bundle['version']}.joblib"
        digest = save_model(path, bundle)
        families[family] = dict(version=bundle["version"], sha256=digest, artifact_bytes=path.stat().st_size,
                                selected=selected, policy=policy, validation_error_q95=uncertainty)
    winner = choose_policy([family["policy"] for family in families.values()])["family"]
    write_csv(RESULT_DIR / "validation-grid.csv", tuple(grid[0]), (
        {**row, "parameters": json.dumps(row["parameters"], sort_keys=True)} for row in grid
    ))
    write_json(RESULT_DIR / "selection.json", dict(
        seed=SEED, threshold=THRESHOLD, split_manifest_sha256=file_sha256(DATA_DIR / "manifest.json"),
        hyperparameter_rule="Minimum validation RMSE per target; first grid entry on exact tie.",
        compression_rule=RULE, policies=policies, families=families, winner=winner,
    ))
    print(f"Frozen on Validation: {winner}. {len(grid)} target fits; see {RESULT_DIR / 'selection.json'}")


if __name__ == "__main__":
    with threadpool_limits(limits=1):
        train()
