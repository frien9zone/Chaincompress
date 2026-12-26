"""Draw the eight figures for the lab 3 experiment."""

import json

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from .prepare_data import CODECS, QUALITIES, TARGETS


LABELS = {"ridge": "Ridge", "hgb": "HGB", "jpeg85": "JPEG 85", "exhaustive": "Перебір"}
COLORS = {"ridge": "#00689D", "hgb": "#A33E11", "jpeg85": "#5C6472", "exhaustive": "#207452"}
UNITS = {"ssim": "SSIM", "size_bytes": "розмір, байти"}
FEATURES = ("Яскравість", "Розкид яскравості", "Ентропія", "Контури", "Розмах RGB", "Якість", "Кодек")


def figure(title, rows=1, columns=2):
    fig, axes = plt.subplots(rows, columns, figsize=(5 * columns, 3.4 * rows + 0.6), layout="constrained")
    fig.suptitle(title, fontweight="bold")
    for ax in axes.flat:
        ax.grid(axis="y", alpha=0.25)
        ax.set_axisbelow(True)
    return fig, axes


def save(fig, directory, name):
    fig.savefig(directory / f"{name}.png", dpi=170)
    plt.close(fig)


def make_figures(directory, test, predictions, result, grid):
    directory.mkdir(parents=True, exist_ok=True)
    curves = result["learning_curves"]
    fig, axes = figure("Криві навчання за кількістю оригіналів")
    for target, ax in zip(TARGETS, axes, strict=True):
        for family in curves:
            series = curves[family][target]
            for key, split, line in (("train_mae", "навчання", "--"), ("validation_mae", "валідація", "-")):
                ax.plot([row["sources"] for row in series], [row[key] for row in series], line,
                        marker="o", color=COLORS[family], label=f"{LABELS[family]} · {split}")
        ax.set(xlabel="Оригінали у Train", ylabel=f"MAE · {UNITS[target]}")
        ax.legend(fontsize=8)
    save(fig, directory, "01-learning-curves")

    fig, axes = figure("Прогноз і вимірювання на тестовій вибірці", 2)
    together = np.stack((test.observed, *predictions.values()))
    limits = (together.min(axis=(0, 1, 2)), together.max(axis=(0, 1, 2)))
    for (family, estimate), row in zip(predictions.items(), axes, strict=True):
        for index, (target, ax) in enumerate(zip(TARGETS, row, strict=True)):
            actual, predicted = test.observed[..., index].ravel(), estimate[..., index].ravel()
            bounds = [limit[index] for limit in limits]
            ax.scatter(actual, predicted, s=5, alpha=0.19, color=COLORS[family], linewidths=0)
            ax.plot(bounds, bounds, color="#333333", linestyle="--", linewidth=1)
            ax.set(title=LABELS[family], xlabel=f"Вимірювання · {UNITS[target]}",
                   ylabel=f"Прогноз · {UNITS[target]}", xlim=bounds, ylim=bounds)
    save(fig, directory, "02-predicted-vs-observed")

    fig, axes = figure("Розподіл залишків на тестовій вибірці")
    errors = {family: estimate - test.observed for family, estimate in predictions.items()}
    for index, (target, ax) in enumerate(zip(TARGETS, axes, strict=True)):
        bins = np.histogram_bin_edges(np.ravel([value[..., index] for value in errors.values()]), bins=48)
        for family, error in errors.items():
            ax.hist(error[..., index].ravel(), bins=bins, histtype="step", linewidth=1.6,
                    color=COLORS[family], label=LABELS[family])
        ax.axvline(0, color="#555555", linestyle="--")
        ax.set(xlabel=f"Прогноз − вимірювання · {UNITS[target]}", ylabel="Вимірювань")
        ax.legend()
    save(fig, directory, "03-residuals")

    fig, axes = figure("Важливість ознак за перестановками на валідації")
    y = np.arange(len(FEATURES))
    for target, ax in zip(TARGETS, axes, strict=True):
        for offset, (family, values) in zip((-0.18, 0.18), result["permutation_mae"].items(), strict=True):
            ax.barh(y + offset, values[target], height=0.34, color=COLORS[family], label=LABELS[family])
        ax.set(yticks=y, yticklabels=FEATURES, xlabel=f"Приріст MAE · {UNITS[target]}")
        ax.invert_yaxis()
        ax.legend()
    save(fig, directory, "04-permutation-importance")

    comparison_figure(directory, result)
    grid_figure(directory, grid)

    fig, axes = figure("Абсолютна похибка за кодеком і якістю на тесті", 2)
    for (family, error), row in zip(errors.items(), axes, strict=True):
        matrix = abs(error).mean(axis=0).reshape(len(CODECS), len(QUALITIES), len(TARGETS))
        for index, (target, ax) in enumerate(zip(TARGETS, row, strict=True)):
            for codec, values in zip(CODECS, matrix[..., index], strict=True):
                ax.plot(QUALITIES, values, marker="o", label={"WEBP": "WebP"}.get(codec, codec))
            ax.set(title=LABELS[family], xlabel="Параметр якості", xticks=QUALITIES, ylabel=f"MAE · {UNITS[target]}")
            ax.legend(fontsize=8)
    save(fig, directory, "07-codec-quality-errors")

    fig, axes = figure("Абсолютна похибка за характеристиками фрагментів на тесті")
    x = test.features[:, 0, :len(FEATURES) - 2]
    for index, (target, ax) in enumerate(zip(TARGETS, axes, strict=True)):
        for feature in range(x.shape[1]):
            ordered = np.argsort(x[:, feature], kind="stable")
            ranks = np.array_split(ordered, 4)
            for family, error in errors.items():
                values = [abs(error[items, :, index]).mean() for items in ranks]
                ax.plot(feature * 5 + np.arange(4), values, marker="o", color=COLORS[family],
                        label=LABELS[family] if feature == 0 else None)
        ax.set(xticks=5 * np.arange(x.shape[1]) + 1.5, xticklabels=FEATURES[:x.shape[1]],
               ylabel=f"MAE · {UNITS[target]}", xlabel="Чотири квартильні групи зліва направо")
        ax.tick_params(axis="x", labelrotation=25)
        ax.legend()
    save(fig, directory, "08-image-feature-errors")


def comparison_figure(directory, result):
    fig, axes = figure("Порівняння на тесті з 95% груповими інтервалами", 2, 3)
    methods = result["compression"]["methods"]
    descriptors = (("success_rate", "Досягли порога, %", 100), ("mean_bytes", "Середній розмір, байти", 1),
                   ("mean_attempts", "Кодувань на фрагмент", 1),
                   ("mean_excess_bytes_vs_exhaustive", "Надлишок над перебором, байти", 1))
    for ax, (key, title, scale) in zip(axes.flat, descriptors):
        values = {method: (stats[key], stats["ci95"][key]) for method, stats in methods.items()}
        interval_bars(ax, values, title, scale)
    for target, ax in zip(TARGETS, list(axes.flat)[4:], strict=True):
        stats = {family: (values[target]["mae"]["value"], values[target]["mae"]["ci95"])
                 for family, values in result["regression"].items()}
        interval_bars(ax, stats, f"MAE · {UNITS[target]}", 1)
    save(fig, directory, "05-methods-confidence-intervals")


def interval_bars(ax, values, title, scale):
    for index, (method, (value, (low, high))) in enumerate(values.items()):
        ax.bar(index, scale * value, color=COLORS[method], alpha=0.75)
        ax.vlines(index, scale * low, scale * high, color="#242424", linewidth=1.5)
        ax.hlines(np.array([low, high]) * scale, index - 0.08, index + 0.08, color="#242424", linewidth=1.5)
    ax.set(title=title, xticks=list(range(len(values))), xticklabels=[LABELS[method] for method in values])


def grid_figure(directory, grid):
    fig, axes = figure("Вплив гіперпараметрів на RMSE валідації", 2)
    for row, family in zip(axes, ("ridge", "hgb"), strict=True):
        for target, ax in zip(TARGETS, row, strict=True):
            pairs = [(json.loads(item["parameters"]), float(item["rmse"])) for item in grid
                     if item["family"] == family and item["target"] == target]
            if family == "ridge":
                ax.semilogx([p["alpha"] for p, _ in pairs], [rmse for _, rmse in pairs], marker="o")
                ax.set(xlabel="Коефіцієнт регуляризації α")
            else:
                for rate, leaves in sorted({(p["learning_rate"], p["max_leaf_nodes"]) for p, _ in pairs}):
                    series = sorted((p["max_iter"], rmse) for p, rmse in pairs
                                    if (p["learning_rate"], p["max_leaf_nodes"]) == (rate, leaves))
                    ax.plot(*zip(*series), marker="o", label=f"Темп {rate} · листків {leaves}")
                ax.set(xlabel="Ітерації", xticks=[100, 200])
                ax.legend(fontsize=8)
            ax.set(title=LABELS[family], ylabel=f"RMSE · {UNITS[target]}")
    save(fig, directory, "06-hyperparameter-grid")
