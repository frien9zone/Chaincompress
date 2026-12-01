"""Deploy the ChainCompress contracts and seed a demonstration model on Anvil."""

import argparse
import os
from pathlib import Path

from requests import Session
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3Exception

from .common import FIXTURES, LOCAL_STATE, ROOT, DemoError, json_text, loopback_port, read_json, run_cli, save_json
from .images import StubModel


ANVIL_CHAIN_ID = 31337
DEFAULT_RPC = "http://127.0.0.1:18545"
DEFAULT_CONFIG = LOCAL_STATE / "deployment.json"


def load_artifact(name):
    path = ROOT / "out" / f"{name}.sol" / f"{name}.json"
    if not path.is_file():
        raise DemoError(f"Missing artifact for {name}. Run forge build first")
    return read_json(path)


class LocalChain:
    def __init__(self, endpoint, chain_config=None):
        loopback_port(endpoint)
        self.endpoint = endpoint
        self.config = chain_config
        session = Session()
        session.trust_env = False
        self.web3 = Web3(Web3.HTTPProvider(
            endpoint, session=session, request_kwargs={"timeout": 5, "allow_redirects": False},
            exception_retry_configuration=None,
        ))

    @classmethod
    def from_config(cls, config_path):
        config = read_json(config_path)
        if not isinstance(config, dict) or config.get("chainId") != ANVIL_CHAIN_ID:
            raise DemoError("Deployment file must refer to local Anvil chain 31337")
        if not isinstance(config.get("contracts"), dict) or not isinstance(config.get("accounts"), dict):
            raise DemoError("Deployment file is missing contract or account addresses")
        chain = cls(config.get("rpcUrl", ""), config)
        chain.check_network()
        return chain

    def check_network(self):
        try:
            if self.web3.eth.chain_id != ANVIL_CHAIN_ID or not self.web3.client_version.lower().startswith("anvil/"):
                raise DemoError("Transactions and reads require an Anvil node on chain 31337")
            genesis_hash = Web3.to_hex(self.web3.eth.get_block(0)["hash"])
        except (Web3Exception, RequestException) as exc:
            raise DemoError(f"Anvil unavailable: {self.endpoint} ({exc})") from exc
        if self.config is not None and genesis_hash != self.config.get("genesisHash"):
            raise DemoError("Deployment configuration belongs to a different Anvil run")
        return genesis_hash

    def contract(self, name):
        address = self.config["contracts"].get(name, "")
        try:
            address = Web3.to_checksum_address(address)
            if not self.web3.eth.get_code(address):
                raise DemoError(f"No {name} bytecode at {address}")
        except (Web3Exception, RequestException, ValueError, TypeError) as exc:
            raise DemoError(f"Unable to load {name}: {exc}") from exc
        return self.web3.eth.contract(address=address, abi=load_artifact(name)["abi"])

    def call(self, function):
        try:
            return function.call()
        except (Web3Exception, RequestException) as exc:
            raise DemoError(f"Unable to read {function.fn_name} from Anvil: {exc}") from exc

    def transact(self, call, sender, *, value=0, gas=None, expected_status=1):
        self.check_network()
        tx_hash = None
        try:
            if sender not in self.web3.eth.accounts:
                raise DemoError("Transaction sender is not an unlocked account of this Anvil node")
            transaction = {"from": sender, "value": value}
            if gas is not None:
                transaction["gas"] = gas
            tx_hash = call.transact(transaction)
            receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
        except (Web3Exception, RequestException, ValueError) as exc:
            detail = f" ({Web3.to_hex(tx_hash)})" if tx_hash is not None else ""
            raise DemoError(f"Anvil transaction failed{detail}: {exc}") from exc
        if receipt["status"] != expected_status:
            raise DemoError(f"Unexpected transaction status {receipt['status']}: {Web3.to_hex(tx_hash)}")
        return receipt


def deploy(chain, model, config_path):
    genesis_hash = chain.check_network()
    accounts = chain.web3.eth.accounts
    if len(accounts) < 4:
        raise DemoError("Use Anvil with at least four demonstration accounts")
    admin, oracle, auditor, owner = accounts[:4]

    receipts = {}
    addresses = {}
    for name, constructor_args in (
        ("ModelAudit", lambda: (admin,)),
        ("FileRegistry", lambda: (addresses["ModelAudit"], admin, oracle, auditor)),
        ("StorageDeal", lambda: (addresses["FileRegistry"], admin)),
    ):
        artifact = load_artifact(name)
        factory = chain.web3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"]["object"])
        receipt = chain.transact(factory.constructor(*constructor_args()), admin)
        addresses[name] = receipt["contractAddress"]
        receipts[name] = receipt

    config = {
        "chainId": ANVIL_CHAIN_ID, "rpcUrl": chain.endpoint, "genesisHash": genesis_hash,
        "contracts": addresses, "accounts": {"admin": admin, "oracle": oracle, "auditor": auditor, "owner": owner},
        "modelId": Web3.to_hex(model.model_id), "modelArtifactHash": Web3.to_hex(model.artifact_hash),
    }
    chain.config = config
    audit = chain.contract("ModelAudit")
    registry = chain.contract("FileRegistry")
    storage = chain.contract("StorageDeal")
    role = chain.call(audit.functions.REGISTRY_ROLE())
    receipts["grantRegistryRole"] = chain.transact(audit.functions.grantRole(role, registry.address), admin)
    receipts["registerModel"] = chain.transact(
        audit.functions.registerModel(model.model_id, model.artifact_hash), admin,
    )
    saved_hash, active = chain.call(audit.functions.getModel(model.model_id))
    administrators_match = all(
        chain.call(contract.functions.hasRole(chain.call(contract.functions.DEFAULT_ADMIN_ROLE()), admin))
        for contract in (audit, registry, storage)
    )
    if not (
        administrators_match and saved_hash == model.artifact_hash and active
        and chain.call(audit.functions.hasRole(role, registry.address))
        and chain.call(registry.functions.oracle()) == oracle
        and chain.call(registry.functions.hasRole(chain.call(registry.functions.AUDITOR_ROLE()), auditor))
        and chain.call(registry.functions.modelAudit()) == audit.address
        and chain.call(storage.functions.fileRegistry()) == registry.address
    ):
        raise DemoError("Deployed addresses, roles or the demonstration model do not match")
    save_json(config_path, config)
    return config, receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc", default=os.environ.get("BLOCKCHAIN_RPC_URL", DEFAULT_RPC))
    parser.add_argument("--output", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--model-artifact", type=Path, default=FIXTURES / "stub-model.json")
    args = parser.parse_args()
    config, receipts = deploy(LocalChain(args.rpc), StubModel.load(args.model_artifact), args.output)
    print(json_text({"deployment": config, "receipts": receipts}))


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
