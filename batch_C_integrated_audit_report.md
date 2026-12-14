# HealChain Batch C Integrated Regression and Consistency Audit

**Audit date:** 2026-12-14
**Audited HEAD:** `f0dde4dc50062661dc33dc3c70540003ca8ff5d3` (`main`)
**Decision: C — Not ready to freeze.**

This was a read-only source and test audit. No production database, live chain, deployment, or production secret was accessed. No application, test, configuration, schema, migration, dependency, contract, or manuscript file was changed. The only repository file created for this task is this report. Temporary test scripts, fixtures, and the disposable PostgreSQL cluster were created under the OS temp directory and removed after use.

## 1. Executive assessment

Batch A/B remediations are substantially present and their focused tests pass on current source. The fresh-install Prisma baseline applies cleanly to a new disposable PostgreSQL database and is idempotent. The Hardhat security regression actually executed 19 scenarios and 44 assertions. Backend tests passed with a synthetic test identity and disposable DB; the aggregator suite has one existing dense-pipeline failure, with 61 other tests passing. Sparse synthetic raw integers and normalized output matched the independent oracle; the consistent-key dense fixture still matches plaintext at 0/5 coordinates.

The implementation is **not freeze-ready**. Two unauthenticated backend routes expose current submission metadata/ciphertext and permit an unverified candidate to occupy the task’s unique block row; an execution against the disposable DB demonstrated the candidate insertion. The local `deploy-blockpublisher-local.mjs` path still does not authorize the backend publisher. A process crash during M2 finalization can strand the task as `AGGREGATING` without a selected aggregator, and the retained in-memory duplicate-start guard is process-local. Existing-database migration history remains deliberately blocked, and no complete M1–M7 execution or live deployment was established.

## 2. Current source and Git state

At start, the tree was already dirty and contained the Batch B implementation plus fresh-baseline work. The baseline work includes modifications to `backend/package.json` and untracked `backend/prisma/fresh/`, migration guard scripts, and prior reports. These were preserved. No Batch C application or test changes were introduced.

`git diff --check` passed. `git diff --exit-code -- backend/prisma/migrations backend/prisma/migration_lock.toml` found no legacy migration edits. The canonical and fresh schemas have the same SHA-256:

```text
88893430634CE6131C4F0A77444067A778C1C6B5E1E4255183D712F2DDD8E594
```

Reports read: root `AGENTS.md` (including its audit handoff), `integrated_M6_post_remediation_audit.md`, `batch_A_remediation_report.md`, `migration_strategy_and_recovery_report.md`, `fresh_install_baseline_validation_report.md`, `batch_B_security_remediation_report.md`, `T1Report.md`, `T2Report.md`, `T3Report.md`, and `T4Report.md` including its T4-A section. The older integrated and handoff reports contain findings now superseded by Batch A/B; current source and tests were checked before accepting any historical conclusion.

## 3. Batch A and Batch B regression status

### Contracts and deployment

`BlockPublisher.authorizePublisher` and `revokePublisher` remain owner-only; zero address is rejected; both publication overloads use `onlyAuthorizedPublisher`. Publication calls `RewardDistribution.markTaskPublished`, which calls `HealChainEscrow.markTaskPublished` synchronously. A failed handoff reverts the EVM transaction. `RewardDistribution.revealAccuracy` rejects a second reveal, score reveals remain one-time per participant, and `refundPublisher` rejects `PUBLISHED` and `COMPLETED` tasks.

The principal deployment scripts `deploy-final-working.mjs`, `deploy-ganache.js`, `deploy-sepolia.js`, and `redeploy-m6-m7-keep-escrow.mjs` authorize the configured backend publisher and preserve the deployer as owner. **Exception:** `contracts/scripts/deploy-blockpublisher-local.mjs` deploys a new `BlockPublisher`, writes its address into local frontend/backend environment files, but does not configure its reward distributor or authorize `BACKEND_PUBLISHER_ADDRESS`. If this local path is used as the publication deployment, backend M6 publication will fail the contract allowlist. No deployment script was executed.

The reward-window invariant is present both in `RewardDistribution` and the deployment helper: score window must be at least publisher reveal window plus dispute grace; `distribute` additionally waits for `minersRevealDeadline`. Defaults are 86,400 seconds publisher reveal, 86,400 seconds dispute grace, and 172,800 seconds score reveal. Existing deployed contracts have immutable timing and require redeployment to receive this correction.

### Backend validation, identity, and internal service auth

- `trainingService.ts::parseAndValidateSparseCiphertext` now validates P-256 coordinate syntax, field range, infinity-like `(0,0)`, and the curve equation for base mask and ciphertext points before persistence. The DB-backed regression confirmed a malformed point leaves zero Gradient rows.
- `POST /aggregator/:taskID/reset-round` requires action/resource-scoped wallet nonce auth, checks the selected aggregator and expected round, then performs a conditional round increment and gradient deletion transaction. Disposable-PostgreSQL tests observed one success and one conflict from concurrent resets.
- `POST /api/aggregate` and `GET /aggregator/key-derivation/:taskID` require the shared internal bearer token; missing/short configuration fails closed. This is not full internal API protection: the routes below remain unauthenticated (see Section 9).
- `verifiedParticipants.ts::getVerifiedParticipantPublicKeys` is shared by `deriveFunctionalEncryptionKey` and the metadata endpoint. It filters proof-verified miners, normalizes addresses and P-256 keys, rejects duplicate address/key identities, and returns sorted public-key strings. Registration and finalization both claim/update the Task row to freeze this set. Database-backed tests passed for participant-set equality, unverified miner exclusion, duplicates, and ordinary error cleanup.
- Wallet-auth nonce consumption remains action/resource/address/expiry checked and atomically single-use. Existing miner P-256 signature format remains unchanged.

### Migration paths

The dedicated `backend/prisma/fresh/` baseline is separate from the legacy path. It successfully applied to a newly initialized disposable PostgreSQL 18 cluster, matched the canonical schema with no Prisma diff, and a second deploy reported no pending migrations. `prisma:migrate` and `prisma:migrate:legacy` refuse to run. The legacy migration files were not changed or executed. Therefore fresh installation is validated; upgrades/recovery for existing databases are still unsupported pending per-database review.

## 4. M1–M7 workflow trace

| Stage | Current path and state binding | Consistency and failure behavior |
|---|---|---|
| **M1 Task publishing** | Frontend publishes escrow task first; `POST /tasks/create` requires wallet auth, validates the accuracy commitment, checks the escrow transaction/receipt, then creates the Prisma Task. Task ID and `currentRound` are persisted. | Chain publication and Prisma creation are separate systems. A chain success followed by DB failure can leave escrow without a backend Task; no cross-system transaction exists. Not exercised end-to-end. |
| **M2 Miner selection** | `registerMiner` verifies proof, records public key/stake, and blocks registration after finalization. `finalizeMiners` claims the Task row, selects aggregator, derives FE key using verified sorted keys, stores aggregator, and returns Task to OPEN. | Derivation and metadata now share a deterministic verified participant set. KeyDelivery remains a one-way hash record, not a decryptable key transport. Derivation/delivery failure can still proceed in fallback mode. A hard process crash after claiming finalization leaves `Task.status=AGGREGATING` with no `aggregatorAddress`; catch cleanup only handles ordinary exceptions, and no lease/recovery job exists. This state cannot pass the normal CREATED/OPEN finalizer guard. |
| **M3 Local training/submission** | FL-client uses Task ID and round counter, quantizes, signs the existing P-256 canonical submission, and sends through `/aggregator/submit-update`. Backend binds normalized wallet identity to `minerAddress`, validates sparse points/counter/signature, then persists a non-null round. | Full backend suite and numeric harness passed. PostgreSQL enforces unique `(taskID, minerAddress, round)`; unknown-round legacy rows are excluded from current-round retrieval and block a new submission for that miner. The HTTP retry/DB write is not a distributed exactly-once protocol, but the DB unique key closes the concurrent insert race. |
| **M4 Aggregation** | Aggregator receiver fetches current-round submissions, collector checks task/signature/duplicate sparse indices/P-256 points, sparse decryptor removes each miner’s base mask, applies integer weights by coordinate, and BSGS recovers bounded signed integers. | Current sparse synthetic oracle matched `[9,1,-3,-3,0]`; normalized output matched `q/(10^6 * sum(weights))` within floating-point representation. The collector rejects duplicate indices before the production path; low-level decryptor calls outside the collector are not the input boundary. Dense mode still fails the plaintext point oracle (0/5). Weights are nonnegative integers with positive sum but no explicit upper cap; standard metadata currently supplies unit weights. |
| **M5 Verification feedback** | Aggregator signs and broadcasts a candidate; backend stores a Block row; miner feedback is P-256 signed, checked against registered miner key, candidate hash/participant list and score commitment, then persisted with a unique task/miner/candidate key. | The `/aggregator/submit-candidate` route is unauthenticated and persists before candidate signature verification. A caller can reserve the unique per-task Block row and change task status to AGGREGATING with invalid metadata, blocking the real candidate. A DB-backed probe confirmed this. The implemented threshold is `ceil(N*0.5)` in aggregator and backend; for even N, exactly half VALID votes pass, so “strict majority”/Byzantine quorum claims are not established. |
| **M6 Publication** | `BackendSender` requests a fresh `aggregator.publish` nonce scoped to its Task ID, EIP-191 signs it with the task-selected aggregator credential, and sends it to `/aggregator/publish`. Backend verifies the nonce and selected aggregator/task/status; `publisherService.publishOnChain` validates candidate signature, selected aggregator P-256 key, metadata, feedback and backend publisher signer, then calls the explicit-aggregator overload. | Selected aggregator (authenticates the request and is recorded as reward aggregator) is distinct from backend publisher (authorized contract caller). Both identities are checked in source. Contract allowlist handoff is atomic on-chain; Prisma status/publishTx update is afterward and can diverge on DB failure. Existing on-chain retry/readback can repair a matching already-published record. No live chain or full route-to-chain execution occurred. |
| **M7 Reveal/reward** | Publisher reveals committed accuracy once; miner participants reveal score once; distribution waits for both publisher/dispute and score windows, transfers escrow and marks distribution/completion. | Current simulated-contract regression passed. Contract state is authoritative; backend reward mirrors may lag or fail independently. No deployed addresses, owner/allowlist state, or live timing values were checked. |

No complete M1–M7 execution was performed. Database, aggregator memory, and blockchain state are not globally atomic.

## 5. M6 publication consistency

The task-scoped sender proof uses `address` derived from the same immutable task configuration as its signing scalar; action is `aggregator.publish`, resource is the same task ID in the request body, and the sender obtains a new nonce for each request. No unauthenticated retry or consumed-proof reuse was found. Backend middleware atomically consumes the nonce. The publication route requires the authenticated wallet to equal `Task.aggregatorAddress`. The transaction adapter uses `BACKEND_PRIVATE_KEY`, checks that its derived address matches `BACKEND_PUBLISHER_ADDRESS`, and the four principal deployment paths grant that publisher role without transferring ownership.

The current M6 route therefore preserves the identity separation. Remaining limitations: the local BlockPublisher-only deployment helper omits the role; deployment configuration and on-chain allowlist cannot be verified without a deployment; and post-chain DB update is recoverable only when the persisted candidate matches the on-chain metadata. No live transaction was sent.

## 6. Concurrency and recovery

- **Different task identities:** the retained aggregator concurrency suite passed as part of the full pytest run. Its tests drive task-local configurations and mocked aggregator work; the earlier isolated actual-lifecycle-to-sender run is historical evidence, not a current full service rerun.
- **Duplicate task start:** the lock and registration map in `api_service.py` are process-local. They prevent duplicate starts within one process, but do not coordinate multiple API worker processes or hosts. Deployment worker topology was not available. A second process can start the same task; on-chain task uniqueness limits duplicate successful publication but duplicate compute/resource use and request races remain possible.
- **Round reset:** backend full suite on disposable PostgreSQL passed the replay and concurrent reset cases; exactly one competing reset advanced the round.
- **Duplicate miner submissions:** direct PostgreSQL validation of the deployed fresh schema rejected a repeated non-NULL `(taskID, minerAddress, round)`. Different miners in one round and the same miner in a later round were accepted; two NULL legacy rows remained. Backend mock-level concurrent submission regression also passed, but the direct constraint test is the actual DB race guard evidence.
- **Nonce replay:** backend full suite used the disposable PostgreSQL database and passed replay and concurrent nonce-consumption tests.
- **Finalization/process crash:** ordinary finalizer errors restore the previous status, as tested. Abrupt termination does not run `catch`; stale `AGGREGATING` state has no timeout/reclaim path.
- **Concurrent M6 requests:** not exercised against a live backend/chain. Contract task uniqueness prevents two on-chain publications, while concurrent backend calls can race and one may receive a revert. Database recovery after a successful transaction remains a separate concern.

## 7. Cryptographic and aggregation regression

### Functional-key derivation

The current backend `deriveFunctionalEncryptionKey` and aggregator `KeyManager.derive_skfe_from_task` were invoked with the actual miner-generated synthetic fixture and the same publisher, three verified P-256 miner public keys, task ID, and nonce. Equality remained exact. The original T4-A harnesses are stale after the verified-participant and immutable-configuration refactors: its backend harness now needs a miner-query stub, and its aggregator harness constructs `KeyManager` with the old string constructor. A temporary adapter changed only harness setup and used the actual production functions; it reported `skFE_equal=true`. Keccak-256 remains the primary Python primitive. The `sha3` fallback remains unverified/unavailable in prior T1 evidence and is not required by the inspected aggregator requirements; do not assume it is interchangeable with standardized SHA3-256.

### Sparse and dense paths

The current miner encryptor generated the synthetic vectors `[[1,-2,0,4,0],[3,0,-1,-4,0],[-2,5,0,1,0]]` with weights `[2,3,1]`. Independent oracle: `[9,1,-3,-3,0]`. Actual aggregator sparse decrypt/BSGS recovered exactly that vector; actual `secure_aggregate` returned `[1.5e-6, 1.6666666666666665e-7, -5e-7, -5e-7, 0.0]`, matching the independent normalized oracle within floating-point representation.

With the same actual encryption fixture and consistent derived `skFE`, actual dense decryption still matched the plaintext points at **0/5** coordinates; the mask cancellation residual was nonzero. This confirms the prior T4-A defect, not a fixture mismatch. The full aggregator pytest run also failed the legacy `scripts/test_crypto.py::test_ndd_fe_pipeline` with `ValueError: Invalid ciphertext format`; that script constructs a simplified dense ciphertext shape rejected by the actual format validator. It does not validate the correct dense protocol and does not invalidate the T4-A result.

Sparse payloads reveal base masks, sparse indices, and EC points to the designated aggregator; the prior T2/T4-A synthetic test recovered a coordinate contributed by only one miner. This is correctness evidence for tested fixtures, not a confidentiality proof. BSGS remains bounded; prior T2-C/T3 boundary checks passed, but no finite upper bound on all possible integer weights was found in the aggregation validator. Standard metadata supplies unit weights. NIFE/NDD-FE equivalence, dense correctness, general privacy, Byzantine robustness, and truthful score/accuracy are not established.

## 8. Database and deployment consistency

Current disposable PostgreSQL run:

- `prisma:migrate:fresh` applied exactly `0_baseline` to an empty, new database.
- `prisma:status:fresh` reported up to date.
- Second `prisma:migrate:fresh` reported no pending migrations.
- Prisma datasource-to-datamodel diff reported `No difference detected`.
- `prisma:validate:fresh` and `prisma:generate:fresh` passed.
- Direct uniqueness probe observed 5 rows: 3 labeled rows and 2 NULL legacy rows; duplicate task/miner/round rejected. Index definition was the expected unique composite index.
- Both legacy/ambiguous migration package entrypoints refused execution. They did not contact a database.

The test cluster was initialized under OS temp, bound to `127.0.0.1:55461`, used only synthetic data, stopped, and removed. No production database or existing migration history was accessed. Fresh-install validity does not establish safe upgrade/recovery for existing databases. Step 5A/5B migrations remain risky in partial/failed historical states; the legacy path is intentionally blocked.

Three full deployment paths and the M6/M7 redeployment path apply the publisher role. The local-only `deploy-blockpublisher-local.mjs` path does not. Reward timing defaults agree across the Solidity constructor and deployment helper, but existing contracts must be redeployed. No deployment or contract ownership/allowlist check against any real environment was performed.

## 9. Confirmed defects and remaining security issues

1. **Unauthenticated candidate poisoning / task denial of service — confirmed, DB-backed.** `POST /aggregator/submit-candidate` has field validation but no wallet/internal auth and calls `submitCandidate` before verifying `signatureA`. A synthetic request with `signatureA="invalid"` returned HTTP 200, persisted the Block row, and set task status to AGGREGATING. Since `Block.taskID` is unique and the service rejects an existing candidate, the legitimate aggregator can be blocked. The required correction should authenticate the internal aggregator or verify the selected aggregator’s candidate signature and round before the first persistent write, with a DB-backed regression.
2. **Unauthenticated submission data retrieval — confirmed, DB-backed.** `GET /aggregator/:taskID/submissions` and `GET /aggregator/:taskID/submissions/:gradientID/ciphertext` have no auth middleware. For a synthetic eligible task, no-credential requests returned its submission ID and sparse ciphertext. This exposes participant metadata and encrypted payloads to any caller able to reach the backend. It is not evidence that the caller can decrypt arbitrary miners’ gradients; the sparse privacy issue for the designated aggregator is separately established.
3. **M2 finalization crash recovery gap — confirmed by source.** A process crash after the row is set to AGGREGATING but before aggregatorAddress is stored leaves no supported retry path. Ordinary exception cleanup is not crash recovery.
4. **Local deployment helper omits publisher authorization — confirmed by source.** `deploy-blockpublisher-local.mjs` creates a contract address used by local config but grants no backend publisher permission and does not wire the reward distributor.
5. **Legacy migration upgrade/recovery unsupported.** Fresh baseline works; existing databases are not tested or safely migrated by the current package commands. Do not run legacy migration SQL against an existing DB without a separately reviewed, database-specific plan.
6. **Dense aggregation is mathematically inconsistent for the tested actual fixture.** 0/5 point equality remains a confirmed correctness failure.
7. **Sparse path does not provide individual-update confidentiality from its designated aggregator for singleton coordinates.** This is an observed disclosure property, not a claim about public attackers without aggregator keys.
8. **Operational boundaries remain unverified.** Static internal bearer token requires secret provisioning and network/TLS controls; endpoint reachability, multiple API process topology, live contract addresses/roles, owner/publisher environment equality, real DB migration state, and chain-success/DB-failure recovery were not tested.

## 10. Manuscript claims that exceed implementation evidence

Do not claim dense plaintext correctness or dense-vs-sparse equivalence. Do not describe sparse aggregation as hiding every individual update from the designated aggregator. Do not claim NIFE and NDD-FE are the same construction without a mathematical/security comparison. Tests do not establish Byzantine robustness, a formal quorum, incentive fairness, truth of committed scores/accuracy, or production readiness. The reported ChestXRay accuracy is not reproduced or causally attributed to dense versus sparse by this audit. A passing fixture is not an end-to-end clinical/model result.

## 11. Tests actually executed

All paths below were run locally. Database tests used only the temporary cluster described above; contract tests used Hardhat’s simulated network. No chain deployment or transaction occurred.

| Command / check | Result | Evidence level |
|---|---|---|
| `npm.cmd exec tsc -- --noEmit` (backend) | Exit 0 | TypeScript check |
| `node --import tsx --test test/*.test.ts` (backend, initially without synthetic environment) | 15 passed, 6 failed at environment/DB guards; not treated as product regression | Initial setup attempt |
| `node --import tsx --import file:///C:/Users/Lenovo/AppData/Local/Temp/healchain_batchc_test_bootstrap.mjs --test test/*.test.ts` (backend) | **36 passed, 0 failed**; temporary bootstrap supplied synthetic publisher identity and local disposable DB URL, and changed cwd to an empty temp directory so project env files were not loaded | DB-backed local integration + unit tests |
| `python -m pytest` (aggregator) | **61 passed, 1 failed**, 4 warnings. Failure: `scripts/test_crypto.py::test_ndd_fe_pipeline`, `ValueError: Invalid ciphertext format` | Full local Python suite |
| `C:\Python314\python.exe -B t4_scoring_harness.py` (fl_client) | Finite `[3,4]` and zero accepted; NaN/+Inf rejected; oversized finite gradient rejected | Actual miner numerical functions |
| FL int64 probe of `validate_quantized_range` | int64 minimum rejected; `-MAX_QUANTIZED_VALUE` and `+MAX_QUANTIZED_VALUE` accepted (`MAX=9223372036854775807`) | Actual miner validation function |
| `npm.cmd run compile` (contracts) | Exit 0; Hardhat reported no pending contract compilation | Incremental compile check |
| `npm.cmd test` (contracts) | Exit 0 but discovered zero Solidity tests; not counted as regression evidence | Harness discovery check |
| `npm.cmd exec hardhat -- run test/SecurityRemediation.regression.ts` | **19 scenarios, 44 assertions passed** | Simulated-chain contract regression |
| `node --test test/redeployPublisherConfig.test.mjs` (contracts) | **4 passed** | Deployment configuration unit tests |
| `node --test test/rewardTiming.test.mjs` (contracts) | **4 passed** | Reward timing unit tests |
| `npm.cmd run prisma:migrate:fresh` on empty disposable DB | Applied `0_baseline` | Disposable PostgreSQL integration |
| `npm.cmd run prisma:status:fresh`; datasource/schema `prisma migrate diff` | Up to date; no difference | Disposable PostgreSQL schema comparison |
| Repeat `npm.cmd run prisma:migrate:fresh` | No pending migrations | Disposable PostgreSQL idempotence |
| `npm.cmd run prisma:validate:fresh`; `npm.cmd run prisma:generate:fresh` | Both passed | Prisma schema/client checks |
| Direct `psql` uniqueness probe | Duplicate non-NULL task/miner/round rejected; different miner, later round and multiple NULL rows accepted | Disposable PostgreSQL constraint test |
| `npm.cmd run prisma:migrate:legacy`; `npm.cmd run prisma:migrate` | Both refused execution (expected nonzero exit); no DB command issued | Migration path guard |
| `C:\Python314\python.exe -u t4a_dense_consistency_fixture.py` | Actual miner encryptor generated the three-miner fixture | Actual synthetic encryption |
| `npx.cmd tsx t4a_backend_derivation_harness.ts` (retained historical harness) | Failed because Batch B now requires verified miners; old harness stubs only Task | Stale harness incompatibility |
| `node --import tsx $env:TEMP\healchain_t4a_batchc_preload.mjs` (temporary adapter) | Actual backend derivation ran with only synthetic Prisma miner-query stub; emitted fixture for aggregator | Actual backend function, isolated DB read |
| `C:\Python314\python.exe -u t4a_dense_consistency_harness.py` (retained historical harness) | Failed because it calls `KeyManager` with obsolete string constructor | Stale harness incompatibility |
| `C:\Python314\python.exe -u $env:TEMP\healchain_batchc_t4a_rerun.py` (temporary API adapter) | Exact FE key equality; dense point matches `[false,false,false,false,false]`; sparse raw vector exact; normalized vector matched | Actual current aggregator crypto and aggregation functions |
| `node --import tsx $env:TEMP\healchain_batchc_candidate_route_probe.mjs` | Unauthenticated invalid candidate got HTTP 200; Block persisted and Task became AGGREGATING | DB-backed route probe |
| `node --import tsx $env:TEMP\healchain_batchc_submission_route_probe_selected.mjs` | Unauthenticated submission-list request returned 200 and exposed Gradient ID; ciphertext request returned 200 and returned stored sparse payload | DB-backed route probe |
| `git diff --check` | Passed; only existing LF/CRLF normalization warnings | Diff hygiene |

The retained T4-A harnesses need test-setup updates to call current immutable task configuration and mock the verified miner query; they were not edited. The temporary adapters invoked production derivation/decryption/aggregation implementations and did not replace their cryptographic logic.

## 12. Freeze recommendation

**C. Not ready to freeze.** The candidate poisoning endpoint and public submission retrieval routes are immediate backend security/consistency blockers. M2 crash recovery and the local deployment helper also need bounded corrections. Dense mode must remain excluded from correctness claims; sparse privacy limitations and existing migration recovery restrictions must be documented. After separately approved fixes, rerun integrated API/database/contract tests, deployment-script checks, and a complete supported workflow in an isolated environment. No such full execution was established here.
