"""HTTP surface for a publisher-operated TP-client authority."""

from __future__ import annotations

import hmac
import json
import os
from functools import wraps

from flask import Flask, jsonify, request

from tp_client.authority import PublisherAuthority


def create_app(authority: PublisherAuthority, internal_token: str) -> Flask:
    if len(internal_token) < 32:
        raise ValueError("TP_INTERNAL_TOKEN must contain at least 32 characters")
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

    def authorized(handler):
        @wraps(handler)
        def wrapped(*args, **kwargs):
            value = request.headers.get("Authorization", "")
            supplied = value[7:] if value.lower().startswith("bearer ") else ""
            if not supplied or not hmac.compare_digest(internal_token, supplied):
                return jsonify({"error": "unauthorized authority request"}), 401
            return handler(*args, **kwargs)
        return wrapped

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "protocolVersion": "nife_p256_coord_v2"})

    @app.post("/v2/enroll")
    @authorized
    def enroll():
        body = request.get_json(force=True)
        result = authority.register_enrollment(
            body.get("statement", {}), str(body.get("walletSignature", "")),
            str(body.get("p256Proof", "")),
        )
        return jsonify(result), 201

    @app.post("/v2/sessions/authorize")
    @authorized
    def authorize_session():
        body = request.get_json(force=True)
        result = authority.authorize_session(
            body.get("descriptor", {}),
            str(body.get("aggregatorWalletSignature", "")),
            str(body.get("publisherApproval", "")),
        )
        return jsonify(result), 201

    @app.post("/v2/sessions/finalize")
    @authorized
    def finalize_session():
        body = request.get_json(force=True)
        metrics: dict[str, object] = {}
        envelope = authority.release_keys(
            final_manifest=body.get("finalManifest", {}),
            aggregator_wallet_signature=str(body.get("aggregatorWalletSignature", "")),
            publisher_approval=str(body.get("publisherApproval", "")),
            submissions=body.get("submissions", []),
            metrics_out=metrics,
        )
        return jsonify({"functionalKeyEnvelope": envelope, "metrics": metrics})

    @app.errorhandler(ValueError)
    def invalid_input(error):
        return jsonify({"error": str(error)}), 400

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify({"error": "authority request exceeds size limit"}), 413

    return app


def run_from_environment() -> None:
    key_path = os.environ.get("TP_KEY_PATH", "").strip()
    state_path = os.environ.get("TP_STATE_DB_PATH", "").strip()
    password = os.environ.get("TP_KEY_PASSWORD", "")
    token = os.environ.get("TP_INTERNAL_TOKEN", "")
    if not key_path or not state_path or not password or len(token) < 32:
        raise RuntimeError("TP_KEY_PATH, TP_STATE_DB_PATH, TP_KEY_PASSWORD and TP_INTERNAL_TOKEN are required")
    authority = PublisherAuthority.from_encrypted_pem(key_path, password, state_path)
    app = create_app(authority, token)
    app.run(host=os.getenv("TP_HOST", "127.0.0.1"), port=int(os.getenv("TP_PORT", "5010")), debug=False)
