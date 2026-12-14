# HealChain Batch F — Sparse-Only Integration Report

Date: 2026-12-14
Starting HEAD: `ef32535dd1d1fd633bd9bd3768e495d056b0519f` (`main`)
Starting tree: clean.
Final HEAD: unchanged; no commit or push. The final working tree contains the seven scoped aggregator changes listed below and this report.

## Summary

F1 is corrected: the aggregator's shared Python wallet-auth helper now transmits EIP-191 signatures with the `0x` prefix expected by the backend's ethers verifier. F2 is enforced at both collector normalization and the public `secure_aggregate()` boundary. Dense, missing, unknown, mixed, and malformed inputs cannot reach the supported aggregation dispatcher.

The synthetic F3 path completed over actual HTTP, a disposable PostgreSQL database, actual Python miner encryption/signing, actual backend authentication and verification, actual aggregator receiver/collector/aggregation/candidate/sender code, and a disposable local Hardhat chain. The raw and normalized aggregation results matched the independent oracle exactly. The full aggregator pytest suite still has one legacy dense-pipeline failure; it is not a supported sparse-path failure and was not hidden or removed.

## Files changed

- `aggregator/src/backend_iface/receiver.py` — normalize the EIP-191 signature representation by adding `0x` when the signer library returns bare hex.
- `aggregator/src/aggregation/collector.py` — require an explicit sparse format tag before filtering or normalization; remove the legacy dense normalization path.
- `aggregator/src/aggregation/aggregator.py` — reject non-sparse inputs and always dispatch the public aggregation entrypoint to sparse aggregation.
- `aggregator/tests/test_internal_service_auth.py` — assert the receiver emits prefixed signatures for authenticated reads.
- `aggregator/tests/test_security_input_validation.py` — cover missing/dense/unknown/mixed/malformed formats and prove dense dispatch is not reached.
- `aggregator/tests/test_aggregation/test_aggregator.py` — mark the existing test fixtures as explicit sparse fixtures.
- `aggregator/tests/integration/test_end_to_end.py` — represent its synthetic encrypted updates using the sparse payload shape.
- `batch_F_sparse_only_integration_report.md` — this report.

No backend, FL-client, contract, schema, migration, environment, or cryptographic implementation file was changed. No T1–T4A evidence was changed.

## F1 — Wallet-signature interoperability

Before the fix, `BackendReceiver._wallet_auth_headers()` returned `Account.sign_message(...).signature.hex()` without a prefix. The backend uses ethers `verifyMessage()`, which expects the signature as a `0x`-prefixed hex string. The receiver helper is shared by the submission-list and per-ciphertext GET requests, so the one serialization correction covers both calls. The action/resource message, EIP-191 signing, nonce issuance, wallet identity, expiry, and single-use checks are unchanged. The candidate and publication sender helpers were not changed.

Evidence:

- `receiver.py:343-373` contains the shared nonce/signature header helper and prefix normalization.
- `test_internal_service_auth.py:132` asserts prefix presence and recovers the same synthetic wallet.
- The actual Python `BackendReceiver` made HTTP requests to the actual Express backend. A prefixed signature was accepted; the same signature with its prefix removed was rejected. The helper then retrieved the submission list and each ciphertext through the authenticated routes.
- Additional HTTP probes confirmed wrong-wallet authorization was rejected (403), wrong task resource was rejected (401), a corrupted signature was rejected (401), and a consumed nonce replay was rejected (401).

## F2 — Sparse-only enforcement and dense-path inventory

`collect_and_validate_submissions()` now preflights every batch item for an explicit sparse tag before per-submission filtering. `_normalize_submission()` accepts a top-level or nested sparse tag, rejects missing/unknown/dense/conflicting tags, extracts only the sparse structure, and no longer converts an untagged legacy ciphertext list to dense form. Malformed sparse records fail validation. `secure_aggregate()` independently rejects any item not normalized as explicitly sparse, then calls `_secure_aggregate_sparse()` directly; there is no dense format dispatch or fallback.

Supported production call flow is `main.py::_wait_for_submissions()` → `collect_and_validate_submissions()` → `main.py::_secure_aggregate()` → public `secure_aggregate()`. Both the CLI and API task orchestration use this `HealChainAggregator` flow. The public `secure_aggregate()` guard is an additional boundary for direct callers.

| Dense-related element | Classification after this change |
|---|---|
| Collector legacy dense normalization and `_coerce_ciphertext_list()` | Removed from the supported collector. |
| Public dispatcher to `_secure_aggregate_dense()` | Removed; public aggregation is sparse-only. |
| `_secure_aggregate_dense()` definition and its `ndd_fe_decrypt()` call | Retained private legacy code, with no production source callsite from the supported entrypoint. |
| `ndd_fe_decrypt()` direct calls in crypto tests and `scripts/test_crypto.py` | Test/legacy path, not a supported backend-fetched submission path. |
| Dense fixtures in the existing sparse aggregation tests | Updated to explicit sparse fixtures; no dense test was deleted. |

Regression evidence includes rejection of dense, missing, unknown, mixed, and malformed records; a test monkeypatches `_secure_aggregate_dense()` and proves the public entrypoint rejects before calling it. In the integrated run, a legacy dense database row was fetched over the actual authenticated receiver routes and rejected by the actual collector. No candidate was created and the dense task remained `OPEN`.

## F3 — Integrated supported sparse workflow

### Environment and components

The run used a disposable PostgreSQL 18 instance on loopback, the actual Express application in a temporary test workspace, a local Hardhat node, and synthetic identities. The only database was `healchain_batchf`; backend suite tests used a separate disposable `healchain_batchf_test` database. The fresh-install migration path was applied only to those disposable databases. No production database, production secret, real wallet, external chain, or production deployment environment was accessed. A local deployment ran only on the disposable Hardhat node.

The synthetic task and miner registry rows were seeded directly into the disposable DB; a matching task was published to the local escrow for the M6 path. This setup did not execute local model training or clinical evaluation. It did execute the actual FL-client `encrypt_update()`, public-key derivation and P-256 miner-signature functions using deterministic synthetic vectors, then sent their output over HTTP to the real backend. No receiver, sender, auth middleware, collector, sparse decryptor, candidate verification, feedback verification, publisher route, or contract call was mocked.

### Inputs and numerical oracle

| Miner | Quantized input vector | Integer weight |
|---|---:|---:|
| 1 | `[100, -200, 50, 0]` | 1 |
| 2 | `[-50, 150, 25, 0]` | 2 |

Both actual miner payloads declared `format=sparse`, `protocolVersion=nddfe_sparse_v1`, `ctr=1`, and `totalSize=4`; each carried nonzero indices `[0,1,2]`, three encrypted P-256 values, and a base mask. The complete serialized payloads were exported to a temporary JSON fixture and transferred as the only ciphertext input to the backend/aggregator workflow. The canonical payload sizes were 668 bytes each. SHA-256 digests were `b037d33707896a2a84473783524c5249f538416c013d4460ad0709fac8eecc12` and `5e82c80e5fe07d52050795ca9c0b5b6615ffbc82b11a6be16e500de4a34fe893`. No private key or signature secret is included in this report.

The independent oracle was computed from the original input vectors and weights, separate from ciphertext and recovered outputs:

`q[j] = sum(weight[i] * vector[i][j]) = [0, 100, 100, 0]`.

| Coordinate | Expected raw integer | Recovered raw integer | Match |
|---:|---:|---:|:---:|
| 0 | 0 | 0 | Yes |
| 1 | 100 | 100 | Yes |
| 2 | 100 | 100 | Yes |
| 3 (absent in both sparse payloads) | 0 | 0 | Yes |

The actual sparse decryptor, weighted point combination, BSGS recovery, and `secure_aggregate()` normalized result were executed. Normalization was `q / (1,000,000 * (1 + 2))`, yielding `[0.0, 0.000033333333333333335, 0.000033333333333333335, 0.0]`. The maximum absolute error against the independent plaintext result was `0.0`.

### HTTP, candidate, M5, and M6 results

1. The actual Python receiver obtained task-scoped nonces and fetched both persisted submissions and each ciphertext from the actual backend. The actual backend submission route accepted both FL-client-generated encrypted payloads and P-256 signatures after wallet authentication.
2. The actual collector accepted both sparse submissions. The separately fetched legacy dense row failed at collector validation before decryption, candidate construction, or task mutation.
3. The actual candidate builder and aggregator signing helper generated a candidate; the actual `BackendSender.broadcast_candidate()` sent it to the actual authenticated candidate route. Backend signature/metadata checks passed and the candidate was persisted as round 1, `FINALIZED`.
4. Two synthetic miners submitted actual P-256 signed feedback through the actual backend verification route. The actual feedback collector verified two distinct participant votes and `has_majority()` returned true. Repeated polling logged duplicate already-seen feedback entries; it did not add extra accepted votes.
5. The actual `BackendSender.publish_payload()` used the task-scoped publication nonce and reached the backend publication route and `publisherService`.
6. Local-chain readback confirmed a published block, the selected aggregator recorded in that block, the backend publisher authorized in `BlockPublisher`, the configured reward distributor, and the expected publisher identity. The escrow task enum was `PUBLISHED` (numeric value 2). Backend task state was `REVEAL_OPEN`; the candidate and two current-round Gradient rows remained persisted. The legacy dense task remained `OPEN` with no candidate.

The local deployment used separate synthetic identities for contract owner, selected aggregator, and backend publisher. No private values are reported.

## Regression results and commands

Commands below were run in the named module directory. The temporary HTTP/chain harnesses and environment files were under `%TEMP%\healchain_batchf_ef32535`; none were added to the repository.

| Command | Result |
|---|---|
| `C:\Python314\python.exe -m pytest -q tests/test_internal_service_auth.py tests/test_security_input_validation.py tests/test_aggregation/test_aggregator.py tests/integration/test_end_to_end.py` (`aggregator/`) | **35 passed**. |
| `C:\Python314\python.exe -m pytest -q` (`aggregator/`) | **73 passed, 1 failed, 4 warnings**. Sole failure: `scripts/test_crypto.py::test_ndd_fe_pipeline` calls the legacy dense `ndd_fe_decrypt()` path and raises `ValueError: Invalid ciphertext format` before BSGS. This failure was already documented in Batch E and the failing test/source were not modified. It does not enter the supported sparse dispatcher. Retain the test and make any future test-maintenance decision separately; it was not skipped or removed. |
| `C:\Python314\python.exe -B t4_scoring_harness.py` (`fl_client/`) | **Passed**: finite values accepted; NaN/infinity rejected; finite huge value rejected. No FL-client source changed. |
| `npm.cmd exec tsc -- --noEmit` (`backend/`) | **Passed**, exit 0. |
| `node --import file:///C:/repos/healchain/backend/node_modules/tsx/dist/loader.mjs --import file:///C:/Users/Lenovo/AppData/Local/Temp/healchain_batchf_ef32535/backend/test-bootstrap.mjs --test C:/repos/healchain/backend/test/*.test.ts` (`backend/`) | **46/46 passed**, using the separate disposable PostgreSQL database. Includes retrieval auth, candidate security, M2 recovery, M6, submissions, participant-set, point validation, and nonce concurrency tests. |
| `npm.cmd exec prisma -- migrate deploy --schema prisma/fresh/schema.prisma` (`backend/`, explicit local `healchain_batchf_test` URL) | **Passed**: applied `0_baseline` and `20261214150000_m2_finalization_lease` to the new disposable DB. |
| `npm.cmd exec hardhat -- compile --force` (`contracts/`) | **Passed**: compiled 7 Solidity files with solc 0.8.28. |
| `npm.cmd exec hardhat -- run test/SecurityRemediation.regression.ts` (`contracts/`) | **Passed**: 19 scenarios / 44 assertions. |
| `node --test test/redeployPublisherConfig.test.mjs test/localPublisherSetup.test.mjs test/rewardTiming.test.mjs` (`contracts/`) | **Passed**: 12/12 tests. |
| `C:\Python314\python.exe -B C:\Users\Lenovo\AppData\Local\Temp\healchain_batchf_ef32535\aggregator_workflow.py` (`aggregator/`) | **Passed**, exit 0. Actual receiver/backend/collector/sparse aggregation/candidate/feedback/publication HTTP flow; oracle error 0.0. |
| `node --import file:///C:/repos/healchain/backend/node_modules/tsx/dist/loader.mjs verify.mjs` (temporary backend workspace) | **Passed**, exit 0. Read-only database and local-chain state assertions described above. |
| `git -c safe.directory=C:/repos/healchain diff --check` | **Passed**. Git required a command-local safe-directory setting because the execution identity differs from the repository owner; no global or repository Git configuration was changed. |

Harness setup/inspection failures are not counted as test passes: the first receiver run used port 3109 while the temporary server listened on 3108 (connection refused, exit 1); the first FL harness invocation used the repository root instead of `fl_client/` (file not found, exit 1); and the temporary chain readback harness initially referenced a nonexistent artifact path (exit 1). Each was corrected in temporary harness setup only; the final integration and readback commands above exited 0.

## Evidence limits and remaining risks

- This is a deterministic synthetic integration, not a complete training-to-clinical-evaluation run. Task/miner records were seeded in disposable PostgreSQL, and the candidate used a synthetic model hash/link and accuracy. It verifies the supported M3–M6 application interfaces and state transitions exercised here, not the complete production orchestration or model quality.
- The legacy dense helper and direct dense crypto tests remain in the tree. They are unreachable from the supported public sparse aggregation path, but callers that deliberately import private or low-level dense functions can still invoke legacy code outside the supported workflow.
- One legacy dense pipeline pytest remains failing as described above. Its dense mathematical correctness is not established; earlier T4-A evidence of dense plaintext mismatch remains unchanged.
- Sparse numerical correctness for this fixture is established; it is not a proof of confidentiality, formal NIFE security, Byzantine robustness, or privacy against singleton-contributor inference.
- No production database, persistent network, external service, live chain, production secret, production deployment, commit, or push was used. The only deployment was to the disposable local Hardhat node; the temporary PostgreSQL and local service processes were stopped after verification.

## Finding table

| Finding | Result | Evidence | Remaining limitation |
|---|---|---|---|
| F1 Wallet signature interoperability | **PASS** | Actual Python receiver → actual Express verifier HTTP requests; prefixed accepted, unprefixed/invalid/replayed/wrong-scope rejected. | Wallet signatures remain task/action nonce proofs and are not bound to ciphertext payload content; that is existing behavior. |
| F2 Sparse-only enforcement | **PASS for supported entrypoints** | Collector batch preflight and normalization, public dispatcher guard, no dense call, legacy DB row rejection; focused tests pass. | Private legacy dense code and direct crypto tests remain; one legacy dense pipeline test fails. |
| F3 Integrated supported workflow | **PASS for synthetic M3–M6 path** | Actual HTTP/database/crypto/candidate/M5/local-chain execution and independent oracle equality. | Full local training, model evaluation, and all M1–M7 service orchestration were not executed. |
| Backend regression | **PASS** | TypeScript no-emit check; 46/46 tests on disposable PostgreSQL. | Disposable DB only; no production migration or DB validation. |
| Aggregator regression | **PARTIAL** | Focused supported sparse suite 35 passed; full run 73 passed. | One documented legacy dense-only test fails before BSGS. |
| Contract regression | **PASS** | Forced Solidity compile, 19/44 security regression, and 12 deployment/reward tests. | Local simulated chain only. |

## Final decision: B — Conditional freeze

The tested sparse workflow operates across the selected supported interfaces and matched the independent numerical oracle. Conditional freeze is appropriate because the full aggregator suite still reports the legacy dense-only failure and this run did not exercise real model training/evaluation or the entire M1–M7 orchestration. The unsupported dense pipeline test needs a separate maintenance decision. This report is not a production-security certification.


