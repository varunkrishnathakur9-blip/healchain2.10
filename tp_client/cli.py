"""Publisher-operated key and authority commands."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import time
import uuid
from pathlib import Path

import requests

from Crypto.PublicKey import ECC

from nife_protocol_v2.protocol import PROTOCOL_VERSION, public_point, sign_manifest
from tp_client.authority import (
    PublisherAuthority, enrollment_message, publisher_final_approval_message,
    publisher_session_approval_message,
)


def _generate(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    password = getpass.getpass("Encrypt the new publisher P-256 key with a local passphrase: ")
    if len(password) < 12:
        raise SystemExit("Passphrase must contain at least 12 characters")
    key = ECC.generate(curve="P-256")
    pem = key.export_key(
        format="PEM", passphrase=password, use_pkcs8=True,
        protection="PBKDF2WithHMAC-SHA512AndAES256-CBC",
    )
    path.write_text(pem, encoding="ascii")
    print(json.dumps({"keyPath": str(path.resolve()), "publisherP256PublicKey": public_point(int(key.d))}, indent=2))


def _prepare_enrollment(args) -> None:
    password = getpass.getpass("Publisher P-256 key passphrase: ")
    key = ECC.import_key(Path(args.key).read_bytes(), passphrase=password)
    statement = {
        "taskID": args.task_id,
        "publisher": args.publisher,
        "publisherP256PublicKey": public_point(int(key.d)),
        "protocolVersion": PROTOCOL_VERSION,
        "chainId": int(args.chain_id),
        "escrowContractAddress": args.escrow_contract.lower(),
        "taskCommitHash": args.task_commit_hash.lower().removeprefix("0x"),
        "enrollmentNonce": uuid.uuid4().hex,
        "validUntil": int(time.time()) + 3600,
    }
    proof = sign_manifest(int(key.d), {"domain": "HealChain NIFE v2 publisher enrollment", "statement": statement})
    output = {"statement": statement, "p256Proof": proof,
              "walletMessageToSign": enrollment_message(statement)}
    Path(args.output).write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(f"Enrollment bundle written to {Path(args.output).resolve()}; sign walletMessageToSign with the publisher wallet and add walletSignature before submission.")


def _approve_document(args, message_builder) -> None:
    password = getpass.getpass("Publisher P-256 key passphrase: ")
    key = ECC.import_key(Path(args.key).read_bytes(), passphrase=password)
    document = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise SystemExit("Approval input must be a JSON object")
    if isinstance(document.get("descriptor"), dict):
        document = document["descriptor"]
    if isinstance(document.get("finalManifest"), dict):
        document = document["finalManifest"]
    signature = sign_manifest(int(key.d), message_builder(document))
    Path(args.output).write_text(json.dumps({"publisherApproval": signature}, indent=2), encoding="utf-8")
    print(f"Publisher approval written to {Path(args.output).resolve()}")


def _service_post(base_url: str, token: str, path: str, payload: dict) -> dict:
    if not base_url or len(token) < 32:
        raise SystemExit("Required service URL or bearer token is not configured")
    try:
        response = requests.post(
            base_url.rstrip("/") + path,
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
            timeout=(5, 60),
        )
    except Exception as exc:
        raise SystemExit(f"Service request failed: {type(exc).__name__}") from exc
    if response.status_code not in {200, 201}:
        try:
            error = response.json().get("error", "request rejected")
        except Exception:
            error = "request rejected"
        raise SystemExit(f"Service rejected request (HTTP {response.status_code}): {error}")
    data = response.json()
    if not isinstance(data, dict):
        raise SystemExit("Service returned an invalid response")
    return data


def _submit_enrollment(args) -> None:
    bundle = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = _service_post(
        os.getenv("TP_AUTHORITY_URL", ""), os.getenv("TP_INTERNAL_TOKEN", ""),
        "/v2/enroll", bundle,
    )
    print(json.dumps({"taskID": result.get("taskID"), "statementHash": result.get("statementHash"), "status": "enrolled"}))


def _authorize_session(args) -> None:
    bundle = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if args.approval_file:
        approval_doc = json.loads(Path(args.approval_file).read_text(encoding="utf-8"))
        if not isinstance(approval_doc, dict) or not isinstance(approval_doc.get("publisherApproval"), str):
            raise SystemExit("Publisher approval file is malformed")
        bundle["publisherApproval"] = approval_doc["publisherApproval"]
    authority_result = _service_post(
        os.getenv("TP_AUTHORITY_URL", ""), os.getenv("TP_INTERNAL_TOKEN", ""),
        "/v2/sessions/authorize", bundle,
    )
    task_id = str(authority_result.get("taskID", ""))
    if not task_id:
        raise SystemExit("TP authority response did not include taskID")
    backend_result = _service_post(
        os.getenv("BACKEND_URL", ""), os.getenv("AGGREGATOR_INTERNAL_TOKEN", ""),
        "/aggregator/nife-v2/session", {"descriptor": authority_result},
    )
    Path(args.output).write_text(json.dumps(authority_result, indent=2), encoding="utf-8")
    print(json.dumps({"taskID": task_id, "sessionID": authority_result.get("sessionID"),
                      "backendStatus": backend_result.get("status"), "descriptorPath": str(Path(args.output).resolve())}))


def main() -> None:
    parser = argparse.ArgumentParser(prog="tp-client")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("keygen")
    gen.add_argument("--out", required=True)
    prep = sub.add_parser("prepare-enrollment")
    prep.add_argument("--key", required=True)
    prep.add_argument("--task-id", required=True)
    prep.add_argument("--publisher", required=True)
    prep.add_argument("--chain-id", required=True)
    prep.add_argument("--escrow-contract", required=True)
    prep.add_argument("--task-commit-hash", required=True)
    prep.add_argument("--out", required=True)
    enroll = sub.add_parser("submit-enrollment")
    enroll.add_argument("--input", required=True, help="Enrollment JSON including publisher wallet signature")
    approve_session = sub.add_parser("approve-session")
    approve_session.add_argument("--key", required=True)
    approve_session.add_argument("--descriptor", required=True)
    approve_session.add_argument("--out", required=True)
    approve_final = sub.add_parser("approve-final-manifest")
    approve_final.add_argument("--key", required=True)
    approve_final.add_argument("--manifest", required=True)
    approve_final.add_argument("--out", required=True)
    authorize = sub.add_parser("authorize-session")
    authorize.add_argument("--input", required=True, help="Session descriptor, aggregator signature and publisher approval")
    authorize.add_argument("--approval-file", help="Approval JSON written by tp-client approve-session")
    authorize.add_argument("--out", required=True)
    sub.add_parser("serve")
    args = parser.parse_args()
    if args.command == "keygen":
        _generate(Path(args.out))
    elif args.command == "prepare-enrollment":
        _prepare_enrollment(args)
    elif args.command == "submit-enrollment":
        _submit_enrollment(args)
    elif args.command == "authorize-session":
        _authorize_session(args)
    elif args.command == "approve-session":
        args.input = args.descriptor
        _approve_document(args, publisher_session_approval_message)
    elif args.command == "approve-final-manifest":
        args.input = args.manifest
        _approve_document(args, publisher_final_approval_message)
    else:
        from tp_client.server import run_from_environment
        run_from_environment()


if __name__ == "__main__":
    main()
