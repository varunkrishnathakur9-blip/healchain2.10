"""Actual Python -> Express/Prisma -> TP HTTP -> aggregator v2 integration.

Requires an explicitly named disposable local PostgreSQL URL in
NIFE_V2_INTEGRATION_DATABASE_URL. It refuses non-loopback or non-test DBs.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import pytest
import requests
from eth_account import Account
from eth_account.messages import encode_defunct
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
TSX_CLI = BACKEND / "node_modules" / "tsx" / "dist" / "cli.mjs"
NODE = shutil.which("node")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "aggregator" / "src"))
sys.path.insert(0, str(ROOT / "tests" / "nife_v2"))

from test_authority_aggregator import (  # noqa: E402
    _new_fixture, _submissions, _wallet_sign,
)
from aggregator.src.backend_iface.receiver import BackendReceiver  # noqa: E402
from aggregator.src.main import HealChainAggregator  # noqa: E402
from aggregator.src.state.nife_v2_config import NifeV2TaskConfiguration  # noqa: E402
from aggregator.src.crypto.nife_v2 import build_final_manifest  # noqa: E402
from nife_protocol_v2.protocol import canonical_json, sha256_hex  # noqa: E402
from tp_client.server import create_app  # noqa: E402


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wallet_auth(account, base_url: str, action: str, resource: str) -> dict:
    response = requests.post(
        f"{base_url}/auth/nonce",
        json={"address": account.address, "action": action, "resource": resource},
        timeout=10,
    )
    assert response.status_code == 201
    message = response.json()["message"]
    signature = Account.sign_message(encode_defunct(text=message), private_key=account.key).signature.hex()
    if not signature.startswith("0x"):
        signature = "0x" + signature
    return {"address": account.address, "message": message, "signature": signature}


def test_real_backend_tp_and_aggregator_nife_v2_m4_flow(tmp_path, monkeypatch):
    database_url = os.getenv("NIFE_V2_INTEGRATION_DATABASE_URL", "")
    if not database_url:
        pytest.skip("explicit disposable NIFE_V2_INTEGRATION_DATABASE_URL is not set")
    parsed = urlparse(database_url)
    database_name = parsed.path.lstrip("/").lower()
    if parsed.hostname not in {"127.0.0.1", "localhost"} or "test" not in database_name:
        pytest.fail("refusing to run NIFE v2 HTTP integration against a non-loopback/non-test database")
    if not NODE or not TSX_CLI.exists():
        pytest.skip("Node.js or backend-local tsx CLI is unavailable")

    task_id = "nife-v2-http-" + uuid.uuid4().hex[:12]
    fixture = _new_fixture(
        tmp_path, task_id=task_id, submission_window_seconds=300,
        defer_authority_writes=True,
    )
    descriptor = fixture["descriptor"]
    backend_token = secrets.token_hex(32)
    tp_token = secrets.token_hex(32)
    backend_port = _port()
    tp_port = _port()
    backend_url = f"http://127.0.0.1:{backend_port}"

    seed = {
        "taskID": task_id,
        "publisher": fixture["publisherAddress"],
        "publisherPublicKey": fixture["authority"].public_key,
        "taskCommitHash": descriptor["taskCommitHash"],
        "aggregatorAddress": fixture["aggregatorAddress"],
        "miners": [{"address": item["address"], "publicKey": item["nifePublicKey"]}
                   for item in fixture["miners"]],
    }
    seed_path = tmp_path / "backend-seed.json"
    seed_path.write_text(json.dumps(seed), encoding="utf-8")
    backend_key = Account.create()
    env = os.environ.copy()
    env.update({
        "NODE_ENV": "test",
        "DATABASE_URL": database_url,
        "RPC_URL": "http://127.0.0.1:9",
        "BACKEND_PRIVATE_KEY": "0x" + bytes(backend_key.key).hex(),
        "BACKEND_PUBLISHER_ADDRESS": backend_key.address,
        "ESCROW_ADDRESS": "0x0000000000000000000000000000000000000999",
        "AGGREGATOR_INTERNAL_TOKEN": backend_token,
        "NIFE_V2_TEST_SEED": str(seed_path),
        "NIFE_V2_TEST_BACKEND_PORT": str(backend_port),
        "PORT": str(backend_port),
    })
    backend_process = subprocess.Popen(
        [NODE, str(TSX_CLI), "scripts/nifeV2DisposableTestServer.ts"], cwd=BACKEND, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    tp_server = None
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            if backend_process.poll() is not None:
                output = backend_process.stdout.read() if backend_process.stdout else ""
                pytest.fail("disposable backend failed to start: " + output[-2000:])
            try:
                response = requests.get(f"{backend_url}/tasks/{task_id}", timeout=1)
                if response.status_code == 200:
                    break
            except requests.RequestException:
                pass
            time.sleep(0.2)
        else:
            pytest.fail("disposable backend did not become ready")

        tp_server = make_server("127.0.0.1", tp_port, create_app(fixture["authority"], tp_token))
        tp_thread = threading.Thread(target=tp_server.serve_forever, daemon=True)
        tp_thread.start()

        enrolled = requests.post(
            f"http://127.0.0.1:{tp_port}/v2/enroll",
            headers={"Authorization": f"Bearer {tp_token}"},
            json=fixture["enrollmentBundle"], timeout=10,
        )
        assert enrolled.status_code == 201, enrolled.text
        authorized_by_tp = requests.post(
            f"http://127.0.0.1:{tp_port}/v2/sessions/authorize",
            headers={"Authorization": f"Bearer {tp_token}"},
            json=fixture["sessionBundle"], timeout=10,
        )
        assert authorized_by_tp.status_code == 201, authorized_by_tp.text
        descriptor = authorized_by_tp.json()
        fixture["descriptor"] = descriptor

        authorized = requests.post(
            f"{backend_url}/aggregator/nife-v2/session",
            headers={"Authorization": f"Bearer {backend_token}"},
            json={"descriptor": descriptor}, timeout=10,
        )
        assert authorized.status_code == 201, authorized.text

        miner_metrics = {}
        plaintexts, miner_submissions = _submissions(fixture, tmp_path, metrics_out=miner_metrics)
        for item in miner_submissions:
            miner = next(entry for entry in fixture["miners"] if entry["address"] == item["minerAddress"])
            body = {
                **item,
                "miner_pk": item["minerPublicKey"],
                "encryptedHash": item["envelopeHash"],
                **_wallet_auth(miner["wallet"], backend_url, "aggregator.submit-update", task_id),
            }
            response = requests.post(
                f"{backend_url}/aggregator/nife-v2/submit-update", json=body, timeout=10,
            )
            assert response.status_code == 201, response.text

        keyring = {
            fixture["aggregatorAddress"]: {
                "evmPrivateKey": "0x" + bytes(fixture["aggregatorWallet"].key).hex(),
                "nifePrivateScalar": hex(fixture["aggregatorNife"]),
                "transportPrivateScalar": hex(fixture["aggregatorTransport"]),
            }
        }
        monkeypatch.setenv("BACKEND_URL", backend_url)
        monkeypatch.setenv("AGGREGATOR_INTERNAL_TOKEN", backend_token)
        monkeypatch.setenv("TP_INTERNAL_TOKEN", tp_token)
        monkeypatch.setenv("TP_AUTHORITY_URL", f"http://127.0.0.1:{tp_port}")
        monkeypatch.setenv("NIFE_V2_AGGREGATOR_KEYRING", json.dumps(keyring))
        monkeypatch.setenv("AGGREGATOR_ALLOW_ZERO_BASE_MODEL", "1")
        monkeypatch.setenv("AGGREGATOR_STATIC_ACCURACY", "0.9")
        approval_path = tmp_path / "final-approval.json"
        manifest_dir = tmp_path / "manifests"
        monkeypatch.setenv("NIFE_V2_FINAL_MANIFEST_APPROVAL_FILE", str(approval_path))
        monkeypatch.setenv("NIFE_V2_MANIFEST_DIR", str(manifest_dir))

        config = NifeV2TaskConfiguration.from_environment(
            task_id=task_id,
            selected_address=fixture["aggregatorAddress"],
            descriptor=descriptor,
        )
        receiver = BackendReceiver(config)
        session = receiver.fetch_nife_v2_session()
        assert session and session["status"] == "AUTHORIZED"
        received = receiver.fetch_nife_v2_submissions()
        assert len(received) == len(miner_submissions) == 3
        final_manifest, _prepared = build_final_manifest(
            received, descriptor, fixture["aggregatorAddress"]
        )
        approval_path.write_text(json.dumps({
            "publisherApproval": fixture["authority"].approve_final_manifest(final_manifest),
        }), encoding="utf-8")

        aggregator = HealChainAggregator(config)
        aggregator._initialize_keys()
        original_clock = fixture["authority"]._clock
        fixture["authority"]._clock = lambda: original_clock() + 400
        aggregate = aggregator._secure_aggregate(received)
        weight_map = descriptor["weights"]
        raw_oracle = [
            sum(weight_map[address] * values.get(index, 0) for address, values in plaintexts.items())
            for index in range(4)
        ]
        expected = [raw_oracle[0] / 6_000_000, raw_oracle[1] / 6_000_000,
                    raw_oracle[2] / 6_000_000, 0.0]
        assert raw_oracle == [60, 260, 25, -30]
        assert aggregate == pytest.approx(expected, abs=1e-15)
        print(json.dumps({
            "rawOracle": raw_oracle,
            "normalizedOracle": expected,
            "normalizedRecovered": aggregate,
            "maxAbsoluteError": max(abs(a - b) for a, b in zip(aggregate, expected)),
            "minerMetrics": miner_metrics,
            "aggregatorMetrics": aggregator._last_nife_v2_metrics,
        }, sort_keys=True))

        stored = receiver.fetch_nife_v2_session()
        assert stored and stored["status"] == "KEYS_RELEASED"
        assert stored["finalManifestHash"] == sha256_hex(canonical_json(final_manifest))
    finally:
        if tp_server is not None:
            tp_server.shutdown()
        backend_process.terminate()
        try:
            backend_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            backend_process.kill()
            backend_process.wait(timeout=5)
