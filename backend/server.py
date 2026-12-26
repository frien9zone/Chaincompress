"""Start the local FastAPI server with isolated or existing Anvil and Kubo nodes."""

import argparse
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from threadpoolctl import threadpool_limits

from oracle.common import LOCAL_STATE, DemoError, require, run_cli
from oracle.demo_chain import DemoChain, accounts_for, locked_state
from oracle.demo_scenario import FEE_CAP, SPEND_CAP, deploy, source_identity
from oracle.ipfs import Kubo
from oracle.local_demo import _local_nodes
from oracle.model_oracle import ARTIFACT_SHA256, register_hgb, use_test_signer

from .api import DEFAULT_ORIGINS, create_app
from .service import CompressionService


@contextmanager
def configured_service(state_dir, anvil_rpc, ipfs_api):
    kubo = Kubo(ipfs_api)
    chain = DemoChain("anvil", anvil_rpc, keystores=None, broadcast=False, confirmations=1, timeout=15)
    chain.check_network()
    accounts = accounts_for(chain, None)
    source = {**source_identity(), "hgbArtifactSha256": ARTIFACT_SHA256}
    with locked_state(state_dir) as path:
        chain.configure(path, source, accounts, FEE_CAP, SPEND_CAP)
        use_test_signer(chain)
        deploy(chain)
        bundle, _ = register_hgb(chain)
        yield CompressionService(chain, kubo, bundle)


@contextmanager
def local_service():
    LOCAL_STATE.mkdir(exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="api-", dir=LOCAL_STATE))
    print(f"Local state: {run_dir}", flush=True)
    with _local_nodes(run_dir, lambda message: print(message, flush=True), accounts=6, genesis_timestamp=None) as nodes:
        local, _, ipfs_api, _ = nodes
        with configured_service(run_dir / "journal", local.endpoint, ipfs_api) as service:
            yield service


def local_origin(value):
    try:
        origin = urlsplit(value)
        if origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1"} and origin.port:
            if origin.netloc == f"{origin.hostname}:{origin.port}" and not (origin.path or origin.query or origin.fragment):
                return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("CORS origin must be http://localhost:port or http://127.0.0.1:port")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--cors-origin", action="append", type=local_origin)
    parser.add_argument("--anvil-rpc")
    parser.add_argument("--ipfs-api")
    parser.add_argument("--state-dir", type=Path)
    args = parser.parse_args()
    external = (args.anvil_rpc, args.ipfs_api, args.state_dir)
    require(not any(external) or all(external), "Provide --anvil-rpc, --ipfs-api and --state-dir together")
    if not 1 <= args.port <= 65535:
        raise DemoError("Choose a port from 1 to 65535")
    context = configured_service(args.state_dir, args.anvil_rpc, args.ipfs_api) if all(external) else local_service()
    with threadpool_limits(limits=1), context as service:
        uvicorn.run(create_app(service, args.cors_origin or DEFAULT_ORIGINS), host="127.0.0.1", port=args.port,
                    proxy_headers=False)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
