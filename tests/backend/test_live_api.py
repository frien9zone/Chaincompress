import os
import socket
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from secrets import token_hex
from threading import Barrier, Thread

import httpx
import uvicorn
from eth_account import Account
from eth_account.messages import encode_typed_data
from threadpoolctl import threadpool_limits
from web3 import Web3

from backend.api import create_app
from backend.server import local_service
from oracle.common import FIXTURES, digest, save_json


@contextmanager
def http_server(service):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(create_app(service), log_level="warning", proxy_headers=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("Local Uvicorn did not start")
            with httpx.Client(base_url=address, trust_env=False, timeout=30) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Local Uvicorn did not stop")


@unittest.skipUnless(os.environ.get("CHAINCOMPRESS_TEST_LIVE") == "1", "requires local Anvil and Kubo")
class LiveApiTest(unittest.TestCase):
    def test_real_wallet_hgb_ipfs_file_registry_and_audit(self):
        original = (FIXTURES / "original.png").read_bytes()
        owner = Account.create()
        with threadpool_limits(limits=1), local_service() as service, http_server(service) as client:
            health = client.get("/health").json()
            self.assertTrue(health["ready"])
            schema = client.get("/openapi.json").json()
            self.assertEqual(client.get("/docs").status_code, 200)
            model = client.get("/model").json()
            self.assertTrue(model["active"] and model["artifactMatches"])
            self.assertEqual(model["rpcUrl"], service.chain.local.endpoint)

            def authorize(threshold):
                params = model["authorization"]
                message = {"owner": owner.address, "originalSha256": Web3.to_hex(digest(original)),
                           "minSsim": threshold, "modelId": model["modelId"], "nonce": "0x" + token_hex(32),
                           "expiresAt": int(time.time()) + 120}
                signed = owner.sign_message(encode_typed_data(full_message={
                    **{name: params[name] for name in ("types", "domain", "primaryType")}, "message": message,
                }))
                return {name: str(message[name]) for name in ("owner", "minSsim", "nonce", "expiresAt")} | {
                    "signature": Web3.to_hex(signed.signature),
                }

            def send(data):
                return client.post("/requests", files={"image": ("synthetic.png", original)}, data=data)

            signed = authorize(9500)
            chain = service.chain
            before_registration = chain.web3.eth.block_number
            barrier = Barrier(2, timeout=10)

            def submit_concurrently():
                barrier.wait()
                return send(signed)

            with ThreadPoolExecutor(max_workers=2) as pool:
                submissions = [pool.submit(submit_concurrently) for _ in range(2)]
                responses = [submission.result(timeout=30) for submission in submissions]
            codes = sorted(response.status_code for response in responses)
            self.assertIn(codes, ([200, 201], [201, 503]))
            accepted = next(response for response in responses if response.status_code == 201)
            result = accepted.json()
            self.assertGreaterEqual(result["measuredSsim"], 0.95)
            self.assertEqual(result["transactionStatus"], 1)
            self.assertEqual(client.get(accepted.headers["Location"]).json(), result)
            before = chain.web3.eth.block_number
            self.assertEqual(before - before_registration, 1)
            self.assertEqual(sum(name.startswith("registerFile.") for name in chain.config["transactions"]), 1)
            comparison = result["jpeg85Comparison"]
            self.assertTrue(comparison["meetsThreshold"])
            self.assertEqual(comparison["encodings"], 1)
            self.assertGreaterEqual(comparison["measuredSsim"], result["minSsim"])
            self.assertEqual(comparison["savedBytesWithHgb"], comparison["sizeBytes"] - result["sizeBytes"])
            self.assertEqual(int(comparison["savedStorageFeeWeiWithHgb"]),
                             comparison["savedBytesWithHgb"] * int(comparison["referenceRateWeiPerByte"]))
            repeated = send(signed)
            self.assertEqual(repeated.status_code, 200)
            self.assertEqual(repeated.json(), result)
            negative = send(authorize(10000))
            self.assertEqual(negative.status_code, 422, negative.text)
            self.assertEqual(negative.json()["encodings"], 12)
            self.assertEqual(chain.web3.eth.block_number, before)
            self.assertEqual(client.get(f"/files/{negative.json()['requestId']}").status_code, 404)

            path = f"/files/{result['fileId']}"
            record = client.get(path).json()
            self.assertEqual((record["owner"], record["compressedHash"], record["sizeBytes"]),
                             (owner.address, result["compressedSha256"], result["sizeBytes"]))
            download = client.get(f"{path}/content")
            self.assertEqual(download.status_code, 200)
            self.assertEqual(digest(download.content), Web3.to_bytes(hexstr=result["compressedSha256"]))
            good = client.post(f"{path}/integrity", files={"file": ("good.bin", download.content)}).json()
            bad = client.post(f"{path}/integrity", files={"file": ("bad.bin", download.content + b"x")}).json()
            self.assertTrue(good["accepted"])
            self.assertFalse(bad["accepted"])

            registry = chain.contract("FileRegistry")
            call = registry.functions.auditFile(Web3.to_bytes(hexstr=result["fileId"]), record["actualSsim"],
                                                digest(download.content))
            receipt = chain.transact(call, chain.config["accounts"]["auditor"], label="auditFile.apiVerification")
            self.assertEqual(receipt["status"], 1)
            feed = client.get("/events", params={"fileId": result["fileId"]})
            self.assertEqual(feed.status_code, 200, feed.text)
            events = feed.json()["events"]
            self.assertEqual([row["event"] for row in events], ["FileRegistered", "QualityAudited"])
            self.assertEqual(events[1]["args"]["modelId"], model["modelId"])
            self.assertIn("ModelRegistered", [row["event"] for row in client.get("/events").json()["events"]])

            if output := os.environ.get("CHAINCOMPRESS_API_EVIDENCE"):
                save_json(Path(output), {
                    "transport": "HTTP/1.1 on loopback with Uvicorn", "openapi": schema["openapi"],
                    "input": "oracle/fixtures/original.png (synthetic, 192×192)", "health": health,
                    "registrationHttpStatus": accepted.status_code, "result": result, "record": record,
                    "concurrentHttpStatuses": codes, "registrationBlocksForConcurrentSubmissions": before - before_registration,
                    "repeatHttpStatus": repeated.status_code, "newBlocksForRepeatAndRejection": 0,
                    "rejectedHttpStatus": negative.status_code, "rejected": negative.json(),
                    "downloadMediaType": download.headers["content-type"], "genuine": good, "changed": bad,
                    "events": events,
                })
