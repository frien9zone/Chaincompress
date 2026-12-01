import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from script.check_coverage import CONTRACTS


ROOT = Path(__file__).resolve().parents[2]


def record(source, lines=85, branches=85, branch_total=100):
    return f"SF:{source}\nLF:100\nLH:{lines}\nBRF:{branch_total}\nBRH:{branches}\nend_of_record\n"


class CoverageGateTests(unittest.TestCase):
    def run_gate(self, contents, *options):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lcov.info"
            if contents is not None:
                path.write_text(contents, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(ROOT / "script/check_coverage.py"), str(path), *options],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
            )

    def report(self, **counts):
        return "".join(record(f"contracts/{contract}", **counts) for contract in CONTRACTS)

    def test_exact_threshold_and_output_for_each_contract(self):
        result = self.run_gate(self.report())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Production total: lines 255/300 (85.00%), branches 255/300 (85.00%)", result.stdout)
        self.assertTrue(all(name in result.stdout for name in CONTRACTS))

    def test_takes_weighted_totals_instead_of_averaging_percentages(self):
        first = record("contracts/ModelAudit.sol", branches=1, branch_total=1)
        second = record("contracts/FileRegistry.sol", branches=1, branch_total=1)
        third = record("contracts/StorageDeal.sol", branches=84)
        result = self.run_gate(first + second + third)
        self.assertEqual(result.returncode, 1)
        self.assertIn("branches 86/102 (84.31%)", result.stdout)

    def test_insufficient_lines_fails_cli(self):
        result = self.run_gate(self.report(lines=84))
        self.assertEqual(result.returncode, 1)
        self.assertIn("lines below 85%", result.stderr)

    def test_insufficient_branches_fails_cli(self):
        result = self.run_gate(self.report(branches=84))
        self.assertEqual(result.returncode, 1)
        self.assertIn("branches below 85%", result.stderr)

    def test_ignores_nested_contracts_inside_dependencies_and_tests(self):
        report = self.report() + record("lib/dependency/contracts/FileRegistry.sol", lines=0)
        report += record("tests/contracts/StorageDeal.sol", lines=0)
        self.assertEqual(self.run_gate(report).returncode, 0)
        missing = re.sub(r"SF:contracts/FileRegistry.sol.*?end_of_record\n", "", report, flags=re.DOTALL)
        result = self.run_gate(missing)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Missing production coverage: FileRegistry.sol", result.stderr)

    def test_absolute_windows_and_relative_slash_paths(self):
        report = record(r"D:\cwd\repo\contracts\ModelAudit.sol")
        report += record(r"contracts\FileRegistry.sol")
        report += record("./contracts/StorageDeal.sol")
        self.assertEqual(self.run_gate(report, "--source-root", r"d:\cwd\repo").returncode, 0)

    def test_absolute_linux_paths(self):
        report = "".join(record(f"/workspace/repo/contracts/{contract}") for contract in CONTRACTS)
        self.assertEqual(self.run_gate(report, "--source-root", "/workspace/repo").returncode, 0)

    def test_missing_or_malformed_report_fails(self):
        malformed = (
            None, "invalid", self.report().replace("BRH:85\n", ""),
            self.report(branches=0, branch_total=0), self.report(lines=101),
            self.report().replace("LH:85", "LH:??"),
            self.report().replace("LH:85", "LH:85\nLH:85"),
            self.report().rsplit("end_of_record", 1)[0], self.report() + self.report(),
        )
        for contents in malformed:
            with self.subTest(contents=contents):
                result = self.run_gate(contents)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Coverage report error", result.stderr)


if __name__ == "__main__":
    unittest.main()
