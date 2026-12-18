import pytest

from nife_protocol_v2.incentive import score_update_commitment


VECTOR = {
    "chain_id": 31337,
    "verifying_contract": "0x1111111111111111111111111111111111111111",
    "task_id": "INCENTIVE-V2-FIXTURE",
    "round_no": 7,
    "session_id": "12345678-1234-5678-9abc-def012345678",
    "miner_address": "0x2222222222222222222222222222222222222222",
    "payload_hash": "0x" + "33" * 32,
    "score_uint": 123456789,
    "nonce": "0x" + "44" * 32,
}
EXPECTED = "0xdf87564e8880bb4957913bac9b999d99483c94530e73070a1e1043bd00d63c12"


def test_abi_typed_incentive_commitment_vector():
    assert score_update_commitment(**VECTOR) == EXPECTED


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("chain_id", 31338),
        ("verifying_contract", "0x3333333333333333333333333333333333333333"),
        ("task_id", "INCENTIVE-V2-OTHER"),
        ("score_uint", 123456790),
        ("round_no", 8),
        ("session_id", "22345678-1234-5678-9abc-def012345678"),
        ("payload_hash", "0x" + "34" * 32),
        ("nonce", "0x" + "45" * 32),
        ("miner_address", "0x3333333333333333333333333333333333333333"),
    ],
)
def test_commitment_changes_when_bound_value_changes(field, replacement):
    fields = {**VECTOR, field: replacement}
    assert score_update_commitment(**fields) != EXPECTED


def test_score_above_contract_limit_is_rejected():
    with pytest.raises(ValueError, match="score"):
        score_update_commitment(**{**VECTOR, "score_uint": 1 << 128})


@pytest.mark.parametrize(
    "replacement",
    [
        {"miner_address": "0x1234"},
        {"payload_hash": "0xzz" + "00" * 31},
        {"nonce": "not-bytes32"},
        {"task_id": "non-ascii-\N{SNOWMAN}"},
        {"session_id": "not-a-uuid"},
        {"chain_id": -1},
    ],
)
def test_malformed_commitment_fields_are_rejected(replacement):
    with pytest.raises(ValueError):
        score_update_commitment(**{**VECTOR, **replacement})
