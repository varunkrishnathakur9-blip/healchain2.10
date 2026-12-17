# HealChain Aggregator - Backend Receiver
# opaque receive

"""
HealChain Aggregator – Backend Receiver
======================================

Responsibilities:
-----------------
- Fetch opaque data blobs from backend
- Provide simple polling interface for:
    - miner submissions (M4)
    - miner feedback (M5)

SECURITY MODEL:
---------------
- Backend is UNTRUSTED
- This module performs NO cryptographic validation
- All received data is treated as potentially malicious
"""

import time
import base64
import requests
from typing import List, Dict, Optional

from utils.logging import get_logger
from eth_account import Account
from eth_account.messages import encode_defunct
from state.task_config import TaskConfiguration

logger = get_logger("backend_iface.receiver")


class BackendReceiver:
    """
    Thin client for receiving data from the backend relay.
    """

    def __init__(self, task_id: str | TaskConfiguration):
        is_task_config = not isinstance(task_id, str) and hasattr(task_id, "task_id")
        self.task_config = task_id if is_task_config else None
        self.task_id = task_id.task_id if is_task_config else task_id
        self.base_url = self._load_backend_url()
        import os
        # Use separate connect/read timeout to tolerate very large ciphertext payloads.
        self._http_timeout = (
            float(os.getenv("BACKEND_CONNECT_TIMEOUT", "5")),
            float(os.getenv("BACKEND_READ_TIMEOUT", "120")),
        )
        self._ciphertext_retry_count = int(os.getenv("CIPHERTEXT_FETCH_RETRIES", "6"))
        # Cache ciphertext once fetched so we don't keep hitting backend/DB
        # for the same large payload on every polling cycle.
        self._ciphertext_cache: Dict[str, object] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fetch_submissions(self) -> List[Dict]:
        """
        Fetch miner submissions for this task.

        Returns:
        --------
        List of submission dicts (possibly empty)
        """

        endpoint = f"{self.base_url}/aggregator/{self.task_id}/submissions"

        try:
            # Submissions payload can be large (ciphertext vectors), so allow longer read time.
            resp = requests.get(
                endpoint,
                headers=self._wallet_auth_headers("aggregator.list-submissions", self.task_id),
                timeout=self._http_timeout,
            )
            if resp.status_code != 200:
                logger.warning(
                    f"[BackendReceiver] Submissions fetch failed "
                    f"(status={resp.status_code})"
                )
                return []

            data = resp.json()
            if not isinstance(data, list):
                logger.warning(
                    "[BackendReceiver] Invalid submissions payload type"
                )
                return []

            # Fetch ciphertext per submission to avoid massive single-response payloads.
            # Backend returns lightweight metadata in this endpoint.
            # IMPORTANT: reuse cached ciphertext for already-seen submissions to reduce
            # backend Prisma load and avoid repeated large-row reads.
            enriched: List[Dict] = []
            for item in data:
                grad_id = item.get("id")
                if not grad_id:
                    logger.warning("[BackendReceiver] Submission missing id; skipping")
                    continue

                ciphertext = self._ciphertext_cache.get(grad_id)
                if ciphertext is None:
                    ciphertext = self._fetch_submission_ciphertext(grad_id)
                    if ciphertext is not None:
                        self._ciphertext_cache[grad_id] = ciphertext

                if ciphertext is None:
                    logger.warning(
                        f"[BackendReceiver] Missing ciphertext for submission id={grad_id}; skipping"
                    )
                    continue

                item["ciphertext"] = ciphertext
                enriched.append(item)

            return enriched

        except Exception as e:
            logger.error(f"[BackendReceiver] Error fetching submissions: {e}")
            return []

    def fetch_nife_v2_session(self) -> Optional[Dict]:
        """Retrieve the current v2 descriptor using the selected wallet identity."""
        endpoint = f"{self.base_url}/aggregator/nife-v2/session/{self.task_id}"
        try:
            response = requests.get(
                endpoint,
                headers=self._wallet_auth_headers("aggregator.list-submissions", self.task_id),
                timeout=self._http_timeout,
            )
            if response.status_code != 200:
                logger.warning("[BackendReceiver] NIFE v2 session fetch failed (status=%s)", response.status_code)
                return None
            data = response.json()
            return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.error("[BackendReceiver] NIFE v2 session fetch failed: %s", exc)
            return None

    def fetch_nife_v2_submissions(self) -> List[Dict]:
        """Fetch opaque v2 envelopes and expose only the normalized relay DTO."""
        endpoint = f"{self.base_url}/aggregator/nife-v2/submissions/{self.task_id}"
        try:
            response = requests.get(
                endpoint,
                headers=self._wallet_auth_headers("aggregator.list-submissions", self.task_id),
                timeout=self._http_timeout,
            )
            if response.status_code != 200:
                logger.warning("[BackendReceiver] NIFE v2 submissions fetch failed (status=%s)", response.status_code)
                return []
            rows = response.json()
            if not isinstance(rows, list):
                return []
            result: List[Dict] = []
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("manifest"), dict):
                    raise ValueError("Backend returned a malformed NIFE v2 submission")
                manifest = row["manifest"]
                item = {
                    **manifest,
                    "minerPublicKey": manifest.get("minerPublicKey"),
                    "minerAddress": row.get("minerAddress"),
                    "scoreCommit": row.get("scoreCommit"),
                    "signedManifest": manifest,
                    "minerSignature": row.get("signature"),
                    "envelope": row.get("envelope"),
                    "payloadHash": row.get("payloadHash"),
                    "envelopeHash": row.get("envelopeHash"),
                }
                result.append(item)
            return result
        except Exception as exc:
            logger.error("[BackendReceiver] NIFE v2 submissions fetch failed: %s", exc)
            return []

    def _fetch_submission_ciphertext(self, gradient_id: str):
        """
        Fetch ciphertext blob for a single submission.
        """
        endpoint = (
            f"{self.base_url}/aggregator/{self.task_id}/submissions/"
            f"{gradient_id}/ciphertext"
        )

        # Retry a few times because backend may transiently fail while serving
        # large ciphertext rows.
        for attempt in range(self._ciphertext_retry_count):
            try:
                resource = f"{self.task_id}:{gradient_id}"
                resp = requests.get(
                    endpoint,
                    headers=self._wallet_auth_headers("aggregator.get-submission-ciphertext", resource),
                    timeout=self._http_timeout,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    return payload.get("ciphertext")
                logger.warning(
                    f"[BackendReceiver] Ciphertext fetch failed for {gradient_id} "
                    f"(status={resp.status_code}, attempt={attempt + 1}/{self._ciphertext_retry_count})"
                )
            except Exception:
                logger.warning(
                    f"[BackendReceiver] Ciphertext fetch exception for {gradient_id} "
                    f"(attempt={attempt + 1}/{self._ciphertext_retry_count})"
                )

            # Small backoff before retrying
            if attempt < self._ciphertext_retry_count - 1:
                time.sleep(0.8 * (attempt + 1))

        return None

    def fetch_feedback(self) -> List[Dict]:
        """
        Fetch miner feedback messages for this task.

        Returns:
        --------
        List of feedback dicts (possibly empty)
        """

        endpoint = f"{self.base_url}/verification/{self.task_id}"

        try:
            resp = requests.get(endpoint, timeout=5)
            if resp.status_code != 200:
                logger.warning(
                    f"[BackendReceiver] Feedback fetch failed "
                    f"(status={resp.status_code})"
                )
                return []

            data = resp.json()
            if not isinstance(data, list):
                logger.warning(
                    "[BackendReceiver] Invalid feedback payload type"
                )
                return []

            # Normalize backend feedback to aggregator format
            normalized_batch = []
            for fb in data:
                miner_obj = fb.get("miner") if isinstance(fb.get("miner"), dict) else {}
                message = fb.get("message")
                miner_pk_from_message = self._extract_miner_pk_from_feedback_message(message)
                normalized = {
                    "task_id": fb.get("taskID"),
                    "miner_pk": (
                        fb.get("minerPublicKey")
                        or miner_obj.get("publicKey")
                        or miner_pk_from_message
                    ),
                    "verdict": fb.get("verdict"),
                    "signature": fb.get("signature"),
                    "candidate_hash": fb.get("candidateHash"),
                    "reason": fb.get("reason", ""),
                    "message": message,
                }
                normalized_batch.append(normalized)

            return normalized_batch

        except Exception as e:
            logger.error(f"[BackendReceiver] Error fetching feedback: {e}")
            return []

    def fetch_key_derivation_metadata(self) -> Optional[Dict]:
        """
        Fetch key derivation metadata from backend (Algorithm 2.2).

        Algorithm 2: The aggregator derives skFE deterministically using:
        skFE = H(publisher || minerPKs || taskID || nonceTP)

        This endpoint returns all inputs needed for derivation.

        Returns:
        --------
        metadata : Optional[Dict]
            {
                "taskID": str,
                "publisher": str,
                "minerPublicKeys": List[str],
                "nonceTP": str,
                "aggregatorAddress": str,
                "minerCount": int
            }
            or None if error
        """

        endpoint = f"{self.base_url}/aggregator/key-derivation/{self.task_id}"

        try:
            token = __import__("os").getenv("AGGREGATOR_INTERNAL_TOKEN", "")
            if len(token) < 32:
                logger.error("AGGREGATOR_INTERNAL_TOKEN is required for key metadata requests")
                return None
            resp = requests.get(endpoint, headers={"Authorization": f"Bearer {token}"}, timeout=5)

            if resp.status_code == 404:
                logger.warning(
                    "[BackendReceiver] Task not found for key derivation"
                )
                return None

            if resp.status_code != 200:
                logger.warning(
                    f"[BackendReceiver] Key derivation metadata fetch failed "
                    f"(status={resp.status_code}): {resp.text}"
                )
                return None

            data = resp.json()

            # Validate required fields
            required = ["taskID", "publisher", "minerPublicKeys", "nonceTP"]
            if not all(field in data for field in required):
                logger.warning(
                    "[BackendReceiver] Invalid key derivation metadata payload"
                )
                return None

            logger.info(
                f"[BackendReceiver] Key derivation metadata fetched: "
                f"{data.get('minerCount', 0)} miners"
            )
            return data

        except Exception as e:
            logger.error(
                f"[BackendReceiver] Error fetching key derivation metadata: {e}"
            )
            return None

    def fetch_task_public_keys(self) -> Optional[Dict]:
        """
        Fetch task-scoped NDD-FE public keys from backend.

        Returns:
        --------
        {
            "taskID": str,
            "tpPublicKey": str,
            "aggregatorPublicKey": str,
            "aggregatorAddress": str | None,
        }
        """
        endpoint = f"{self.base_url}/tasks/{self.task_id}/public-keys"
        try:
            resp = requests.get(endpoint, timeout=5)
            if resp.status_code != 200:
                logger.warning(
                    f"[BackendReceiver] Task public-keys fetch failed "
                    f"(status={resp.status_code})"
                )
                return None
            data = resp.json()
            if not isinstance(data, dict):
                logger.warning("[BackendReceiver] Invalid task public-keys payload type")
                return None
            return data
        except Exception as e:
            logger.error(f"[BackendReceiver] Error fetching task public-keys: {e}")
            return None

    def fetch_task_details(self) -> Optional[Dict]:
        """
        Fetch task details from backend /tasks/:taskID.

        Returns:
        --------
        Task dict or None on error.
        """
        endpoint = f"{self.base_url}/tasks/{self.task_id}"
        try:
            resp = requests.get(endpoint, timeout=5)
            if resp.status_code != 200:
                logger.warning(
                    f"[BackendReceiver] Task details fetch failed "
                    f"(status={resp.status_code})"
                )
                return None
            data = resp.json()
            if not isinstance(data, dict):
                logger.warning("[BackendReceiver] Invalid task details payload type")
                return None
            return data
        except Exception as e:
            logger.error(f"[BackendReceiver] Error fetching task details: {e}")
            return None

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _wallet_auth_headers(self, action: str, resource: str) -> Dict[str, str]:
        if self.task_config is None:
            raise RuntimeError("Task-scoped aggregator credentials are required to retrieve submissions")
        private_key = self.task_config.aggregator_private_scalar.to_bytes(32, "big")
        address = Account.from_key(private_key).address
        if address.lower() != self.task_config.aggregator_address.lower():
            raise RuntimeError("Task signing credential does not match selected aggregator")
        response = requests.post(
            f"{self.base_url}/auth/nonce",
            json={"address": address, "action": action, "resource": resource},
            timeout=self._http_timeout,
        )
        if response.status_code != 201:
            raise RuntimeError(f"Wallet nonce issuance failed (status={response.status_code})")
        message = response.json().get("message")
        expected = (
            "HealChain Authentication\n"
            f"Address: {address.lower()}\nAction: {action}\nResource: {resource}\nNonce: "
        )
        if not isinstance(message, str) or not message.startswith(expected):
            raise RuntimeError("Wallet nonce response has an unexpected scope")
        nonce = message[len(expected):]
        if len(nonce) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in nonce):
            raise RuntimeError("Wallet nonce response has an invalid nonce")
        signature = Account.sign_message(encode_defunct(text=message), private_key=private_key).signature.hex()
        if not signature.startswith("0x"):
            signature = f"0x{signature}"
        return {
            "X-Wallet-Address": address,
            "X-Wallet-Message-Base64": base64.urlsafe_b64encode(message.encode("utf-8")).rstrip(b"=").decode("ascii"),
            "X-Wallet-Signature": signature,
        }

    def _load_backend_url(self) -> str:
        """
        Load backend base URL from environment.
        """

        import os

        url = os.getenv("BACKEND_URL")
        if not url:
            raise EnvironmentError("BACKEND_URL not set")

        logger.info(f"[BackendReceiver] Using backend URL: {url}")
        return url.rstrip("/")

    @staticmethod
    def _extract_miner_pk_from_feedback_message(message: object) -> Optional[str]:
        """
        Canonical feedback message format:
            task_id|candidate_hash|verdict|reason|miner_pk

        Reason may include '|', so split only from the right once.
        """
        if not isinstance(message, str) or "|" not in message:
            return None
        try:
            return message.rsplit("|", 1)[1]
        except Exception:
            return None
