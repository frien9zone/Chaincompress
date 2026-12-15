"""Rehearse the public deployment commands on a new isolated Anvil and Kubo."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .common import ROOT, json_text, read_json, run_cli, save_json
from .demo_chain import require
from .demo_scenario import ESTIMATE_STEPS
from .local_demo import run


def rehearsal(run_dir, evidence_dir, chain, ipfs_endpoint):
    log = []
    state_dir = run_dir / "lifecycle"
    state_path = state_dir / "state.json"

    def invoke(phase, *options, status=0):
        args = [
            sys.executable, "-m", "oracle.demo_scenario", phase, "--network", "anvil",
            "--anvil-rpc", chain.endpoint, "--state-dir", str(state_dir), "--ipfs-api", ipfs_endpoint, *options,
        ]
        result = subprocess.run(args, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=120, check=False)
        command = f"{phase} --network anvil {' '.join(options)}"
        line = f"{command.rstrip()}: exit {result.returncode}"
        log.append(line)
        if result.stderr:
            log.append(result.stderr.strip())
        (evidence_dir / "rehearsal.log").write_text("\n".join(log) + "\n", encoding="utf-8", newline="\n")
        print(line, flush=True)
        require(result.returncode == status, f"Unexpected {phase} exit. See rehearsal.log.")
        return json.loads(result.stdout) if result.stdout else result.stderr

    deploy = invoke("deploy")
    seed = invoke("seed")
    early = invoke("demo", "--wait", "0", status=2)
    partial = read_json(state_path)
    require("Storage term ends at" in early and "acceptDeal" in partial["transactions"]
            and "settleDeal" not in partial["transactions"], "Expected safe interruption before settlement")
    demo = invoke("demo", "--warp-anvil")
    complete = read_json(state_path)
    block = chain.web3.eth.block_number
    for phase in ("deploy", "seed", "demo"):
        invoke(phase, "--wait", "0")
    replay = read_json(state_path)
    require(complete["transactions"] == replay["transactions"] and chain.web3.eth.block_number == block,
            "Replay created another local transaction")
    require(set(replay["transactions"]) == dict(ESTIMATE_STEPS).keys(), "Unexpected transaction labels")

    transactions = {
        label: {**{field: value for field, value in item.items() if field != "intent"},
                "intent": {field: value for field, value in item["intent"].items() if field != "data"}}
        for label, item in replay["transactions"].items()
    }
    summary = {"network": replay["network"], "chainId": replay["chainId"], "source": replay["source"],
               "roles": replay["accounts"], **deploy, "seed": seed, "demo": demo,
               "resumedAfterWaiting": True, "replayMinedNewTransactions": False,
               "transactions": transactions}
    save_json(evidence_dir / "transactions.json", summary)
    forecast = invoke("preflight", "--reference", str(evidence_dir / "transactions.json"))
    save_json(evidence_dir / "funding-projection.json", forecast)
    print(json_text({
        "deployed": replay["contracts"], "cid": demo["record"]["cid"],
        "ssim": demo["integrity"]["measuredSsim"], "sizeBytes": demo["record"]["sizeBytes"],
        "deal": demo["deal"], "genuineAccepted": demo["integrity"]["genuine"]["accepted"],
        "tamperedAccepted": demo["integrity"]["tampered"]["accepted"], "auditEvent": demo["auditEvent"],
        "preflightProjectedWei": sum(forecast["projectedRequiredWeiByAddress"].values()),
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()
    require(not args.evidence_dir.exists(), "Use a fresh evidence directory")
    run(args.evidence_dir, lifecycle=rehearsal)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
