"""Actual Python -> Express/Prisma -> TP HTTP -> aggregator v2 integration.

Requires an explicitly named disposable local PostgreSQL URL in
NIFE_V2_INTEGRATION_DATABASE_URL. It refuses non-loopback or non-test DBs.
"""

from __future__ import annotations

import json
import http.server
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
    _new_fixture, _wallet_sign,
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
    # Keep synthetic integration metrics out of the tracked experiment log.
    monkeypatch.setenv("HEALCHAIN_METRICS_DIR", str(tmp_path / "metrics"))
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
        defer_authority_writes=True, total_size=20,
    )
    descriptor = fixture["descriptor"]
    backend_token = secrets.token_hex(32)
    tp_token = secrets.token_hex(32)
    backend_port = _port()
    tp_port = _port()
    model_port = _port()
    backend_url = f"http://127.0.0.1:{backend_port}"

    import numpy as np
    import tensorflow as tf

    tf.keras.utils.set_random_seed(101)
    inputs = tf.keras.Input(shape=(224, 224, 3))
    features = tf.keras.layers.GlobalAveragePooling2D()(inputs)
    hidden = tf.keras.layers.Dense(4, activation="relu")(features)
    outputs = tf.keras.layers.Dense(1, activation="sigmoid", use_bias=False)(hidden)
    initial_model = tf.keras.Model(inputs, outputs)
    initial_model.set_weights([
        np.full((3, 4), 0.1, dtype=np.float32),
        np.full((4,), 0.1, dtype=np.float32),
        np.full((4, 1), 0.1, dtype=np.float32),
    ])
    model_parameter_count = sum(int(np.prod(weight.shape)) for weight in initial_model.trainable_variables)
    assert model_parameter_count == descriptor["totalSize"] == 20
    # HDF5 is readable by both the FL client's Keras loader and the
    # aggregator's existing h5py vector loader, so both see the same flat
    # parameter order during the M3/M4 integration.
    model_path = tmp_path / "synthetic-initial-model.h5"
    initial_model.save(model_path)
    model_bytes = model_path.read_bytes()

    class ModelArtifactHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(model_bytes)))
            self.end_headers()
            self.wfile.write(model_bytes)

        def log_message(self, _format, *_args):
            return

    model_server = http.server.ThreadingHTTPServer(("127.0.0.1", model_port), ModelArtifactHandler)
    model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
    model_thread.start()
    model_url = f"http://127.0.0.1:{model_port}/synthetic-initial-model.h5"

    dataset_root = tmp_path / "synthetic-local-data"
    images_dir = dataset_root / "chestxray" / "images"
    images_dir.mkdir(parents=True)
    synthetic_labels = {}
    for sample_index in range(4):
        sample_name = f"synthetic_{sample_index:02d}"
        image = np.full((64, 64, 3), 0.2 + 0.15 * sample_index, dtype=np.float32)
        image[sample_index * 8:(sample_index + 1) * 8, :, :] += 0.1
        np.save(images_dir / f"{sample_name}.npy", image)
        synthetic_labels[sample_name] = 1
    (dataset_root / "chestxray" / "labels.json").write_text(
        json.dumps(synthetic_labels), encoding="utf-8",
    )

    seed = {
        "taskID": task_id,
        "publisher": fixture["publisherAddress"],
        "publisherPublicKey": fixture["authority"].public_key,
        "taskCommitHash": descriptor["taskCommitHash"],
        "aggregatorAddress": fixture["aggregatorAddress"],
        "initialModelLink": model_url,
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
    backend_process = None
    tp_server = None
    fl_service_processes = []
    fl_log_handles = []
    fl_services_by_address = {}
    try:
        backend_process = subprocess.Popen(
            [NODE, str(TSX_CLI), "scripts/nifeV2DisposableTestServer.ts"], cwd=BACKEND, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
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

        service_path = ROOT / "fl_client" / "scripts" / "start_service.py"
        service_bootstrap = tmp_path / "run_fl_service.py"
        service_bootstrap.write_text(
            "import importlib.util, json, sys\n"
            "from pathlib import Path\n"
            "service_path, fixture_path = map(Path, sys.argv[1:3])\n"
            "fixture = json.loads(fixture_path.read_text(encoding='utf-8'))\n"
            "import os\n"
            "os.environ['MINER_PRIVATE_KEY'] = fixture['minerPrivateKey']\n"
            "os.environ['MINER_ADDRESS'] = fixture['minerAddress']\n"
            "os.environ['BACKEND_URL'] = fixture['backendUrl']\n"
            "spec = importlib.util.spec_from_file_location('healchain_fl_service', service_path)\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "module.BACKEND_URL = fixture['backendUrl']\n"
            "import dataset.loader as dataset_loader\n"
            "dataset_loader.LOCAL_DATA_DIR = Path(fixture['datasetRoot'])\n"
            "import model.loader as model_loader\n"
            "model_loader.MODELS_DIR = Path(fixture['modelCacheDir'])\n"
            "model_loader.MODELS_DIR.mkdir(parents=True, exist_ok=True)\n"
            "import state.local_store as local_store\n"
            "local_store.STORE = Path(fixture['statePath'])\n"
            "local_store.get_reveal_exports_dir = lambda: Path(fixture['revealPath'])\n"
            "import tasks.lifecycle as lifecycle\n"
            "import crypto.nife_v2 as nife_v2\n"
            "original_encrypt = nife_v2.encrypt_v2_submission\n"
            "def capture_encrypt(**kwargs):\n"
            "  result = original_encrypt(**kwargs)\n"
            "  Path(fixture['oraclePath']).write_text(json.dumps({\n"
            "    'indices': list(kwargs['nonzero_indices']),\n"
            "    'quantizedValues': [int(value) for value in kwargs['quantized_values']],\n"
            "    'totalSize': kwargs['task']['totalSize'],\n"
            "    'quantizationScale': kwargs['task']['nifeV2Session']['quantizationScale'],\n"
            "    'scoreCommit': kwargs['score_commit']}), encoding='utf-8')\n"
            "  return result\n"
            "nife_v2.encrypt_v2_submission = capture_encrypt\n"
            "module.app.run(host='127.0.0.1', port=int(sys.argv[3]), threaded=True)\n",
            encoding="utf-8",
        )
        plaintexts = {}
        miner_training_results = {}
        for miner_index, fl_miner in enumerate(fixture["miners"]):
            fl_port = _port()
            oracle_path = tmp_path / f"oracle-{miner_index}.json"
            state_path = tmp_path / f"miner-state-{miner_index}.json"
            fixture_path = tmp_path / f"fl-service-fixture-{miner_index}.json"
            fixture_path.write_text(json.dumps({
                "taskID": task_id,
                "minerAddress": fl_miner["address"],
                "minerPrivateKey": f"{fl_miner['nife']:064x}",
                "backendUrl": backend_url,
                "datasetRoot": str(dataset_root),
                "modelCacheDir": str(tmp_path / f"models-{miner_index}"),
                "statePath": str(state_path),
                "revealPath": str(tmp_path / f"reveals-{miner_index}"),
                "oraclePath": str(oracle_path),
            }), encoding="utf-8")
            fl_env = os.environ.copy()
            fl_env.update({
                "HEALCHAIN_METRICS_DIR": str(tmp_path / "metrics"),
                "NIFE_V2_COUNTER_DB": str(tmp_path / f"counter-{miner_index}.sqlite"),
                "LOCAL_EPOCHS": "1",
                "DGC_THRESHOLD": "0.9",
                "TF_CPP_MIN_LOG_LEVEL": "3",
                "PYTHONIOENCODING": "utf-8",
            })
            fl_log_path = tmp_path / f"fl-client-{miner_index}.log"
            fl_log_handle = fl_log_path.open("w", encoding="utf-8")
            fl_log_handles.append(fl_log_handle)
            fl_service_process = subprocess.Popen(
                [sys.executable, str(service_bootstrap), str(service_path),
                 str(fixture_path), str(fl_port)],
                cwd=ROOT / "fl_client", env=fl_env,
                stdout=fl_log_handle, stderr=subprocess.STDOUT,
            )
            fl_service_processes.append(fl_service_process)
            fl_service_url = f"http://127.0.0.1:{fl_port}"
            # TensorFlow import can be slow when several real FL-client
            # processes are started sequentially on Windows CI/workstations.
            # Keep the readiness check bounded while allowing the third
            # synthetic client enough time to initialize.
            fl_deadline = time.time() + 180
            while time.time() < fl_deadline:
                if fl_service_process.poll() is not None:
                    fl_log_handle.flush()
                    pytest.fail(
                        "FL client service failed to start: "
                        + fl_log_path.read_text(encoding="utf-8")[-3000:]
                    )
                try:
                    if requests.get(f"{fl_service_url}/api/health", timeout=1).status_code == 200:
                        break
                except requests.RequestException:
                    pass
                time.sleep(0.2)
            else:
                pytest.fail("FL client service did not become ready")

            training_started = requests.post(
                f"{fl_service_url}/api/train",
                json={"taskID": task_id, "minerAddress": fl_miner["address"]}, timeout=10,
            )
            assert training_started.status_code == 200, training_started.text
            training_deadline = time.time() + 180
            status = None
            while time.time() < training_deadline:
                status_response = requests.get(
                    f"{fl_service_url}/api/train/status",
                    params={"taskID": task_id, "minerAddress": fl_miner["address"]},
                    timeout=5,
                )
                assert status_response.status_code == 200, status_response.text
                status = status_response.json()
                if status.get("status") in {"COMPLETED", "FAILED"}:
                    break
                time.sleep(0.5)
            assert status and status.get("status") == "COMPLETED", status
            assert oracle_path.exists(), "actual run_task did not reach NIFE v2 encryption"
            captured = json.loads(oracle_path.read_text(encoding="utf-8"))
            assert captured["totalSize"] == descriptor["totalSize"]
            assert captured["quantizationScale"] == descriptor["quantizationScale"] == 1_000_000
            assert captured["indices"] and len(captured["indices"]) == len(captured["quantizedValues"])
            plaintexts[fl_miner["address"]] = dict(zip(captured["indices"], captured["quantizedValues"]))
            state = json.loads(state_path.read_text(encoding="utf-8"))
            miner_training_results[fl_miner["address"]] = {
                "samples": 4,
                "totalSize": captured["totalSize"],
                "retainedCoordinates": len(captured["indices"]),
                "indices": captured["indices"],
                "score": state[task_id]["score"],
                "quantizationScale": captured["quantizationScale"],
            }

            wallet_auth = _wallet_auth(
                fl_miner["wallet"], backend_url, "aggregator.submit-update", task_id,
            )
            submitted = requests.post(
                f"{fl_service_url}/api/submit",
                json={"taskID": task_id, "minerAddress": fl_miner["address"],
                      "walletAuth": wallet_auth}, timeout=20,
            )
            assert submitted.status_code == 200, submitted.text
            assert submitted.json()["success"] is True
            fl_services_by_address[fl_miner["address"].lower()] = fl_service_url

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
        assert len(received) == len(fixture["miners"]) == 3
        final_manifest, _prepared = build_final_manifest(
            received, descriptor, fixture["aggregatorAddress"]
        )
        approval_path.write_text(json.dumps({
            "publisherApproval": fixture["authority"].approve_final_manifest(final_manifest),
        }), encoding="utf-8")

        aggregator = HealChainAggregator(config)
        aggregator._initialize_keys()
        assert aggregator.state.current_model is not None
        assert len(aggregator.state.current_model.get_weights()) == descriptor["totalSize"]
        expected_base_weights = np.concatenate([weight.reshape(-1) for weight in initial_model.get_weights()])
        assert np.allclose(aggregator.state.current_model.get_weights(), expected_base_weights, rtol=0, atol=1e-7)
        original_clock = fixture["authority"]._clock
        fixture["authority"]._clock = lambda: original_clock() + 400
        import types
        import aggregator.src.main as aggregator_main
        actual_time_module = aggregator_main.time
        aggregator_main.time = types.SimpleNamespace(
            time=lambda: int(descriptor["submissionDeadline"]) + 1,
            sleep=time.sleep,
        )
        try:
            received = aggregator._wait_for_submissions()
        finally:
            aggregator_main.time = actual_time_module
        assert all("miner_pk" in item and "score_commit" in item for item in received)
        aggregate = aggregator._secure_aggregate(received)
        weight_map = descriptor["weights"]
        raw_oracle = [
            sum(weight_map[address] * values.get(index, 0) for address, values in plaintexts.items())
            for index in range(descriptor["totalSize"])
        ]
        contributor_counts = [
            sum(index in values for values in plaintexts.values())
            for index in range(descriptor["totalSize"])
        ]
        suppressed_oracle = [
            value if contributors >= descriptor["minCoordinateContributors"] else 0
            for value, contributors in zip(raw_oracle, contributor_counts)
        ]
        weight_sum = sum(weight_map.values())
        expected = [
            value / (descriptor["quantizationScale"] * weight_sum)
            for value in suppressed_oracle
        ]
        assert any(suppressed_oracle), "synthetic training produced no coordinate meeting the contributor threshold"
        assert aggregate == pytest.approx(expected, abs=1e-15)

        # Exercise the production M4 candidate builder/sender and M5 miner
        # verifier against the same disposable backend/DB used above.
        import importlib
        artifact_module = importlib.import_module("model.artifact")
        artifact_module.ARTIFACT_DIR = str(tmp_path / "model-artifacts")
        updated_model, candidate_accuracy, _evaluation_metrics = aggregator._update_and_evaluate(aggregate)
        updated_flat_weights = np.asarray(updated_model.get_weights(), dtype=np.float64)
        expected_updated_weights = expected_base_weights - np.asarray(aggregate, dtype=np.float64)
        assert np.allclose(updated_flat_weights, expected_updated_weights, rtol=0, atol=1e-6), (
            "aggregator must subtract the miner's old-minus-trained gradient to follow descent"
        )
        assert aggregate[16] < 0 and updated_flat_weights[16] > expected_base_weights[16], (
            "the actual positive-label training fixture must move its trained coordinate downhill"
        )
        # Match the explicit v2 round restoration performed by run() after
        # TaskState.update_model advances the legacy iterative counter.
        aggregator.state.round = int(descriptor["round"])
        candidate = aggregator._form_candidate(updated_model, candidate_accuracy, received)
        assert len(candidate["model_hash"].removeprefix("0x")) == 64
        candidate_task = requests.get(f"{backend_url}/tasks/{task_id}", timeout=10)
        assert candidate_task.status_code == 200, candidate_task.text
        persisted_candidate = candidate_task.json()["block"]
        assert persisted_candidate and persisted_candidate["candidateHash"] == candidate["hash"]
        assert persisted_candidate["round"] == descriptor["round"]

        miner_votes = {}
        for miner in fixture["miners"]:
            service_url = fl_services_by_address[miner["address"].lower()]
            vote = requests.post(
                f"{service_url}/api/verify",
                json={"taskID": task_id, "minerAddress": miner["address"]},
                timeout=30,
            )
            assert vote.status_code == 200, vote.text
            assert vote.json()["verification"]["verdict"] == "VALID"
            miner_votes[miner["address"]] = vote.json()["verification"]["verdict"]
        consensus = requests.get(f"{backend_url}/verification/consensus/{task_id}", timeout=10)
        assert consensus.status_code == 200, consensus.text
        assert consensus.json()["approved"] is True
        assert consensus.json()["validVotes"] == 3
        print(json.dumps({
            "rawOracle": raw_oracle,
            "contributorCounts": contributor_counts,
            "suppressedOracle": suppressed_oracle,
            "normalizedOracle": expected,
            "normalizedRecovered": aggregate,
            "maxAbsoluteError": max(abs(a - b) for a, b in zip(aggregate, expected)),
            "minerTraining": miner_training_results,
            "aggregatorMetrics": aggregator._last_nife_v2_metrics,
            "candidateModelHash": candidate["model_hash"],
            "candidateRound": candidate["round"],
            "minerVotes": miner_votes,
            "verificationConsensus": consensus.json(),
        }, sort_keys=True))

        stored = receiver.fetch_nife_v2_session()
        assert stored and stored["status"] == "KEYS_RELEASED"
        assert stored["finalManifestHash"] == sha256_hex(canonical_json(final_manifest))
    finally:
        for fl_service_process in list(fl_service_processes):
            fl_service_process.terminate()
            try:
                fl_service_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                fl_service_process.kill()
                fl_service_process.wait(timeout=5)
        for log_handle in fl_log_handles:
            if not log_handle.closed:
                log_handle.close()
        if tp_server is not None:
            tp_server.shutdown()
        if backend_process is not None:
            backend_process.terminate()
            try:
                backend_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                backend_process.kill()
                backend_process.wait(timeout=5)
        model_server.shutdown()
        model_server.server_close()
