# HealChain Batch D Security and Recovery Remediation Report

**Date:** 2026-12-14  
**Starting HEAD:** `4fc17a6b89d92d7a436cd256d0668b8a33cc93fb` (`main`, `batchB&C`)  
**Batch C audited HEAD:** `f0dde4dc50062661dc33dc3c70540003ca8ff5d3`  
**Final state:** local working-tree changes only; no commit, deployment, live-chain transaction, or production database access.

## 1. Executive assessment

All four Batch D findings have implementation changes and focused regression evidence. Candidate submissions are authenticated by the existing internal service token and verified against the selected aggregator's registered P-256 key before database mutation. The two legacy GET submission routes now require selected-aggregator wallet proofs with action/resource-scoped single-use nonces. M2 finalization uses a database-backed lease and persists the selected aggregator so recovery reuses the same identity. The local BlockPublisher helper validates configuration, wires a RewardDistribution, authorizes the backend publisher, and verifies read-back state.

Batch D implementation tests passed on a disposable PostgreSQL database and simulated contract regression harnesses. The complete aggregator suite retains one known dense-pipeline test failure (`ValueError: Invalid ciphertext format`); it is outside this change and does not affect the new receiver/sender tests. No live deployment or multi-service end-to-end run was performed. Existing databases need a separately reviewed schema-upgrade procedure before deploying the M2 fields; the new migration belongs to the fresh-install path and does not repair the intentionally blocked legacy upgrade chain.

| Finding | Status | Evidence | Remaining risk |
|---|---|---|---|
| D1 Candidate poisoning | **Implemented; regression passed** | Disposable-PostgreSQL route tests: rejected requests left `Block` absent and task unchanged; valid retry/idempotency and concurrency tested | Internal token provisioning and database availability remain deployment requirements |
| D2 Submission retrieval | **Implemented; regression passed** | Disposable-PostgreSQL wallet-auth tests for both GET endpoints | Network/TLS controls remain operational; an authenticated selected aggregator can read its task's submissions by design |
| D3 M2 crash recovery | **Implemented; disposable-PostgreSQL concurrency tests passed** | Lease acquisition, expiry/recovery, legacy stale-row recovery, persisted selection, retry limit, and competing worker tests | Existing databases need schema rollout; PoS/on-chain selection was injected in recovery tests rather than exercised against a live StakeRegistry |
| D4 Local deployment | **Implemented; configuration fixture tests passed** | Valid/invalid config, wiring/read-back, ownership, and failed authorization tests; Hardhat contract regressions passed | Deployment script was not executed; local RPC, configured escrow ownership, and environment values remain unverified |

## 2. Starting state and scope

The repository root is `C:\repos\healchain`, branch `main`. The working tree was clean before Batch D edits. Current HEAD was two commits ahead of the Batch C audited HEAD; the intervening commits were `4fc17a6 batchB&C` and `f0dde4d remidiation_batchA`. The current code was inspected rather than treating Batch C as authoritative.

The full root `AGENTS.md` and `batch_C_integrated_audit_report.md` were read. Existing reports, legacy migrations, the fresh baseline migration, FL-client files, cryptographic construction, serialization formats, Solidity contracts, deployment configuration, and environment files were not modified. No production credentials were printed or used.

## 3. D1 — Candidate submission authentication and validation

### Root cause

At the starting HEAD, `POST /aggregator/submit-candidate` had no authentication middleware. The route called `submitCandidate`, which inserted the task-unique `Block` row and changed task status before any candidate signature verification. An invalid request could therefore claim the candidate slot.

### Changes

- Added the existing `requireInternalAggregatorAuth` middleware to candidate submission. `BackendSender.broadcast_candidate` now supplies the existing `AGGREGATOR_INTERNAL_TOKEN`; it fails closed if the token is absent or too short.
- Before persistence, `submitCandidate` now checks the task and current round, selected aggregator registration, proof-verified participant identities, participant uniqueness, score-commit alignment to current-round Gradient records, required metadata, accuracy range, candidate hash, timestamp, and P-256 signature under the selected aggregator's registered public key.
- The canonical signed candidate payload and HTTP payload fields remain unchanged. The persisted `accuracy` is the existing six-decimal integer. Because the original signature uses eight decimal places, `verifyCandidateBlockSignatureForScaledAccuracy` searches only the at-most-100 eight-decimal values represented by that six-decimal integer and accepts only the exact candidate hash/signature pair. Existing verification and M6 publication verification use the same helper, preserving the original signature bytes and serialization.
- Task round/aggregator state is conditionally checked inside the transaction before inserting the Block. Invalid input cannot update status or reserve the slot.
- An exact duplicate is idempotent, including concurrent identical requests. A different candidate conflicts and cannot overwrite the existing Block.

### Regression evidence

`candidateSubmissionSecurity.test.ts` verifies absent/invalid internal credentials, wrong task, wrong selected aggregator, bad signature, wrong round, malformed participant, no mutation on rejection, valid acceptance, exact duplicate, conflicting valid candidate, and concurrent invalid/valid submissions. It also checks concurrent identical requests produce one row and two successful idempotent responses.

## 4. D2 — Submission metadata and ciphertext retrieval

### Root cause

The two GET routes `/:taskID/submissions` and `/:taskID/submissions/:gradientID/ciphertext` had no authentication. A separate authenticated POST view existed, but it did not protect these actual receiver paths.

### Changes

- Both GET routes now require the existing single-use wallet-auth nonce mechanism and compare the recovered wallet identity to `Task.aggregatorAddress` before returning metadata or ciphertext.
- List authorization is scoped to action `aggregator.list-submissions` and resource `taskID`. Ciphertext authorization is scoped to `aggregator.get-submission-ciphertext` and resource `taskID:gradientID`.
- The aggregator receiver uses its immutable task configuration's signing scalar to request and sign a new nonce for each list/ciphertext request. Proof fields travel in HTTP headers; the multi-line message is base64url encoded to fit HTTP header syntax. GET response schemas are unchanged.
- No other ciphertext service/route was found outside the authenticated selected-aggregator routes.

### Regression evidence

`submissionRetrievalSecurity.test.ts` checks missing credentials, wrong wallet, wrong task, wrong resource, invalid signature, expired nonce, replay, authorized listing, unauthorized ciphertext access, and authorized ciphertext retrieval. Rejected responses disclose neither the synthetic Gradient ID nor ciphertext.

## 5. D3 — M2 finalization recovery

### State machine and implementation

Added Task fields `finalizationClaimId`, `finalizationLeaseExpiresAt`, `finalizationPreviousStatus`, `finalizationFailedAt`, and `finalizationAttempts` to both canonical and fresh Prisma schemas. Added a forward-only migration at `backend/prisma/fresh/migrations/20261214150000_m2_finalization_lease/migration.sql`; it uses a PostgreSQL transaction and does not alter legacy migrations or the baseline.

Finalization now:

1. Claims the Task row with a random claim ID, five-minute lease, prior state, and incremented attempt count. A conditional database update prevents two workers from acquiring the same active claim.
2. Heartbeats the lease every 30 seconds while work proceeds and checks claim ownership before final completion.
3. Reads the proof-verified participant set while Task status is `AGGREGATING`, which continues to block miner registration.
4. Persists the PoS-selected aggregator under the live claim before key derivation/delivery. If interrupted after that point, a recovered worker reuses the persisted aggregator; it does not select a new identity.
5. Reclaims expired leases with a compare-and-set update. Pre-lease legacy `AGGREGATING` rows with no aggregator/claim/lease are only recoverable after their `updatedAt` is older than the lease period.
6. Restores the previous registration status after an ordinary failure before selection. After selection, it retains the locked participant set and aggregator and makes the claim immediately reclaimable for idempotent retry.
7. Stops after five attempts and reports that operator recovery is required.

### Migration compatibility

Both canonical and fresh schemas have identical SHA-256 hashes. The fresh migration applied to a new disposable PostgreSQL database, the second deploy found no pending migrations, and Prisma reported no schema diff. No existing database was accessed. Because the repository intentionally blocks the legacy migration path, deployment to an existing database requires a separately reviewed/manual schema-upgrade procedure for these five columns before the new service code runs. The new fresh-path migration must not be represented as an existing-database upgrade.

### Regression evidence and limits

Database-backed tests cover normal completion, no repeat after completion, a claim interrupted before selection, a claim interrupted after aggregator selection, legacy stale state without lease fields, active-claim protection, retry exhaustion, ordinary failure before/after selection, preservation of the participant set, idempotent key-delivery record, and two concurrent finalizer calls where only one selects/completes.

The tests use injected synthetic deterministic PoS selection and crypto-delivery dependencies to avoid a live StakeRegistry/RPC. Database claim/lease semantics, record transitions, participant locking, and concurrency use PostgreSQL itself. A hard-kill process test was represented by inserting the exact persisted state left by interruption; the OS process was not killed during an in-flight test.

## 6. D4 — Local BlockPublisher deployment helper

`deploy-blockpublisher-local.mjs` now:

- Resolves `BACKEND_PUBLISHER_ADDRESS` with the established process-environment-first, backend-env-file fallback and rejects missing, malformed, or zero values.
- Requires a valid nonzero existing escrow address, using explicit environment configuration before the backend environment file. It does not invent an address.
- Deploys a `RewardDistribution` referencing the configured escrow and newly deployed BlockPublisher, using the existing reward timing/share settings.
- Sets both `HealChainEscrow.rewardDistributor` and `BlockPublisher.rewardDistributor`, authorizes the backend publisher, then reads back the BlockPublisher owner, both reward distributor references, and publisher authorization. It checks the RewardDistribution constructor's escrow and BlockPublisher references too.
- Leaves the deployer as BlockPublisher owner and updates frontend/backend local env files only after configuration and read-back succeed. It adds the reward address and validated backend publisher to those local files.

`localPublisherSetup.test.mjs` uses isolated contract fixtures, not a live network. It covers config validation, both reward references, RewardDistribution constructor addresses, authorization, owner retention, and failure/read-back errors. The helper itself was not run against localhost or any real network. If a post-deploy configuration step fails, the already deployed local contracts may remain orphaned; env files are not updated in that case.

## 7. Files changed

Application, schema/migration, tests, helper, and report files changed:

- `aggregator/src/backend_iface/receiver.py`
- `aggregator/src/backend_iface/sender.py`
- `aggregator/src/main.py`
- `aggregator/tests/test_backend_sender_auth.py`
- `aggregator/tests/test_internal_service_auth.py`
- `backend/prisma/schema.prisma`
- `backend/prisma/fresh/schema.prisma`
- `backend/prisma/fresh/migrations/20261214150000_m2_finalization_lease/migration.sql` (new)
- `backend/src/api/aggregatorRoutes.ts`
- `backend/src/crypto/candidateSignature.ts`
- `backend/src/middleware/auth.ts`
- `backend/src/services/aggregationService.ts`
- `backend/src/services/minerSelectionService.ts`
- `backend/src/services/publisherService.ts`
- `backend/src/services/verificationService.ts`
- `backend/test/candidateSubmissionSecurity.test.ts` (new)
- `backend/test/m2FinalizationRecovery.test.ts` (new)
- `backend/test/submissionRetrievalSecurity.test.ts` (new)
- `contracts/scripts/deploy-blockpublisher-local.mjs`
- `contracts/scripts/publisherConfig.mjs`
- `contracts/scripts/localPublisherSetup.mjs` (new)
- `contracts/test/localPublisherSetup.test.mjs` (new)
- `batch_D_security_recovery_remediation_report.md` (this report)

No pre-existing legacy migration or `0_baseline` file changed. No FL-client, contract source, FE/NDD-FE, curve, encryption, aggregation, signature serialization, or protocol-version file changed.

## 8. Commands and results

All database-dependent tests used local PostgreSQL 18 on `127.0.0.1:55479` and disposable databases named `healchain_batchd_test` and `healchain_batchd_migration_test`. Test bootstrap supplied synthetic backend identity values and forced dotenv loading to an empty temporary working directory. No production database was contacted.

| Command/check | Result | Evidence |
|---|---|---|
| `npm.cmd exec tsc -- --noEmit` (backend) | Passed, exit 0 | TypeScript static check |
| `node --import tsx --import file:///C:/Users/Lenovo/AppData/Local/Temp/healchain_batchd_test_bootstrap.mjs --test test/*.test.ts` (backend) | **46 passed, 0 failed** | Full backend suite with disposable PostgreSQL |
| Candidate, retrieval, and M2 tests within full backend suite | **10 passed, 0 failed** | The full-suite command above executed all new focused tests against disposable PostgreSQL |
| `python -m pytest -q tests/test_backend_sender_auth.py tests/test_internal_service_auth.py` (aggregator) | **13 passed** | Candidate internal token and task-wallet receiver/sender authentication |
| `python -m pytest -q` (aggregator) | **64 passed, 1 failed** | Failure: legacy dense `scripts/test_crypto.py::test_ndd_fe_pipeline`, `ValueError: Invalid ciphertext format`; unrelated and not changed |
| `npm.cmd run prisma:validate:fresh` | Passed | Fresh Prisma schema validation |
| `npm.cmd run prisma:generate`; `npm.cmd run prisma:generate:fresh` | Passed | Generated clients for both schema paths |
| `npm.cmd run prisma:migrate:fresh` on empty `healchain_batchd_test` | Applied baseline and M2 lease migration | Disposable PostgreSQL migration test |
| Repeated `npm.cmd run prisma:migrate:fresh`; `npm.cmd run prisma:status:fresh` | No pending migrations; up to date | Migration idempotence/status |
| `npm.cmd exec prisma -- migrate diff --from-url $DATABASE_URL --to-schema-datamodel prisma/fresh/schema.prisma --exit-code` | `No difference detected` | Disposable PostgreSQL schema comparison |
| Fresh migration apply + repeat + schema diff on `healchain_batchd_migration_test` | Applied both migrations; second run no-op; no schema diff | Repeated clean fresh-install validation with transactional M2 migration |
| `npm.cmd run compile` (contracts) | Passed; no pending compilation | Hardhat compile |
| `npm.cmd exec hardhat -- run test/SecurityRemediation.regression.ts` | **19 scenarios, 44 assertions passed** | Simulated-chain contract regression |
| `node --test test/redeployPublisherConfig.test.mjs test/localPublisherSetup.test.mjs test/rewardTiming.test.mjs` | **12 passed, 0 failed** | Isolated deployment configuration fixtures and timing checks |
| `node --check scripts/deploy-blockpublisher-local.mjs; node --check scripts/localPublisherSetup.mjs` | Passed | Deployment helper syntax |
| Python AST parse of receiver, sender, and aggregator main | Passed, 3 files | Python syntax check |
| `git diff --check` | Passed; Git emitted only LF/CRLF normalization warnings | Diff hygiene |

The exact database-backed command used the temporary preload path shown in the table. Initial test setup attempts without the synthetic test bootstrap failed at backend startup because `BACKEND_PUBLISHER_ADDRESS` was absent; these were setup failures, not counted as passing product tests. A candidate test expectation was updated to match the final 404 for unknown task, then the full backend suite passed.

## 9. Remaining issues and limitations

1. Existing databases cannot use the fresh-install migration as an upgrade. Before deploying M2 lease code to an existing database, an operator must review and apply an explicit schema upgrade for the five Task fields. No legacy migration files were changed, and no existing DB state was examined.
2. Full aggregator pytest remains non-green due to the known dense synthetic fixture mismatch. Dense correctness remains unverified/failed per prior T4-A evidence; Batch D did not change dense cryptography.
3. The local deployment helper was tested through isolated fixtures and syntax checks only; it was not executed against Hardhat localhost, Ganache, Sepolia, or another network. Its configured escrow must be owned by the chosen deployer for `setRewardDistributor` to succeed.
4. M2 concurrency uses the database lease and compare-and-set ownership, but external PoS eligibility/stake reads are not in a distributed transaction. Recovery tests use deterministic injected selection. A stale owner cannot complete after its claim is stolen, but a process paused longer than the lease may overlap idempotent derivation/key-delivery work before claim checks stop it.
5. The static internal aggregator bearer token still depends on secure deployment provisioning and transport/network controls. Wallet proofs protect retrieval identity; TLS and network-level isolation were not tested.
6. No full M1–M7 integrated execution or production-readiness assessment was made. No dense aggregation correctness, sparse privacy, NIFE/NDD-FE equivalence, or production security claim follows from these changes.

## 10. Scope confirmation and next validation stage

No production database, production secret, deployment, or live-chain transaction was used. No commit or push was made. No cryptographic construction, FL-client behavior, API payload shape, Solidity contract interface, legacy migration, or protocol version was changed.

The next validation stage should review the existing-database M2 schema rollout, then run the updated local deployment helper against a disposable Hardhat network and execute an isolated aggregator-to-backend candidate/retrieval integration using the same configured internal token and selected aggregator credentials. This report does not declare HealChain production-ready.
