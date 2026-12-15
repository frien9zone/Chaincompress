import unittest
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from eth_account import Account
from web3 import Web3

from oracle.common import DemoError
from oracle.demo_chain import SEPOLIA_CHAIN_ID, DemoChain, gas_limit, public_endpoint
from oracle.demo_scenario import event, main


class DemoChainTest(unittest.TestCase):
    def sepolia(self, *, broadcast=False):
        chain = DemoChain("sepolia", "https://rpc.example.test/endpoint", keystores=Path("."),
                          broadcast=broadcast, confirmations=2, timeout=1)
        chain.web3 = Mock()
        return chain

    def test_api_endpoint_requires_https_without_embedded_login(self):
        for endpoint in (None, "http://localhost:8545", "https://user:pass@rpc.example.test", "https://rpc.example.test/#id"):
            with self.subTest(endpoint=endpoint), self.assertRaises(DemoError):
                public_endpoint(endpoint)

    def test_chain_guard_rejects_mainnet_before_reading_sepolia_genesis(self):
        chain = self.sepolia()
        chain.web3.eth.chain_id = 1
        with self.assertRaisesRegex(DemoError, "11155111"):
            chain.check_network()
        chain.web3.eth.get_block.assert_not_called()
        chain.web3.eth.send_raw_transaction.assert_not_called()

    def test_chain_guard_rejects_incorrect_genesis_at_sepolia_id(self):
        chain = self.sepolia()
        chain.web3.eth.chain_id = SEPOLIA_CHAIN_ID
        chain.web3.eth.get_block.return_value = {"hash": bytes(32)}
        with self.assertRaisesRegex(DemoError, "genesis"):
            chain.check_network()

    def test_cli_writes_need_broadcast_and_sepolia_rejects_anvil_clock(self):
        with patch("sys.argv", ["demo", "deploy", "--network", "sepolia"]):
            with self.assertRaisesRegex(DemoError, "explicit --broadcast"):
                main()
        with patch("sys.argv", ["demo", "demo", "--network", "sepolia", "--warp-anvil"]):
            with self.assertRaisesRegex(DemoError, "exclusive to Anvil"):
                main()

    def test_estimate_has_twenty_percent_headroom_and_zero_is_invalid(self):
        self.assertEqual(gas_limit(101), 122)
        with self.assertRaises(DemoError):
            gas_limit(0)

    def test_sepolia_send_is_disabled_without_explicit_broadcast(self):
        chain = self.sepolia()
        with self.assertRaisesRegex(DemoError, "explicit --broadcast"):
            chain._send("deploy.ModelAudit", {})
        chain.web3.eth.send_raw_transaction.assert_not_called()

    def test_read_only_journal_accepts_new_checkout_and_preserves_deployment_commit(self):
        chain = self.sepolia()
        chain.check_network = Mock(return_value="genesis")
        hashes = {"contracts/ModelAudit.sol": "unchanged"}
        deployment = {"commit": "a" * 40, "sha256": hashes}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            args = ({"admin": "owner"}, 500_000_000, 30_000_000_000_000_000)
            chain.configure(path, deployment, *args)
            snapshot = path.read_bytes()
            chain.configure(path, {"sha256": hashes}, *args, read_only=True)
            self.assertEqual(chain.config["source"], deployment)
            self.assertEqual(path.read_bytes(), snapshot)
            with self.assertRaisesRegex(DemoError, "different roles, source"):
                chain.configure(path, {**deployment, "commit": "b" * 40}, *args)
            with self.assertRaisesRegex(DemoError, "different roles, source"):
                chain.configure(path, {"sha256": {"contracts/ModelAudit.sol": "modified"}}, *args, read_only=True)
            self.assertEqual(path.read_bytes(), snapshot)
        chain.web3.eth.send_raw_transaction.assert_not_called()

    def test_read_only_journal_does_not_create_new_state(self):
        chain = self.sepolia()
        chain.check_network = Mock(return_value="genesis")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            with self.assertRaisesRegex(DemoError, "Run deploy first"):
                chain.configure(path, {"sha256": {}}, {}, 500_000_000, 30_000_000_000_000_000, read_only=True)
            chain.broadcast = True
            with self.assertRaisesRegex(DemoError, "cannot broadcast"):
                chain.configure(path, {"sha256": {}}, {}, 500_000_000, 30_000_000_000_000_000, read_only=True)
            self.assertFalse(path.exists())

    def test_type_two_signing_and_hash_checkpoint_before_broadcast(self):
        chain = self.sepolia(broadcast=True)
        account = Account.create()
        destination = Account.create().address
        entry = {
            "intent": {"from": account.address, "to": destination, "data": "0x", "value": 4},
            "nonce": 0, "gas": 21_000, "maxFeePerGas": 5_000_000_000, "maxPriorityFeePerGas": 100_000_000,
        }
        chain.web3.eth.get_transaction_count.return_value = 0
        chain.web3.eth.get_balance.return_value = 10**18
        chain.web3.eth.get_block.return_value = {"baseFeePerGas": 1}
        chain._key = Mock(return_value=account.key)
        chain.save = Mock()
        chain.check_network = Mock()

        def verify_signed(raw):
            self.assertEqual(raw[0], 2)
            self.assertEqual(Account.recover_transaction(raw), account.address)
            self.assertEqual(entry["txHash"], Web3.to_hex(Web3.keccak(raw)))
            chain.save.assert_called_once()
            chain.check_network.assert_called_once()
            return Web3.keccak(raw)

        chain.web3.eth.send_raw_transaction.side_effect = verify_signed
        chain._send("example", entry)
        chain.web3.eth.send_transaction.assert_not_called()

    def test_withdrawal_decodes_only_the_declared_contract_event(self):
        w3 = Web3()
        emitter = w3.to_checksum_address("0x" + "12" * 20)
        provider = w3.to_checksum_address("0x" + "34" * 20)
        protocol = w3.to_checksum_address("0x" + "ff" * 19 + "fe")
        amount = 4_958_000_000_000
        storage = w3.eth.contract(address=emitter, abi=[{
            "type": "event", "name": "Withdrawal", "anonymous": False,
            "inputs": [
                {"name": "account", "type": "address", "indexed": True},
                {"name": "amount", "type": "uint256", "indexed": False},
            ],
        }])
        withdrawal = storage.events.Withdrawal
        log = {
            "address": emitter, "topics": [w3.to_bytes(hexstr=withdrawal().topic), w3.codec.encode(["address"], [provider])],
            "data": w3.codec.encode(["uint256"], [amount]), "logIndex": 2, "transactionIndex": 0,
            "transactionHash": bytes(32), "blockHash": bytes(32), "blockNumber": 1,
        }
        transfer = {
            **log, "address": protocol, "logIndex": 0, "topics": [
                w3.keccak(text="Transfer(address,address,uint256)"),
                w3.codec.encode(["address"], [emitter]), w3.codec.encode(["address"], [provider]),
            ],
        }
        same_signature_elsewhere = {**log, "address": provider, "logIndex": 1}
        expected = {"account": provider, "amount": amount}
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            self.assertEqual(event({"logs": [transfer, same_signature_elsewhere, log]}, withdrawal, expected), expected)
        with self.assertRaisesRegex(DemoError, "exactly one"):
            event({"logs": [transfer, same_signature_elsewhere]}, withdrawal, expected)


if __name__ == "__main__":
    unittest.main()
