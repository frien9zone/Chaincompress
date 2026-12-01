"""Compare received bytes with the SHA-256 and size recorded in FileRegistry."""

import argparse
import os
from pathlib import Path

from .common import digest, json_text, nonzero_bytes32, read_payload, run_cli
from .deploy_local import DEFAULT_CONFIG, LocalChain
from .ipfs import Kubo
from .oracle_stub import DEFAULT_IPFS_API, read_file


def compare_file(data, expected_hash, expected_size):
    actual_hash = digest(data)
    return {
        "expectedSha256": expected_hash, "actualSha256": actual_hash,
        "expectedSizeBytes": expected_size, "actualSizeBytes": len(data),
        "accepted": actual_hash == expected_hash and len(data) == expected_size,
    }


def verify(chain, file_id, kubo, received_path=None):
    registry = chain.contract("FileRegistry")
    record = read_file(registry, file_id)
    if received_path is None:
        data = kubo.get(record["cid"])
        source = "ipfs"
    else:
        data = read_payload(received_path)
        source = "received-file"
    return {
        "fileId": file_id, "cid": record["cid"], "source": source,
        **compare_file(data, record["compressedHash"], record["sizeBytes"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file_id", type=nonzero_bytes32)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--ipfs-api", default=os.environ.get("IPFS_API_URL", DEFAULT_IPFS_API))
    parser.add_argument("--received-file", type=Path, help="Verify bytes supplied to the receiver instead of a Kubo download")
    args = parser.parse_args()
    result = verify(LocalChain.from_config(args.config), args.file_id, Kubo(args.ipfs_api), args.received_file)
    print("ACCEPTED: integrity verified" if result["accepted"] else "REJECTED: received bytes differ from FileRegistry")
    print(json_text(result))
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
