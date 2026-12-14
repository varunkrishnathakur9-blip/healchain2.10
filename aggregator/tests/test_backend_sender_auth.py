import os
import sys
from unittest.mock import Mock, patch

from eth_account import Account
from eth_account.messages import encode_defunct

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from backend_iface.sender import BackendSender


def _wallet():
    return Account.from_key((1).to_bytes(32, byteorder="big"))


def _nonce_message(address: str, task_id: str, nonce: str = "ab" * 32) -> str:
    return (
        "HealChain Authentication\n"
        f"Address: {address.lower()}\n"
        "Action: aggregator.publish\n"
        f"Resource: {task_id}\n"
        f"Nonce: {nonce}"
    )


def _response(status_code: int, body=None):
    response = Mock()
    response.status_code = status_code
    response.json.return_value = body or {}
    return response


def test_publish_requests_task_scoped_nonce_signs_exact_message_and_sends_auth_fields(monkeypatch, caplog):
    private_key = _wallet()
    address = private_key.address
    task_id = "synthetic-task-42"
    message = _nonce_message(address, task_id)
    nonce_response = _response(201, {"message": message, "expiresAt": "2099-01-01T00:00:00.000Z"})
    publish_response = _response(200)
    monkeypatch.setenv("AGGREGATOR_SK", "1")
    monkeypatch.setenv("AGGREGATOR_ADDRESS", address.lower())
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender(task_id)

    payload = {
        "task_id": task_id,
        "model_hash": "0xmodel",
        "accuracy": 0.875,
        "participants": ["0xminer"],
        "score_commits": ["0xcommit"],
        "verification": "MAJORITY_VALID",
    }
    with patch("backend_iface.sender.requests.post", side_effect=[nonce_response, publish_response]) as post:
        assert sender.publish_payload(payload) is True

    assert post.call_count == 2
    nonce_call, publish_call = post.call_args_list
    assert nonce_call.args[0] == "http://backend.test/auth/nonce"
    assert nonce_call.kwargs["json"] == {
        "address": address,
        "action": "aggregator.publish",
        "resource": task_id,
    }

    sent = publish_call.kwargs["json"]
    assert sent["taskID"] == task_id
    assert sent["modelHash"] == "0xmodel"
    assert sent["accuracy"] == 875000
    assert sent["miners"] == ["0xminer"]
    assert sent["scoreCommits"] == ["0xcommit"]
    assert sent["verification"] == "MAJORITY_VALID"
    assert sent["address"] == address
    assert sent["message"] == message
    assert message not in caplog.text
    assert sent["signature"] not in caplog.text
    recovered = Account.recover_message(
        encode_defunct(text=message), signature=sent["signature"]
    )
    assert recovered.lower() == address.lower()


def test_nonce_issuance_failure_does_not_send_unauthenticated_publish(monkeypatch):
    private_key = _wallet()
    address = private_key.address
    monkeypatch.setenv("AGGREGATOR_SK", "1")
    monkeypatch.setenv("AGGREGATOR_ADDRESS", address)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender("synthetic-task-42")

    with patch("backend_iface.sender.requests.post", return_value=_response(503)) as post:
        assert sender.publish_payload({"task_id": "synthetic-task-42"}) is False

    assert post.call_count == 1
    assert post.call_args.args[0] == "http://backend.test/auth/nonce"


def test_wrong_nonce_scope_or_signer_identity_never_reaches_publish(monkeypatch, caplog):
    private_key = _wallet()
    address = private_key.address
    synthetic_secret = "0x" + ("0" * 63) + "1"
    monkeypatch.setenv("AGGREGATOR_SK", synthetic_secret)
    monkeypatch.setenv("AGGREGATOR_ADDRESS", address)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender("synthetic-task-42")
    wrong_scope = _response(
        201,
        {"message": _nonce_message(address, "other-task"), "expiresAt": "2099-01-01T00:00:00Z"},
    )

    with patch("backend_iface.sender.requests.post", return_value=wrong_scope) as post:
        assert sender.publish_payload({"task_id": "synthetic-task-42"}) is False
    assert post.call_count == 1

    monkeypatch.setenv("AGGREGATOR_ADDRESS", "0x0000000000000000000000000000000000000002")
    with patch("backend_iface.sender.requests.post") as post:
        assert sender.publish_payload({"task_id": "synthetic-task-42"}) is False
    post.assert_not_called()
    assert synthetic_secret not in caplog.text


def test_payload_task_mismatch_is_rejected_before_nonce_request(monkeypatch):
    private_key = _wallet()
    monkeypatch.setenv("AGGREGATOR_SK", "1")
    monkeypatch.setenv("AGGREGATOR_ADDRESS", private_key.address)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender("expected-task")

    with patch("backend_iface.sender.requests.post") as post:
        assert sender.publish_payload({"task_id": "different-task"}) is False
    post.assert_not_called()


def test_invalid_signing_key_does_not_request_nonce_or_publish(monkeypatch):
    monkeypatch.setenv("AGGREGATOR_SK", "not-a-private-scalar")
    monkeypatch.delenv("AGGREGATOR_ADDRESS", raising=False)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender("synthetic-task-42")

    with patch("backend_iface.sender.requests.post") as post:
        assert sender.publish_payload({"task_id": "synthetic-task-42"}) is False
    post.assert_not_called()
