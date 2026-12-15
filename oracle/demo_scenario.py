"""Deploy, seed and demonstrate ChainCompress on explicitly selected Anvil or Sepolia."""

import argparse
import os
import subprocess
import time
from pathlib import Path

from web3 import Web3

from .common import FIXTURES, LOCAL_STATE, ROOT, DemoError, digest, json_text, read_json, read_payload, run_cli
from .demo_chain import (
    CHAIN_IDS, NAMES, PRIORITY_FEE, ROLES, RPC_ERRORS, DemoChain, accounts_for, gas_limit, locked_state, require,
)
from .deploy_local import DEFAULT_RPC, load_artifact
from .images import CompressionOptions, StubModel
from .ipfs import Kubo
from .oracle_stub import DEFAULT_IPFS_API, prepare_metadata, register
from .verify_integrity import verify


FIXTURE_PATHS = tuple(FIXTURES / name for name in ("original.png", "compressed.jpg", "compression.json", "stub-model.json"))
FEE_CAP = 5_000_000_000
SPEND_CAP = 30_000_000_000_000_000
RATE = 1_000_000_000
TERM = 120
ACCEPT_WINDOW = 900
ESTIMATE_STEPS = (
    ("deploy.ModelAudit", "admin"), ("deploy.FileRegistry", "admin"), ("deploy.StorageDeal", "admin"),
    ("grantRegistryRole", "admin"), ("registerModel", "admin"), ("registerFile", "oracle"),
    ("createDeal", "owner"), ("acceptDeal", "provider"), ("settleDeal", "owner"),
    ("withdraw", "provider"), ("auditFile", "auditor"),
)
EXPLORER = "https://sepolia.etherscan.io"


def source_identity():
    tracked = subprocess.run(
        ["git", "diff", "--quiet", "HEAD", "--", "contracts", "foundry.toml", "remappings.txt"], cwd=ROOT, check=False,
    )
    require(tracked.returncode == 0, "Production sources and build configuration must match the source commit")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    files = ("foundry.toml", "remappings.txt", *(f"contracts/{name}.sol" for name in NAMES),
             *(path.relative_to(ROOT).as_posix() for path in FIXTURE_PATHS), "oracle/fixtures/tampered.jpg")
    for name in NAMES:
        artifact = load_artifact(name)
        metadata = artifact["metadata"]
        settings = metadata["settings"]
        require(
            metadata["compiler"]["version"] == "0.8.30+commit.73712a01"
            and settings["evmVersion"] == "prague"
            and settings["optimizer"] == {"enabled": True, "runs": 200}
            and not settings.get("viaIR", False),
            f"{name}: build metadata differs from the agreed settings. Run forge build.",
        )
        for path, info in metadata["sources"].items():
            resolved_path = path.replace("@openzeppelin/contracts/", "lib/openzeppelin-contracts/contracts/", 1)
            source = ROOT / resolved_path
            require(source.is_file() and Web3.to_hex(Web3.keccak(source.read_bytes())) == info["keccak256"],
                    f"{name}: stale build source {path}. Run forge build.")
    return {"commit": head, "sha256": {file: digest((ROOT / file).read_bytes()).hex() for file in files}}


def constructor(chain, name, args):
    artifact = load_artifact(name)
    abi = artifact["abi"]
    factory = chain.web3.eth.contract(abi=abi, bytecode=artifact["bytecode"]["object"])
    types = [item["type"] for entry in abi if entry["type"] == "constructor" for item in entry["inputs"]]
    return factory.constructor(*args), Web3.to_hex(chain.web3.codec.encode(types, args))


def assert_deployment(chain, accounts):
    audit, registry, storage = (chain.contract(name) for name in NAMES)
    for contract in (audit, registry, storage):
        require(chain.call(contract.functions.hasRole(chain.call(contract.functions.DEFAULT_ADMIN_ROLE()), accounts["admin"])),
                "Administrator does not match the deployed role")
    require(chain.call(registry.functions.modelAudit()) == audit.address, "FileRegistry points to another ModelAudit")
    require(chain.call(storage.functions.fileRegistry()) == registry.address, "StorageDeal points to another FileRegistry")
    require(chain.call(audit.functions.hasRole(chain.call(audit.functions.REGISTRY_ROLE()), registry.address)),
            "FileRegistry does not have REGISTRY_ROLE")
    require(chain.call(registry.functions.oracle()) == accounts["oracle"]
            and chain.call(registry.functions.hasRole(chain.call(registry.functions.ORACLE_ROLE()), accounts["oracle"])),
            "Oracle does not match the configured role")
    require(chain.call(registry.functions.hasRole(chain.call(registry.functions.AUDITOR_ROLE()), accounts["auditor"])),
            "Auditor does not match the deployed role")


def runtime_hash(name, runtime):
    artifact = load_artifact(name)["deployedBytecode"]
    expected = bytearray(Web3.to_bytes(hexstr=artifact["object"]))
    observed = bytearray(runtime)
    require(len(observed) == len(expected) and observed, f"{name}: unexpected deployed bytecode size")
    for locations in artifact.get("immutableReferences", {}).values():
        for location in locations:
            start, length = location["start"], location["length"]
            observed[start:start + length] = expected[start:start + length]
    require(observed == expected, f"{name}: deployed bytecode differs from the compiled artifact")
    return digest(runtime).hex()


def deploy(chain):
    config = chain.config
    accounts, addresses = config["accounts"], config["contracts"]
    admin, oracle, auditor = (accounts[name] for name in ("admin", "oracle", "auditor"))
    deployments = config.setdefault("deployments", {})
    for name, args in (
        ("ModelAudit", lambda: (admin,)),
        ("FileRegistry", lambda: (addresses["ModelAudit"], admin, oracle, auditor)),
        ("StorageDeal", lambda: (addresses["FileRegistry"], admin)),
    ):
        args = args()
        call, encoded = constructor(chain, name, args)
        receipt = chain.transact(call, admin, label=f"deploy.{name}")
        address = receipt["contractAddress"]
        require(address, f"{name}: creation receipt lacks a contract address")
        runtime = chain.web3.eth.get_code(address)
        deployment = {"address": address, "constructorArgs": list(args), "constructorArgsEncoded": encoded,
                      "runtimeSha256": runtime_hash(name, runtime)}
        if chain.network == "sepolia":
            deployment["explorer"] = f"{EXPLORER}/address/{address}"
        require(deployments.get(name, deployment) == deployment, f"{name}: deployed bytecode or arguments changed")
        deployments[name] = deployment
        addresses[name] = address
        chain.save()
    audit = chain.contract("ModelAudit")
    registry_role = chain.call(audit.functions.REGISTRY_ROLE())
    chain.transact(audit.functions.grantRole(registry_role, addresses["FileRegistry"]), admin, label="grantRegistryRole")
    assert_deployment(chain, accounts)
    return {"rolesVerified": True, "deployments": deployments}


def seed(chain):
    accounts = chain.config["accounts"]
    assert_deployment(chain, accounts)
    model = StubModel.load(FIXTURE_PATHS[3])
    options = CompressionOptions.from_json(read_json(FIXTURE_PATHS[2]))
    metadata, measured = prepare_metadata(
        read_payload(FIXTURE_PATHS[0]), read_payload(FIXTURE_PATHS[1]), options, model, accounts["owner"],
    )
    audit = chain.contract("ModelAudit")
    chain.transact(audit.functions.registerModel(model.model_id, model.artifact_hash), accounts["admin"])
    saved_hash, active = chain.call(audit.functions.getModel(model.model_id))
    require(saved_hash == model.artifact_hash and active, "The registered model is not the active demo artifact")
    result = {"artifactSha256": model.artifact_hash, "modelActive": active, "measuredSsim": measured,
              "predictionSource": "deterministic-stub", "prepared": metadata}
    chain.config["seed"] = result
    chain.save()
    return result


def event(receipt, event_type, expected):
    declared = event_type()
    logs = [
        log for log in receipt["logs"]
        if log["address"] == declared.address and log["topics"]
        and Web3.to_hex(log["topics"][0]) == declared.topic
    ]
    require(len(logs) == 1, f"Expected exactly one {event_type.event_name} event")
    args = dict(declared.process_log(logs[0])["args"])
    require(all(args.get(key) == value for key, value in expected.items()), f"Unexpected {event_type.event_name} values")
    return args


def deal_record(chain, storage, deal_id):
    function = storage.functions.getDeal(deal_id)
    fields = [item["name"] for item in function.abi["outputs"][0]["components"]]
    return dict(zip(fields, chain.call(function), strict=True))


def wait_until(chain, timestamp, wait_seconds, warp_anvil):
    if chain.latest()["timestamp"] < timestamp and warp_anvil:
        require(chain.network == "anvil", "Local clock controls require Anvil")
        chain.check_network()
        for method, params in (("evm_setNextBlockTimestamp", [timestamp]), ("evm_mine", [])):
            response = chain.web3.provider.make_request(method, params)
            require("error" not in response, "Anvil could not move to the end of the storage term")
    deadline = time.monotonic() + wait_seconds
    while chain.latest()["timestamp"] < timestamp:
        require(time.monotonic() < deadline, f"Storage term ends at {timestamp}. Resume with the same demo command.")
        time.sleep(3)


def main_scenario(chain, kubo, rate, term, accept_window, wait_seconds, warp_anvil):
    config, ledger = chain.config, chain.config["transactions"]
    accounts = config["accounts"]
    owner, provider, auditor = (accounts[name] for name in ("owner", "provider", "auditor"))
    assert_deployment(chain, accounts)
    require("seed" in config, "Run seed before demo")
    if "registerFile" in ledger:
        chain.resume("registerFile")
    reg = register(chain, kubo, *FIXTURE_PATHS)
    require("receipt" in ledger.get("registerFile", {}), "The existing file is missing this run's registration receipt")
    record = reg["record"]
    file_id = record["requestId"]
    require(record["owner"] == owner, "FileRegistry recorded an unexpected owner")

    genuine = verify(chain, file_id, kubo)
    changed = verify(chain, file_id, kubo, FIXTURES / "tampered.jpg")
    require(genuine["accepted"] and not changed["accepted"], "Expected genuine bytes accepted and changed bytes rejected")
    require(genuine["expectedSha256"] == changed["expectedSha256"] == record["compressedHash"]
            and genuine["actualSha256"] != changed["actualSha256"], "Unexpected integrity result")

    amount = record["sizeBytes"] * rate
    intent = {"rate": rate, "term": term, "acceptWindow": accept_window, "amount": amount}
    if "dealIntent" not in config:
        config["dealIntent"] = {**intent, "acceptBy": chain.latest()["timestamp"] + accept_window}
        chain.save()
    agreement = config["dealIntent"]
    require(all(agreement.get(field) == value for field, value in intent.items()), "Demo terms differ from the saved deal")
    accept_by = agreement["acceptBy"]
    storage = chain.contract("StorageDeal")
    receipt = chain.transact(storage.functions.createDeal(file_id, provider, rate, term, accept_by), owner, value=amount)
    created = event(receipt, storage.events.DealCreated, {"fileId": file_id, "provider": provider, "amount": amount})
    deal_id = created["dealId"]
    details = deal_record(chain, storage, deal_id)
    expected = {"dealId": deal_id, "owner": owner, "provider": provider, "fileId": file_id,
                "rate": rate, "amount": amount, "term": term, "acceptBy": accept_by}
    require(all(details[key] == value for key, value in expected.items()), "Stored deal differs from the agreed terms")
    if "acceptDeal" not in ledger:
        require(details["status"] == 0 and chain.latest()["timestamp"] < accept_by, "Deal is not actionable before acceptBy")
        require(chain.web3.eth.get_balance(storage.address) == amount, "Escrow balance differs from the payment")
    receipt = chain.transact(storage.functions.acceptDeal(deal_id), provider)
    accepted_at = chain.web3.eth.get_block(receipt["blockNumber"])["timestamp"]
    ends_at = accepted_at + term
    event(receipt, storage.events.DealAccepted, {"dealId": deal_id, "endsAt": ends_at})
    details = deal_record(chain, storage, deal_id)
    require(details["endsAt"] == ends_at and details["status"] in (1, 2), "Unexpected accepted deal state")
    wait_until(chain, ends_at, wait_seconds, warp_anvil)

    if "settleDeal" not in ledger:
        require(chain.call(storage.functions.credits(provider)) == 0, "Use a provider without unrelated credits")
    receipt = chain.transact(storage.functions.settleDeal(deal_id), owner)
    event(receipt, storage.events.DealSettled, {"dealId": deal_id, "amount": amount})
    settled_at = chain.web3.eth.get_block(receipt["blockNumber"])["timestamp"]
    require(settled_at >= ends_at, "Settlement was confirmed before the agreed end")
    if "withdraw" not in ledger:
        require(chain.call(storage.functions.credits(provider)) == amount, "Incorrect provider credit")
        config["creditBeforeWithdrawal"] = amount
        chain.save()
    receipt = chain.transact(storage.functions.withdraw(), provider)
    event(receipt, storage.events.Withdrawal, {"account": provider, "amount": amount})
    credit = chain.call(storage.functions.credits(provider))
    final = deal_record(chain, storage, deal_id)
    require(credit == 0 and final["status"] == 2, "Withdrawal did not leave the deal settled with no credit")

    payload = {"fileId": file_id, "cid": record["cid"], "modelId": record["modelId"],
               "measuredSsim": reg["measuredSsim"], "genuine": genuine, "tampered": changed}
    evidence_hash = digest((json_text(payload) + "\n").encode("utf-8"))
    registry = chain.contract("FileRegistry")
    audit = chain.contract("ModelAudit")
    receipt = chain.transact(registry.functions.auditFile(file_id, record["actualSsim"], evidence_hash), auditor)
    audited = event(receipt, audit.events.QualityAudited, {
        "fileId": file_id, "modelId": record["modelId"], "auditor": auditor,
        "score": record["actualSsim"], "evidenceHash": evidence_hash,
    })
    result = {"record": record, "integrity": payload, "auditEvent": audited, "deal": final, "acceptedAt": accepted_at,
              "settledAt": settled_at, "creditBeforeWithdrawal": config["creditBeforeWithdrawal"], "creditAfterWithdrawal": credit,
              "totalCostWei": chain.spent()}
    config["demo"] = result
    chain.save()
    return result


def preflight(chain, accounts, fee_cap, spend_cap, reference, rate, term):
    genesis = chain.check_network()
    current_base_fee = chain.latest()["baseFeePerGas"]
    source = source_identity()
    # Only the first constructor can be estimated before its dependent contracts exist.
    first, _ = constructor(chain, "ModelAudit", (accounts["admin"],))
    try:
        first_estimate = first.estimate_gas({"from": accounts["admin"]})
    except RPC_ERRORS:
        first_estimate = None
    per_role = {role: 0 for role in ROLES}
    snapshot = read_json(reference) if reference else None
    projected = None
    if snapshot is not None:
        require(snapshot["network"] == "anvil" and snapshot["source"]["sha256"] == source["sha256"]
                and snapshot["demo"]["deal"]["rate"] == rate and snapshot["demo"]["deal"]["term"] == term,
                "Reference must use the current build, fixture, rate and storage term on Anvil")
        projected = snapshot["transactions"]
    if projected is not None:
        value = projected["createDeal"]["intent"]["value"]
        for label, role in ESTIMATE_STEPS:
            estimate = (first_estimate or projected[label]["gasEstimate"]) if label == "deploy.ModelAudit" else projected[label]["gasEstimate"]
            per_role[role] += gas_limit(estimate) * fee_cap
        per_role["owner"] += value
    balances = {address: chain.web3.eth.get_balance(address) for address in set(accounts.values())}
    address_needs = {address: 0 for address in balances}
    for role, address in accounts.items():
        address_needs[address] += per_role[role]
    require(fee_cap > PRIORITY_FEE and spend_cap > 0, "Invalid fee or spending caps")
    return {"network": chain.network, "chainId": chain.chain_id, "genesisHash": genesis, "source": source,
            "accounts": accounts, "balancesWei": balances, "projectedRequiredWeiByAddress": address_needs,
            "actualFirstDeployEstimate": first_estimate, "currentBaseFeeWei": current_base_fee, "feeCapWeiPerGas": fee_cap,
            "spendCapWei": spend_cap, "usingAnvilReference": projected is not None,
            "ready": projected is not None and first_estimate is not None and current_base_fee + PRIORITY_FEE <= fee_cap
            and sum(address_needs.values()) <= spend_cap
            and all(balances[address] >= required for address, required in address_needs.items())}


def verification_plan(chain):
    require(chain.network == "sepolia", "Explorer verification plans require a verified Sepolia RPC")
    assert_deployment(chain, chain.config["accounts"])
    entries = []
    for name in NAMES:
        deployment = chain.config["deployments"][name]
        entries.append(["forge", "verify-contract", "--chain", str(chain.chain_id), "--verifier", "etherscan",
                        "--etherscan-api-version", "v2", "--watch", "--compiler-version", "v0.8.30+commit.73712a01",
                        "--num-of-optimizations", "200", "--evm-version", "prague",
                        "--constructor-args", deployment["constructorArgsEncoded"],
                        deployment["address"], f"contracts/{name}.sol:{name}"])
    return {"sourceCommit": chain.config["source"]["commit"], "commands": entries,
            "note": "Set ETHERSCAN_API_KEY and ETH_RPC_URL in the local process before running these commands."}


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "deploy", "seed", "demo", "verify-plan"))
    parser.add_argument("--network", choices=tuple(CHAIN_IDS), required=True)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--anvil-rpc", default=DEFAULT_RPC)
    parser.add_argument("--ipfs-api", default=os.environ.get("IPFS_API_URL", DEFAULT_IPFS_API))
    parser.add_argument("--roles", type=Path)
    parser.add_argument("--keystores", type=Path, default=Path.home() / ".foundry" / "keystores")
    parser.add_argument("--broadcast", action="store_true", help="Explicitly allow Sepolia writes for this command")
    parser.add_argument("--confirmations", type=int)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--max-fee-wei", type=int, default=FEE_CAP)
    parser.add_argument("--spend-cap-wei", type=int, default=SPEND_CAP)
    parser.add_argument("--rate-wei-per-byte", type=int, default=RATE)
    parser.add_argument("--term", type=int, default=TERM)
    parser.add_argument("--accept-window", type=int, default=ACCEPT_WINDOW)
    parser.add_argument("--wait", type=int, default=180)
    parser.add_argument("--warp-anvil", action="store_true")
    parser.add_argument("--reference", type=Path, help="Local Anvil state journal for a read-only cost projection")
    return parser.parse_args()


def main():
    args = options()
    writes = args.command in {"deploy", "seed", "demo"}
    require(not args.warp_anvil or (args.network == "anvil" and args.command == "demo"),
            "--warp-anvil is exclusive to Anvil demo")
    require(not args.broadcast or (args.network == "sepolia" and writes), "--broadcast is exclusive to Sepolia writes")
    require(args.network != "sepolia" or not writes or args.broadcast, "Sepolia writes require explicit --broadcast")
    require(args.command == "preflight" or args.state_dir is not None, "Use the same --state-dir for deploy, seed and demo")
    if args.network == "sepolia" and args.state_dir is not None:
        require(args.state_dir.resolve() == (LOCAL_STATE / "sepolia").resolve(),
                "Use the fixed .chaincompress-local/sepolia state directory for Sepolia")
    require(0 < args.rate_wei_per_byte < 2**128 and 0 < args.term <= 3600 and args.accept_window > 0 and args.wait >= 0,
            "Invalid demo rate, storage term, acceptance window or wait time")
    confirmations = args.confirmations if args.confirmations is not None else (1 if args.network == "anvil" else 2)
    endpoint = args.anvil_rpc if args.network == "anvil" else os.environ.get("CHAINCOMPRESS_SEPOLIA_RPC_URL")
    chain = DemoChain(args.network, endpoint, keystores=args.keystores, broadcast=args.broadcast,
                      confirmations=confirmations, timeout=args.timeout)
    try:
        chain.check_network()
        accounts = accounts_for(chain, args.roles)
        if args.command == "preflight":
            result = preflight(chain, accounts, args.max_fee_wei, args.spend_cap_wei, args.reference,
                               args.rate_wei_per_byte, args.term)
            print(json_text(result))
            return 0 if result["ready"] else 2
        with locked_state(args.state_dir) as path:
            if args.command != "deploy":
                require(path.is_file(), "Run deploy first in this state directory")
            chain.configure(path, source_identity(), accounts, args.max_fee_wei, args.spend_cap_wei)
            if args.command == "deploy":
                result = deploy(chain)
            elif args.command == "seed":
                result = seed(chain)
            elif args.command == "demo":
                result = main_scenario(chain, Kubo(args.ipfs_api), args.rate_wei_per_byte, args.term,
                                       args.accept_window, args.wait, args.warp_anvil)
            else:
                result = verification_plan(chain)
        print(json_text(result))
        return 0
    except RPC_ERRORS:
        raise DemoError(f"RPC or transaction preparation failed during {args.command}. Inspect status and reuse the same state.") from None


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
