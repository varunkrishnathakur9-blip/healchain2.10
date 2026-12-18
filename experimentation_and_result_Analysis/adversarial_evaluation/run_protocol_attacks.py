"""Execute bounded miner-controlled update attacks through real NIFE v2 code."""
from __future__ import annotations

import importlib.util
import json
import math
import os
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "aggregator" / "src"))

TEST_HELPER = ROOT / "tests" / "nife_v2" / "test_authority_aggregator.py"
spec = importlib.util.spec_from_file_location("healchain_nife_v2_adversarial_fixture", TEST_HELPER)
helper = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(helper)

from nife_protocol_v2.protocol import sign_manifest  # noqa: E402
from aggregator.src.crypto.nife_v2 import aggregate_v2_session, build_final_manifest  # noqa: E402
from crypto.bsgs import recover_vector  # noqa: E402
from fl_client.src.crypto.nife_v2 import encrypt_v2_submission  # noqa: E402
from tp_client.authority import aggregator_key_binding_message, final_manifest_message  # noqa: E402


HONEST = {
    "miner-1": [10, -4, 7, 2],
    "miner-2": [2, 4, -5, 3],
    "miner-3": [-6, 8, 3, -9],
}
WEIGHTS_BY_POSITION = [1, 2, 3]


def vectors_for(case: str, factor: int = 1) -> tuple[list[list[int]], int]:
    vectors = [list(HONEST[f"miner-{i}"]) for i in range(1, 4)]
    malicious_index = 2
    if case == "scaled_update":
        vectors[malicious_index] = [factor * v for v in vectors[malicious_index]]
    elif case == "sign_flip":
        vectors[malicious_index] = [-v for v in vectors[malicious_index]]
    elif case == "norm_matched_random":
        # Fixed nonzero integer direction with scale chosen to approximate the
        # original malicious miner's L2 norm; only the miner-controlled update
        # is replaced.
        direction = [3, -1, 2, -2]
        original_norm = math.sqrt(sum(v * v for v in vectors[malicious_index]))
        direction_norm = math.sqrt(sum(v * v for v in direction))
        vectors[malicious_index] = [
            int(round(v * original_norm / direction_norm)) for v in direction
        ]
        vectors[malicious_index] = [v or 1 for v in vectors[malicious_index]]
    elif case not in {"honest", "false_score_only"}:
        raise ValueError(f"unknown attack case {case}")
    return vectors, 100


def run_case(case: str, output_dir: Path, factor: int = 1) -> dict:
    task_id = f"ADV-{case}-{factor}"
    fixture_dir = output_dir / f"{case}-{factor}"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixture = helper._new_fixture(
        fixture_dir, task_id=task_id, total_size=4,
        defer_authority_writes=True,
    )
    authority = fixture["authority"]
    descriptor = fixture["descriptor"]
    descriptor["incentiveVersion"] = 2
    descriptor["commitmentContractAddress"] = "0x" + "55" * 20

    # Rebuild the publisher/aggregator approvals after binding incentive-v2
    # fields into the signed session descriptor.
    authority.register_enrollment(
        fixture["enrollmentBundle"]["statement"],
        fixture["enrollmentBundle"]["walletSignature"],
        fixture["enrollmentBundle"]["p256Proof"],
    )
    binding = aggregator_key_binding_message(descriptor)
    descriptor["aggregatorNifeKeyProof"] = sign_manifest(fixture["aggregatorNife"], {
        "domain": "HealChain NIFE v2 aggregator key binding", "message": binding, "role": "nife",
    })
    descriptor["aggregatorTransportKeyProof"] = sign_manifest(fixture["aggregatorTransport"], {
        "domain": "HealChain NIFE v2 aggregator key binding", "message": binding, "role": "transport",
    })
    publisher_approval = authority.approve_session_descriptor(descriptor)
    aggregator_signature = helper._wallet_sign(fixture["aggregatorWallet"], binding)
    descriptor = authority.authorize_session(descriptor, aggregator_signature, publisher_approval)
    fixture["descriptor"] = descriptor

    vectors, reported_score = vectors_for(case, factor)
    ordered_miners = fixture["miners"]
    by_position = {item["address"]: index for index, item in enumerate(ordered_miners)}
    plaintext_by_address = {
        item["address"]: vectors[by_position[item["address"]]] for item in ordered_miners
    }
    submissions = []
    counter_path = output_dir / f"counter-{case}-{factor}.sqlite"
    previous_counter_db = os.environ.get("NIFE_V2_COUNTER_DB")
    os.environ["NIFE_V2_COUNTER_DB"] = str(counter_path)
    try:
        reported_scores = []
        for position, miner in enumerate(ordered_miners):
            score_uint = 10_000 if case == "false_score_only" and position == 2 else reported_score
            reported_scores.append(score_uint)
            submissions.append(encrypt_v2_submission(
                task={
                    "taskID": task_id, "currentRound": descriptor["round"],
                    "totalSize": descriptor["totalSize"], "incentiveVersion": 2,
                    "nifeV2Session": descriptor,
                },
                miner_address=miner["address"], miner_private_scalar=miner["nife"],
                quantized_values=vectors[position], nonzero_indices=[0, 1, 2, 3],
                score_uint=score_uint, score_nonce="0x" + secrets.token_hex(32),
            ))
    finally:
        if previous_counter_db is None:
            os.environ.pop("NIFE_V2_COUNTER_DB", None)
        else:
            os.environ["NIFE_V2_COUNTER_DB"] = previous_counter_db

    final_manifest, _ = build_final_manifest(submissions, descriptor, fixture["aggregatorAddress"])
    original_clock = authority._clock
    authority._clock = lambda: original_clock() + 400
    try:
        key_envelope = authority.release_keys(
            final_manifest=final_manifest,
            aggregator_wallet_signature=helper._wallet_sign(
                fixture["aggregatorWallet"], final_manifest_message(final_manifest)
            ),
            publisher_approval=authority.approve_final_manifest(final_manifest),
            submissions=submissions,
        )
    finally:
        authority._clock = original_clock

    actual, metrics = aggregate_v2_session(
        submissions=submissions, descriptor=descriptor, key_envelope=key_envelope,
        aggregator_nife_private_scalar=fixture["aggregatorNife"],
        aggregator_transport_private_scalar=fixture["aggregatorTransport"],
        task_publisher_public_key=authority.public_key,
        aggregator_address=fixture["aggregatorAddress"],
        bsgs_recover_vector=recover_vector,
    )
    weights = descriptor["weights"]
    expected_integer = [
        sum(weights[address] * values[j] for address, values in plaintext_by_address.items())
        for j in range(4)
    ]
    expected = [value / (sum(weights.values()) * descriptor["quantizationScale"]) for value in expected_integer]
    if list(actual) != expected:
        raise AssertionError(f"actual recovered update differs from independent oracle for {case}")
    return {
        "case": case,
        "factor": factor,
        "accepted_by_actual_miner_encryption_and_authorized_aggregation": True,
        "reported_score_uint": reported_score,
        "miner_reported_scores_by_roster_position": reported_scores,
        "aggregate_weights": sorted(weights.values()),
        "quantization_scale": descriptor["quantizationScale"],
        "independent_weighted_integer_oracle": expected_integer,
        "actual_nife_v2_recovered_normalized_vector": list(actual),
        "exact_oracle_match": True,
        "eligible_coordinate_count": metrics["eligibleCoordinateCount"],
        "suppressed_coordinate_count": metrics["suppressedCoordinateCount"],
        "attack_effective_against_aggregate": case in {"scaled_update", "sign_flip", "norm_matched_random"},
        "attacker_vector": vectors[2],
        "attacker_identity_is_synthetic_miner_3": True,
    }


def main() -> None:
    out = Path(__file__).resolve().parent / "results"
    out.mkdir(parents=True, exist_ok=True)
    temp_root = Path(tempfile.mkdtemp(prefix="healchain-adversarial-authority-"))
    cases = [run_case("honest", temp_root)]
    for factor in (2, 5, 10, 50, 100):
        cases.append(run_case("scaled_update", temp_root, factor))
    cases.append(run_case("sign_flip", temp_root))
    cases.append(run_case("norm_matched_random", temp_root))
    cases.append(run_case("false_score_only", temp_root))
    result = {
        "status": "EXECUTED_ACTUAL_NIFE_V2_PROTOCOL_ATTACKS",
        "attack_seed": 42,
        "participants": 3,
        "weights_by_sorted_roster_position": WEIGHTS_BY_POSITION,
        "cases": cases,
        "temporary_synthetic_state_created": True,
        "limitations": [
            "Four-coordinate synthetic vectors exercise actual miner encryption, TP authorization, aggregation, and BSGS, not full-model learning accuracy.",
            "A valid malicious miner controls its own update; acceptance demonstrates no semantic poisoning defense, not a signature bypass.",
            "The contract system is not called by this protocol harness; reward effects are separately measured in the local Hardhat harness.",
        ],
    }
    target = out / "protocol_attack_results.json"
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(target), "cases": len(cases),
        "temporary_state_dir": str(temp_root),
        "all_exact_oracle_matches": all(case["exact_oracle_match"] for case in cases),
        "attack_cases_accepted": sum(case["accepted_by_actual_miner_encryption_and_authorized_aggregation"] for case in cases[1:]),
    }, indent=2))


if __name__ == "__main__":
    main()
