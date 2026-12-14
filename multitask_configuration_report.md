# HealChain Multi-Task Configuration Remediation Report

## 1. Assessment

**The confirmed in-process task configuration race is corrected in source and passes deterministic isolated concurrency tests.** Each task now receives a validated, frozen `TaskConfiguration`; the API no longer changes task identity or public-key values in `os.environ`, and same-task startup is reserved atomically. Two tasks with different synthetic P-256 scalars and corresponding Ethereum addresses reached publication concurrently and completed with task-scoped nonce proofs.

This is source and isolated-test verification. It is not a live backend, PostgreSQL, or blockchain integration run. The earlier cross-curve scalar reuse remains: the existing scalar is still used for P-256 and EIP-191 wallet signing.

## 2. Root cause

`aggregator/src/api_service.py` previously launched a thread before registering it in `running_aggregators`. Simultaneous start requests could both observe no registration and launch duplicate work. Each worker then changed and restored process-wide `TASK_ID` and `AGGREGATOR_ADDRESS`.

The race extended beyond the API worker. `aggregator/src/utils/env_sync.py::sync_task_keys_to_env` assigned task-specific address and public-key metadata into process environment and persisted it to the shared `.env` file. `HealChainAggregator` instantiated per-task senders, but `BackendSender._create_publish_auth_proof` read `AGGREGATOR_SK` and `AGGREGATOR_ADDRESS` from `os.environ` when publishing. `KeyManager` similarly loaded task keys from environment. Interleaving task threads could therefore mix task IDs, addresses, and public metadata or fail closed during key checks/publication.

The previous configuration only provided one `AGGREGATOR_SK`, so it could not serve different selected wallet identities in one process even if the environment race were removed. No other multi-key source existed in the inspected code.

## 3. Task configuration and credential flow

`aggregator/src/state/task_config.py` adds:

- Frozen `TaskConfiguration` containing task ID, selected Ethereum address, the existing P-256 scalar, aggregator P-256 public key, publisher P-256 public key, and the optional existing FE fallback scalar. Private scalar fields are omitted from representations.
- Frozen `TaskKeyRegistry`, which snapshots credentials once at service startup and keeps its address-to-scalar mapping read-only.
- Validation that the configured scalar derives the selected Ethereum address and the backend-provided P-256 aggregator public point. The publisher point is parsed and validated before task startup.

The API obtains the selected task's address and public keys from `BackendReceiver.fetch_task_public_keys()`, verifies those metadata belong to the requested task, resolves the matching scalar from the startup-loaded registry, and constructs the immutable task config. Metadata and scalar values are not copied into process environment or written to `.env` during task startup.

For multiple selected identities, configure `AGGREGATOR_KEYRING` as a protected startup secret containing a JSON object mapping each selected address to its existing scalar, for example `{"<wallet-A>":"<scalar-A>","<wallet-B>":"<scalar-B>"}`. Do not include real values in source control or logs. The legacy single-identity `AGGREGATOR_SK` setup remains supported. Setting both credential sources is rejected to avoid ambiguity. No new EVM key or signing construction was introduced.

## 4. Dependency injection and behavior

- `api_service.py` configures the immutable registry once before accepting requests and passes each validated `TaskConfiguration` to `HealChainAggregator`.
- `HealChainAggregator` retains the config and passes it to `KeyManager` and `BackendSender`; task metadata retrieval is checked against the instance task ID.
- `KeyManager` reads the P-256 scalar and task public keys from the config. Functional-key derivation input ordering, hash primitive, curve, scalar reduction, and ciphertext/aggregation operations remain unchanged. The log that printed the numeric functional key was removed.
- `BackendSender` reads its task ID, wallet address, and signing scalar from its config. It keeps the existing `aggregator.publish` action, task ID resource, EIP-191 signing implementation, one-time nonce acquisition, and publication request fields. No nonce proof is cached or reused.
- `/api/public-keys` now requires `taskID` and returns keys fetched for that task. Repository search found no in-repository caller of the aggregator-local endpoint; miner key retrieval continues through the backend task-specific route.
- `env_sync.py` no longer mutates `os.environ` or `.env`. It provides only an explicit public-key JSON snapshot export requiring a caller-selected output path; normal task execution does not call it.
- `start_api_service.py` loads the credential registry before serving requests. `start_aggregator.py` retains `TASK_ID` as a one-task CLI selector and no longer requires task public keys or `FE_FUNCTION_KEY` in the environment when backend metadata is available.

The only execution lock is the short `running_aggregators` registration/state lock. It is not held while a task runs. Reservation and `Thread.start()` occur under the lock; worker cleanup removes only its own registration. Completion and exceptions clean up the map entry.

## 5. Two-task concurrency evidence

`tests/test_task_configuration_concurrency.py::test_different_task_identities_publish_concurrently_without_environment_cross_talk` forces both API requests to fetch metadata together, then forces both task workers to run together and both senders to request nonces together. It uses actual `TaskConfiguration`, registry resolution, `BackendSender.publish_payload`, and EIP-191 signing with synthetic scalar values.

The test verifies that:

- Both distinct task workers reach the concurrent barrier and both requests return success.
- Task A requests action `aggregator.publish`, resource `task-A`, and wallet A; Task B requests the same action, resource `task-B`, and wallet B.
- Each publication body contains its own task ID and address.
- Recovering each EIP-191 signature yields that task's configured address.
- Both calls complete successfully and the running-task registrations are removed.
- The relevant process environment values are unchanged.

Separate tests send two same-task starts concurrently and observe one success and one duplicate response; confirm a completed task can be started again; and confirm an exception during task execution does not leave a stale entry. The barrier in the two-identity test demonstrates independent task progress without a global execution lock.

## 6. Cryptographic and payload compatibility

No NIFE/NDD-FE construction, P-256 operation, key derivation formula, miner signature format, payload serialization, aggregation mathematics, BSGS code, backend authentication semantics, or HTTP publication payload fields were changed.

The new KeyManager regression test calculates the expected Keccak-256 functional-key scalar independently from the canonical publisher/miner-key/task/nonce string and compares it to the actual `KeyManager.load()` result. It also sets stale environment key values and verifies the manager uses the task configuration. The existing sender regression verifies the publication fields and EIP-191 signature recovery. Existing sparse validation, EC, aggregation, and integration test suites passed.

## 7. Environment reference audit

No task worker in `api_service.py`, `main.py` orchestration, `KeyManager`, or `BackendSender` reads or writes `TASK_ID`, `AGGREGATOR_ADDRESS`, `AGGREGATOR_PK`, or `TP_PUBLIC_KEY` through task-mutated process environment. `env_sync.py` has no runtime environment or `.env` mutation. Search found no `os.environ` mutation in `aggregator/src`.

Remaining environment reads are startup or process-wide configuration:

- `AGGREGATOR_KEYRING` or legacy `AGGREGATOR_SK`, plus optional `FE_FUNCTION_KEY`, are snapshotted at startup into the immutable registry. The interactive legacy key prompt runs before API task threads start.
- `TASK_ID` remains a selector for standalone single-task CLI startup; API task workers receive task ID from `TaskConfiguration`.
- `AGGREGATOR_MAX_ROUNDS` remains a process-wide fallback when backend task metadata omits a max-round value.
- Backend URL, timeouts, logging, server port, aggregation tuning, model/evaluation settings, and similar deployment/runtime settings remain environment-driven.
- The pre-existing opt-in `PERSIST_AGGREGATOR_SK_ON_START=1` behavior can still persist the legacy single scalar to `.env`; it is disabled by default and is not used by normal API task startup. The keyring itself is not written to `.env` by this change.

## 8. Files changed

- `aggregator/src/state/task_config.py` — new immutable task config and startup credential registry.
- `aggregator/src/api_service.py` — per-task config construction, task-specific public-key retrieval, atomic startup and cleanup.
- `aggregator/src/main.py` — task config injection and removal of runtime environment synchronization.
- `aggregator/src/state/key_manager.py` — consume task-local key material and remove functional-key value logging.
- `aggregator/src/backend_iface/sender.py` — consume task-local signing identity; publication protocol fields unchanged.
- `aggregator/src/utils/env_sync.py` — replace runtime env/`.env` synchronization with explicit public-key snapshot export.
- `aggregator/scripts/start_api_service.py` — load single-key or keyring credentials before serving.
- `aggregator/scripts/start_aggregator.py` — align standalone configuration validation with task-scoped backend metadata.
- `aggregator/tests/test_backend_sender_auth.py` — update sender tests for injected immutable config and validate immutability.
- `aggregator/tests/test_task_configuration_concurrency.py` — new concurrent identity, duplicate start, cleanup, keyring, and key-derivation regressions.

No backend, contract, FL-client, cryptographic algorithm, audit evidence, or deployment files were changed. No database, live service, or chain was accessed.

## 9. Tests and checks

| Command | Result |
| --- | --- |
| From `aggregator/`: `python -B -m pytest -q tests/test_backend_sender_auth.py tests/test_task_configuration_concurrency.py tests/test_security_input_validation.py tests/test_crypto/test_ndd_fe.py tests/test_crypto/test_ec_utils.py tests/test_aggregation/test_aggregator.py tests/integration/test_end_to_end.py` | **38 passed**. Includes the forced two-identity concurrency, duplicate startup, task cleanup, EIP-191, functional-key, sparse validation, EC, aggregation, and aggregator integration tests. |
| From `aggregator/`: `python -m py_compile src/api_service.py src/main.py src/state/key_manager.py src/state/task_config.py src/backend_iface/sender.py src/utils/env_sync.py scripts/start_api_service.py scripts/start_aggregator.py tests/test_backend_sender_auth.py tests/test_task_configuration_concurrency.py` | **Could not write the default `.pyc` output:** Windows returned `WinError 5` while replacing `src/state/__pycache__/key_manager.cpython-314.pyc`. The exact same files compiled successfully using the temporary-output command below. |
| From `aggregator/`: `python -B -c "import pathlib, py_compile, tempfile; files=['src/api_service.py','src/main.py','src/state/key_manager.py','src/state/task_config.py','src/backend_iface/sender.py','src/utils/env_sync.py','scripts/start_api_service.py','scripts/start_aggregator.py','tests/test_backend_sender_auth.py','tests/test_task_configuration_concurrency.py']; td=tempfile.TemporaryDirectory(); [py_compile.compile(p, cfile=str(pathlib.Path(td.name)/(str(i)+'.pyc')), doraise=True) for i,p in enumerate(files)]; td.cleanup(); print('py_compile to temporary directory: PASS')"` | **Passed** for all changed Python source, scripts, and tests. Temporary bytecode was removed. |
| From `backend/`: `node --import tsx --test test/submissionSecurity.test.ts` | **10 passed**. The test uses mocked Prisma operations and verifies existing P-256 submission signature behavior and identity/round/replay checks; no database connection was made. |
| From repository root: `git -c safe.directory=C:/repos/healchain diff --check` | **Passed**. Git printed line-ending normalization notices for existing CRLF files; no whitespace errors were reported. |

Database-backed backend nonce and M6 route suites were not run in this turn because no `DATABASE_URL` for a disposable local PostgreSQL database was configured. No production database was accessed. Backend source was not changed. The prior M6 audit's DB-backed results remain historical evidence, not a rerun for this task.

## 10. Remaining limitations

- The deployment must securely provide every task wallet scalar needed by one process in the startup keyring, or continue using the legacy single-key mode for one identity. Missing or mismatched credentials fail before launching a task. The keyring is a new configuration format and requires deployment setup; this change does not provision secrets.
- Existing P-256/Ethereum scalar reuse remains by design in this task. No separate EVM key was introduced.
- `/api/public-keys` callers outside this repository must now provide `taskID`; no internal caller was found.
- Backend wallet-auth nonce persistence/concurrency and selected-aggregator authorization were not re-executed here because they require disposable PostgreSQL. The backend files were unchanged.
- No full live M6 task, database workflow, backend-to-aggregator network request, or chain publication was executed.

## 11. Readiness

**Ready for another integrated M6 audit at source and isolated-test level.** The specific process-wide identity/key race and same-task registration race have deterministic regression coverage. A live integration audit is still needed to verify deployment keyring provisioning, API startup wiring in the target service manager, backend-selected identity metadata, and actual publication handoff. This report does not claim live M6 completion.
