"""Measure fresh local ChainCompress deployments using Anvil transaction receipts."""

import argparse
from pathlib import Path

from .common import ROOT, DemoError, digest, run_cli, save_json
from .deploy_local import load_artifact
from .local_demo import run


GENESIS_TIMESTAMP = 1_796_000_000
RATE_WEI_PER_BYTE = 10**12
STORAGE_TERM_SECONDS = 120
ACCEPTANCE_WINDOW_SECONDS = 300
N08_GAS_LIMIT = 450_000

DEPLOYMENTS = ("ModelAudit", "FileRegistry", "StorageDeal")
SETUP = ("grantRegistryRole", "registerModel")
REGISTRATION_AND_CREATE = ("registerFile", "createDeal")
MAIN_SCENARIO = (
    "registerFile", "createDeal", "acceptDeal", "settleDeal", "withdrawProvider", "auditFile",
)
REFUND_SCENARIO = ("registerFile", "createRefundDeal", "refundExpired", "withdrawOwner")


def require(condition, message):
    if not condition:
        raise DemoError(message)


def transaction_fee(receipt):
    return receipt["gasUsed"] * receipt["effectiveGasPrice"]


class DealBenchmark:
    def __init__(self, chain, record, receipts):
        self.chain = chain
        self.storage = chain.contract("StorageDeal")
        self.owner = record["owner"]
        self.provider = chain.web3.eth.accounts[4]
        self.file_id = record["requestId"]
        self.receipts = receipts
        self.fee = record["sizeBytes"] * RATE_WEI_PER_BYTE

    def send(self, name, function, sender, **options):
        try:
            receipt = self.chain.transact(function, sender, **options)
        except DemoError as exc:
            raise DemoError(f"{name}: {exc}") from exc
        self.receipts[name] = receipt
        return receipt

    def balance(self, address):
        return self.chain.web3.eth.get_balance(address)

    def credit(self, account):
        return self.chain.call(self.storage.functions.credits(account))

    def deal(self, deal_id):
        return self.chain.call(self.storage.functions.getDeal(deal_id))

    def next_block_at(self, timestamp):
        self.chain.check_network()
        response = self.chain.web3.provider.make_request("evm_setNextBlockTimestamp", [timestamp])
        require("error" not in response, f"Could not move Anvil time to {timestamp}: {response}")

    def create(self, name):
        owner_before = self.balance(self.owner)
        escrow_before = self.balance(self.storage.address)
        accept_by = self.chain.web3.eth.get_block("latest")["timestamp"] + ACCEPTANCE_WINDOW_SECONDS
        receipt = self.send(name, self.storage.functions.createDeal(
            self.file_id, self.provider, RATE_WEI_PER_BYTE, STORAGE_TERM_SECONDS, accept_by,
        ), self.owner, value=self.fee)
        events = self.storage.events.DealCreated().process_receipt(receipt)
        require(len(events) == 1, "Expected one DealCreated event")
        deal_id = events[0]["args"]["dealId"]
        require(self.deal(deal_id) == (
            deal_id, self.owner, self.provider, self.file_id, RATE_WEI_PER_BYTE,
            self.fee, STORAGE_TERM_SECONDS, accept_by, 0, 0,
        ), "Created deal differs from the submitted terms")
        require(self.balance(self.owner) == owner_before - self.fee - transaction_fee(receipt),
                "Owner balance did not reflect the escrow and transaction fee")
        require(self.balance(self.storage.address) == escrow_before + self.fee, "Escrow balance mismatch")
        return deal_id, accept_by

    def accept(self, deal_id, name):
        provider_before = self.balance(self.provider)
        receipt = self.send(name, self.storage.functions.acceptDeal(deal_id), self.provider)
        timestamp = self.chain.web3.eth.get_block(receipt["blockNumber"])["timestamp"]
        ends_at = timestamp + STORAGE_TERM_SECONDS
        require(self.deal(deal_id)[-2:] == (ends_at, 1), "Acceptance did not activate the correct term")
        require(self.balance(self.provider) == provider_before - transaction_fee(receipt),
                "Provider balance did not reflect the acceptance transaction fee")
        return ends_at

    def finish(self, deal_id, name, *, refund=False):
        owner, provider = self.owner, self.provider
        beneficiary = owner if refund else provider
        credit_before = self.credit(beneficiary)
        escrow_before = self.balance(self.storage.address)
        function = self.storage.functions.refundExpired if refund else self.storage.functions.settleDeal
        # A mined receipt at the scheduled timestamp is authoritative. Estimation can use the current block.
        receipt = self.send(name, function(deal_id), owner, gas=500_000)
        require(self.deal(deal_id)[-1] == (3 if refund else 2), "Wrong terminal deal state")
        require(self.credit(beneficiary) == credit_before + self.fee, "Credit differs from reserved payment")
        require(self.balance(self.storage.address) == escrow_before, "Settlement unexpectedly sent ETH")
        return self.chain.web3.eth.get_block(receipt["blockNumber"])["timestamp"]

    def withdraw(self, name, account, expected_credit):
        balance_before = self.balance(account)
        escrow_before = self.balance(self.storage.address)
        require(self.credit(account) == expected_credit, "Unexpected credit before withdrawal")
        receipt = self.send(name, self.storage.functions.withdraw(), account)
        balance_after = self.balance(account)
        require(balance_after == balance_before + expected_credit - transaction_fee(receipt),
                "Withdrawal balance does not match the credit minus the network fee")
        require(self.balance(self.storage.address) == escrow_before - expected_credit and self.credit(account) == 0,
                "Escrow balance or remaining credit is invalid after withdrawal")
        events = self.storage.events.Withdrawal().process_receipt(receipt)
        require(len(events) == 1 and events[0]["args"] == {"account": account, "amount": expected_credit},
                "Withdrawal event does not match the settled credit")
        return {
            "creditBeforeWei": expected_credit, "creditAfterWei": 0, "account": account,
            "balanceBeforeWei": balance_before, "balanceAfterWei": balance_after,
            "networkFeeWei": transaction_fee(receipt),
        }

    def measure(self):
        deal_id, accept_by = self.create("createDeal")
        ends_at = self.accept(deal_id, "acceptDeal")
        self.next_block_at(ends_at)
        settled_at = self.finish(deal_id, "settleDeal")
        require(settled_at == ends_at, "Settlement did not run at the scheduled timestamp")
        withdrawal = self.withdraw("withdrawProvider", self.provider, self.fee)

        refund_id, refund_by = self.create("createRefundDeal")
        self.next_block_at(refund_by + 1)
        refunded_at = self.finish(refund_id, "refundExpired", refund=True)
        require(refunded_at == refund_by + 1, "Refund did not run just after the deadline")
        refund_withdrawal = self.withdraw("withdrawOwner", self.owner, self.fee)

        # Two simultaneous settlements and refunds exercise zero-to-nonzero and already-funded credit slots.
        pairs = (
            ("SettleCredit", False, "finishSettleCredit"),
            ("RefundCredit", True, "finishRefundCredit"),
        )
        for label, refund, finish_label in pairs:
            deals = [self.create(f"create{label}{number}") for number in (1, 2)]
            deadlines = ([accept_by for _, accept_by in deals] if refund else [
                self.accept(item_id, f"accept{label}{index}") for index, (item_id, _) in enumerate(deals, start=1)
            ])
            self.next_block_at(max(deadlines) + 1)
            for index, (item_id, _) in enumerate(deals, start=1):
                self.finish(item_id, f"{finish_label}{index}", refund=refund)
            self.withdraw(f"withdraw{label}", self.owner if refund else self.provider, 2 * self.fee)

        self.send("revertWithdrawNoCredit", self.storage.functions.withdraw(), self.provider,
                  gas=500_000, expected_status=0)
        self.send("revertSettleAgain", self.storage.functions.settleDeal(deal_id), self.owner,
                  gas=500_000, expected_status=0)
        require(self.balance(self.storage.address) == 0 and self.credit(self.provider) == self.credit(self.owner) == 0,
                "Unexpected escrow or credit after the scenarios")
        return {
            "fileId": self.file_id, "owner": self.owner, "provider": self.provider,
            "rateWeiPerByte": RATE_WEI_PER_BYTE, "storageFeeWei": self.fee,
            "termSeconds": STORAGE_TERM_SECONDS, "acceptanceWindowSeconds": ACCEPTANCE_WINDOW_SECONDS,
            "main": {"dealId": deal_id, "acceptBy": accept_by, "endsAt": ends_at, "settledAt": settled_at,
                     "finalStatus": self.deal(deal_id)[-1], "withdrawal": withdrawal},
            "refund": {"dealId": refund_id, "acceptBy": refund_by, "refundedAt": refunded_at,
                       "finalStatus": self.deal(refund_id)[-1], "withdrawal": refund_withdrawal},
            "finalEscrowBalanceWei": self.balance(self.storage.address),
        }


def measure_administration(chain, record, receipts):
    accounts = chain.config["accounts"]
    admin, oracle, auditor = (accounts[name] for name in ("admin", "oracle", "auditor"))
    spare = chain.web3.eth.accounts[5]
    audit = chain.contract("ModelAudit").functions
    registry = chain.contract("FileRegistry").functions
    storage = chain.contract("StorageDeal").functions

    def send(name, function, sender=admin, **options):
        receipts[name] = chain.transact(function, sender, **options)

    send("deactivateModel", audit.setActive(record["modelId"], False))
    send("activateModel", audit.setActive(record["modelId"], True))
    role = chain.call(audit.REGISTRY_ROLE())
    send("ModelAudit.grantRole", audit.grantRole(role, spare))
    send("recordAuditDirect", audit.recordAudit(
        record["requestId"], record["modelId"], auditor, record["actualSsim"], digest(b"benchmark direct audit"),
    ), spare)
    send("ModelAudit.revokeRole", audit.revokeRole(role, spare))
    send("ModelAudit.regrantRole", audit.grantRole(role, spare))
    send("ModelAudit.renounceRole", audit.renounceRole(role, spare), spare)

    for name, contract, role in (
        ("FileRegistry", registry, chain.call(registry.AUDITOR_ROLE())),
        ("StorageDeal", storage, chain.call(storage.DEFAULT_ADMIN_ROLE())),
    ):
        send(f"{name}.grantRole", contract.grantRole(role, spare))
        send(f"{name}.revokeRole", contract.revokeRole(role, spare))
        send(f"{name}.regrantRole", contract.grantRole(role, spare))
        send(f"{name}.renounceRole", contract.renounceRole(role, spare), spare)
        send(f"{name}.pause", contract.pause())
        send(f"{name}.unpause", contract.unpause())
        require(not chain.call(contract.hasRole(role, spare)) and not chain.call(contract.paused()),
                f"Expected {name} to restore its original role and pause state")

    oracle_role = chain.call(registry.ORACLE_ROLE())
    send("replaceOracle", registry.replaceOracle(spare))
    require(not chain.call(registry.hasRole(oracle_role, oracle)) and chain.call(registry.hasRole(oracle_role, spare)),
            "Oracle rotation did not transition both role assignments")
    send("renounceOracleRole", registry.renounceRole(oracle_role, spare), spare)
    send("replaceVacantOracle", registry.replaceOracle(oracle))
    require(
        chain.call(registry.oracle()) == oracle and chain.call(registry.hasRole(oracle_role, oracle))
        and not chain.call(registry.hasRole(oracle_role, spare)), "Failed to restore the initial oracle",
    )
    send("revertGrantOracleRole", registry.grantRole(oracle_role, spare), gas=500_000, expected_status=0)


def exercise(chain, record, receipts, note):
    benchmark = DealBenchmark(chain, record, receipts)
    result = benchmark.measure()
    measure_administration(chain, record, receipts)
    note(f"Settled deal {result['main']['dealId']} at {result['main']['settledAt']}, "
         f"withdrew {benchmark.fee} wei for provider {benchmark.provider}")
    note(f"Refunded deal {result['refund']['dealId']} at {result['refund']['refundedAt']}, "
         f"withdrew {benchmark.fee} wei for owner {benchmark.owner}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, choices=("before", "after-opt1", "after-opt2"))
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "docs" / "lr2" / "evidence" / "gas")
    args = parser.parse_args()
    output = args.evidence_dir
    measurement_path = output / f"gas-{args.stage}.json"
    if measurement_path.exists():
        raise DemoError(f"Evidence already exists: {measurement_path}. Choose a fresh --evidence-dir")
    deployment, result, receipts, scenario = run(
        output / "transaction-receipts" / args.stage, exercise=exercise, genesis_timestamp=GENESIS_TIMESTAMP,
    )
    gas = {name: {
        "gasUsed": receipt["gasUsed"], "status": receipt["status"], "txHash": receipt["transactionHash"],
        "blockNumber": receipt["blockNumber"], "effectiveGasPriceWei": receipt["effectiveGasPrice"],
        "from": receipt["from"], "to": receipt["to"],
    } for name, receipt in receipts.items()}
    groups = {
        "deployments": DEPLOYMENTS, "setup": SETUP, "mainScenario": MAIN_SCENARIO,
        "registerAndCreate": REGISTRATION_AND_CREATE, "refundScenario": REFUND_SCENARIO,
    }
    totals = {}
    for name, transactions in groups.items():
        require(all(gas[transaction]["status"] == 1 for transaction in transactions), f"Invalid {name} receipt")
        totals[name] = sum(gas[transaction]["gasUsed"] for transaction in transactions)
    build = {}
    for name in DEPLOYMENTS:
        artifact = load_artifact(name)
        settings = artifact["metadata"]["settings"]
        build[name] = {
            "compiler": artifact["metadata"]["compiler"]["version"], "evm": settings["evmVersion"],
            "optimizer": settings["optimizer"], "viaIR": settings.get("viaIR", False),
            "initBytecodeBytes": (len(artifact["bytecode"]["object"]) - 2) // 2,
            "runtimeBytecodeBytes": (len(artifact["deployedBytecode"]["object"]) - 2) // 2,
            "sourceSha256": digest((ROOT / "contracts" / f"{name}.sol").read_bytes()),
        }
    record = result["record"]
    save_json(measurement_path, {
        "stage": args.stage, "genesisTimestamp": GENESIS_TIMESTAMP, "deployment": deployment,
        "build": build, "measuredSsim": result["measuredSsim"], "record": record, "scenario": scenario,
        "cidLength": len(record["cid"].encode("ascii")), "gas": gas, "groups": groups, "totals": totals,
        "n08GasLimit": N08_GAS_LIMIT,
        "n08Reached": len(record["cid"].encode("ascii")) <= 100 and totals["registerAndCreate"] <= N08_GAS_LIMIT,
    })
    for name, total in totals.items():
        print(f"{name}: {total:,} gas")
    print(f"N08: {'PASS' if totals['registerAndCreate'] <= N08_GAS_LIMIT else 'FAIL'}")


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
