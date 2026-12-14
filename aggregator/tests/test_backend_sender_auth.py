import os
import sys
from dataclasses import FrozenInstanceError
from unittest.mock import Mock, patch

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from backend_iface.sender import BackendSender
from config.curve import G
from crypto.ec_utils import serialize_point
from state.task_config import TaskConfiguration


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


def _round_reset_message(address: str, task_id: str, round_no: int, nonce: str = "cd" * 32) -> str:
    return (
        "HealChain Authentication\n"
        f"Address: {address.lower()}\n"
        "Action: aggregator.reset-round\n"
        f"Resource: {task_id}:round:{round_no}\n"
        f"Nonce: {nonce}"
    )


def _response(status_code: int, body=None):
    response = Mock()
    response.status_code = status_code
    response.json.return_value = body or {}
    return response


def _task_config(task_id: str, scalar: int = 1) -> TaskConfiguration:
    return TaskConfiguration(
        task_id=task_id,
        aggregator_address=Account.from_key(scalar.to_bytes(32, "big")).address,
        aggregator_private_scalar=scalar,
        aggregator_public_key=serialize_point(scalar * G),
        publisher_public_key=serialize_point(9 * G),
    )


@pytest.fixture(autouse=True)
def _disable_metrics_side_effect(monkeypatch):
    monkeypatch.setattr("backend_iface.sender.record_metric_event", lambda **kwargs: None)


def test_publish_requests_task_scoped_nonce_signs_exact_message_and_sends_auth_fields(monkeypatch, caplog):
    private_key = _wallet()
    address = private_key.address
    task_id = "synthetic-task-42"
    message = _nonce_message(address, task_id)
    nonce_response = _response(201, {"message": message, "expiresAt": "2099-01-01T00:00:00.000Z"})
    publish_response = _response(200)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    task_config = _task_config(task_id)
    sender = BackendSender(task_config)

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
    with pytest.raises(FrozenInstanceError):
        task_config.task_id = "other-task"


def test_candidate_broadcast_uses_internal_auth_and_preserves_existing_payload(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    token = "synthetic-internal-token-" + ("a" * 32)
    monkeypatch.setenv("AGGREGATOR_INTERNAL_TOKEN", token)
    sender = BackendSender(_task_config("candidate-task"))
    candidate = {
        "task_id": "candidate-task",
        "round": 2,
        "model_hash": "0x" + ("11" * 32),
        "model_link": "https://models.invalid/synthetic",
        "accuracy": 0.52123456,
        "participants": ["synthetic-pk"],
        "score_commits": ["ab" * 32],
        "aggregator_pk": "synthetic-pk",
        "hash": "cd" * 32,
        "signatureA": "ef" * 64,
        "timestamp": 1_800_000_000,
        "model_metadata": {"modelType": "synthetic"},
    }
    with patch("backend_iface.sender.requests.post", return_value=_response(200)) as post:
        assert sender.broadcast_candidate(candidate) is True
    call = post.call_args
    assert call.args[0] == "http://backend.test/aggregator/submit-candidate"
    assert call.kwargs["headers"] == {"Authorization": f"Bearer {token}"}
    assert call.kwargs["json"]["accuracy"] == 521234
    assert call.kwargs["json"]["modelMetadata"] == {"modelType": "synthetic"}


def test_candidate_broadcast_fails_closed_without_internal_token(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    monkeypatch.delenv("AGGREGATOR_INTERNAL_TOKEN", raising=False)
    sender = BackendSender(_task_config("candidate-task"))
    with patch("backend_iface.sender.requests.post") as post:
        assert sender.broadcast_candidate({"task_id": "candidate-task"}) is False
    post.assert_not_called()


def test_nonce_issuance_failure_does_not_send_unauthenticated_publish(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender(_task_config("synthetic-task-42"))

    with patch("backend_iface.sender.requests.post", return_value=_response(503)) as post:
        assert sender.publish_payload({"task_id": "synthetic-task-42"}) is False

    assert post.call_count == 1
    assert post.call_args.args[0] == "http://backend.test/auth/nonce"


def test_wrong_nonce_scope_never_reaches_publish(monkeypatch, caplog):
    private_key = _wallet()
    address = private_key.address
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender(_task_config("synthetic-task-42"))
    wrong_scope = _response(
        201,
        {"message": _nonce_message(address, "other-task"), "expiresAt": "2099-01-01T00:00:00Z"},
    )

    with patch("backend_iface.sender.requests.post", return_value=wrong_scope) as post:
        assert sender.publish_payload({"task_id": "synthetic-task-42"}) is False
    assert post.call_count == 1

    assert "private" not in caplog.text.lower()


def test_payload_task_mismatch_is_rejected_before_nonce_request(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender(_task_config("expected-task"))

    with patch("backend_iface.sender.requests.post") as post:
        assert sender.publish_payload({"task_id": "different-task"}) is False
    post.assert_not_called()


def test_invalid_or_wrong_task_credentials_are_rejected_before_sender_creation():
    address = Account.from_key((2).to_bytes(32, "big")).address
    with pytest.raises(ValueError, match="does not match selected aggregator"):
        TaskConfiguration(
            task_id="synthetic-task-42",
            aggregator_address=address,
            aggregator_private_scalar=1,
            aggregator_public_key=serialize_point(G),
            publisher_public_key=serialize_point(9 * G),
        )


def test_round_reset_uses_selected_wallet_and_task_round_scoped_single_use_proof(monkeypatch):
    task_id = "reset-synthetic-task"
    round_no = 7
    wallet = _wallet()
    message = _round_reset_message(wallet.address, task_id, round_no)
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender(_task_config(task_id))
    nonce_response = _response(201, {"message": message})
    reset_response = _response(200)

    with patch("backend_iface.sender.requests.post", side_effect=[nonce_response, reset_response]) as post:
        assert sender.reset_round(expected_round=round_no, model_link="ipfs://synthetic") is True

    nonce_call, reset_call = post.call_args_list
    assert nonce_call.kwargs["json"] == {
        "address": wallet.address,
        "action": "aggregator.reset-round",
        "resource": f"{task_id}:round:{round_no}",
    }
    assert reset_call.kwargs["json"]["expectedRound"] == round_no
    assert reset_call.kwargs["json"]["modelLink"] == "ipfs://synthetic"
    assert reset_call.kwargs["json"]["address"] == wallet.address
    recovered = Account.recover_message(
        encode_defunct(text=message), signature=reset_call.kwargs["json"]["signature"]
    )
    assert recovered.lower() == wallet.address.lower()


def test_round_reset_does_not_submit_without_issued_wallet_nonce(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    sender = BackendSender(_task_config("reset-synthetic-task"))
    sender._round_reset_retry_count = 1
    sender._round_reset_backoff_seconds = 0
    with patch("backend_iface.sender.requests.post", return_value=_response(503)) as post:
        assert sender.reset_round(expected_round=1) is False
    assert post.call_count == 1
