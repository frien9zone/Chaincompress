"""Measure HGB and JPEG 85 from the same Anvil state for held-out DIV2K patches."""

import argparse
import csv
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path, PurePosixPath
from statistics import mean, median
from zipfile import ZipFile

from PIL import Image
from threadpoolctl import threadpool_limits
from web3 import Web3

from ml.prepare_data import PATCH_SIZE, file_sha256, source_splits

from .common import ROOT, digest, require, run_cli, save_json
from .demo_chain import DemoChain, accounts_for, locked_state
from .demo_scenario import ACCEPT_WINDOW, FEE_CAP, RATE, SPEND_CAP, TERM, deal_record, deploy, event, source_identity
from .ipfs import Kubo
from .local_demo import run
from .model_oracle import (
    ARTIFACT_SHA256, MODEL_ID, VERSION, QualityRejected, _register_saved, prepare_request,
    register_hgb, retry_network, use_test_signer,
)


METHODS = ("hgb", "jpeg85")
MIN_SSIM = 9500
GAS_LIMIT_N08 = 450_000
REFERENCE = "0809_0_0"
SELECTION_RULE = "First recorded Test crop per source in coordinate order (patch_y, patch_x); sources sorted numerically."
METRICS = ("sizeBytes", "ssim", "storageWei", "registerFileGas", "createDealGas", "totalGas")


def select_patches(rows, source_ids):
    """Use split membership and coordinates only, regardless of CSV row/codec order."""
    patches = {}
    for row in rows:
        if row["split"] != "test":
            continue
        source, x, y = (int(row[key]) for key in ("source_id", "patch_x", "patch_y"))
        patch_id = row["patch_id"]
        require(patch_id == f"{source:04d}_{x}_{y}", "Patch ID and coordinates disagree")
        info = {"sourceId": source, "patchId": patch_id, "x": x, "y": y, "pixelSha256": row["pixel_sha256"]}
        require(patches.setdefault(patch_id, info) == info, "Repeated crop metadata disagrees")

    require({item["sourceId"] for item in patches.values()} == set(source_ids), "Test source membership differs")
    ordered = sorted(patches.values(), key=lambda item: (item["sourceId"], item["y"], item["x"]))
    first = {}
    for item in ordered:
        first.setdefault(item["sourceId"], item)
    selected = [{**item, "inSample": True} for item in first.values()]
    if all(item["patchId"] != REFERENCE for item in selected):
        require(REFERENCE in patches, "The historical reference crop is missing from Test")
        selected.append({**patches[REFERENCE], "inSample": False})
    return selected


def load_selection(measurements):
    manifest_path = measurements.parent / "lr3/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    require(file_sha256(measurements) == manifest["measurements_sha256"], "Measurements do not match the LR3 manifest")
    test_sources = manifest["splits"]["test"]["source_ids"]
    require(len(test_sources) == 15 and set(test_sources) == {s for s, split in source_splits().items() if split == "test"},
            "Expected the 15 agreed DIV2K Test sources")
    with measurements.open(newline="", encoding="utf-8-sig") as stream:
        selected = select_patches(csv.DictReader(stream), test_sources)
    return manifest, selected


def original_png(archive, member, spec):
    x, y = spec["x"], spec["y"]
    with Image.open(BytesIO(archive.read(member))) as image, BytesIO() as output:
        patch = image.convert("RGB").crop((x, y, x + PATCH_SIZE, y + PATCH_SIZE))
        require(digest(patch.tobytes()).hex() == spec["pixelSha256"], "Crop pixels differ from the Test measurements")
        patch.save(output, format="PNG")
        return output.getvalue()


def rpc(chain, method, params=()):
    response = chain.web3.provider.make_request(method, list(params))
    require("result" in response and "error" not in response, f"Anvil rejected {method}")
    return response["result"]


def head(chain):
    chain.check_network()
    latest = chain.latest()
    return {name: latest[name] for name in ("hash", "stateRoot", "number", "timestamp", "baseFeePerGas")}


def receipt_metrics(chain, receipt):
    require(receipt["status"] == 1, "A measured transaction reverted")
    transaction = chain.web3.eth.get_transaction(receipt["transactionHash"])
    data = Web3.to_bytes(hexstr=transaction["input"]) if isinstance(transaction["input"], str) else transaction["input"]
    zero = data.count(0)
    nonzero = len(data) - zero
    tokens = zero + 4 * nonzero
    floor = 21_000 + 10 * tokens
    return {"hash": receipt["transactionHash"], "block": receipt["blockNumber"],
            "timestamp": chain.web3.eth.get_block(receipt["blockNumber"])["timestamp"],
            "status": receipt["status"], "gasUsed": receipt["gasUsed"],
            "calldataZeroBytes": zero, "calldataNonzeroBytes": nonzero, "calldataFloorGas": floor,
            "executionGasNet": receipt["gasUsed"] - 21_000 - 4 * tokens if receipt["gasUsed"] > floor else None}


def measured_branch(chain, kubo, prepared, cached, baseline, clean_journal):
    require(head(chain) == baseline, "The branch does not start from the original state root and block")
    snapshot = rpc(chain, "evm_snapshot")
    try:
        rpc(chain, "evm_setNextBlockTimestamp", (baseline["timestamp"] + 1,))
        registration = retry_network(lambda: _register_saved(chain, kubo, prepared, cached))
        require(registration["receipt"] is not None, "Missing fresh registerFile receipt")
        record = registration["record"]
        storage = chain.contract("StorageDeal")
        accounts = chain.config["accounts"]
        amount = record["sizeBytes"] * RATE
        accept_by = baseline["timestamp"] + ACCEPT_WINDOW
        rpc(chain, "evm_setNextBlockTimestamp", (baseline["timestamp"] + 2,))
        create = storage.functions.createDeal(record["requestId"], accounts["provider"], RATE, TERM, accept_by)
        created = chain.transact(create, accounts["owner"], value=amount)
        event(created, storage.events.DealCreated, {"dealId": 1, "fileId": record["requestId"],
                                                   "provider": accounts["provider"], "amount": amount})
        deal = deal_record(chain, storage, 1)
        require(all(deal[key] == expected for key, expected in {
            "amount": amount, "rate": RATE, "term": TERM, "acceptBy": accept_by, "status": 0,
        }.items()), "Unexpected stored deal terms")
        receipts = {"registerFile": receipt_metrics(chain, registration["receipt"]), "createDeal": receipt_metrics(chain, created)}
        for offset, receipt in enumerate(receipts.values(), 1):
            require(receipt["block"] == baseline["number"] + offset and receipt["timestamp"] == baseline["timestamp"] + offset,
                    "Branch blocks or timestamps do not match the declared baseline")
        register_gas, deal_gas = (receipt["gasUsed"] for receipt in receipts.values())
        cid_len = len(record["cid"].encode("ascii"))
        total = register_gas + deal_gas
        return {"storageWei": amount, "registerFileGas": register_gas, "createDealGas": deal_gas, "totalGas": total,
                "cid": record["cid"], "cidAsciiLength": cid_len, "n08Pass": cid_len <= 100 and total <= GAS_LIMIT_N08,
                "dealId": deal["dealId"], "receipts": receipts}
    finally:
        require(rpc(chain, "evm_revert", (snapshot,)) is True, "Anvil did not restore the snapshot")
        require(head(chain) == baseline, "Snapshot did not restore the baseline block and state root")
        chain.config = deepcopy(clean_journal)
        chain.save()


def run_patch(chain, kubo, bundle, original, path, baseline, journal):
    methods = {}
    candidates = {}
    for method in METHODS:
        try:
            content, prepared = prepare_request(bundle, original, chain.config["accounts"]["owner"], MIN_SSIM, method)
        except QualityRejected as exc:
            methods[method] = {"metThreshold": False, "encodings": exc.attempts}
        else:
            record = prepared["record"]
            methods[method] = {"metThreshold": True, "encodings": prepared["encodings"], "sizeBytes": len(content),
                               "ssim": prepared["measuredSsim"], "codec": record["codec"], "quality": record["quality"]}
            candidates[method] = (content, prepared)
    if len(candidates) == 2:
        for method, (content, prepared) in candidates.items():
            cached = path / f"{prepared['record']['requestId']}.bin"
            cached.write_bytes(content)
            methods[method].update(measured_branch(chain, kubo, prepared, cached, baseline, journal))
    return methods


def summarize(rows):
    sample = [item for item in rows if item["inSample"]]
    pairs = [item["methods"] for item in sample if all(m["metThreshold"] for m in item["methods"].values())]
    summary = {"sampleCount": len(sample), "pairCount": len(pairs), "failedSsim": {
        name: sum(not item["methods"][name]["metThreshold"] for item in sample) for name in METHODS},
        "n08": {name: {"passes": sum(p[name]["n08Pass"] for p in pairs),
                        "maxGas": max((p[name]["totalGas"] for p in pairs), default=None)} for name in METHODS}, "metrics": {}}
    for key in METRICS if pairs else ():
        hgb, jpeg = ([pair[method][key] for pair in pairs] for method in METHODS)
        delta = [a - b for a, b in zip(hgb, jpeg, strict=True)]
        summary["metrics"][key] = {"hgbMean": mean(hgb), "hgbMedian": median(hgb), "jpeg85Mean": mean(jpeg),
                                    "jpeg85Median": median(jpeg), "meanDelta": mean(delta), "medianDelta": median(delta),
                                    "relativeDiffPct": 100 * sum(delta) / sum(jpeg)}
    return summary


def plot(rows, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    rows = [item for item in rows if item["inSample"] and "totalGas" in item["methods"]["hgb"]]
    labels = [str(item["sourceId"]).zfill(4) for item in rows]
    x = np.arange(len(labels))
    colors = {"hgb": "#00689D", "jpeg85": "#AD5124"}
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.6), layout="constrained")
    fig.suptitle(f"Парне порівняння HGB і JPEG 85 в Anvil · {len(rows)} пар із тестової вибірки", fontweight="bold")
    for ax, metric, scale, unit in zip(axes.flat, ("sizeBytes", "storageWei", "totalGas"), (1, 10**12, 1),
                                       ("Розмір, Б", "Оплата зберігання, 10¹² wei", "registerFile + createDeal, gas")):
        for method, offset, label in (("hgb", -0.18, "HGB"), ("jpeg85", 0.18, "JPEG 85")):
            values = [item["methods"][method][metric] / scale for item in rows]
            if metric == "totalGas":
                ax.scatter(x + offset, values, color=colors[method], label=label)
            else:
                ax.bar(x + offset, values, width=0.34, color=colors[method], label=label)
        if metric == "totalGas":
            ax.axhline(GAS_LIMIT_N08, color="#616161", linestyle="--", label="Ліміт N08")
            ax.ticklabel_format(axis="y", style="plain", useOffset=False)
        ax.set_ylabel(unit)
        ax.legend(fontsize=8, loc="best")
    delta_ax = axes[1, 1]
    for metric, marker, name in (("registerFileGas", "o", "registerFile"), ("createDealGas", "s", "createDeal"),
                                  ("totalGas", "D", "Сума")):
        delta = [item["methods"]["hgb"][metric] - item["methods"]["jpeg85"][metric] for item in rows]
        delta_ax.plot(x, delta, marker=marker, markersize=4, label=name)
    delta_ax.axhline(0, color="#616161", linewidth=0.8)
    delta_ax.set_ylabel("Різниця HGB − JPEG 85, gas")
    delta_ax.legend(fontsize=8)
    for ax in axes.flat:
        ax.set(xticks=x, xticklabels=labels, xlabel="Вихідне зображення DIV2K")
        ax.tick_params(axis="x", labelrotation=35, labelsize=9)
        ax.grid(axis="y", alpha=0.22)
        ax.set_axisbelow(True)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measurements", type=Path, default=ROOT / "data/processed/div2k_measurements.csv")
    parser.add_argument("--archive", type=Path, default=ROOT / "data/raw/DIV2K_valid_HR.zip")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/lr3/results/paired-gas.json")
    parser.add_argument("--figure", type=Path, default=ROOT / "docs/lr3/figures/paired-gas.png")
    parser.add_argument("--selection-only", action="store_true")
    args = parser.parse_args()
    manifest, selection = load_selection(args.measurements)
    print(SELECTION_RULE)
    print("Selected:", ", ".join(item["patchId"] for item in selection), flush=True)
    if args.selection_only:
        return
    require(file_sha256(args.archive) == manifest["archive_sha256"], "DIV2K archive differs from the original dataset")

    def lifecycle(run_dir, _evidence, local, ipfs_endpoint):
        chain = DemoChain("anvil", local.endpoint, keystores=None, broadcast=False, confirmations=1, timeout=15)
        kubo = Kubo(ipfs_endpoint)
        accounts = accounts_for(chain, None)
        identity = {**source_identity(), "hgbArtifactSha256": ARTIFACT_SHA256}
        with locked_state(run_dir / "paired") as path, ZipFile(args.archive) as archive:
            chain.configure(path, identity, accounts, FEE_CAP, SPEND_CAP)
            use_test_signer(chain)
            deployment = deploy(chain)
            bundle, _ = register_hgb(chain)
            baseline, journal = head(chain), deepcopy(chain.config)
            members = {PurePosixPath(name).name: name for name in archive.namelist() if name.endswith(".png")}
            rows = []
            for spec in selection:
                original = original_png(archive, members[f"{spec['sourceId']:04d}.png"], spec)
                methods = run_patch(chain, kubo, bundle, original, path.parent, baseline, journal)
                pair = "totalGas" in methods["hgb"]
                delta = {key: methods["hgb"][key] - methods["jpeg85"][key] for key in METRICS} if pair else None
                rows.append({**spec, "originalSha256": digest(original), "methods": methods, "deltaHgbMinusJpeg85": delta})
            result = {"network": "anvil", "chainId": chain.chain_id, "hardfork": "prague", "kuboVersion": kubo.version(),
                      "selectionRule": SELECTION_RULE, "measurementsSha256": manifest["measurements_sha256"],
                      "archiveSha256": manifest["archive_sha256"], "baseline": baseline, "accounts": accounts,
                      "deployment": deployment["deployments"], "source": identity, "modelId": MODEL_ID, "modelVersion": VERSION,
                      "artifactSha256": ARTIFACT_SHA256, "rateWeiPerByte": RATE, "termSeconds": TERM, "minSsim": MIN_SSIM,
                      "acceptWindowSeconds": ACCEPT_WINDOW, "n08GasLimit": GAS_LIMIT_N08,
                      "branchRestoresVerified": 2 * sum(item["deltaHgbMinusJpeg85"] is not None for item in rows),
                      "rows": rows, "summary": summarize(rows)}
            save_json(args.output, result)
            plot(rows, args.figure)
            print(f"Measured {result['summary']['pairCount']} qualifying pairs; results: {args.output}")

    with threadpool_limits(limits=1):
        run(None, lifecycle=lifecycle, genesis_timestamp=1_800_000_000)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
