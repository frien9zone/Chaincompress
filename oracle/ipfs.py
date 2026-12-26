"""Access a localhost Kubo HTTP RPC and verify downloaded bytes."""

import http.client
import json
from urllib.parse import urlencode
from uuid import uuid4

from .common import MAX_FILE_BYTES, DemoError, digest, loopback_port


class KuboError(DemoError):
    """An IPFS RPC operation failed."""


class KuboUnavailable(KuboError):
    """Kubo could not complete an operation due to a temporary connection or server error."""


class Kubo:
    def __init__(self, endpoint, timeout=5):
        self.port = loopback_port(endpoint)
        self.timeout = timeout

    def _post(self, command, *, params=None, body=b"", content_type=None, limit=64 * 1024):
        headers = {"Content-Type": content_type} if content_type else {}
        path = f"/api/v0/{command}"
        if params:
            path += "?" + urlencode(params)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            payload = response.read(limit + 1)
            if len(payload) > limit:
                raise KuboError(f"Kubo {command} response exceeds {limit} bytes")
            if response.status != 200:
                explanation = payload.decode("utf-8", errors="replace")[:300].strip()
                error = KuboUnavailable if response.status in (429, 502, 503, 504) else KuboError
                raise error(f"Kubo {command} HTTP {response.status}: {explanation}")
            return payload
        except (OSError, http.client.HTTPException) as exc:
            raise KuboUnavailable(f"Kubo unavailable or timed out on 127.0.0.1:{self.port} ({command}): {exc}") from exc
        finally:
            conn.close()

    def _json(self, command, **kwargs):
        try:
            result = json.loads(self._post(command, **kwargs))
        except (UnicodeError, ValueError) as exc:
            raise KuboError(f"Kubo {command} returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise KuboError(f"Kubo {command} returned an unexpected response")
        return result

    def version(self):
        version = self._json("version").get("Version")
        if not isinstance(version, str):
            raise KuboError("Kubo did not report its version")
        return version

    def peer_id(self):
        return self._json("id").get("ID")

    def add(self, data):
        if not 0 < len(data) <= MAX_FILE_BYTES:
            raise KuboError("File is outside the permitted upload size")
        boundary = uuid4().hex
        prefix = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="payload"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("ascii")
        cid = self._json(
            "add", body=prefix + data + f"\r\n--{boundary}--\r\n".encode("ascii"),
            content_type=f"multipart/form-data; boundary={boundary}",
            params={"cid-version": 1, "hash": "sha2-256", "raw-leaves": "true", "pin": "false", "progress": "false"},
        ).get("Hash")
        if not isinstance(cid, str) or not cid:
            raise KuboError("Kubo add did not return a CID")
        return cid

    def pin(self, cid):
        if cid not in self._json("pin/add", params={"arg": cid}).get("Pins", []):
            raise KuboError(f"Kubo did not confirm pinning {cid}")

    def is_pinned(self, cid):
        return cid in self._json("pin/ls", params={"arg": cid, "type": "recursive"}).get("Keys", {})

    def get(self, cid):
        return self._post("cat", params={"arg": cid}, limit=MAX_FILE_BYTES)


def check_uploaded_bytes(retrieved, original):
    if retrieved != original or digest(retrieved) != digest(original):
        raise KuboError("Bytes retrieved from IPFS differ from the upload")
