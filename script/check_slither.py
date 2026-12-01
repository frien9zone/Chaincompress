"""Compare a successful Slither JSON report with the reviewed ChainCompress findings."""

import argparse
import json
import posixpath
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


IMPACTS = ("High", "Medium", "Low", "Informational", "Optimization")
REVIEWED_IMPACTS = {"Low", "Informational"}


@dataclass(frozen=True)
class Finding:
    detector: str
    impact: str
    confidence: str
    elements: tuple

    @property
    def summary(self):
        kind = f"{self.impact}/{self.confidence} {self.detector}"
        locations = [
            f"{path} {parent + '.' if parent else ''}{name}"
            for category, path, parent, name in self.elements if category == "function"
        ]
        if not locations and self.elements:
            category, path, parent, name = self.elements[0]
            locations = [f"{path} {parent + '.' if parent else ''}{name} ({category})"]
        return f"{kind} — {', '.join(locations)}" if locations else kind


def element_key(element):
    metadata = element.get("type_specific_fields", {})
    parent = metadata.get("parent") or {}
    name = metadata.get("signature") or element["name"]
    path = element.get("source_mapping", {}).get("filename_relative", "")
    return element["type"], posixpath.normpath(path.replace("\\", "/")), parent.get("name", ""), " ".join(name.split())


def read_report(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if data.get("success") is not True or "error" not in data or data["error"] is not None:
            # The analyzer's text log retains details. An untrusted error string need not enter the summary.
            raise ValueError("Slither reported an unsuccessful analysis")
        detectors = data["results"]["detectors"]
        if not isinstance(detectors, list):
            raise ValueError("results.detectors must be an array")
        findings = []
        for entry in detectors:
            impact, detector, confidence = entry["impact"], entry["check"], entry["confidence"]
            if impact not in IMPACTS or confidence not in {"High", "Medium", "Low"}:
                raise ValueError("Unknown impact or confidence in Slither detector")
            if not isinstance(detector, str) or not detector.strip() or not isinstance(entry["elements"], list):
                raise ValueError("Invalid Slither detector or source elements")
            elements = tuple(sorted(element_key(element) for element in entry["elements"]))
            findings.append(Finding(detector, impact, confidence, elements))
        return findings
    except (AttributeError, KeyError, TypeError, OSError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--exit-code", type=int, required=True, help="Analyzer status when run with --fail-none")
    args = parser.parse_args()
    try:
        current = read_report(args.report)
        baseline = Counter(read_report(args.baseline))
        if args.exit_code != 0:
            raise ValueError(f"Slither process exited {args.exit_code} with --fail-none")
        if any(finding.impact not in REVIEWED_IMPACTS for finding in baseline):
            raise ValueError("Reviewed baseline must contain only Low and Informational findings")
    except ValueError as error:
        print(f"Slither report error: {error}", file=sys.stderr)
        return 2

    blocked = False
    for finding in current:
        if baseline[finding]:
            baseline[finding] -= 1
            decision = "Reviewed"
        elif finding.impact in {"High", "Medium", "Low"}:
            decision = "BLOCK"
            blocked = True
        else:
            decision = "New; review"
        print(f"{decision}: {finding.summary}")

    counts = Counter(finding.impact for finding in current)
    print("Slither totals: " + ", ".join(f"{counts[impact]} {impact}" for impact in IMPACTS))
    print("FAIL: blocking Slither findings." if blocked else "PASS: no blocking Slither findings.")
    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
