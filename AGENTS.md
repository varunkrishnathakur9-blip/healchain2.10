# HealChain repository guidance for Codex

This file records repository-specific context for future work. Source code is authoritative. Descriptions in the README, design reports, diagrams, generated artifacts, and tests may describe intended or historical behavior; verify each claim at the implementation before relying on it. This is an architecture map, not a security audit or proof that the full protocol is correct.

## 1. Project Overview

HealChain is a blockchain-assisted federated-learning prototype. It separates browser UI, an Express coordination/persistence service, Python miner clients, a Python off-chain aggregator, and Solidity contracts. Intended lifecycle labels M1–M7 are used in comments and documentation, but the whole lifecycle is not one atomic or uniformly enforced protocol. Treat off-chain DB state and on-chain state as separate until code proves synchronization.

Do not claim confidentiality, Byzantine robustness, fairness, reproducibility, or production readiness merely because the project uses elliptic-curve operations, signatures, commit–reveal, staking, or a blockchain. The implementation has known gaps listed below.

## 2. Repository Structure

- `frontend/`: Next.js App Router, React and TypeScript UI, wallet connection and contract/API clients.
- `backend/`: Express + TypeScript API, Prisma schema/migrations, coordination services, crypto helpers, IPFS and EVM adapters.
- `fl_client/`: Python miner-side task service, dataset/model loading, local training, compression, scoring, encryption, signing, and reveal support. Treat this component as frozen unless a user explicitly authorizes a specific change.
- `aggregator/`: Python off-chain collection, validation, aggregation, model update/evaluation, candidate signing, feedback and publication orchestration.
- `tp_client/`: publisher-operated P-256 NIFE v2 authority, CLI and local HTTP service.
- `contracts/`: Solidity contracts, Hardhat configs/scripts/tests, deployment records, and vendored `lib/forge-std` submodule content.
- `experimentation_and_result_Analysis/`: ChestXRay partitioning and analysis/plotting scripts and generated results. Generated output is evidence only when its inputs and run provenance are traceable.
- Root-level `.md`, reports, diagrams, `artifacts/`, and task/evaluation JSON files: mixed design, implementation, experiment, and generated materials. Do not treat their presence as proof that a run or feature completed.

Avoid broad searches that traverse `node_modules`, `.venv`, generated plots/artifacts, cached datasets, or large task-state JSON. Use `rg --files` with explicit exclusions and inspect the narrow source paths relevant to the task. Never read or copy actual `.env` values into documentation or output.

## 3. Technology Stack

Verified from the module manifests and source inspected:

- Frontend: Next.js 16, React 19, TypeScript, wagmi, RainbowKit, viem, ethers, TailwindCSS.
- Backend: Node.js, Express 4, TypeScript, Prisma 5, PostgreSQL, ethers 6, Axios, dotenv.
- Miner: Python; TensorFlow/Keras for local model work, PyTorch tensors for gradients/compression, PyCryptodome P-256 operations, ecdsa/signature helpers, Flask service, requests.
- Aggregator: Python, Flask, tinyec P-256 point operations, BSGS and model/artifact helpers; requirements include TensorFlow, NumPy and Pillow.
- TP-client: Python, PyCryptodome P-256, `eth-account`, `eth-utils`, Flask, requests and local SQLite state; dependencies are in `tp_client/requirements.txt`.
- Contracts: Solidity `^0.8.19`, OpenZeppelin 5 contracts, Hardhat 3, ethers 6.

There are multiple independent package manifests. The root `package.json` and `aggregator/package.json` have placeholder test scripts; use the module-specific scripts rather than assuming root `npm test` is meaningful. The Python directories have separate requirements. Do not assume all README prerequisites or example commands match current code.

## 4. System Architecture

- The frontend is a presentation and interaction layer. It calls backend routes and uses browser wallets for user-authorized EVM transactions. It must not host local training, gradient aggregation, or NDD-FE encryption/decryption. Current `PublishTaskForm.tsx`, `AccuracyRevealForm.tsx`, and `ScoreRevealForm.tsx` also compute Keccak commitments in the browser; this is a concrete discrepancy with a strict “no frontend cryptographic operations” constraint. Do not expand that boundary silently; clarify whether these transaction-preparation hashes are an accepted UI exception before changing them.
- The backend coordinates task/miner records, relays submissions and feedback, starts/communicates with services, verifies some signatures/candidate metadata, and submits EVM transactions through configured contract adapters. It is not the secure aggregation engine.
- `fl_client/` trains and encrypts locally, then sends serialized submissions to backend routes. Its private key and local reveal state belong to the miner runtime.
- `aggregator/` performs off-chain collection, cryptographic aggregation, bounded discrete-log recovery, update/evaluation, candidate signing, M5 feedback collection, and asks the backend to publish. It is invoked over HTTP (`aggregator/src/api_service.py`) or CLI (`aggregator/src/main.py`); it is not an on-chain contract and does not directly transact with contracts in its main workflow.
- `tp_client/` is the publisher-operated key authority for the opt-in `nife_p256_coord_v2` path. It owns the publisher P-256 key and local one-use release state; it is not integrated into frontend UX.
- Contracts hold authoritative escrow, publication metadata, stake, and reward/reveal state where those contracts are deployed and configured. Backend task statuses and Prisma records are separate mirrors/coordination state, not substitutes for chain reads.

## 5. End-to-End Workflow

This is the code path map, not a guarantee that every transition is complete in all deployments:

1. **M1 task publishing:** UI submits a task transaction to `HealChainEscrow.publishTask`; backend `POST /tasks/create` requires signed request fields and an escrow transaction hash and creates a Prisma `Task` after service checks. Contract state includes the publisher, reward, accuracy commitment, deadline, and escrow balance. Inspect `frontend/src/components/forms/PublishTaskForm.tsx`, `backend/src/api/taskRoutes.ts`, `backend/src/services/taskService.ts`, and `contracts/src/HealChainEscrow.sol`.
2. **M2 miner registration/selection:** `POST /miners/register` authenticates the wallet and calls `minerSelectionService.registerMiner`, which verifies proof and stores miner metadata. Finalization filters proof-verified miners, reads on-chain stake eligibility, and deterministically selects an aggregator in `backend/src/crypto/posSelection.ts`. The selected address is stored in `Task.aggregatorAddress`. Legacy tasks retain the metadata-derived `skFE` path; v2 finalization skips that legacy derivation and requires a separate publisher-authorized session descriptor before training.
3. **M3 local work/submission:** `fl_client/scripts/start_service.py` starts the miner Flask service; `/api/train` invokes the task lifecycle. `fl_client/src/tasks/lifecycle.py` trains, compresses, quantizes, scores, and branches only on the explicit task protocol. Legacy `nddfe_sparse_v1` uses the legacy sparse payload; `nife_p256_coord_v2` calls `fl_client/src/crypto/nife_v2.py::encrypt_v2_submission`, which verifies a signed session and sends an opaque transport envelope. The v2 training branch exists, but real local model training through v2 submission was not executed because TensorFlow and the expected local dataset were unavailable.
4. **M4 aggregation:** for legacy tasks, the supported production entrypoint accepts explicitly tagged sparse payloads; `aggregator/src/aggregation/collector.py` rejects missing, unknown, dense, mixed, or malformed legacy formats, and public `secure_aggregate()` dispatches only to sparse aggregation. Explicit v2 tasks branch through `aggregator/src/main.py::_secure_aggregate_nife_v2` to `aggregator/src/crypto/nife_v2.py`. The private `_secure_aggregate_dense()` helper and direct dense crypto tests remain legacy code; dense aggregation is unsupported and its known pipeline test fails (`scripts/test_crypto.py::test_ndd_fe_pipeline`, `ValueError: Invalid ciphertext format`). Do not claim dense correctness. A synthetic v2 M2/M4 integration passed, but v2 training, candidate/M5/M6, and the full M1-M7 lifecycle were not run together.
5. **M5 feedback:** aggregator collects feedback for a candidate hash; backend verification routes/services validate signatures and persist one vote per `(taskID, minerAddress, candidateHash)` per Prisma uniqueness. Aggregator majority and backend M6 gating both matter. Backend majority uses `ceil(participantCount * 0.5)` valid votes; do not assume the same definition as a strict Byzantine quorum.
6. **M6 publication:** backend `publisherService.publishOnChain` verifies candidate signature/metadata and feedback before calling `BlockPublisher.publishBlock`. The contract has a separate owner-administered publisher allowlist and both overloads enforce it. Batch F corrected the aggregator receiver's EIP-191 signature serialization by adding the `0x` prefix expected by the backend verifier. A synthetic M3–M6 integration using the actual receiver, sender, backend routes, sparse aggregation, feedback checks, and a disposable local Hardhat chain completed successfully. Treat this as local integration evidence only; it does not establish a live deployment or the complete M1–M7/model-training workflow. See `batch_F_sparse_only_integration_report.md`.
7. **M7 reveal/reward:** `RewardDistribution.revealAccuracy` verifies the publisher’s commitment against `HealChainEscrow`; `revealScore` verifies a participant’s commitment against the score commitment array in `BlockPublisher`, prevents repeat reveal per address, and tracks total score. `distribute` pays revealed positive-score participants proportionally (or equal fallback when no positive score is revealed), applies the configured aggregator share, sends residue to aggregator, and marks distribution. These contract transitions are authoritative on chain; backend reward rows are records/coordination.

The repo uses task-level tables and contract mappings. A Prisma task has `currentRound`, while `Block` is unique per task and `BlockPublisher.publishedBlocks` is keyed by taskID; iterative rounds and the M6 single-publication guard therefore need careful review before changing round semantics.

## 6. Component Responsibilities

### Backend

- Entrypoints and middleware: `backend/src/index.ts`, `backend/src/app.ts`, `backend/src/config/env.ts`, `backend/src/middleware/auth.ts`, `backend/src/middleware/validation.ts`.
- Routes: `backend/src/api/taskRoutes.ts`, `minerRoutes.ts`, `aggregatorRoutes.ts`, `verificationRoutes.ts`, `rewardRoutes.ts`.
- Main services: `taskService.ts`, `minerSelectionService.ts`, `trainingOrchestrationService.ts`, `aggregatorOrchestrationService.ts`, `aggregationService.ts`, `verificationService.ts`, `publisherService.ts`, `rewardService.ts`, `ipfsService.ts`.
- EVM adapters: `backend/src/contracts/{escrow,blockPublisher,rewardDistribution,stakeRegistry}.ts`.
- Persistence: `backend/prisma/schema.prisma` and migrations. Models include `Task`, `Miner`, `Gradient`, `Block`, `KeyDelivery`, `Verification`, and `Reward`.
- NIFE v2 adds `NifeV2Session` and `NifeV2Submission`, the `Task.protocolVersion` selector, signed-manifest checks and opaque-envelope relay in `backend/src/services/nifeV2Service.ts`. V2 is opt-in; do not treat task DB assertions alone as publisher-authorized session evidence.
- Express JSON body limit is configured at 1024 MB in `app.ts`; review this as an operational/resource boundary when touching APIs.
- Wallet auth now uses server-issued, expiring, single-use nonces bound to normalized wallet, action and resource on the remediated protected routes. It does not bind the entire request body. See Section 17 and trace each caller; do not assume every route or non-browser service has been updated to issue and sign the required proof.

### FL-client / Miner

- Task lifecycle and payload: `fl_client/src/tasks/lifecycle.py`; service routes: `fl_client/scripts/start_service.py`; transport helpers: `fl_client/src/transport/backend.py`.
- V2 encryption/session verification: `fl_client/src/crypto/nife_v2.py`; it uses the shared root package `nife_protocol_v2` and fails closed without an authorized descriptor.
- Data/model/training: `dataset/loader.py`, `dataset/preprocess.py`, `model/loader.py`, `training/model.py`, `training/trainer.py`, `training/gradient.py`.
- Compression/scoring/serialization: `model_compression/dgc.py`, `utils/quantize_gradients.py`, `scoring/norm.py`, `utils/serialization.py`.
- Crypto/commit: `crypto/nddfe.py`, `crypto/signature.py`, `crypto/keys.py`, `commit/commit.py`, `commit/reveal.py`.
- Task lifecycle can fall back to a local `SimpleCNN` if the task model load fails. This may make the miner’s model architecture/weight ordering inconsistent with the aggregator’s base model; inspect before assuming compatibility.
- Default `LOCAL_EPOCHS` is 1; default DGC threshold is 0.9 (keep 10% largest-magnitude entries); quantization scale is 10^6; gradient clipping passed to DGC is ±10,000. These are code defaults, not verified experiment settings.

### Aggregator

- Runtime/orchestration: `aggregator/src/main.py`, `api_service.py`.
- Backend bridge: `backend_iface/receiver.py`, `backend_iface/sender.py`.
- Validation and secure aggregation: `aggregation/collector.py`, `aggregation/verifier.py`, `aggregation/aggregator.py`.
- Crypto: `crypto/ndd_fe.py`, `crypto/ec_utils.py`, `crypto/bsgs.py`; task key handling `state/key_manager.py`.
- Model handling: `model/loader.py`, `model/apply_update.py`, `model/evaluate.py`, `model/runtime_evaluator.py`, `model/artifact.py`.
- Consensus/candidate: `consensus/candidate.py`, `feedback.py`, `majority.py`.
- V2 crypto and immutable role-separated credentials: `crypto/nife_v2.py`, `state/nife_v2_config.py`. EVM, NIFE and transport scalars are distinct. For existing candidate-signature compatibility, the selected aggregator NIFE key is also required to match its registered P-256 candidate-signing key; this remains a key-role coupling.
- `TaskState` is in memory. `utils/env_sync.py` now only exports public key snapshots to an explicitly selected file. API-service task execution passes task-local configuration and does not mutate process-wide task identity variables; the single-task CLI still reads `TASK_ID` from process environment.
- `api_service.py` launches task threads and atomically registers same-task starts. Its existing concurrency tests cover task-local configuration and duplicate starts; inspect execution/failure behavior before claiming full distributed-worker coordination.

### Task Publisher Client (NIFE v2)

- `tp_client/authority.py` implements the publisher-operated P-256 authority, authenticated enrollment, signed session/final-manifest checks, task-chain reads and SQLite-backed one-use key-release state. `tp_client/server.py` exposes bearer-protected authority routes; the development server binds to loopback and does not provide TLS.
- `tp_client/cli.py` provides key generation, enrollment preparation/submission, publisher approval, session authorization and service startup. Publisher session/final-manifest approvals are operator-mediated; no frontend v2 enrollment/approval UI exists.

### Frontend

- App Router pages live under `frontend/src/app/`; wallets/providers under `components/WalletConnect.tsx`, `app/providers.tsx`, `lib/web3.ts`; API client in `lib/api.ts`; hooks under `src/hooks/`.
- UI pages/forms cover tasks, mining, aggregator display, verification, reveals, rewards and staking. Contract ABIs/addresses and chain setup are in `lib/contracts.ts` and `lib/web3.ts`.
- Browser wallet signing and explicit user transactions are expected. Never move miner training, gradient processing, FE, or aggregation into React/browser code.

## 7. Cryptographic Design and Key Management

Treat the crypto code as protocol-critical and frozen unless explicitly authorized. Do not silently alter curves, hashes, field order, point encodings, counter widths, commitment formats, signatures, or versions.

### NDD-FE / miner and aggregator behavior

- Both sides use secp256r1 / NIST P-256 (`fl_client/src/crypto/nddfe.py`, `aggregator/src/config/curve.py`) and affine EC point encodings formatted as `x_hex,y_hex`; sparse JSON wraps these in `format`, `protocolVersion` (`nddfe_sparse_v1`), `ctr`, `totalSize`, `nonzeroIndices`, `values`, and `baseMask`.
- Miner `encrypt_update` computes shared point `s_i * pk_TP`, hashes its `x||y` bytes concatenated with an 8-byte big-endian counter and UTF-8 task ID using SHA-256, reduces modulo curve order to get `r_i`, sets `baseMask = r_i*G`, and encrypts each value as `U_i[j] = baseMask + delta'_i[j]*pk_A`. There is no explicit domain separator; task ID/counter are the explicit hash context. Miner private scalar comes from `MINER_PRIVATE_KEY`; code contains a `sk_miner = 1` fallback, but the main lifecycle later requires the configured private key for submission signature.
- Legacy backend FE derivation (`backend/src/crypto/keyDerivation.ts`) hashes UTF-8 text `lower(publisher)||sorted(miner public keys)||taskID||nonceTP` using Keccak-256, then reduces modulo P-256 order. Aggregator `KeyManager.derive_skfe_from_task` implements the same textual construction. This legacy key is not derived from the per-miner `r_i` values in v1 encryption and is not used as the v2 coordinate functional key.
- Keccak-256 and standardized SHA3-256 are distinct hash primitives despite both producing 256-bit digests. Whenever backend and aggregator key derivation or fallbacks are changed, verify they use the same primitive, byte-for-byte canonical input serialization (including field order, normalization, delimiters and encoding), and produce exactly identical functional-key scalars for shared test vectors. Do not assume a fallback implementation is equivalent; verify its primitive and outputs explicitly.
- Terminology: the research manuscript refers to NIFE, while implementation filenames and code may use NDD-FE. Do not claim these are equivalent constructions without a mathematical comparison of the actual algorithms and their security properties.
- Legacy backend `crypto/keyDelivery.ts` does **not** encrypt or transport `skFE`: it hashes lowercase aggregator address concatenated with a padded hex `skFE` using Keccak-256, stores that digest in `KeyDelivery.encryptedKey`, and there is no inverse operation. The legacy aggregator derives `skFE` from backend metadata and has an environment fallback. Neither is v2 key delivery; never describe this DB field as decryptable secure delivery.
- Dense decryption combines weighted ciphertexts, subtracts `pkTP * skFE`, then applies inverse aggregator scalar and BSGS. Compare this mask term against miner `r_i` generation before asserting mathematical correctness; derivation inputs do not establish equality to a weighted mask sum.
- Legacy sparse decryption parses each submitted base mask, subtracts it from each submitted nonzero ciphertext point, combines the resulting `delta*pk_A` points by coordinate with integer weights, and applies inverse aggregator scalar to the combined coordinate. This path does not consume `skFE` or `pkTP`. Legacy sparse and dense paths have materially different mask-removal/security behavior. In legacy sparse data, a coordinate contributed by only one miner may expose that contribution to the designated aggregator after aggregation; do not claim identical FE output privacy. V2 is described in the explicit v2 subsection below.
- Aggregation weights are integer EC exponents, then recovered aggregate values are divided by their sum. The source requires task metadata to provide participants and weights; confirm their origin and semantics for each run. Do not call this sample-count-weighted FedAvg unless verified.
- The encrypted hash is SHA-256 of canonical sparse JSON for storage/integrity comparison; it is not encryption.

### Explicit NIFE v2 path

- The opt-in identifier is `nife_p256_coord_v2`; new tasks still default to `nddfe_sparse_v1`. Do not equate NIFE and NDD-FE terminology or claim the constructions are equivalent.
- Shared implementation primitives and exact canonical encoding are in `nife_protocol_v2/protocol.py`. V2 derives a per-coordinate scalar with P-256 ECDH and HKDF-SHA256 over a domain-separated, length-prefixed/fixed-width task, round, session, miner, key, counter and coordinate context. Miner points are `C_ij = r_ij G + q_ij P_A`; v2 payloads contain no `baseMask`.
- Miner payloads and functional-key payloads use ephemeral P-256 ECDH, HKDF-SHA256 and AES-256-GCM to the aggregator transport key. The backend relays opaque envelopes. The aggregator checks manifests/envelopes and applies the TP-authorized weighted coordinate keys before signed bounded BSGS.
- The authority releases keys only for coordinates with at least two distinct contributors. Other coordinates are output as zero, so exact weighted-mean equality does not hold on suppressed coordinates. Threshold two assumes no collusion; for a collusion bound `t`, retaining at least two unknown contributions requires `k_min >= t + 2`.
- Automated evidence is a synthetic M2/M4 HTTP integration over disposable PostgreSQL with an independent plaintext oracle and a separate local Hardhat escrow-read test. Real training, frontend enrollment, v2 M5/M6 and complete M1-M7 execution are not verified. V2 is an unproven research prototype, not formal privacy or production certification; see `NIFE_PROTOCOL_V2.md` and `NIFE_REDESIGN_IMPLEMENTATION_REPORT.md`.

### BSGS and numeric path

- Aggregator `crypto/bsgs.py` performs signed bounded baby-step giant-step recovery on P-256 points. Configured base range is `[-10,000,000,000, +10,000,000,000]` (quantized bound), searched through configured absolute-bound tiers and expanded according to aggregation weight sum in vector recovery. Recovery raises a `ValueError` if a point is outside the attempted bound; it is not an unrestricted discrete log.
- Integer recovery is dequantized by dividing by 1,000,000. Aggregator then normalizes by total integer weight. Review clipping, sums, coordinate alignment and maximum aggregate bounds together; BSGS validity alone does not prove the recovered vector is the mathematically intended average.

### Commit–reveal and signatures

- Publisher accuracy contract commitment is `keccak256(abi.encodePacked(uint256 accuracy, bytes32 nonce))`; the escrow stores it on M1. M7 checks caller is task publisher and compares reveal to stored commitment.
- Miner client commitment in `fl_client/src/commit/commit.py` is Keccak-256 of 32-byte encoded score, 32-byte nonce, UTF-8 task ID, and 20-byte miner address. Contract `RewardDistribution.revealScore` rebuilds this using `msg.sender` and compares against the score commitment array published in M6. Repeated reveals per `(taskID, address)` are rejected.
- Submission and M5/candidate signatures use P-256 signing/verification paths; inspect the canonical message builders in `fl_client/src/crypto/signature.py`, `backend/src/crypto/feedbackSignature.ts`, and `backend/src/crypto/candidateSignature.ts` before changing bytes or normalization.
- Backend helper `backend/src/crypto/commitReveal.ts` computes a different packed `(uint256, bytes32)` equality and is documented as off-chain sanity-check only. Do not conflate that helper with the miner’s task/address-bound on-chain score commitment.

## 8. Smart Contract Architecture

- `HealChainEscrow.sol`: task/reward/accuracy-commit/deadline and escrow balance. Publisher creates task with ETH; a deadline-qualified refund is allowed before publication, while `PUBLISHED` and `COMPLETED` tasks cannot be refunded; only the configured reward distributor can release funds. Its enum contains states beyond those actively changed by shown functions; do not assume it mirrors Prisma task statuses.
- `BlockPublisher.sol`: one `BlockRecord` per string taskID containing model hash, accuracy, aggregator, participants, score commits, timestamp and reveal deadline; duplicate publication is blocked. The owner administers a separate publisher allowlist; both `publishBlock` overloads require an authorized publisher. Check that every deployment/redeployment script grants the intended backend address. The automated sender/backend nonce-auth mismatch is recorded in Section 17.
- `RewardDistribution.sol`: references escrow and block publisher; publisher accuracy reveal, miner score reveal, duplicate guards, reveal windows, proportional/equal fallback rewards, aggregator cut, and distribution markers. Contract state controls payouts. Inspect constructor share/window values in deployment script and deployed address before reasoning about live behavior.
- `StakeRegistry.sol`: on-chain deposits, eligibility, withdrawal delay and owner/slasher controls; check `slasher`, ownership and deployment wiring before assuming a party can slash.
- `IHealChain.sol` is an interface, not a source of enforcement beyond called implementations. `RewardDistributionLegacyFallback.sol`, `Counter.sol`, multiple Hardhat configs, and deployment scripts are legacy/supporting artifacts; identify the deployed implementation before describing live contract behavior.
- Contract storage is authoritative for escrow and published/reward state. `backend/prisma/schema.prisma` is authoritative only for the application’s database records; it is not chain consensus.

## 9. Database and API Architecture

- Prisma PostgreSQL schema is in `backend/prisma/schema.prisma`. `Task` has `taskID`, publisher/commit/deadline/status, dataset/model links, selected aggregator, min/max miners and current round. `Miner` is unique on `(taskID,address)`. `Gradient.round` is nullable for historical rows and has a composite unique constraint on `(taskID,minerAddress,round)`; PostgreSQL permits multiple NULL legacy rounds. Current-round retrieval must exclude NULL rounds, and the Step 5A migration caveats in Section 17 apply. `Block` is unique per task. `Verification` is unique per task/miner/candidate hash. Reward rows are backend records.
- Main route mounts are `/tasks`, `/miners`, `/aggregator`, `/rewards`, `/verification` in `backend/src/app.ts`. Route comments and API docs are not access-control proof: inspect middleware on each endpoint, especially administrative/status/reset/candidate routes.
- Backend services bridge Prisma, configured EVM providers/contracts and external service URLs. M6 validation in `publisherService.ts` includes signature/metadata checks and post-transaction chain readback; M7 contract enforces commitment/reward rules. Check transaction errors and DB updates for partial failure/retry behavior.
- IPFS-related behavior is in `backend/src/services/ipfsService.ts` and module docs; distinguish pinning/uploading, resolving gateways, and model/dataset references. Do not assume an arbitrary link is immutable or integrity checked without following its content hash validation.

## 10. Experimental Setup

- ChestXRay appears in task defaults and experiment helpers. `experimentation_and_result_Analysis/split_chestxray_iid.py` creates stratified IID partitions; `split_chestxray_non_iid.py` creates label-skew splits with default `dominant_fraction=0.8`; both accept client count and seed (default 42). These scripts do not establish which split was used in a given experiment.
- Miner `dataset/loader.py` expects local `local_data/<dataset>/images/*.npy` and `labels.json`, resizes to 224×224 RGB, shuffles/batches by 16. The lifecycle also loads a task-specified model artifact; on failure it falls back to `SimpleCNN`. `training/model.py` contains SimpleModel, SimpleCNN and a custom ResNet9, not evidence that production training uses canonical ResNet-18.
- Task schema defaults are `minMiners=3`, `maxMiners=5`, `currentRound=1`, target accuracy 0.8; aggregator has defaults for minimum participants/timeouts and maximum rounds. Local epochs default to 1. All can differ by task/environment.
- Experiment scripts/report JSON/plots may contain estimates, synthetic values, or isolated task outcomes. Do not present numbers as measured results unless traced to raw run artifacts with provenance. No source inspection establishes a completed, reproducible ResNet-18/ChestXRay experiment or its accuracy.
- Useful analysis entry points include `experimentation_and_result_Analysis/main_driver.py`, `run_real_analysis.py`, task-result extractors and split utilities. Check input paths and generated-vs-measured boundaries before running or citing.

## 11. Security Model and Known Limitations

The implementation provides some input/schema validation, signature checks, address/task/candidate checks, on-chain stake reads, duplicate reveal protection, and contract-side escrow bounds. These controls do not establish global Byzantine robustness or a formal threat model.

Areas future work must explicitly reassess:

- Dense FE mask/key consistency; dense mode is unsupported by the production aggregation entrypoint. Sparse path’s different mask handling and singleton-coordinate leakage to aggregator.
- FE key ownership/derivation, the one-way hash stored as `encryptedKey`, fallback environment key, private key placement, and any persistence/logging of sensitive scalars.
- Hash domain separation and binding of miner encryption randomness to miner/task/round; counter freshness, replay/round binding, and duplicate submissions.
- BSGS bounds, signed encoding, aggregate weight scaling, and recovery correctness/failure behavior.
- Wallet-auth proof coverage for every caller, especially whether action/resource-bound nonces also need request-body binding; the current Step 5B proof does not bind the entire body.
- Publisher authorization setup in every deployment script; feedback quorum semantics; candidate/submission identity binding. Batch F verified task-scoped sender/backend wallet-auth interoperability in a synthetic local integration; verify each deployed environment separately.
- StakeRegistry owner/slasher setup, deterministic PoS seed predictability/manipulability, withdrawal/slashing authorization.
- Browser hash/commit preparation vs the intended component boundary.
- Model architecture/parameter order agreement, fallback model behavior, metric provenance, evaluation dataset integrity and global model performance.
- DB vs chain divergence, task-level vs round-level state, update/reset authorization, retries/idempotency and external service availability.
- API request size, CORS, rate limiting, unauthenticated routes, IPFS trust, denial-of-service and privacy of model outputs/gradients.

Record concerns as confirmed only when the specific path proves them. A design risk or missing test is not automatically an exploitable defect; do not silently “fix” security-critical code as part of unrelated work.

## 12. Development and Execution Guidelines

Before edits: inspect the relevant implementation and callers, data formats, tests, callers across module boundaries, working tree and deployment/API compatibility. Explain affected files and the smallest viable change. Preserve API, serialization, protocol version, component boundaries, and the frozen FL-client unless the user authorizes a targeted change.

During edits: modify only files needed for the task. Do not change curves, hashes, commitment encodings, signature canonicalization, masks, key derivation, bounds, contract access, or environment semantics without explicit rationale and authorization. Do not weaken authentication/validation to satisfy a test. Never copy real secret values into docs, logs, fixtures, chat, or commits. Do not treat a sample/test private key as safe for deployment.

Cryptographic and other security-critical files may be modified when the user explicitly approves a specific, justified correction. Keep such changes minimal, test the correction and affected behavior, document the rationale and security/protocol impact, and do not silently alter unrelated protocol behavior.

Common module commands (confirm working directory and installed runtime first):

- Backend: `cd backend; npm run dev`, `npm run build`, `npm run prisma:generate`, `npm run prisma:migrate`.
- Frontend: `cd frontend; npm run dev`, `npm run build`, `npm run lint`, `npm test`.
- Contracts: `cd contracts; npm run compile`, `npm test`; deployment scripts can move funds or alter external chain state and require explicit user authorization.
- Aggregator: `cd aggregator; python scripts/start_api_service.py` or `python scripts/start_aggregator.py`; Python dependencies from `aggregator/requirements.txt`.
- TP-client: from the repository root, install `tp_client/requirements.txt`, then use `python -m tp_client.cli`; see `tp_client/README.md` for Windows commands, key handling and local service instructions.
- Miner: `cd fl_client; python scripts/start_service.py`; Python dependencies and local data are environment-specific. Confirm the actual requirements file before installation.

Do not install dependencies, migrate databases, start services, modify environment files, or use network/deployment commands unless required by the task. Root and aggregator package `test` scripts are placeholders that exit with “no test specified.”

## 13. Testing and Verification Standards

Do not report tests as run unless the exact command was executed and result observed. For a substantive approved change, identify focused tests and normal/failure/boundary cases; include replay/authorization cases for protocol changes. Relevant existing tests include `contracts/test/HealChainEscrow.test.ts`, `HealChain.commitReveal.test.ts`, `HealChainIntegration.test.ts`, `HealChain.fullFlow.test.ts`, `Rewarddistribution.test.ts`; aggregator tests under `aggregator/tests/`; and frontend Jest tests. Discover actual scripts in the module manifest before invoking. Existing tests cover only the paths asserted and are not a security audit.

For documentation-only edits, verify file paths/names against source and run `git diff --check`; do not claim application tests were run unless asked and executed.

## 14. Git and Deployment Rules

- Check `git status` before editing and inspect the diff afterward. Preserve all user changes; never reset, clean, checkout over, or overwrite unrelated work.
- Work locally by default. Never commit, push, publish, deploy contracts, change external services, or send messages unless the user explicitly authorizes that action.
- Check contract address/network/ABI and deployment script before any chain-related work. Deployment records may be stale; compare live chain configuration when authorized.
- Avoid secret-bearing diffs and generated artifacts. If a task unexpectedly requires altering anything beyond its authorized scope, stop and report the scope conflict before changing files.

## 15. Important Files and Entry Points

- Root context: `README.md` (useful overview but contains unverified broad completion/setup claims), this file.
- Backend: `backend/src/index.ts`, `app.ts`, `api/*.ts`, `services/*.ts`, `crypto/*.ts`, `contracts/*.ts`, `prisma/schema.prisma`.
- Miner: `fl_client/scripts/start_service.py`, `src/tasks/lifecycle.py`, `src/crypto/nddfe.py`, `src/commit/commit.py`, `src/model_compression/dgc.py`.
- Aggregator: `aggregator/src/api_service.py`, `main.py`, `aggregation/{collector,aggregator,verifier}.py`, `crypto/{ndd_fe,bsgs,ec_utils}.py`, `state/{key_manager,task_state}.py`, `backend_iface/{receiver,sender}.py`.
- Contracts: `contracts/src/{HealChainEscrow,BlockPublisher,RewardDistribution,StakeRegistry}.sol`, `contracts/src/interfaces/IHealChain.sol`, `contracts/test/`, `contracts/scripts/`.
- NIFE v2: `tp_client/{authority.py,cli.py,server.py}`, `nife_protocol_v2/protocol.py`, and `tests/nife_v2/`.
- Frontend: `frontend/src/app/`, `frontend/src/components/forms/`, `frontend/src/lib/{api,web3,contracts}.ts`, `frontend/src/hooks/`.
- Dataset/analysis: `experimentation_and_result_Analysis/split_chestxray_iid.py`, `split_chestxray_non_iid.py`, `dataset_split_utils.py`, `main_driver.py`, `run_real_analysis.py`.

## 16. Unresolved Questions and Unverified Assumptions

- What precise protocol version and deployed contract addresses are authoritative for the environment being changed?
- The supported legacy aggregator path is sparse-only, and the separate opt-in v2 path is also sparse. Legacy dense helpers/tests remain; their intended maintenance disposition is unresolved, and dense correctness is not established.
- What is the intended mathematical FE construction linking miner masks, weights and legacy `skFE` in dense NDD-FE? Current legacy code does not establish that relation.
- Is `KeyDelivery` retained for compatibility only, or is any consumer expecting it to be decryptable?
- Where do aggregator `participants` and integer `weights` originate in a real run, and are weights tied to sample counts or only task metadata?
- Which actual model architecture, parameter order, ChestXRay partition, client count, round count, local epochs, evaluation split and metrics correspond to each reported experiment?
- Which Python requirements file and reproducible environment are intended for `fl_client`? Confirm before proposing setup commands.
- Which lifecycle transitions and reset/candidate routes are intentionally public, and which require stronger authorization or round binding?
- Is model publication actually pinned to IPFS and verified by content hash in each configured deployment?

Until answered by current code, run artifacts, deployment evidence, or the user, mark these as unknown. Do not infer that a report, script, migration, deployment JSON, or test fixture resolves them.

## 17. Remediation Audit Handoff (T1 through Batch F)

This section records findings from the completed review tasks. Batch F updates the M6 and sparse-path status below and supersedes earlier M6-blocked and dense-dispatch statements in Sections 4-9, 11 and 16. Section 18 records the later NIFE v2 implementation and supersedes older v2 blocker descriptions in preserved reports. Source code is still authoritative; use linked reports for test fixture details. Do not treat a source-level fix, synthetic fixture, placeholder command or report as proof of a live end-to-end deployment.

### Evidence and test status

- `batch_F_sparse_only_integration_report.md` is the latest Batch F integration report. It records F1 wallet-signature interoperability and F2 sparse-only enforcement as passing for supported paths, and a synthetic M3–M6 local integration with exact sparse oracle agreement. Its decision is **B — Conditional freeze**: one legacy dense pytest still fails and full model training/evaluation and all M1–M7 orchestration were not run. It is not production-security certification or live deployment evidence.
- `integrated_M6_post_remediation_audit.md` and `batch_E_deployment_and_sparse_workflow_validation_report.md` retain historical findings. Their pre-Batch-F statement that automated M6 was blocked by the receiver signature prefix is superseded by Batch F's executed local integration. Migration-chain, dense correctness, crypto/privacy, and deployment-environment limitations remain separate concerns unless newer evidence resolves them.
- `T2Report.md`, `T3Report.md` and `T4Report.md` preserve sparse correctness, BSGS and dense-consistency evidence respectively. Preserve these reports and their original harnesses. There is no retained standalone T1/T1-B audit report; T4-A establishes equality only for its executed synthetic key-derivation fixture, not arbitrary runtime metadata or fallback configurations.
- Step 6 executed `C:\Python314\python.exe t4_scoring_harness.py` from `fl_client/`: finite `[3,4]` and zero gradients passed; NaN, infinity and an out-of-bound finite gradient were rejected.
- Step 6 executed `C:\Python314\python.exe -m pytest -q tests/test_security_input_validation.py` from `aggregator/`: **19 passed**, including P-256 parser/collector rejection before BSGS and a valid sparse path.
- Step 6's production quantization boundary probe found `int64_min` rejected by `validate_quantized_range`; both `-(2^63-1)` and `2^63-1` were accepted. A float32 clamp-edge value can quantize to int64-min, so retain the lifecycle range check before encryption.
- Step 6 attempted `npx.cmd hardhat run test/SecurityRemediation.regression.ts` from `contracts/`; it failed before assertions because `hre.network.connect()` did not provide the expected `ethers` object (`getSigners` was undefined). `npm.cmd test` exited 0 but ran zero Solidity regression cases. Do not report the contract fixes as successfully regression-tested on this evidence.
- Earlier Step 5B disposable-PostgreSQL verification recorded 6/6 wallet nonce replay tests and 10/10 submission-security tests passing, including the actual submit route. The concurrent Gradient uniqueness test used simulated P2002 behavior; a real concurrent PostgreSQL Gradient insert race was not established. These are historical results, not rerun in Step 6; check the Step 5B artifacts for exact harnesses before relying on them.
- T2's actual sparse fixture recovered `[-4,12,3,0,-1]` equal to its independent oracle; T4-A's sparse fixture recovered `[9,1,-3,-3,0]`. These are synthetic tested fixtures, not universal correctness proofs. T4-A's actual dense path matched its plaintext point oracle at **0/5 coordinates**; do not claim dense correctness.

### Confirmed remediations and residual defects

- **Contracts:** `contracts/src/BlockPublisher.sol` now separates owner administration from publisher authorization; both overloads require the allowlist. `RewardDistribution` rejects repeat accuracy/score reveals, and `HealChainEscrow` rejects refunds after publication while allowing deadline-qualified refunds before publication. Transactional handoff reverts should roll back state by EVM semantics. Post-fix regression assertions exist in `contracts/test/SecurityRemediation.regression.ts`, but the current Hardhat invocation did not reach them. `contracts/scripts/redeploy-m6-m7-keep-escrow.mjs` deploys a new publisher without granting the backend publisher role; do not use it for an authorized deployment without resolving this. Reward score-reveal and dispute-grace windows can be configured independently; unsafe relationships are not rejected by source validation.
- **Step 4 miner/aggregator validation:** finite gradient checks run before normal lifecycle processing/scoring; quantized signed-int64 range uses safe comparisons. `aggregator/src/aggregation/collector.py` validates P-256 point ranges and curve membership before the tested aggregation/BSGS path. The backend point-format parser in `backend/src/services/trainingService.ts` does not itself establish on-curve validity: a malformed point can be persisted, then rejected by collector. With one-submission-per-round uniqueness, this can prevent that miner from replacing the bad row. The low-level sparse decryptor accumulates duplicate indices if called directly; production collection must remain ahead of it and reject duplicates.
- **Sparse path and privacy:** sparse decryption subtracts each miner's plaintext base mask from that miner's coordinate ciphertext, applies integer weights, aligns coordinates, applies the inverse aggregator scalar, and recovers bounded integers. Its tested normalization is recovered integer divided by `10^6` and total integer weight. Payload indices, points and per-miner base masks are visible to the designated aggregator; a synthetic singleton-contributor coordinate was individually recoverable. Do not claim sparse individual-update confidentiality from the aggregator or equivalence to dense FE privacy.
- **Dense FE and key derivation:** backend and aggregator produced the same `skFE` in the recorded synthetic T4-A fixture. This does not establish a correct dense masking cancellation equation; the tested dense outputs failed point equality. Keccak-256 differs from SHA3-256; verify exact primitive, canonical bytes and scalar equality for any change, and do not assume fallback equivalence. `aggregator/src/state/key_manager.py` has a source-confirmed `skFE` plaintext log and `FE_FUNCTION_KEY` fallback that is not compared with successful metadata derivation; never print secrets, and treat fallback mode as distinct from verified metadata derivation. The manuscript's NIFE term is not proven equivalent to code's NDD-FE terminology.
- **BSGS:** recovery is signed and bounded, but `_validate_aggregation_weights` has no numeric upper bound. With `B=10^10 * sum(weights)` and P-256 order `N`, unambiguous signed recovery requires `2B < N`. BSGS context tables are retained per distinct bound without eviction; worker processes have independent caches. Do not imply arbitrary weights or unbounded task counts are safe.
- **Backend identity, rounds and wallet auth:** authenticated wallet/submitted miner addresses are normalized and compared; the existing P-256 miner signature format remains in use; new submissions use task current round; stale rounds are rejected; database uniqueness is `(taskID,minerAddress,round)`; NULL legacy rows are excluded from current-round retrieval. Step 5A intentionally preserves historical round as NULL. Wallet nonces are random, expiring, single-use and bound to normalized address/action/resource; Step 5B manual trigger and final aggregator submission use separate proofs. The proof does not bind all request-body fields, so do not describe it as a full-body request signature. Production endpoint-by-endpoint nonce compatibility must be checked.
- **M6 wallet-auth interoperability:** Batch F added the missing `0x` prefix in `BackendReceiver._wallet_auth_headers()`. The shared helper covers authenticated submission-list and per-ciphertext retrieval. Cross-language HTTP probes accepted the prefixed Python EIP-191 signature and rejected the unprefixed, invalid, wrong-wallet, wrong-resource, and replayed proofs. The actual `BackendSender.publish_payload()` also completed the synthetic task-scoped publication request through the backend to a disposable local Hardhat deployment. This evidence is synthetic/local; check the target deployment's backend publisher allowlist, signer identity, contract wiring, and service configuration independently.
- **Sparse-only enforcement:** Batch F changed collector normalization and the public `secure_aggregate()` entrypoint to reject missing, dense, unknown, mixed, or malformed payload formats. The supported CLI/API task path runs through this collector and sparse-only dispatcher. `_secure_aggregate_dense()` and direct dense crypto calls remain private/legacy or test-only; the full aggregator suite reports 73 passed and one known failure in `scripts/test_crypto.py::test_ndd_fe_pipeline` (`Invalid ciphertext format`) before BSGS. Do not remove or suppress that test to claim a green suite; decide its maintenance separately. Earlier T4-A evidence that dense plaintext equivalence failed at 0/5 coordinates remains in force.
- **Batch F integrated evidence:** focused aggregator tests passed 35/35; backend TypeScript no-emit and 46/46 backend tests passed on a disposable PostgreSQL database; contract compilation, 19 scenarios/44 assertions, and 12 deployment/reward tests passed. The synthetic sparse integration recovered raw `[0,100,100,0]` exactly and matched the normalized oracle with maximum absolute error `0.0`; it completed candidate, M5 feedback, and local M6 publication. It did not run real local training/model evaluation or the entire M1–M7 lifecycle. See the Batch F report for exact commands, setup, and limitations.
- **Database migrations:** `20261213120000_submission_round_identity/migration.sql` can null all non-null rounds if the column exists but the unique index does not, including potentially valid rounds in a partial state. Inspect schema/data and Prisma migration history before recovery; never assign historical round values or mark a failed migration applied without verified recovery instructions. `20261214120000_wallet_auth_nonce/migration.sql` lacks explicit transaction/idempotent guards, so partial application may make retry fail. The fresh-install chain remains broken: `20250113120000_add_min_max_miners` alters `Task` before later `20251222074604_add_enums` creates it. No production DB access or migration execution is authorized by this handoff.
- **State and experiment claims:** backend Prisma task status and contract state are separate; on-chain publication followed by DB update is not one atomic transaction. A retry may repair some divergence, but no live end-to-end run was established. Model architecture/order, real weights, deployment wiring, dataset split/provenance and reported accuracy require run-specific evidence.

### Required next work and manuscript guardrails

Before claiming a complete workflow or freezing implementation, resolve the remaining fresh-install and partial-state migration recovery issues in disposable databases, validate publisher-role setup in each target deployment, and run an integrated workflow that includes real model training/evaluation if those claims are needed. Batch F locally verified the supported sparse M3–M6 path; it did not verify a live deployment. Separately decide approved remediations for backend off-curve ingress validation, plaintext `skFE` logging/fallback handling, weight bounds/cache growth, and unsafe reveal-window configurations. Do not change those areas without task-specific authorization.

Manuscripts must not claim dense aggregation correctness, sparse confidentiality against the designated aggregator, NIFE/NDD-FE equivalence, unconditional BSGS/weight safety, or reproducible end-to-end ChestXRay accuracy based on these audits. Report synthetic fixture results as such and distinguish source inspection, executed tests, historical test evidence, live runtime verification and inference.

## 18. NIFE v2 implementation status (2026-12-17)

The `nife_p256_coord_v2` research prototype is implemented across shared protocol primitives, TP-client authority, FL-client encryption, backend session/submission relay, and aggregator decryption. It is an explicit opt-in branch; `Task.protocolVersion` defaults to `nddfe_sparse_v1`. Existing tasks and the frontend's current task-creation flow remain legacy. Do not describe all production tasks as using v2.

The implemented v2 path uses publisher-controlled P-256 key enrollment, EIP-191 identity verification, P-256 proof of possession, on-chain escrow/task checks, signed task/round/session descriptors, per-coordinate masks, encrypted miner envelopes, signed miner manifests, accepted-set authorization, one-use weighted coordinate-key release, aggregator transport-key decryption, weighted EC accumulation, and bounded signed BSGS. The exact serialization, equations, routes, and source entry points are documented in `NIFE_PROTOCOL_V2.md`.

Evidence boundary:

- `python -m pytest tests/nife_v2 -q -s` passed **11 tests** against an explicitly disposable local PostgreSQL database. It exercised actual TP HTTP, Express/Prisma HTTP routes, actual FL-client v2 encryption, Python EIP-191 auth, aggregator receiver/aggregation, weighted BSGS, and a separate local Hardhat escrow binding test. The synthetic raw oracle `[60, 260, 25, -30]` matched and normalized maximum absolute error was `0.0`.
- This is M2/M4 synthetic integration, not a full M1-M7 run. The main integration seeds synthetic task/roster state and uses an injected chain-verifier fixture; a separate test starts a disposable Hardhat network and exercises the actual escrow read path.
- Local training/model evaluation, frontend enrollment, v2 candidate/M5/M6, and complete workflow compatibility are not verified. In the tested environment TensorFlow and local dataset files were unavailable.
- The full aggregator suite has **73 passed, 1 failed, 4 warnings**; its existing legacy dense test `scripts/test_crypto.py::test_ndd_fe_pipeline` still fails with `ValueError: Invalid ciphertext format`. Dense aggregation remains unsupported and its prior plaintext-equivalence test failed 0/5 coordinates.
- The v2 test environment used a disposable PostgreSQL 18 cluster bound to loopback and a disposable local Hardhat node. No production DB, secret, RPC, deployment, or live transaction was used.

Operational and security limits:

- Publisher enrollment/session/final-manifest approval remains CLI/operator-mediated; the UI does not create v2 task/session documents. Task/roster construction and successful full training-to-M7 lifecycle are not end-to-end automated.
- The publisher authorizes the participant roster; current contracts do not independently commit the full roster. Publisher-aggregator collusion can recover individual updates. Sparse indices, identities, weights and contributor counts leak. Threshold two assumes non-collusion and suppresses below-threshold coordinates to zero, changing the exact weighted mean.
- The aggregator's NIFE scalar is coupled to its registered P-256 candidate-signing identity for current downstream compatibility. TP state is a local SQLite one-use store; backup, rollback, multi-instance, and disaster-recovery guarantees are operationally unresolved. TP HTTP defaults to loopback and provides no TLS.
- The migration was applied and schema-compared only on a new disposable database. Existing-database rollout/recovery and the legacy migration chain remain separate known issues. Prisma client generation encountered a Windows `EPERM` engine-file lock; do not claim a successful fresh generation from this run.
- This prototype has no formal security proof and does not establish differential privacy, Byzantine robustness, honest-gradient correctness, score integrity, general collusion resistance, or production readiness.

Use `NIFE_PROTOCOL_V2.md` and `NIFE_REDESIGN_IMPLEMENTATION_REPORT.md` as the current v2 implementation/evidence sources. Earlier blocker text in historical audit reports remains historical; preserve those files unchanged.

## 19. Incentive v2 update (2026-12-18)

`Task.incentiveVersion` is additive and defaults to `1`. Incentive version `2` is opt-in and only valid with `nife_p256_coord_v2`; the task form now exposes both explicit selectors. Existing tasks and historical commitments remain version 1. V2 tasks require the updated contracts, a matching session descriptor, publisher approval of the final accepted manifest, and at most 64 accepted participants. The frontend does not replace the operator-mediated publisher enrollment or approval workflow.

The FL-client retains the existing quantized-gradient L2 norm and `10^6` score precision. For incentive v2, it computes the canonical sparse-ciphertext `payloadHash` as SHA-256 of canonical JSON before deriving `scoreCommit`; the transport envelope must carry the same payload hash. A separate hash covers the complete envelope. The typed Keccak-256 commitment binds version, chain ID, RewardDistribution address, task, round, session, miner, accepted payload hash, encoded score, and nonce. Python, TypeScript, and Solidity share the vector in `INCENTIVE_MECHANISM_V2.md`. Do not substitute SHA3-256 for Keccak-256 or alter field order/ABI types.

During M6, `publisherService.ts` validates the TP publisher approval and exact stored accepted submissions before calling `BlockPublisher.publishBlockV2`. The contract records accepted miners, commitments, payload hashes, round, session, manifest hash, and accepted-set root. Backend approval validation plus its authorized publisher identity remains a trust boundary; the contract does not verify the TP signature itself.

For M7, only successful on-chain v2 reveals enter the median. Unrevealed miners receive effective score zero. Even medians use floor(mean of middle pair); capped scores are `min(rawScore, median)` for revealed miners. `RewardDistribution.finalizeRewardScores` freezes settlement after both windows close. Each miner receives floor-proportional share of the miner pool and integer-division residue goes to the aggregator. If the effective total is zero (including no valid reveals), the full escrow is refunded to the publisher. V1 distribution behavior remains a separate branch. See `INCENTIVE_MECHANISM_V2.md` for equations and exact commitment encoding.

Executed local evidence dated 2026-12-18:

- `contracts/scripts/incentive-v2-regression.ts` deployed the actual compiled contracts on an in-process Hardhat chain and passed 60 assertions. It records the five-miner single-inflator result, heterogeneous scores `[20,40,60,80,1000]`, one/two revealer cases, zero-denominator refund, max uint128 score, accepted-set substitution/replay rejections, invalid-reveal exclusion at finalization, and 64-participant settlement/gas. Output is `experimentation_and_result_Analysis/experimentation_results/incentive_v2_contract_regression.json`.
- `C:\Python314\python.exe -m pytest tests\\nife_v2 -q`: 27 passed, 1 environment-gated skip after the payload-digest integration correction. The gated actual HTTP/PostgreSQL/three-FL-client integration was not run in this environment.
- Python incentive commitment tests: 17 passed. TypeScript commitment vector/mutation script passed. Backend `tsc --noEmit` passed. Both Prisma schemas validated; a named disposable local database had the additive migration applied, a second deploy reported no pending migrations, and schema diff was empty.
- Full aggregator suite: 68 passed. `scripts/test_crypto.py::test_ndd_fe_pipeline` still fails with `ValueError: Invalid ciphertext format`; this is the known unsupported legacy dense path. Do not call dense aggregation correct.
- Frontend TypeScript/lint checks remain blocked by existing project diagnostics. Prisma client generation still fails on Windows `EPERM` renaming the query-engine DLL; do not terminate unrelated processes. The available Python 3.14 runtime has no TensorFlow/h5py, and C: reported zero free bytes, so do not install dependencies, create another database cluster, or build large artifacts until space is available.

These results do not establish an actual trained v2 M1-M7 run. The commitment binds a score value to an accepted ciphertext digest but does not prove the score is the true update norm. A 3-of-5 inflated-score collusion moved the median and captured 99.33% of the miner pool in the local fixture; median capping is not general collusion resistance. It does not prevent a valid malicious update from affecting the global model. No formal privacy proof, Byzantine robustness, score truthfulness, or production readiness is established. Current status is **PARTIALLY IMPLEMENTED**; see `INCENTIVE_REDESIGN_IMPLEMENTATION_REPORT.md`.

## 20. Adversarial evaluation update (2026-12-18)

The adversarial harness and results are in `ADVERSARIAL_EVALUATION_PROTOCOL.md`, `ADVERSARIAL_EVALUATION_REPORT.md`, and `experimentation_and_result_Analysis/adversarial_evaluation/`. This section supersedes earlier environment-only statements for the bounded tests below; it does not supersede historical audit reports.

- The supplied ChestXRay directory was audited without copying images. It contains 5,216 training, 624 test, and 16 validation images; the five supplied IID/non-IID partition manifests use seed 42 and each has complete, unique path coverage of the 5,216 training paths. Path overlap with `test/` and `val/` is zero. This was path-level validation, not content-hash deduplication.
- A temporary Python 3.11 environment outside the repository installed TensorFlow 2.22.0 and reused the existing root `.venv` packages through a temporary `.pth` file. No project dependency manifest or application environment was changed. The checked-in `task_iid_5c_clean_0_initial.h5` is a 25,783,873-parameter Sequential CNN with 224x224x3 input; it is not ResNet-18.
- A bounded real-image smoke trained one epoch on two sampled images per client for IID/non-IID 3- and 5-client partitions using the actual FL-client checkpoint loader, `local_train`, pseudo-gradient extraction, DGC (`threshold=0.9`), quantization (`10^6`), range validation, and L2 scoring. With seed 42 and per-client TensorFlow/PyTorch seeds, singleton-coordinate suppression ratios were 54.93%, 46.79%, 64.70%, and 57.90%, respectively. Suppression distortion was 36.61%, 31.00%, 72.54%, and 40.47%. These tiny batches are smoke measurements, not representative ChestXRay performance, convergence, or full-model NIFE recovery. Two clients in the IID-5 and non-IID-5 smoke runs produced empty quantized sparse updates; the production v2 lifecycle rejects empty updates explicitly.
- The smoke also reconstructed plaintext B0/B1/B2 checkpoints and evaluated a fixed, stratified 32-image test subset. All baseline models predicted NORMAL for all 32; the updated models predicted PNEUMONIA for all 32 (accuracy 0.50 in each case). The JPEG adapter's intensity/resize behavior cannot be established as equivalent to the missing preprocessed `.npy` pipeline, so these trivial subset scores are retained as diagnostics only and must not be reported as model performance or evidence of convergence.
- A dedicated harness ran actual FL-client `encrypt_v2_submission`, TP-authority enrollment/session/finalization, aggregator `aggregate_v2_session`, and signed BSGS for an honest fixture, scale factors 2/5/10/50/100, sign flip, norm-matched random replacement, and false-score-only input. All 9 recovered vectors exactly matched their independent weighted-integer oracle. The 7 update-manipulation cases were accepted and changed the aggregate as expected; this is miner-controlled input behavior, not a signature bypass or a model-accuracy result. False-score-only changed no aggregate coordinates.
- The actual compiled incentive contracts passed 90 assertions on an in-process Hardhat chain. Single-miner score inflation through 100x remained at 0.18 ETH (18% of the 1 ETH pool) in the tested fixture. Two of five inflated colluders received 40% of the miner pool; three of five controlled the valid-reveal median and received 99.33% of the miner pool. Selective-reveal settlement cases conserved the pool and showed that non-revealers receive zero; if no valid reveal exists, the tested pool was refunded to the publisher.
- Current checks: NIFE v2 pytest suite 27 passed/1 environment-gated skip; incentive commitment pytest 17 passed; FL-client validation 12 passed; backend TypeScript `tsc --noEmit` passed; aggregator suite 74 passed/1 known legacy dense failure/4 warnings. The dense failure remains `scripts/test_crypto.py::test_ndd_fe_pipeline` with `ValueError: Invalid ciphertext format`; do not describe dense aggregation as correct.
- No disposable PostgreSQL was established for this evaluation; the database-gated HTTP integration was skipped. The already-listening backend was not used by the experiments. No DB query, migration, Ganache transaction, external RPC call, or deployment was performed. Full model-dimension NIFE/BSGS, interpretable global ChestXRay accuracy under attacks, frontend enrollment, v2 M5-M7, and complete M1-M7 remain unverified. The evaluation status is **PARTIALLY COMPLETE** and does not establish Byzantine robustness, score truthfulness, formal privacy, or production readiness.

The raw dataset audit, protocol attacks, training smoke, and incentive contract output are stored as JSON under `experimentation_and_result_Analysis/adversarial_evaluation/results/`. Figures under its `figures/` subdirectory contain only executed settlement or bounded training-smoke measurements; no learning-accuracy curves were generated because no full-model v2 aggregate was reconstructed. See `ADVERSARIAL_EVALUATION_REPORT.md` for exact commands, classifications, and limitations.

## 21. FL learning-pipeline audit update (2026-12-18)

`FL_LEARNING_PIPELINE_AUDIT.md`, `FL_BASELINE_VALIDATION_REPORT.md`, and `experimentation_and_result_Analysis/fl_baseline_validation/` record the audit using the user-supplied `global_model_initial.h5` and ChestXRay directory. This update supersedes the older path-only partition statement in Section 20 where content-hash findings differ. It does not establish ResNet-18 learning performance or a full FL baseline.

- The supplied checkpoint at `C:\\Users\\Lenovo\\Downloads\\global_model_initial.h5` is a Keras-loadable 103,174,688-byte Sequential CNN, SHA-256 `405bb20d574b347ec06ca6905a35ba5e45f641e8f917e6dc2da16735657d4906`, 25,783,873 trainable parameters, 224x224x3 input, and one sigmoid output. It has three Conv2D/MaxPooling stages followed by Flatten/Dense/Dropout/Dense; it has no residual `Add` blocks or BatchNormalization. It is **not ResNet-18**. No inspected checkpoint was verified as ResNet-18. Do not describe this checkpoint or the synthetic residual-CNN fixture as ResNet-18, and do not claim pretrained provenance.
- The selected checkpoint contains no embedded preprocessing layer. The production image path resizes to 224x224 RGB and retains float pixels in `[0,255]`; the checkpoint's intended external normalization is unknown. A validation-only diagnostic on 16 images tested raw `[0,255]`, `[0,1]`, and `[-1,1]`; all three produced 0.5 accuracy and predicted NORMAL for all 16. No preprocessing option was selected from this small set. The test split was not used for this diagnostic.
- The supplied source splits contain 5,216 train images (1,341 NORMAL/3,875 PNEUMONIA), 624 test (234/390), and 16 validation (8/8). Pillow decoded all scanned images. Content SHA-256 found 5,190 unique train contents (24 duplicate groups, 26 extra copies), 618 unique test contents (6 extra copies), and 16 unique validation contents, with no content overlap between source train, validation and test. Existing IID/non-IID manifests cover all source train paths but have 11–23 duplicate-content excess images across clients depending on partition. Separate seed-42, content-deduplicated manifests for IID-3, IID-5, non-IID-3 and non-IID-5 were generated under `experimentation_and_result_Analysis/fl_baseline_validation/results/deduplicated_manifests/`; source images and original partitions were not changed. The production loader does not consume these JSON manifests directly.
- `fl_client/src/dataset/loader.py` now supports an explicit `FL_LOCAL_DATASET_PATH` pointing to a `NORMAL/` and `PNEUMONIA/` class-folder partition. It maps the classes to 0/1, decodes grayscale images, converts to RGB, resizes to 224x224, and keeps raw float pixels in `[0,255]`. A real IID client partition produced a finite batch with shape `(16,224,224,3)`. Existing `.npy`/`labels.json` loading remains. This loader smoke is not a model-training or accuracy result.
- `healchain_learning/model_layout.py` defines an ordered model-weight layout and SHA-256 digest, trainable-only update vector, separate named non-trainable state, strict H5 metadata parsing, and assignment checks. `fl_client/src/training/model.py`, both model loaders, the aggregator vector/artifact paths, and lifecycle now use that policy. The update convention remains `g_i=W_t-W_i_local`; aggregation subtracts the normalized weighted delta. A failed task-model load now raises instead of substituting `SimpleCNN`. Aggregator vector writes are cast to each source variable's dtype to keep a float32 H5 global model consistent across artifact reloads. These changes do not alter NIFE or incentive constructions.
- A two-process synthetic numerical harness exercised actual FL-client training/update extraction and aggregator H5 load, update application and artifact round-trip. Its 275-parameter residual CNN + BatchNormalization fixture passed two rounds with weights 1 and 3: max absolute direct-weight oracle error `5.960464477539063e-08` in each round; relative L2 error `2.8449154949136656e-08` and `2.495695591038357e-08`; round-trip weight and prediction error `0.0`; zero-update error `0.0`; mismatched layout rejected. The supplied 25.8M-parameter checkpoint's FL and aggregator layout digest matched, but it was not trained in this harness.
- Both FL-client and aggregator now reject flat JSON model artifacts missing `parameter_layout`; old layout-less artifacts require reserialization against the matching H5 checkpoint. A rerun of the synthetic harness verified missing-layout rejection in both processes.
- Learning gate status: checkpoint architecture **FAILED** for the required ResNet-18; dataset integrity **PARTIALLY VERIFIED**; preprocessing and label behavior **PARTIALLY VERIFIED**; synthetic update extraction/layout/reconstruction/round-trip **VERIFIED for the test fixture**; centralized, IID and non-IID learning on the supplied primary checkpoint **NOT EXECUTED**; compression diagnostics **NOT EXECUTED**. Do not report accuracy, convergence, or full ChestXRay FL performance from this work.
- The full aggregator test suite passed 74 tests and failed one known legacy dense-path test, `scripts/test_crypto.py::test_ndd_fe_pipeline` (`ValueError: Invalid ciphertext format`), with 4 existing warnings. Dense aggregation remains unsupported. See `FL_BASELINE_VALIDATION_REPORT.md` for exact commands and results.
- The NIFE v2 pytest suite was rerun with a writable `--basetemp`: final rerun **27 passed, 1 skipped** because `NIFE_V2_INTEGRATION_DATABASE_URL` was not set. An immediately preceding run had 26 passed, 1 skipped, and one local Hardhat escrow-test failure; its child-process error was suppressed by the existing test, so the transient local-chain failure remains unexplained. The actual disposable PostgreSQL HTTP integration was not run.
