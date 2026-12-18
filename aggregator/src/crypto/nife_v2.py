"""Production aggregator implementation for the versioned coordinate NIFE path."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = str(Path(__file__).resolve().parents[3])
if REPO_ROOT not in sys.path:
    # Keep aggregator/src ahead of the repository root so the local crypto
    # package retains precedence over any unrelated top-level package.
    sys.path.append(REPO_ROOT)

from nife_protocol_v2.protocol import (  # noqa: E402
    G, N, PROTOCOL_VERSION, canonical_json, decrypt_json_envelope, decrypt_transport,
    normalize_address, parse_point, parse_scalar, point_add, point_is_infinity,
    point_mul, point_sub, public_point, serialize_point, sha256_hex, verify_manifest,
)


def build_final_manifest(submissions: Sequence[Mapping[str, Any]], descriptor: Mapping[str, Any],
                         aggregator_address: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Produce the exact canonical accepted-set manifest consumed by TP-client."""
    address = normalize_address(aggregator_address)
    roster = {normalize_address(p["address"]): p for p in descriptor["participants"]}
    prepared: list[dict[str, Any]] = []
    for raw in submissions:
        item = dict(raw)
        miner = normalize_address(item["minerAddress"])
        if miner not in roster:
            raise ValueError("submission miner is not in the signed session roster")
        envelope = item.get("envelope")
        if not isinstance(envelope, dict):
            raise ValueError("v2 submission must contain an opaque transport envelope")
        item["minerAddress"] = miner
        item["minerPublicKey"] = serialize_point(parse_point(item["minerPublicKey"]))
        item["envelopeHash"] = sha256_hex(canonical_json(envelope))
        item["weight"] = roster[miner]["weight"]
        signed = item.get("signedManifest")
        signature = item.get("minerSignature")
        if not isinstance(signed, dict) or not verify_manifest(item["minerPublicKey"], signed, str(signature or "")):
            raise ValueError("miner signed submission manifest is invalid")
        if descriptor.get("incentiveVersion", 1) == 2:
            if (signed.get("incentiveVersion") != 2 or
                    signed.get("commitmentChainId") != descriptor.get("chainId") or
                    str(signed.get("commitmentContractAddress", "")).lower() != str(descriptor.get("commitmentContractAddress", "")).lower() or
                    signed.get("scoreCommit") != item.get("scoreCommit") or
                    signed.get("payloadHash") != item.get("payloadHash")):
                raise ValueError("incentive v2 score commitment is not bound to the authorized payload context")
        prepared.append(item)
    prepared.sort(key=lambda item: item["minerAddress"])
    addresses = [item["minerAddress"] for item in prepared]
    if len(set(addresses)) != len(addresses):
        raise ValueError("duplicate miner submission in accepted set")
    manifest_items = [
        {
            "minerAddress": item["minerAddress"],
            "signedManifestHash": sha256_hex(canonical_json(item["signedManifest"])),
            "envelopeHash": item["envelopeHash"],
            "weight": item["weight"],
            "ctr": item["ctr"],
            "nonzeroIndices": item["nonzeroIndices"],
        }
        for item in prepared
    ]
    manifest = {
        "protocolVersion": PROTOCOL_VERSION,
        "taskID": descriptor["taskID"],
        "round": descriptor["round"],
        "sessionID": descriptor["sessionID"],
        "descriptorHash": descriptor["descriptorHash"],
        "aggregatorAddress": address,
        "participantSetHash": descriptor["participantSetHash"],
        "submissions": manifest_items,
    }
    return manifest, prepared


def aggregate_v2_session(
    *, submissions: Sequence[Mapping[str, Any]], descriptor: Mapping[str, Any],
    key_envelope: Mapping[str, Any], aggregator_nife_private_scalar: object,
    aggregator_transport_private_scalar: object, task_publisher_public_key: str,
    aggregator_address: str, bsgs_recover_vector,
) -> tuple[list[float], dict[str, Any]]:
    """Decrypt opaque payloads, cancel authorized weighted masks, and recover values."""
    started = time.perf_counter()
    if descriptor.get("protocolVersion") != PROTOCOL_VERSION:
        raise ValueError("v2 aggregator received a different protocol version")
    if "baseMask" in descriptor or "skFE" in descriptor:
        raise ValueError("legacy mask or skFE metadata is forbidden in v2")
    descriptor_body = {k: v for k, v in descriptor.items() if k not in {"descriptorHash", "authoritySignature"}}
    descriptor_hash = sha256_hex(canonical_json(descriptor_body))
    if descriptor_hash != descriptor.get("descriptorHash") or not verify_manifest(
        task_publisher_public_key, descriptor_body, str(descriptor.get("authoritySignature", ""))
    ):
        raise ValueError("publisher-authorized session descriptor signature/hash is invalid")
    address = normalize_address(aggregator_address)
    if address != normalize_address(descriptor["aggregatorAddress"]):
        raise ValueError("aggregator identity does not match the authorized session")
    sk_nife = parse_scalar(aggregator_nife_private_scalar, name="aggregator NIFE scalar")
    sk_transport = parse_scalar(aggregator_transport_private_scalar, name="aggregator transport scalar")
    if sk_nife == sk_transport:
        raise ValueError("aggregator NIFE and transport keys must be distinct")
    if public_point(sk_nife) != serialize_point(parse_point(descriptor["aggregatorNifePublicKey"])):
        raise ValueError("aggregator NIFE scalar does not match session key")
    if public_point(sk_transport) != serialize_point(parse_point(descriptor["aggregatorTransportPublicKey"])):
        raise ValueError("aggregator transport scalar does not match session key")

    final_manifest, prepared = build_final_manifest(submissions, descriptor, address)
    final_hash = sha256_hex(canonical_json(final_manifest))
    key_aad = {
        "protocolVersion": PROTOCOL_VERSION, "taskID": descriptor["taskID"],
        "round": descriptor["round"], "sessionID": descriptor["sessionID"],
        "finalManifestHash": final_hash, "recipient": address,
        "keyReleaseID": key_envelope.get("associatedData", {}).get("keyReleaseID"),
    }
    release_id = key_envelope.get("associatedData", {}).get("keyReleaseID")
    if not isinstance(release_id, str) or not release_id:
        raise ValueError("functional-key envelope has no release identifier")
    key_envelope_decrypt_started = time.perf_counter()
    key_payload = decrypt_json_envelope(
        key_envelope, sk_transport, key_aad, purpose="functional-key"
    )
    key_envelope_decrypt_sec = time.perf_counter() - key_envelope_decrypt_started
    if (key_payload.get("protocolVersion") != PROTOCOL_VERSION or
            key_payload.get("taskID") != descriptor["taskID"] or
            key_payload.get("round") != descriptor["round"] or
            key_payload.get("sessionID") != descriptor["sessionID"] or
            key_payload.get("descriptorHash") != descriptor_hash or
            key_payload.get("finalManifestHash") != final_hash or
            normalize_address(key_payload.get("aggregatorAddress")) != address or
            key_payload.get("participantSetHash") != descriptor["participantSetHash"] or
            key_payload.get("keyReleaseID") != release_id):
        raise ValueError("functional-key envelope is bound to a different task/session/manifest")
    unsigned_key_payload = {k: v for k, v in key_payload.items() if k != "publisherSignature"}
    if not verify_manifest(task_publisher_public_key, unsigned_key_payload,
                           str(key_payload.get("publisherSignature", ""))):
        raise ValueError("functional-key publisher signature is invalid")
    key_map_raw = key_payload.get("coordinateKeys")
    eligible = key_payload.get("eligibleCoordinates")
    suppressed = key_payload.get("suppressedCoordinates")
    if not isinstance(key_map_raw, dict) or not isinstance(eligible, list) or not isinstance(suppressed, list):
        raise ValueError("functional-key coordinate metadata is malformed")
    key_map = {int(index): parse_scalar("0x" + str(value).removeprefix("0x"),
                                         name="coordinate functional key", allow_zero=True)
               for index, value in key_map_raw.items()}
    if set(key_map) != set(eligible) or set(eligible) & set(suppressed):
        raise ValueError("functional-key coordinates do not match eligibility metadata")

    roster = {normalize_address(p["address"]): p for p in descriptor["participants"]}
    total_size = int(descriptor["totalSize"])
    if not 0 < total_size <= 100_000_000:
        raise ValueError("session model dimension is invalid")
    if len(prepared) == 0:
        raise ValueError("NIFE v2 session has no accepted submissions")
    weights = [int(item["weight"]) for item in prepared]
    if any(weight <= 0 for weight in weights):
        raise ValueError("NIFE v2 aggregation weights must be positive")
    weight_sum = sum(weights)
    if weight_sum <= 0:
        raise ValueError("NIFE v2 aggregation weight sum is zero")

    weighted_points: dict[int, Any] = {}
    contributor_sets: dict[int, set[str]] = {}
    decrypt_started = time.perf_counter()
    payload_decrypt_sec = 0.0
    weighted_point_aggregation_sec = 0.0
    for item in prepared:
        address_i = item["minerAddress"]
        roster_entry = roster[address_i]
        signed = item["signedManifest"]
        if signed.get("descriptorHash") != descriptor_hash:
            raise ValueError("miner submission is bound to a different session descriptor")
        envelope = item["envelope"]
        expected_envelope_hash = sha256_hex(canonical_json(envelope))
        if expected_envelope_hash != item["envelopeHash"]:
            raise ValueError("transport envelope hash mismatch")
        transport_started = time.perf_counter()
        payload = decrypt_transport(envelope, sk_transport)
        payload_decrypt_sec += time.perf_counter() - transport_started
        expected_fields = {
            "taskID": descriptor["taskID"], "round": descriptor["round"],
            "sessionID": descriptor["sessionID"], "minerAddress": address_i,
            "minerPublicKey": roster_entry["nifePublicKey"], "ctr": item["ctr"],
            "totalSize": total_size, "quantizationScale": descriptor["quantizationScale"],
            "nonzeroIndices": item["nonzeroIndices"], "protocolVersion": PROTOCOL_VERSION,
        }
        for field, expected in expected_fields.items():
            if payload.get(field) != expected or signed.get(field) != expected:
                raise ValueError(f"submission payload/manifest mismatch: {field}")
        if payload.get("minerPublicKey") != serialize_point(parse_point(item["minerPublicKey"])):
            raise ValueError("decrypted payload miner key mismatch")
        indices = payload.get("nonzeroIndices")
        values = payload.get("values")
        if not isinstance(indices, list) or not isinstance(values, list) or len(indices) != len(values):
            raise ValueError("decrypted sparse payload coordinates are malformed")
        if len(set(indices)) != len(indices) or indices != sorted(indices):
            raise ValueError("decrypted sparse payload has duplicate or unsorted indices")
        if any(isinstance(index, bool) or not isinstance(index, int) or index < 0 or index >= total_size for index in indices):
            raise ValueError("decrypted coordinate index is outside the authorized dimension")
        if hashlib.sha256(canonical_json(payload)).hexdigest() != envelope.get("payloadHash"):
            raise ValueError("decrypted payload hash differs from the signed transport envelope")
        for index, encoded_point in zip(indices, values):
            if index not in key_map and index not in suppressed:
                raise ValueError("submission includes a coordinate absent from the authorized key response")
            point_started = time.perf_counter()
            point = parse_point(encoded_point)
            weighted = point_mul(point, int(item["weight"]))
            weighted_points[index] = point_add(weighted_points.get(index), weighted)
            contributor_sets.setdefault(index, set()).add(address_i)
            weighted_point_aggregation_sec += time.perf_counter() - point_started
    decrypt_and_validation_sec = time.perf_counter() - decrypt_started

    threshold = int(descriptor["minCoordinateContributors"])
    actual_eligible = sorted(index for index, names in contributor_sets.items() if len(names) >= threshold)
    actual_suppressed = sorted(index for index, names in contributor_sets.items() if len(names) < threshold)
    if actual_eligible != sorted(eligible) or actual_suppressed != sorted(suppressed):
        raise ValueError("functional-key contributor eligibility differs from decrypted payloads")
    if set(weighted_points) - set(eligible) - set(suppressed):
        raise ValueError("unexpected submitted coordinate")

    aggregate_points = []
    aggregate_indices = []
    mask_cancellation_started = time.perf_counter()
    for index in eligible:
        if index not in weighted_points or index not in key_map:
            raise ValueError("eligible coordinate lacks a point or functional key")
        cancelled = point_sub(weighted_points[index], G * key_map[index])
        plaintext_point = point_mul(cancelled, pow(sk_nife, -1, N))
        aggregate_points.append(plaintext_point)
        aggregate_indices.append(index)
    mask_cancellation_sec = time.perf_counter() - mask_cancellation_started

    max_weight_sum = int(descriptor.get("maxWeightSum", 25))
    if weight_sum > max_weight_sum:
        raise ValueError("aggregation weight sum exceeds the session limit")
    configured_abs_bound = int(os.getenv("NIFE_MAX_RECOVERY_BOUND", "1000000000000"))
    base_abs_bound = int(descriptor.get("maxQuantizedAbs", 10_000_000_000))
    absolute_bound = base_abs_bound * weight_sum
    if absolute_bound > configured_abs_bound or 2 * absolute_bound >= N:
        raise ValueError("signed BSGS recovery interval exceeds the configured safe range")

    from config.limits import BSGS_MAX_BOUND, BSGS_MIN_BOUND
    configured_base = max(abs(BSGS_MIN_BOUND), abs(BSGS_MAX_BOUND))
    if base_abs_bound != configured_base:
        raise ValueError("session BSGS bound differs from the aggregator configuration")
    recovery_inputs = []
    active_positions = []
    for position, point in enumerate(aggregate_points):
        if point_is_infinity(point):
            continue
        recovery_inputs.append(serialize_point(point))
        active_positions.append(position)
    recover_started = time.perf_counter()
    if recovery_inputs:
        from crypto.ec_utils import parse_hex_point
        recover = bsgs_recover_vector
        if recover is None:
            from crypto.bsgs import recover_vector as recover
        recovered_active = recover(
            [parse_hex_point(value) for value in recovery_inputs], weight_sum=weight_sum
        )
    else:
        recovered_active = []
    recovery_sec = time.perf_counter() - recover_started
    recovered = [0] * len(eligible)
    for position, value in zip(active_positions, recovered_active):
        recovered[position] = int(value)

    output = [0.0] * total_size
    denominator = descriptor["quantizationScale"] * weight_sum
    for index, value in zip(eligible, recovered):
        output[index] = value / denominator

    all_indices = set(contributor_sets)
    suppression_ratio = len(suppressed) / len(all_indices) if all_indices else 0.0
    metrics = {
        "totalRetainedCoordinates": len(all_indices),
        "eligibleCoordinateCount": len(eligible),
        "suppressedCoordinateCount": len(suppressed),
        "contributorCountDistribution": _count_distribution(contributor_sets),
        "suppressionRatio": suppression_ratio,
        "functionalKeyEnvelopeDecryptSec": key_envelope_decrypt_sec,
        "submissionEnvelopeDecryptSec": payload_decrypt_sec,
        "submissionValidationSec": max(0.0, decrypt_and_validation_sec - payload_decrypt_sec - weighted_point_aggregation_sec),
        "weightedPointAggregationSec": weighted_point_aggregation_sec,
        "maskCancellationAndInverseSec": mask_cancellation_sec,
        "bsgsRecoverySec": recovery_sec,
        "totalNifeAggregationSec": time.perf_counter() - started,
        "acceptedMinerCount": len(prepared),
        "weightSum": weight_sum,
        "functionalKeyEnvelopeBytes": len(canonical_json(key_envelope)),
        "opaqueSubmissionEnvelopeBytes": sum(len(canonical_json(item["envelope"])) for item in prepared),
    }
    return output, metrics


def _count_distribution(contributor_sets: Mapping[int, set[str]]) -> dict[str, int]:
    result: dict[str, int] = {}
    for names in contributor_sets.values():
        label = str(len(names))
        result[label] = result.get(label, 0) + 1
    return result
