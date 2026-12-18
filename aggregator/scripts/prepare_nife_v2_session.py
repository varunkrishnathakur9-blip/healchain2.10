"""Attach aggregator wallet and P-256 proofs to a publisher-proposed v2 descriptor."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "aggregator" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from eth_account import Account
from eth_account.messages import encode_defunct

from nife_protocol_v2.protocol import public_point, sign_manifest
from state.nife_v2_config import _secret_scalar
from tp_client.authority import AGGREGATOR_KEY_DOMAIN, aggregator_key_binding_message


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--descriptor", required=True, help="Unsigned session descriptor JSON")
    parser.add_argument("--out", required=True, help="Output bundle path")
    args = parser.parse_args()
    descriptor = json.loads(Path(args.descriptor).read_text(encoding="utf-8"))
    if not isinstance(descriptor, dict):
        raise SystemExit("Descriptor must be a JSON object")
    keyring_raw = os.getenv("NIFE_V2_AGGREGATOR_KEYRING", "").strip()
    if not keyring_raw:
        raise SystemExit("NIFE_V2_AGGREGATOR_KEYRING is required")
    try:
        keyring = json.loads(keyring_raw)
    except Exception as exc:
        raise SystemExit("NIFE_V2_AGGREGATOR_KEYRING is invalid JSON") from exc
    address = str(descriptor.get("aggregatorAddress", "")).lower()
    entry = next((value for raw, value in keyring.items() if str(raw).lower() == address), None)
    if not isinstance(entry, dict):
        raise SystemExit("No role-separated key entry matches descriptor aggregatorAddress")
    try:
        evm_scalar = _secret_scalar(entry.get("evmPrivateKey"), "aggregator EVM scalar")
        nife_scalar = _secret_scalar(entry.get("nifePrivateScalar"), "aggregator NIFE scalar")
        transport_scalar = _secret_scalar(entry.get("transportPrivateScalar"), "aggregator transport scalar")
        if len({evm_scalar, nife_scalar, transport_scalar}) != 3:
            raise ValueError("roles must use distinct private scalars")
        account = Account.from_key(evm_scalar.to_bytes(32, "big"))
        if account.address.lower() != address:
            raise ValueError("EVM key does not match selected aggregator address")
        descriptor["aggregatorNifePublicKey"] = public_point(nife_scalar)
        descriptor["aggregatorTransportPublicKey"] = public_point(transport_scalar)
        binding = aggregator_key_binding_message(descriptor)
        descriptor["aggregatorNifeKeyProof"] = sign_manifest(nife_scalar, {
            "domain": AGGREGATOR_KEY_DOMAIN, "message": binding, "role": "nife",
        })
        descriptor["aggregatorTransportKeyProof"] = sign_manifest(transport_scalar, {
            "domain": AGGREGATOR_KEY_DOMAIN, "message": binding, "role": "transport",
        })
        wallet_signature = Account.sign_message(
            encode_defunct(text=binding), private_key=evm_scalar.to_bytes(32, "big")
        ).signature.hex()
        if not wallet_signature.startswith("0x"):
            wallet_signature = "0x" + wallet_signature
    except Exception as exc:
        raise SystemExit(f"Could not prepare aggregator key binding: {exc}") from exc
    Path(args.out).write_text(json.dumps({
        "descriptor": descriptor,
        "aggregatorWalletSignature": wallet_signature,
    }, indent=2), encoding="utf-8")
    print(f"Prepared role-separated session authorization bundle: {Path(args.out).resolve()}")


if __name__ == "__main__":
    main()
