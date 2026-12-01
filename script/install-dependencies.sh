#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
mkdir -p lib

install_dependency() {
    local name="$1" url="$2" tag="$3" expected_commit="$4"
    local target="lib/$name" actual_commit checkout_status

    if [[ ! -e "$target" ]]; then
        git -c advice.detachedHead=false clone --depth 1 --branch "$tag" \
            --config core.autocrlf=false -- "$url" "$target"
    fi

    if [[ ! -d "$target/.git" ]]; then
        printf '%s: expected a Git checkout in %s\n' "$name" "$target" >&2
        return 1
    fi

    actual_commit="$(git -C "$target" rev-parse HEAD)"
    if [[ "$actual_commit" != "$expected_commit" ]]; then
        printf '%s: expected %s, found %s in %s\n' "$name" "$expected_commit" "$actual_commit" "$target" >&2
        return 1
    fi

    checkout_status="$(git -C "$target" status --porcelain)"
    if [[ -n "$checkout_status" ]]; then
        printf '%s: local changes found in %s\n' "$name" "$target" >&2
        return 1
    fi

    printf '%s %s %s\n' "$name" "$tag" "$actual_commit"
}

install_dependency openzeppelin-contracts https://github.com/OpenZeppelin/openzeppelin-contracts.git \
    v5.4.0 c64a1edb67b6e3f4a15cca8909c9482ad33a02b0
install_dependency forge-std https://github.com/foundry-rs/forge-std.git \
    v1.9.7 77041d2ce690e692d6e03cc812b57d1ddaa4d505
