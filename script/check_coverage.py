"""Enforce minimum coverage for the three production contracts in a Forge LCOV report."""

import argparse
import posixpath
import re
import sys
from pathlib import Path


CONTRACTS = ("ModelAudit.sol", "FileRegistry.sol", "StorageDeal.sol")
COUNTERS = ("LF", "LH", "BRF", "BRH")
MINIMUM_PERCENT = 85


def normalize(path):
    normalized = posixpath.normpath(str(path).replace("\\", "/"))
    if re.match(r"^[A-Za-z]:/", normalized):
        return normalized.casefold()
    return normalized


def read_coverage(report, source_root):
    names = {
        normalize(path): contract
        for contract in CONTRACTS
        for path in (f"contracts/{contract}", f"{source_root}/contracts/{contract}")
    }
    results = {}
    source = None
    counts = {}
    for line in report.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("SF:"):
            if source is not None or not line[3:].strip():
                raise ValueError("Invalid or unterminated LCOV source record")
            source = normalize(line[3:])
            counts = {}
        elif line == "end_of_record":
            if source is None:
                raise ValueError("LCOV record is missing its source")
            if source in names:
                contract = names[source]
                if contract in results or set(counts) != set(COUNTERS):
                    raise ValueError(f"{contract}: duplicate record or missing LF, LH, BRF or BRH")
                if not (0 <= counts["LH"] <= counts["LF"] and 0 <= counts["BRH"] <= counts["BRF"]):
                    raise ValueError(f"{contract}: hit counts exceed the reported totals")
                if not counts["LF"] or not counts["BRF"]:
                    raise ValueError(f"{contract}: LF and BRF must both be positive")
                results[contract] = counts
            source = None
        elif source in names:
            key, separator, value = line.partition(":")
            if key in COUNTERS:
                if key in counts or not separator or not re.fullmatch(r"[0-9]+", value):
                    raise ValueError(f"{names[source]}: invalid or duplicate {key}")
                counts[key] = int(value)
    if source is not None:
        raise ValueError("Missing end_of_record in LCOV report")
    missing = set(CONTRACTS) - results.keys()
    if missing:
        raise ValueError(f"Missing production coverage: {', '.join(sorted(missing))}")
    return results


def show_coverage(name, counts):
    line_percent = counts["LH"] / counts["LF"] * 100
    branch_percent = counts["BRH"] / counts["BRF"] * 100
    print(
        f"{name}: lines {counts['LH']}/{counts['LF']} ({line_percent:.2f}%), "
        f"branches {counts['BRH']}/{counts['BRF']} ({branch_percent:.2f}%)"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lcov", type=Path)
    parser.add_argument("--source-root", default=Path(__file__).resolve().parents[1],
                        help="Checkout root as encoded in absolute SF paths")
    args = parser.parse_args()
    try:
        coverage = read_coverage(args.lcov, args.source_root)
    except (OSError, ValueError) as error:
        print(f"Coverage report error: {error}", file=sys.stderr)
        return 2

    for contract in CONTRACTS:
        show_coverage(contract, coverage[contract])
    total = {counter: sum(record[counter] for record in coverage.values()) for counter in COUNTERS}
    show_coverage("Production total", total)
    failures = [
        name for name, hits, found in (("lines", "LH", "LF"), ("branches", "BRH", "BRF"))
        if total[hits] * 100 < total[found] * MINIMUM_PERCENT
    ]
    if failures:
        print(f"FAIL: {', '.join(failures)} below {MINIMUM_PERCENT}%", file=sys.stderr)
        return 1
    print(f"PASS: production lines and branches meet the {MINIMUM_PERCENT}% minimum.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
