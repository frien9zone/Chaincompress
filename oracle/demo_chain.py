"""Network, keystore and transaction journal for the ChainCompress demonstration."""

import os
import re
import sys
import time
import warnings
from contextlib import contextmanager
from getpass import GetPassWarning, getpass
from urllib.parse import urlsplit

from eth_account import Account
from requests import Session
from requests.exceptions import RequestException
from web3 import Web3
from web3.contract.contract import ContractConstructor
from web3.exceptions import TransactionNotFound, Web3Exception

from .common import LOCAL_STATE, DemoError, read_json, require, save_json
from .deploy_local import ANVIL_CHAIN_ID, LocalChain, load_artifact


SEPOLIA_CHAIN_ID = 11155111
SEPOLIA_GENESIS = "0x25a5cc106eea7138acab33231d7160d69cb777ee0c2c553fcddf5138993e6dd9"
CHAIN_IDS = {"anvil": ANVIL_CHAIN_ID, "sepolia": SEPOLIA_CHAIN_ID}
ROLES = ("admin", "oracle", "auditor", "owner", "provider")
PRIORITY_FEE = 100_000_000
RPC_ERRORS = (Web3Exception, RequestException, ValueError)


class UnconfirmedTransaction(DemoError):
    """The journal retains the intent and hash while confirmation is pending."""


def public_endpoint(endpoint):
    try:
        url = urlsplit(endpoint or "")
        valid = url.scheme == "https" and url.hostname and not (url.username or url.password or url.fragment)
    except ValueError:
        valid = False
    require(valid, "Set CHAINCOMPRESS_SEPOLIA_RPC_URL to the HTTPS endpoint in the current terminal")
    return endpoint


@contextmanager
def locked_state(directory):
    directory = directory.resolve()
    require(directory.is_relative_to(LOCAL_STATE.resolve()) and directory != LOCAL_STATE.resolve(),
            "Choose a dedicated state directory under .chaincompress-local")
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "active.lock"
    try:
        with lock.open("x", encoding="ascii") as stream:
            stream.write(f"{os.getpid()}\n")
    except FileExistsError:
        raise DemoError("Another process owns active.lock. Inspect its PID before recovering the state.") from None
    try:
        yield directory / "state.json"
    finally:
        lock.unlink()


class DemoChain:
    def __init__(self, network, endpoint, *, keystores, broadcast, confirmations, timeout):
        require(network in CHAIN_IDS, "Select anvil or sepolia")
        require(confirmations >= (2 if network == "sepolia" else 1) and timeout > 0,
                "Sepolia requires at least two confirmations. Use a positive timeout.")
        self.network = network
        self.chain_id = CHAIN_IDS[network]
        self.confirmations = confirmations
        self.timeout = timeout
        self.broadcast = broadcast
        self.keystores = keystores
        self.keys = {}
        self.anvil_signer = None
        self.config = None
        if network == "anvil":
            self.local = LocalChain(endpoint)
            self.web3 = self.local.web3
        else:
            session = Session()
            session.trust_env = False
            self.local = None
            self.web3 = Web3(Web3.HTTPProvider(
                public_endpoint(endpoint), session=session, request_kwargs={"timeout": 12, "allow_redirects": False},
                exception_retry_configuration=None,
            ))

    def check_network(self):
        if self.local is not None:
            genesis = self.local.check_network()
        else:
            require(self.web3.eth.chain_id == SEPOLIA_CHAIN_ID, "RPC chain ID must be 11155111 for Sepolia")
            genesis = Web3.to_hex(self.web3.eth.get_block(0)["hash"])
            require(genesis == SEPOLIA_GENESIS, "RPC genesis hash does not match Ethereum Sepolia")
        if self.config is not None:
            require(genesis == self.config["genesisHash"], "The state journal belongs to another chain instance")
        return genesis

    def contract(self, name):
        address = self.config["contracts"].get(name)
        require(address and self.web3.eth.get_code(address), f"No deployed {name} bytecode in this network")
        return self.web3.eth.contract(address=address, abi=load_artifact(name)["abi"])

    def call(self, function):
        try:
            return function.call()
        except RPC_ERRORS as exc:
            raise DemoError(f"Unable to read {function.fn_name}. Check the contract state and RPC.") from exc

    def configure(self, path, source, accounts, fee_cap, spend_cap, *, read_only=False):
        require(not read_only or not self.broadcast, "Read-only journal inspection cannot broadcast")
        require(fee_cap > PRIORITY_FEE and spend_cap > 0, "Invalid fee or spending caps")
        identity = {
            "network": self.network, "chainId": self.chain_id, "genesisHash": self.check_network(),
            "source": source, "accounts": accounts, "feeCapWeiPerGas": fee_cap, "spendCapWei": spend_cap,
        }
        self.path = path
        if read_only:
            require(path.is_file(), "Run deploy first in this state directory")
        if path.exists():
            saved = read_json(path)
            if read_only:
                # The deployment commit remains in the journal. Only its inputs must match for read-only inspection.
                deployment_commit = saved.get("source", {}).get("commit")
                require(isinstance(deployment_commit, str) and re.fullmatch(r"[a-f0-9]{40}", deployment_commit),
                        "The journal does not contain a valid deployment commit")
                identity["source"] = {**source, "commit": deployment_commit}
            require(all(saved.get(field) == value for field, value in identity.items()),
                    "The state journal has different roles, source, network or fee limits")
            self.config = saved
        else:
            self.config = {**identity, "contracts": {}, "transactions": {}}
            self.save()

    def save(self):
        temporary = self.path.with_suffix(".tmp")
        save_json(temporary, self.config)
        temporary.replace(self.path)

    def latest(self):
        return self.web3.eth.get_block("latest")

    def fee(self):
        cap = self.config["feeCapWeiPerGas"]
        base = self.latest()["baseFeePerGas"]
        require(base + PRIORITY_FEE <= cap, "Current base fee plus priority fee exceeds the configured cap")
        return min(cap, 2 * base + PRIORITY_FEE)

    def transact(self, call, sender, *, label=None, value=0):
        constructor = isinstance(call, ContractConstructor)
        label = label or call.fn_name
        data = Web3.to_hex(hexstr=call.data_in_transaction if constructor else call._encode_transaction_data())
        intent = {"from": sender, "to": None if constructor else call.address, "data": data, "value": value}
        self.check_network()
        txns = self.config["transactions"]
        if label in txns:
            require(txns[label]["intent"] == intent, f"{label} would change the saved transaction")
            return self.resume(label)

        nonce = self.web3.eth.get_transaction_count(sender, "latest")
        require(nonce == self.web3.eth.get_transaction_count(sender, "pending"),
                f"{label}: use an account with no unrelated pending transactions")
        estimate = call.estimate_gas({"from": sender, "value": value})
        gas = gas_limit(estimate)
        fee = self.fee()
        require(self.spent() + gas * fee + value <= self.config["spendCapWei"],
                f"{label}: configured total spending cap would be exceeded")
        entry = {
            "intent": intent, "nonce": nonce, "firstBlock": self.latest()["number"], "gasEstimate": estimate,
            "gas": gas, "maxFeePerGas": fee, "maxPriorityFeePerGas": PRIORITY_FEE,
        }
        self.require_balance(label, entry)
        txns[label] = entry
        self.save()
        return self.resume(label)

    def spent(self):
        total = 0
        for entry in self.config["transactions"].values():
            value = entry["intent"]["value"]
            if "receipt" in entry:
                receipt = entry["receipt"]
                total += receipt["gasUsed"] * receipt["effectiveGasPrice"] + (value if receipt["status"] else 0)
            else:
                total += entry["gas"] * entry["maxFeePerGas"] + value
        return total

    def require_balance(self, label, entry):
        sender = entry["intent"]["from"]
        required = entry["gas"] * entry["maxFeePerGas"] + entry["intent"]["value"]
        require(self.web3.eth.get_balance(sender) >= required, f"{label}: {sender} needs at least {required} wei")

    def _transaction(self, entry):
        return {
            **{name: value for name, value in entry["intent"].items() if value is not None},
            **{name: entry[name] for name in ("nonce", "gas", "maxFeePerGas", "maxPriorityFeePerGas")},
            "chainId": self.chain_id, "type": 2,
        }

    def _key(self, sender):
        if sender in self.keys:
            return self.keys[sender]
        role = next(role for role in ROLES if self.config["accounts"][role] == sender)
        file = self.keystores / f"chaincompress-{role}"
        require(file.is_file(), f"Missing Foundry keystore chaincompress-{role}")
        require(sys.stdin.isatty(), "Unlock the Sepolia keystore from an interactive terminal")
        payload = read_json(file)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                key = Account.decrypt(payload, getpass(f"Password for chaincompress-{role}: "))
        except (ValueError, KeyError, GetPassWarning):
            raise DemoError(f"Cannot unlock keystore chaincompress-{role}") from None
        require(Account.from_key(key).address == sender, f"Keystore address does not match the {role} role")
        self.keys[sender] = key
        return key

    def _known(self, tx_hash):
        if tx_hash:
            try:
                return self.web3.eth.get_transaction(tx_hash)
            except TransactionNotFound:
                pass
        return None

    def _recover_local(self, entry):
        sender = entry["intent"]["from"]
        if self.web3.eth.get_transaction_count(sender) <= entry["nonce"]:
            return None
        for number in range(entry["firstBlock"] + 1, self.web3.eth.block_number + 1):
            for transaction in self.web3.eth.get_block(number, full_transactions=True)["transactions"]:
                if transaction["from"] == sender and transaction["nonce"] == entry["nonce"]:
                    self._check_transaction(entry, transaction)
                    return Web3.to_hex(transaction["hash"])
        raise DemoError("The Anvil nonce was consumed without a matching journal transaction")

    @staticmethod
    def _check_transaction(entry, transaction):
        expected = entry["intent"]
        require(
            transaction["from"] == expected["from"] and transaction["to"] == expected["to"]
            and transaction["nonce"] == entry["nonce"] and transaction["value"] == expected["value"]
            and Web3.to_hex(transaction.get("input", transaction.get("data"))) == expected["data"],
            "The transaction at the saved nonce does not match the journal",
        )

    def _send(self, label, entry):
        if self.network == "sepolia":
            require(self.broadcast, "Sepolia transaction submission requires explicit --broadcast")
        self.require_balance(label, entry)
        sender = entry["intent"]["from"]
        require(self.web3.eth.get_transaction_count(sender, "pending") == entry["nonce"],
                f"{label}: a different pending transaction or nonce blocks safe submission")
        transaction = self._transaction(entry)
        signer = self.anvil_signer
        if self.network == "anvil":
            require(sender in self.web3.eth.accounts, "Anvil sender must be a local test account")
        if self.network == "anvil" and (signer is None or signer.address != sender):
            self.check_network()
            received_hash = self.web3.eth.send_transaction(transaction)
        else:
            transaction.pop("from")
            signed = (signer.sign_transaction(transaction) if self.network == "anvil"
                      else Account.sign_transaction(transaction, self._key(sender)))
            tx_hash = Web3.to_hex(signed.hash)
            require(entry.get("txHash", tx_hash) == tx_hash, "A new signature would change the saved transaction")
            entry["txHash"] = tx_hash
            self.save()
            # The operator may have spent time unlocking a keystore.
            self.check_network()
            require(self.latest()["baseFeePerGas"] <= entry["maxFeePerGas"], "Base fee now exceeds the saved fee cap")
            received_hash = self.web3.eth.send_raw_transaction(signed.raw_transaction)
            require(Web3.to_hex(received_hash) == tx_hash, "RPC returned an unexpected signed transaction hash")
        entry["txHash"] = Web3.to_hex(received_hash)
        self.save()

    def resume(self, label):
        self.check_network()
        entry = self.config["transactions"][label]
        try:
            transaction = self._known(entry.get("txHash"))
            if transaction is None and self.network == "anvil" and not entry.get("txHash"):
                recovered = self._recover_local(entry)
                if recovered:
                    entry["txHash"] = recovered
                    self.save()
                    transaction = self._known(recovered)
            if transaction is None:
                require("receipt" not in entry, f"{label}: previously confirmed transaction is missing")
                self._send(label, entry)
            else:
                self._check_transaction(entry, transaction)
            receipt = self._confirm(entry["txHash"])
        except RPC_ERRORS as exc:
            raise DemoError(f"{label}: RPC did not confirm the transaction. Reuse this journal to resume.") from exc
        entry["receipt"] = receipt
        self.save()
        require(receipt["status"] == 1, f"{label}: transaction reverted: {entry['txHash']}")
        return receipt

    def _confirm(self, tx_hash):
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                receipt = self.web3.eth.get_transaction_receipt(tx_hash)
            except TransactionNotFound:
                time.sleep(2)
                continue
            height = receipt["blockNumber"]
            if self.web3.eth.block_number >= height + self.confirmations - 1:
                require(self.web3.eth.get_block(height)["hash"] == receipt["blockHash"],
                        f"Non-canonical receipt for {tx_hash}. Recheck this journal before continuing.")
                return receipt
            time.sleep(2)
        raise UnconfirmedTransaction(f"Waiting for {self.confirmations} confirmations of {tx_hash}. Resume with the same state.")


def gas_limit(estimate):
    require(estimate > 0, "RPC did not supply a positive gas estimate")
    return (estimate * 6 + 4) // 5


def accounts_for(chain, roles_file):
    names = read_json(roles_file) if roles_file else None
    if names is None and chain.network == "anvil":
        names = dict(zip(ROLES, chain.web3.eth.accounts, strict=False))
    require(isinstance(names, dict) and set(names) == set(ROLES), "Provide all five public role addresses in --roles")
    for role, value in names.items():
        require(isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", value) and int(value, 16),
                f"Invalid address for {role}")
    return {role: Web3.to_checksum_address(names[role]) for role in ROLES}
