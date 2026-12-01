#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
reports="${1:-ci-artifacts/solidity}"
mkdir -p "$reports"

export NO_COLOR=1
export PYTHONUTF8=1
export FOUNDRY_FUZZ_RUNS=256
export FOUNDRY_FUZZ_SEED=0x434841494e434f4d5052455353
export FOUNDRY_INVARIANT_RUNS=128
export FOUNDRY_INVARIANT_DEPTH=64
export FOUNDRY_INVARIANT_FAIL_ON_REVERT=true
export FOUNDRY_INVARIANT_SHOW_METRICS=true

{ forge --version && python --version; } 2>&1 | tee "$reports/tool-versions.txt"
bash script/install-dependencies.sh 2>&1 | tee "$reports/dependencies.txt"
forge fmt --check 2>&1 | tee "$reports/forge-fmt.txt"
forge build 2>&1 | tee "$reports/forge-build.txt"
forge test -vv 2>&1 | tee "$reports/forge-test.txt"
forge coverage 2>&1 | tee "$reports/coverage.txt"
forge coverage --report lcov --report-file "$reports/lcov.info" 2>&1 | tee "$reports/coverage-lcov.txt"
python script/check_coverage.py "$reports/lcov.info" 2>&1 | tee "$reports/coverage-check.txt"
forge test --gas-report 2>&1 | tee "$reports/forge-gas-report.txt"
