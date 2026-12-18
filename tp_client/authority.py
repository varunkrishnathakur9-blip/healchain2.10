"""Publisher-operated NIFE v2 key authority with durable one-use release state."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

import requests
from eth_utils import keccak

from Crypto.PublicKey import ECC

from nife_protocol_v2.protocol import (
    N, PROTOCOL_VERSION, _task_bytes, canonical_json, encrypt_json_envelope,
    normalize_address, parse_point, parse_scalar, point_bytes, public_point,
    serialize_point, sha256_hex, sign_manifest, verify_manifest,
)

ENROLL_DOMAIN = "HealChain NIFE v2 publisher enrollment"
AGGREGATOR_KEY_DOMAIN = "HealChain NIFE v2 aggregator key binding"
AGGREGATOR_MANIFEST_DOMAIN = "HealChain NIFE v2 final accepted-set manifest"
PUBLISHER_SESSION_APPROVAL_DOMAIN = "HealChain NIFE v2 publisher session approval"
PUBLISHER_FINAL_APPROVAL_DOMAIN = "HealChain NIFE v2 publisher final-manifest approval"


def _ethereum_recover(message: str, signature: str) -> str:
    try:
        from eth_account import Account
        from eth_account.messages import encode_defunct
        return normalize_address(Account.recover_message(encode_defunct(text=message), signature=signature))
    except Exception as exc:
        raise ValueError("Ethereum wallet signature is invalid") from exc


def enrollment_message(statement: Mapping[str, Any]) -> str:
    return ENROLL_DOMAIN + "\n" + canonical_json(dict(statement)).decode("utf-8")


def aggregator_key_binding_message(descriptor: Mapping[str, Any]) -> str:
    fields = {
        "protocolVersion": descriptor["protocolVersion"],
        "taskID": descriptor["taskID"],
        "round": descriptor["round"],
        "sessionID": descriptor["sessionID"],
        "aggregatorAddress": descriptor["aggregatorAddress"],
        "nifePublicKey": descriptor["aggregatorNifePublicKey"],
        "transportPublicKey": descriptor["aggregatorTransportPublicKey"],
    }
    return AGGREGATOR_KEY_DOMAIN + "\n" + canonical_json(fields).decode("utf-8")


def final_manifest_message(manifest: Mapping[str, Any]) -> str:
    return AGGREGATOR_MANIFEST_DOMAIN + "\n" + sha256_hex(canonical_json(dict(manifest)))


def publisher_session_approval_message(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    return {"domain": PUBLISHER_SESSION_APPROVAL_DOMAIN, "descriptor": dict(descriptor)}


def publisher_final_approval_message(manifest: Mapping[str, Any]) -> dict[str, Any]:
    return {"domain": PUBLISHER_FINAL_APPROVAL_DOMAIN, "manifest": dict(manifest)}


class PublisherAuthority:
    """A local SQLite-backed authority; only encrypted key envelopes are persisted."""

    def __init__(self, private_key: ECC.EccKey, state_path: str | Path,
                 chain_task_verifier=None, clock=None):
        if not private_key.has_private():
            raise ValueError("publisher authority requires a private P-256 key")
        if private_key.curve != "NIST P-256":
            raise ValueError("publisher authority key must use P-256")
        self._key = private_key
        self.public_key = serialize_point(private_key.pointQ)
        self._chain_task_verifier = chain_task_verifier or self._verify_chain_task
        self._clock = clock or time.time
        self._state_path = str(state_path)
        Path(self._state_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize_state()

    @classmethod
    def from_encrypted_pem(cls, key_path: str | Path, password: str,
                           state_path: str | Path) -> "PublisherAuthority":
        try:
            key = ECC.import_key(Path(key_path).read_bytes(), passphrase=password)
        except Exception as exc:
            raise ValueError("cannot load encrypted publisher key file") from exc
        return cls(key, state_path)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._state_path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def _initialize_state(self) -> None:
        with self._connect() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS enrollments (
                task_id TEXT PRIMARY KEY,
                publisher TEXT NOT NULL,
                statement_json TEXT NOT NULL,
                statement_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
              );
              CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                round_no INTEGER NOT NULL,
                descriptor_json TEXT NOT NULL,
                descriptor_hash TEXT NOT NULL,
                descriptor_signature TEXT NOT NULL,
                status TEXT NOT NULL,
                UNIQUE(task_id, round_no)
              );
              CREATE TABLE IF NOT EXISTS key_releases (
                session_id TEXT PRIMARY KEY REFERENCES sessions(session_id),
                manifest_hash TEXT NOT NULL,
                envelope_json TEXT NOT NULL,
                key_release_id TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL
              );
            """)

    def enrollment_proof(self, statement: Mapping[str, Any]) -> str:
        if statement.get("publisherP256PublicKey") != self.public_key:
            raise ValueError("enrollment public key does not match this authority key")
        return sign_manifest(int(self._key.d), {"domain": ENROLL_DOMAIN, "statement": dict(statement)})

    def approve_session_descriptor(self, descriptor: Mapping[str, Any]) -> str:
        """Create an offline publisher approval for the exact proposed descriptor."""
        return sign_manifest(int(self._key.d), publisher_session_approval_message(descriptor))

    def approve_final_manifest(self, manifest: Mapping[str, Any]) -> str:
        """Create an offline publisher approval for the exact accepted submission set."""
        return sign_manifest(int(self._key.d), publisher_final_approval_message(manifest))

    def register_enrollment(self, statement: Mapping[str, Any], wallet_signature: str,
                            p256_proof: str) -> dict[str, Any]:
        required = ("taskID", "publisher", "publisherP256PublicKey", "protocolVersion",
                    "chainId", "escrowContractAddress", "taskCommitHash", "enrollmentNonce", "validUntil")
        if any(name not in statement for name in required):
            raise ValueError("publisher enrollment statement is incomplete")
        if statement["protocolVersion"] != PROTOCOL_VERSION:
            raise ValueError("publisher enrollment protocol is not NIFE v2")
        task_id = str(statement["taskID"])
        publisher = normalize_address(statement["publisher"])
        if statement["publisherP256PublicKey"] != self.public_key:
            raise ValueError("enrolled publisher P-256 key does not match the local authority")
        if int(statement["validUntil"]) <= int(self._clock()):
            raise ValueError("publisher enrollment statement has expired")
        if not str(statement["enrollmentNonce"]).strip():
            raise ValueError("publisher enrollment nonce is required")
        if _ethereum_recover(enrollment_message(statement), wallet_signature) != publisher:
            raise ValueError("publisher Ethereum signature does not match publisher identity")
        proof = {"domain": ENROLL_DOMAIN, "statement": dict(statement)}
        if not verify_manifest(self.public_key, proof, p256_proof):
            raise ValueError("publisher P-256 proof of possession is invalid")
        self._chain_task_verifier(statement)

        statement_hash = sha256_hex(canonical_json(dict(statement)))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM enrollments WHERE task_id=?", (task_id,)).fetchone()
            if existing and existing["statement_hash"] != statement_hash:
                db.rollback()
                raise ValueError("task already has a conflicting publisher key enrollment")
            if not existing:
                db.execute(
                    "INSERT INTO enrollments VALUES (?, ?, ?, ?, ?)",
                    (task_id, publisher, canonical_json(dict(statement)).decode(), statement_hash, int(self._clock())),
                )
            db.commit()
        return {"taskID": task_id, "publisher": publisher, "publisherP256PublicKey": self.public_key,
                "statementHash": statement_hash}

    def authorize_session(self, descriptor: Mapping[str, Any],
                          aggregator_wallet_signature: str,
                          publisher_approval: str) -> dict[str, Any]:
        required = (
            "protocolVersion", "taskID", "round", "sessionID", "publisher",
            "publisherP256PublicKey", "aggregatorAddress", "aggregatorNifePublicKey",
            "aggregatorTransportPublicKey", "participants", "totalSize",
            "quantizationScale", "minCoordinateContributors", "weights", "participantSetHash",
            "modelIdentifier", "submissionDeadline", "chainId", "escrowContractAddress",
            "taskCommitHash", "maxWeightSum", "maxQuantizedAbs",
        )
        if any(name not in descriptor for name in required):
            raise ValueError("pre-encryption session descriptor is incomplete")
        if descriptor["protocolVersion"] != PROTOCOL_VERSION:
            raise ValueError("session protocol version is not NIFE v2")
        incentive_version = descriptor.get("incentiveVersion", 1)
        if isinstance(incentive_version, bool) or incentive_version not in (1, 2):
            raise ValueError("unsupported incentiveVersion")
        if incentive_version == 2:
            if (isinstance(descriptor.get("chainId"), bool) or
                    not isinstance(descriptor.get("chainId"), int) or descriptor["chainId"] <= 0):
                raise ValueError("incentive v2 session requires a positive chainId")
            normalize_address(descriptor.get("commitmentContractAddress"))
            if len(descriptor.get("participants", [])) > 64:
                raise ValueError("incentive v2 sessions support at most 64 participants")
        task_id = str(descriptor["taskID"])
        _task_bytes(task_id)
        round_no = descriptor["round"]
        session_id = str(descriptor["sessionID"]).replace("-", "").lower()
        try:
            session_id = uuid.UUID(str(descriptor["sessionID"])).hex
        except Exception as exc:
            raise ValueError("sessionID must be a UUID") from exc
        publisher = normalize_address(descriptor["publisher"])
        aggregator = normalize_address(descriptor["aggregatorAddress"])
        if descriptor["publisherP256PublicKey"] != self.public_key:
            raise ValueError("session publisher key does not match the enrolled local authority")
        if not verify_manifest(self.public_key, publisher_session_approval_message(descriptor), publisher_approval):
            raise ValueError("publisher did not approve the exact pre-encryption session descriptor")
        if isinstance(round_no, bool) or not isinstance(round_no, int) or round_no < 1:
            raise ValueError("session round must be a positive integer")
        if int(descriptor["submissionDeadline"]) <= int(self._clock()):
            raise ValueError("session submission deadline has expired")
        if descriptor["quantizationScale"] != 1_000_000:
            raise ValueError("session quantization scale is unsupported")
        max_weight_sum = descriptor["maxWeightSum"]
        max_quantized_abs = descriptor["maxQuantizedAbs"]
        if isinstance(max_weight_sum, bool) or not isinstance(max_weight_sum, int) or not 1 <= max_weight_sum <= 25:
            raise ValueError("session maxWeightSum must be in [1, 25]")
        if isinstance(max_quantized_abs, bool) or not isinstance(max_quantized_abs, int) or max_quantized_abs != 10_000_000_000:
            raise ValueError("session maxQuantizedAbs must match the configured P-256 BSGS base bound")
        if 2 * max_weight_sum * max_quantized_abs >= N:
            raise ValueError("session signed recovery interval is ambiguous modulo the P-256 group order")
        threshold = descriptor["minCoordinateContributors"]
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 2:
            raise ValueError("minimum coordinate contributors must be at least two")
        total_size = descriptor["totalSize"]
        if isinstance(total_size, bool) or not isinstance(total_size, int) or not 1 <= total_size <= 100_000_000:
            raise ValueError("session totalSize is invalid")
        enrollment = self._load_enrollment(task_id)
        if enrollment["publisher"] != publisher or enrollment["publisherP256PublicKey"] != self.public_key:
            raise ValueError("session publisher does not match the task enrollment")
        for field_name in ("chainId", "escrowContractAddress", "taskCommitHash"):
            if str(descriptor[field_name]).lower() != str(enrollment[field_name]).lower():
                raise ValueError("session does not match the enrolled on-chain task binding")
        self._chain_task_verifier({
            "taskID": task_id, "publisher": publisher,
            "chainId": descriptor["chainId"],
            "escrowContractAddress": descriptor["escrowContractAddress"],
            "taskCommitHash": descriptor["taskCommitHash"],
            **({"commitmentContractAddress": descriptor["commitmentContractAddress"]} if incentive_version == 2 else {}),
        })
        participants = descriptor["participants"]
        if not isinstance(participants, list) or len(participants) < threshold:
            raise ValueError("session participant roster is too small")
        addresses: set[str] = set()
        keys: set[str] = set()
        normalized = []
        for item in participants:
            address = normalize_address(item.get("address"))
            key = serialize_point(parse_point(item.get("nifePublicKey")))
            if address in addresses or key in keys:
                raise ValueError("session participant roster contains duplicate identities or keys")
            addresses.add(address)
            keys.add(key)
            weight = item.get("weight")
            if isinstance(weight, bool) or not isinstance(weight, int) or weight <= 0:
                raise ValueError("session participant weights must be positive integers")
            normalized.append({"address": address, "nifePublicKey": key, "weight": weight})
        normalized.sort(key=lambda item: item["address"])
        expected_set_hash = sha256_hex(canonical_json(normalized))
        if descriptor["participantSetHash"] != expected_set_hash:
            raise ValueError("participantSetHash does not match the canonical authorized roster")
        if aggregator not in addresses:
            raise ValueError("selected aggregator must be in the authorized participant roster")
        # Aggregator NIFE and transport keys are distinct roles from its miner
        # key, even when the aggregator also participates as a miner.
        parse_point(descriptor["aggregatorNifePublicKey"])
        parse_point(descriptor["aggregatorTransportPublicKey"])
        weights = descriptor["weights"]
        if not isinstance(weights, dict):
            raise ValueError("session weights must be an address-to-integer map")
        normalized_weights = {}
        for raw_address, raw_weight in weights.items():
            normalized_address = normalize_address(raw_address)
            if normalized_address in normalized_weights:
                raise ValueError("session weights contain duplicate normalized addresses")
            normalized_weights[normalized_address] = raw_weight
        if normalized_weights != {item["address"]: item["weight"] for item in normalized}:
            raise ValueError("session weights do not match the participant roster")
        if sum(normalized_weights.values()) > max_weight_sum:
            raise ValueError("session roster weight sum exceeds maxWeightSum")

        binding_message = aggregator_key_binding_message(descriptor)
        if _ethereum_recover(binding_message, aggregator_wallet_signature) != aggregator:
            raise ValueError("selected aggregator did not sign its NIFE/transport key binding")
        nife_proof = descriptor.get("aggregatorNifeKeyProof")
        transport_proof = descriptor.get("aggregatorTransportKeyProof")
        binding = {"domain": AGGREGATOR_KEY_DOMAIN, "message": binding_message, "role": "nife"}
        if not verify_manifest(descriptor["aggregatorNifePublicKey"], binding, str(nife_proof or "")):
            raise ValueError("aggregator NIFE key proof of possession is invalid")
        binding["role"] = "transport"
        if not verify_manifest(descriptor["aggregatorTransportPublicKey"], binding, str(transport_proof or "")):
            raise ValueError("aggregator transport key proof of possession is invalid")

        signed_descriptor = dict(descriptor)
        signed_descriptor["sessionID"] = session_id
        signed_descriptor["publisher"] = publisher
        signed_descriptor["aggregatorAddress"] = aggregator
        signed_descriptor["participants"] = normalized
        signed_descriptor["weights"] = {item["address"]: item["weight"] for item in normalized}
        signed_descriptor.pop("aggregatorNifeKeyProof", None)
        signed_descriptor.pop("aggregatorTransportKeyProof", None)
        descriptor_hash = sha256_hex(canonical_json(signed_descriptor))
        signature = sign_manifest(int(self._key.d), signed_descriptor)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM sessions WHERE task_id=? AND round_no=?", (task_id, round_no)
            ).fetchone()
            if existing:
                if existing["descriptor_hash"] != descriptor_hash:
                    db.rollback()
                    raise ValueError("task round already has a conflicting authorized session")
                db.commit()
                return {**json.loads(existing["descriptor_json"]),
                        "descriptorHash": existing["descriptor_hash"],
                        "authoritySignature": existing["descriptor_signature"]}
            db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, task_id, round_no, canonical_json(signed_descriptor).decode(),
                 descriptor_hash, signature, "OPEN"),
            )
            db.commit()
        return {**signed_descriptor, "descriptorHash": descriptor_hash,
                "authoritySignature": signature}

    def release_keys(self, *, final_manifest: Mapping[str, Any],
                     aggregator_wallet_signature: str,
                     publisher_approval: str,
                     submissions: list[Mapping[str, Any]],
                     metrics_out: dict[str, Any] | None = None) -> dict[str, Any]:
        release_started = time.perf_counter()
        session_id = str(final_manifest.get("sessionID", "")).replace("-", "").lower()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                db.rollback()
                raise ValueError("unknown aggregation session")
            previous = db.execute("SELECT * FROM key_releases WHERE session_id=?", (session_id,)).fetchone()
            manifest_hash = sha256_hex(canonical_json(dict(final_manifest)))
            if previous:
                if previous["manifest_hash"] != manifest_hash:
                    db.rollback()
                    raise ValueError("functional keys were already released for a conflicting manifest")
                db.commit()
                envelope = json.loads(previous["envelope_json"])
                if metrics_out is not None:
                    metrics_out.update({
                        "publisherKeyGenerationSec": 0.0,
                        "functionalKeyEnvelopeBytes": len(canonical_json(envelope)),
                        "functionalKeyTransportOverheadBytes": 0,
                        "keyReleaseRetry": True,
                    })
                return envelope

            descriptor = json.loads(row["descriptor_json"])
            self._validate_final_manifest(final_manifest, descriptor, submissions)
            aggregator = normalize_address(final_manifest["aggregatorAddress"])
            if aggregator != descriptor["aggregatorAddress"]:
                db.rollback()
                raise ValueError("final manifest aggregator is not authorized for this session")
            if _ethereum_recover(final_manifest_message(final_manifest), aggregator_wallet_signature) != aggregator:
                db.rollback()
                raise ValueError("final manifest is not signed by the selected aggregator")
            if not verify_manifest(self.public_key, publisher_final_approval_message(final_manifest), publisher_approval):
                db.rollback()
                raise ValueError("publisher did not approve the exact final accepted-set manifest")

            roster = {p["address"]: p for p in descriptor["participants"]}
            masks: dict[int, int] = {}
            contributors: dict[int, set[str]] = {}
            weights: dict[str, int] = descriptor["weights"]
            key_generation_started = time.perf_counter()
            for sub in submissions:
                address = normalize_address(sub["minerAddress"])
                participant = roster[address]
                shared = point_bytes(parse_point(participant["nifePublicKey"]) * int(self._key.d))
                for index in sub["nonzeroIndices"]:
                    mask = self._mask_for_submission(shared, descriptor, sub, index)
                    masks[index] = (masks.get(index, 0) + weights[address] * mask) % N
                    contributors.setdefault(index, set()).add(address)
            threshold = descriptor["minCoordinateContributors"]
            eligible = sorted(index for index, names in contributors.items() if len(names) >= threshold)
            suppressed = sorted(index for index, names in contributors.items() if len(names) < threshold)
            keys = {str(index): f"{masks[index]:064x}" for index in eligible}
            release_id = str(uuid.uuid4()).replace("-", "")
            key_payload: dict[str, Any] = {
                "protocolVersion": PROTOCOL_VERSION,
                "taskID": descriptor["taskID"], "round": descriptor["round"],
                "sessionID": descriptor["sessionID"], "descriptorHash": descriptor_hash_from_row(row),
                "finalManifestHash": manifest_hash,
                "participantSetHash": descriptor["participantSetHash"],
                "aggregatorAddress": aggregator,
                "coordinateKeys": keys,
                "eligibleCoordinates": eligible,
                "suppressedCoordinates": suppressed,
                "contributors": {str(j): len(contributors[j]) for j in sorted(contributors)},
                "keyReleaseID": release_id,
            }
            key_payload["publisherSignature"] = sign_manifest(int(self._key.d), key_payload)
            associated = {
                "protocolVersion": PROTOCOL_VERSION,
                "taskID": descriptor["taskID"], "round": descriptor["round"],
                "sessionID": descriptor["sessionID"], "finalManifestHash": manifest_hash,
                "recipient": aggregator, "keyReleaseID": release_id,
            }
            envelope = encrypt_json_envelope(
                key_payload, descriptor["aggregatorTransportPublicKey"], associated,
                purpose="functional-key",
            )
            if metrics_out is not None:
                plaintext_payload_bytes = len(canonical_json(key_payload))
                envelope_bytes = len(canonical_json(envelope))
                metrics_out.update({
                    "publisherKeyGenerationSec": time.perf_counter() - key_generation_started,
                    "publisherReleaseTotalSec": time.perf_counter() - release_started,
                    "functionalKeyPayloadBytes": plaintext_payload_bytes,
                    "functionalKeyEnvelopeBytes": envelope_bytes,
                    "functionalKeyTransportOverheadBytes": max(0, envelope_bytes - plaintext_payload_bytes),
                    "eligibleCoordinateCount": len(eligible),
                    "suppressedCoordinateCount": len(suppressed),
                    "contributorCountDistribution": _count_distribution(contributors),
                })
            db.execute(
                "INSERT INTO key_releases VALUES (?, ?, ?, ?, ?)",
                (session_id, manifest_hash, canonical_json(envelope).decode(), release_id, int(self._clock())),
            )
            db.execute("UPDATE sessions SET status='KEYS_RELEASED' WHERE session_id=?", (session_id,))
            db.commit()
            return envelope

    def _validate_final_manifest(self, manifest: Mapping[str, Any], descriptor: Mapping[str, Any],
                                 submissions: list[Mapping[str, Any]]) -> None:
        expected_fields = ("protocolVersion", "taskID", "round", "sessionID", "descriptorHash",
                           "aggregatorAddress", "participantSetHash", "submissions")
        if any(name not in manifest for name in expected_fields):
            raise ValueError("final manifest is incomplete")
        if (manifest["protocolVersion"] != PROTOCOL_VERSION or manifest["taskID"] != descriptor["taskID"] or
                manifest["round"] != descriptor["round"] or manifest["sessionID"] != descriptor["sessionID"] or
                manifest["descriptorHash"] != descriptor_hash(descriptor) or
                manifest["participantSetHash"] != descriptor["participantSetHash"]):
            raise ValueError("final manifest does not match the authorized session")
        if int(self._clock()) < int(descriptor["submissionDeadline"]):
            raise ValueError("submission window is still open")
        if len(submissions) == 0 or len(submissions) > len(descriptor["participants"]):
            raise ValueError("final manifest has an invalid submission set")
        if len(manifest["submissions"]) != len(submissions):
            raise ValueError("final manifest and submission data length differ")
        roster = {p["address"]: p for p in descriptor["participants"]}
        seen_miners: set[str] = set()
        seen_counters: set[tuple[str, int]] = set()
        manifest_items = []
        for sub in sorted(submissions, key=lambda item: normalize_address(item["minerAddress"])):
            address = normalize_address(sub["minerAddress"])
            if address not in roster or address in seen_miners:
                raise ValueError("final manifest has an unauthorized or duplicate miner")
            seen_miners.add(address)
            public_key = serialize_point(parse_point(sub["minerPublicKey"]))
            if public_key != roster[address]["nifePublicKey"]:
                raise ValueError("submission miner key differs from the authorized roster")
            counter = sub["ctr"]
            if isinstance(counter, bool) or not isinstance(counter, int) or counter < 0:
                raise ValueError("submission counter is invalid")
            if (address, counter) in seen_counters:
                raise ValueError("duplicate miner counter in final manifest")
            seen_counters.add((address, counter))
            indices = sub["nonzeroIndices"]
            if not isinstance(indices, list) or not indices or indices != sorted(set(indices)):
                raise ValueError("submission coordinate indices must be sorted and unique")
            if any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < descriptor["totalSize"] for i in indices):
                raise ValueError("submission coordinate index is outside the session dimension")
            if (sub.get("protocolVersion") != PROTOCOL_VERSION or sub.get("taskID") != descriptor["taskID"] or
                    sub.get("totalSize") != descriptor["totalSize"] or sub.get("round") != descriptor["round"] or
                    sub.get("sessionID") != descriptor["sessionID"]):
                raise ValueError("submission metadata is inconsistent with the session")
            if sub.get("weight") != descriptor["weights"][address]:
                raise ValueError("submission weight differs from the authorized weight")
            envelope = sub.get("envelope")
            if not isinstance(envelope, dict) or envelope.get("protocolVersion") != PROTOCOL_VERSION:
                raise ValueError("submission must include an opaque NIFE v2 transport envelope")
            if (envelope.get("minerAddress") != address or envelope.get("payloadHash") != sub.get("payloadHash") or
                    envelope.get("taskID") != descriptor["taskID"] or envelope.get("round") != descriptor["round"] or
                    envelope.get("sessionID") != descriptor["sessionID"] or envelope.get("ctr") != counter or
                    envelope.get("totalSize") != descriptor["totalSize"] or
                    envelope.get("quantizationScale") != descriptor["quantizationScale"] or
                    envelope.get("nonzeroIndices") != indices):
                raise ValueError("submission envelope metadata/hash mismatch")
            envelope_hash = sha256_hex(canonical_json(envelope))
            if envelope_hash != sub.get("envelopeHash"):
                raise ValueError("opaque submission envelope hash mismatch")
            signed = sub.get("signedManifest")
            signature = sub.get("minerSignature")
            if not isinstance(signed, dict) or not verify_manifest(public_key, signed, str(signature or "")):
                raise ValueError("miner submission manifest signature is invalid")
            if not isinstance(sub.get("scoreCommit"), str) or not sub["scoreCommit"]:
                raise ValueError("signed submission is missing scoreCommit")
            if descriptor.get("incentiveVersion", 1) == 2:
                commitment = sub["scoreCommit"].removeprefix("0x")
                if (sub.get("incentiveVersion") != 2 or
                        sub.get("commitmentChainId") != descriptor.get("chainId") or
                        normalize_address(sub.get("commitmentContractAddress")) != normalize_address(descriptor.get("commitmentContractAddress")) or
                        len(commitment) != 64 or any(char not in "0123456789abcdefABCDEF" for char in commitment)):
                    raise ValueError("incentive v2 submission commitment context is malformed")
            if (not isinstance(sub.get("payloadHash"), str) or len(sub["payloadHash"]) != 64 or
                    any(ch not in "0123456789abcdef" for ch in sub["payloadHash"])):
                raise ValueError("signed submission payloadHash is malformed")
            for field in ("protocolVersion", "taskID", "round", "sessionID", "minerAddress", "minerPublicKey", "ctr", "totalSize", "quantizationScale", "nonzeroIndices", "scoreCommit", "weight", "payloadHash", "envelopeHash", "descriptorHash"):
                if signed.get(field) != sub.get(field if field != "weight" else "weight"):
                    raise ValueError(f"miner signed submission field mismatch: {field}")
            if descriptor.get("incentiveVersion", 1) == 2:
                for field in ("incentiveVersion", "commitmentChainId", "commitmentContractAddress"):
                    if signed.get(field) != sub.get(field):
                        raise ValueError(f"miner signed submission field mismatch: {field}")
            manifest_items.append({"minerAddress": address, "signedManifestHash": sha256_hex(canonical_json(signed)),
                                   "envelopeHash": envelope_hash, "weight": sub["weight"],
                                   "ctr": counter, "nonzeroIndices": indices})
        if manifest["submissions"] != manifest_items:
            raise ValueError("final manifest submission entries do not match the signed set")
        if not seen_miners:
            raise ValueError("final accepted participant set is empty")
        self._ensure_manifest_threshold(manifest_items, descriptor)

    @staticmethod
    def _ensure_manifest_threshold(items: list[dict[str, Any]], descriptor: Mapping[str, Any]) -> None:
        counts: dict[int, int] = {}
        for item in items:
            for index in item["nonzeroIndices"]:
                counts[index] = counts.get(index, 0) + 1
        if not any(count >= descriptor["minCoordinateContributors"] for count in counts.values()):
            raise ValueError("no coordinate meets the configured contributor threshold")

    @staticmethod
    def _mask_for_submission(shared: bytes, descriptor: Mapping[str, Any],
                             submission: Mapping[str, Any], index: int) -> int:
        from nife_protocol_v2.protocol import derive_coordinate_mask
        return derive_coordinate_mask(
            shared, task_id=descriptor["taskID"], round_no=descriptor["round"],
            session_id=descriptor["sessionID"], miner_address=submission["minerAddress"],
            miner_public_key=submission["minerPublicKey"], counter=submission["ctr"],
            coordinate=index,
        )

    def _load_enrollment(self, task_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM enrollments WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise ValueError("publisher key enrollment not found for task")
        return json.loads(row["statement_json"])

    @staticmethod
    def _encode_string_call(signature: str, value: str) -> str:
        raw = value.encode("utf-8")
        padded = raw + bytes((-len(raw)) % 32)
        encoded = (32).to_bytes(32, "big") + len(raw).to_bytes(32, "big") + padded
        selector = keccak(text=signature)[:4]
        return "0x" + (selector + encoded).hex()

    @classmethod
    def _verify_chain_task(cls, binding: Mapping[str, Any]) -> None:
        """Fail closed unless the publisher and commitment match escrow state."""
        rpc_url = os.getenv("TP_RPC_URL", "").strip()
        if not rpc_url:
            raise RuntimeError("TP_RPC_URL is required to verify the on-chain task binding")
        expected_chain = int(binding["chainId"])
        contract = normalize_address(binding["escrowContractAddress"])
        task_id = str(binding["taskID"])
        expected_publisher = normalize_address(binding["publisher"])
        expected_commit = str(binding["taskCommitHash"]).lower().removeprefix("0x")
        if len(expected_commit) != 64 or any(char not in "0123456789abcdef" for char in expected_commit):
            raise ValueError("taskCommitHash must be a 32-byte hex value")

        def rpc(method: str, params: list[Any]) -> Any:
            try:
                response = requests.post(rpc_url, json={"jsonrpc": "2.0", "id": 1,
                                                        "method": method, "params": params},
                                         timeout=(5, 20))
                response.raise_for_status()
                data = response.json()
                if data.get("error") or "result" not in data:
                    raise ValueError("RPC request failed")
                return data["result"]
            except Exception as exc:
                raise RuntimeError("could not verify task against the configured chain") from exc

        if int(rpc("eth_chainId", []), 16) != expected_chain:
            raise ValueError("configured TP RPC chainId differs from the task binding")
        code = rpc("eth_getCode", [contract, "latest"])
        if not isinstance(code, str) or code in {"0x", "0x0"}:
            raise ValueError("escrow contract has no code at the bound address")
        commitment_contract = binding.get("commitmentContractAddress")
        if commitment_contract:
            incentive_code = rpc("eth_getCode", [normalize_address(commitment_contract), "latest"])
            if not isinstance(incentive_code, str) or incentive_code in {"0x", "0x0"}:
                raise ValueError("incentive commitment contract has no code at the bound address")

        args = {"to": contract, "data": cls._encode_string_call("taskPublisher(string)", task_id)}
        publisher_word = rpc("eth_call", [args, "latest"])
        commit_call = {"to": contract, "data": cls._encode_string_call("taskAccuracyCommit(string)", task_id)}
        commit_word = rpc("eth_call", [commit_call, "latest"])
        task_call = {"to": contract, "data": cls._encode_string_call("tasks(string)", task_id)}
        task_result = rpc("eth_call", [task_call, "latest"])
        balance_call = {"to": contract, "data": cls._encode_string_call("escrowBalance(string)", task_id)}
        escrow_balance_word = rpc("eth_call", [balance_call, "latest"])
        latest_block = rpc("eth_getBlockByNumber", ["latest", False])
        if not isinstance(publisher_word, str) or len(publisher_word) != 66:
            raise ValueError("on-chain task publisher response is malformed")
        actual_publisher = normalize_address("0x" + publisher_word[-40:])
        actual_commit = str(commit_word).lower().removeprefix("0x")
        if actual_publisher != expected_publisher or actual_commit != expected_commit:
            raise ValueError("publisher or commitment does not match the on-chain escrow task")

        try:
            task_bytes = bytes.fromhex(str(task_result).removeprefix("0x"))
            balance_raw = bytes.fromhex(str(escrow_balance_word).removeprefix("0x"))
            if len(task_bytes) < 7 * 32 or len(balance_raw) != 32 or not isinstance(latest_block, dict):
                raise ValueError("incomplete task tuple or chain metadata")
            words = [int.from_bytes(task_bytes[offset:offset + 32], "big")
                     for offset in range(0, 6 * 32, 32)]
            task_id_offset = words[0]
            if task_id_offset % 32 or task_id_offset + 32 > len(task_bytes):
                raise ValueError("invalid taskID offset")
            task_id_length = int.from_bytes(task_bytes[task_id_offset:task_id_offset + 32], "big")
            task_id_start = task_id_offset + 32
            actual_task_id = task_bytes[task_id_start:task_id_start + task_id_length].decode("utf-8")
            actual_task_publisher = normalize_address("0x" + task_bytes[32 + 12:64].hex())
            actual_task_commit = task_bytes[96:128].hex()
            chain_deadline = words[4]
            chain_status = words[5]
            chain_timestamp = int(str(latest_block["timestamp"]), 16)
            escrow_balance = int.from_bytes(balance_raw, "big")
        except Exception as exc:
            raise ValueError("on-chain escrow task state is malformed") from exc

        # HealChainEscrow.TaskStatus.LOCKED is enum value 1. Do not authorize
        # sessions for missing, refunded, already-published, or completed tasks.
        if (actual_task_id != task_id or actual_task_publisher != expected_publisher or
                actual_task_commit != expected_commit or chain_status != 1 or
                chain_deadline <= chain_timestamp or escrow_balance <= 0):
            raise ValueError("on-chain escrow task is not locked, funded, and within its deadline")


def descriptor_hash(descriptor: Mapping[str, Any]) -> str:
    clean = {key: value for key, value in descriptor.items()
             if key not in {"descriptorHash", "authoritySignature", "aggregatorNifeKeyProof", "aggregatorTransportKeyProof"}}
    return sha256_hex(canonical_json(clean))


def descriptor_hash_from_row(row: sqlite3.Row) -> str:
    return row["descriptor_hash"]


def _count_distribution(contributors: Mapping[int, set[str]]) -> dict[str, int]:
    distribution: dict[str, int] = {}
    for names in contributors.values():
        label = str(len(names))
        distribution[label] = distribution.get(label, 0) + 1
    return distribution
