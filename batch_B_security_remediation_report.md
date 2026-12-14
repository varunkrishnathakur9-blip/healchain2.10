# HealChain Batch B Security Remediation Report

**Date:** 2026-12-14  
**Scope:** B1–B5 only. No production database, deployment, or live-chain operation was used.

## Summary

All five findings were verified against the current source and addressed. Focused backend, aggregator, and contract regressions passed. The database-backed cases ran against a newly initialized PostgreSQL cluster and database in the operating system temp directory; that cluster and its files have been stopped and removed.

## Findings and corrections

### B1 — P-256 ciphertext point validation

`trainingService.ts::parseAndValidateSparseCiphertext()` previously checked only that ciphertext coordinates looked hexadecimal. It did not decode coordinates, enforce the P-256 field range, or check the curve equation. Invalid points could therefore be persisted and fail later in aggregation.

The parser now rejects malformed hex, negative or out-of-field values, `(0,0)`/infinity-like encodings, and off-curve points for both `baseMask` and every sparse value before the database insert. It retains the existing sparse JSON shape, protocol version, and coordinate serialization. The field and curve equation match the aggregator’s `parse_hex_point()` P-256 checks.

### B2 — Round-reset authorization and concurrency

`POST /aggregator/:taskID/reset-round` previously had no authentication or task authorization. The reset service incremented the round and deleted gradients without checking that the caller was the selected aggregator or that the round had not already advanced.

The route now requires the `aggregator.reset-round` wallet-auth action, scoped to `taskID:round:expectedRound`, and checks the recovered wallet against the selected aggregator address. The sender signs with its existing task-scoped wallet credential. The reset uses a conditional round increment in the same database transaction as gradient deletion; only one concurrent request for the expected round can succeed. The existing behavior of clearing all task gradients, reopening the task, and applying a supplied model link is preserved.

### B3 — Internal aggregator endpoints

`POST /api/aggregate` and `GET /aggregator/key-derivation/:taskID` previously accepted unauthenticated requests. They now require a shared bearer token of at least 32 characters. The backend sends it when starting aggregation; the aggregator sends it when fetching key-derivation metadata. Missing service configuration fails closed. The token is compared without logging it.

The token must be independently provisioned as the same high-entropy value in the backend and aggregator runtime environments. `.env.example` files contain placeholders only. Application checks do not enforce private-network access or TLS; deployments must additionally restrict these service endpoints to the intended network and protect the token in transit.

### B4 — Verified M2 participant-set consistency

`deriveFunctionalEncryptionKey()` previously included every task miner, while finalization and the key-derivation response filtered to proof-verified miners. An unverified miner could therefore change the backend-derived functional key without appearing in the aggregator’s metadata.

Derivation validation, key derivation, and aggregator metadata now share one helper that selects only verified miners, normalizes public-key text using the existing backend canonicalizer, sorts the canonical key strings, and rejects duplicate normalized wallet addresses or public-key identities. The hash primitive, field order, delimiters, task ID, publisher normalization, nonce, and scalar reduction were not changed. New registrations are serialized against finalization; once finalization has claimed the task, new miners are rejected, and registration is rejected after an aggregator has been selected. Ordinary finalization errors restore the previous task status.

The actual DB test confirmed that an unverified miner changing public-key text does not change the derived key and that the authenticated metadata endpoint returns the exact same verified key list and corresponding weights. It also checked case normalization, duplicate rejection, post-selection registration rejection, and ordinary finalization failure cleanup.

### B5 — Reward and reveal-window consistency

`RewardDistribution` previously allowed score-reveal and dispute windows to be configured independently. Distribution waited for the publication reveal deadline plus dispute grace but did not wait for the actual `minersRevealDeadline`, which starts when the publisher reveals accuracy. A late accuracy reveal could leave miners’ score window open after distribution became available.

The constructor now reads `BlockPublisher.PUBLISHER_REVEAL_WINDOW()` and requires:

```text
SCORE_REVEAL_WINDOW >= PUBLISHER_REVEAL_WINDOW + DISPUTE_GRACE
```

Zero score-window input defaults to the publisher window plus the effective dispute grace. Distribution also waits until `minersRevealDeadline[taskID]` has been reached. The four current deployment scripts share validation for non-negative integer timing values and reject configurations below the safe relationship. Defaults are now two days for score reveals and one day for dispute grace; the publisher window remains one day. This extends the default score-reveal opportunity by one day. The deployment guide documents the change.

Existing deployed contracts have immutable timing and do not receive this fix from source or environment changes. No redeployment was performed.

## Files changed for Batch B

- `aggregator/.env.example`
- `aggregator/src/api_service.py`
- `aggregator/src/backend_iface/receiver.py`
- `aggregator/src/backend_iface/sender.py`
- `aggregator/src/main.py`
- `aggregator/tests/test_backend_sender_auth.py`
- `aggregator/tests/test_internal_service_auth.py`
- `aggregator/tests/test_task_configuration_concurrency.py`
- `backend/.env.example`
- `backend/src/api/aggregatorRoutes.ts`
- `backend/src/crypto/keyDerivation.ts`
- `backend/src/crypto/verifiedParticipants.ts`
- `backend/src/middleware/auth.ts`
- `backend/src/middleware/internalAggregatorAuth.ts`
- `backend/src/services/aggregationService.ts`
- `backend/src/services/aggregatorOrchestrationService.ts`
- `backend/src/services/minerSelectionService.ts`
- `backend/src/services/trainingService.ts`
- `backend/test/roundResetSecurity.test.ts`
- `backend/test/sparsePointValidation.test.ts`
- `backend/test/verifiedParticipantSet.test.ts`
- `contracts/DEPLOYMENT_GUIDE.md`
- `contracts/scripts/deploy-final-working.mjs`
- `contracts/scripts/deploy-ganache.js`
- `contracts/scripts/deploy-sepolia.js`
- `contracts/scripts/redeploy-m6-m7-keep-escrow.mjs`
- `contracts/scripts/rewardTiming.mjs`
- `contracts/src/RewardDistribution.sol`
- `contracts/test/SecurityRemediation.regression.ts`
- `contracts/test/rewardTiming.test.mjs`
- `batch_B_security_remediation_report.md`

No Prisma schema, migration, migration-history, FL-client, cryptographic construction, payload-format, or protocol-version file was changed. Pre-existing worktree changes from the fresh-install-baseline task (`backend/package.json`, `backend/prisma/fresh/`, migration helper scripts and their reports) were preserved and not modified for Batch B.

## Tests and evidence

### Backend

- `npm.cmd exec tsc -- --noEmit` — passed with exit code 0.
- `node --import tsx --test test/*.test.ts` — **36 tests passed, 0 failed**. This included existing wallet-auth, submission-security, publisher-identity and publication-auth tests, plus the new B1, B2 and B4 cases.
- Database evidence came from PostgreSQL 18 in a new temporary cluster and database `healchain_batchb_test` on loopback port `55439`. Only the fresh-install baseline was applied using `npm.cmd run prisma:migrate:fresh`; no legacy migrations or existing database history were used.
- B1 verified actual `submitGradient()` rejection and zero persisted Gradient rows for an off-curve point. Parser cases covered valid generator and near-field-boundary point, malformed hex, negative/out-of-range values, off-curve values, and infinity-like representations.
- B2 verified missing and invalid signatures, wrong task scope, expired and replayed nonce, unauthorized wallet, valid selected-aggregator reset, and concurrent requests. The actual PostgreSQL result was exactly one success and one conflict, with `currentRound` advanced once.
- B4 verified the backend-derived key stayed unchanged when an unverified miner’s key changed, and the authenticated metadata route returned the same sorted, canonical verified key list. Duplicate normalized addresses and duplicate public-key identities were rejected.

### Aggregator

- `python -m pytest tests/test_backend_sender_auth.py tests/test_internal_service_auth.py tests/test_task_configuration_concurrency.py tests/test_security_input_validation.py tests/test_crypto/test_ec_utils.py tests/test_crypto/test_ndd_fe.py tests/test_aggregation/test_aggregator.py` — **42 passed, 0 failed**.
- Coverage included authorized and unauthorized `/api/aggregate` calls, bearer-token use by the backend receiver, task-local M6/reset-round signing, concurrent task identity isolation, duplicate startup handling, valid EC parsing, sparse NDD-FE and aggregation regressions, and functional-key derivation from canonical metadata keys.

### Contracts

- `npm.cmd run compile` — passed; one modified Solidity file compiled with solc 0.8.28.
- `npm.cmd exec hardhat -- run test/SecurityRemediation.regression.ts` — **19 scenarios passed, 44 assertions passed**. Includes constructor boundary/default checks, invalid timing rejection, a late accuracy reveal whose still-open score window blocks distribution, and the existing publication/reveal/refund/reward regressions.
- `node --test test/rewardTiming.test.mjs` — **4 passed, 0 failed** for deployment timing validation, exact boundary, defaults, and invalid numeric values.
- `git diff --check` — passed (exit code 0; Git emitted only existing line-ending normalization warnings).

### Initial test-run corrections

An early Python run exposed two test-harness issues (the retry test expected one nonce request while the sender retried a service-unavailable response, and a synchronous fake thread did not emulate `current_thread()`). An early backend point test also supplied a value without its sparse index, and route tests needed synthetic backend configuration before importing route dependencies. Those test setup issues were corrected; the final complete backend and aggregator runs above passed.

## Remaining limitations and operational notes

- The service-to-service bearer token is a static shared credential. Rotate it through deployment configuration, keep the API traffic on a trusted private network or TLS connection, and do not place a real token in source control. The application does not itself enforce network ACLs or TLS.
- The aggregator’s wallet proof uses the existing task-scoped signing credential and existing EIP-191 method. Cross-curve scalar reuse remains an inherited key-management concern and was not changed in this task.
- Finalization restores status on ordinary errors. An abrupt process termination after setting the temporary `AGGREGATING` status but before completing finalization could require operator recovery; no migration or recovery job was added.
- New reward-window behavior applies only to newly deployed `RewardDistribution` instances. No deployment, blockchain transaction, production database connection, database migration on an existing installation, commit, or push was performed.
- This report makes no claim that dense aggregation is correct or that HealChain is freeze-ready.
