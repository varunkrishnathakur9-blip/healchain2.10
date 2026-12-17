"""Canonical cryptographic and transport primitives for NIFE P-256 coordinate v2.

This module contains protocol primitives only. Authorization, one-use state, and
accepted-set policy are implemented by :mod:`tp_client.authority`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import struct
import time
import uuid
from typing import Any, Mapping, Sequence

from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import HKDF
from Crypto.PublicKey import ECC
from Crypto.Signature import DSS

PROTOCOL_VERSION = "nife_p256_coord_v2"
QUANTIZATION_SCALE = 1_000_000
CURVE_NAME = "P-256"
N = int(ECC._curves[CURVE_NAME].order)
P = int(ECC._curves[CURVE_NAME].p)
G = ECC._curves[CURVE_NAME].G
_MASK_DOMAIN = b"HealChain/NIFE/P-256/coordinate-mask/v2\x00"
_TRANSPORT_DOMAIN = b"HealChain/NIFE/P-256/transport/v2\x00"
_SIGN_DOMAIN = b"HealChain/NIFE/P-256/signed-manifest/v2\x00"
_TASK_ID = re.compile(r"^[A-Za-z0-9._:-]{1,256}$")
_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_HEX = re.compile(r"^(?:0x)?[0-9a-fA-F]+$")


def canonical_json(value: Any) -> bytes:
    """Canonical UTF-8 JSON used only for signed/encrypted v2 structures."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _u64(value: object, name: str) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**64:
        raise ValueError(f"{name} must be an unsigned 64-bit integer")
    return struct.pack(">Q", value)


def _lp16(value: bytes, name: str) -> bytes:
    if len(value) > 65535:
        raise ValueError(f"{name} exceeds the 16-bit length limit")
    return struct.pack(">H", len(value)) + value


def normalize_address(address: object) -> str:
    if not isinstance(address, str) or not _ADDRESS.fullmatch(address):
        raise ValueError("miner identity must be a 20-byte EVM address")
    return "0x" + address[2:].lower()


def _task_bytes(task_id: object) -> bytes:
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise ValueError("taskID must use the canonical ASCII task identifier format")
    return task_id.encode("ascii")


def parse_scalar(value: object, *, name: str = "scalar", allow_zero: bool = False) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer scalar")
    if isinstance(value, str):
        token = value.strip()
        try:
            parsed = int(token, 16) if token.lower().startswith("0x") else int(token, 10)
        except ValueError as exc:
            raise ValueError(f"{name} is malformed") from exc
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError(f"{name} must be an integer scalar")
    lower = 0 if allow_zero else 1
    if not lower <= parsed < N:
        raise ValueError(f"{name} is outside the P-256 scalar range")
    return parsed


def parse_point(value: object, *, allow_infinity: bool = False):
    if value is None and allow_infinity:
        return None
    if not isinstance(value, str) or value.strip().upper() == "INF":
        raise ValueError("P-256 point must use x_hex,y_hex encoding")
    parts = value.strip().split(",")
    if len(parts) != 2:
        raise ValueError("P-256 point must use x_hex,y_hex encoding")
    coords: list[int] = []
    for part in parts:
        clean = part.strip()
        if not _HEX.fullmatch(clean):
            raise ValueError("P-256 point coordinate is not hexadecimal")
        coords.append(int(clean, 16))
    x, y = coords
    if not (0 <= x < P and 0 <= y < P):
        raise ValueError("P-256 point coordinate is outside the field")
    try:
        point = ECC.EccPoint(x, y, curve=CURVE_NAME)
    except Exception as exc:
        raise ValueError("P-256 point is not on the curve") from exc
    if _is_infinity(point) and not allow_infinity:
        raise ValueError("P-256 point at infinity is not allowed here")
    return point


def _is_infinity(point: object) -> bool:
    return point is None or bool(getattr(point, "is_point_at_infinity", lambda: False)())


def serialize_point(point: object, *, allow_infinity: bool = False) -> str:
    if _is_infinity(point):
        if allow_infinity:
            return "INF"
        raise ValueError("cannot serialize the point at infinity")
    return f"{int(point.x):064x},{int(point.y):064x}"


def point_bytes(point: object) -> bytes:
    if _is_infinity(point):
        raise ValueError("point at infinity has no public-key encoding")
    return int(point.x).to_bytes(32, "big") + int(point.y).to_bytes(32, "big")


def public_point(scalar: object) -> str:
    return serialize_point(G * parse_scalar(scalar))


def shared_point(private_scalar: object, peer_public_key: object) -> bytes:
    scalar = parse_scalar(private_scalar, name="private scalar")
    peer = parse_point(peer_public_key)
    result = peer * scalar
    if _is_infinity(result):
        raise ValueError("ECDH produced the point at infinity")
    return point_bytes(result)


def generate_private_scalar() -> int:
    return secrets.randbelow(N - 1) + 1


def coordinate_context(
    *, task_id: str, round_no: int, session_id: str, miner_address: str,
    miner_public_key: str, counter: int, coordinate: int,
) -> bytes:
    try:
        sid = uuid.UUID(session_id).bytes
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("sessionID must be a UUID") from exc
    miner = bytes.fromhex(normalize_address(miner_address)[2:])
    miner_pk = point_bytes(parse_point(miner_public_key))
    if not 0 <= coordinate < 2**64:
        raise ValueError("coordinate must be an unsigned 64-bit integer")
    return b"".join((
        _MASK_DOMAIN,
        _lp16(_task_bytes(task_id), "taskID"),
        _u64(round_no, "round"), sid, miner, miner_pk,
        _u64(counter, "counter"), _u64(coordinate, "coordinate"),
    ))


def derive_coordinate_mask(shared: bytes, *, task_id: str, round_no: int,
                           session_id: str, miner_address: str,
                           miner_public_key: str, counter: int,
                           coordinate: int) -> int:
    if not isinstance(shared, bytes) or len(shared) != 64:
        raise ValueError("shared point must be the canonical 64-byte P-256 encoding")
    context = coordinate_context(
        task_id=task_id, round_no=round_no, session_id=session_id,
        miner_address=miner_address, miner_public_key=miner_public_key,
        counter=counter, coordinate=coordinate,
    )
    # HKDF expands to 48 bytes before reduction, limiting modulo bias to <2^-128.
    for retry in range(256):
        info = _MASK_DOMAIN + b"scalar" + bytes([retry])
        wide = HKDF(shared, 48, hashlib.sha256(context).digest(), SHA256, context=info)
        scalar = int.from_bytes(wide, "big") % N
        if scalar != 0:
            return scalar
    raise ValueError("unable to derive a nonzero coordinate mask")


def _mul_signed(point: object, scalar: int):
    if scalar == 0 or _is_infinity(point):
        return None
    if scalar < 0:
        return (-point) * (-scalar)
    return point * scalar


def _add(left: object, right: object):
    if _is_infinity(left):
        return right
    if _is_infinity(right):
        return left
    result = left + right
    return None if _is_infinity(result) else result


def _neg(point: object):
    return None if _is_infinity(point) else -point


def encrypt_sparse_update(
    values: Sequence[int], *, indices: Sequence[int], pk_tp: str, pk_agg: str,
    miner_private_scalar: object, task_id: str, round_no: int, session_id: str,
    miner_address: str, counter: int, total_size: int,
    quantization_scale: int = QUANTIZATION_SCALE,
    metrics: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Encrypt retained integer coordinates using the actual v2 construction."""
    si = parse_scalar(miner_private_scalar, name="miner private scalar")
    if len(values) != len(indices) or not values:
        raise ValueError("values and indices must be non-empty arrays of equal length")
    if isinstance(quantization_scale, bool) or quantization_scale != QUANTIZATION_SCALE:
        raise ValueError("unsupported quantization scale")
    if any(isinstance(index, bool) or not isinstance(index, int) for index in indices):
        raise ValueError("coordinate indices must be integers")
    normalized_indices = list(indices)
    if normalized_indices != sorted(normalized_indices) or len(set(normalized_indices)) != len(normalized_indices):
        raise ValueError("coordinate indices must be sorted and unique")
    if isinstance(total_size, bool) or not isinstance(total_size, int) or total_size <= 0:
        raise ValueError("total_size must be a positive integer")
    if any(index < 0 or index >= total_size for index in normalized_indices):
        raise ValueError("coordinate index is outside total_size")
    miner_pk = public_point(si)
    if point_bytes(parse_point(pk_tp)) is None:  # defensive; point_bytes always returns bytes
        raise ValueError("invalid publisher public key")
    pa = parse_point(pk_agg)
    shared = shared_point(si, pk_tp)
    output_points: list[str] = []
    mask_derivation_sec = 0.0
    point_encryption_sec = 0.0
    for index, raw in zip(normalized_indices, values):
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError("quantized coordinates must be signed integers")
        mask_started = time.perf_counter()
        mask = derive_coordinate_mask(
            shared, task_id=task_id, round_no=round_no, session_id=session_id,
            miner_address=miner_address, miner_public_key=miner_pk,
            counter=counter, coordinate=index,
        )
        mask_derivation_sec += time.perf_counter() - mask_started
        encrypt_started = time.perf_counter()
        point = _add(G * mask, _mul_signed(pa, raw))
        if _is_infinity(point):
            raise ValueError("ciphertext point at infinity is not supported")
        output_points.append(serialize_point(point))
        point_encryption_sec += time.perf_counter() - encrypt_started
    if metrics is not None:
        metrics["minerMaskDerivationSec"] = mask_derivation_sec
        metrics["minerPointEncryptionSec"] = point_encryption_sec
        metrics["minerRetainedCoordinateCount"] = float(len(normalized_indices))
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "taskID": task_id,
        "round": round_no,
        "sessionID": session_id.replace("-", "").lower(),
        "minerAddress": normalize_address(miner_address),
        "minerPublicKey": miner_pk,
        "ctr": counter,
        "totalSize": total_size,
        "quantizationScale": quantization_scale,
        "nonzeroIndices": normalized_indices,
        "values": output_points,
    }


def transport_aad(metadata: Mapping[str, Any]) -> bytes:
    required = ("protocolVersion", "taskID", "round", "sessionID", "minerAddress", "ctr", "totalSize", "quantizationScale", "nonzeroIndices", "payloadHash")
    if any(name not in metadata for name in required):
        raise ValueError("transport metadata is incomplete")
    return _TRANSPORT_DOMAIN + canonical_json({name: metadata[name] for name in required})


def encrypt_transport(
    payload: Mapping[str, Any], transport_public_key: str,
    metrics: dict[str, float] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    plaintext = canonical_json(payload)
    payload_hash = sha256_hex(plaintext)
    metadata = {key: payload[key] for key in (
        "protocolVersion", "taskID", "round", "sessionID", "minerAddress", "ctr",
        "totalSize", "quantizationScale", "nonzeroIndices",
    )}
    metadata["payloadHash"] = payload_hash
    aad = transport_aad(metadata)
    ephemeral_scalar = generate_private_scalar()
    ephemeral_public = public_point(ephemeral_scalar)
    secret = shared_point(ephemeral_scalar, transport_public_key)
    key = HKDF(secret, 32, hashlib.sha256(aad).digest(), SHA256, context=_TRANSPORT_DOMAIN)
    nonce = secrets.token_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce, mac_len=16)
    cipher.update(aad)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    envelope = {
        "envelopeVersion": "p256-ecdh-hkdf-sha256-aes256gcm-v1",
        **metadata,
        "ephemeralPublicKey": ephemeral_public,
        "nonce": nonce.hex(),
        "ciphertext": ciphertext.hex(),
        "tag": tag.hex(),
    }
    if metrics is not None:
        envelope_bytes = len(canonical_json(envelope))
        metadata_bytes = len(canonical_json(metadata))
        metrics["minerTransportEncryptionSec"] = time.perf_counter() - started
        metrics["minerOpaqueEnvelopeBytes"] = float(envelope_bytes)
        metrics["minerPublicMetadataBytes"] = float(metadata_bytes)
        metrics["minerTransportOverheadBytes"] = float(max(0, envelope_bytes - len(plaintext)))
    return envelope


def decrypt_transport(envelope: Mapping[str, Any], transport_private_scalar: object) -> dict[str, Any]:
    if envelope.get("envelopeVersion") != "p256-ecdh-hkdf-sha256-aes256gcm-v1":
        raise ValueError("unsupported transport envelope")
    metadata = {key: envelope.get(key) for key in (
        "protocolVersion", "taskID", "round", "sessionID", "minerAddress", "ctr",
        "totalSize", "quantizationScale", "nonzeroIndices", "payloadHash",
    )}
    aad = transport_aad(metadata)
    secret = shared_point(transport_private_scalar, envelope.get("ephemeralPublicKey"))
    key = HKDF(secret, 32, hashlib.sha256(aad).digest(), SHA256, context=_TRANSPORT_DOMAIN)
    try:
        nonce = bytes.fromhex(str(envelope["nonce"]))
        ciphertext = bytes.fromhex(str(envelope["ciphertext"]))
        tag = bytes.fromhex(str(envelope["tag"]))
    except Exception as exc:
        raise ValueError("malformed transport envelope encoding") from exc
    if len(nonce) != 12 or len(tag) != 16:
        raise ValueError("malformed transport nonce or authentication tag")
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce, mac_len=16)
    cipher.update(aad)
    try:
        plaintext = cipher.decrypt_and_verify(ciphertext, tag)
    except ValueError as exc:
        raise ValueError("transport envelope authentication failed") from exc
    if not hmac.compare_digest(hashlib.sha256(plaintext).hexdigest(), str(envelope["payloadHash"])):
        raise ValueError("transport payload hash mismatch")
    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:
        raise ValueError("transport plaintext is not canonical JSON") from exc
    if canonical_json(payload) != plaintext:
        raise ValueError("transport plaintext is not canonically serialized")
    for name, expected in metadata.items():
        if name == "payloadHash":
            continue
        if payload.get(name) != expected:
            raise ValueError(f"transport payload metadata mismatch: {name}")
    if "baseMask" in payload or "base_mask" in payload:
        raise ValueError("legacy baseMask is forbidden in NIFE v2")
    return payload


def encrypt_json_envelope(payload: Mapping[str, Any], recipient_public_key: str,
                          associated_data: Mapping[str, Any], *,
                          purpose: str) -> dict[str, Any]:
    """Seal an authenticated JSON object to a dedicated P-256 recipient key."""
    if purpose not in {"miner-submission", "functional-key"}:
        raise ValueError("unsupported envelope purpose")
    aad = _TRANSPORT_DOMAIN + purpose.encode("ascii") + b"\x00" + canonical_json(associated_data)
    plaintext = canonical_json(payload)
    eph_scalar = generate_private_scalar()
    shared = shared_point(eph_scalar, recipient_public_key)
    key = HKDF(shared, 32, hashlib.sha256(aad).digest(), SHA256,
               context=_TRANSPORT_DOMAIN + purpose.encode("ascii"))
    nonce = secrets.token_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce, mac_len=16)
    cipher.update(aad)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    return {
        "envelopeVersion": "p256-ecdh-hkdf-sha256-aes256gcm-v1",
        "purpose": purpose,
        "associatedData": dict(associated_data),
        "ephemeralPublicKey": public_point(eph_scalar),
        "nonce": nonce.hex(),
        "ciphertext": ciphertext.hex(),
        "tag": tag.hex(),
        "plaintextHash": sha256_hex(plaintext),
    }


def decrypt_json_envelope(envelope: Mapping[str, Any], recipient_private_scalar: object,
                          expected_associated_data: Mapping[str, Any], *,
                          purpose: str) -> dict[str, Any]:
    if envelope.get("envelopeVersion") != "p256-ecdh-hkdf-sha256-aes256gcm-v1" or envelope.get("purpose") != purpose:
        raise ValueError("unsupported encrypted envelope")
    actual_aad_fields = envelope.get("associatedData")
    if actual_aad_fields != dict(expected_associated_data):
        raise ValueError("encrypted envelope context does not match the expected recipient/session")
    aad = _TRANSPORT_DOMAIN + purpose.encode("ascii") + b"\x00" + canonical_json(actual_aad_fields)
    shared = shared_point(recipient_private_scalar, envelope.get("ephemeralPublicKey"))
    key = HKDF(shared, 32, hashlib.sha256(aad).digest(), SHA256,
               context=_TRANSPORT_DOMAIN + purpose.encode("ascii"))
    try:
        nonce = bytes.fromhex(str(envelope["nonce"]))
        ciphertext = bytes.fromhex(str(envelope["ciphertext"]))
        tag = bytes.fromhex(str(envelope["tag"]))
    except Exception as exc:
        raise ValueError("malformed encrypted envelope encoding") from exc
    if len(nonce) != 12 or len(tag) != 16:
        raise ValueError("malformed encrypted envelope nonce or tag")
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce, mac_len=16)
    cipher.update(aad)
    try:
        plaintext = cipher.decrypt_and_verify(ciphertext, tag)
    except ValueError as exc:
        raise ValueError("encrypted envelope authentication failed") from exc
    if not hmac.compare_digest(sha256_hex(plaintext), str(envelope.get("plaintextHash"))):
        raise ValueError("encrypted envelope plaintext hash mismatch")
    payload = json.loads(plaintext.decode("utf-8"))
    if canonical_json(payload) != plaintext:
        raise ValueError("encrypted envelope plaintext is not canonical JSON")
    return payload


def manifest_signing_bytes(manifest: Mapping[str, Any]) -> bytes:
    return _SIGN_DOMAIN + canonical_json(manifest)


def sign_manifest(private_scalar: object, manifest: Mapping[str, Any]) -> str:
    scalar = parse_scalar(private_scalar, name="signing scalar")
    key = ECC.construct(curve=CURVE_NAME, d=scalar)
    signer = DSS.new(key, "deterministic-rfc6979", encoding="binary")
    return signer.sign(SHA256.new(manifest_signing_bytes(manifest))).hex()


def verify_manifest(public_key: str, manifest: Mapping[str, Any], signature_hex: str) -> bool:
    point = parse_point(public_key)
    try:
        signature = bytes.fromhex(signature_hex.removeprefix("0x"))
        verifier = DSS.new(ECC.construct(curve=CURVE_NAME, point_x=int(point.x), point_y=int(point.y)), "deterministic-rfc6979", encoding="binary")
        verifier.verify(SHA256.new(manifest_signing_bytes(manifest)), signature)
        return True
    except Exception:
        return False


def point_add(left: object, right: object):
    return _add(left, right)


def point_mul(point: object, scalar: int):
    return _mul_signed(point, scalar)


def point_sub(left: object, right: object):
    return _add(left, _neg(right))


def point_is_infinity(point: object) -> bool:
    return _is_infinity(point)
