import os
import sys
import base64
from types import SimpleNamespace
from unittest.mock import Mock

from eth_account import Account
from eth_account.messages import encode_defunct

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import api_service
from backend_iface.receiver import BackendReceiver
from state.key_manager import KeyManager
from config.curve import G
from crypto.ec_utils import serialize_point
from state.task_config import TaskConfiguration


def test_aggregate_endpoint_requires_backend_service_credential(monkeypatch):
    token = "synthetic-internal-service-token"
    monkeypatch.setenv("AGGREGATOR_INTERNAL_TOKEN", token)
    monkeypatch.setattr(api_service, "_task_configuration", lambda task_id, address: SimpleNamespace(task_id=task_id))

    class CompletedThread:
        def __init__(self, target, daemon):
            self.target = target
            self.name = "synthetic-completed-thread"

        def start(self):
            original_current_thread = api_service.threading.current_thread
            api_service.threading.current_thread = lambda: self
            try:
                self.target()
            finally:
                api_service.threading.current_thread = original_current_thread

        def is_alive(self):
            return False

    class FakeAggregator:
        def __init__(self, config):
            self.task_id = config.task_id

        def run(self):
            return None

    monkeypatch.setattr(api_service.threading, "Thread", CompletedThread)
    monkeypatch.setattr(api_service, "HealChainAggregator", FakeAggregator)
    client = api_service.app.test_client()
    body = {"taskID": "internal-auth-test", "aggregatorAddress": "0x0000000000000000000000000000000000000001"}

    assert client.post("/api/aggregate", json=body).status_code == 401
    assert client.post("/api/aggregate", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    accepted = client.post("/api/aggregate", json=body, headers={"Authorization": f"Bearer {token}"})
    assert accepted.status_code == 200
    assert "internal-auth-test" not in api_service.running_aggregators
    api_service.aggregator_errors.pop("internal-auth-test", None)


def test_backend_receiver_sends_internal_credential_for_key_derivation(monkeypatch):
    token = "synthetic-receiver-token-" + ("a" * 32)
    monkeypatch.setenv("AGGREGATOR_INTERNAL_TOKEN", token)
    response = Mock(status_code=200)
    response.json.return_value = {
        "taskID": "receiver-task", "publisher": "0x01", "minerPublicKeys": [], "nonceTP": "00"
    }
    get_request = Mock(return_value=response)
    monkeypatch.setattr("backend_iface.receiver.requests.get", get_request)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")

    receiver = BackendReceiver("receiver-task")
    assert receiver.fetch_key_derivation_metadata() is not None
    request_call = get_request.call_args
    assert request_call.kwargs["headers"] == {"Authorization": f"Bearer {token}"}


def test_backend_receiver_authenticates_each_submission_read_with_task_scoped_wallet_nonce(monkeypatch):
    scalar = 1
    account = Account.from_key(scalar.to_bytes(32, "big"))
    config = TaskConfiguration(
        task_id="receiver-task",
        aggregator_address=account.address,
        aggregator_private_scalar=scalar,
        aggregator_public_key=serialize_point(G),
        publisher_public_key=serialize_point(9 * G),
    )
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    nonce_requests = []
    read_requests = []

    class Response:
        def __init__(self, status, body):
            self.status_code = status
            self._body = body

        def json(self):
            return self._body

    def post(url, json, timeout):
        nonce_requests.append(dict(json))
        action = json["action"]
        resource = json["resource"]
        nonce = "ab" * 32 if action.endswith("list-submissions") else "cd" * 32
        message = (
            "HealChain Authentication\n"
            f"Address: {account.address.lower()}\n"
            f"Action: {action}\nResource: {resource}\nNonce: {nonce}"
        )
        return Response(201, {"message": message})

    metadata = [{"id": "gradient-1"}]
    def get(url, headers, timeout):
        read_requests.append((url, headers))
        if url.endswith("/submissions"):
            return Response(200, metadata)
        return Response(200, {"ciphertext": {"values": ["synthetic"]}})

    monkeypatch.setattr("backend_iface.receiver.requests.post", post)
    monkeypatch.setattr("backend_iface.receiver.requests.get", get)
    receiver = BackendReceiver(config)
    assert receiver.fetch_submissions() == [{"id": "gradient-1", "ciphertext": {"values": ["synthetic"]}}]
    assert [(item["action"], item["resource"]) for item in nonce_requests] == [
        ("aggregator.list-submissions", "receiver-task"),
        ("aggregator.get-submission-ciphertext", "receiver-task:gradient-1"),
    ]
    for _url, headers in read_requests:
        message = base64.urlsafe_b64decode(headers["X-Wallet-Message-Base64"] + "==").decode()
        assert headers["X-Wallet-Signature"].startswith("0x")
        recovered = Account.recover_message(encode_defunct(text=message), signature=headers["X-Wallet-Signature"])
        assert recovered.lower() == account.address.lower()
        assert headers["X-Wallet-Address"].lower() == account.address.lower()


def test_key_manager_derives_from_the_canonical_verified_metadata_key_list():
    from Crypto.Hash import keccak

    task_id = "synthetic-verified-task"
    publisher = "0x000000000000000000000000000000000000000a"
    verified_keys = ["bb,02", "aa,01", "cc,03"]
    nonce = "12" * 32
    manager = KeyManager.__new__(KeyManager)
    manager.task_id = task_id
    actual = manager.derive_skfe_from_task(publisher, verified_keys, nonce)

    canonical_input = "||".join([publisher.lower(), *sorted(verified_keys), task_id, nonce])
    hasher = keccak.new(digest_bits=256)
    hasher.update(canonical_input.encode("utf-8"))
    expected = int(hasher.hexdigest(), 16) % int(
        "ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551", 16
    )
    assert actual == expected
