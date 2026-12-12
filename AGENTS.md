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
- Contracts: Solidity `^0.8.19`, OpenZeppelin 5 contracts, Hardhat 3, ethers 6.

There are multiple independent package manifests. The root `package.json` and `aggregator/package.json` have placeholder test scripts; use the module-specific scripts rather than assuming root `npm test` is meaningful. The Python directories have separate requirements. Do not assume all README prerequisites or example commands match current code.

## 4. System Architecture

- The frontend is a presentation and interaction layer. It calls backend routes and uses browser wallets for user-authorized EVM transactions. It must not host local training, gradient aggregation, or NDD-FE encryption/decryption. Current `PublishTaskForm.tsx`, `AccuracyRevealForm.tsx`, and `ScoreRevealForm.tsx` also compute Keccak commitments in the browser; this is a concrete discrepancy with a strict “no frontend cryptographic operations” constraint. Do not expand that boundary silently; clarify whether these transaction-preparation hashes are an accepted UI exception before changing them.
- The backend coordinates task/miner records, relays submissions and feedback, starts/communicates with services, verifies some signatures/candidate metadata, and submits EVM transactions through configured contract adapters. It is not the secure aggregation engine.
- `fl_client/` trains and encrypts locally, then sends serialized submissions to backend routes. Its private key and local reveal state belong to the miner runtime.
- `aggregator/` performs off-chain collection, cryptographic aggregation, bounded discrete-log recovery, update/evaluation, candidate signing, M5 feedback collection, and asks the backend to publish. It is invoked over HTTP (`aggregator/src/api_service.py`) or CLI (`aggregator/src/main.py`); it is not an on-chain contract and does not directly transact with contracts in its main workflow.
- Contracts hold authoritative escrow, publication metadata, stake, and reward/reveal state where those contracts are deployed and configured. Backend task statuses and Prisma records are separate mirrors/coordination state, not substitutes for chain reads.

## 5. End-to-End Workflow

This is the code path map, not a guarantee that every transition is complete in all deployments:

1. **M1 task publishing:** UI submits a task transaction to `HealChainEscrow.publishTask`; backend `POST /tasks/create` requires signed request fields and an escrow transaction hash and creates a Prisma `Task` after service checks. Contract state includes the publisher, reward, accuracy commitment, deadline, and escrow balance. Inspect `frontend/src/components/forms/PublishTaskForm.tsx`, `backend/src/api/taskRoutes.ts`, `backend/src/services/taskService.ts`, and `contracts/src/HealChainEscrow.sol`.
2. **M2 miner registration/selection:** `POST /miners/register` authenticates the wallet and calls `minerSelectionService.registerMiner`, which verifies proof and stores miner metadata. Finalization filters proof-verified miners, reads on-chain stake eligibility, and deterministically selects an aggregator in `backend/src/crypto/posSelection.ts`. The selected address is stored in `Task.aggregatorAddress`. The derivation and purported key-delivery path run here; see Section 7.
3. **M3 local work/submission:** `fl_client/scripts/start_service.py` starts the miner Flask service; `/api/train` invokes the task lifecycle. `fl_client/src/tasks/lifecycle.py` loads a task model and local dataset, trains (`trainer.py`), computes a weight-difference gradient, applies DGC, quantizes, computes an L2 score/commit, encrypts a sparse payload and signs canonical submission data. It submits through `/aggregator/submit-update`. Raw training data is not supposed to be uploaded by this path, but payload/signature enforcement must still be checked at each boundary.
4. **M4 aggregation:** backend stores gradient submissions; aggregator receiver polls them. `aggregator/src/aggregation/collector.py` normalizes/validates, verifies signatures and filters duplicate identities. `aggregator/src/aggregation/aggregator.py` routes dense vs sparse, decrypts and recovers bounded integers, dequantizes and normalizes. `aggregator/src/main.py` applies the update, loads/evaluates a model, constructs and signs a candidate, then broadcasts it to backend. The miner lifecycle currently constructs sparse submissions.
5. **M5 feedback:** aggregator collects feedback for a candidate hash; backend verification routes/services validate signatures and persist one vote per `(taskID, minerAddress, candidateHash)` per Prisma uniqueness. Aggregator majority and backend M6 gating both matter. Backend majority uses `ceil(participantCount * 0.5)` valid votes; do not assume the same definition as a strict Byzantine quorum.
6. **M6 publication:** backend `publisherService.publishOnChain` verifies the candidate signature and metadata, checks stored feedback, maps participant public keys to addresses as needed, calls `BlockPublisher.publishBlock`, checks receipt and reads metadata back. The contract itself has no publisher/aggregator authorization on `publishBlock`; backend-side checks are not equivalent to contract-side checks.
7. **M7 reveal/reward:** `RewardDistribution.revealAccuracy` verifies the publisher’s commitment against `HealChainEscrow`; `revealScore` verifies a participant’s commitment against the score commitment array in `BlockPublisher`, prevents repeat reveal per address, and tracks total score. `distribute` pays revealed positive-score participants proportionally (or equal fallback when no positive score is revealed), applies the configured aggregator share, sends residue to aggregator, and marks distribution. These contract transitions are authoritative on chain; backend reward rows are records/coordination.

The repo uses task-level tables and contract mappings. A Prisma task has `currentRound`, while `Block` is unique per task and `BlockPublisher.publishedBlocks` is keyed by taskID; iterative rounds and the M6 single-publication guard therefore need careful review before changing round semantics.

## 6. Component Responsibilities

### Backend

- Entrypoints and middleware: `backend/src/index.ts`, `backend/src/app.ts`, `backend/src/config/env.ts`, `backend/src/middleware/auth.ts`, `backend/src/middleware/validation.ts`.
- Routes: `backend/src/api/taskRoutes.ts`, `minerRoutes.ts`, `aggregatorRoutes.ts`, `verificationRoutes.ts`, `rewardRoutes.ts`.
- Main services: `taskService.ts`, `minerSelectionService.ts`, `trainingOrchestrationService.ts`, `aggregatorOrchestrationService.ts`, `aggregationService.ts`, `verificationService.ts`, `publisherService.ts`, `rewardService.ts`, `ipfsService.ts`.
- EVM adapters: `backend/src/contracts/{escrow,blockPublisher,rewardDistribution,stakeRegistry}.ts`.
- Persistence: `backend/prisma/schema.prisma` and migrations. Models include `Task`, `Miner`, `Gradient`, `Block`, `KeyDelivery`, `Verification`, and `Reward`.
- Express JSON body limit is configured at 1024 MB in `app.ts`; review this as an operational/resource boundary when touching APIs.
- `requireWalletAuth` checks an EIP-191 personal signature against the supplied address. The middleware does not itself enforce a server-issued nonce, timestamp freshness, or that the signed message binds the requested action/body. Do not treat it as replay-safe authorization without tracing route-specific checks.

### FL-client / Miner

- Task lifecycle and payload: `fl_client/src/tasks/lifecycle.py`; service routes: `fl_client/scripts/start_service.py`; transport helpers: `fl_client/src/transport/backend.py`.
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
- `TaskState` is in memory; aggregator environment synchronization can persist task public-key metadata into `aggregator/.env` (`utils/env_sync.py`). Review this side effect and avoid changing/printing private values.
- API service launches daemon threads and sets process-wide environment variables `TASK_ID` and `AGGREGATOR_ADDRESS` in the worker. Concurrent task requests need review for cross-task environment races.

### Frontend

- App Router pages live under `frontend/src/app/`; wallets/providers under `components/WalletConnect.tsx`, `app/providers.tsx`, `lib/web3.ts`; API client in `lib/api.ts`; hooks under `src/hooks/`.
- UI pages/forms cover tasks, mining, aggregator display, verification, reveals, rewards and staking. Contract ABIs/addresses and chain setup are in `lib/contracts.ts` and `lib/web3.ts`.
- Browser wallet signing and explicit user transactions are expected. Never move miner training, gradient processing, FE, or aggregation into React/browser code.

## 7. Cryptographic Design and Key Management

Treat the crypto code as protocol-critical and frozen unless explicitly authorized. Do not silently alter curves, hashes, field order, point encodings, counter widths, commitment formats, signatures, or versions.

### NDD-FE / miner and aggregator behavior

- Both sides use secp256r1 / NIST P-256 (`fl_client/src/crypto/nddfe.py`, `aggregator/src/config/curve.py`) and affine EC point encodings formatted as `x_hex,y_hex`; sparse JSON wraps these in `format`, `protocolVersion` (`nddfe_sparse_v1`), `ctr`, `totalSize`, `nonzeroIndices`, `values`, and `baseMask`.
- Miner `encrypt_update` computes shared point `s_i * pk_TP`, hashes its `x||y` bytes concatenated with an 8-byte big-endian counter and UTF-8 task ID using SHA-256, reduces modulo curve order to get `r_i`, sets `baseMask = r_i*G`, and encrypts each value as `U_i[j] = baseMask + delta'_i[j]*pk_A`. There is no explicit domain separator; task ID/counter are the explicit hash context. Miner private scalar comes from `MINER_PRIVATE_KEY`; code contains a `sk_miner = 1` fallback, but the main lifecycle later requires the configured private key for submission signature.
- Backend FE derivation (`backend/src/crypto/keyDerivation.ts`) hashes UTF-8 text `lower(publisher)||sorted(miner public keys)||taskID||nonceTP` using Keccak-256, then reduces modulo P-256 order. Aggregator `KeyManager.derive_skfe_from_task` implements the same textual construction. The key is not derived from the per-miner `r_i` values in the encryption code.
- Keccak-256 and standardized SHA3-256 are distinct hash primitives despite both producing 256-bit digests. Whenever backend and aggregator key derivation or fallbacks are changed, verify they use the same primitive, byte-for-byte canonical input serialization (including field order, normalization, delimiters and encoding), and produce exactly identical functional-key scalars for shared test vectors. Do not assume a fallback implementation is equivalent; verify its primitive and outputs explicitly.
- Terminology: the research manuscript refers to NIFE, while implementation filenames and code may use NDD-FE. Do not claim these are equivalent constructions without a mathematical comparison of the actual algorithms and their security properties.
- Backend `crypto/keyDelivery.ts` does **not** encrypt or transport `skFE`: it hashes lowercase aggregator address concatenated with a padded hex `skFE` using Keccak-256, stores that digest in `KeyDelivery.encryptedKey`, and there is no inverse operation. Aggregator derives `skFE` from backend metadata and has an environment fallback. Never describe this DB field as decryptable secure delivery.
- Dense decryption combines weighted ciphertexts, subtracts `pkTP * skFE`, then applies inverse aggregator scalar and BSGS. Compare this mask term against miner `r_i` generation before asserting mathematical correctness; derivation inputs do not establish equality to a weighted mask sum.
- Sparse decryption (the current miner lifecycle path) parses each submitted base mask, subtracts it from each submitted nonzero ciphertext point, combines the resulting `delta*pk_A` points by coordinate with integer weights, and applies inverse aggregator scalar to the combined coordinate. This path does not consume `skFE` or `pkTP`. Sparse and dense paths therefore have materially different mask-removal/security behavior. In sparse data, a coordinate contributed by only one miner may expose that contribution to the designated aggregator after aggregation; do not claim identical FE output privacy.
- Aggregation weights are integer EC exponents, then recovered aggregate values are divided by their sum. The source requires task metadata to provide participants and weights; confirm their origin and semantics for each run. Do not call this sample-count-weighted FedAvg unless verified.
- The encrypted hash is SHA-256 of canonical sparse JSON for storage/integrity comparison; it is not encryption.

### BSGS and numeric path

- Aggregator `crypto/bsgs.py` performs signed bounded baby-step giant-step recovery on P-256 points. Configured base range is `[-10,000,000,000, +10,000,000,000]` (quantized bound), searched through configured absolute-bound tiers and expanded according to aggregation weight sum in vector recovery. Recovery raises a `ValueError` if a point is outside the attempted bound; it is not an unrestricted discrete log.
- Integer recovery is dequantized by dividing by 1,000,000. Aggregator then normalizes by total integer weight. Review clipping, sums, coordinate alignment and maximum aggregate bounds together; BSGS validity alone does not prove the recovered vector is the mathematically intended average.

### Commit–reveal and signatures

- Publisher accuracy contract commitment is `keccak256(abi.encodePacked(uint256 accuracy, bytes32 nonce))`; the escrow stores it on M1. M7 checks caller is task publisher and compares reveal to stored commitment.
- Miner client commitment in `fl_client/src/commit/commit.py` is Keccak-256 of 32-byte encoded score, 32-byte nonce, UTF-8 task ID, and 20-byte miner address. Contract `RewardDistribution.revealScore` rebuilds this using `msg.sender` and compares against the score commitment array published in M6. Repeated reveals per `(taskID, address)` are rejected.
- Submission and M5/candidate signatures use P-256 signing/verification paths; inspect the canonical message builders in `fl_client/src/crypto/signature.py`, `backend/src/crypto/feedbackSignature.ts`, and `backend/src/crypto/candidateSignature.ts` before changing bytes or normalization.
- Backend helper `backend/src/crypto/commitReveal.ts` computes a different packed `(uint256, bytes32)` equality and is documented as off-chain sanity-check only. Do not conflate that helper with the miner’s task/address-bound on-chain score commitment.

## 8. Smart Contract Architecture

- `HealChainEscrow.sol`: task/reward/accuracy-commit/deadline and escrow balance. Publisher creates task with ETH; publisher can refund after deadline unless completed; only configured reward distributor can release funds. Its enum contains states beyond those actively changed by shown functions; do not assume it mirrors Prisma task statuses.
- `BlockPublisher.sol`: one `BlockRecord` per string taskID containing model hash, accuracy, aggregator, participants, score commits, timestamp and reveal deadline; duplicate publication is blocked. Both `publishBlock` overloads are externally callable without an access modifier or signature check. Backend `publisherService.ts` performs candidate/feedback checks before its relayed call; those checks are not enforced by the contract for other callers.
- `RewardDistribution.sol`: references escrow and block publisher; publisher accuracy reveal, miner score reveal, duplicate guards, reveal windows, proportional/equal fallback rewards, aggregator cut, and distribution markers. Contract state controls payouts. Inspect constructor share/window values in deployment script and deployed address before reasoning about live behavior.
- `StakeRegistry.sol`: on-chain deposits, eligibility, withdrawal delay and owner/slasher controls; check `slasher`, ownership and deployment wiring before assuming a party can slash.
- `IHealChain.sol` is an interface, not a source of enforcement beyond called implementations. `RewardDistributionLegacyFallback.sol`, `Counter.sol`, multiple Hardhat configs, and deployment scripts are legacy/supporting artifacts; identify the deployed implementation before describing live contract behavior.
- Contract storage is authoritative for escrow and published/reward state. `backend/prisma/schema.prisma` is authoritative only for the application’s database records; it is not chain consensus.

## 9. Database and API Architecture

- Prisma PostgreSQL schema is in `backend/prisma/schema.prisma`. `Task` has `taskID`, publisher/commit/deadline/status, dataset/model links, selected aggregator, min/max miners and current round. `Miner` is unique on `(taskID,address)`. `Gradient` has no uniqueness constraint for `(taskID,minerAddress)`; aggregator collector also filters duplicate identities within a fetched batch. `Block` is unique per task. `Verification` is unique per task/miner/candidate hash. Reward rows are backend records.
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

- Dense FE mask/key consistency; sparse path’s different mask handling and singleton-coordinate leakage to aggregator.
- FE key ownership/derivation, the one-way hash stored as `encryptedKey`, fallback environment key, private key placement, and any persistence/logging of sensitive scalars.
- Hash domain separation and binding of miner encryption randomness to miner/task/round; counter freshness, replay/round binding, and duplicate submissions.
- BSGS bounds, signed encoding, aggregate weight scaling, and recovery correctness/failure behavior.
- Wallet auth replay resistance and whether signed messages bind action, payload, task and fresh nonce.
- `BlockPublisher` permissionless publication and backend-only M6 authorization; feedback quorum semantics; candidate/submission identity binding.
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
- Frontend: `frontend/src/app/`, `frontend/src/components/forms/`, `frontend/src/lib/{api,web3,contracts}.ts`, `frontend/src/hooks/`.
- Dataset/analysis: `experimentation_and_result_Analysis/split_chestxray_iid.py`, `split_chestxray_non_iid.py`, `dataset_split_utils.py`, `main_driver.py`, `run_real_analysis.py`.

## 16. Unresolved Questions and Unverified Assumptions

- What precise protocol version and deployed contract addresses are authoritative for the environment being changed?
- Is dense mode used anywhere beyond tests/legacy inputs, and is its mask equation intended to differ from the current implementation?
- What is the intended mathematical FE construction linking miner masks, weights and `skFE`? Current code does not establish that relation.
- Is `KeyDelivery` retained for compatibility only, or is any consumer expecting it to be decryptable?
- Where do aggregator `participants` and integer `weights` originate in a real run, and are weights tied to sample counts or only task metadata?
- Which actual model architecture, parameter order, ChestXRay partition, client count, round count, local epochs, evaluation split and metrics correspond to each reported experiment?
- Which Python requirements file and reproducible environment are intended for `fl_client`? Confirm before proposing setup commands.
- Which lifecycle transitions and reset/candidate routes are intentionally public, and which require stronger authorization or round binding?
- Is model publication actually pinned to IPFS and verified by content hash in each configured deployment?

Until answered by current code, run artifacts, deployment evidence, or the user, mark these as unknown. Do not infer that a report, script, migration, deployment JSON, or test fixture resolves them.
