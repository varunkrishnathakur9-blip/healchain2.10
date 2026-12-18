# NIFE v2 Implementation and Integration Report

Date: 2026-12-17  
Repository: `C:\repos\healchain`  
Starting HEAD: `7613ecc04dec5b42b391942bfe8fe41d231403c7` (`main`)  
Final status: **PARTIALLY IMPLEMENTED**

## A. Executive summary

The opt-in `nife_p256_coord_v2` research path now has connected source implementations in the shared crypto package, TP-client, FL-client, backend, and aggregator. A real local HTTP integration ran the actual TP Flask authority, Express backend, Prisma/PostgreSQL persistence, Python EIP-191 authentication, FL-client v2 encryption function, aggregator receiver and v2 aggregation/BSGS path. Its independent raw oracle matched exactly; the normalized maximum absolute error was `0.0`. A separate test checked the authority against a task created on a disposable local Hardhat chain.

This is not a complete M1-M7 implementation run. Publisher approvals and session descriptor construction are operator-mediated, the frontend has no v2 enrollment flow, real FL model training was blocked by missing TensorFlow and local data, and v2 candidate/M5/M6 execution was not tested. Do not call this a formal privacy result or production-ready cryptography.

## B. Starting and final repository state

The task's baseline HEAD was `7613ecc04dec5b42b391942bfe8fe41d231403c7` on `main`. At the start of this continuation, the worktree already contained the ongoing authorized NIFE v2 implementation; those changes were preserved. No commit, push, deployment, or live transaction was made. Final state is a local dirty worktree; see Section C for the changed files.

Disposable resources used:

- PostgreSQL 18 on loopback `127.0.0.1:55492`, including databases named `healchain_nife_v2_fresh_test` and `healchain_nife_v2_schema_test`.
- A local Hardhat node created and terminated by the v2 test harness.
- Synthetic publisher, aggregator and miner credentials. Private values were kept inside test processes and not printed in the report.

The PostgreSQL cluster is still running at `C:\Users\Lenovo\AppData\Local\Temp\healchain-nife-v2-pg-823c387a61fb4f25a5b6c8e9a0c029a3`. I verified this path against the database's `data_directory`. Stopping it with PostgreSQL 18 `pg_ctl -D <that path> stop -m fast` returned `Operation not permitted` for the server process, so I did not force-terminate it or delete any files. The process owner can stop this disposable cluster with that command.

No production database, secret, live RPC endpoint, persistent network, or deployed contract was accessed.

## C. Complete changed-file inventory

Application/source and schema changes:

- `aggregator/src/api_service.py`
- `aggregator/src/backend_iface/receiver.py`
- `aggregator/src/backend_iface/sender.py`
- `aggregator/src/main.py`
- `aggregator/src/crypto/nife_v2.py`
- `aggregator/src/state/nife_v2_config.py`
- `aggregator/scripts/prepare_nife_v2_session.py`
- `aggregator/tests/test_task_configuration_concurrency.py`
- `backend/prisma/schema.prisma`
- `backend/prisma/fresh/schema.prisma`
- `backend/prisma/migrations/20261217120000_nife_v2_sessions/migration.sql`
- `backend/prisma/fresh/migrations/20261217120000_nife_v2_sessions/migration.sql`
- `backend/src/api/aggregatorRoutes.ts`
- `backend/src/api/taskRoutes.ts`
- `backend/src/middleware/auth.ts`
- `backend/src/services/minerSelectionService.ts`
- `backend/src/services/taskService.ts`
- `backend/src/services/trainingService.ts`
- `backend/src/crypto/nifeV2.ts`
- `backend/src/services/nifeV2Service.ts`
- `backend/scripts/nifeV2DisposableTestServer.ts`
- `fl_client/scripts/start_service.py`
- `fl_client/src/tasks/lifecycle.py`
- `fl_client/src/crypto/nife_v2.py`
- `nife_protocol_v2/__init__.py`
- `nife_protocol_v2/protocol.py`
- `tp_client/__init__.py`
- `tp_client/authority.py`
- `tp_client/cli.py`
- `tp_client/server.py`
- `tp_client/requirements.txt`

Tests, documentation, configuration examples and measured test artifact:

- `tests/nife_v2/test_authority_aggregator.py`
- `tests/nife_v2/test_backend_http_integration.py`
- `AGENTS.md`
- `README.md`
- `NIFE_PROTOCOL_V2.md`
- `NIFE_REDESIGN_IMPLEMENTATION_REPORT.md`
- `tp_client/README.md`
- `tp_client/nife-v2.env.example`
- `aggregator/nife-v2.env.example`
- `backend/nife-v2.env.example`
- `fl_client/nife-v2.env.example`
- `experimentation_and_result_Analysis/monitoring_metrics/aggregator_metrics.jsonl` (six synthetic NIFE v2 metric events appended by the integration runs; no secret or plaintext-gradient fields)

The legacy audit reports and original T1-T4A harnesses were not modified. No smart contract or frontend source was changed.

## D. Implemented equations and exact serialization

Shared primitives are implemented in `nife_protocol_v2/protocol.py`. Canonical structured data is UTF-8 JSON with sorted keys, compact separators, ASCII escaping and NaN disabled. P-256 points use fixed-width lowercase `x_hex,y_hex` text; binary points are 32-byte big-endian `x || y`. EVM addresses are validated as 20 bytes and normalized lowercase. Task IDs are restricted to canonical ASCII. Round, counter and coordinate indices use unsigned 64-bit big-endian encoding; task ID has a 16-bit length prefix; session IDs are UUID bytes.

Miner and publisher authority derive `S_i = s_i P_TP = s_TP P_i`. The coordinate context includes a versioned domain, task ID, round, session, miner EVM address, miner P-256 public key, counter and coordinate. HKDF-SHA256 consumes the canonical 64-byte shared point, uses `SHA256(context)` as salt, expands 48 bytes under a coordinate-mask/scalar domain with a retry byte, reduces modulo P-256 order `n`, and retries zero. The exact function is `derive_coordinate_mask`; changing its bytes or KDF would be a protocol change.

For signed quantized coordinate `q_ij`, miner encryption is:

```text
C_ij = r_ij G + q_ij P_A
```

The payload contains neither `baseMask` nor individual mask scalars/points. A fresh ephemeral P-256 ECDH secret is expanded with HKDF-SHA256; AES-256-GCM encrypts the canonical payload. Associated data binds protocol, task, round, session, miner, counter, dimension, scale, indices and payload hash. The miner signs the canonical submission manifest with deterministic P-256 ECDSA over a SHA-256 digest with an explicit signature domain.

For integer weights `y_i`, the authority releases only the exact weighted coordinate key for coordinates meeting the minimum distinct-contributor threshold:

```text
k_j = sum(y_i * r_ij) mod n
Z_j = sum(y_i * C_ij) - k_j G
D_j = inverse(s_A) Z_j
Q_j = signed_BSGS(D_j) = sum(y_i * q_ij)
Delta_j = Q_j / (10^6 * sum_i(y_i))
```

The denominator uses the total weight of accepted submissions; omitted coordinates contribute zero. A coordinate with fewer than two distinct contributors receives no key and is output as zero. This suppression changes the exact weighted mean on that coordinate.

The final accepted-set hash is SHA-256 over canonical JSON. The aggregator EIP-191-signs the exact final manifest hash, and the publisher separately approves that manifest with the authority P-256 key. The key payload is P-256-signed by the authority, bound to task/round/session/recipient/manifest/release ID, then encrypted to the aggregator's dedicated transport key.

## E. Publisher, miner and aggregator key ownership

- Publisher P-256 key: generated by `tp-client keygen`, stored as encrypted PKCS#8 PEM, loaded only by the TP-client. Enrollment binds it to an Ethereum publisher signature and chain task/commitment state. Proof of possession is checked. The key is not put in backend or aggregator state.
- Miner P-256 key: supplied by the miner process and checked against the session roster; the miner signs the v2 manifest and participates in ECDH with the publisher public point.
- Aggregator: `NIFE_V2_AGGREGATOR_KEYRING` requires distinct EVM, P-256 NIFE and P-256 transport scalars. Their addresses/public points are validated against the task descriptor. Existing downstream candidate-signature compatibility requires the aggregator NIFE P-256 key to also match its registered participant/candidate-signing key. This is a residual key-role coupling.
- Backend: stores public descriptors, signed metadata and encrypted envelopes. It does not derive v2 functional keys or decrypt miner/functional-key envelopes.
- TP SQLite: stores enrollment/session data and an encrypted functional-key envelope for identical retries. A `BEGIN IMMEDIATE` transaction and unique session release row prevent conflicting/concurrent releases in the one local DB. Multi-instance coordination, rollback-resistant backup and disaster recovery are not implemented.

## F. Session authorization and release lifecycle

1. Publisher creates and funds the chain task and separately sets its task protocol to v2 through the backend API. The existing UI does not expose this v2 setup.
2. TP CLI creates an enrollment statement with task/publisher/key/protocol/chain/contract/commitment/nonce/expiry. Publisher wallet signs it with EIP-191. TP verifies that signature, P-256 proof of possession, code at the configured contract, actual publisher and commitment, LOCKED task state, deadline and funded escrow balance.
3. An operator constructs a session descriptor from the selected aggregator and verified M2 roster/weights. `aggregator/scripts/prepare_nife_v2_session.py` adds aggregator EVM and P-256 proofs. Publisher signs the exact descriptor. TP verifies and signs it; backend checks signature/task/round/publisher/aggregator/verified roster/weights and stores it.
4. Miner v2 lifecycle verifies the descriptor and creates an encrypted sparse payload and signed manifest. Backend verifies authenticated wallet-to-miner identity, exact task/round/session, roster key, coordinate structure, counter, hashes and P-256 signature before transactionally storing the v2 submission and corresponding Gradient record.
5. Aggregator fetches the session/submissions over task-scoped wallet-authenticated routes, verifies manifests and envelopes, creates the final accepted-set manifest, and waits for the submission deadline. Publisher approval is an explicit offline/CLI step.
6. TP verifies the accepted set and approvals, derives weighted coordinate keys only for eligible coordinates, signs/encrypts the payload, and commits the release in local SQLite. Backend stores and relays the opaque envelope. Aggregator reads it back from backend and verifies it before aggregation.

The backend and TP SQLite stores are not one transaction. Identical release retries are supported; recovery from divergent or rolled-back storage needs an operator procedure. A replacement session must use a fresh UUID and new encryption contexts; the complete operator workflow for abandonment/recovery is not automated.

## G. Component synchronization status

| Component | Status | Evidence and limitation |
|---|---|---|
| Shared protocol | Implemented and tested | Canonical format, P-256, KDF, transport, signing and envelope utilities exercised by test suite. |
| TP-client | Implemented and tested | Authority logic, HTTP enrollment/authorize/finalize, one-use retries and chain binding. Main integration uses injected test chain verifier; separate Hardhat test uses actual escrow read. |
| Backend | Implemented and tested locally | Version, session, submission models and routes; disposable PostgreSQL integration. Existing database rollout is not verified. |
| FL-client | v2 path implemented; training unverified | Actual `encrypt_v2_submission` is called by integration fixture. The local train/DGC/dataset pipeline was not run end-to-end. |
| Aggregator | Implemented and integrated for M4 | Actual receiver, config and v2 aggregation entrypoint were used; no full `run()` through candidate/M5/M6 in v2 test. |
| Frontend | Not implemented for v2 | Existing task creation defaults to legacy. No enrollment/session/approval UI. |
| Contracts | No changes | Existing escrow read is checked by separate local chain test; no v2 roster commitment was added. |
| M1-M7 workflow | Not fully integrated | Synthetic M2/M4 only; M1 UI, real training, evaluation, M5, M6, M7 not run as one workflow. |

## H. Database and API changes

`Task.protocolVersion` defaults to `nddfe_sparse_v1`. New models are `NifeV2Session` and `NifeV2Submission`; uniqueness covers task/round session, task/round/miner, and session/miner/counter. Both canonical and explicit fresh Prisma schemas were updated. New migration `20261217120000_nife_v2_sessions` is transactional and copied into both migration paths. The existing legacy history remains guarded and was not run against an empty database.

Backend routes include internal descriptor relay, wallet-authenticated miner v2 submission, selected-aggregator session/submission retrieval, and final manifest/envelope relay. The TP service routes `/v2/enroll`, `/v2/sessions/authorize`, and `/v2/sessions/finalize` require a bearer token; `/health` is public. The TP development server uses plain HTTP on loopback by default. Remote deployments require network/TLS controls not provided by these routes.

The backend stores a v2 submission plus a Gradient compatibility record in one transaction. V2 submissions are retrieved from the dedicated table; v1 routes are rejected for tasks selected as v2. Missing or invalid v2 session state does not fall back to legacy `skFE` derivation in the v2 aggregator path.

## I. Plaintext-oracle correctness results

Synthetic quantized input maps were held by the test-side oracle and not used by aggregator code. Three miners used weights 1, 2, and 3; values included positive, negative, mixed, omitted, and singleton coordinates. The independently calculated weighted integer vector was `[60, 260, 25, -30]`. Coordinate 3 had one contributor and was suppressed, therefore the released output was `[60, 260, 25, 0]` before scale/weight normalization.

| Coordinate | Raw oracle | Raw BSGS value | Final normalized oracle | Final normalized recovered | Result |
|---:|---:|---:|---:|---:|---|
| 0 | 60 | 60 | 0.00001 | 0.00001 | Match |
| 1 | 260 | 260 | 0.000043333333333333334 | 0.000043333333333333334 | Match |
| 2 | 25 | 25 | 0.000004166666666666667 | 0.000004166666666666667 | Match |
| 3 | -30 (one contributor) | suppressed to 0 | 0 by policy | 0 | Policy suppression |

Maximum absolute normalized error was `0.0`. This verifies one small deterministic synthetic fixture; it is not a proof for arbitrary vectors, dimensions or weights. In particular, coordinate 3 intentionally differs from unsuppressed weighted-average semantics.

## J. Test commands and actual outcomes

Commands below were run locally on synthetic/disposable inputs.

| Command | Result |
|---|---|
| From repository root: `$env:NIFE_V2_INTEGRATION_DATABASE_URL='postgresql://postgres@127.0.0.1:55492/healchain_nife_v2_fresh_test?schema=public'; python -m pytest .\tests\nife_v2 -q -s` | **11 passed in 13.04s**. Actual HTTP/DB/crypto path; oracle above. |
| From `aggregator`: `$env:PYTHONPATH='src'; python -m pytest tests/test_task_configuration_concurrency.py -q` | **5 passed in 3.28s**. |
| From `aggregator`: `$env:PYTHONPATH='src'; python -m pytest -q` | **73 passed, 1 failed, 4 warnings in 97.01s**. The one failure is the existing unsupported legacy dense `scripts/test_crypto.py::test_ndd_fe_pipeline`, raising `ValueError: Invalid ciphertext format`. It was not hidden or changed. |
| From `backend`: `npx.cmd tsc --noEmit` | Exit 0; no diagnostics. |
| From repository root: `python -m py_compile nife_protocol_v2\protocol.py tp_client\authority.py tp_client\cli.py tp_client\server.py fl_client\src\crypto\nife_v2.py aggregator\src\state\nife_v2_config.py aggregator\src\crypto\nife_v2.py aggregator\src\main.py` | Exit 0. |
| From backend: `npm.cmd exec prisma -- validate --schema prisma/schema.prisma` | Exit 0; canonical schema valid. |
| From backend: `npm.cmd exec prisma -- validate --schema prisma/fresh/schema.prisma` | Exit 0; fresh schema valid. |
| From backend, disposable DB `healchain_nife_v2_schema_test`: `npm.cmd exec prisma -- migrate status --schema prisma/fresh/schema.prisma` | Exit 0; 3 migrations found, database up to date. |
| Same disposable DB: `npm.cmd exec prisma -- migrate diff --from-url $env:DATABASE_URL --to-schema-datamodel prisma/fresh/schema.prisma --exit-code` | Exit 0; `No difference detected.` |
| Same disposable DB: `npm.cmd exec prisma -- migrate deploy --schema prisma/fresh/schema.prisma` | Exit 0; `No pending migrations to apply.` (second invocation). Initial fresh deployment applied baseline, M2 lease, and v2-session migrations. |
| From contracts: `npm.cmd run compile` | Exit 0; Hardhat reported no contracts/tests needed compilation. This did not execute contract regression tests. |
| From repository root: `git -c safe.directory=C:/repos/healchain diff --check` | Exit 0; no whitespace errors. Git printed only line-ending conversion warnings. |

An initial `py_compile` invocation accidentally included a TypeScript `.ts` file and failed with Python `SyntaxError: invalid decimal literal`; the corrected Python-only command above passed. This was a command composition error, not a source defect.

Prisma client generation was attempted but Windows returned `EPERM` while renaming a locked `query_engine-windows.dll.node`. A temporary-schema generation attempt also failed because Prisma inferred `C:\` as the package root and attempted to install Prisma there; checks found no root `package.json` or `node_modules` created. The already installed Prisma client was usable by the integration and TypeScript check, but a clean regeneration was not verified.

The check `python -c "import tensorflow"` from `fl_client` failed with `ModuleNotFoundError: No module named 'tensorflow'`. `fl_client/local_data/chestxray/images` and `labels.json` were absent. No local-model training smoke test was possible, and this report does not claim one.

## K. Integration coverage

The primary integration test is `tests/nife_v2/test_backend_http_integration.py::test_real_backend_tp_and_aggregator_nife_v2_m4_flow`. It starts an actual Express server backed by the named disposable PostgreSQL database and a TP Flask server on loopback; enrolls and authorizes via actual TP HTTP; submits actual FL v2 encrypted submissions with Python EIP-191 wallet proofs through backend HTTP; retrieves submissions using the actual aggregator receiver; invokes `HealChainAggregator._secure_aggregate` and its v2 dispatcher; calls TP finalization; relays and reads back the encrypted functional-key envelope through backend; decrypts, aggregates and BSGS-recovers; then compares the result with the independent oracle.

The harness seeds the task and verified participant rows through a disposable test helper instead of executing the frontend M1 flow. Its main TP fixture injects a verifier callback. A separate test starts a disposable Hardhat node, deploys actual `HealChainEscrow` bytecode locally, publishes/funds a synthetic task, and checks the actual authority chain-read verifier. No M5 feedback, candidate publication, M6, M7, real model, external stake service, or full lifecycle transition was included. The test is strong local M2/M4 evidence only.

No mock replaces the TP authority, HTTP receiver, backend wallet-auth verifier, Prisma persistence, aggregator aggregation, or BSGS in the main test. The database seed helper and the main integration's chain-verifier callback are explicit test substitutions. The separate Hardhat test covers the chain verifier against a real local escrow deployment.

## L. Performance measurements

Measurements are from the latest 3-miner, 4-coordinate synthetic run on the local Windows environment. They are not scalability estimates:

| Measurement | Observed value |
|---|---:|
| Miner mask derivation | 0.00069-0.00105 s per miner |
| Miner EC point encryption | 0.00295-0.00443 s per miner |
| Miner transport encryption | 0.00168-0.00198 s per miner |
| Per-miner opaque envelope size | 2,075 / 2,075 / 2,345 bytes |
| Total three-submission opaque envelope bytes | 6,495 bytes |
| TP coordinate functional-key generation | 0.00768 s |
| TP total release | 0.03253 s |
| Functional-key plaintext payload / encrypted envelope | 991 / 2,739 bytes |
| Functional-key envelope transport overhead | 1,748 bytes |
| Aggregator submission envelope decryption | 0.00865 s |
| Weighted EC point aggregation | 0.01269 s |
| Mask cancellation and inverse scalar | 0.01963 s |
| Signed BSGS recovery | 2.82844 s |
| Total v2 aggregation | 2.90848 s |
| Python traced peak allocation during aggregate | 47,284 bytes |
| Eligible / suppressed coordinates | 3 / 1 (25% suppressed) |

Traced memory is Python `tracemalloc` allocation, not total process RSS. BSGS dominates this tiny test. No dimension/client scaling claim is inferred.

## M. Security assumptions and limitations

- The publisher/TP authority is trusted to authorize the roster, weights and accepted set. Existing contracts do not independently bind the full roster.
- The aggregator sees each decrypted transport payload, including individual NIFE points and sparse indices. The publisher derives each coordinate mask. Publisher-aggregator collusion can recover individual values; the design does not claim resistance to that collusion.
- Threshold two prevents trivial singleton-coordinate release only under a non-colluding contributor assumption. Sparse index sets, participant IDs, weights, dimensions, counters and contributor counts leak. Suppression outputs zero and can affect model convergence. A stated collusion bound `t` requires `k_min >= t + 2` to retain at least two unknown contributions.
- No proof that an encrypted gradient was honestly computed, that score commitments correspond to gradients, or that participants follow training semantics is provided. No differential privacy, Byzantine robustness, score manipulation resistance, formal simulation proof, or general collusion resistance is established.
- ECDH/KDF and signatures rely on P-256 and SHA-256 implementations; tests establish interoperability/correctness on fixtures, not a security reduction.
- TP HTTP uses a bearer token but no built-in TLS. Remote authority use needs isolated networking and TLS. SQLite one-use semantics rely on a single trustworthy state DB; restore/rollback/multi-host coordination are unresolved.
- Aggregator NIFE key reuse with its registered P-256 candidate-signature identity is a residual key-separation concern. EVM, NIFE and transport values are distinct from each other.
- Backend DB status, TP SQLite status and on-chain status are not one atomic transaction. Retries can encounter partial relay state.

## N. Operational setup and reproduction commands

The complete PowerShell-oriented setup, TP key lifecycle, CLI workflow, component startup examples, environment templates, and failure guidance are in `tp_client/README.md`. Templates are `tp_client/nife-v2.env.example`, `backend/nife-v2.env.example`, `aggregator/nife-v2.env.example`, and `fl_client/nife-v2.env.example`; they intentionally contain blank secret values.

For Python import resolution, run aggregator commands from `aggregator` with `$env:PYTHONPATH='src'`. Shared v2 primitives import from repository root with lower precedence so they do not shadow component `crypto` packages. The v2 integration reproduction requires a loopback disposable PostgreSQL URL whose database name includes `test`; the harness rejects a non-loopback or non-test URL.

V2 M1 provisioning is not a ready one-command workflow. The task UI now permits explicit `protocolVersion` and `incentiveVersion` selection, but does not perform publisher key enrollment, descriptor construction, wallet/P-256 proofs, or final-manifest approval. Operators must assemble those values from verified M2 state. Do not use placeholder addresses/commitments in README examples.

## O. Manuscript synchronization requirements

The manuscript may describe the per-coordinate construction only as an implemented research prototype for the explicit v2 path, with the exact code equations and suppression behavior. It must say that publisher approvals are operator-mediated and full M1-M7 and real training were not verified. Do not claim:

- v2 is the default or used by all existing tasks;
- legacy NDD-FE is mathematically equivalent to this NIFE v2 construction;
- exact weighted-mean reconstruction on suppressed coordinates;
- individual-update privacy against publisher-aggregator collusion or against the aggregator alone;
- formal privacy, differential privacy, Byzantine robustness, honest-gradient validity, or score integrity;
- a complete reproducible ChestXRay training result from these tests.

## P. Remaining blockers and unfinished work

1. Add publisher enrollment, protocol selection and session/manifest approval UX or a reviewed operator service workflow; current v2 setup is manual.
2. Run a real small FL training smoke test with a supported TensorFlow environment and local synthetic dataset, then validate model dimension/order and full miner service submission.
3. Complete a single disposable end-to-end v2 run joining downstream candidate generation, M5 feedback, M6 publication and M7 settlement against actual backend state and local chain. Incentive v2 contract settlement now has separate local contract evidence; this does not establish that joined lifecycle.
4. Review NIFE vs candidate-signature key coupling; define secure TP SQLite backup/restore/multi-instance controls and TLS/network operation.
5. Review existing-database migration rollout separately; only fresh-install migration path was validated here. Prisma client regeneration hit Windows EPERM.
6. Continue to treat the legacy dense test failure and known v1 privacy/correctness issues separately. Do not route v2 tasks through dense or legacy key fallback paths.
7. Obtain a formal cryptographic analysis before making security guarantees.

## Q. Final readiness assessment

**PARTIALLY IMPLEMENTED.** The v2 M2/M4 research prototype is implemented and integration-tested against actual local HTTP/database/crypto components with exact synthetic oracle agreement. The task does not qualify for `IMPLEMENTED AND INTEGRATION-TESTED` because the user-facing enrollment/task lifecycle, actual training, downstream candidate/M5/M6/M7 integration and fresh Prisma client generation were not fully verified. It also does not qualify as complete implementation of the entire requested workflow. Do not freeze it as a production protocol or present tests as a formal privacy proof.

## R. Incentive v2 follow-on (2026-12-18)

This follow-on adds an opt-in score-incentive version to the existing NIFE v2 branch. It does not replace the prior report's M2/M4 equations or establish new privacy properties. Starting HEAD for this follow-on was `762a27b728b485a63cf8f0324b6d71b083130320`; a pre-existing local `.env.development` change was preserved without reproducing its contents.

`Task.incentiveVersion` defaults to 1; value 2 requires `nife_p256_coord_v2` and a maximum of 64 participants. The frontend now exposes explicit task protocol/incentive selection and chain-derived settlement display. Publisher enrollment, session construction and approval remain operator-mediated. The FL-client keeps the existing quantized-gradient L2 score and precision. Incentive v2 computes SHA-256 of canonical sparse ciphertext JSON as `payloadHash`, derives a typed Keccak-256 commitment after that digest exists, and asserts the transport envelope retains the same digest. The outer envelope digest remains separate. The Python, TypeScript and Solidity implementations agree on the deterministic vector documented in `INCENTIVE_MECHANISM_V2.md`.

On-chain M6 v2 stores accepted miners, score commitments, payload hashes, round, session and approved final-manifest hash. `RewardDistribution` validates reveals against the accepted payload, computes a floor median of valid reveals after the reveal/dispute windows, caps each revealed score, and routes integer rounding residue to the aggregator. If no positive capped score remains, it returns the entire escrow to the publisher. The backend and frontend distribution paths finalize the v2 settlement before calling distribution. V1 tasks retain the legacy branch.

Executed evidence for this follow-on:

- Local in-process Hardhat actual-contract harness: **60 assertions passed** on the latest run. It includes five-miner score inflation, heterogeneous honest scores, one and two valid reveals, exclusion of unrevealed miners, all-zero refund, maximum permitted score, typed commitment substitutions, duplicate reveal/finalization rejection, invalid-reveal exclusion at finalization, accepted-set replacement rejection, and 64-participant settlement.
- Python incentive commitment tests: **17 passed**. TypeScript vector/mutation script passed. The shared Solidity/Python/TypeScript vector was `0xdf87564e8880bb4957913bac9b999d99483c94530e73070a1e1043bd00d63c12` on the synthetic chain ID and test addresses.
- NIFE v2 pytest suite after correcting the miner digest-source mismatch: **27 passed, 1 environment-gated skip**. FL validation suite: **12 passed**. Full aggregator suite: **68 passed**; the separately run legacy dense pipeline still fails with `ValueError: Invalid ciphertext format`.
- Both Prisma schemas validate. The additive `20261218120000_incentive_v2` migration was applied to the named disposable local database; a repeat deployment had no pending migrations and schema diff was empty. Backend TypeScript no-emit passed.
- Windows Prisma client generation still failed with `EPERM` replacing the query-engine DLL. Frontend TypeScript and focused lint checks still report pre-existing project diagnostics. Python 3.14 lacks TensorFlow/h5py; the actual three-miner HTTP/PostgreSQL/FL-training integration remained skipped. C: reported zero free bytes, so no package install, new local DB cluster, or full frontend build was attempted.

The reproducible local contract measurements, including the 1x/2x/5x/10x/50x/100x reported-score scenarios and two-/three-colluder cases, are in `experimentation_and_result_Analysis/experimentation_results/incentive_v2_contract_regression.json`. The five-miner single-inflator payout stayed at `0.18 ETH` under capping for every tested factor, versus an analytically calculated uncapped reference rising to `0.865384615384615384 ETH` at 100x. Three of five colluders shifted the median and captured `99.33%` of the miner pool. This is evidence that the mechanism mitigates a lone score outlier under the fixture assumption, not general collusion resistance.

The full M1-M7 v2 lifecycle is **not verified**. The actual backend/TP/three-FL-client/PostgreSQL integration requires an explicitly named test database and TensorFlow; neither was available. The candidate/M5/M6 backend path, publisher final-manifest approval transport, on-chain accepted-set binding and M7 contract behavior are not demonstrated together on one task. Contract-only M7 tests do not establish that end-to-end path. Score commitments bind values but do not prove they are true update norms; scaled or malicious updates can still affect the global model. Current classification remains **PARTIALLY IMPLEMENTED**.
