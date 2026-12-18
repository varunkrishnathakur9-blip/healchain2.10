# HealChain per-coordinate NIFE v2

## Status and activation

`nife_p256_coord_v2` has source paths in the TP-client, FL-client, backend, aggregator, and task-creation UI. The UI exposes explicit protocol and incentive-version selectors, but publisher enrollment/session/manifest approval remain operator-mediated. Existing synthetic M2/M4 integration evidence and local incentive-v2 contract evidence are documented in `NIFE_REDESIGN_IMPLEMENTATION_REPORT.md` and `INCENTIVE_REDESIGN_IMPLEMENTATION_REPORT.md`. This remains a research prototype, not a formal security result or a complete M1-M7 execution.

V2 is opt-in. `Task.protocolVersion` defaults to `nddfe_sparse_v1`; `Task.incentiveVersion` defaults to `1`. Task creation can explicitly select `nife_p256_coord_v2` and incentive version `2`. Creating such a task is insufficient by itself: publisher key enrollment, a signed session descriptor, task-local aggregator key bundle, and final-manifest approval are also required. Incentive version 2 is allowed only with NIFE v2 and has a 64-participant on-chain limit. Missing or invalid v2 metadata fails closed in v2 paths. Existing tasks and commitments remain legacy. Do not relabel old ciphertexts or commitments as v2.

The source-level entry points are:

- Shared cryptographic format and primitives: `nife_protocol_v2/protocol.py`.
- Publisher authority and HTTP server: `tp_client/authority.py`, `tp_client/server.py`.
- Publisher CLI: `python -m tp_client.cli`.
- Miner v2 encrypt-and-wrap path: `fl_client/src/crypto/nife_v2.py::encrypt_v2_submission`, selected by `fl_client/src/tasks/lifecycle.py` for v2 tasks.
- Backend session/submission relay: `backend/src/services/nifeV2Service.ts` and the `/aggregator/nife-v2/*` routes.
- Aggregator v2 dispatcher and execution: `aggregator/src/main.py::HealChainAggregator._secure_aggregate_nife_v2` and `aggregator/src/crypto/nife_v2.py::aggregate_v2_session`.

## Roles and trust assumptions

- **Publisher/TP authority:** holds a P-256 signing scalar outside the backend and aggregator. Its encrypted PEM and local SQLite state are operator-managed. It verifies publisher-wallet authorization, P-256 proof of possession, task escrow state, and approvals. The publisher authorizes the participant/weight roster; the existing contracts do not independently commit the full roster.
- **Miner:** holds its P-256 NIFE scalar, encrypts its quantized update, signs the submission manifest, and sends only the recipient-encrypted envelope to the backend.
- **Aggregator:** has distinct EVM-authentication, P-256 NIFE, and P-256 transport scalars. It receives and decrypts the opaque transport envelope, forms the exact accepted-set manifest, and obtains one authorized functional-key envelope. For existing candidate-signature compatibility, the selected aggregator's NIFE public key is also required to equal its registered P-256 participant/candidate-signing key; this is a remaining key-role coupling.
- **Backend:** coordinates and stores public metadata and opaque envelopes. It does not hold the publisher scalar or decrypt either envelope. It checks task/session/round/participant consistency and uses authenticated routes.
- **Network/operator:** the TP Flask service defaults to loopback HTTP. Remote use requires a protected private network or TLS-terminating reverse proxy; the bearer token alone does not provide transport confidentiality.

The construction assumes the publisher authority follows its authorized query policy. Publisher-aggregator collusion can recover individual updates because the publisher knows the masks and the aggregator sees individual NIFE ciphertext points. The scheme also does not prove encrypted updates are honestly computed or that scores match them. No formal security proof, differential privacy, Byzantine robustness, or general collusion resistance is established.

## Canonical encoding and cryptographic operations

Canonical signed/encrypted objects use UTF-8 JSON with sorted keys, compact separators, ASCII escaping, and NaN disabled (`canonical_json`). P-256 points use fixed-width lowercase `x_hex,y_hex` text and 64-byte `x || y` binary form. Task IDs are restricted to ASCII `[A-Za-z0-9._:-]`, length 1 through 256. Addresses are validated 20-byte EVM addresses and normalized to lowercase. Integers in the mask context use unsigned 64-bit big-endian encoding; the task ID uses a 16-bit big-endian length prefix; the session ID is UUID bytes.

Miner and authority derive the P-256 shared point independently:

```text
S_i = s_i * P_TP = s_TP * P_i
```

For coordinate `j`, the implementation's context is the v2 coordinate-mask domain, length-prefixed task ID, round, session UUID, 20-byte miner address, 64-byte miner public point, submission counter, and coordinate index. The shared point's canonical 64 bytes are input key material to HKDF-SHA256. The HKDF salt is `SHA256(context)` and its info includes the coordinate-mask domain, `scalar`, and a one-byte retry count. It expands to 48 bytes, reduces modulo the P-256 group order, and retries if the scalar is zero. This serialization and KDF are implemented in `derive_coordinate_mask`; do not replace them with string concatenation or another hash primitive.

For signed quantized value `q_ij` and aggregator NIFE point `P_A = s_A G`:

```text
C_ij = r_ij G + q_ij P_A
```

The v2 plaintext does not contain `baseMask`, an individual mask scalar, or an individual mask point. The FL-client wraps the canonical sparse point payload in a fresh ephemeral P-256 ECDH envelope using HKDF-SHA256 and AES-256-GCM (12-byte nonce, 16-byte tag). Associated data binds protocol, task, round, session, miner, counter, dimension, scale, indices, and payload hash. The signed manifest binds those fields, score commitment, weight, payload/envelope hashes, and descriptor hash. The backend stores the envelope and public metadata; it does not decrypt the payload.

For the publisher-approved accepted set and positive integer weights `y_i`, the TP authority computes coordinate keys only for coordinates with at least two distinct contributors:

```text
k_j = sum(y_i * r_ij) mod n
Z_j = sum(y_i * C_ij) - k_j G
D_j = inverse(s_A) * Z_j
Q_j = signed_BSGS(D_j) = sum(y_i * q_ij)
Delta_j = Q_j / (1,000,000 * sum_i(y_i))
```

The denominator uses the total weight of accepted submissions, including miners whose sparse set omits a coordinate. Omitted coordinates contribute zero. Coordinates below the minimum contributor threshold are not given a functional key and are output as zero, with suppression metrics. This deliberately changes the exact weighted mean for suppressed coordinates and may affect convergence.

The descriptor limits `maxWeightSum` to at most 25 and requires `maxQuantizedAbs = 10^10`; the signed interval must satisfy `2 * maxQuantizedAbs * sum(weights) < n`. The aggregator also enforces `NIFE_MAX_RECOVERY_BOUND` (default `10^12`). These are prototype safeguards, not proof that arbitrary configurations are safe or resource-bounded.

## Enrollment, session authorization, and release

1. `tp-client keygen` creates a P-256 private key encrypted with a locally entered passphrase. The key is not sent to backend or aggregator.
2. Enrollment binds task, publisher Ethereum address, publisher P-256 key, protocol, chain, escrow contract, task commitment, nonce, and expiry. The publisher signs the statement with EIP-191; the authority checks P-256 proof of possession and independently reads on-chain publisher, commitment, task status, deadline, chain ID, contract code, and escrow funding. SQLite prevents a conflicting enrollment for a task.
3. A proposed pre-encryption descriptor includes the task/round/session, publisher, selected aggregator and its key-role public keys, participant roster and positive integer weights, model dimension, quantization and BSGS policy, threshold, and submission deadline. Publisher P-256 approval and aggregator wallet/P-256 proofs are required. The TP authority signs the accepted descriptor and stores one session per task/round in local SQLite. Backend checks this signature against its task and verified miner rows before storing it.
4. The FL-client verifies the publisher-signed descriptor and roster before encryption. Backend verifies authenticated wallet identity, miner P-256 signature, task/round/session, roster, counter, dimensions, indices, hashes, and format before persisting. V2 submission and legacy `Gradient` rows are written in a DB transaction; v2 retrieval uses the dedicated v2 records. Legacy retrieval routes reject v2 tasks.
5. After the submission window closes, the aggregator verifies the miner signatures and creates a canonical final accepted-set manifest. The publisher must approve that exact manifest. The TP validates it against the authorized roster and submissions, then uses a SQLite `BEGIN IMMEDIATE` transaction and a unique session release row to generate and persist one envelope. An identical retry returns the previously stored envelope; a different manifest is rejected.
6. The key payload is publisher-signed and encrypted to the aggregator's transport public key. The aggregator checks its signature, task/round/session/recipient/manifest binding, contributor eligibility and points, then performs weighted cancellation and BSGS. It relays the opaque envelope through backend and reads it back through the authenticated task-scoped API.

Publisher approvals are currently an operator-controlled/offline step; the frontend does not create or sign v2 enrollment/session workflow documents. The session proposal must be assembled from the actual task/round/selected aggregator and verified roster. `aggregator/scripts/prepare_nife_v2_session.py` attaches aggregator signatures/proofs to such a proposal; it does not independently select or authenticate the roster. Do not fabricate those fields from unverified metadata.

## Persistence and API surface

The additive migration `20261217120000_nife_v2_sessions` introduces `Task.protocolVersion`, `NifeV2Session`, and `NifeV2Submission` in both the canonical and explicit fresh-install schemas. It is copied in `backend/prisma/fresh/migrations`; the migration is transactional and uses guarded object creation. The old legacy migration chain remains guarded/unsupported as a fresh-install path. Existing-database rollout and migration-history recovery remain separate operational decisions. No production database was used for the v2 tests.

V2 endpoints under `/aggregator` are:

- `POST /nife-v2/session`: internal bearer-authenticated relay of a publisher-signed descriptor.
- `POST /nife-v2/submit-update`: wallet nonce authentication plus signed miner submission validation and persistence.
- `GET /nife-v2/session/:taskID` and `GET /nife-v2/submissions/:taskID`: wallet-authenticated, selected-aggregator-only reads.
- `POST /nife-v2/finalize`: authenticated selected-aggregator final-manifest/envelope relay.

The TP authority provides `/v2/enroll`, `/v2/sessions/authorize`, and `/v2/sessions/finalize`, all bearer-protected; `/health` is public. These use HTTP in the current implementation. They require TLS/private networking outside a loopback development environment.

## Incentive and score commitment version 2

The optional `incentiveVersion = 2` path preserves the existing L2 score calculation and encodes it with the existing `10^6` precision. The miner computes a score commitment only after the canonical sparse ciphertext payload digest is available. The commitment binds chain, RewardDistribution contract, task, round, session, miner, payload hash, encoded score, and nonce using typed Solidity `abi.encode` and Keccak-256. The exact byte-level definition and score bound are in `INCENTIVE_MECHANISM_V2.md`.

The publisher approves the final accepted-set manifest. Backend verifies that approval and the accepted submissions before M6, then `BlockPublisher.publishBlockV2` stores the accepted participants, commitments, payload digests, round, session, and manifest hash. `RewardDistribution` verifies score reveals against those on-chain accepted digests, freezes the median of valid reveals after the reward/dispute windows close, caps each valid score at that median, and distributes by capped score. Unrevealed miners are excluded from the median and receive zero effective score. If the capped denominator is zero, the entire escrow pool is refunded to the publisher. Division residue goes to the aggregator when the denominator is positive.

This does not prove that a reported score is the true norm of an encrypted update, does not prevent a valid encrypted malicious update from affecting the model, and is not general collusion resistance. The accepted set depends on publisher approval validated by backend and an authorized backend publisher on chain. Do not silently use v2 commitments for version 1 tasks or invoke v1 fallback for a v2 task.

## Verification and evidence boundary

The current automated NIFE v2 suite uses actual shared primitives, FL-client `encrypt_v2_submission`, TP authority and Flask routes, backend Express routes with disposable PostgreSQL, Python EIP-191 signing, aggregator receiver/config/aggregation, and signed-BSGS recovery. It verifies raw oracle `[60, 260, 25, -30]`, and normalized output `[0.00001, 0.000043333333333333334, 0.000004166666666666667, 0.0]` with maximum absolute error `0.0`. One singleton-contributor coordinate is suppressed to zero. A separate test uses a disposable local Hardhat network to verify escrow-chain task binding.

The suite does not execute frontend enrollment, all M1-M7 transitions, M5 feedback/candidate validation, or M6 publication for a v2 task. The backend test server seeds a synthetic task/roster and the primary integration's authority fixture injects a test chain verifier; a separate local Hardhat test exercises the real escrow read path. A later adversarial evaluation ran a bounded one-epoch/two-image-per-client smoke using the checked-in 25,783,873-parameter Sequential CNN on the supplied ChestXRay partitions. It exercised local training, DGC, quantization, range validation, scoring, and plaintext B0/B1/B2 reconstruction through production FL-client functions, then calculated descriptive metrics on a fixed 32-image test subset. The baseline predicted one class for every image, and the JPEG adapter's intensity/resize behavior is not verified against the missing preprocessed `.npy` pipeline; these values are not interpretable model-performance results. The run did not execute the full `run_task`/backend submission lifecycle or NIFE/BSGS over the full model dimension. See `ADVERSARIAL_EVALUATION_REPORT.md` and raw outputs under `experimentation_and_result_Analysis/adversarial_evaluation/results/`. Earlier reports' environment statements remain historical for their run dates.

## Compatibility and limitations

- `nddfe_sparse_v1` remains the default and existing production workflow. Its `baseMask`, legacy `skFE`, and `FE_FUNCTION_KEY` behavior are not v2.
- The frontend supports explicit task protocol and incentive-version selection plus display of v2 settlement state. Publisher enrollment, descriptor proposal, and final-manifest approval UX are still absent; v2 provisioning remains operator-mediated.
- The TP local SQLite database is a single-authority durable replay store; backup, access control, availability, multi-instance coordination, and restore policy remain operator responsibilities.
- The backend cannot enforce TLS, network isolation, or secret-manager storage by this code alone.
- The selected aggregator's NIFE key remains coupled to its registered P-256 M5 signing identity for compatibility. A future key-rotation/key-role review should address this.
- Threshold suppression leaks sparse indices, participant identities, weights, dimensions, and contributor counts. Threshold two assumes no collusion; for a stated collusion bound `t`, a policy targeting two unknown contributors needs `k_min >= t + 2`.
- The suite is correctness/interoperability evidence, not a proof of privacy, malicious-miner robustness, score integrity, or security against publisher-aggregator collusion.
