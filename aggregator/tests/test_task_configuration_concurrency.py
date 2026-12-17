import os
import sys
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from Crypto.Hash import keccak

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import api_service
from backend_iface.sender import BackendSender
from config.curve import G
from crypto.ec_utils import serialize_point
from state.task_config import TaskKeyRegistry
from state.key_manager import KeyManager
from config.curve import N


def _public_keys(task_id: str, scalar: int) -> dict[str, str]:
    return {
        "taskID": task_id,
        "aggregatorAddress": Account.from_key(scalar.to_bytes(32, "big")).address,
        "aggregatorPublicKey": serialize_point(scalar * G),
        "tpPublicKey": serialize_point(17 * G),
    }


def _wait_until(predicate, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for task thread state")


def _request(task_id: str, address: str):
    with api_service.app.test_client() as client:
        return client.post(
            "/api/aggregate",
            json={"taskID": task_id, "aggregatorAddress": address},
            headers={"Authorization": f"Bearer {os.environ['AGGREGATOR_INTERNAL_TOKEN']}"},
        )


@pytest.fixture(autouse=True)
def _reset_api_service_state(monkeypatch):
    monkeypatch.setenv("AGGREGATOR_INTERNAL_TOKEN", "synthetic-task-service-token-0123456789")
    monkeypatch.setattr(api_service, "_task_key_registry", None)
    with api_service._running_lock:
        api_service.running_aggregators.clear()
        api_service.aggregator_errors.clear()
    yield
    with api_service._running_lock:
        api_service.running_aggregators.clear()


def test_different_task_identities_publish_concurrently_without_environment_cross_talk(monkeypatch):
    keys_by_task = {"task-A": _public_keys("task-A", 1), "task-B": _public_keys("task-B", 2)}
    registry = TaskKeyRegistry(
        {
            keys_by_task["task-A"]["aggregatorAddress"]: 1,
            keys_by_task["task-B"]["aggregatorAddress"]: 2,
        }
    )
    api_service.configure_task_key_registry(registry)
    api_service.running_aggregators.clear()
    api_service.aggregator_errors.clear()

    lookup_barrier = threading.Barrier(2)
    publish_nonce_barrier = threading.Barrier(2)
    both_aggregators_running = threading.Barrier(2)
    results = {}
    posted = {}
    nonce_requests = {}
    result_lock = threading.Lock()
    env_before = {
        name: os.environ.get(name)
        for name in ("TASK_ID", "AGGREGATOR_ADDRESS", "AGGREGATOR_PK", "TP_PUBLIC_KEY", "AGGREGATOR_SK")
    }

    class StubReceiver:
        def __init__(self, task_id):
            self.task_id = task_id

        def fetch_task_details(self):
            return {"protocolVersion": "nddfe_sparse_v1"}

        def fetch_task_public_keys(self):
            lookup_barrier.wait(timeout=3)
            return keys_by_task[self.task_id]

    class StubAggregator:
        def __init__(self, task_config):
            self.task_config = task_config

        def run(self):
            both_aggregators_running.wait(timeout=3)
            sender = BackendSender(self.task_config)
            success = sender.publish_payload({"task_id": self.task_config.task_id})
            with result_lock:
                results[self.task_config.task_id] = success

    class Response:
        def __init__(self, status, body=None):
            self.status_code = status
            self._body = body or {}

        def json(self):
            return self._body

    def fake_post(url, json, timeout):
        if url.endswith("/auth/nonce"):
            publish_nonce_barrier.wait(timeout=3)
            address = json["address"]
            task_id = json["resource"]
            nonce_requests[task_id] = dict(json)
            message = (
                "HealChain Authentication\n"
                f"Address: {address.lower()}\n"
                "Action: aggregator.publish\n"
                f"Resource: {task_id}\n"
                f"Nonce: {('ab' if task_id == 'task-A' else 'cd') * 32}"
            )
            return Response(201, {"message": message})
        task_id = json["taskID"]
        recovered = Account.recover_message(
            encode_defunct(text=json["message"]), signature=json["signature"]
        )
        assert recovered.lower() == json["address"].lower()
        assert recovered.lower() == keys_by_task[task_id]["aggregatorAddress"].lower()
        assert json["message"].split("Resource: ", 1)[1].splitlines()[0] == task_id
        posted[task_id] = json
        return Response(200)

    monkeypatch.setattr(api_service, "BackendReceiver", StubReceiver)
    monkeypatch.setattr(api_service, "HealChainAggregator", StubAggregator)
    monkeypatch.setattr("backend_iface.sender.requests.post", fake_post)
    monkeypatch.setattr("backend_iface.sender.record_metric_event", lambda **kwargs: None)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda args: _request(*args),
                [
                    ("task-A", keys_by_task["task-A"]["aggregatorAddress"]),
                    ("task-B", keys_by_task["task-B"]["aggregatorAddress"]),
                ],
            )
        )

    assert [response.status_code for response in responses] == [200, 200]
    _wait_until(lambda: len(results) == 2 and not api_service.running_aggregators)
    assert results == {"task-A": True, "task-B": True}
    assert set(posted) == {"task-A", "task-B"}
    assert nonce_requests["task-A"] == {
        "address": keys_by_task["task-A"]["aggregatorAddress"],
        "action": "aggregator.publish",
        "resource": "task-A",
    }
    assert nonce_requests["task-B"] == {
        "address": keys_by_task["task-B"]["aggregatorAddress"],
        "action": "aggregator.publish",
        "resource": "task-B",
    }
    assert posted["task-A"]["address"].lower() == keys_by_task["task-A"]["aggregatorAddress"].lower()
    assert posted["task-B"]["address"].lower() == keys_by_task["task-B"]["aggregatorAddress"].lower()
    assert env_before == {
        name: os.environ.get(name)
        for name in ("TASK_ID", "AGGREGATOR_ADDRESS", "AGGREGATOR_PK", "TP_PUBLIC_KEY", "AGGREGATOR_SK")
    }


def test_concurrent_duplicate_startup_is_atomic_and_registration_cleans_up(monkeypatch):
    task_keys = _public_keys("same-task", 3)
    api_service.configure_task_key_registry(
        TaskKeyRegistry({task_keys["aggregatorAddress"]: 3})
    )
    api_service.running_aggregators.clear()
    api_service.aggregator_errors.clear()

    lookup_barrier = threading.Barrier(2)
    use_lookup_barrier = [True]
    release_run = threading.Event()
    started = threading.Event()
    start_count = 0
    count_lock = threading.Lock()

    class StubReceiver:
        def __init__(self, task_id):
            self.task_id = task_id

        def fetch_task_details(self):
            return {"protocolVersion": "nddfe_sparse_v1"}

        def fetch_task_public_keys(self):
            if use_lookup_barrier[0]:
                lookup_barrier.wait(timeout=3)
            return task_keys

    class StubAggregator:
        def __init__(self, task_config):
            self.task_config = task_config

        def run(self):
            nonlocal start_count
            with count_lock:
                start_count += 1
            started.set()
            release_run.wait(timeout=3)

    monkeypatch.setattr(api_service, "BackendReceiver", StubReceiver)
    monkeypatch.setattr(api_service, "HealChainAggregator", StubAggregator)
    address = task_keys["aggregatorAddress"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_request, "same-task", address) for _ in range(2)]
        responses = [future.result(timeout=3) for future in futures]

    assert sorted(response.status_code for response in responses) == [200, 400]
    assert started.wait(timeout=2)
    assert start_count == 1
    release_run.set()
    _wait_until(lambda: not api_service.running_aggregators)

    # The same task may start again after completion, proving cleanup occurred.
    use_lookup_barrier[0] = False
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(_request, "same-task", address).result(timeout=3)
    assert response.status_code == 200
    _wait_until(lambda: not api_service.running_aggregators)
    assert start_count == 2


def test_failed_task_execution_does_not_leave_stale_registration(monkeypatch):
    task_keys = _public_keys("failing-task", 4)
    api_service.configure_task_key_registry(
        TaskKeyRegistry({task_keys["aggregatorAddress"]: 4})
    )
    api_service.running_aggregators.clear()
    api_service.aggregator_errors.clear()

    class StubReceiver:
        def __init__(self, task_id):
            self.task_id = task_id

        def fetch_task_details(self):
            return {"protocolVersion": "nddfe_sparse_v1"}

        def fetch_task_public_keys(self):
            return task_keys

    class FailingAggregator:
        def __init__(self, task_config):
            pass

        def run(self):
            raise RuntimeError("synthetic startup failure")

    monkeypatch.setattr(api_service, "BackendReceiver", StubReceiver)
    monkeypatch.setattr(api_service, "HealChainAggregator", FailingAggregator)
    response = _request("failing-task", task_keys["aggregatorAddress"])
    assert response.status_code == 200
    _wait_until(lambda: not api_service.running_aggregators)
    assert "synthetic startup failure" in api_service.aggregator_errors["failing-task"]


def test_key_manager_uses_task_local_keys_and_preserves_functional_key_derivation(monkeypatch):
    task_id = "crypto-regression-task"
    task_keys = _public_keys(task_id, 5)
    config = TaskKeyRegistry({task_keys["aggregatorAddress"]: 5}).for_task(
        task_id=task_id,
        selected_address=task_keys["aggregatorAddress"],
        public_keys=task_keys,
    )
    metadata = {
        "taskID": task_id,
        "aggregatorAddress": task_keys["aggregatorAddress"],
        "publisher": "0xABCDEF0123456789",
        "minerPublicKeys": ["02ff", "03aa"],
        "nonceTP": "cd" * 32,
        "minerCount": 2,
    }

    monkeypatch.setenv("AGGREGATOR_SK", "999")
    monkeypatch.setenv("AGGREGATOR_PK", "invalid stale key")
    monkeypatch.setenv("TP_PUBLIC_KEY", "invalid stale publisher key")

    key_manager = KeyManager(config)
    key_manager.load(metadata=metadata, task_public_keys=config.public_keys())

    canonical = "||".join(
        [metadata["publisher"].lower(), *sorted(metadata["minerPublicKeys"]), task_id, metadata["nonceTP"]]
    )
    hasher = keccak.new(digest_bits=256)
    hasher.update(canonical.encode("utf-8"))
    expected_skfe = int(hasher.hexdigest(), 16) % N

    assert key_manager.skA == 5
    assert key_manager.pkA == 5 * G
    assert key_manager.pkTP == 17 * G
    assert key_manager.skFE == expected_skfe


def test_keyring_is_loaded_as_an_immutable_startup_snapshot_without_secret_repr(monkeypatch):
    secret_scalar = 123456789012345678901234567890
    task_keys = _public_keys("keyring-task", secret_scalar)
    scalar_text = str(secret_scalar)
    monkeypatch.setenv(
        "AGGREGATOR_KEYRING",
        json.dumps({task_keys["aggregatorAddress"]: scalar_text}),
    )
    monkeypatch.delenv("AGGREGATOR_SK", raising=False)
    monkeypatch.delenv("FE_FUNCTION_KEY", raising=False)

    registry = TaskKeyRegistry.from_environment()
    monkeypatch.setenv("AGGREGATOR_KEYRING", "{}")
    config = registry.for_task(
        task_id="keyring-task",
        selected_address=task_keys["aggregatorAddress"],
        public_keys=task_keys,
    )

    assert config.aggregator_private_scalar == secret_scalar
    assert scalar_text not in repr(config)
    assert scalar_text not in repr(registry)
