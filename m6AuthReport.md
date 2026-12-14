# HealChain M6 Automated Publication Authentication Report

## Result

**Implemented and verified with isolated integration tests; not verified against a live chain.** The aggregator now requests and signs the existing action/resource-scoped nonce as its selected wallet. The backend route retains selected-aggregator authorization and the existing nonce middleware. Backend startup now fails closed unless the address derived from `BACKEND_PRIVATE_KEY` matches the independently configured `BACKEND_PUBLISHER_ADDRESS`.

No smart contracts, FL-client code, crypto construction, miner signature format, gradient serialization, commit-reveal behavior, database schema, or migrations were changed. No live chain or production database was accessed. M6 route tests mock `publishOnChain`, so they establish authenticated routing and gating, not an on-chain publication.

## Before and after

Before, `BackendSender.publish_payload()` posted publication metadata only. `/aggregator/publish` required `address`, `message`, and `signature`; the request failed before the service call.

Now, for the exact payload task ID, the sender:

1. Requires `task_id` to match the sender's task ID.
2. Loads `AGGREGATOR_SK`, derives the selected Ethereum wallet address using `eth-account`, and checks it against `AGGREGATOR_ADDRESS` when that task-scoped value is configured.
3. Requests `POST /auth/nonce` with that address, action `aggregator.publish`, and resource equal to the task ID.
4. Validates the returned message's exact address, action, resource, and 32-byte nonce format.
5. Signs the exact server message with `eth-account` `encode_defunct` / `Account.sign_message`, which uses the EIP-191 personal-sign prefix expected by backend `ethers.verifyMessage`.
6. Sends `address`, `message`, and `signature` alongside the unchanged existing publication metadata. A nonce or signing failure stops the request; the sender has no unauthenticated fallback.

The backend continues to use its existing 32-byte random nonce, five-minute expiry, normalized wallet/action/resource association, EIP-191 verification, and conditional single-use database consumption. The route requires the authenticated wallet to equal the task's selected `aggregatorAddress`, checks task existence and publishable status, then invokes `publishOnChain(taskID)`. Existing candidate metadata and chain checks remain in `publisherService.ts`; focused validation tests cover its existing required-field/count checks.

The backend transaction signer remains the `Wallet(env.BACKEND_PRIVATE_KEY, provider)` used by contract adapters. `backend/src/config/env.ts` now requires `BACKEND_PUBLISHER_ADDRESS`, derives the configured key's EVM address with ethers, normalizes both addresses, rejects invalid/zero/mismatched addresses, and fails during backend configuration loading without logging the key. This validates configured signer identity; it does not query the deployed contract to prove that the address currently has the publisher role.

## Identity separation and required configuration

- Contract owner/deployer administers the on-chain publisher allowlist.
- The selected aggregator signs the HTTP request for its assigned task.
- The backend independently signs/submits the EVM transaction.
- The authenticated aggregator is intentionally **not** compared with `BACKEND_PUBLISHER_ADDRESS`; it is checked against the selected task aggregator as approved.

Set `BACKEND_PUBLISHER_ADDRESS` in the backend environment to the address derived from the existing `BACKEND_PRIVATE_KEY`, and ensure the deployment's `BlockPublisher` owner has separately authorized that publisher. Do not transfer ownership or put the backend key in the aggregator. Aggregator runtime requires `eth-account>=0.13.7` (added to `aggregator/requirements.txt`), `AGGREGATOR_SK`, and task-specific `AGGREGATOR_ADDRESS` synchronization. The same numeric `AGGREGATOR_SK` is used by existing code as the P-256 aggregator scalar and, under the approved design, as an Ethereum secp256k1 wallet scalar. This existing cross-curve key reuse is a security limitation; no separate wallet key model was introduced here. Existing generated P-256 scalars are not explicitly constrained to the secp256k1 order, so `Account.from_key` safely rejects an out-of-range value and the automated publication fails closed.

## Files changed

- `aggregator/src/backend_iface/sender.py` - task-scoped nonce acquisition and EIP-191 signing.
- `aggregator/requirements.txt` - declare `eth-account`.
- `aggregator/tests/test_backend_sender_auth.py` - sender success/failure and signature checks.
- `backend/src/api/aggregatorRoutes.ts` - testable M6 router factory, task/status guard; production route still uses the same wallet-auth and selected-aggregator checks.
- `backend/src/config/publisherIdentity.ts` - safe backend signer/address equality validation.
- `backend/src/config/env.ts` - fail-closed required publisher address validation and test env-file selection.
- `backend/src/services/publisherService.ts` - extracted unchanged candidate completeness checks for focused regression testing.
- `backend/test/m6PublicationAuth.test.ts` - authenticated route tests using disposable PostgreSQL and a mocked chain service.
- `backend/test/publisherIdentity.test.ts` - signer match/mismatch and invalid configuration tests.
- `backend/test/publisherServiceValidation.test.ts` - candidate metadata completeness/count checks.
- `backend/test/testDatabaseGuard.ts` - prevents wallet DB tests from running unless pointed to a local disposable database whose name is test/disposable/M6 scoped.
- `backend/test/walletAuthReplay.test.ts` - applies the same disposable database guard to existing tests.
- This report.

No audit report or earlier T1-T4A evidence was changed. The sender tests appended nine synthetic metric events; those exact rows were removed, and the metrics file bytes were confirmed equal to the pre-test tracked content.

## Tests executed

All database-backed backend tests below used a newly initialized temporary PostgreSQL 18 cluster on `127.0.0.1:55432`, database `healchain_m6_auth_test`, with synthetic test signer values. `prisma db push --skip-generate` created only the schema in that disposable database. No migration or existing database was used.

| Command / check | Result |
| --- | --- |
| `C:\Python314\python.exe -m pytest -q tests/test_backend_sender_auth.py` (from `aggregator/`) | **5 passed.** Tests nonce request fields, exact message signing, authenticated publication body, nonce failure, wrong scope/address, task mismatch, invalid key, and no unauthenticated retry. |
| Synthetic Python `eth-account` signature verified using backend Node `ethers.verifyMessage` | **PASS.** Confirms EIP-191 interoperability across the actual library pair. |
| `node --import tsx --test test/m6PublicationAuth.test.ts test/publisherIdentity.test.ts test/publisherServiceValidation.test.ts test/walletAuthReplay.test.ts test/submissionSecurity.test.ts` (from `backend/`) | **28 passed, 0 failed.** Includes 6 M6 route cases, 3 publisher identity cases, 3 candidate validation cases, 6 nonce replay cases, and 10 existing submission security cases. Actual PostgreSQL nonce persistence/atomic consumption used; chain publication service was mocked. |
| `npx.cmd tsc --noEmit` (from `backend/`) | **Passed.** |
| `npm.cmd run build` (from `backend/`) | **Could not complete:** TypeScript reported `TS5033`/`EPERM` writing existing `backend/dist/contracts/*.js` files. The no-emit typecheck passed. |
| `npm.cmd run lint` (from `backend/`) | **Unavailable:** `backend/package.json` has no `lint` script. |
| `C:\Python314\python.exe -m pytest -q` (from `aggregator/`) | **50 passed, 1 failed.** Existing `scripts/test_crypto.py::test_ndd_fe_pipeline` fails at `aggregator/src/crypto/ndd_fe.py:108` with `ValueError: Invalid ciphertext format`; it is unrelated to sender auth. Four `PytestReturnNotNoneWarning` warnings came from `simple_test.py`. |
| `git diff --check` | **Passed.** |

No frontend browser test, live backend-to-aggregator process test, live blockchain transaction, deployment, or deployed publisher-role readback was performed. The frontend publication source still obtains proof using `createAuthProof(address, "aggregator.publish", task.taskID)` and sends the same three fields; backend route tests exercise that same proof format.

## Remaining limitations

- The M6 route proof binds wallet, action, task resource and nonce, but not every publication body field. Existing candidate signature/database validation remains the source of publication metadata integrity; this task did not change wallet-auth semantics.
- `AGGREGATOR_SK` is reused across P-256 and secp256k1 by the approved implementation. A future distinct EVM signing key would require a separate architectural/security decision and configuration.
- `BACKEND_PUBLISHER_ADDRESS` must be added to each backend environment and match the backend private-key-derived address. The backend does not verify on-chain allowlist membership at startup; confirm it during deployment verification.
- `AGGREGATOR_ADDRESS` is process environment state synchronized per task in existing code. The sender checks it if present, while the backend's task-specific selected-aggregator comparison remains authoritative. Existing multi-task process-wide environment race concerns still apply.
- Backend TypeScript build output could not be written due to filesystem `EPERM`; `tsc --noEmit` succeeded. No lint script exists.
- Full aggregator regression retains one unrelated dense-pipeline fixture failure; this work does not assert dense aggregation correctness.

## Verification level

**Source-level: verified. Isolated integration-test level: verified for nonce issuance, Python-to-ethers EIP-191 signature compatibility, selected-aggregator route authorization, nonce replay/concurrency controls, backend signer identity configuration, and existing candidate metadata guards. Live-chain M6: not verified.**
