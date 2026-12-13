# T4 — Protocol Security and Adversarial Validation Audit

## Overall assessment: FAIL

The tests found concrete correctness and protocol-control defects: NaN gradients pass the miner's range checks and become a huge accepted score; the dense decryption path did not produce the plaintext oracle points for a deterministic actual-encryption fixture; an authenticated, correctly signed off-curve sparse point passes collection and makes the production aggregation/BSGS call fail; repeated accuracy reveals are accepted and extend the miner reveal deadline; and an escrow publisher can reclaim funds after a block has been published, leaving distribution impossible. `BlockPublisher.publishBlock` is also callable by an arbitrary account.

No production source, contracts, dependency versions, or configurations were changed. The local Hardhat test config and contract harness are isolated audit files. The synthetic fixtures contain only test values.

Labels below distinguish **source verified**, **executed**, **inferred**, and **not verified**.

## 1. Source inspected and actual paths

### Miner scoring

- `fl_client/src/tasks/lifecycle.py`: computes gradient, calls `dgc_compress`, quantizes, checks quantized range, calculates `gradient_l2_norm`, commits the score, encrypts, signs, then submits.
- `fl_client/src/training/gradient.py`: `validate_gradient_bounds()` checks `grads.abs().max() > max_magnitude`; `compute_gradient()` invokes this before DGC.
- `fl_client/src/model_compression/dgc.py`: `dgc_compress()` clamps only when given a bound, then retains top-k values.
- `fl_client/src/utils/quantize_gradients.py`: `quantize_gradients()` clamps then casts to int64 (truncation toward zero); `validate_quantized_range()` checks `abs().max()`.
- `fl_client/src/scoring/norm.py`: `gradient_l2_norm()` returns `torch.norm(...).item()` without finite-value validation.
- `fl_client/src/commit/commit.py`, `fl_client/src/utils/serialization.py`: score is encoded as a scaled unsigned integer and committed with nonce, task ID and miner address.
- `aggregator/src/aggregation/collector.py`: `collect_and_validate_submissions()`, `_validate_submission_structure()` and `_verify_submission_signature()` validate structure and miner ECDSA signature.

### Submission and aggregation

- Backend path: `backend/src/api/aggregatorRoutes.ts` `POST /submit-update` → `backend/src/middleware/auth.ts` `requireWalletAuth` → `backend/src/services/trainingService.ts` `submitGradient()` → Prisma `Gradient` row. Aggregator polls via `aggregator/src/backend_iface/receiver.py` → `aggregator/src/aggregation/collector.py` → `aggregator/src/aggregation/aggregator.py` `secure_aggregate()` → sparse/dense decryptor in `aggregator/src/crypto/ndd_fe.py` → `aggregator/src/crypto/bsgs.py`.
- `aggregator/src/crypto/ndd_fe.py`: sparse `ndd_fe_decrypt_sparse()` subtracts each miner's supplied base mask; dense `_ndd_fe_decrypt_serial()` weights ciphertext points and subtracts one `pkTP * skFE` term.
- Backend round/submission state: `backend/src/services/trainingService.ts`, `backend/src/services/aggregationService.ts`, `backend/src/api/aggregatorRoutes.ts`, and `backend/prisma/schema.prisma`.

### Contracts

- `contracts/src/HealChainEscrow.sol`: `publishTask()`, `refundPublisher()`, `releaseReward()`.
- `contracts/src/BlockPublisher.sol`: both `publishBlock()` overloads and `markDistributed()`.
- `contracts/src/RewardDistribution.sol`: `revealAccuracy()`, `revealScore()`, `distribute()` / `_distribute()` and payout helpers.
- Existing Solidity test files under `contracts/test/` were inspected. The repository's current Hardhat command did not execute those TypeScript/JavaScript tests; details are below.

## 2. Scoring manipulation and server-side verification

**Source verified:** The score is a miner-side norm of the compressed, quantized update. It is not computed independently by the backend or aggregator. The miner commits the score, and later reveals it. The submission signature covers task ID, serialized ciphertext, score commitment and miner public key; it does not prove that the committed score is the norm of the encrypted update. The score commitment is not mathematically linked to the ciphertext.

`compute_gradient()` rejects finite magnitudes above `MAX_GRAD_MAGNITUDE` before the lifecycle passes gradients to DGC with that same bound. Thus DGC's clamp is present but does not clip oversized finite gradients in the normal lifecycle; those inputs already raise. Quantization separately clamps to its int64-safe range and truncates toward zero. The score is an L2 norm, not a normalized contribution score; output update normalization occurs later in the aggregator by the sum of weights.

**Executed with actual production functions:** `t4_scoring_harness.py` used synthetic tensors and called the actual gradient bounds, DGC, quantization, range validation and norm functions.

| Input | Outcome |
|---|---|
| `[3,4]` | Quantized `[3000000,4000000]`; score `5.0` |
| `[0,0]` | Quantized `[0,0]`; score `0.0` |
| `[NaN,1]` | Bounds accepted; quantized `[-9223372036854775808,1000000]`; range check accepted; score `9223372013568.0` |
| `[+Inf,1]` | Rejected by gradient magnitude check |
| `[1e30,-1e30]` | Rejected by gradient magnitude check |

The NaN path is a confirmed defect: NaN compares false to the `>` bound check; conversion to int64 produces the minimum int64 value; `abs(int64_min)` overflows back to a negative value, so the max-range check accepts it. DGC clipping does not sanitize NaN. In this test the resulting score was finite but grossly out of the expected range, and the unsigned score encoder can encode it. No independent server-side score-to-gradient validation exists.

**Not verified:** No live miner/backend runtime with database was available or started. The tests above exercised the actual local numerical functions, not model training or an API request.

## 3. Encrypted aggregation versus plaintext oracle

### Sparse path

**Executed:** The existing actual miner fixture and aggregator harness were run again. Two miner vectors were `[-2,0,3,0,1]` and `[0,4,-1,0,-1]`, with weights `[2,3]`. The independent oracle was `q[j] = Σ y[i]·delta[i][j]`.

| Coordinate | Expected raw integer | Recovered raw integer | Match |
|---:|---:|---:|:---:|
| 0 | -4 | -4 | Yes |
| 1 | 12 | 12 | Yes |
| 2 | 3 | 3 | Yes |
| 3 | 0 | 0 | Yes |
| 4 | -1 | -1 | Yes |

Actual output before normalization corresponds to `[-4,12,3,0,-1]`; returned normalized floats were `[-8e-07,2.4e-06,6e-07,0.0,-2e-07]`, matching `q/(10^6·5)`. This verifies this sparse fixture only, not general privacy or protocol correctness.

### Dense path

**Executed with actual `encrypt_update()` and `ndd_fe_decrypt()`:** vectors `[[1,-2,0],[3,0,-1]]`, weights `[2,3]`, `skA=7`, `pkTP=11G`, and test `skFE=13`. Independent raw integer oracle: `[11,-4,-3]`. The actual decryptor returned EC points matching the oracle points `[q[j]G]` at **0 of 3** coordinates.

The source equation explains the mismatch. Miner ciphertext is `U_i[j]=r_iG+delta_i[j]pkA`. Dense aggregation returns after inverse-`skA`:

`q[j]G + (Σ_i y[i]r_i - sTP·skFE)·skA^-1·G`.

It equals the plaintext oracle only if the mask relation `Σ_i y[i]r_i = sTP·skFE (mod N)` holds. The inspected miner and aggregator code do not establish this relation, and the deterministic fixture did not satisfy it. BSGS was not run on these mismatching points because point equality already failed before integer recovery.

## 4. Malformed and altered submissions

**Executed with actual aggregator collector and production secure aggregation:** A synthetic miner signed a sparse payload containing an off-curve point encoding (`"1,2"`) with its own valid P-256 signing key. The collector accepted it because structural point validation checks hexadecimal `x,y` formatting but not curve membership. Passing the accepted submission to `secure_aggregate()` ended in `ValueError: BSGS failed at index 0`; recovery did not return a value. This is a confirmed malformed-input rejection gap and aggregation availability risk for a malicious participant. The backend sparse parser has the same point-format-only validation pattern.

**Executed, limited to collector API input:** If an input supplies a valid signature over a stale `message` field but changes the normalized ciphertext while retaining that message, `_verify_submission_signature()` accepts the changed ciphertext through its fast path. The test returned `stale_message_signature_accepts_changed_payload=True`.

**Reachability qualification:** The current backend-to-aggregator database relay does not persist or return the miner's `message` field; the aggregator reconstructs its signature message from stored ciphertext. Therefore the stale-message case is a confirmed weakness in the collector's optional-message interface, but this audit did not establish that the normal database relay supplies that field. The signed off-curve payload does not depend on this weakness and was accepted through the reconstructed-message path.

**Source verified, not separately executed in T4:** Collector rejects task-ID mismatch, missing required signature fields, invalid signatures, duplicate miner identities, duplicate sparse indices, negative/missing counters, unsupported protocol versions, and out-of-range sparse indices. It requires all counters in the aggregation batch to match but does not compare the counter to an authoritative current-round value.

## 5. Replay, identity, and backend state

- **Source verified:** `submitGradient()` checks task exists and is `OPEN`, checks for an existing `(taskID, minerAddress)` row, requires a registered miner and matching registered public key, and validates sparse JSON shape. The existing-submission check is a query followed by an insert, not an atomic uniqueness constraint; `Gradient` has only a non-unique index on `(taskID, minerAddress)`. Concurrent duplicate requests can race; the collector later drops duplicate identities within a fetched batch. This race was not executed against a live DB.
- **Source verified:** Backend stores the miner signature but does not verify it in `submitGradient()`. The aggregator performs signature verification later. Thus invalid signatures can occupy a miner's existing-submission slot and prevent a later valid submission for that task; runtime exploitation was not tested.
- **Source verified:** Wallet auth verifies the request body's `address` signature, but `/submit-update` does not compare that authenticated address with `minerAddress`. `submitGradient()` uses the supplied miner address and checks only that it is registered. A caller with their own valid wallet signature can target another registered miner's row; because the miner signature is deferred to the aggregator, this can be used to pre-occupy that row with an invalid submission. This is a source-confirmed path and an inferred denial-of-service consequence; no live database/API test was run.
- **Source verified:** Miner payload and canonical signature bind the task ID and ciphertext (which contains `ctr`), but there is no round field in the miner submission schema. Backend `resetRound()` increments `currentRound` and deletes gradients; the `/reset-round` route has no wallet-auth middleware. Submission acceptance does not compare `ctr` or signed data to an authoritative round nonce. Replayed old submissions for the same task can be resubmitted after a reset if task status is open; this is inferred from the source path, not demonstrated through a live DB.
- **Source verified:** A different task ID is rejected by the collector's task binding. Counter checks establish nonnegative integer and batch equality, not freshness. Score nonce is checked only during later contract reveal against the committed score preimage.
- **Not verified:** Live Prisma state, service identity, and DB/on-chain synchronization were not available. No backend service or database was started for this audit.

## 6. Contract adversarial tests

`npm.cmd test` exited zero but printed `No contracts to compile`, `No Solidity tests to compile`, and then an empty `Running Solidity tests` section. It executed **zero visible test cases**, so that result is not evidence of passing contract tests. The current repository config imports the ethers plugin but does not register it in the Hardhat 3 `plugins` array; existing tests use the older `hre.ethers` pattern and also contain calls/state variables that do not match current Solidity sources.

To execute actual current contracts on a local in-memory Hardhat network, `contracts/t4_local_contract_audit.ts` was run with an isolated test config. It produced:

```text
duplicate_task_commit=REJECTED ... 'Task exists'
permissionless_block_publish=ACCEPTED (caller=outsider)
wrong_accuracy_preimage=REJECTED ... 'Invalid accuracy reveal'
duplicate_accuracy_reveal=ACCEPTED score_deadline_extended= true
nonparticipant_score_reveal=REJECTED ... 'Miner not in participants'
wrong_score_preimage=REJECTED ... 'Invalid score reveal'
duplicate_score_reveal=REJECTED ... 'Already revealed'
permissionless_distribution_trigger=ACCEPTED (caller=outsider)
repeated_distribution=REJECTED ... 'Block already distributed'
late_accuracy_reveal=REJECTED ... 'Publisher reveal window closed'
refund_after_block_publication=ACCEPTED escrow_balance= 0
distribution_after_refund=REJECTED ... 'No reward'
local_hardhat_contract_audit=COMPLETE
```

Findings:

- **Confirmed contract defect:** `revealAccuracy()` has no `require(!accuracyRevealed[taskID])`. Repeating a valid reveal succeeds and resets `minersRevealDeadline`; the local call showed the deadline increased.
- **Confirmed contract defect:** `refundPublisher()` checks publisher, elapsed task deadline and `status != COMPLETED`, but does not check whether a block was published or accuracy revealed. After a block was published and its accuracy opened, the publisher reclaimed all escrow after the task deadline. Distribution then failed with `No reward`.
- **Confirmed source and executed behavior:** `BlockPublisher.publishBlock()` has no caller authorization. An outsider successfully published a block in the local test. This permits a caller to occupy the task's single publication slot with arbitrary nonzero model hash, aggregator, participant list and commits before the intended publisher service transaction.
- **Source verified and executed:** score reveal is restricted to published participants, checks the task/address-bound commitment, and rejects a duplicate. Invalid score and accuracy preimages and late accuracy reveals reject. Distribution is callable by an outsider, but payouts are computed from the contract's stored participant/reveal state and escrow; an outsider-triggered distribution succeeded in the local fixture and a second distribution rejected.
- **Not verified:** Contract deployment wiring and addresses on any live chain were not checked. Tests used synthetic local deployments only.

## 7. Security-claim alignment and manuscript corrections

No research manuscript file was present in the inspected repository paths or supplied with this task; manuscript statements cannot be quoted or reviewed individually. The following claims are unsupported by the implementation evidence available here and should be narrowed wherever they appear:

1. **Byzantine robustness:** no protocol-level aggregation or validation proof was established; a valid participant can submit a signed malformed point that passes collection and aborts recovery.
2. **Individual-update privacy from the aggregator:** sparse payloads expose base masks and sparse coordinates; the designated aggregator removes each miner's base mask. Prior T2 synthetic testing recovered a singleton-contributor coordinate individually. Do not claim sparse-path privacy equivalent to dense functional encryption.
3. **Trustworthy contribution scores:** score is client-calculated and committed, with no independent recomputation or ciphertext linkage. Commit–reveal enforces opening consistency, not score correctness.
4. **NIFE construction/security:** implementation uses NDD-FE terminology. Equivalence to manuscript NIFE is not supported without mathematical comparison of actual algorithms and security properties.
5. **Accuracy verification:** the contract proves a publisher's revealed integer matches its commitment; it does not evaluate a model or prove the metric is true.
6. **Incentive/escrow guarantees:** permissionless block publication, repeatable accuracy reveal, and publisher refund after publication undermine claims of exclusive publication control, fixed reveal windows and assured participant payout. Rewards are rule-based transfers, not evidence of fairness or incentive compatibility.

## 8. Recommended smallest corrections (not implemented)

- Reject non-finite gradients before clipping, quantization and scoring; make quantized range validation robust to int64 absolute-value overflow; add tests for NaN and infinities.
- Validate EC coordinates against P-256 in backend parsing and aggregator collection before accepting a submission; test that malformed points are rejected before `secure_aggregate()`.
- Reconstruct the canonical signed message from the validated, normalized fields and require exact equality before accepting a supplied message fast path.
- Bind the authenticated wallet to the submitted miner identity; verify miner signatures before reserving/creating a submission row; add a DB uniqueness constraint or transactional idempotency for task/miner submissions.
- Bind submissions to an explicit authoritative round/counter and reject stale values; require authorization on round reset.
- Add an accuracy-revealed guard; block publisher refunds once a block/reveal lifecycle begins (or otherwise coordinate escrow and publication state); authorize `publishBlock` through a trusted publisher/role or verifiable authorization.
- For dense mode, define and implement the mask relation that makes weighted miner masks cancel against the functional mask, then demonstrate raw oracle equality before claiming dense correctness.

These are recommendations only; no production changes were made.

## 9. Commands and outputs

Executed from `fl_client/`:

```powershell
C:\Python314\python.exe -u t4_scoring_harness.py
C:\Python314\python.exe -u t4_dense_fixture.py
```

Scoring output is the table in Section 2. The dense fixture producer called the actual `fl_client/src/crypto/nddfe.py` implementation and wrote `%TEMP%\healchain_t4_dense_fixture.json`.

Executed from `aggregator/`:

```powershell
C:\Python314\python.exe -u t4_aggregation_harness.py
C:\Python314\python.exe -u t2_aggregator_harness.py
```

T4 aggregation harness output:

```text
dense_expected= [11, -4, -3] point_matches= [False, False, False]
stale_message_signature_accepts_changed_payload= True
signed_offcurve_collector_accepts= True
signed_offcurve_secure_aggregate= ValueError BSGS failed at index 0
```

The T2 sparse rerun output included `expected=[-4,12,3,0,-1]`, `recovered=[-4,12,3,0,-1]`, `raw_match=true`, and normalized floats `[-8e-07,2.4e-06,6e-07,0.0,-2e-07]`.

Executed from `contracts/`:

```powershell
npm.cmd test
npx.cmd hardhat run --config t4_hardhat.config.ts t4_local_contract_audit.ts --network hardhat
```

`npm.cmd test` exited 0 but discovered no tests. The local Hardhat harness output is reproduced in Section 6. An initial `npm test` invocation was blocked by this shell's PowerShell execution policy; `npm.cmd` was used for the actual test command. The repo Hardhat config initially lacked plugin registration for `hre.ethers`; the isolated T4 config registered the already-installed plugin, without changing the production config.

## 10. Files created or modified

- `T4Report.md` — audit findings.
- `fl_client/t4_scoring_harness.py` — synthetic production scoring-path checks.
- `fl_client/t4_dense_fixture.py` — actual miner dense ciphertext fixture generator.
- `aggregator/t4_aggregation_harness.py` — dense oracle point comparison and adversarial collector/decryptor tests.
- `contracts/t4_hardhat.config.ts` — isolated local Hardhat 3 config with the existing ethers plugin registered.
- `contracts/t4_local_contract_audit.ts` — local-only actual contract deployment and adversarial call harness.
- `fl_client/t4a_dense_consistency_fixture.py` — deterministic synthetic P-256 key and actual miner ciphertext fixture producer.
- `backend/t4a_backend_derivation_harness.ts` — invokes the actual backend key derivation with an isolated synthetic Prisma metadata result.
- `aggregator/t4a_dense_consistency_harness.py` — backend/aggregator scalar comparison, dense/sparse point equations and BSGS oracle checks.

Temporary JSON fixtures were written under the OS temp directory. No existing production code, production configuration, dependency versions, existing tests, contract sources, or FL-client implementation files were modified; the new files listed above are isolated audit harnesses/configuration. No public deployment, commit or push was performed.

## T4A_DenseConsistencyReport — FAIL

### Scope and source functions

This follow-up replaces the earlier arbitrary `skFE=13` dense fixture with one shared, internally consistent synthetic task fixture. It invokes:

- Miner key/encryption code: `fl_client/src/crypto/keys.py::derive_public_key` and `fl_client/src/crypto/nddfe.py::encrypt_update`.
- Backend derivation: `backend/src/crypto/keyDerivation.ts::deriveFunctionalEncryptionKey`.
- Aggregator derivation: `aggregator/src/state/key_manager.py::KeyManager.derive_skfe_from_task`.
- Actual decrypt/recovery paths: `aggregator/src/crypto/ndd_fe.py::ndd_fe_decrypt`, `ndd_fe_decrypt_sparse`; `aggregator/src/crypto/bsgs.py::recover_vector`; `aggregator/src/aggregation/aggregator.py::secure_aggregate` for the sparse normalized result.

The backend function reads Prisma metadata. To execute the actual exported function without a live database, the isolated backend harness replaced only `prisma.task.findUnique` with a synthetic task object; it did not replace or copy the derivation function. Thus derivation logic was executed, while database persistence/query behavior was not verified.

### Synthetic key and metadata fixture

The fixture producer used P-256 private scalars `skTP=11`, `skA=7`, and miner encryption/signing scalars `[3,4,5]`. It executed actual `encrypt_update()` for each vector. Public points were checked against their private scalars in the aggregator process. Separate deterministic synthetic secp256k1 wallet keypairs supplied publisher/miner addresses to the mocked backend task record; only the publisher address enters FE derivation. No production credentials or database values were read.

Shared derivation metadata:

- Task ID: `T4A-DENSE-SYNTHETIC`
- Publisher address: `0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf`
- `nonceTP`: `0x` followed by `a5` repeated 32 times
- Miner public keys: actual P-256 public points derived from scalars 3, 4 and 5; canonical unprefixed lowercase hex `x,y` strings
- Aggregation weights: `[2,3,1]`
- Vectors: `[[1,-2,0,4,0],[3,0,-1,-4,0],[-2,5,0,1,0]]`
- Independent plaintext weighted integer oracle: `[9,1,-3,-3,0]`

Backend and aggregator both derived this exact test scalar:

`skFE = 24768397189220969586612497960372016103298495027952897932892236070980441889417`

**Executed:** `skFE_equal=true`; `pkTP=11G`, `pkA=7G`, and all three metadata miner public keys matched their synthetic private scalars. This establishes consistent derivation inputs and key pairs for this fixture. It does not establish the dense mask cancellation relation.

### Miner mask and dense cancellation equation

For each miner, the actual encryptor produced the returned base mask. Independently, the harness recomputed:

`shared_i = sk_i * pkTP`

`r_i = SHA256(x(shared_i)||y(shared_i)||ctr_be64||UTF8(taskID)) mod N`

`baseMask_i = r_i G`

All three independently computed `r_i G` points exactly matched the base masks returned by actual `encrypt_update()`.

From the actual source, dense ciphertext is:

`U_i[j] = r_i G + delta_i[j] pkA`, where `pkA = skA G`.

The dense aggregator applies integer weights to each `U_i[j]`, subtracts `skFE*pkTP` once per coordinate, then multiplies by `skA^-1 mod N`. Therefore its returned point is:

`[q[j] + (Σ_i y_i r_i - skFE·skTP)·skA^-1]G`,

where `q[j]=Σ_i y_i·delta_i[j]` and `pkTP=skTP·G`. Exact plaintext recovery requires:

`Σ_i y_i r_i ≡ skTP·skFE (mod N)`.

Executed fixture values:

- `Σ y_i r_i mod N` = `88414525914087080734345742237235013570125354216287286745345607130375536769052`
- `skTP·skFE mod N` = `40868190660718167927342583665277030076289534859210356576970078658647836694849`
- Residual `(Σ y_i r_i - skTP·skFE) mod N` = `47546335253368912807003158571957983493835819357076930168375528471727700074203`
- Mask cancellation: **false**

### Dense plaintext-point comparison

The actual `ndd_fe_decrypt()` output matched the independently reconstructed implemented-equation points at all five coordinates, confirming that the decryptor performed the source-level mask operation above. It matched the intended plaintext points `q[j]G` at **0 of 5** coordinates:

| Coordinate | Plaintext integer `q[j]` | Actual dense point equals `q[j]G` |
|---:|---:|:---:|
| 0 | 9 | No |
| 1 | 1 | No |
| 2 | -3 | No |
| 3 | -3 | No |
| 4 | 0 | No |

The dense BSGS step was **not run**: the requested gate was exact point equality before BSGS, and that gate failed. No recovered dense integers or normalized dense output are claimed.

### Equivalent sparse comparison

The same actual miner ciphertexts, vectors, task ID, counters, keys and weights were adapted to sparse submissions by retaining each vector's nonzero indices and corresponding ciphertext entries. The actual sparse decryptor removed each miner's own base mask before weighting. Its returned points matched the plaintext oracle at every represented coordinate; coordinate 4 was absent from every miner and was restored as zero.

**Executed:** actual `recover_vector()` returned `[9,1,-3,-3]` for sparse coordinates `[0,1,2,3]`; dense reconstruction produced `[9,1,-3,-3,0]`, exactly matching the independent oracle `[9,1,-3,-3,0]`. The actual `secure_aggregate()` sparse path returned `[1.5e-06,1.6666666666666665e-07,-5e-07,-5e-07,0.0]`; it matched `q/(10^6·sum(weights))` coordinate-wise within `rel_tol=1e-15`, `abs_tol=1e-20` (minor decimal representation difference only).

### Root cause and conclusion

The earlier test's arbitrary `skFE=13` was an invalid fixture for deciding whether backend/aggregator metadata derivation was consistent. T4-A corrected that limitation: the actual backend and aggregator functions now demonstrably derive the same scalar from identical metadata, yet the dense mask residual remains nonzero and every dense output point differs from the plaintext point.

This is a **genuine defect in the current dense protocol implementation under the tested production path**, not an artifact of the arbitrary scalar. The key derivation hashes publisher/miner/task/nonce metadata; miner masks hash each miner's publisher shared point, counter and task ID; no implementation step computes or verifies the required weighted-mask equality. The derivation agreement alone cannot make the relation hold. This tested failure plus the source-derived necessary equation means dense mode must not be described as plaintext-correct under these implementations. The exact behavior is confirmed for the synthetic fixture; this audit makes no claim that the residual is nonzero for every conceivable input (it is overwhelmingly expected for unrelated hash-derived scalars).

### Commands and outputs

Executed from `fl_client/`:

```powershell
C:\Python314\python.exe -u t4a_dense_consistency_fixture.py
```

Observed: the actual miner module path was `fl_client/src/crypto/nddfe.py`; three encryptions ran and wrote `%TEMP%\healchain_t4a_dense_fixture.json`.

Executed from `backend/`:

```powershell
npx.cmd tsx t4a_backend_derivation_harness.ts
```

Observed backend scalar `24768397189220969586612497960372016103298495027952897932892236070980441889417`; synthetic publisher address and three miner metadata keys were emitted. No database connection was made.

Executed from `aggregator/`:

```powershell
C:\Python314\python.exe -u t4a_dense_consistency_harness.py
```

Observed: `skFE_equal=true`, all public-key and base-mask point checks `true`, `mask_cancels=false`, dense plaintext point matches all `false`, dense implemented-equation matches all `true`, sparse raw match `true`, sparse normalized match `true`; dense BSGS skipped after the point-equality gate failed.

### T4-A files

- `fl_client/t4a_dense_consistency_fixture.py`
- `backend/t4a_backend_derivation_harness.ts`
- `aggregator/t4a_dense_consistency_harness.py`
- `T4Report.md` (this appended section and harness inventory)

No production code/configuration, dependency, database, contract, or protocol behavior was modified. No deployment, commit or push was performed.
