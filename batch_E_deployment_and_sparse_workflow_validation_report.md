# Batch E — Deployment and Supported-Workflow Validation Report

**Validation date:** 2026-12-14  
**Audited HEAD:** `39caac7cf991777e61958a65b86a313d686dde88` (`main`, `39caac7 batchD`)  
**Final recommendation:** **C — Not ready to freeze**

## 1. Scope and evidence

The current source and the Batch B, Batch C, Batch D, migration-strategy, and fresh-install baseline reports were inspected. The starting tree was clean at the audited HEAD. No production source, test, schema, migration, dependency, deployment configuration, or environment file was changed. This report is the only repository file created for Batch E. Temporary databases, app processes, test fixtures, copied deployment helper, and the Hardhat node were isolated under the operating system temporary directory; no production database, production secret, live chain, or persistent network was accessed.

Evidence labels used below:

- **Source inspection:** behavior traced from checked-in source.
- **Disposable PostgreSQL:** actual PostgreSQL DDL and Prisma readback against a temporary local cluster.
- **Local simulated chain:** actual contracts/helper against a disposable Hardhat node.
- **HTTP integration:** actual backend Express routes, authentication middleware, Prisma, and local Hardhat chain; aggregator Python processes used actual receiver/sender classes.
- **Cryptographic execution:** actual miner encryption, aggregator validation/decryption/recovery, compared to a separate plaintext oracle.

No complete M1–M7 run with the training model and dataset was performed. Consequently, the results below do not establish an end-to-end experiment or production readiness.

## 2. Results summary

| Validation | Result | Evidence | Remaining limitation |
|---|---|---|---|
| E1 M2 lease migration against representative pre-D schema | **Partial pass** | Disposable PostgreSQL and Prisma | Successful one-time upgrade and data preservation; migration SQL is not idempotent and partial-schema recovery was not proven safe. No existing installation was accessed. |
| E2 local BlockPublisher deployment helper | **Pass with operational caveat** | Actual helper and contracts on local Hardhat | Correct setup/readback and publication verified. A wrong-owner escrow caused failure after contract deployments, leaving orphaned contracts on the disposable chain. |
| E3 backend/aggregator integration | **Fail / partial** | Actual HTTP, PostgreSQL, Python sender/receiver, Hardhat | Actual `BackendReceiver.fetch_submissions()` receives HTTP 401 because its signature header lacks `0x`. Diagnostic prefixed request succeeded; checked-in receiver was not changed. |
| E4 sparse supported workflow and dense exclusion | **Partial** | Actual crypto oracle plus source trace | Sparse arithmetic matched the oracle, but the normal receiver path is blocked. Collector still accepts legacy dense records, so dense is conditionally reachable. |
| E5 regression suites | **Partial** | Backend DB tests, Python suite, Hardhat suites, FL validation | Backend and contract suites passed; aggregator suite has one known dense test failure. The actual receiver-to-backend signature-prefix incompatibility is outside the existing passing tests. |

## 3. E1 — Existing-schema M2 lease upgrade

### Procedure

The fresh Prisma schema and the actual M2 migration were used with a disposable PostgreSQL cluster. A fresh schema was created, then only the five M2 lease columns were removed to model a pre-Batch-D database. A representative Task and Miner were inserted before applying the checked-in SQL at `backend/prisma/fresh/migrations/20261214150000_m2_finalization_lease/migration.sql`.

That migration wraps `ALTER TABLE "Task" ADD COLUMN ...` for the five lease fields in `BEGIN`/`COMMIT`. PostgreSQL applied it successfully. The pre-existing Task state (`AGGREGATING`, selected aggregator, round 7) and verified Miner row remained intact. The new nullable claim/lease/failure fields were null and `finalizationAttempts` defaulted to 0. The generated Prisma client read the preserved state. Prisma schema diff reported `No difference detected`.

### Repeat and recovery behavior

Reapplying the SQL failed with PostgreSQL `column "finalizationClaimId" ... already exists` (psql exit status 3). The enclosing transaction rolled back; a subsequent schema diff still reported no difference. Therefore the SQL is **not idempotent**, though this tested full-schema repeat failed without additional schema damage.

This does not establish safe recovery from a partially applied migration or from an installation whose columns have unexpected types/defaults. Do not blindly rerun or make the DDL conditional without inspecting catalog definitions. A safe operator procedure must first establish the exact schema and migration-history state, preserve backups, and repair only the identified state. The test did not use `_prisma_migrations`, run `migrate resolve`, or touch an existing installation.

**Commands/checks executed:** temporary PostgreSQL initialization/start; Prisma fresh-path migration into a new disposable database; catalog alteration to model pre-D; insertion/readback of synthetic Task and Miner; application of the checked-in migration SQL with `psql`; generated-client readback; `prisma migrate diff --from-schema-datasource prisma/fresh/schema.prisma --to-schema-datamodel prisma/fresh/schema.prisma --exit-code`; second SQL application; post-failure diff. The disposable database connection string and credentials are intentionally omitted.

## 4. E2 — Local BlockPublisher deployment helper

The actual `contracts/scripts/deploy-blockpublisher-local.mjs` and its established configuration helpers were copied byte-for-byte to a temporary workspace with the built artifacts; the helper was run against a fresh local Hardhat node. Its environment-file writes were redirected to temporary backend/frontend directories. No deployment script was run against a real network.

With valid synthetic local configuration, the helper deployed and configured BlockPublisher and RewardDistribution, set the escrow/reward-distributor relationships, authorized the configured backend publisher, and read back the owner and role/configuration values. Readbacks confirmed that the deployer remained BlockPublisher owner, the publisher authorization matched the configured backend address, and the RewardDistribution references matched the deployed contracts. The authorized publisher successfully used the explicit-aggregator publication overload; an unauthorized account was rejected; the corresponding escrow state became `PUBLISHED`.

Missing, malformed, and zero backend-publisher addresses failed closed. Missing/malformed/zero escrow configuration also failed closed. A wrong-owner escrow test failed during escrow handoff, as expected. Because contracts had already been deployed before that handoff, two deployed contracts remained orphaned on that disposable chain; the temporary backend environment-file hash did not change. The helper cannot roll back already mined deployments. A first run with instant automining also encountered a local Hardhat nonce-cache error (`Nonce too low`); rerunning with interval mining in the disposable node succeeded. This is a harness/runtime operational caveat, not evidence that a real network deployment was attempted.

The existing isolated setup/configuration fixtures also passed **12/12** tests (`test/redeployPublisherConfig.test.mjs`, `test/localPublisherSetup.test.mjs`, `test/rewardTiming.test.mjs`).

## 5. E3 — Actual backend/aggregator HTTP integration

### Submission retrieval blocker

The actual aggregator receiver implementation is at `aggregator/src/backend_iface/receiver.py:367-371`. `_wallet_auth_headers` signs the message and emits `signature.hex()` as `X-Wallet-Signature`; this value has no `0x` prefix. The backend middleware at `backend/src/middleware/auth.ts:87` passes the header to ethers `verifyMessage(message, signature)`. The actual `BackendReceiver.fetch_submissions()` request reached the backend and was rejected with **HTTP 401** before submission retrieval.

A diagnostic request with the same action/resource-bound nonce and the same EIP-191 signature represented with a `0x` prefix returned HTTP 200 for both submission metadata and the sparse ciphertext route. This isolates the interoperability error to the signature representation. It does not count as a successful run of the checked-in receiver. No source fix was made under this validation task.

The disposable database contained two synthetic miners and actual sparse submissions generated in a separate FL-client Python process with the actual `encrypt_update()` and miner signing functions. For the diagnostic request, the actual backend returned two rows and the sparse ciphertext. The receiver’s checked-in path nevertheless remains unable to retrieve them due to the 401.

### Candidate, feedback, and M6 publication

Against the same disposable backend database and local Hardhat chain, the actual Python `BackendSender` and backend routes were exercised:

- Candidate request without internal bearer token: HTTP 401.
- Invalid internal token: HTTP 401.
- Invalid candidate signature: HTTP 401.
- Wrong round: HTTP 409.
- Valid selected-aggregator candidate: accepted.
- Identical valid retry: accepted idempotently.
- Conflicting candidate: HTTP 409.
- Actual signed miner feedback was accepted and verified by the actual receiver feedback collector; one valid vote out of two met the current `ceil(n/2)` majority threshold.
- `BackendSender.publish_payload()` obtained a fresh scoped wallet nonce/signature; the backend publication route reached `publisherService.publishOnChain()` and completed against the local Hardhat chain.

Readback showed Task status `REVEAL_OPEN`, current round 1, a publication transaction marker, a round-1 Block row, two Gradient rows, and one Verification row. On chain, the task block existed with the expected synthetic accuracy and escrow was `PUBLISHED`.

This demonstrates candidate/M5/M6 behavior under isolated conditions, not the full aggregator run: the ordinary receiver submission retrieval failed first, so the successful M6 exercise used separately prepared fixture inputs and candidate flow. The diagnostic fixed-header request only established backend retrieval behavior; it did not alter or invoke the broken receiver implementation successfully.

## 6. E4 — Sparse oracle and format reachability

### Sparse numerical execution

The actual miner encryption function created a synthetic four-coordinate sparse fixture. The independent plaintext oracle used vectors `[100, 0, -200, 0]` and `[-50, 150, 0, 0]`, with integer weights `[1, 1]`.

| Coordinate | Plaintext weighted integer oracle | Actual aggregator recovery (normalized) | Expected normalized value | Match |
|---:|---:|---:|---:|---|
| 0 | 50 | 0.000025 | 0.000025 | Yes |
| 1 | 150 | 0.000075 | 0.000075 | Yes |
| 2 | -200 | -0.0001 | -0.0001 | Yes |
| 3 | 0 (absent from both sparse updates) | 0.0 | 0.0 | Yes |

The actual `encrypt_update()` generated the encrypted sparse payloads. The actual aggregator collector validated signatures and sparse structure; the actual sparse `secure_aggregate` path performed mask removal, weighted point aggregation, BSGS recovery and normalization. Exact normalized vector equality with the independently computed oracle was true. This was a direct cryptographic fixture test, not a successful receiver-to-aggregator end-to-end run, since the actual receiver encountered HTTP 401.

### Dense mode is not proven unreachable

The backend parser requires `ciphertext.format === "sparse"` for newly submitted standard submissions (`backend/src/services/trainingService.ts:61-62`), and the FL-client lifecycle constructs sparse payloads (`fl_client/src/tasks/lifecycle.py:300-328`). However, `aggregator/src/aggregation/collector.py:155-197` explicitly normalizes non-sparse inputs as legacy dense, and `aggregator/src/aggregation/aggregator.py:97-110` dispatches records marked/defaulted as dense to `_secure_aggregate_dense`.

Accordingly, source supports this narrower claim: **new standard submissions through the current backend path are required to be sparse**. It does **not** support the stronger claim that dense aggregation is unreachable in production. Existing/legacy database records or data admitted through another path can still enter the dense dispatch if retrieved for a task. No existing production database was inspected, so actual presence of such rows is unknown. Dense aggregation remains subject to the prior T4-A failed plaintext-equivalence finding (0/5); this Batch E work did not change or invalidate that result.

Sparse payloads expose their sparse indices, ciphertext points, and base mask to the designated aggregator. A coordinate contributed by only one participant may therefore disclose that participant’s coordinate to that aggregator after mask removal. The arithmetic test is a correctness result, not a confidentiality proof.

## 7. E5 — Regression commands and results

| Command/check | Result |
|---|---|
| `npm.cmd exec tsc -- --noEmit` from `backend/` | Passed (exit 0). |
| `node --import file:///C:/repos/healchain/backend/node_modules/tsx/dist/loader.mjs --test C:/repos/healchain/backend/test/*.test.ts` with explicit `NODE_ENV=test` and disposable PostgreSQL `DATABASE_URL` | **46/46 passed.** This includes candidate security, M2 recovery, M6 auth, publisher identity, point validation, submission identity/round/duplicate, participant consistency, nonce replay concurrency, and retrieval security. The test simulating unique-conflict behavior with P2002 is not a concurrent real PostgreSQL uniqueness race test. |
| `C:\Python314\python.exe -m pytest -q` from `aggregator/` | **64 passed, 1 failed, 4 warnings.** Failure: `scripts/test_crypto.py::test_ndd_fe_pipeline`, `ValueError: Invalid ciphertext format` in legacy dense test input. This is the already documented dense pipeline failure and is outside the sparse path exercised above. |
| `C:\Python314\python.exe -B t4_scoring_harness.py` from `fl_client/` | Passed: finite and zero values accepted; NaN, positive infinity, and too-large finite values rejected; int64 max/min boundary probe behaved as expected. |
| `npm.cmd run compile` from `contracts/` | Passed (exit 0); Hardhat 3.1.0 reported no contracts requiring compilation. |
| `npm.cmd exec hardhat -- run test/SecurityRemediation.regression.ts` from `contracts/` | Passed: 19 scenarios / 44 assertions, including publication authorization, duplicate reveal, refund-after-publication, reward distribution, pre-publication refund, and failed handoff rollback. |
| `node --test test/redeployPublisherConfig.test.mjs test/localPublisherSetup.test.mjs test/rewardTiming.test.mjs` in `contracts/` | **12/12 passed.** |
| `git diff --check` before report creation | Passed (no output). |

The first backend suite invocation lacked an explicit process-level disposable `DATABASE_URL`; a test guard failed during setup. The corrected invocation above passed. This initial setup error was not counted as a product test pass. No test failure was suppressed or rewritten.

## 8. Workflow trace and inconsistencies

The tested source flow is: FL-client creates and signs sparse ciphertext → backend validates/persists → aggregator receiver retrieves → collector verifies → sparse aggregation and BSGS → model update/evaluation → signed candidate → backend candidate validation and feedback gate → publisher route and contract publication → reveal/reward lifecycle.

Batch E established sparse encryption/aggregation arithmetic and candidate/M5/M6 publication components separately. It did not establish the whole path because the current receiver cannot authenticate its submission retrieval request. Model evaluation and the complete `HealChainAggregator.run()` were not executed against a real task model/dataset. Dense compatibility also remains a concern for legacy data. No claim is made that cross-service state transitions are globally atomic; database, in-memory aggregator and EVM writes remain distinct systems.

## 9. Confirmed issues and unresolved assumptions

1. **Confirmed integration defect:** the checked-in aggregator receiver omits `0x` from its EIP-191 signature header, while the backend ethers verifier expects a parseable prefixed signature. Actual receiver request returned 401. This blocks normal M4 submission retrieval until corrected and covered by a cross-language test.
2. **Confirmed conditional dense reachability:** collector and aggregation dispatcher retain a legacy dense route. No live data was read to establish whether current production rows can enter it. Since dense has an unresolved prior correctness failure, do not claim the deployment is sparse-only until legacy inputs are rejected at the appropriate trusted boundary or their absence is verified and maintained.
3. **Migration limitation:** the tested M2 migration succeeds on the representative complete pre-D schema and preserves rows, but repeated/partial-state behavior is not idempotent. Existing database and migration-history recovery remain unverified.
4. **Deployment helper partial failure:** post-deployment ownership/handoff errors can leave already deployed contracts behind. The local helper fails explicitly and leaves environment files unchanged in the tested wrong-owner case, but cleanup/reattempt procedure is operationally necessary.
5. **Unverified complete workflow:** no full task lifecycle with dataset/model artifacts, concurrent production services, persistent contract deployment, or existing database was exercised.

## 10. Final decision

**C — Not ready to freeze.** The actual M4 receiver-to-backend authentication incompatibility blocks the supported sparse retrieval path. In addition, legacy dense submissions remain accepted by source and dense correctness is unresolved. The sparse arithmetic, candidate checks, M5 feedback, and local M6 publication tests are useful partial evidence, but they do not override these blockers or prove an integrated M1–M7 execution.

Before reconsidering freeze, correct and cross-test the receiver signature encoding against the backend verifier, establish that dense records cannot reach the supported production route (or provide separate valid dense correctness evidence), then rerun the integrated receiver → collector → sparse aggregation → candidate → M6 path. Keep migration recovery and post-deployment partial-failure procedures explicit for operators.

## 11. Resource and change confirmation

- Repository source, tests, schemas, migrations, dependencies, deployment configuration, and environment files: **not modified**.
- Repository file created: `batch_E_deployment_and_sparse_workflow_validation_report.md` only.
- Temporary disposable PostgreSQL, local backend runtime, copied helper workspace, and Hardhat node: used only for local validation; backend and Hardhat processes were stopped, and PostgreSQL reported no server running at cleanup.
- Production database, production secrets, live chain, real deployment, blockchain transaction to an external network, commit, and push: **not used**.
