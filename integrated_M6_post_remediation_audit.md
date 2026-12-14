# HealChain Integrated M6 Security and Consistency Audit — Post-Remediation

**Audit date:** 2026-12-14
**Audited commit:** `142c5859f2efe732f9a70e26d8a7a8580bc4cd22`
**Decision: C — NOT READY TO FREEZE.**

This is a source and isolated-test audit. It did not access a production database, run a database migration, deploy contracts, or submit a blockchain transaction. No application, test, configuration, schema, migration, dependency, contract, or previous audit-evidence file was changed. This report is the sole requested new file. The pre-existing untracked `T1Report.md` was preserved.

Evidence labels below distinguish **source inspection**, **unit test**, **isolated integration test**, **disposable database test**, **full local service integration**, and **live-chain test**. Historical results are labeled as such; they were not treated as current reruns.

## 1. Executive assessment

The task-local configuration refactor is present in current source. The retained 38-test aggregator suite passed. A temporary barrier-controlled test also drove the actual Flask `/api/aggregate` handler, real `TaskConfiguration` and `HealChainAggregator` construction, the real `HealChainAggregator.run()` through its M6 publication stage, and actual `BackendSender` instances concurrently for two synthetic task identities. External metadata, cryptographic aggregation, model/evaluation, miner feedback, backend HTTP, and chain publication were stubbed. This is useful isolated lifecycle evidence; it is not a complete M1–M7 or live M6 execution.

The sender/backend authentication mismatch described in the old Step 6 report is corrected in current source: the sender requests a task-scoped nonce, signs the exact message using EIP-191, and posts the three proof fields required by the backend route. The backend route still checks the selected aggregator and task status. Actual DB-backed nonce consumption and the route-to-`publishOnChain()` tests were not rerun because no disposable PostgreSQL connection was configured.

The implementation is still not freeze-ready because a current redeployment script creates a new `BlockPublisher` but does not authorize the backend publisher, clean-database Prisma migration ordering is broken, contract regression assertions still cannot execute in the configured Hardhat environment, and important known crypto/privacy and migration limitations remain. The audit does not establish deployed owner/role state or full M1–M7 execution.

## 2. Current source and Git state

- `git rev-parse HEAD`: `142c5859f2efe732f9a70e26d8a7a8580bc4cd22`.
- Initial and final working-tree inspections showed only the pre-existing untracked `T1Report.md`; no tracked diff was present before this audit.
- Prior reports read: `T1Report.md`, `T2Report.md`, `T3Report.md`, `T4Report.md` including T4-A, `m6AuthReport.md`, `m6Security_and_regression_report.md`, `multitask_configuration_report.md`, and `intrgration_consistency_auditReport.md`.
- The older `intrgration_consistency_auditReport.md` predates the M6-auth and task-local-configuration changes. Its automated-M6 mismatch and process-environment race statements are stale for current source; its findings on fresh-install migration ordering, dense correctness, off-curve backend ingress, weight bounds, sparse disclosure, and unverified contract regression remain applicable unless stated otherwise below.
- Root `AGENTS.md` has a handoff section that includes both current findings and some older statements. Current source and the latest task-specific reports were treated as authoritative where they conflict.

Evidence: **source inspection**. No repository source or existing report was edited.

## 3. Task-local configuration review

### Immutable configuration

`aggregator/src/state/task_config.py::TaskConfiguration` is a frozen, slotted dataclass. It holds task ID, selected Ethereum address, P-256 scalar/public point, publisher public point, and optional FE fallback. The private scalar and fallback are excluded from `repr`. Its constructor checks nonempty task ID, P-256 scalar range, scalar-derived Ethereum address, scalar-derived P-256 public point, and parses both public points using the P-256 point parser. The held values are immutable Python scalars/strings/`None`; no nested mutable task object is retained.

`TaskKeyRegistry` snapshots the configured keyring or legacy scalar, validates each scalar/address pair and wraps the normalized mapping in `MappingProxyType`. It rejects absent credentials and simultaneous `AGGREGATOR_KEYRING` plus `AGGREGATOR_SK`. `for_task()` checks requested task ID and selected address against backend task public-key metadata, then builds the validated task config. There is no task-worker fallback to a different identity.

### Dependency injection and remaining environment reads

Current flow is `api_service._task_configuration()` → `HealChainAggregator(task_config)` → `KeyManager(task_config)` and `BackendSender(task_config)`. `KeyManager` takes P-256 material from that config. `BackendSender` takes task ID, address, and signing scalar from the same config at publication time. `env_sync.py` no longer mutates runtime `os.environ` or a shared `.env` file.

The aggregator source search found task-specific credential reads in `TaskKeyRegistry.from_environment()` only at startup, and the single-task CLI still reads `TASK_ID` to select its task before resolving backend metadata. Remaining environment reads are process/deployment settings such as `BACKEND_URL`, timeouts, logging, API host/port, and tuning values. `FE_FUNCTION_KEY` is snapshotted as an optional fallback. `start_api_service.py` initializes the registry before calling `app.run()`; importing the Flask app through another WSGI/service-manager path without calling `configure_task_key_registry()` leaves it uninitialized and requests fail closed. Deployment entrypoint behavior outside the inspected script remains unverified.

The same numeric `AGGREGATOR_SK` still serves P-256 operations and secp256k1/EIP-191 signing. This is confirmed key reuse and a key-separation weakness; no scalar-recovery exploit was demonstrated. Key generation still prints the scalar, and an explicit opt-in can persist the legacy scalar to `.env`. Current `KeyManager` source no longer logs the numeric `skFE` value (correcting the older report/handoff statement); the FE fallback still may produce a scalar different from metadata derivation after an exception, and it is not compared to the derived value.

Evidence: **source inspection**; registry and task-config validation also exercised by the aggregator unit tests.

## 4. Credential registry and keyring provisioning

`AGGREGATOR_KEYRING` is an address-to-scalar JSON configuration read once during API startup. Each scalar is validated against both its derived Ethereum address and backend-provided P-256 public point when a task config is built. Legacy one-key mode remains supported; setting both sources fails. A selected address without a matching credential fails before worker launch. No real keyring or environment value was read in this audit, so production provisioning, scalar-to-selected-aggregator equality, and deployment secret handling are unverified.

The startup script still contains the legacy interactive `AGGREGATOR_SK` prompt and an explicit `PERSIST_AGGREGATOR_SK_ON_START` option that can write the scalar to `aggregator/.env`. This is not part of ordinary task execution but is a setup-time secret exposure that deployments must control. Separate EVM key provisioning remains a future approved decision; it was excluded from the task-local-configuration change.

Evidence: **source inspection**; synthetic keyring registry tests passed. Production configuration: **unverified assumption**.

## 5. Actual API startup and task lifecycle

`aggregator/scripts/start_api_service.py` loads `.env`, optionally prompts for the legacy key, creates `TaskKeyRegistry`, installs it with `configure_task_key_registry()`, then starts Flask. `api_service.trigger_aggregate()` obtains task public keys from `BackendReceiver(task_id)`, validates them through the registry, then reserves the task ID and starts a daemon thread while holding `_running_lock`. The worker constructs and runs a task-scoped `HealChainAggregator`; `finally` deletes only its own thread registration. An exception stores the task error and still cleans the registration.

The duplicate check and registration/start sequence are atomic for each task. The lock is held only for registration/start and cleanup, not for task execution; different task IDs can proceed concurrently. Task metadata retrieval happens before reservation, so simultaneous duplicate requests may both make the metadata request, but only one thread can reserve and execute that task.

The aggregator HTTP `/api/aggregate` endpoint itself has no wallet-auth middleware. Backend `POST /aggregator/:taskID/start` is wallet-authenticated, but direct protection of the aggregator service depends on network isolation/firewalling. If the port is reachable by untrusted callers, they can request work for a known selected task and consume resources; keyring validation limits identity substitution but does not authenticate the API caller. Reachability in deployment is **unverified**.

Evidence: **source inspection** plus the isolated lifecycle exercise described in Section 6.

## 6. Multi-task concurrency verification

### Retained regression suite

`aggregator/tests/test_task_configuration_concurrency.py` uses barriers for two different task metadata fetches, task workers, and nonce issuance. It drives the real Flask handler, config registry, `TaskConfiguration`, and `BackendSender`, but monkeypatches `api_service.HealChainAggregator` to `StubAggregator`; therefore it does not exercise the real aggregator constructor or `run()` lifecycle. Its same-task duplicate-start and cleanup tests also use a stub aggregator.

### Temporary actual-lifecycle exercise

An ephemeral file under the OS temporary directory used synthetic identities for `audit-task-A` and `audit-task-B`, deterministic barriers, the actual Flask `/api/aggregate` handler, the actual registry/config builder, actual `HealChainAggregator` constructor and `run()`, and actual sender objects. The run traversed collection/aggregation/evaluation/verification method slots and reached actual `_publish_candidate()`/`BackendSender.publish_payload()` for both task IDs. Fake backend metadata and nonce/publication responses were used; `BackendSender`’s separate regression tests exercise actual EIP-191 signing and recovery. The test observed both task-scoped nonce resources and both publication-body task IDs, no remaining registrations, and no cross-task address/key contamination.

For this temporary exercise only, key initialization, submission collection, secure aggregation, model evaluation, candidate formation and miner verification were stubbed to deterministic success. No actual ciphertext, BSGS, model, feedback service, PostgreSQL, backend route, or chain was involved. The test is **isolated API/lifecycle-to-sender integration**, not full local service integration.

Two initial temporary harness attempts did not pass: the first omitted a synthetic `required_accuracy` field and stopped at the accuracy comparison; the next mock did not record the publication calls. The corrected third run completed both task publications. These were harness setup failures, not application test failures; the harness was deleted after each run.

Same-task duplicate startup, completed-task restart, and exception cleanup were rerun in the retained suite and passed. No global execution lock blocked the different-task test.

Evidence: retained tests **unit/isolated integration**; temporary test **isolated API/lifecycle-to-sender integration**; actual concurrent aggregation/evaluation **not tested**.

## 7. M6 authentication and publication handoff

Current `BackendSender.publish_payload()` checks that candidate task ID equals its config task ID, derives the wallet from that task’s scalar, requests `/auth/nonce` with action `aggregator.publish` and resource equal to task ID, validates the returned scope/nonce, signs the exact server message using `eth-account` EIP-191, and posts `address`, `message`, and `signature` with the existing publication fields. It creates a fresh proof per call and has no unauthenticated retry.

Backend `requireWalletAuth("aggregator.publish")` checks nonce hash, normalized address, exact action/resource, expiry and unused state, verifies EIP-191, then atomically consumes with conditional `updateMany`. The M6 route checks task existence, selected aggregator equality and allowed task status before invoking `publishOnChain(taskID)`. `publisherService.publishOnChain()` validates candidate/feedback metadata, submits via the explicit-aggregator `publishBlock` overload, reads publication state back, then updates Prisma. Chain transaction and DB mirror update are separate operations; a chain success followed by DB failure can leave temporary divergence, for which the service’s already-published retry path can repair some cases.

The nonce scopes wallet/action/resource and expires after five minutes; it does not bind every body field. Candidate signature and metadata validation remain important for the non-auth body fields. The frontend’s existing authenticated publication route remains source-compatible, and `/aggregator/submit-update` retains its wallet nonce plus P-256 miner-signature checks.

The M6 route’s PostgreSQL-backed nonce tests and mocked-chain route tests were not rerun in this audit because no disposable DB was configured. Previous `m6AuthReport.md`/`m6Security_and_regression_report.md` runs recorded 28 passing backend tests against disposable PostgreSQL, with the chain publication mocked; these are **historical disposable-database/isolated integration evidence**, not current reruns. Current sender EIP-191 and failure-path tests are included in the 38-passing aggregator suite.

No complete M6 publication occurred. Evidence: current route/sender **source inspection** and isolated sender/lifecycle tests; route database behavior **historical disposable DB test**; live backend/chain **not tested**.

## 8. Backend publisher identity and contract authorization

`backend/src/config/publisherIdentity.ts` derives the EVM address from `BACKEND_PRIVATE_KEY`, rejects missing/invalid/zero/mismatched `BACKEND_PUBLISHER_ADDRESS`, and avoids including the key in error text. `BACKEND_PUBLISHER_ADDRESS` remains distinct from the selected aggregator address. `BlockPublisher` owner administers `authorizePublisher`/`revokePublisher`; both `publishBlock` overloads require `onlyAuthorizedPublisher`. The compatibility overload records the authorized caller as aggregator; backend uses the explicit-aggregator overload.

The primary deployment scripts `deploy-final-working.mjs`, `deploy-ganache.js`, and `deploy-sepolia.js` read `BACKEND_PUBLISHER_ADDRESS` and authorize it while retaining deployer ownership. **Confirmed deployment defect:** `contracts/scripts/redeploy-m6-m7-keep-escrow.mjs` deploys a new `BlockPublisher`, configures its distributor, but does not authorize the backend publisher. If this script is used, calls from the backend publisher fail authorization. It must not be used for a working deployment until fixed through a separately authorized change. No deployment was run, and no private key/address from a real environment was inspected; configured equality does not prove live allowlist membership.

Source shows the synchronous publication handoff `BlockPublisher._publishBlock()` → `RewardDistribution.markTaskPublished()` → `HealChainEscrow.markTaskPublished()`; an EVM revert rolls back the full transaction. Accuracy reveal is single-use; score reveal is single-use per task/miner; escrow refund requires deadline expiry and rejects `PUBLISHED`/`COMPLETED`; reward distribution releases the escrow and marks completion after balance reaches zero.

The checked-in `SecurityRemediation.regression.ts` did **not** execute its assertions. `npx.cmd hardhat run test/SecurityRemediation.regression.ts` failed before assertions with `TypeError: Cannot read properties of undefined (reading 'getSigners')` at `hre.network.connect()` in the test harness. Contract behavior is therefore **source-confirmed, execution-unverified** in this audit. Previous T4-A local contract tests established the pre-fix defects; they are not post-fix regression evidence.

Source also permits `SCORE_REVEAL_WINDOW` and `DISPUTE_GRACE` to be configured independently. If the score window exceeds the dispute grace and publisher accuracy is revealed near the end of its window, distribution can become callable while score reveals are still open and close them early. Default values match, but no constructor/source validation enforces the safe relationship.

## 9. Previous security remediation regression

### FL-client numerical validation

Reran `C:\Python314\python.exe -B t4_scoring_harness.py` from `fl_client/`: finite `[3,4]` and zero gradients passed; NaN and infinity raised `ValueError: Gradient contains non-finite values`; an oversized finite gradient was rejected. Prior Step 6 boundary evidence records int64 minimum rejection and safe comparison-based signed range checks. No FL-client source changed in this audit.

### Sparse point validation and aggregation

Reran the targeted aggregator suite: **38 passed**, including sender/config concurrency, point parsing, collector validation, sparse decryption/aggregation, EC utilities, and integration coverage. Current collector validates sparse point range/curve membership and duplicate indices before the production aggregation/BSGS path. Low-level sparse decryption still accumulates repeated indices if called directly outside the collector.

Historical T2/T4-A synthetic fixtures matched the plaintext sparse oracle: `[-4,12,3,0,-1]` and `[9,1,-3,-3,0]`. These are fixture checks, not general proofs. Sparse payloads expose base masks, sparse indices and EC points to the designated aggregator. A synthetic coordinate contributed by one miner was individually recovered. Do not claim sparse individual-update confidentiality from the aggregator.

### Backend input and round validation

Current `trainingService.submitGradient()` normalizes and compares authenticated wallet/miner address, validates task round against sparse `ctr`, verifies the existing P-256 miner signature before persistence, serializes insertion with round re-check, and handles unique-index errors. `Gradient.round` is nullable for legacy data; current retrieval filters to the current non-null round, and an unknown-round legacy row blocks a new submission for that miner. `schema.prisma` has uniqueness over `(taskID, minerAddress, round)`.

**Confirmed residual ingress gap:** backend sparse validation in `trainingService.ts::parseAndValidateSparseCiphertext()` validates EC point text syntax with a hexadecimal regex, but does not itself check field range or P-256 curve membership. The aggregator collector rejects malformed points before BSGS, so the current path prevents them reaching recovery; however, an off-curve point can be persisted first and the one-submission uniqueness rule can prevent that miner from replacing it in the round. This remains a self-denial-of-service/early-validation gap. Current backend submission tests use Prisma mocks; no current PostgreSQL uniqueness race test ran. Historical concurrency test simulated P2002 and is not proof of a real DB race.

Wallet nonce semantics remain address/action/resource/expiry-bound and atomically single-use in source. The nonce proves the action/resource text, not the whole request body. Historical PostgreSQL tests covered nonce replay and concurrent consumption; not rerun here.

### Database migration state

`20261213120000_submission_round_identity` preserves unknown historical rounds as `NULL` and creates a unique composite index. Its recovery branch sets all non-null rounds to `NULL` when the column exists but the index does not; in a partial state with valid new round rows but no index this would erase those round labels. Historical rounds cannot be reconstructed from the old schema. `20261214120000_wallet_auth_nonce` has no explicit transaction/idempotent DDL guards, so an interrupted partial application may fail on retry.

**Confirmed fresh-install defect:** lexical migration order starts with `20250113120000_add_min_max_miners`, which alters `Task`, before `20251222074604_add_enums` creates `Task`. A clean database cannot apply the chain in order without an external baseline/manual step. No migrations were run and no database was accessed.

### Dense mode and existing cryptographic limitations

T4-A used actual, consistent synthetic keys and matching backend/aggregator `skFE`, but actual dense decryptor points matched the plaintext oracle at **0/5** coordinates. The mask cancellation equation did not hold. This finding stands; do not claim dense aggregation correctness. No formal NIFE security proof, NIFE/NDD-FE mathematical equivalence, Byzantine robustness evaluation, score-to-gradient proof, or truth of committed accuracy/score has been established. BSGS remains bounded; no effective numeric cap on aggregator weights is established, so the signed interval can become ambiguous modulo the P-256 group order for extreme weights. Per-bound BSGS contexts are retained without eviction; workers have independent caches.

## 10. M1–M7 workflow consistency trace

| Stage | Current source path and checks | Consistency/evidence status |
|---|---|---|
| **M1 task publication** | Frontend `PublishTaskForm` calls `HealChainEscrow.publishTask`; backend task route/service records the task after request checks. | Source traced. No shared live chain/DB task was created; backend DB and escrow remain separate state. |
| **M2 miner selection** | Miner registration stores proof/public-key metadata; `minerSelectionService.finalizeMiners()` filters verified miners, chooses/stores an aggregator and derives FE key. Task config then obtains task-scoped public keys and selected address. | Source traced; no live records. **T1 mismatch remains:** `deriveFunctionalEncryptionKey()` queries all miner rows, while `/aggregator/key-derivation/:taskID` returns `proofVerified` rows. Exact runtime key-list equality was not verified. `KeyDelivery.encryptedKey` is a one-way hash, not recoverable transport. |
| **M3 local training/submission** | FL lifecycle validates finite gradients, compresses/quantizes, checks signed range, scores/commits, encrypts sparse coordinates and signs canonical payload. Backend authenticates wallet, binds it to miner address, validates round/counter and P-256 signature, then persists a round row. | Numerical harness passed; backend mocked submission tests passed. No same-task live miner run. Miner task metadata prioritizes task keys but still has environment fallback if those keys are absent. |
| **M4 collection/aggregation/evaluation** | Aggregator receiver fetches current submissions; collector checks identity/signature, duplicate indices and P-256 points; sparse aggregator removes each submitter’s base mask, weights/alines coordinates, inverse-scales and runs bounded BSGS; model update/evaluation follows. | Sparse synthetic oracle tests passed; no complete model evaluation on an actual task. Dense path failed its T4-A point oracle. Model architecture/order compatibility and real weight provenance remain unverified. |
| **M5 feedback** | Aggregator forms/signs candidate and collects miner feedback; backend persists votes and applies its configured majority gate. | Source and isolated tests only. No end-to-end feedback round. A commitment/signature does not establish that score/accuracy is truthful; feedback threshold is not a demonstrated Byzantine quorum. |
| **M6 publication** | Real sender obtains a fresh scoped nonce/signature and posts proof; backend route verifies nonce and selected task aggregator, validates candidate/feedback, then backend wallet calls explicit-aggregator contract overload. Contract allowlist and escrow/reward handoff are source-present. | Isolated API/lifecycle-to-sender test reached mocked publication concurrently for two identities. Backend route-to-service tests are historical DB-backed tests with chain mocked; not rerun. No chain publication. One redeploy script omits role grant; backend DB status update is not atomic with chain state. |
| **M7 reveals/rewards** | Publisher accuracy reveal checks escrow commitment and once-only state; miner score reveal checks participant commitment and duplicate flag; distribution pays according to reveals and transitions escrow. | Current source inspected only; post-fix Hardhat regression failed before assertions. No deployed window/role/address wiring verified. Independent score/dispute windows can create early-close configuration gap. |

No complete M1–M7 execution was performed. Task IDs are bound by current config and M6 proof resources; round binds submission `ctr` to `Task.currentRound`, but task-level contract publication remains one-per-task rather than a general per-round publication. Off-chain Prisma state, aggregator in-memory state, and on-chain state are not atomic.

## 11. Tests actually executed

| Command and working directory | Result and evidence level |
|---|---|
| `C:\Python314\python.exe -B -m pytest -q tests/test_backend_sender_auth.py tests/test_task_configuration_concurrency.py tests/test_security_input_validation.py tests/test_crypto/test_ndd_fe.py tests/test_crypto/test_ec_utils.py tests/test_aggregation/test_aggregator.py tests/integration/test_end_to_end.py` from `aggregator/`; `HEALCHAIN_METRICS_DIR` pointed to a temporary directory | **38 passed in 2.42s.** Unit/isolated integration; synthetic values. |
| `C:\Python314\python.exe -B C:\Users\Lenovo\AppData\Local\Temp\healchain_m6_actual_api_lifecycle_audit.py` from `aggregator/`; PowerShell created the temporary script from a here-string and removed it in `finally` | **PASS** for two simultaneous distinct task identities through actual Flask start handler, actual aggregator construction/run-to-publish and actual sender; synthetic external metadata/nonce/publication and stubbed compute/feedback/chain stages. No retained test file. Two earlier harness drafts failed as detailed in Section 6. |
| `C:\Python314\python.exe -B t4_scoring_harness.py` from `fl_client/` | **PASS**: finite/zero accepted; NaN, infinity and oversized finite gradient rejected. |
| `node --import tsx --test test/submissionSecurity.test.ts test/publisherIdentity.test.ts test/publisherServiceValidation.test.ts` from `backend/`, with ephemeral synthetic signer/config values and a local disposable-named URL string; these tests mock Prisma operations and did not connect | **16 passed, 0 failed.** Unit tests for miner signature, wallet identity, stale/replay rounds, duplicate handling mock, publisher identity and M6 metadata validation. The test URL did not identify or contact a database. |
| `npx.cmd tsc --noEmit --pretty false` from `backend/` | **Passed** (exit 0, no diagnostics). |
| `npx.cmd hardhat run test/SecurityRemediation.regression.ts` from `contracts/` | **Failed before assertions**: `TypeError: Cannot read properties of undefined (reading 'getSigners')` at `hre.network.connect()` in `SecurityRemediation.regression.ts`. No contract regression case passed in this invocation. |
| `git -c safe.directory=C:/repos/healchain diff --check` | **Passed** before report creation; rerun after report creation is recorded below. |

Not run: DB-backed `m6PublicationAuth.test.ts`, `walletAuthReplay.test.ts`; no `DATABASE_URL`/`TEST_DATABASE_URL` was present, and `.env` contents were not read. No disposable PostgreSQL was available/positively configured. No migrations. No live service or chain. The publisher identity suite’s first attempt without synthetic config failed at module initialization due missing `BACKEND_PUBLISHER_ADDRESS`; it was rerun with safe synthetic config and passed as included above. Historical PostgreSQL tests in prior reports are not current reruns.

## 12. Confirmed defects

1. **Deployment authorization defect — confirmed by source inspection.** `redeploy-m6-m7-keep-escrow.mjs` creates a new `BlockPublisher` but does not call `authorizePublisher`; using it leaves automated backend publication unauthorized.
2. **Fresh-install migration-chain defect — confirmed by source inspection.** The first migration alters a table created only by a later migration.
3. **Partial migration recovery risk — confirmed by SQL inspection.** Step 5A nulls all known rounds in the column/index partial state, including valid new rows if the index is absent. Step 5B DDL is not transaction/idempotence guarded.
4. **Backend malformed-point ingress gap — confirmed by source inspection.** Backend can persist syntactically valid off-curve points; aggregator rejects them later, after the row can occupy the unique task/miner/round slot.
5. **Unprotected aggregator internal trigger and metadata endpoints — source-confirmed exposure.** `/api/aggregate` has no local auth, and `GET /aggregator/key-derivation/:taskID` has no wallet auth while returning miner public keys, nonce and participant metadata. Impact depends on network exposure/data policy and is not demonstrated against a deployment.
6. **Unauthenticated round reset — source-confirmed.** `POST /aggregator/:taskID/reset-round` has no wallet-auth middleware; a reachable backend caller can increment round/reset gradients. This is a freshness/availability control gap.
7. **Reward-window configuration relation — source-confirmed.** No check requires the score-reveal window to fit within dispute grace after the publisher reveal deadline.
8. **M2 derivation input set mismatch — source-confirmed, runtime condition unverified.** Backend derivation includes all miner rows; aggregator metadata returns proof-verified rows. If unverified rows exist, derived scalar can differ.

These findings have different exposure conditions. Items 1–4 and 6–8 are current source defects/risks. Item 5 is an exposed surface whose exploitability depends on deployment reachability and intended metadata visibility.

## 13. Security and privacy limitations

- Dense aggregation failed its actual plaintext point-equivalence test; no dense correctness claim is supported.
- Sparse plaintext base masks, coordinates and ciphertext points are visible to the designated aggregator. A singleton-contributor coordinate was recovered in a synthetic test; sparse output privacy is not dense FE-equivalent.
- No formal proof that implementation NDD-FE is equivalent to manuscript NIFE; no formal confidentiality, Byzantine robustness, fairness or incentive compatibility result.
- Contribution score is miner-computed/committed and not independently linked to the encrypted update. Commit–reveal checks opening consistency, not score or accuracy truth.
- Same `AGGREGATOR_SK` is reused across P-256 and secp256k1. No cross-curve key recovery was demonstrated; compromise/key separation remains a weakness. Key generation prints the scalar, and opt-in `.env` persistence remains.
- `FE_FUNCTION_KEY` can be used after metadata derivation fails and is not compared against the derived scalar. Fallback operation is not metadata-verified.
- BSGS signed range is bounded, weight sum has no explicit numeric cap, group-order ambiguity exists for extreme ranges, and bound-context caches have no eviction.
- Wallet nonce does not bind every request-body field. Existing P-256 submission signature supplies payload integrity for miner updates; no general body-signature guarantee should be claimed.
- Prisma and chain state can diverge across publication, reward, retries and external failures.

## 14. Unverified assumptions and deployment dependencies

- Actual service manager invokes `scripts/start_api_service.py` and loads the intended single key or keyring before accepting requests.
- Network isolation prevents untrusted access to aggregator `/api/aggregate` and limits exposure of key-derivation metadata.
- Production keyring addresses match selected aggregator metadata; backend publisher address matches private-key signer and the deployed contract allowlist.
- Which deployment/redeployment script is operationally used and whether the deployed BlockPublisher has the intended owner, publisher role, distributor and escrow wiring.
- Disposable PostgreSQL migration state, whether any migrations are partially applied, and whether historical Gradient rows or nonce-table partial state exist.
- Live backend nonce consumption/concurrency, current publisher route behavior with persisted nonce rows, and actual DB uniqueness race for Gradient submissions.
- Model architecture/parameter order, real participant weights, task metadata list equality, runtime FE fallback selection, and full training/evaluation provenance.
- Live M6 transaction, contract regression success, M7 window behavior under deployment values, and full M1–M7 execution.

## 15. Freeze recommendation

**C. NOT READY TO FREEZE — critical integration or security defects remain.**

The M6 sender/auth code and task-local identity isolation pass current isolated tests, including a temporary actual API-to-aggregator-run-to-sender concurrent exercise for two synthetic task identities. That does not overcome the confirmed redeployment script omission of publisher authorization, broken fresh-install migration ordering, unresolved partial-migration and backend point-ingress risks, or the absence of successful post-fix Solidity regression execution and DB-backed current route tests. Dense aggregation remains incorrect in the tested production path, and sparse confidentiality limitations remain material to manuscript claims.

Before a freeze decision is reconsidered, at minimum: resolve the redeployment role grant and verify deployment scripts; correct migration ordering/recovery in disposable PostgreSQL and run the full chain; execute the contract regression in a compatible Hardhat test environment; verify DB-backed M6/nonce tests and real PostgreSQL uniqueness behavior; and decide on the confirmed backend ingress/reset and metadata-list gaps. No claim of live M6 or complete M1–M7 success is made by this audit.
