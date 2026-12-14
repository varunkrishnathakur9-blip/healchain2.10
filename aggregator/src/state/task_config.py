"""Immutable task-scoped identity and key configuration."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, Optional

from eth_account import Account
from eth_utils import to_checksum_address

from config.curve import G, N
from crypto.ec_utils import parse_point, serialize_point


def _parse_scalar(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("Aggregator scalar must be an integer")
    try:
        scalar = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Aggregator scalar is invalid") from exc
    if not 1 <= scalar < N:
        raise ValueError("Aggregator scalar is outside the P-256 group order")
    return scalar


def _address_for_scalar(scalar: int) -> str:
    try:
        return Account.from_key(scalar.to_bytes(32, "big")).address
    except Exception as exc:
        raise ValueError("Aggregator scalar is not a valid wallet key") from exc


@dataclass(frozen=True, slots=True)
class TaskConfiguration:
    """Validated task inputs; the private scalar is excluded from repr output."""

    task_id: str
    aggregator_address: str
    aggregator_private_scalar: int = field(repr=False)
    aggregator_public_key: str
    publisher_public_key: str
    fe_function_key: Optional[int] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not self.task_id.strip():
            raise ValueError("Task ID is required")
        scalar = _parse_scalar(self.aggregator_private_scalar)
        try:
            address = to_checksum_address(self.aggregator_address)
        except Exception as exc:
            raise ValueError("Selected aggregator address is invalid") from exc
        if _address_for_scalar(scalar).lower() != address.lower():
            raise ValueError("Task scalar does not match selected aggregator address")

        try:
            aggregator_point = parse_point(self.aggregator_public_key)
            publisher_point = parse_point(self.publisher_public_key)
        except Exception as exc:
            raise ValueError("Task public-key metadata is invalid") from exc
        if scalar * G != aggregator_point:
            raise ValueError("Task scalar does not match selected aggregator public key")
        if not (1 <= scalar < N):
            raise ValueError("Aggregator scalar is outside the P-256 group order")
        if self.fe_function_key is not None and self.fe_function_key <= 0:
            raise ValueError("Functional-key fallback must be positive")

        object.__setattr__(self, "task_id", self.task_id.strip())
        object.__setattr__(self, "aggregator_address", address)
        object.__setattr__(self, "aggregator_private_scalar", scalar)
        object.__setattr__(self, "aggregator_public_key", serialize_point(aggregator_point))
        object.__setattr__(self, "publisher_public_key", serialize_point(publisher_point))
        object.__setattr__(self, "publisher_public_key", serialize_point(publisher_point))

    def public_keys(self) -> dict[str, str]:
        return {
            "taskID": self.task_id,
            "aggregatorAddress": self.aggregator_address,
            "aggregatorPublicKey": self.aggregator_public_key,
            "tpPublicKey": self.publisher_public_key,
        }


@dataclass(frozen=True, slots=True)
class TaskKeyRegistry:
    """Process-startup credential snapshot indexed by selected EVM address."""

    _scalars_by_address: Mapping[str, int] = field(repr=False)
    fe_function_key: Optional[int] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        normalized: dict[str, int] = {}
        for address, raw_scalar in self._scalars_by_address.items():
            scalar = _parse_scalar(raw_scalar)
            expected = to_checksum_address(address)
            if _address_for_scalar(scalar).lower() != expected.lower():
                raise ValueError("Credential registry address does not match its scalar")
            key = expected.lower()
            if key in normalized:
                raise ValueError("Credential registry has duplicate wallet addresses")
            normalized[key] = scalar
        if not normalized:
            raise ValueError("No aggregator signing credentials are configured")
        if self.fe_function_key is not None and self.fe_function_key <= 0:
            raise ValueError("Functional-key fallback must be positive")
        object.__setattr__(self, "_scalars_by_address", MappingProxyType(normalized))

    @classmethod
    def from_environment(cls) -> "TaskKeyRegistry":
        """Snapshot configured credentials once; callers pass the result to workers."""
        keyring_raw = (os.getenv("AGGREGATOR_KEYRING") or "").strip()
        legacy_raw = (os.getenv("AGGREGATOR_SK") or "").strip()
        if keyring_raw and legacy_raw:
            raise ValueError(
                "Configure either AGGREGATOR_KEYRING or AGGREGATOR_SK, not both"
            )

        if keyring_raw:
            try:
                keyring = json.loads(keyring_raw)
            except Exception as exc:
                raise ValueError("AGGREGATOR_KEYRING must be a JSON address-to-scalar object") from exc
            if not isinstance(keyring, dict):
                raise ValueError("AGGREGATOR_KEYRING must be a JSON address-to-scalar object")
            scalars = keyring
        elif legacy_raw:
            scalar = _parse_scalar(legacy_raw)
            scalars = {_address_for_scalar(scalar): scalar}
        else:
            raise ValueError("Configure AGGREGATOR_KEYRING or AGGREGATOR_SK")

        fallback_raw = (os.getenv("FE_FUNCTION_KEY") or "").strip()
        fallback = int(fallback_raw, 0) if fallback_raw else None
        return cls(scalars, fallback)

    def for_task(
        self,
        *,
        task_id: str,
        selected_address: str,
        public_keys: Mapping[str, object],
    ) -> TaskConfiguration:
        try:
            address = to_checksum_address(selected_address)
        except Exception as exc:
            raise ValueError("Selected aggregator address is invalid") from exc
        scalar = self._scalars_by_address.get(address.lower())
        if scalar is None:
            raise ValueError("No configured signing credential matches selected aggregator")

        if public_keys.get("taskID") != task_id:
            raise ValueError("Backend public-key metadata is for a different task")
        backend_address = str(public_keys.get("aggregatorAddress") or "")
        if not backend_address or backend_address.lower() != address.lower():
            raise ValueError("Selected aggregator does not match backend task metadata")
        aggregator_public_key = str(public_keys.get("aggregatorPublicKey") or "").strip()
        publisher_public_key = str(public_keys.get("tpPublicKey") or "").strip()
        if not aggregator_public_key or not publisher_public_key:
            raise ValueError("Backend task public-key metadata is incomplete")

        return TaskConfiguration(
            task_id=task_id,
            aggregator_address=address,
            aggregator_private_scalar=scalar,
            aggregator_public_key=aggregator_public_key,
            publisher_public_key=publisher_public_key,
            fe_function_key=self.fe_function_key,
        )
