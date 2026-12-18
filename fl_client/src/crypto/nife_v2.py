"""Production FL-client entry point for NIFE v2 sparse submissions.

This module deliberately has no dependency on the legacy ``crypto`` package.
It imports the canonical repository protocol primitives from the repository
root and fails closed when the task has no valid publisher-authorized v2
session descriptor.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    # Keep fl_client/src at higher priority so its crypto package is not
    # shadowed by another repository-level module.
    sys.path.append(str(REPO_ROOT))

from nife_protocol_v2.protocol import (  # noqa: E402
    PROTOCOL_VERSION, canonical_json, encrypt_sparse_update, encrypt_transport,
    normalize_address, parse_point, public_point, sha256_hex, verify_manifest,
)
from nife_protocol_v2.incentive import score_update_commitment  # noqa: E402


def _reserve_counter(task_id: str, session_id: str, miner_address: str) -> int:
    path = Path(os.getenv("NIFE_V2_COUNTER_DB", str(REPO_ROOT / "fl_client" / ".nife_v2_counters.sqlite3")))
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=15, isolation_level=None) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS counters (
            task_id TEXT NOT NULL, session_id TEXT NOT NULL, miner_address TEXT NOT NULL,
            counter TEXT NOT NULL, created_at INTEGER NOT NULL,
            PRIMARY KEY(task_id, session_id, miner_address, counter))""")
        db.execute("BEGIN IMMEDIATE")
        for _ in range(32):
            # Stay within JavaScript's exact integer range across the current
            # JSON API while leaving 52 bits of CSPRNG uniqueness per session.
            counter = secrets.randbits(52)
            try:
                db.execute(
                    "INSERT INTO counters VALUES (?, ?, ?, ?, ?)",
                    (task_id, session_id, miner_address, str(counter), int(time.time())),
                )
                db.commit()
                return counter
            except sqlite3.IntegrityError:
                continue
        db.rollback()
    raise RuntimeError("could not reserve a unique NIFE v2 submission counter")


def encrypt_v2_submission(
    *, task: Mapping[str, Any], miner_address: str, miner_private_scalar: object,
    quantized_values: Sequence[int], nonzero_indices: Sequence[int], score_commit: str | None = None,
    score_uint: int | None = None, score_nonce: str | None = None,
    metrics: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Verify the signed session and create the actual opaque v2 submission DTO."""
    descriptor = task.get("nifeV2Session")
    if not isinstance(descriptor, dict):
        raise ValueError("task has no publisher-authorized NIFE v2 session descriptor")
    if descriptor.get("protocolVersion") != PROTOCOL_VERSION:
        raise ValueError("task session protocol is not NIFE v2")
    if "baseMask" in descriptor or "skFE" in descriptor or "functionalKey" in descriptor:
        raise ValueError("legacy mask/key material is forbidden in NIFE v2 session metadata")
    body = {key: value for key, value in descriptor.items()
            if key not in {"descriptorHash", "authoritySignature"}}
    descriptor_hash = sha256_hex(canonical_json(body))
    publisher_public_key = descriptor.get("publisherP256PublicKey")
    if (descriptor_hash != descriptor.get("descriptorHash") or
            not verify_manifest(str(publisher_public_key), body,
                                str(descriptor.get("authoritySignature", "")))):
        raise ValueError("publisher-authorized NIFE v2 session descriptor is invalid")
    task_id = str(task.get("taskID", ""))
    if task_id != descriptor.get("taskID"):
        raise ValueError("task ID differs from the authorized NIFE v2 session")
    round_no = task.get("currentRound", descriptor.get("round"))
    if isinstance(round_no, bool) or not isinstance(round_no, int) or round_no != descriptor.get("round"):
        raise ValueError("task round differs from the authorized NIFE v2 session")
    if int(descriptor.get("submissionDeadline", 0)) <= int(time.time()):
        raise ValueError("NIFE v2 session submission window has expired")
    address = normalize_address(miner_address)
    scalar = int(miner_private_scalar, 0) if isinstance(miner_private_scalar, str) else int(miner_private_scalar)
    miner_public_key = public_point(scalar)
    roster = {normalize_address(item["address"]): item for item in descriptor.get("participants", [])}
    participant = roster.get(address)
    if not participant or participant.get("nifePublicKey") != miner_public_key:
        raise ValueError("miner identity/key is not in the publisher-authorized session roster")
    weight = participant.get("weight")
    if isinstance(weight, bool) or not isinstance(weight, int) or weight <= 0:
        raise ValueError("authorized miner weight is invalid")
    incentive_version = task.get("incentiveVersion", descriptor.get("incentiveVersion", 1))
    if isinstance(incentive_version, bool) or incentive_version not in (1, 2):
        raise ValueError("unsupported incentiveVersion")
    if incentive_version != descriptor.get("incentiveVersion", 1):
        raise ValueError("task incentive version differs from the authorized session")
    total_size = task.get("totalSize", descriptor.get("totalSize"))
    if total_size != descriptor.get("totalSize"):
        raise ValueError("task model dimension differs from the authorized session")
    counter = _reserve_counter(task_id, str(descriptor["sessionID"]), address)
    measured: dict[str, float] = {}
    payload = encrypt_sparse_update(
        quantized_values, indices=nonzero_indices,
        pk_tp=str(descriptor["publisherP256PublicKey"]),
        pk_agg=str(descriptor["aggregatorNifePublicKey"]),
        miner_private_scalar=scalar, task_id=task_id, round_no=round_no,
        session_id=str(descriptor["sessionID"]), miner_address=address,
        counter=counter, total_size=int(total_size),
        quantization_scale=int(descriptor["quantizationScale"]),
        metrics=measured,
    )
    # encrypt_sparse_update returns the plaintext sparse ciphertext object; the
    # transport envelope attaches this exact SHA-256 over its canonical JSON.
    # Compute it here before creating the commitment, then assert the envelope
    # reuses the same digest after encryption.
    payload_hash = sha256_hex(canonical_json(payload))
    if incentive_version == 2:
        if score_commit is not None:
            raise ValueError("incentive v2 commitment must be derived from the encrypted payload")
        chain_id = descriptor.get("chainId")
        verifying_contract = descriptor.get("commitmentContractAddress")
        if isinstance(chain_id, bool) or not isinstance(chain_id, int) or chain_id <= 0:
            raise ValueError("incentive v2 session chainId is invalid")
        if score_uint is None or score_nonce is None:
            raise ValueError("incentive v2 score and private nonce are required")
        score_commit = score_update_commitment(
            chain_id=chain_id,
            verifying_contract=str(verifying_contract),
            task_id=task_id,
            round_no=round_no,
            session_id=str(descriptor["sessionID"]),
            miner_address=address,
            payload_hash=payload_hash,
            score_uint=score_uint,
            nonce=score_nonce,
        )
    elif not isinstance(score_commit, str) or not score_commit.strip():
        raise ValueError("score commitment is required")

    # The existing AAD binds the canonical payload digest and session metadata;
    # it intentionally does not include scoreCommit, so no circular dependency
    # is introduced by deriving the v2 commitment after payload encryption.
    envelope = encrypt_transport(payload, str(descriptor["aggregatorTransportPublicKey"]), metrics=measured)
    if envelope.get("payloadHash") != payload_hash:
        raise ValueError("transport envelope payload digest differs from the score commitment digest")
    envelope_hash = sha256_hex(canonical_json(envelope))
    signed_manifest = {
        "protocolVersion": PROTOCOL_VERSION,
        "taskID": task_id,
        "round": round_no,
        "sessionID": str(descriptor["sessionID"]),
        "minerAddress": address,
        "minerPublicKey": miner_public_key,
        "ctr": counter,
        "totalSize": int(total_size),
        "quantizationScale": int(descriptor["quantizationScale"]),
        "nonzeroIndices": list(nonzero_indices),
        "scoreCommit": score_commit,
        "weight": weight,
        "payloadHash": envelope["payloadHash"],
        "envelopeHash": envelope_hash,
        "descriptorHash": descriptor_hash,
    }
    if incentive_version == 2:
        signed_manifest.update({
            "incentiveVersion": 2,
            "commitmentChainId": chain_id,
            "commitmentContractAddress": str(verifying_contract).lower(),
        })
    from nife_protocol_v2.protocol import sign_manifest
    signature = sign_manifest(scalar, signed_manifest)
    if metrics is not None:
        metrics.update(measured)
        metrics["minerSignedManifestBytes"] = float(len(canonical_json(signed_manifest)))
    return {
        **signed_manifest,
        "signedManifest": signed_manifest,
        "minerSignature": signature,
        "envelope": envelope,
    }
