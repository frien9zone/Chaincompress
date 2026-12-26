"""Demonstrate the trained HGB on a held-out patch using isolated Anvil and Kubo."""

import argparse
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from PIL import Image
from threadpoolctl import threadpool_limits
from web3 import Web3

from ml.prepare_data import source_splits

from .common import ROOT, digest, require, run_cli, save_json
from .demo_chain import DemoChain, accounts_for, locked_state
from .demo_scenario import ACCEPT_WINDOW, FEE_CAP, RATE, SPEND_CAP, TERM, complete_deal, deploy, source_identity
from .ipfs import Kubo
from .local_demo import run
from .model_oracle import (
    ARTIFACT_SHA256, QualityRejected, process_request, register_hgb, request_id_for,
)
from .oracle_stub import read_file
from .verify_integrity import verify


SOURCE_ID = 809
PIXEL_SHA256 = "9e0d843254c8e92a229600a36f0bd067685d79a6bd39b0facacc9d37bb581afb"


def demo_image(archive_path):
    require(source_splits()[SOURCE_ID] == "test", "The demo patch must be held out of training")
    with ZipFile(archive_path) as archive:
        member = next(name for name in archive.namelist() if name.endswith("/0809.png"))
        with Image.open(BytesIO(archive.read(member))) as image, BytesIO() as output:
            patch = image.convert("RGB").crop((0, 0, 192, 192))
            require(digest(patch.tobytes()).hex() == PIXEL_SHA256, "Demo patch differs from DIV2K test data")
            patch.save(output, format="PNG")
            return output.getvalue()


def complete(chain, kubo, result, work_dir):
    file_id = result["record"]["requestId"]
    genuine = verify(chain, file_id, kubo)
    tampered = work_dir / "tampered.bin"
    content = kubo.get(result["record"]["cid"])
    tampered.write_bytes(bytes((content[0] ^ 1,)) + content[1:])
    changed = verify(chain, file_id, kubo, tampered)
    require(genuine["accepted"] and not changed["accepted"], "File integrity demonstration failed")
    method = result["method"]
    deal = complete_deal(chain, result, genuine, changed, RATE, TERM, ACCEPT_WINDOW, 1, True, scope=method)
    transactions = chain.config["transactions"]
    register_label = f"registerFile.{file_id.hex()}"
    labels = [register_label, *(f"{name}.{method}" for name in ("createDeal", "acceptDeal", "settleDeal", "withdraw", "auditFile"))]
    receipts = {name.split(".")[0]: {field: transactions[name]["receipt"][field]
                for field in ("transactionHash", "status", "blockNumber", "gasUsed", "effectiveGasPrice")} for name in labels}
    return {"record": result["record"], "prediction": {key: result[key] for key in (
                "features", "encodings", "measuredSsim", "predictedSsim", "predictedSizeBytes")},
            "deal": deal["deal"], "creditBeforeWithdrawal": deal["creditBeforeWithdrawal"],
            "creditAfterWithdrawal": deal["creditAfterWithdrawal"], "auditEvent": deal["auditEvent"],
            "integrity": deal["integrity"], "receipts": receipts}


def exercise(run_dir, local, ipfs_endpoint, original, compare):
    chain = DemoChain("anvil", local.endpoint, keystores=None, broadcast=False, confirmations=1, timeout=15)
    accounts = accounts_for(chain, None)
    source = {**source_identity(), "hgbArtifactSha256": ARTIFACT_SHA256}
    kubo = Kubo(ipfs_endpoint)
    with locked_state(run_dir / "lr3") as path:
        chain.configure(path, source, accounts, FEE_CAP, SPEND_CAP)
        deployment = deploy(chain)
        bundle, registration = register_hgb(chain)
        adaptive = process_request(chain, kubo, bundle, original)
        before = chain.web3.eth.block_number
        # Open the journal in a new client to exercise restart recovery.
        chain = DemoChain("anvil", local.endpoint, keystores=None, broadcast=False, confirmations=1, timeout=15)
        chain.configure(path, source, accounts, FEE_CAP, SPEND_CAP)
        replay = process_request(chain, kubo, bundle, original)
        require(replay["replayed"] and replay["receipt"] is None and replay["record"] == adaptive["record"]
                and chain.web3.eth.block_number == before, "Replayed request changed the registration")

        negative_id = request_id_for(accounts["owner"], digest(original), 10_000, "hgb")
        try:
            process_request(chain, kubo, bundle, original, 10_000)
        except QualityRejected as exc:
            negative = {"minSsim": 10_000, "encodings": exc.attempts, "requestId": Web3.to_hex(negative_id)}
        else:
            raise RuntimeError("The negative control unexpectedly reached SSIM 1.0")
        registry = chain.contract("FileRegistry")
        require(read_file(registry, negative_id, missing_ok=True) is None and chain.web3.eth.block_number == before,
                "Rejected content reached FileRegistry")
        negative.update({"registered": False, "newBlocks": 0})

        methods = {"hgb": complete(chain, kubo, adaptive, run_dir)}
        if compare:
            try:
                baseline = process_request(chain, kubo, bundle, original, method="jpeg85")
            except QualityRejected as exc:
                methods["jpeg85"] = {"registered": False, "reason": str(exc), "encodings": exc.attempts}
            else:
                methods["jpeg85"] = complete(chain, kubo, baseline, run_dir)
        return {"chainId": chain.chain_id, "kuboVersion": kubo.version(), "deployment": deployment,
                "input": {"dataset": "DIV2K Validation HR", "split": "test", "original": "0809.png",
                          "patch": [0, 0, 192, 192], "pixelSha256": PIXEL_SHA256, "pngSha256": digest(original)},
                "model": registration, "replay": {"sameMetadata": True, "newBlocks": 0},
                "rejected": negative, "methods": methods}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "data/raw/DIV2K_valid_HR.zip")
    parser.add_argument("--compare-jpeg85", action="store_true")
    parser.add_argument("--evidence", type=Path, help="Optional path for the compact experiment JSON")
    args = parser.parse_args()
    original = demo_image(args.archive)

    def lifecycle(run_dir, evidence_dir, local, ipfs_endpoint):
        evidence = exercise(run_dir, local, ipfs_endpoint, original, args.compare_jpeg85)
        path = args.evidence or evidence_dir / "model-demo.json"
        save_json(path, evidence)
        print(f"HGB demonstration complete. Evidence: {path}")

    with threadpool_limits(limits=1):
        run(None, lifecycle=lifecycle, genesis_timestamp=1_800_000_000)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
