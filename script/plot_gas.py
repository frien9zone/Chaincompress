"""Verify benchmark comparability and render the Ukrainian gas tables and figures."""

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter


STAGES = ("before", "after-opt1", "after-opt2")
LEGEND = ("До оптимізації", "Після оптимізації 1", "Після оптимізацій 1 і 2")
COLORS = ("#334d66", "#377e94", "#efa935")
GROUP_LABELS = {
    "deployments": "Розгортання",
    "setup": "Налаштування й модель",
    "mainScenario": "Основний сценарій",
    "registerAndCreate": "Реєстрація та угода",
    "refundScenario": "Сценарій повернення",
}

FUNCTION_LABELS = {
    "registerModel": "ModelAudit.registerModel",
    "deactivateModel": "ModelAudit.setActive(false)",
    "activateModel": "ModelAudit.setActive(true)",
    "recordAuditDirect": "ModelAudit.recordAudit напряму",
    "registerFile": "FileRegistry.registerFile",
    "auditFile": "FileRegistry.auditFile",
    "replaceOracle": "FileRegistry.replaceOracle",
    "replaceVacantOracle": "FileRegistry.replaceOracle (вакансія)",
    "renounceOracleRole": "FileRegistry.renounceRole (оракул)",
    "createDeal": "StorageDeal.createDeal",
    "acceptDeal": "StorageDeal.acceptDeal",
    "settleDeal": "StorageDeal.settleDeal (перший кредит)",
    "finishSettleCredit2": "StorageDeal.settleDeal (наявний кредит)",
    "refundExpired": "StorageDeal.refundExpired (перший кредит)",
    "finishRefundCredit2": "StorageDeal.refundExpired (наявний кредит)",
    "withdrawProvider": "StorageDeal.withdraw (провайдер)",
    "withdrawOwner": "StorageDeal.withdraw (власник)",
    "FileRegistry.pause": "FileRegistry.pause",
    "FileRegistry.unpause": "FileRegistry.unpause",
    "StorageDeal.pause": "StorageDeal.pause",
    "StorageDeal.unpause": "StorageDeal.unpause",
}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify_inputs(stages):
    baseline = stages[0]
    for data in stages[1:]:
        for key in ("genesisTimestamp", "record", "measuredSsim", "cidLength", "groups"):
            if baseline[key] != data[key]:
                raise ValueError(f"{data['stage']} changed comparison input {key}")
        for key in ("fileId", "owner", "provider", "rateWeiPerByte", "termSeconds", "acceptanceWindowSeconds"):
            if baseline["scenario"][key] != data["scenario"][key]:
                raise ValueError(f"{data['stage']} changed deal parameter {key}")
        for group, keys in (
            ("main", ("dealId", "acceptBy", "endsAt", "settledAt", "finalStatus")),
            ("refund", ("dealId", "acceptBy", "refundedAt", "finalStatus")),
        ):
            for key in keys:
                if baseline["scenario"][group][key] != data["scenario"][group][key]:
                    raise ValueError(f"{data['stage']} changed {group} scenario input {key}")
        for key in ("chainId", "contracts", "accounts", "modelId", "genesisHash"):
            if baseline["deployment"][key] != data["deployment"][key]:
                raise ValueError(f"{data['stage']} changed deployment field {key}")
        for contract, build in baseline["build"].items():
            for key in ("compiler", "evm", "optimizer", "viaIR"):
                if build[key] != data["build"][contract][key]:
                    raise ValueError(f"{data['stage']} changed {contract} compiler setting {key}")
        if list(baseline["gas"]) != list(data["gas"]):
            raise ValueError(f"{data['stage']} changed the benchmark order")
        for key, original in baseline["gas"].items():
            fields = ("status", "blockNumber", "from", "to")
            if any(original[field] != data["gas"][key][field] for field in fields):
                raise ValueError(f"{data['stage']} changed transaction context for {key}")


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(columns)
        writer.writerows(rows)


def write_tables(evidence, stages, quote):
    before, opt1, opt2 = stages
    deploy_keys = before["groups"]["deployments"]

    def savings(previous, current):
        return f"{(previous - current) / previous * 100:.2f}"

    def measure(name):
        start, first, final = (data["gas"][name]["gasUsed"] for data in stages)
        return (
            name, before["gas"][name]["status"], start, first, final,
            start - first, savings(start, first), first - final, savings(first, final),
            start - final, savings(start, final),
        )

    columns = (
        "operation", "status", "beforeGas", "afterOpt1Gas", "afterOpt2Gas",
        "opt1SavedGas", "opt1SavedPct", "opt2SavedGas", "opt2SavedPct", "totalSavedGas", "totalSavedPct",
    )
    write_csv(evidence / "deployment-gas.csv", columns, (measure(name) for name in deploy_keys))
    for status, filename in ((1, "gas-comparison.csv"), (0, "gas-reverted.csv")):
        write_csv(evidence / filename, columns, (
            measure(name) for name, tx in before["gas"].items() if name not in deploy_keys and tx["status"] == status
        ))

    write_csv(evidence / "scenario-costs.csv", ("stage", "scenario", "gasUsed", "priceGwei", "feeEth", "feeUsd"), (
        (stage["stage"], group, gas, price, f"{fee:.9f}", f"{fee * quote:.6f}")
        for stage in stages for group, gas in stage["totals"].items()
        for price in (10, 50)
        for fee in (Decimal(gas * price).scaleb(-9),)
    ))


def draw_functions(figures, stages, names, title, filename):
    height = 0.26
    figure, axis = plt.subplots(figsize=(11.5, max(4.5, 0.39 * len(names) + 1.65)), layout="constrained")
    for index, (data, label, color) in enumerate(zip(stages, LEGEND, COLORS)):
        values = [data["gas"][name]["gasUsed"] for name in names]
        bars = axis.barh(
            [row + (index - 1) * height for row in range(len(names))],
            values, height=height, label=label, color=color,
        )
        axis.bar_label(bars, labels=[f"{value:,}".replace(",", " ") for value in values], padding=3, fontsize=7)
    axis.set_yticks(range(len(names)), labels=[FUNCTION_LABELS.get(name, name) for name in names], fontsize=9)
    axis.invert_yaxis()
    axis.set_title(title, loc="left", fontweight="bold", pad=36)
    axis.legend(loc="lower left", bbox_to_anchor=(0, 1.005), ncols=3, frameon=False, borderaxespad=0)
    axis.set_xlabel("Фактично використаний газ, одиниці")
    axis.set_xlim(0, axis.get_xlim()[1] * 1.09)
    axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}".replace(",", " ")))
    axis.grid(axis="x", alpha=0.25)
    axis.set_axisbelow(True)
    figure.savefig(figures / filename, dpi=220)
    plt.close(figure)


def draw_costs(figures, stages, quote):
    figure, axis = plt.subplots(figsize=(8, 4), layout="constrained")
    for index, (label, color, data) in enumerate(zip(LEGEND, COLORS, stages)):
        gas = data["totals"]["mainScenario"]
        costs = [float(Decimal(gas * price).scaleb(-9) * quote) for price in (10, 50)]
        bars = axis.bar([group + (index - 1) * 0.25 for group in range(2)], costs, width=0.25, color=color, label=label)
        axis.bar_label(bars, labels=[f"{cost:.2f}".replace(".", ",") for cost in costs], padding=3)
    axis.set_xticks(range(2), ("10 Gwei", "50 Gwei"))
    axis.set_ylabel("Мережева комісія, USD")
    axis.set_title("Розрахункова вартість основного сценарію", loc="left", fontweight="bold", pad=34)
    axis.legend(loc="lower left", bbox_to_anchor=(0, 1.005), ncols=3, frameon=False, borderaxespad=0)
    axis.set_ylim(0, axis.get_ylim()[1] * 1.13)
    axis.grid(axis="y", alpha=0.25)
    axis.set_axisbelow(True)
    figure.savefig(figures / "scenario-cost.png", dpi=220)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=Path("docs/lr2/evidence/gas"))
    parser.add_argument("--figures-dir", type=Path, default=Path("docs/lr2/figures/gas"))
    args = parser.parse_args()
    stages = [load_json(args.evidence_dir / f"gas-{stage}.json") for stage in STAGES]
    verify_inputs(stages)
    price_data = load_json(args.evidence_dir / "eth-usd-coinbase.json")["data"]
    if price_data["base"] != "ETH" or price_data["currency"] != "USD":
        raise ValueError("The quote must describe ETH/USD")
    quote = Decimal(price_data["amount"])
    args.figures_dir.mkdir(parents=True, exist_ok=True)
    write_tables(args.evidence_dir, stages, quote)
    roles = tuple(
        name for name, tx in stages[0]["gas"].items() if tx["status"] == 1
        and "." in name and "Role" in name and "regrant" not in name
    )
    draw_functions(args.figures_dir, stages, tuple(FUNCTION_LABELS), "Газ операцій ChainCompress", "gas-functions.png")
    draw_functions(args.figures_dir, stages, roles, "Газ керування ролями", "gas-role-management.png")
    draw_costs(args.figures_dir, stages, quote)


if __name__ == "__main__":
    main()
