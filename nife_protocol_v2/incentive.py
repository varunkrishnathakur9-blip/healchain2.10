"""Typed commitment encoding for incentive-v2 score reveals.

The bytes encoded here are equivalent to Solidity ``abi.encode`` for
``(bytes32,uint256,uint256,address,string,uint256,bytes16,address,bytes32,uint256,bytes32)``.
"""

from __future__ import annotations

import re
import uuid

from Crypto.Hash import keccak

DOMAIN_TEXT = "HealChain/score-update-commitment/v2"
MAX_SCORE = (1 << 128) - 1
_TASK_ID = re.compile(r"^[A-Za-z0-9._:-]{1,256}$")
_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_HEX32 = re.compile(r"^(?:0x)?[0-9a-fA-F]{64}$")


def _hash(data: bytes) -> bytes:
    digest = keccak.new(digest_bits=256)
    digest.update(data)
    return digest.digest()


DOMAIN_SEPARATOR = _hash(DOMAIN_TEXT.encode("ascii"))


def _uint(value: object, name: str, *, maximum: int = (1 << 256) - 1) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ValueError(f"{name} is outside its unsigned integer range")
    return value.to_bytes(32, "big")


def _bytes32(value: object, name: str) -> bytes:
    if not isinstance(value, str) or not _HEX32.fullmatch(value):
        raise ValueError(f"{name} must be bytes32 hex")
    return bytes.fromhex(value.removeprefix("0x").removeprefix("0X"))


def score_update_commitment(
    *, chain_id: int, verifying_contract: str, task_id: str, round_no: int,
    session_id: str, miner_address: str, payload_hash: str,
    score_uint: int, nonce: str,
) -> str:
    """Return a 0x-prefixed Keccak-256 commitment matching RewardDistribution."""
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise ValueError("taskID must use the canonical ASCII identifier format")
    if not _ADDRESS.fullmatch(str(verifying_contract)) or not _ADDRESS.fullmatch(str(miner_address)):
        raise ValueError("verifying contract and miner must be 20-byte addresses")
    try:
        session = uuid.UUID(str(session_id)).bytes
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("sessionID must be a UUID") from exc
    address_bytes = bytes.fromhex(verifying_contract[2:])
    miner_bytes = bytes.fromhex(miner_address[2:])
    payload = _bytes32(payload_hash, "payloadHash")
    nonce_bytes = _bytes32(nonce, "nonce")
    score = _uint(score_uint, "score", maximum=MAX_SCORE)

    task = task_id.encode("ascii")
    # abi.encode head has eleven 32-byte slots. Dynamic string data is placed
    # after the head and its slot contains the byte offset to that tail.
    head_size = 11 * 32
    tail = len(task).to_bytes(32, "big") + task + bytes((-len(task)) % 32)
    encoded = b"".join((
        DOMAIN_SEPARATOR,
        _uint(2, "version"),
        _uint(chain_id, "chainId"),
        address_bytes.rjust(32, b"\x00"),
        head_size.to_bytes(32, "big"),
        _uint(round_no, "round"),
        session + bytes(16),
        miner_bytes.rjust(32, b"\x00"),
        payload,
        score,
        nonce_bytes,
        tail,
    ))
    return "0x" + _hash(encoded).hex()
