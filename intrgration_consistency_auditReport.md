# HealChain Integrated Regression and Security Consistency Audit

**Assessment: NOT READY TO FREEZE.** Source inspection and retained synthetic regressions show several individual fixes are present, but the integrated M1-M7 path is not verified end to end. In particular, the automated M6 sender is incompatible with the new wallet-auth requirement. The current fresh-install Prisma migration chain also fails at its first migration. Dense aggregation remains incorrect under the tested production functions and must not be described as correct.

This report is read-only analysis. It does not establish which contracts or database schema are deployed in any live environment. No production database or live chain was accessed. No application, schema, migration, test, configuration, or audit-evidence file was changed; this report is the only file added.

## 1. Tests actually executed and retained evidence

### Executed during this audit

| Command | Result |
| --- | --- |
| `C:\Python314\python.exe t4_scoring_harness.py` (from `fl_client/`) | Passed the current production numerical path: finite `[3,4]` and zero gradients accepted; NaN, infinity, and out-of-bound finite values rejected. |
| `C:\Python314\python.exe -m pytest -q tests/test_security_input_validation.py` (from `aggregator/`) | **19 passed.** These exercise valid/invalid P-256 parsers, collector rejection, pre-BSGS rejection, and a valid sparse aggregation result. |
| Actual `quantize_gradients` / `validate_quantized_range` boundary invocation (from `fl_client/`) | `range_validator(int64_min)=False`; `range_validator(-MAX_QUANTIZED_VALUE)=True`; `range_validator(MAX_QUANTIZED_VALUE)=True`. A float32 input at the apparent clamp boundary converted to int64-min and was rejected by the downstream range validator. |
| `npx.cmd hardhat run test/SecurityRemediation.regression.ts` (from `contracts/`) | **Failed before assertions:** `TypeError: Cannot read properties of undefined (reading 'getSigners')` at the harness's `hre.network.connect()` result. |
| `npm.cmd test` (from `contracts/`) | Exit 0, but Hardhat reported "No contracts to compile / No Solidity tests to compile / Running Solidity tests"; it ran no regression cases. This is not evidence that the Solidity fixes passed. |

The int64 boundary command printed:

```text
input= [9223372013568.0, -9223372013568.0]
quantized= [-9223372036854775808, -9223372036854775808]
range_valid= False
range_validator_accepts_int64_min= False
lower_bound_minus_max= True
upper_bound_max= True
```

The `range_validator_accepts_int64_min=False` result means the signed int64 minimum is rejected. The lifecycle checks the returned range flag and raises before encryption/submission. The quantizer itself can produce int64-min at this float32 boundary; correctness depends on the subsequent range guard being retained.

### Existing executed evidence in audit reports / previous Step 5B verification

- `T2Report.md`: actual sparse miner encryption, aggregator decryption and BSGS recovered `[-4,12,3,0,-1]`, matching its independent integer oracle for the listed synthetic fixture. T2-C recorded signed BSGS boundaries, duplicate-index behavior, normalization and singleton-coordinate disclosure. It also records that direct sparse decryption accumulates duplicate indices, while the production collector rejects them before decryption.
- `T3Report.md`: actual signed BSGS vectors, +/-10,000,000,000 bounds and weight-scaled bounds passed the reported fixtures; values just outside the tested bounds raised. The small parallel vector run preserved output order. The report identifies unbounded retained BSGS contexts and P-256 group-order ambiguity for unbounded weights.
- `T4Report.md` T4-A: actual backend and aggregator derivation functions produced the same synthetic `skFE`; sparse aggregation matched `[9,1,-3,-3,0]`; dense point output matched the plaintext points at **0/5 coordinates**. Dense BSGS was correctly skipped after the point-equality check failed.
- The previous Step 5B execution recorded **6/6 wallet replay tests** and **10/10 existing submission-security tests** passing against disposable PostgreSQL, including a successful request through the actual `/aggregator/submit-update` route. That verification also recorded one earlier misconfigured test attempt that loaded `.env.development` and failed because the nonce table was absent; the failed delete affected no rows, and subsequent tests used a temporary working directory and isolated database. These are prior-session results, not tests rerun here.

There is no standalone T1/T1-B report among the root audit reports. The T4-A derivation fixture is durable evidence of exact scalar equality for its synthetic metadata; the T1 fallback/runtime-metadata audit is not fully reconstructible from the retained reports.

## 2. Contract verification

### Confirmed by source inspection

- `contracts/src/BlockPublisher.sol`: `owner` controls `authorizePublisher` and `revokePublisher`; these are separate from `authorizedPublishers`. Both `publishBlock` overloads have `onlyAuthorizedPublisher`; the zero address is rejected on grant/revoke. The explicit-aggregator overload passes the supplied aggregator through to the shared publication routine. The compatibility overload records the authorized caller as aggregator, so callers must use the explicit overload for the normal backend flow.
- Publication records the block and calls `RewardDistribution.markTaskPublished`; that calls `HealChainEscrow.markTaskPublished`. The latter requires `LOCKED` and changes escrow to `PUBLISHED`. A revert in this synchronous call chain reverts the full EVM transaction, including the preceding block-record write.
- `RewardDistribution.revealAccuracy` rejects if `accuracyRevealed[taskID]` is already true before setting state or deadline. `revealScore` rejects a second reveal for the same miner/task. `HealChainEscrow.refundPublisher` requires the deadline to have elapsed and rejects `PUBLISHED` and `COMPLETED`; refunds from a still-locked task before publication remain available after its deadline.
- Reward distribution marks the block distributed and releases escrow through the configured distributor. Escrow transitions to `COMPLETED` when its balance reaches zero.
- The main deployment scripts (`deploy-final-working.mjs`, `deploy-ganache.js`, `deploy-sepolia.js`) require `BACKEND_PUBLISHER_ADDRESS`, authorize it, and retain the deployer as owner. However, `contracts/scripts/redeploy-m6-m7-keep-escrow.mjs` deploys a new `BlockPublisher` and wires the reward distributor without authorizing a publisher. If used, the new contract rejects every publisher. It also writes environment files, so it was not executed.

### Not verified by successful post-fix contract execution

The retained `SecurityRemediation.regression.ts` contains assertions for both overloads, owner separation, zero/revoked publisher behavior, successful escrow publication, duplicate reveal, refund rejection, pre-publication refund, rewards, and failed-handoff rollback. Its attempted Hardhat execution failed before assertions because `ethers` was undefined, and `npm test` executed zero Solidity regression cases. Therefore these post-fix contract behaviors are source-confirmed and test-intended, but **not verified by a successful regression run in this audit**. No live deployment owner, publisher role, handoff wiring, or contract addresses were checked.

### Configuration-dependent reward-window gap

`RewardDistribution.distribute` waits until `blockPublisher.revealDeadline + DISPUTE_GRACE`, while miner score reveals remain valid until `minersRevealDeadline`, set to `accuracyRevealTime + SCORE_REVEAL_WINDOW`. Deployment scripts allow these windows to be configured independently. If `SCORE_REVEAL_WINDOW` exceeds `DISPUTE_GRACE`, and the publisher reveals accuracy near the end of its window, distribution can become callable before the miner reveal deadline; distribution then marks the block distributed and later reveals fail. Defaults set both to one day and avoid this particular gap, but the configuration has no source-level validation requiring a safe relationship.

## 3. Miner and aggregation verification

- `fl_client/src/training/gradient.py` rejects non-finite gradients before normal lifecycle processing. `gradient_l2_norm` independently rejects non-finite values and non-finite computed norms. The current lifecycle calls gradient validation before DGC, then quantization, range validation and scoring. DGC itself does not reject non-finite inputs if called outside that validated lifecycle.
- `MAX_QUANTIZED_VALUE` is `2^63-1`; range checks use comparisons rather than `abs(int64)`, so signed int64-min is rejected without absolute-value overflow. The executed boundary probe showed the float32 clamp edge can convert to int64-min, but the actual lifecycle range check rejects it before encryption.
- `aggregator/src/aggregation/collector.py` validates sparse base masks and ciphertext points with `parse_hex_point`, which checks coordinate parsing/range and the P-256 curve equation. The 19 passing tests confirm malformed/off-curve inputs are rejected by the collector and cannot reach `recover_vector` in the tested `secure_aggregate` path.
- A remaining ingress gap exists in `backend/src/services/trainingService.ts`: its sparse parser checks point *format* only. It can persist syntactically hex but off-curve points. The aggregator collector rejects such rows before BSGS, but the database uniqueness constraint can then prevent that same miner from replacing its invalid submission for the round. This is a confirmed early-validation gap and potential self-denial-of-service; it is not evidence that invalid points reach BSGS through the current collector path.
- Sparse source mathematics is consistent for the tested path: each miner's own plaintext `baseMask` is subtracted from its ciphertext, weighted points are combined by coordinate, the inverse aggregator scalar is applied, missing coordinates are restored as zero, and the fixed-point result is divided by `10^6` then by the sum of integer weights. The T2 and T4-A oracle fixtures matched. This is fixture evidence, not a proof across all vectors, models or dimensions.
- Duplicate indices are rejected by the production collector. The low-level `ndd_fe_decrypt_sparse` still accumulates duplicates when called directly; production flow relies on collector-first ordering. T2-C's recorded collector-path test confirms rejection before decryption.
- No dense-correctness claim is supported. T4-A is a confirmed failure for the actual dense functions and internally consistent synthetic keys: all tested dense points differed from the plaintext oracle.
- The sparse payload exposes coordinate indices, ciphertext points and each miner's base mask to the designated aggregator. T2-C recovered a synthetic coordinate contributed by only one miner. Do not claim the sparse path hides individual updates from that aggregator or has dense FE-equivalent privacy.
- `_validate_aggregation_weights` rejects negative, boolean, malformed and all-zero weights, but has no numeric upper bound. `recover_vector` expands the signed search interval as `B=10^10 * sum(weights)`. The T3-D report derives the safe condition `2B < N` for P-256; no production constraint enforces its derived maximum. The normal backend path was reported to use unit weights and at most 1000 miners, but arbitrary/custom weight provenance is not established. BSGS context tables also remain cached per bound with no eviction, and parallel workers duplicate their caches.

## 4. Backend submission, authentication and compatibility

- `trainingService.submitGradient` normalizes the authenticated wallet and submitted miner address and rejects mismatches; it checks the current task round and registered public key, verifies the existing P-256 miner signature over canonical submission fields, and stores the validated round. The Prisma schema adds `@@unique([taskID, minerAddress, round])`; current-round retrieval filters to `Task.currentRound`, so `round=NULL` legacy rows are not returned as current submissions. New writes use the validated non-null round; the service refuses a new submission when that miner has a legacy null-round row pending review.
- The composite unique constraint is the correct source-level concurrency guard for known rounds. The retained `submissionSecurity.test.ts` concurrent case simulates P2002 in a mock; no retained or current-run test demonstrates concurrent Gradient inserts against PostgreSQL. Thus database uniqueness is present, but an actual concurrent Gradient race is not verified by this audit.
- Step 5B uses random expiring nonces, normalized address/action/resource binding, and conditional `updateMany` consumption. The previous disposable-PostgreSQL tests recorded that concurrent replay allowed one success, wrong-wallet failure did not consume the rightful nonce, and two wallets could authenticate independently. Manual training submission obtains `miner.submit-gradient-trigger` and `aggregator.submit-update` proofs separately; the second proof is relayed by the existing FL service without changing its P-256 signature or sparse payload.
- Wallet authorization proves the signed action/resource, **not the rest of the request body**. A party that obtains an unused signed proof may race the intended request and alter unbound body fields that are not independently validated. Payload binding was explicitly excluded from Step 5B, including for gradient submissions; the miner P-256 signature remains the payload integrity check for that endpoint.
- **Confirmed integration break:** `aggregator/src/backend_iface/sender.py::BackendSender.publish_payload` posts to `/aggregator/publish` with task/model/participant metadata only. It sends no `address`, `message`, or `signature`. `backend/src/api/aggregatorRoutes.ts` now requires those fields and `requireWalletAuth("aggregator.publish")`. Therefore the normal automated aggregator M6 call fails validation before `publishOnChain`; no server-issued nonce/signature is implemented in the aggregator sender. The task-detail frontend has a separate nonce-backed publish path, but it does not establish that the automated aggregator workflow works. This blocks the intended automated M6 transition unless the integration is corrected within an approved scope.

## 5. Database and migration consistency

- `backend/prisma/schema.prisma` represents `Gradient.round` as nullable and defines uniqueness over `(taskID, minerAddress, round)`. PostgreSQL permits multiple `NULL` entries in this unique index while enforcing known rounds.
- `20261213120000_submission_round_identity/migration.sql` retains rows and sets `round=NULL` when the column exists but the unique index does not, then creates the unique index. This avoids inventing historical rounds. In a partial state that already contains valid new non-null rounds but lacks the index, the broad update also nulls those known rounds. The migration cannot distinguish them from the untrusted historical backfill. Recovery must inspect migration history and actual rows before rerunning; no repository recovery guide was found. Do not mark a failed migration as applied without checking exact schema/data state.
- `20261214120000_wallet_auth_nonce/migration.sql` is ordered after Step 5A and defines a unique hash index and a lookup/expiry index. Unlike Step 5A, it has no explicit transaction or idempotent `IF NOT EXISTS` guards. A partial application can leave the table/indexes present while Prisma records failure; rerunning may fail at `CREATE TABLE`. No recovery instructions are present.
- **Confirmed fresh-install defect remains:** the first lexically ordered migration, `20250113120000_add_min_max_miners`, alters `Task`; the migration that creates `Task` is later, `20251222074604_add_enums`. A clean database cannot apply the chain in order without an external baseline/manual schema step. No migration was executed in this audit.

## 6. Cross-component workflow trace

| Transition | Audit result |
| --- | --- |
| Task publication  to  backend task record | Frontend contract call followed by `task.create` nonce-authenticated API call is wired in source. No live chain/database execution. |
| Miner selection  to  training metadata | Source routes/selection and deterministic metadata path exist. T4-A proves matching backend/aggregator derivation for one synthetic fixture; no live DB metadata trace. The aggregator has an environment fallback after derivation exceptions and outside metadata mode. |
| Local training  to  compression/encryption | Current finite-gradient checks and existing sparse encryptor call flow are present. Model architecture/parameter-order agreement, real dataset path and one shared run were not verified. |
| Submission  to  backend  to  collection | Identity, P-256 signature, round, and database uniqueness controls are present. Prior Step 5B isolated route test succeeded. Backend still stores lexically valid off-curve points before aggregator rejection. |
| Collection  to  sparse aggregation  to  evaluation | Collector point validation and sparse fixtures passed; no full live model evaluation or round-reset execution. Sparse singleton disclosure remains. |
| Candidate  to  M6 publication | **Automated transition is broken by Step 5B auth mismatch** between `BackendSender` and `/aggregator/publish`. `redeploy-m6-m7-keep-escrow.mjs` also omits publisher authorization for its newly deployed `BlockPublisher`. |
| Publication  to  accuracy/score reveal  to  rewards | Contract source has the required guards and escrow transitions, but the post-fix Hardhat regression did not execute successfully and no live deployment was checked. Reward-window configuration relationship is not enforced. |

Backend and chain state are separate. `publishOnChain` submits the transaction, verifies chain metadata, then updates Prisma task status and `publishTx`; the DB update is not atomic with the chain. Its retry path can detect a matching already-published block and repair the DB mirror, but without a retry temporary/permanent divergence is possible. No deployed-chain or DB comparison was made.

## 7. Confirmed remaining issues and manuscript blockers

1. **Restore the automated M6 authentication path.** The aggregator sender and backend publication route currently disagree on required proof fields; this is a workflow blocker.
2. **Repair fresh-install migration ordering and document safe failed-migration recovery.** Review the Step 5A partial-state update behavior and make Step 5B migration recovery safe before production migration.
3. **Do not claim dense aggregation correctness.** The tested actual dense decryptor failed plaintext point equality at all tested coordinates.
4. **Do not claim sparse individual-update confidentiality from the designated aggregator.** The payload exposes base masks and a singleton coordinate was recovered in synthetic tests.
5. **Remove or mathematically qualify claims that NIFE and NDD-FE are equivalent.** A construction/security comparison is absent.
6. **Address or disclose plaintext `skFE` logging** at `aggregator/src/state/key_manager.py:285`; the current log includes the scalar value. Reassess fallback behavior because a derivation exception can switch to `FE_FUNCTION_KEY` without matching it to the derived scalar.
7. **Enforce/report supported aggregation-weight limits** and account for BSGS cache growth and P-256 signed-interval ambiguity. Do not imply arbitrary weights are safe.
8. **Link contribution scores to actual updates or narrow the claim.** The miner's committed norm is not independently checked against the encrypted gradient; signature/commitment alone does not prove that relationship.
9. **Complete contract regression execution in a compatible Hardhat setup**, and validate the score-reveal/dispute-grace configuration relationship before treating M7 timing as generally safe.
10. **Describe backend database state and on-chain state as separate**, and do not claim a completed reproducible end-to-end run without one.

## 8. Unverified assumptions and freeze decision

Not verified: deployed contract bytecode/addresses and owner/publisher signer match; production DB migration state; historical records under migration recovery; live task/miner metadata consistency; the configured FE fallback path; real weight provenance; actual model architecture and parameter ordering; live aggregator publication; M7 behavior on deployed contracts; and full M1-M7 execution.

**Freeze decision: No.** The M6 break, fresh-install migration failure, incomplete post-fix contract test execution, sensitive scalar logging, and unresolved cryptographic/privacy limitations prevent freezing the implementation for manuscript-backed claims. No end-to-end success is claimed.
