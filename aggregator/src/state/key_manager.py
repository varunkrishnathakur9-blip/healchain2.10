# HealChain Aggregator - Key Management
# FE key handling


"""
HealChain Aggregator – Key Manager
=================================

Responsibilities:
-----------------
- Load and store cryptographic keys for a single task
- Provide safe access to:
    - skA  (Aggregator private key)
    - pkA  (Aggregator public key)
    - pkTP (Task Publisher public key)
    - skFE (Functional Encryption key)
- Provide EC point parsing helpers for verifier

NON-RESPONSIBILITIES:
---------------------
- No cryptographic operations
- No backend access
- No smart contract logic
"""

from typing import Optional, Dict

from tinyec.ec import Point

from crypto.ec_utils import (
    curve,
    G,
    parse_point,
    parse_hex_point,
    serialize_point,
)

from utils.logging import get_logger
from state.task_config import TaskConfiguration

logger = get_logger("state.key_manager")


class KeyManager:
    """
    Task-scoped cryptographic key container.
    """

    def __init__(self, task_config: TaskConfiguration):
        if not isinstance(task_config, TaskConfiguration):
            raise TypeError("KeyManager requires an immutable TaskConfiguration")
        self.task_config = task_config
        self.task_id = task_config.task_id

        # --- Core keys ---
        self.skA: Optional[int] = None
        self.pkA: Optional[Point] = None

        self.pkTP: Optional[Point] = None
        self.skFE: Optional[int] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load(
        self,
        backend_receiver=None,
        metadata: Optional[Dict] = None,
        task_public_keys: Optional[Dict] = None,
    ):
        """
        Load keys from immutable task configuration and validated backend metadata.
        
        Algorithm 2.2: skFE is derived deterministically from task metadata.

        Parameters:
        -----------
        backend_receiver : BackendReceiver, optional
            Backend receiver instance for fetching key derivation metadata (Algorithm 2.2)
        metadata : Dict, optional
            Pre-fetched metadata to avoid redundant backend calls
        """

        logger.info(f"[KeyManager] Loading keys for task {self.task_id}")

        # Private scalar and public point were validated together before task startup.
        self.skA = self.task_config.aggregator_private_scalar
        self.pkA = parse_point(self.task_config.aggregator_public_key)
        if task_public_keys is None:
            task_public_keys = self.task_config.public_keys()

        # Task Publisher public key:
        # Prefer backend task-scoped key when available for strict task alignment.
        backend_tp_pk = None
        if task_public_keys and isinstance(task_public_keys, dict):
            backend_tp_pk = (task_public_keys.get("tpPublicKey") or "").strip()
        if backend_tp_pk:
            try:
                self.pkTP = parse_point(backend_tp_pk)
            except Exception as e:
                raise ValueError(f"Invalid tpPublicKey from backend for task {self.task_id}: {e}") from e
        else:
            self.pkTP = parse_point(self.task_config.publisher_public_key)

        # Functional Encryption key (Algorithm 2.2)
        # Derive from backend metadata (deterministic)
        if backend_receiver or metadata:
            try:
                if not metadata and backend_receiver:
                    metadata = backend_receiver.fetch_key_derivation_metadata()
                
                if metadata:
                    # Verify aggregator address matches (if provided)
                    backend_agg = str(metadata.get("aggregatorAddress", "")).lower()
                    if backend_agg and backend_agg != self.task_config.aggregator_address.lower():
                        raise ValueError("Aggregator address does not match task metadata")
                    
                    # Derive skFE using same method as backend (Algorithm 2.2)
                    self.skFE = self.derive_skfe_from_task(
                        publisher_address=metadata["publisher"],
                        miner_public_keys=metadata["minerPublicKeys"],
                        nonce_tp=metadata["nonceTP"]
                    )
                    logger.info(
                        f"[KeyManager] skFE derived from backend metadata "
                        f"(Algorithm 2.2): {metadata.get('minerCount', 0)} miners, "
                        f"aggregator: {self.task_config.aggregator_address}"
                    )
                else:
                    raise ValueError("Failed to fetch key derivation metadata")
            except Exception as e:
                logger.warning(
                    f"[KeyManager] Failed to derive skFE from backend: {e}. "
                    "Falling back to the startup-loaded FE key, if configured."
                )
                if self.task_config.fe_function_key is None:
                    raise ValueError("Metadata derivation failed and no FE fallback is configured") from e
                self.skFE = self.task_config.fe_function_key
        else:
            # Fallback: preserve the configured development/testing scalar.
            logger.warning(
                "[KeyManager] Using configured FE fallback (not Algorithm 2.2 compliant). "
                "Provide backend_receiver for proper key derivation."
            )
            if self.task_config.fe_function_key is None:
                raise EnvironmentError("FE_FUNCTION_KEY fallback is not configured")
            self.skFE = self.task_config.fe_function_key

        self._sanity_check(task_public_keys=task_public_keys)

        logger.info("[KeyManager] All keys loaded successfully")

    # ------------------------------------------------------------------
    # Helper Methods
    # ------------------------------------------------------------------

    def parse_ciphertext_point(self, hex_point: str) -> Point:
        """
        Parse EC point from miner ciphertext.

        Format (FL-client):
            "x_hex,y_hex"
        """
        return parse_hex_point(hex_point)

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Sanity Checks
    # ------------------------------------------------------------------


    def derive_skfe_from_task(
        self,
        publisher_address: str,
        miner_public_keys: list,
        nonce_tp: str
    ) -> int:
        """
        Derive skFE using the same method as backend (Algorithm 2.2).
        
        This is deterministic: same inputs = same skFE.
        Matches backend implementation in keyDerivation.ts:
        skFE = H(publisherAddr || minerPKs || taskID || nonceTP)
        
        Parameters:
        -----------
        publisher_address : str
            Task publisher's wallet address
        miner_public_keys : list[str]
            List of miner public keys (should be sorted)
        nonce_tp : str
            Nonce from M1 task creation (64 hex chars)
        
        Returns:
        --------
        skFE : int
            Functional encryption key
        """
        # Build input string (same as backend: keyDerivation.ts line 69)
        # Format: publisher || pk1 || pk2 || ... || taskID || nonce
        input_parts = [
            publisher_address.lower(),  # Normalize like backend
            *sorted(miner_public_keys),  # Sort for deterministic order
            self.task_id,
            nonce_tp
        ]
        input_string = "||".join(input_parts)
        
        # Hash using keccak256 (same as backend uses ethers.keccak256)
        # Python equivalent: use pycryptodome's keccak (has Windows wheels)
        try:
            from Crypto.Hash import keccak
            k = keccak.new(digest_bits=256)
            k.update(input_string.encode('utf-8'))
            hash_hex = k.hexdigest()
        except ImportError:
            # Fallback: try pysha3 (requires compilation on Windows)
            try:
                import sha3
                k = sha3.keccak_256()
                k.update(input_string.encode('utf-8'))
                hash_hex = k.hexdigest()
            except ImportError:
                raise ImportError(
                    "keccak256 not available. Install pycryptodome: pip install pycryptodome"
                )
        
        # Convert to int and reduce modulo curve order (same as backend)
        # secp256r1 curve order (from keyDerivation.ts line 77)
        CURVE_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
        skFE = int(hash_hex, 16) % CURVE_ORDER
        
        # Ensure non-zero (same check as backend line 81)
        if skFE == 0:
            raise ValueError("Derived skFE is zero (extremely unlikely)")
        
        logger.info("[KeyManager] Functional key derived from task metadata")
        return skFE

    def _sanity_check(self, task_public_keys: Optional[Dict] = None):
        """
        Ensure keys are internally consistent.
        """

        if self.skA <= 0:
            raise ValueError("Invalid aggregator private key")

        # Verify pkA = skA * G
        derived_pkA = self.skA * G
        if derived_pkA != self.pkA:
            # Provide detailed error message with guidance
            logger.warning(
                f"[KeyManager] Public key mismatch detected:\n"
                f"  Derived from SK: ({derived_pkA.x}, {derived_pkA.y})\n"
                f"  From task configuration: ({self.pkA.x}, {self.pkA.y})\n"
                "  Using the scalar-derived public key"
            )
            # Auto-correct: use the derived public key (pkA is public anyway, so deriving from skA is safe)
            self.pkA = derived_pkA
            logger.info(
                "[KeyManager] Using derived public key. "
                "Task public-key metadata should match this point: "
                f"{serialize_point(derived_pkA)}"
            )

        # Strict task-scoped key alignment against backend task metadata, when available.
        if task_public_keys and isinstance(task_public_keys, dict):
            expected_agg_pk_raw = (task_public_keys.get("aggregatorPublicKey") or "").strip()
            if expected_agg_pk_raw:
                try:
                    expected_agg_pk = parse_point(expected_agg_pk_raw)
                except Exception as e:
                    raise ValueError(
                        f"Invalid aggregatorPublicKey from backend for task {self.task_id}: {e}"
                    ) from e

                if derived_pkA != expected_agg_pk:
                    raise ValueError(
                        "Aggregator key mismatch for this task: configured scalar does not match "
                        "task-selected aggregatorPublicKey from backend. "
                        f"derived_pkA={serialize_point(derived_pkA)} "
                        f"expected_pkA={serialize_point(expected_agg_pk)}"
                    )

            expected_tp_pk_raw = (task_public_keys.get("tpPublicKey") or "").strip()
            if expected_tp_pk_raw:
                try:
                    expected_tp_pk = parse_point(expected_tp_pk_raw)
                except Exception as e:
                    raise ValueError(
                        f"Invalid tpPublicKey from backend for task {self.task_id}: {e}"
                    ) from e
                if self.pkTP != expected_tp_pk:
                    raise ValueError(
                        "Task publisher public key mismatch for this task. "
                        f"configured_tp={serialize_point(self.pkTP)} "
                        f"expected_tp={serialize_point(expected_tp_pk)}"
                    )

        if self.skFE <= 0:
            raise ValueError("Invalid FE function key")

        if not curve.on_curve(self.pkTP.x, self.pkTP.y):
            raise ValueError(
                "TP public key not on curve. "
                "Please check the backend task public-key metadata."
            )

        logger.info("[KeyManager] Key sanity check passed")
