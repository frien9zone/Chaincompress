import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "docs/lr2/evidence/gas/slither-after.json"


class SlitherGateTests(unittest.TestCase):
    def setUp(self):
        self.report = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.findings = self.report["results"]["detectors"]

    def run_gate(self, data, status=0, baseline=BASELINE):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "slither.json"
            if data is not None:
                path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(ROOT / "script/check_slither.py"), str(path),
                 "--baseline", str(baseline), "--exit-code", str(status)],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"},
            )

    def test_reviewed_findings_pass_with_different_lines_and_ids(self):
        for item in self.findings:
            item["id"] = "changed"
            for element in item["elements"]:
                mapping = element["source_mapping"]
                mapping["lines"] = [999]
                mapping["filename_relative"] = mapping["filename_relative"].replace("/", "\\")
        result = self.run_gate(self.report)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("Reviewed:"), 5)

    def test_healthy_empty_result_passes(self):
        self.findings.clear()
        self.assertEqual(self.run_gate(self.report).returncode, 0)

    def test_high_and_medium_findings_block(self):
        for impact in ("High", "Medium"):
            with self.subTest(impact=impact):
                self.findings[0]["impact"] = impact
                result = self.run_gate(self.report)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"BLOCK: {impact}", result.stdout)

    def test_an_extra_instance_of_known_low_blocks(self):
        low = next(item for item in self.findings if item["impact"] == "Low")
        self.findings.append(copy.deepcopy(low))
        result = self.run_gate(self.report)
        self.assertEqual(result.returncode, 1)
        self.assertIn("BLOCK: Low", result.stdout)

    def test_new_expression_in_a_reviewed_function_blocks(self):
        low = next(item for item in self.findings if item["impact"] == "Low")
        node = next(element for element in low["elements"] if element["type"] == "node")
        node["name"] += " || newCondition"
        result = self.run_gate(self.report)
        self.assertEqual(result.returncode, 1)
        self.assertIn("BLOCK: Low", result.stdout)

    def test_new_informational_and_optimization_are_reported(self):
        self.findings[0]["impact"] = "Optimization"
        self.findings[1]["impact"] = "Informational"
        result = self.run_gate(self.report)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.count("New; review:"), 2)

    def test_analyzer_error_rejects_even_with_zero_exit(self):
        result = self.run_gate({"success": False, "error": "Compilation failed", "results": {}}, status=0)
        self.assertEqual(result.returncode, 2)
        self.assertIn("unsuccessful analysis", result.stderr)

    def test_nonzero_process_status_rejects_even_valid_json(self):
        result = self.run_gate(self.report, status=127)
        self.assertEqual(result.returncode, 2)
        self.assertIn("exited 127", result.stderr)

    def test_missing_and_invalid_json_fail(self):
        invalid = (
            None, "{bad json", {"success": True, "error": None, "results": {}},
            {"success": True, "error": None, "results": {"detectors": None}},
        )
        for data in invalid:
            with self.subTest(data=data):
                result = self.run_gate(data)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Slither report error", result.stderr)


if __name__ == "__main__":
    unittest.main()
