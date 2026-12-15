"""Run an isolated Anvil and Kubo demonstration and save public evidence."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from web3 import Web3

from .common import FIXTURES, LOCAL_STATE, ROOT, DemoError, digest, read_payload, run_cli, save_json
from .deploy_local import ANVIL_CHAIN_ID, LocalChain, deploy
from .images import StubModel
from .ipfs import Kubo
from .oracle_stub import read_file, register


KUBO_VERSION = "0.36.0"


def _ports():
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return tuple(sock.getsockname()[1] for sock in sockets)


def _command(args, *, env=None, expected=0, timeout=30):
    try:
        result = subprocess.run(
            args, cwd=ROOT, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise DemoError(f"Command timed out: {Path(args[0]).name} {args[1]}") from exc
    if result.returncode != expected:
        raise DemoError(f"{Path(args[0]).name} {args[1]} exited {result.returncode}: {result.stderr.strip()[:500]}")
    return result.stdout.strip()


def _start(stack, args, log_path, env, note, name, graceful=None):
    log = stack.enter_context(log_path.open("wb"))
    process = subprocess.Popen(
        args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )

    def stop():
        if process.poll() is None and graceful is not None:
            try:
                graceful()
                process.wait(timeout=5)
            except (DemoError, OSError, subprocess.TimeoutExpired):
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        note(f"{name} stopped (PID {process.pid})")

    stack.callback(stop)
    return process


def _ready(process, probe, label, log_path):
    deadline = time.monotonic() + 15
    last_error = None
    while time.monotonic() < deadline and process.poll() is None:
        try:
            return probe()
        except DemoError as exc:
            last_error = exc
            time.sleep(0.2)
    raise DemoError(f"{label} failed to start. Local log: {log_path}. Last RPC error: {last_error}")


def _integrity_cli(config_path, file_id, ipfs_endpoint, tampered_path=None):
    args = [
        sys.executable, "-m", "oracle.verify_integrity", Web3.to_hex(file_id),
        "--config", str(config_path), "--ipfs-api", ipfs_endpoint,
    ]
    expected_exit = 0
    if tampered_path is not None:
        args.extend(("--received-file", str(tampered_path)))
        expected_exit = 1
    output = _command(args, expected=expected_exit)
    headline, payload = output.split("\n", 1)
    return headline, {"exitCode": expected_exit, **json.loads(payload)}


@contextmanager
def _local_nodes(run_dir, note, *, accounts, genesis_timestamp):
    ipfs = shutil.which("ipfs")
    anvil = shutil.which("anvil")
    if not ipfs or not anvil:
        raise DemoError("ipfs and anvil must be available on PATH")
    rpc_port, api_port, gateway_port = _ports()
    endpoint = f"http://127.0.0.1:{rpc_port}"
    ipfs_endpoint = f"http://127.0.0.1:{api_port}"
    ipfs_env = {**os.environ, "IPFS_PATH": str(run_dir / "ipfs")}
    _command([ipfs, "init", "--profile=server"], env=ipfs_env)
    for key, value in (
        ("Addresses.API", f"/ip4/127.0.0.1/tcp/{api_port}"),
        ("Addresses.Gateway", f"/ip4/127.0.0.1/tcp/{gateway_port}"),
        ("Addresses.Swarm", []),
        ("Bootstrap", []),
    ):
        _command([ipfs, "config", "--json", key, json.dumps(value)], env=ipfs_env)
    peer_id = _command([ipfs, "config", "Identity.PeerID"], env=ipfs_env)
    kubo = Kubo(ipfs_endpoint, timeout=2)
    chain = LocalChain(endpoint)
    kubo_owned = False

    def stop_kubo():
        if kubo_owned:
            _command([ipfs, "shutdown"], env=ipfs_env, timeout=6)

    with ExitStack() as stack:
        kubo_log = run_dir / "kubo.log"
        kubo_process = _start(stack, [ipfs, "daemon", "--offline"], kubo_log, ipfs_env, note, "Kubo", stop_kubo)
        if _ready(kubo_process, kubo.peer_id, "Kubo", kubo_log) != peer_id:
            raise DemoError("The IPFS endpoint did not belong to the isolated node")
        kubo_owned = True
        version = kubo.version()
        if version != KUBO_VERSION:
            raise DemoError(f"Expected Kubo {KUBO_VERSION}, found {version}")
        note(f"Kubo {version} offline on {ipfs_endpoint}, gateway http://127.0.0.1:{gateway_port}, PID {kubo_process.pid}")

        anvil_log = run_dir / "anvil.log"
        anvil_args = [
            anvil, "--host", "127.0.0.1", "--port", str(rpc_port), "--chain-id", str(ANVIL_CHAIN_ID),
            "--hardfork", "prague", "--accounts", str(accounts), "--quiet",
        ]
        if genesis_timestamp is not None:
            anvil_args.extend(("--timestamp", str(genesis_timestamp), "--block-base-fee-per-gas", "1000000000"))
        anvil_process = _start(stack, anvil_args, anvil_log, os.environ, note, "Anvil")
        _ready(anvil_process, chain.check_network, "Anvil", anvil_log)
        if genesis_timestamp is not None:
            response = chain.web3.provider.make_request("anvil_setBlockTimestampInterval", [1])
            if "error" in response:
                raise DemoError(f"Could not fix the Anvil block timestamp interval: {response['error']}")
        note(f"{chain.web3.client_version} chain {ANVIL_CHAIN_ID} on {endpoint}, PID {anvil_process.pid}")
        yield chain, kubo, ipfs_endpoint, gateway_port


def _run_local_demo(run_dir, evidence_dir, chain, kubo, ipfs_endpoint, gateway_port, note, exercise):
    config_path = run_dir / "deployment.json"
    model_path = FIXTURES / "stub-model.json"
    deployment, receipts = deploy(chain, StubModel.load(model_path), config_path)
    for name, address in deployment["contracts"].items():
        note(f"Deployed {name}: {address}")
    note(f"Registered stub model: {deployment['modelId']} artifact SHA-256 {deployment['modelArtifactHash']}")

    inputs = (FIXTURES / "original.png", FIXTURES / "compressed.jpg", FIXTURES / "compression.json", model_path)
    result = register(chain, kubo, *inputs)
    if result["status"] != "registered":
        raise DemoError("Expected a new registration on the fresh Anvil chain")
    record = result["record"]
    file_id = record["requestId"]
    receipts["registerFile"] = result["receipt"]
    note(f"FileRegistry.registerFile status=1 tx={Web3.to_hex(result['receipt']['transactionHash'])}")
    note(f"fileId={Web3.to_hex(file_id)} CID={record['cid']} pinned={kubo.is_pinned(record['cid'])}")
    note(f"original SHA-256={record['originalHash'].hex()} compressed SHA-256={record['compressedHash'].hex()}")
    note(f"Measured SSIM={result['measuredSsim']:.12f}, actualSsim={record['actualSsim']}, sizeBytes={record['sizeBytes']}")
    note(f"Stub predictions predictedSsim={record['predictedSsim']}, predictedSizeBytes={record['predictedSizeBytes']}")

    block_before = chain.web3.eth.block_number
    retry = register(chain, kubo, *inputs, request_id=file_id)
    if retry["status"] != "already_registered" or retry["receipt"] is not None:
        raise DemoError("Repeated requestId unexpectedly produced a registration transaction")
    note("Repeated requestId: existing record verified, no second transaction")

    accepted_text, genuine = _integrity_cli(config_path, file_id, ipfs_endpoint)
    rejected_text, tampered = _integrity_cli(config_path, file_id, ipfs_endpoint, FIXTURES / "tampered.jpg")
    note(f"{accepted_text} (exit 0) SHA-256={genuine['actualSha256']}")
    note(f"{rejected_text} (exit 1) SHA-256={tampered['actualSha256']}")

    registry = chain.contract("FileRegistry")
    if not (
        genuine["accepted"] is True and tampered["accepted"] is False
        and genuine["fileId"] == tampered["fileId"] == Web3.to_hex(file_id)
        and genuine["expectedSha256"] == tampered["expectedSha256"] == Web3.to_hex(record["compressedHash"])
        and genuine["cid"] == tampered["cid"] == record["cid"]
        and chain.web3.eth.block_number == block_before and read_file(registry, file_id) == record
    ):
        raise DemoError("Integrity scenarios or on-chain immutability verification failed")

    exercise_result = exercise(chain, record, receipts, note) if exercise else None
    audit_evidence = {
        "fileId": file_id, "modelId": record["modelId"], "compressedHash": record["compressedHash"],
        "measuredSsim": result["measuredSsim"], "score": record["actualSsim"],
        "genuineAccepted": True, "tamperedAccepted": False,
    }
    audit_path = run_dir / "audit-evidence.json"
    save_json(audit_path, audit_evidence)
    evidence_hash = digest(read_payload(audit_path))
    auditor = deployment["accounts"]["auditor"]
    receipt = chain.transact(registry.functions.auditFile(file_id, record["actualSsim"], evidence_hash), auditor)
    event = chain.contract("ModelAudit").events.QualityAudited().process_receipt(receipt)
    expected_audit = {
        "fileId": file_id, "modelId": record["modelId"], "auditor": auditor,
        "score": record["actualSsim"], "evidenceHash": evidence_hash,
    }
    if len(event) != 1 or event[0]["args"] != expected_audit:
        raise DemoError("Audit receipt does not contain the expected QualityAudited event")
    receipts["auditFile"] = receipt
    note(f"ModelAudit.QualityAudited status=1 tx={Web3.to_hex(receipt['transactionHash'])}")

    save_json(evidence_dir / "deployment.json", deployment)
    save_json(evidence_dir / "receipts.json", receipts)
    save_json(evidence_dir / "file-record.json", record)
    save_json(evidence_dir / "integrity-results.json", {
        "kuboVersion": KUBO_VERSION, "ipfsApi": ipfs_endpoint, "gateway": f"http://127.0.0.1:{gateway_port}",
        "measuredSsim": result["measuredSsim"], "predictionSource": result["predictionSource"],
        "genuine": genuine, "tampered": tampered, "repeatedRegistration": retry["status"],
        "auditEvent": expected_audit,
    })
    shutil.copyfile(audit_path, evidence_dir / "audit-evidence.json")
    return deployment, result, receipts, exercise_result


def run(evidence_dir, *, exercise=None, genesis_timestamp=None, lifecycle=None):
    LOCAL_STATE.mkdir(exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=LOCAL_STATE))
    evidence_dir = evidence_dir or run_dir / "evidence"
    notes = []

    def note(message):
        notes.append(message)
        print(message, flush=True)

    if lifecycle:
        evidence_dir.mkdir(parents=True, exist_ok=True)
    try:
        accounts = 6 if exercise or lifecycle else 4
        with _local_nodes(run_dir, note, accounts=accounts, genesis_timestamp=genesis_timestamp) as nodes:
            chain, kubo, ipfs_endpoint, gateway_port = nodes
            if lifecycle:
                return lifecycle(run_dir, evidence_dir, chain, ipfs_endpoint)
            result = _run_local_demo(run_dir, evidence_dir, chain, kubo, ipfs_endpoint, gateway_port, note, exercise)
    finally:
        if lifecycle:
            (evidence_dir / "nodes.log").write_text("\n".join(notes) + "\n", encoding="utf-8", newline="\n")

    kubo_log = run_dir / "kubo.log"
    kubo_lines = kubo_log.read_text(encoding="utf-8", errors="replace").splitlines()
    selected = tuple(line for line in kubo_lines if line.startswith((
        "Kubo version:", "Swarm not listening", "RPC API server listening", "Gateway server listening",
        "Daemon is ready", "Received interrupt signal",
    )))
    (evidence_dir / "kubo.log").write_text("\n".join(selected) + "\n", encoding="utf-8", newline="\n")
    (evidence_dir / "demo.log").write_text("\n".join(notes) + "\n", encoding="utf-8", newline="\n")
    print(f"Evidence saved to {evidence_dir}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, help="Defaults to the ignored local run directory")
    args = parser.parse_args()
    run(args.evidence_dir)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
