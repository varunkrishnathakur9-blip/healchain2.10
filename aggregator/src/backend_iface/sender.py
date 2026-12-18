# HealChain Aggregator - Backend Sender
# opaque send

"""
HealChain Aggregator – Backend Sender
====================================

Responsibilities:
-----------------
- Send opaque payloads to backend relay
- Broadcast candidate blocks (M4)
- Publish verified payloads (M6)

SECURITY MODEL:
---------------
- Backend is UNTRUSTED
- Performs EIP-191 wallet authentication signing for M6 only
- Does not verify miner ciphertexts, signatures, or aggregation data
- All payloads are assumed to be validated upstream
"""

import os
import time
from typing import Dict

import requests
from eth_account import Account
from eth_account.messages import encode_defunct

from utils.logging import get_logger
from utils.performance_metrics import record_metric_event
from state.task_config import TaskConfiguration

logger = get_logger("backend_iface.sender")


class BackendSender:
    """
    Thin client for sending data to the backend relay.
    """

    def __init__(self, task_config: TaskConfiguration):
        if not hasattr(task_config, "task_id") or not hasattr(task_config, "aggregator_private_scalar"):
            raise TypeError("BackendSender requires immutable task-scoped signing credentials")
        self.task_config = task_config
        self.task_id = task_config.task_id
        self.base_url = self._load_backend_url()
        self._http_timeout = (
            float(os.getenv("BACKEND_CONNECT_TIMEOUT", "5")),
            float(os.getenv("BACKEND_READ_TIMEOUT", "120")),
        )
        self._round_reset_retry_count = int(os.getenv("ROUND_RESET_RETRIES", "8"))
        self._round_reset_backoff_seconds = float(
            os.getenv("ROUND_RESET_BACKOFF_SECONDS", "1.0")
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def broadcast_candidate(self, candidate_block: Dict) -> bool:
        """
        Broadcast candidate block to backend for miner verification (M4 → M5).

        Parameters:
        -----------
        candidate_block : Dict
            Candidate block payload built by consensus/candidate.py

        Returns:
        --------
        success : bool
        """

        endpoint = f"{self.base_url}/aggregator/submit-candidate"

        # Normalize fields for backend (camelCase + scaled accuracy for BigInt)
        normalized_payload = {
            "taskID": candidate_block.get("task_id"),
            "round": candidate_block.get("round"),
            "modelHash": candidate_block.get("model_hash"),
            "modelLink": candidate_block.get("model_link"),
            "accuracy": int(candidate_block.get("accuracy", 0) * 1000000), # Scale to 6 decimal places for BigInt
            "miners": candidate_block.get("participants", []),
            "scoreCommits": candidate_block.get("score_commits", []),
            "aggregatorPK": candidate_block.get("aggregator_pk"),
            "hash": candidate_block.get("hash"),
            "signatureA": candidate_block.get("signatureA") or candidate_block.get("signature_a"),
            "artifactHash": candidate_block.get("artifact_hash"),
            "modelMetadata": candidate_block.get("model_metadata"),
            "timestamp": candidate_block.get("timestamp"),
        }

        try:
            request_size_bytes = len(str(normalized_payload).encode("utf-8"))
            request_started = time.perf_counter()
            resp = requests.post(
                endpoint,
                json=normalized_payload,
                headers=self._internal_auth_headers(),
                timeout=self._http_timeout,
            )
            record_metric_event(
                component="aggregator",
                task_id=self.task_id,
                event_type="candidate_broadcast_communication",
                payload={
                    "status_code": resp.status_code,
                    "success": resp.status_code == 200,
                    "request_size_bytes": request_size_bytes,
                    "duration_sec": time.perf_counter() - request_started,
                },
            )

            if resp.status_code != 200:
                logger.warning(
                    f"[BackendSender] Candidate broadcast failed "
                    f"(status={resp.status_code}): {resp.text}"
                )
                return False

            logger.info("[BackendSender] Candidate broadcast successful")
            return True

        except Exception as e:
            record_metric_event(
                component="aggregator",
                task_id=self.task_id,
                event_type="candidate_broadcast_communication",
                payload={
                    "success": False,
                    "duration_sec": time.perf_counter() - request_started
                    if "request_started" in locals()
                    else None,
                    "error": str(e),
                },
            )
            logger.error(f"[BackendSender] Error broadcasting candidate: {e}")
            return False

    def publish_payload(self, payload: Dict) -> bool:
        """
        Publish verified payload after miner consensus (M6).

        This payload is later used by:
        - smart contracts (commit–reveal / rewards)
        - auditors / observers

        Parameters:
        -----------
        payload : Dict
            Final verified task payload

        Returns:
        --------
        success : bool
        """

        endpoint = f"{self.base_url}/aggregator/publish"

        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id or task_id != self.task_id:
            logger.error("[BackendSender] Refusing M6 publish with missing or mismatched task ID")
            return False

        try:
            auth_proof = self._create_publish_auth_proof(task_id)
        except Exception as e:
            # Never retry publication without authentication or log proof material.
            logger.error(f"[BackendSender] Could not create M6 wallet authentication proof: {e}")
            return False

        # Normalize fields for backend
        normalized_payload = {
            "taskID": task_id,
            "modelHash": payload.get("model_hash"),
            "accuracy": int(payload.get("accuracy", 0) * 1000000),
            "miners": payload.get("participants", []),
            "scoreCommits": payload.get("score_commits", []),
            "verification": payload.get("verification"),
            **auth_proof,
        }

        try:
            request_size_bytes = len(str(normalized_payload).encode("utf-8"))
            request_started = time.perf_counter()
            resp = requests.post(
                endpoint,
                json=normalized_payload,
                timeout=self._http_timeout,
            )
            record_metric_event(
                component="aggregator",
                task_id=self.task_id,
                event_type="publish_payload_communication",
                payload={
                    "status_code": resp.status_code,
                    "success": resp.status_code == 200,
                    "request_size_bytes": request_size_bytes,
                    "duration_sec": time.perf_counter() - request_started,
                },
            )

            if resp.status_code != 200:
                logger.warning(
                    f"[BackendSender] Payload publish failed "
                    f"(status={resp.status_code})"
                )
                return False

            logger.info("[BackendSender] Payload published successfully")
            return True

        except Exception as e:
            record_metric_event(
                component="aggregator",
                task_id=self.task_id,
                event_type="publish_payload_communication",
                payload={
                    "success": False,
                    "duration_sec": time.perf_counter() - request_started
                    if "request_started" in locals()
                    else None,
                    "error": str(e),
                },
            )
            logger.error(f"[BackendSender] Error publishing payload: {e}")
            return False

    def store_nife_v2_finalization(self, *, final_manifest: Dict, functional_key_envelope: Dict,
                                   publisher_approval: str | None = None) -> bool:
        """Relay the signed manifest and opaque TP envelope to the backend."""
        if final_manifest.get("taskID") != self.task_id:
            logger.error("[BackendSender] Refusing NIFE v2 finalization for a different task")
            return False
        try:
            from nife_protocol_v2.protocol import canonical_json, sha256_hex

            manifest_hash = sha256_hex(canonical_json(final_manifest))
            message = f"HealChain NIFE v2 final accepted-set manifest\n{manifest_hash}"
            key = self.task_config.aggregator_private_scalar.to_bytes(32, "big")
            manifest_signature = Account.sign_message(
                encode_defunct(text=message), private_key=key
            ).signature.hex()
            if not manifest_signature.startswith("0x"):
                manifest_signature = "0x" + manifest_signature
            auth = self._create_wallet_auth_proof("aggregator.nife-v2-finalize", self.task_id)
            response = requests.post(
                f"{self.base_url}/aggregator/nife-v2/finalize",
                json={
                    "taskID": self.task_id,
                    "sessionID": final_manifest.get("sessionID"),
                    "finalManifest": final_manifest,
                    "aggregatorSignature": manifest_signature,
                    "publisherApproval": publisher_approval,
                    "functionalKeyEnvelope": functional_key_envelope,
                    **auth,
                },
                timeout=self._http_timeout,
            )
            if response.status_code != 200:
                logger.warning("[BackendSender] NIFE v2 finalization relay failed (status=%s)", response.status_code)
                return False
            return True
        except Exception as exc:
            logger.error("[BackendSender] NIFE v2 finalization relay failed: %s", exc)
            return False

    def _create_wallet_auth_proof(self, action: str, resource: str) -> Dict[str, str]:
        """Obtain and EIP-191 sign a one-time proof for this task's aggregator wallet."""
        try:
            scalar = self.task_config.aggregator_private_scalar
            private_key = scalar.to_bytes(32, byteorder="big")
            account = Account.from_key(private_key)
        except Exception as exc:
            raise ValueError("Task signing credential is invalid") from exc

        address = account.address
        if self.task_config.aggregator_address.lower() != address.lower():
            raise ValueError("Task signing credential no longer matches its selected address")

        response = requests.post(
            f"{self.base_url}/auth/nonce",
            json={
                "address": address,
                "action": action,
                "resource": resource,
            },
            timeout=self._http_timeout,
        )
        if response.status_code != 201:
            raise RuntimeError(
                f"Wallet nonce issuance failed (status={response.status_code})"
            )

        try:
            message = response.json().get("message")
        except Exception as exc:
            raise RuntimeError("Wallet nonce response was not valid JSON") from exc
        if not isinstance(message, str):
            raise RuntimeError("Wallet nonce response did not contain a message")

        expected_prefix = (
            "HealChain Authentication\n"
            f"Address: {address.lower()}\n"
            f"Action: {action}\n"
            f"Resource: {resource}\n"
            "Nonce: "
        )
        if not message.startswith(expected_prefix):
            raise RuntimeError("Wallet nonce message has an unexpected scope or address")
        nonce = message[len(expected_prefix):]
        if len(nonce) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in nonce):
            raise RuntimeError("Wallet nonce message has an invalid nonce")

        try:
            signature = Account.sign_message(
                encode_defunct(text=message), private_key=private_key
            ).signature.hex()
            if not signature.startswith("0x"):
                signature = f"0x{signature}"
        except Exception as exc:
            raise RuntimeError("Unable to sign M6 wallet authentication message") from exc
        return {"address": address, "message": message, "signature": signature}

    def _create_publish_auth_proof(self, task_id: str) -> Dict[str, str]:
        return self._create_wallet_auth_proof("aggregator.publish", task_id)

    @staticmethod
    def _internal_auth_headers() -> Dict[str, str]:
        token = os.getenv("AGGREGATOR_INTERNAL_TOKEN", "")
        if len(token) < 32:
            raise RuntimeError("AGGREGATOR_INTERNAL_TOKEN is required for candidate submission")
        return {"Authorization": f"Bearer {token}"}

    def reset_round(self, expected_round: int, model_link: str | None = None) -> bool:
        """
        Trigger a new FL round in the backend (Algorithm 4 lines 35-40).
        - Increments round counter
        - Clears old gradients
        """
        endpoint = f"{self.base_url}/aggregator/{self.task_id}/reset-round"
        resource = f"{self.task_id}:round:{expected_round}"
        payload = {"expectedRound": expected_round}
        if isinstance(model_link, str) and model_link.strip():
            payload["modelLink"] = model_link.strip()

        for attempt in range(self._round_reset_retry_count):
            try:
                request_payload = {
                    **payload,
                    **self._create_wallet_auth_proof("aggregator.reset-round", resource),
                }
                resp = requests.post(
                    endpoint,
                    json=request_payload,
                    timeout=self._http_timeout,
                )
                if resp.status_code == 200:
                    logger.info(
                        "[BackendSender] Round reset triggered successfully "
                        f"for {self.task_id} (attempt {attempt + 1}/{self._round_reset_retry_count})"
                    )
                    return True

                if 400 <= resp.status_code < 500:
                    logger.warning(
                        "[BackendSender] Round reset rejected "
                        f"(status={resp.status_code}); not retrying a non-transient request"
                    )
                    return False

                logger.warning(
                    "[BackendSender] Round reset failed "
                    f"(status={resp.status_code}, attempt={attempt + 1}/{self._round_reset_retry_count}): {resp.text[:500]}"
                )
            except Exception as e:
                logger.warning(
                    "[BackendSender] Error triggering round reset "
                    f"(attempt={attempt + 1}/{self._round_reset_retry_count}): {e}"
                )

            if attempt < self._round_reset_retry_count - 1:
                time.sleep(self._round_reset_backoff_seconds * (attempt + 1))

        return False

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _load_backend_url(self) -> str:
        """
        Load backend base URL from environment.
        """
        url = os.getenv("BACKEND_URL")
        if not url:
            raise EnvironmentError("BACKEND_URL not set")

        logger.info(f"[BackendSender] Using backend URL: {url}")
        return url.rstrip("/")
