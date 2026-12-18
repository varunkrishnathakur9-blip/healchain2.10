# HealChain Incentive Redesign Implementation Report

**Date:** 2026-12-18

**Starting HEAD:** `762a27b728b485a63cf8f0324b6d71b083130320`

**Final HEAD:** unchanged; no commit was created.
**Final classification:** **PARTIALLY IMPLEMENTED**

## 1. Executive summary

An opt-in incentive-v2 path was added for `nife_p256_coord_v2` tasks. It binds the miner's existing score value to the canonical encrypted sparse-update digest, binds that commitment to task/session/chain/miner data, records the approved accepted set at publication, and caps revealed scores at the median of valid reveals before reward distribution. Legacy incentive version 1 remains the default and its reveal/distribution branch is retained.

The Python, TypeScript and Solidity commitment implementations agree on a deterministic vector. An in-process Hardhat run deployed the actual compiled contracts and passed 60 counted assertions. Python NIFE v2 and aggregator suites passed as recorded below. An additive Prisma migration was applied and schema-compared against a disposable local database.

This does **not** complete the requested lifecycle. No actual FL training run, publisher enrollment UX, or single integrated M1–M7 task was executed. The full NIFE integration's three-FL-client HTTP/PostgreSQL case was environment-gated and skipped. Frontend type/lint checks fail on existing project diagnostics, Prisma client generation failed with Windows `EPERM`, and no full frontend build was attempted. No formal security proof, score-truthfulness check, or general collusion resistance is established.

## 2. Starting state and preservation

The implementation started from an existing in-progress working tree; this work preserved it and made no commit, push, deployment, or external transaction. A user-owned change to `backend/.env.development` was present and was preserved. Its contents are intentionally omitted here. Do not copy environment-file values into reports or logs.

`git diff --check` completed successfully. Git emitted line-ending conversion warnings for existing modified files. The workspace reported zero free bytes on `C:` during validation, so no dependency installation, additional database cluster, or large frontend build was attempted. A separate checkpoint archive was not created; the working tree and Git diff remain the recovery baseline. No reset, clean, or overwrite operation was performed.

## 3. Incentive-v2 design and source changes

### 3.1 Score value and commitment

The FL-client retains its existing quantized-gradient L2 score calculation and `10^6` precision. For v2, it first creates the actual sparse point payload, computes `payloadHash = SHA-256(canonical_json(ciphertext_payload))`, then calculates the v2 score commitment. The transport envelope is checked to carry the same payload digest; the envelope hash is distinct. The commitment does not feed back into the ciphertext digest.

The commitment is Keccak-256 over Solidity `abi.encode` with these fields and order: domain hash, version, chain ID, RewardDistribution address, task ID, round, session UUID, miner address, accepted payload hash, unsigned score, and nonce. The domain is `keccak256("HealChain/score-update-commitment/v2")`. The encoded score is bounded to `uint128`. The FL-client stores the exact reveal material locally. No score recomputation is performed by the contract; binding a value to an encrypted update does not prove that it is the true update norm.

### 3.2 Settlement and payout

For the miners in the on-chain accepted set that make valid reveals, the contract sorts raw scores and freezes a median cap after both configured windows close. Odd-set median is the middle value; even-set median uses floor of the mean of the two middle values. Each valid revealer's effective score is `min(rawScore, median)`. Unrevealed participants have effective score zero and are excluded from the median. Invalid reveals revert and are excluded. The frozen denominator and pool are used for distribution.

The configured aggregator cut is computed from the escrowed reward pool. When total effective score is zero, the full pool is refunded to the publisher. Otherwise each miner receives a floor-proportional share and integer-division residue goes to the aggregator. Escrow release and contract completion occur in the same EVM transaction. Version-1 tasks use the existing legacy distribution logic.

### 3.3 Accepted-set and protocol gating

`Task.incentiveVersion` defaults to 1; version 2 is accepted only with `nife_p256_coord_v2` and a maximum of 64 accepted participants. M6 validates the publisher's approval of the final manifest and binds aligned miners, commitments, payload hashes, round, session, manifest hash and accepted-set root through `publishBlockV2`. The contract relies on the authorized backend publisher to submit backend-verified publisher approval; it does not verify the TP signature itself.

The frontend now exposes explicit protocol/incentive selection and displays on-chain v2 settlement information. Publisher key enrollment, session/descriptor construction, and final-manifest approval remain operator-mediated; the frontend does not handle the publisher P-256 private key.

## 4. Cross-language commitment verification

The actual helpers are:

- Python: `nife_protocol_v2/incentive.py`.
- TypeScript: `backend/src/crypto/incentiveCommitment.ts`.
- Solidity: `RewardDistribution.computeScoreCommitment`.

All produced the same fixture commitment:

```text
0xdf87564e8880bb4957913bac9b999d99483c94530e73070a1e1043bd00d63c12
```

Python mutation tests altered chain, contract, task, round, session, miner, payload digest, score, and nonce independently; the corresponding commitments changed. The TypeScript verification script checked the shared vector and mutation cases. Solidity computed the same value in the local contract harness. These are interoperability/correctness tests, not a cryptographic proof.

## 5. Contract execution and score-inflation experiments

Command from `contracts/`:

```powershell
npx.cmd hardhat run scripts/incentive-v2-regression.ts
```

**Latest result:** exit 0, `PASS`, 60 counted assertions, in-process chain ID 31337. The harness exercised actual compiled contracts, including commitment substitutions, wrong task/round/session/miner/payload/chain/contract bindings, duplicate and unauthorized publication/reveal cases, invalid reveal exclusion, settlement, and a 64-participant set. It is a local simulated-chain run, not a deployment.

Selected actual results:

| Scenario | Observed contract result |
|---|---|
| Five participants, one score inflated from 100 to 10,000 | Median 100; all effective scores 100; attacker's miner-pool payout 0.18 ETH, unchanged from 1x |
| Scores `[20,40,60,80,1000]` | Median cap 60; effective scores `[20,40,60,60,60]` |
| One valid revealer | Reveal count 1; median cap equals that valid score |
| Two valid revealers scoring 10 and 40 | Floor median 25 |
| Zero valid/effective total | Full 1 ETH fixture escrow refunded to publisher |
| Maximum score `2^128-1` | Accepted by the supported encoding and settled |
| 64 participants | Finalized median 32; effective total 1552 in fixture |
| Three colluders among five, each reporting 10,000 against two reports of 100 | Median 10,000; group received 99.33% of the miner pool |

Single-reporter factors 1x, 2x, 5x, 10x, 50x and 100x were executed. The capped attacker payout stayed at 0.18 ETH; the uncapped proportional allocation reference at 100x was 0.865384615384615384 ETH. The three-of-five result demonstrates the median's collusion limitation: this is not a Byzantine or general collusion-resistant reward mechanism.

Latest measured gas from the same local run:

| Operation | Gas |
|---|---:|
| Publish accepted set for 5 | 699,017 |
| Five reveals total | 752,502 |
| Finalize 5 | 376,252 |
| Distribute 5 | 246,970 |
| Publish accepted set for 64 | 5,634,141 |
| One reveal | 144,804 |
| 64 reveals average | 435,916 |
| Finalize 64 | 2,204,218 |
| Distribute 64 | 1,401,641 |

These are fixture measurements on the local Hardhat network. They are not gas guarantees for target chains.

The script wrote `experimentation_and_result_Analysis/experimentation_results/incentive_v2_contract_regression.json` (ignored local measurement output). `npm.cmd test` returned success but ran no visible test assertions; the direct `npx.cmd hardhat test test/IncentiveV2.test.ts` invocation failed with Hardhat HHE1200 because no TypeScript test runner is configured. Do not count either command as the passing regression. The executed evidence is the direct script above.

## 6. Python, aggregator, backend and schema checks

| Command | Working directory | Result |
|---|---|---|
| `C:\Python314\python.exe -m pytest tests\nife_v2 -q` | repository root | 27 passed, 1 environment-gated skip |
| `C:\Python314\python.exe -m pytest tests\nife_v2\test_incentive_commitment.py -q` | repository root | 17 passed |
| `C:\Python314\python.exe -m pytest tests\test_fl_client_validation.py -q` | repository root | 12 passed |
| `C:\Python314\python.exe -m pytest tests -q` | `aggregator/` | 68 passed |
| `C:\Python314\python.exe -m pytest scripts\test_crypto.py::test_ndd_fe_pipeline -q` | `aggregator/` | 1 failed: legacy dense test raises `ValueError: Invalid ciphertext format` in `ndd_fe_decrypt` |
| `C:\Python314\python.exe -m py_compile fl_client\src\crypto\nife_v2.py nife_protocol_v2\incentive.py tp_client\authority.py aggregator\src\crypto\nife_v2.py` | repository root | exit 0 |
| `npx.cmd tsx scripts/verifyIncentiveCommitment.ts` | `backend/` | exit 0; shared vector/mutation checks passed |
| `npx.cmd tsc --noEmit` | `backend/` | exit 0 |
| `npx.cmd prisma validate --schema=prisma/schema.prisma` | `backend/` | passed |
| `npx.cmd prisma validate --schema=prisma/fresh/schema.prisma` | `backend/` | passed |

The Python commitment unit module reported 17 passed. The existing NIFE v2 M2/M4 synthetic integration compared raw recovered values `[60, 260, 25, -30]` with its independent weighted plaintext oracle and observed normalized maximum absolute error `0.0`; it is component/integration evidence from synthetic inputs, not a full trained lifecycle. The one skipped v2 test is the actual HTTP/PostgreSQL/three-FL-client integration gate and was not run because its explicit test database URL and TensorFlow training dependency were unavailable.

The known dense test remains a failure, consistent with the earlier dense plaintext-equivalence audit (0/5 coordinates). Dense aggregation is not supported by this report and was not repaired.

Both canonical and fresh Prisma schemas validate. Additive migration `20261218120000_incentive_v2` exists in both paths. It was applied only to disposable local database `healchain_nifev2_local_20261218`; repeat `migrate deploy` reported no pending migration, and `migrate diff` reported an empty migration. No production database was accessed. Existing-database migration recovery and legacy migration-chain safety were not established by this work.

Prisma client generation was attempted and failed with Windows `EPERM` while renaming the query-engine DLL. No unrelated process was terminated. No frontend build or full backend test suite was run.

At final cleanup, a read-only listener check found no process listening on local PostgreSQL port 5432. No process was stopped or terminated.

## 7. FL-client lifecycle, operator workflow and frontend

The code path adds the v2 option to the existing FL task lifecycle, computes the ciphertext digest before the score commitment, and persists the exact score/nonce/commitment for later reveal. A targeted defect was corrected: the miner wrapper had looked for `payloadHash` on the plaintext point object before envelope creation. It now hashes the canonical payload independently and asserts the envelope has the identical digest. The targeted authority/aggregator regression ran as part of the NIFE suite.

No genuine local training was executed. The available Python 3.14 runtime lacked TensorFlow and h5py, the expected training dataset was not available as a verified local fixture, and `C:` had zero free bytes. No synthetic images were misrepresented as ChestXRay data. Consequently, model parameter order, real gradient extraction, DGC behavior, contribution score and training-to-submission behavior were not newly verified by a real training run.

The TP-client CLI and operator instructions describe publisher key generation/enrollment, descriptor/session construction, publisher approvals and accepted-set approval. The browser supports explicit protocol/incentive selection and reward status/reveal display, but it does not execute the full publisher enrollment/session approval workflow. This remains an operational integration gap.

Frontend commands run:

```powershell
npx.cmd tsc --noEmit --incremental false --target ES2020
npx.cmd eslint src/hooks/useContract.ts src/components/forms/ScoreRevealForm.tsx src/app/rewards/page.tsx src/lib/contracts.ts
```

Both exited 1. TypeScript reported existing project diagnostics in provider/wagmi setup, reward page address typing, task page boolean typing, unsupported Badge variants, test matcher declarations, legacy form error handling, and hook options. ESLint reported 44 `no-explicit-any` errors and 3 unused-import warnings across the selected existing UI files. The frontend build was not attempted because the filesystem reported zero free bytes. No unrelated frontend lint/type cleanup was done. As these commands were not clean before/after-comparable baseline runs, this report does not claim the v2 UI is frontend-build verified.

## 8. Scope inventory

Files in the incentive-v2 implementation/delivery working tree:

- Root documents: `AGENTS.md`, `README.md`, `NIFE_PROTOCOL_V2.md`, `NIFE_REDESIGN_IMPLEMENTATION_REPORT.md`, new `INCENTIVE_MECHANISM_V2.md`, and this report.
- Contracts: `contracts/src/BlockPublisher.sol`, `contracts/src/RewardDistribution.sol`, `contracts/scripts/incentive-v2-regression.ts`, `contracts/test/IncentiveV2.test.ts`.
- Shared commitment: new `nife_protocol_v2/incentive.py`, `tests/nife_v2/test_incentive_commitment.py`.
- FL-client: `fl_client/src/crypto/nife_v2.py`, `fl_client/src/state/local_store.py`, `fl_client/src/tasks/lifecycle.py`.
- TP-client: `tp_client/authority.py`.
- Aggregator: `aggregator/src/backend_iface/sender.py`, `aggregator/src/crypto/nife_v2.py`, `aggregator/src/main.py`.
- Backend schema/API/services/contracts: `backend/prisma/schema.prisma`, `backend/prisma/fresh/schema.prisma`, both new `20261218120000_incentive_v2/migration.sql` paths, `backend/src/api/aggregatorRoutes.ts`, `backend/src/api/taskRoutes.ts`, `backend/src/contracts/blockPublisher.ts`, `backend/src/contracts/rewardDistribution.ts`, `backend/src/crypto/incentiveCommitment.ts`, `backend/src/services/nifeV2Service.ts`, `backend/src/services/publisherService.ts`, `backend/src/services/rewardService.ts`, `backend/src/services/taskService.ts`, `backend/scripts/verifyIncentiveCommitment.ts`.
- Frontend: `frontend/src/app/rewards/page.tsx`, `frontend/src/components/forms/PublishTaskForm.tsx`, `frontend/src/components/forms/ScoreRevealForm.tsx`, `frontend/src/hooks/useContract.ts`, `frontend/src/lib/contracts.ts`.

`backend/.env.development` also appears modified in the working tree but was a pre-existing user change and was preserved; it is not part of this implementation and its values are not reproduced. No FL-client cryptographic algorithm, key derivation, curve, serialization format or protocol payload version was redesigned by the incentive change. The payload digest integration correction preserves the existing wire schema.

## 9. Commands and evidence classification

From repository root:

```powershell
C:\Python314\python.exe -m pytest tests\nife_v2 -q
C:\Python314\python.exe -m pytest tests\test_fl_client_validation.py -q
C:\Python314\python.exe -m py_compile fl_client\src\crypto\nife_v2.py nife_protocol_v2\incentive.py tp_client\authority.py aggregator\src\crypto\nife_v2.py
git -c safe.directory=C:/repos/healchain diff --check
```

From `aggregator/`:

```powershell
C:\Python314\python.exe -m pytest tests -q
C:\Python314\python.exe -m pytest scripts\test_crypto.py::test_ndd_fe_pipeline -q
```

From `backend/`:

```powershell
npx.cmd tsx scripts/verifyIncentiveCommitment.ts
npx.cmd tsc --noEmit
npx.cmd prisma validate --schema=prisma/schema.prisma
npx.cmd prisma validate --schema=prisma/fresh/schema.prisma
npx.cmd prisma migrate status --schema=prisma/fresh/schema.prisma
npx.cmd prisma migrate deploy --schema=prisma/fresh/schema.prisma
npx.cmd prisma migrate diff --from-url $env:DATABASE_URL --to-schema-datamodel prisma/fresh/schema.prisma --script
npx.cmd prisma generate --schema=prisma/fresh/schema.prisma
```

From `contracts/`:

```powershell
npm.cmd run compile
npx.cmd hardhat run scripts/incentive-v2-regression.ts
npm.cmd test
npx.cmd hardhat test test/IncentiveV2.test.ts
```

The commands above represent the executed checks from this work; results and failures are recorded in Sections 5–8. Evidence types are: Python unit/component tests; local HTTP/Prisma synthetic integration; actual compiled contract execution on in-process Hardhat; disposable PostgreSQL migration/schema validation; source inspection; and compile/type checks. No persistent-chain deployment, live transaction, production database, or real training run occurred.

## 10. Remaining limitations and next steps

1. Finish a real, bounded local FL-client training smoke test with supported TensorFlow and a clearly synthetic image dataset, then verify model dimension/order and signed submission.
2. Build a reproducible publisher operator enrollment/session/approval workflow and complete the corresponding frontend status experience without moving private keys or NIFE operations into the browser.
3. Run one integrated disposable M1–M7 task using actual backend, TP-client, three FL-client processes, aggregator, local model-artifact storage, disposable PostgreSQL, and local Hardhat. Include candidate, M5, M6 accepted-set binding and M7 settlement in that same execution.
4. Resolve the frontend build/type/lint failures, first separating pre-existing errors from regressions introduced by these changes.
5. Regenerate Prisma Client in a safe Windows environment without terminating unrelated processes; separately design existing-database migration rollout/recovery.
6. Run protocol-size performance benchmarks at 100, 1,000, 10,000 and (if bounded resources permit) 100,000 coordinates with different miner counts; record cold/warm BSGS, communication, runtime, memory, contributor overlap and suppression. The prior four-coordinate measurements are not a scaling claim.
7. Preserve the known legacy dense failure as unsupported legacy behavior until a separately approved correctness task resolves it. Do not route v2 into dense fallback.
8. Commission cryptographic review of publisher/aggregator trust, score truthfulness, collusion, accepted-set approval and key-role coupling before asserting security guarantees.

No formal privacy proof, differential privacy, score integrity, honest-gradient validity, Byzantine robustness, general collusion resistance, or production readiness is established. Current status remains **PARTIALLY IMPLEMENTED**; the completed evidence supports a tested incentive-v2 contract/commitment component, not a complete NIFE v2 product lifecycle.
