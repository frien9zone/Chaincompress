import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from oracle.common import DemoError
from oracle.paired_gas import measured_branch, receipt_metrics, select_patches, summarize


class PairedGasTests(unittest.TestCase):
    def test_selects_first_coordinate_per_test_source_ignoring_codec_and_ssim(self):
        def row(source, x, y, split="test", ssim="0.999"):
            return {"source_id": source, "split": split, "patch_x": x, "patch_y": y, "ssim": ssim,
                    "patch_id": f"{source:04d}_{x}_{y}", "pixel_sha256": "abc"}

        rows = [row(812, 0, 192), row(809, 192, 0), row(812, 192, 0, ssim="0.7"), row(809, 0, 0),
                row(812, 192, 0), row(813, 0, 0, split="train")]
        selected = select_patches(rows, [809, 812])
        self.assertEqual(selected, select_patches(reversed(rows), [809, 812]))
        self.assertEqual([item["patchId"] for item in selected], ["0809_0_0", "0812_192_0"])

    def test_summary_excludes_unqualified_rows_and_non_sample_controls(self):
        def measured(size, gas):
            return {"metThreshold": True, "sizeBytes": size, "ssim": 0.96, "storageWei": size * 100,
                    "registerFileGas": gas - 180_000, "createDealGas": 180_000,
                    "totalGas": gas, "n08Pass": gas <= 450_000}

        rows = [
            {"inSample": True, "methods": {"hgb": measured(2, 450_000), "jpeg85": measured(4, 449_990)}},
            {"inSample": True, "methods": {"hgb": measured(3, 449_970), "jpeg85": measured(6, 449_960)}},
            {"inSample": True, "methods": {"hgb": measured(100, 449_000), "jpeg85": {"metThreshold": False}}},
            {"inSample": False, "methods": {"hgb": measured(99, 470_000), "jpeg85": measured(1, 240_000)}},
        ]
        result = summarize(rows)
        self.assertEqual(result["pairCount"], 2)
        self.assertEqual(result["failedSsim"], {"hgb": 0, "jpeg85": 1})
        self.assertEqual(result["n08"]["hgb"], {"passes": 2, "maxGas": 450_000})
        self.assertEqual(result["metrics"]["sizeBytes"]["relativeDiffPct"], -50)
        self.assertEqual(result["metrics"]["totalGas"]["medianDelta"], 10)

    @patch("oracle.paired_gas.retry_network", side_effect=DemoError("deliberate interruption"))
    @patch("oracle.paired_gas.rpc", side_effect=["0x1", None, True])
    @patch("oracle.paired_gas.head")
    def test_failed_branch_reverts_and_restores_the_journal(self, head, rpc, register):
        chain = Mock(config={"transactions": {"dirty": {}}})
        baseline = {"timestamp": 100, "stateRoot": "baseline"}
        head.return_value = baseline
        clean = {"transactions": {"initial": {}}}
        with self.assertRaisesRegex(DemoError, "deliberate interruption"):
            measured_branch(chain, Mock(), {}, Path("payload.bin"), baseline, clean)
        self.assertEqual(rpc.call_args.args, (chain, "evm_revert", ("0x1",)))
        self.assertEqual(head.call_count, 2)
        self.assertEqual(chain.config, clean)
        self.assertIsNot(chain.config, clean)
        chain.transact.assert_not_called()
        chain.save.assert_called_once()

    def test_receipt_calldata_breakdown_and_floor(self):
        chain = Mock()
        chain.web3.eth.get_transaction.return_value = {"input": b"\x00\x01\x02"}
        chain.web3.eth.get_block.return_value = {"timestamp": 10}
        fields = {"status": 1, "transactionHash": "0xabc", "blockNumber": 7, "gasUsed": 25_036}
        result = receipt_metrics(chain, fields)
        self.assertEqual((result["calldataZeroBytes"], result["calldataNonzeroBytes"]), (1, 2))
        self.assertEqual(result["calldataFloorGas"], 21_090)
        self.assertEqual(result["executionGasNet"], 4000)
        self.assertIsNone(receipt_metrics(chain, {**fields, "gasUsed": 21_090})["executionGasNet"])


if __name__ == "__main__":
    unittest.main()
