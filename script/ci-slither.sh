#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
reports="${1:-ci-artifacts/security}"
mkdir -p "$reports"
if [[ -e "$reports/slither.json" ]]; then
    printf 'Choose a new reports directory before running Slither: %s\n' "$reports" >&2
    exit 2
fi

export PYTHONUTF8=1
export FOUNDRY_OUT=.security-tmp/ci/out
export FOUNDRY_CACHE_PATH=.security-tmp/ci/cache
mkdir -p .security-tmp/ci

{ forge --version && python --version && slither --version && crytic-compile --version; } \
    2>&1 | tee "$reports/tool-versions.txt"
bash script/install-dependencies.sh 2>&1 | tee "$reports/dependencies.txt"

scope='(^|[\\/])(lib|tests|script)[\\/]'
status=0
if slither . --exclude-dependencies --filter-paths "$scope" --disable-color \
    --fail-none --json "$reports/slither.json" 2>&1 | tee "$reports/slither.txt"; then
    status=0
else
    status=$?
fi
printf 'Slither pipeline exit: %s\n' "$status" | tee -a "$reports/slither.txt"
python script/check_slither.py "$reports/slither.json" --exit-code "$status" \
    --baseline docs/lr2/evidence/gas/slither-after.json 2>&1 | tee "$reports/slither-check.txt"
