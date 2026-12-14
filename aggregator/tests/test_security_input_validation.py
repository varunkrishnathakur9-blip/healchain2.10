import os
import sys

import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
sys.path.insert(0, SRC_DIR)

from aggregation.collector import (
    collect_and_validate_submissions,
    _normalize_submission,
    _validate_submission_structure,
)
from aggregation import aggregator as aggregation_module
from config.curve import G, P
from crypto.ec_utils import parse_point, parse_hex_point as parse_ec_hex_point, point_add, point_mul, serialize_hex_point
from crypto.ndd_fe import parse_hex_point


VALID_POINT = f"{G.x:x},{G.y:x}"
OFF_CURVE_POINT = "1,1"
OUT_OF_RANGE_POINT = f"{P + G.x:x},{G.y:x}"


def _normalized_sparse_submission(*, ciphertext=VALID_POINT, base_mask=VALID_POINT):
    return {
        "task_id": "INPUT-VALIDATION-TEST",
        "miner_pk": "synthetic-public-key",
        "ciphertext": [ciphertext],
        "score_commit": "synthetic-score-commit",
        "signature": "synthetic-signature",
        "format": "sparse",
        "protocol_version": "nddfe_sparse_v1",
        "ctr": 1,
        "total_size": 1,
        "nonzero_indices": [0],
        "base_mask": base_mask,
    }


def _raw_sparse_submission(*, ciphertext=VALID_POINT, base_mask=VALID_POINT):
    return {
        "id": "synthetic-submission-id",
        "taskID": "INPUT-VALIDATION-TEST",
        "miner_pk": "synthetic-public-key",
        "scoreCommit": "synthetic-score-commit",
        "signature": "synthetic-signature",
        "ciphertext": {
            "format": "sparse",
            "protocolVersion": "nddfe_sparse_v1",
            "ctr": 1,
            "totalSize": 1,
            "nonzeroIndices": [0],
            "values": [ciphertext],
            "baseMask": base_mask,
        },
    }


def test_valid_p256_point_is_accepted_by_both_production_parsers():
    assert parse_hex_point(VALID_POINT) == G
    assert parse_ec_hex_point(VALID_POINT) == G
    assert parse_point(f"{G.x},{G.y}") == G


@pytest.mark.parametrize("point", [OFF_CURVE_POINT, OUT_OF_RANGE_POINT, "zz,12", "1,2,3"])
def test_ndd_fe_parser_rejects_invalid_points(point):
    with pytest.raises(ValueError):
        parse_hex_point(point)


@pytest.mark.parametrize("point", [OFF_CURVE_POINT, OUT_OF_RANGE_POINT, "zz,12", "1,2,3"])
def test_ec_utility_parser_rejects_invalid_points(point):
    with pytest.raises(ValueError):
        parse_ec_hex_point(point)


@pytest.mark.parametrize("point", ["1,1", f"{P + G.x},{G.y}"])
def test_decimal_ec_utility_parser_rejects_invalid_points(point):
    with pytest.raises(ValueError):
        parse_point(point)


@pytest.mark.parametrize(
    "submission",
    [
        _normalized_sparse_submission(ciphertext=OFF_CURVE_POINT),
        _normalized_sparse_submission(ciphertext=OUT_OF_RANGE_POINT),
        _normalized_sparse_submission(ciphertext="zz,12"),
        _normalized_sparse_submission(base_mask=OFF_CURVE_POINT),
        _normalized_sparse_submission(base_mask=OUT_OF_RANGE_POINT),
    ],
)
def test_collector_rejects_invalid_points_before_secure_aggregation(submission):
    with pytest.raises(ValueError):
        _validate_submission_structure(submission, "INPUT-VALIDATION-TEST")


def test_collector_does_not_return_invalid_submission_to_aggregation():
    with pytest.raises(RuntimeError, match="Insufficient valid submissions"):
        collect_and_validate_submissions(
            submissions=[_raw_sparse_submission(ciphertext=OFF_CURVE_POINT)],
            task_id="INPUT-VALIDATION-TEST",
            min_participants=1,
        )


@pytest.mark.parametrize(
    "submission",
    [
        {"taskID": "INPUT-VALIDATION-TEST", "ciphertext": [VALID_POINT]},
        {"taskID": "INPUT-VALIDATION-TEST", "format": "dense", "ciphertext": [VALID_POINT]},
        {"taskID": "INPUT-VALIDATION-TEST", "format": "future-v9", "ciphertext": [VALID_POINT]},
    ],
)
def test_collector_rejects_dense_missing_and_unknown_formats(submission):
    with pytest.raises(ValueError, match="explicitly identify|only explicit sparse"):
        _normalize_submission(submission)


def test_collector_rejects_mixed_sparse_and_dense_batch_before_filtering():
    with pytest.raises(ValueError, match="Mixed or unsupported"):
        collect_and_validate_submissions(
            submissions=[
                _raw_sparse_submission(),
                {
                    "taskID": "INPUT-VALIDATION-TEST",
                    "format": "dense",
                    "ciphertext": [VALID_POINT],
                },
            ],
            task_id="INPUT-VALIDATION-TEST",
            min_participants=1,
        )


def test_collector_rejects_malformed_explicit_sparse_structure():
    malformed = _raw_sparse_submission()
    malformed["ciphertext"]["nonzeroIndices"] = [0, 0]
    with pytest.raises(RuntimeError, match="Insufficient valid submissions"):
        collect_and_validate_submissions(
            submissions=[malformed],
            task_id="INPUT-VALIDATION-TEST",
            min_participants=1,
        )


@pytest.mark.parametrize(
    "format_value",
    [None, "dense", "unknown-v2"],
)
def test_secure_aggregate_rejects_non_sparse_before_crypto_dispatch(format_value, monkeypatch):
    dense_called = False

    def forbidden_dense(*args, **kwargs):
        nonlocal dense_called
        dense_called = True
        raise AssertionError("Dense aggregation must not be called")

    monkeypatch.setattr(aggregation_module, "_secure_aggregate_dense", forbidden_dense)
    submission = {"ciphertext": [VALID_POINT]}
    if format_value is not None:
        submission["format"] = format_value
    with pytest.raises(ValueError, match="explicitly tagged sparse"):
        aggregation_module.secure_aggregate(
            submissions=[submission], skFE=1, skA=7, pkTP=G, weights=[1]
        )
    assert not dense_called


def test_secure_aggregate_rejects_mixed_formats_before_crypto_dispatch():
    with pytest.raises(ValueError, match="explicitly tagged sparse"):
        aggregation_module.secure_aggregate(
            submissions=[
                _normalized_sparse_submission(),
                {"format": "dense", "ciphertext": [VALID_POINT]},
            ],
            skFE=1,
            skA=7,
            pkTP=G,
            weights=[1, 1],
        )


def test_secure_aggregate_rejects_invalid_point_before_bsgs_recovery(monkeypatch):
    bsgs_called = False

    def unexpected_bsgs_call(*args, **kwargs):
        nonlocal bsgs_called
        bsgs_called = True
        raise AssertionError("BSGS must not receive an invalid EC point")

    monkeypatch.setattr(aggregation_module, "recover_vector", unexpected_bsgs_call)
    with pytest.raises(ValueError):
        aggregation_module.secure_aggregate(
            submissions=[
                {
                    "format": "sparse",
                    "protocol_version": "nddfe_sparse_v1",
                    "ctr": 1,
                    "total_size": 1,
                    "nonzero_indices": [0],
                    "base_mask": VALID_POINT,
                    "ciphertext": [OFF_CURVE_POINT],
                }
            ],
            skFE=1,
            weights=[1],
            skA=7,
            pkTP=G,
        )
    assert not bsgs_called


def test_valid_sparse_secure_aggregation_output_is_unchanged():
    sk_agg = 7
    base_mask = point_mul(G, 19)
    encrypted_value = point_add(base_mask, point_mul(point_mul(G, sk_agg), 3))
    result = aggregation_module.secure_aggregate(
        submissions=[
            {
                "format": "sparse",
                "protocol_version": "nddfe_sparse_v1",
                "ctr": 1,
                "total_size": 1,
                "nonzero_indices": [0],
                "base_mask": serialize_hex_point(base_mask),
                "ciphertext": [serialize_hex_point(encrypted_value)],
            }
        ],
        skFE=1,
        skA=sk_agg,
        pkTP=G,
        weights=[1],
    )
    assert result == [3 / 1_000_000]
