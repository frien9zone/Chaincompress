"""Shared validation and serialization for the local ChainCompress demonstration."""

import json
import re
import sys
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "oracle" / "fixtures"
LOCAL_STATE = ROOT / ".chaincompress-local"
MAX_FILE_BYTES = 8 * 1024 * 1024


class DemoError(Exception):
    """A local demonstration operation failed."""


def require(condition, message):
    if not condition:
        raise DemoError(message)


def loopback_port(endpoint):
    if not isinstance(endpoint, str):
        raise DemoError("Endpoint must be a URL string")
    try:
        url = urlsplit(endpoint)
        if (
            url.scheme == "http" and url.netloc == f"127.0.0.1:{url.port}"
            and url.port and url.path in ("", "/") and not url.query and not url.fragment
        ):
            return url.port
    except ValueError:
        pass
    raise DemoError("Endpoint must be http://127.0.0.1 with an explicit port")


def read_payload(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if not 0 < len(data) <= MAX_FILE_BYTES:
        raise DemoError(f"Payload must contain 1–{MAX_FILE_BYTES} bytes: {path}")
    return data


def digest(data):
    return sha256(data).digest()


def nonzero_bytes32(value):
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", value):
        decoded = bytes.fromhex(value[2:])
        if any(decoded):
            return decoded
    raise DemoError("Expected a nonzero 0x-prefixed bytes32 identifier")


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise DemoError(f"Invalid JSON in {path}") from exc


def _json_value(value):
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"Unsupported JSON value: {type(value).__name__}")


def json_text(value):
    return json.dumps(value, indent=2, default=_json_value, allow_nan=False)


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_text(value) + "\n", encoding="utf-8", newline="\n")


def run_cli(main):
    try:
        return main() or 0
    except (DemoError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
