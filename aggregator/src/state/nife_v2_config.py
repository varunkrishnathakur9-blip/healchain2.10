"""Immutable, role-separated credentials for one NIFE v2 task."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from eth_account import Account

# Shared protocol primitives live at the repository root. Append that path so
# aggregator/src keeps precedence for its top-level crypto package.
_REPOSITORY_ROOT = str(Path(__file__).resolve().parents[3])
if _REPOSITORY_ROOT not in sys.path:
    sys.path.append(_REPOSITORY_ROOT)

from nife_protocol_v2.protocol import (
    N, canonical_json, normalize_address, parse_point, parse_scalar,
    public_point, serialize_point, sha256_hex, verify_manifest,
)


def _secret_scalar(value: object, label: str) -> int:
    try:
        scalar = int(value, 0) if isinstance(value, str) else int(value)
        return parse_scalar(scalar, name=label)
    except Exception as exc:
        raise ValueError(f"{label} is invalid") from exc


@dataclass(frozen=True, slots=True)
class NifeV2TaskConfiguration:
    """Task-local credentials; EVM, NIFE and transport scalars are distinct."""

    task_id: str
    aggregator_address: str
    evm_private_scalar: int = field(repr=False)
    aggregator_nife_private_scalar: int = field(repr=False)
    aggregator_transport_private_scalar: int = field(repr=False)
    aggregator_nife_public_key: str
    aggregator_transport_public_key: str
    publisher_public_key: str
    _descriptor_json: str = field(repr=False)
    protocol_version: str = "nife_p256_coord_v2"

    def __post_init__(self) -> None:
        if not self.task_id.strip() or self.protocol_version != "nife_p256_coord_v2":
            raise ValueError("NIFE v2 task configuration is invalid")
        address = normalize_address(self.aggregator_address)
        evm_scalar = _secret_scalar(self.evm_private_scalar, "aggregator EVM scalar")
        nife_scalar = _secret_scalar(self.aggregator_nife_private_scalar, "aggregator NIFE scalar")
        transport_scalar = _secret_scalar(self.aggregator_transport_private_scalar, "aggregator transport scalar")
        if len({evm_scalar, nife_scalar, transport_scalar}) != 3:
            raise ValueError("Aggregator EVM, NIFE and transport keys must be independent")
        try:
            evm_address = normalize_address(Account.from_key(evm_scalar.to_bytes(32, "big")).address)
            nife_key = serialize_point(parse_point(self.aggregator_nife_public_key))
            transport_key = serialize_point(parse_point(self.aggregator_transport_public_key))
            publisher_key = serialize_point(parse_point(self.publisher_public_key))
        except Exception as exc:
            raise ValueError("NIFE v2 task public-key configuration is invalid") from exc
        if evm_address != address:
            raise ValueError("Aggregator EVM credential does not match the selected wallet")
        if public_point(nife_scalar) != nife_key or public_point(transport_scalar) != transport_key:
            raise ValueError("Aggregator P-256 credentials do not match the authorized session")
        object.__setattr__(self, "task_id", self.task_id.strip())
        object.__setattr__(self, "aggregator_address", address)
        object.__setattr__(self, "evm_private_scalar", evm_scalar)
        object.__setattr__(self, "aggregator_nife_private_scalar", nife_scalar)
        object.__setattr__(self, "aggregator_transport_private_scalar", transport_scalar)
        object.__setattr__(self, "aggregator_nife_public_key", nife_key)
        object.__setattr__(self, "aggregator_transport_public_key", transport_key)
        object.__setattr__(self, "publisher_public_key", publisher_key)

    @property
    def aggregator_private_scalar(self) -> int:
        """Compatibility accessor used only by EIP-191 wallet-auth helpers."""
        return self.evm_private_scalar

    @property
    def descriptor(self) -> dict[str, Any]:
        # Return a fresh object so callers cannot mutate the task configuration.
        return json.loads(self._descriptor_json)

    @classmethod
    def from_environment(cls, *, task_id: str, selected_address: str,
                         descriptor: Mapping[str, Any]) -> "NifeV2TaskConfiguration":
        if descriptor.get("protocolVersion") != "nife_p256_coord_v2" or descriptor.get("taskID") != task_id:
            raise ValueError("Backend did not return a matching NIFE v2 session")
        body = {key: value for key, value in descriptor.items()
                if key not in {"descriptorHash", "authoritySignature"}}
        expected_hash = sha256_hex(canonical_json(body))
        if (descriptor.get("descriptorHash") != expected_hash or
                not verify_manifest(str(descriptor.get("publisherP256PublicKey", "")),
                                   body, str(descriptor.get("authoritySignature", "")))):
            raise ValueError("NIFE v2 session descriptor signature is invalid")
        address = normalize_address(selected_address)
        if normalize_address(str(descriptor.get("aggregatorAddress", ""))) != address:
            raise ValueError("Selected aggregator differs from the publisher-authorized session")
        # The existing candidate-signature path requires the selected aggregator's
        # registered P-256 miner key. The NIFE public key must therefore be that
        # same registered participant key for downstream M5 compatibility.
        participant = next((item for item in descriptor.get("participants", [])
                            if normalize_address(str(item.get("address", ""))) == address), None)
        if participant is None or serialize_point(parse_point(participant["nifePublicKey"])) != serialize_point(parse_point(descriptor["aggregatorNifePublicKey"])):
            raise ValueError("Selected aggregator NIFE key must match its registered P-256 candidate-signing key")

        raw_keyring = os.getenv("NIFE_V2_AGGREGATOR_KEYRING", "").strip()
        if not raw_keyring:
            raise RuntimeError("NIFE_V2_AGGREGATOR_KEYRING is required for NIFE v2 tasks")
        try:
            keyring = json.loads(raw_keyring)
        except Exception as exc:
            raise ValueError("NIFE_V2_AGGREGATOR_KEYRING must be a JSON object") from exc
        if not isinstance(keyring, dict):
            raise ValueError("NIFE_V2_AGGREGATOR_KEYRING must be a JSON object")
        selected = [value for raw_address, value in keyring.items()
                    if normalize_address(str(raw_address)) == address]
        if len(selected) != 1 or not isinstance(selected[0], dict):
            raise ValueError("No unique v2 key-role entry matches the selected aggregator")
        entry = selected[0]
        return cls(
            task_id=task_id,
            aggregator_address=address,
            evm_private_scalar=_secret_scalar(entry.get("evmPrivateKey"), "aggregator EVM scalar"),
            aggregator_nife_private_scalar=_secret_scalar(entry.get("nifePrivateScalar"), "aggregator NIFE scalar"),
            aggregator_transport_private_scalar=_secret_scalar(entry.get("transportPrivateScalar"), "aggregator transport scalar"),
            aggregator_nife_public_key=str(descriptor["aggregatorNifePublicKey"]),
            aggregator_transport_public_key=str(descriptor["aggregatorTransportPublicKey"]),
            publisher_public_key=str(descriptor["publisherP256PublicKey"]),
            _descriptor_json=canonical_json(dict(descriptor)).decode("utf-8"),
        )
