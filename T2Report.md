# T2 Sparse Aggregation Correctness Report

## Scope and conclusion

**Verified by executed test:** The actual sparse miner encryption and aggregator sparse aggregation/BSGS path reconstructed the expected weighted integer vector for the deterministic two-miner fixture below. This establishes correctness for the tested values and coordinate pattern; it is not a proof of the scheme or all boundary cases.

No production cryptographic code, miner code, aggregator code, contracts, dependencies, or configuration was modified. The two harness scripts are test-only files. The JSON fixture was written to the OS temporary directory and consumed by a separate process.

## Import layout and process isolation

Both projects use top-level packages such as `crypto`. The previous attempt inserted `fl_client/src` before `aggregator/src` in a single interpreter, allowing the FL-client `crypto` package to shadow aggregator `crypto`; the same precedence issue explains the unexpected `config.limits` import failure. Each process here ran from its component directory and added only that component's `src` directory.

Resolved module paths:

- Miner: `C:\repos\healchain\fl_client\src\crypto\nddfe.py`
- Aggregator pipeline: `C:\repos\healchain\aggregator\src\aggregation\aggregator.py`
- Aggregator decryptor: `C:\repos\healchain\aggregator\src\crypto\ndd_fe.py`
- Aggregator BSGS: `C:\repos\healchain\aggregator\src\crypto\bsgs.py`
- Aggregator limits: `C:\repos\healchain\aggregator\src\config\limits.py`

## Fixture and independent oracle

Synthetic vectors were held in the harness source as test-side oracle data, not read from the ciphertext fixture:

| Miner | Quantized vector | Weight |
|---|---|---:|
| 1 | `[-2, 0, 3, 0, 1]` | 2 |
| 2 | `[0, 4, -1, 0, -1]` | 3 |

Independent expected calculation: `q[j] = 2*v1[j] + 3*v2[j]`, giving `[-4, 12, 3, 0, -1]`.

Synthetic crypto inputs: aggregator secret scalar `skA=7`; corresponding P-256 public point `7G`; publisher public point `11G`; miner scalars `3` and `4`; task ID `T2-SYNTHETIC`; counter `9`; vector dimension `5`; protocol version `nddfe_sparse_v1`. No production values were used.

The miner process called the actual `encrypt_update(delta_prime=nonzero_values, ...)` from `fl_client/src/crypto/nddfe.py`, with returned base masks. It serialized actual format/version/counter/dimension/indices/ciphertext points/base masks to `%TEMP%\healchain_t2_sparse_fixture.json`. The aggregator process loaded that JSON as its ciphertext input. Its oracle vectors were separately hard-coded and used only to calculate the expected result.

## Actual implementation path and mathematics

**Verified by source inspection:** `encrypt_update` derives shared point `s_i*pk_TP`, hashes its serialized coordinates with the counter and task ID to derive `r_i`, sets `baseMask_i = r_i*G`, and encrypts each supplied integer `d_i[j]` as `U_i[j] = baseMask_i + d_i[j]*pk_A`. In the lifecycle caller, sparse indices are extracted from the dense quantized vector and values are passed in corresponding order; payload includes those indices and the base mask.

**Verified by source inspection and test:** `secure_aggregate` dispatches sparse inputs to `_secure_aggregate_sparse`, which passes sparse submissions to `ndd_fe_decrypt_sparse`. For each submitted coordinate, that function parses the miner's own base mask and computes `U_i[j] - baseMask_i = d_i[j]*pk_A`; it multiplies the result by that miner's integer weight, then adds points at the same coordinate across miners. After all miners are processed, it applies `skA^-1 mod N` once to each weighted coordinate point. Since `pk_A=skA*G`, the resulting point is `(sum_i y_i*d_i[j])*G`, recovered by the actual `recover_vector` BSGS function.

Each sparse coordinate is subtracted once for each submitted point using the base mask from that same miner. Coordinates are keyed by their integer index; absent coordinates contribute no point and are restored as zero when the dense vector is reconstructed. The test's coordinate 3 was absent from both payloads and recovered as zero. Weights were applied once, before point aggregation. The fixture used the same `skA=7` to derive `pk_A` and decrypt.

## Executed results

The actual `secure_aggregate` path completed without exception. The harness wrapped the module's `recover_vector` only to capture its returned raw integers; it delegated directly to the original BSGS function. The dense raw comparison, before dequantization and weight normalization, was:

| Coordinate | Expected integer | Recovered integer | Match |
|---:|---:|---:|:---:|
| 0 | -4 | -4 | Yes |
| 1 | 12 | 12 | Yes |
| 2 | 3 | 3 | Yes |
| 3 | 0 | 0 | Yes |
| 4 | -1 | -1 | Yes |

Recovered raw vector: `[-4, 12, 3, 0, -1]`; exact oracle equality: **true**. Sparse indices recovered were `[0, 1, 2, 4]`. The two nonzero-index sets differed and included coordinates contributed by only one miner.

The production pipeline's final float output was `[-8e-07, 2.4e-06, 6e-07, 0.0, -2e-07]`. This equals `q[j] / (1,000,000 * sum(weights))` for this fixture (`sum(weights)=5`). Dequantization happens before normalization in `secure_aggregate`; division by zero is prevented by positive-sum weight validation.

## Limitations and security observations

- The execution covers one small deterministic two-miner case with mixed signs, a zero coordinate, different weights, differing sparse index sets, an absent coordinate, and a singleton-contributor coordinate.
- BSGS near-boundary, out-of-range, malformed payload, duplicate-index, empty-update, inconsistent-dimension, and inconsistent-scale cases were not executed in this harness. No claim is made about those tests.
- Source has validation for positive `total_size`, protocol version, counter, index range, index/value list length, required base mask, weight count/type/sign and positive total weight. The sparse decrypt function shown checks each submission's `total_size` against the first only for nonzero-weight submissions; duplicate indices are not explicitly rejected and can be accumulated repeatedly.
- The serialized sparse payload exposes each `baseMask` in plaintext. The aggregator uses it to remove the per-miner mask before weighted point aggregation. This is an implementation observation, not a claim of privacy equivalence to dense FE.
- Matching the oracle for this fixture does not establish correct miner/aggregator parameter ordering for real models, metadata provenance, or security of the construction.

## Exact commands

Run from `fl_client/`:

```powershell
C:\Python314\python.exe t2_miner_harness.py
```

Observed: actual encryption ran twice and wrote the fixture to `C:\Users\Lenovo\AppData\Local\Temp\healchain_t2_sparse_fixture.json`.

Run from `aggregator/`:

```powershell
C:\Python314\python.exe t2_aggregator_harness.py
```

Observed output included `"expected": [-4, 12, 3, 0, -1]`, `"recovered": [-4, 12, 3, 0, -1]`, and `"raw_match": true`; no BSGS failure occurred.

## Files created

- `fl_client/t2_miner_harness.py` — isolated miner-process fixture producer.
- `aggregator/t2_aggregator_harness.py` — isolated aggregator-process runner and oracle comparison.
- `T2Report.md` — this report.

The ciphertext fixture is temporary and is not a repository file.

## T2-C: Boundary, validation, weights, and sparse privacy

These tests reuse the synthetic temporary fixture from T2. The original basic oracle test was not repeated. All checks used the actual aggregator modules in a process whose working directory was `aggregator/` and whose only added import root was `aggregator/src`.

### BSGS boundaries

**Verified by executed tests** with the configured bounds unchanged at ±10,000,000,000:

| Input discrete log | Result |
|---:|---|
| 0, 1, -1, 123, -456 | Exact recovery |
| +10,000,000,000 | Exact recovery |
| -10,000,000,000 | Exact recovery |
| +10,000,000,001 | `ValueError: Discrete log not found in range [-10000000000, 10000000000]` |
| -10,000,000,001 | Same explicit `ValueError` |

Boundary cases took about one minute total in the process; no values outside the supported range were returned as integers.

### Duplicate indices and payload validation

**Verified by executed tests:** Direct `ndd_fe_decrypt_sparse` accepts repeated indices. Repeating the same index and ciphertext twice produced one output coordinate with recovered value `-4` (the fixture value `-2` accumulated twice). Repeating index 0 with ciphertexts representing `-2` and `+3` produced recovered value `1`. Thus this low-level function accumulates duplicate coordinate entries, including different ciphertext values; order does not prevent that sum.

The normal collector path has a duplicate guard: `_validate_submission_structure` in `aggregator/src/aggregation/collector.py` checks `len(set(nonzero_indices)) == len(nonzero_indices)` and raises `ValueError("Sparse nonzero_indices contain duplicates")`. The T2-C harness exercised the decryptor directly for characterization, not the full signature-validation collector path; source inspection confirms the collector guard, but the guard’s end-to-end invocation was not part of these executed cases. Reordered index/value pairs preserve length and can pass structural checks; the signature binds the submitted serialized payload, while semantic intent still depends on the producer’s index/value pairing.

Executed checks at the sparse decrypt interface:

- Matching dimensions accepted. Smaller or larger nonzero-weight submission `total_size` rejected with `ValueError`.
- A different dimension on a zero-weight submission was accepted/skipped. If the first submission had zero weight and declared size 6 while the next nonzero-weight submission declared size 5, the latter was rejected against the first submission’s size. Therefore dimension validation is not consistent across all submissions: the initial submission defines the expected dimension, and zero-weight submissions bypass the per-submission check.
- Matching counters accepted; mismatch rejected. Negative counter rejected explicitly. Missing counter was rejected as `None` mismatching expected counter. Protocol mismatch and missing base mask were rejected.
- An index beyond `total_size` in a payload with aligned index/value lengths is rejected by the decryptor. A length mismatch is rejected before index range evaluation.
- Empty sparse updates were not executed here.

Collector source additionally validates protocol version, nonnegative integer counter, positive total size, list types, index/value length, duplicate indices, index range, base-mask encoding and ciphertext point encodings. The decryptor itself checks protocol, counter, dimension for nonzero weights, list lengths, index range and base-mask presence, but does not reject duplicate indices.

### Weights and normalization

**Verified by executed tests:** `_validate_aggregation_weights` accepted positive `[2,3]`, zero-member `[2,0]`, and large `[1,000,000,1]` weights. It rejected negative weights, all-zero total, nonnumeric input, and booleans. The zero-weight member is intentionally skipped by sparse decryption; positive total weight is required. T2’s earlier executed oracle run verifies final normalization for `[2,3]`: result is `q/(10^6*5)`.

The T2-C harness validated the large weight as input but did not run a full BSGS recovery with it. Integer EC exponents are not machine-word bounded in Python; extremely large values can expand the BSGS search range and cause severe runtime/resource cost. Integer overflow is not expected in Python arithmetic, but EC scalar operations are modulo curve order, so ranges must remain compatible with the configured bounded discrete-log recovery.

### Sparse privacy demonstration

**Verified by executed synthetic test:** For a coordinate contributed only by miner 1, the actual sparse decryption path with the designated aggregator scalar recovered miner 1’s fixture value `-2` at coordinate 0. The serialized payload gives the aggregator `nonzeroIndices`, ciphertext point strings, `baseMask`, dimension, counter and protocol version. The decryptor subtracts that miner’s base mask and, with `skA`, applies the inverse scalar before BSGS. When only one miner contributes to an index and its weight is known, the recovered weighted coordinate reveals that miner’s value (dividing by its nonzero weight where exact integer division applies). This is a confirmed disclosure to the designated aggregator for the tested synthetic case, not a claim about external observers lacking `skA` or a real participant’s data.

### Harness commands and files

Run separately from `aggregator/`:

```powershell
C:\Python314\python.exe -u t2c_validation_harness.py validation
C:\Python314\python.exe -u t2c_validation_harness.py bsgs-small
C:\Python314\python.exe -u t2c_validation_harness.py privacy
C:\Python314\python.exe -u t2c_validation_harness.py bsgs-boundary
```

The validation phase printed each case and its actual acceptance/error. The small BSGS phase recovered all five values exactly. The boundary phase recovered both exact bounds and rejected both immediately-outside values as shown above. Files created for T2-C: `aggregator/t2c_validation_harness.py`; no production files were changed.

## Collector-to-decryptor duplicate guard follow-up

**Verified by executed test and source inspection:** `HealChainAggregator._wait_for_submissions` in `aggregator/src/main.py` calls `collect_and_validate_submissions` before returning accepted submissions. `HealChainAggregator.run` then passes those submissions to `_secure_aggregate`, which calls `secure_aggregate` and the sparse decryptor. In the collector, `_normalize_submission` parses the sparse payload and `_validate_submission_structure` checks for duplicate indices before `_verify_submission_signature`; duplicate indices raise `ValueError("Sparse nonzero_indices contain duplicates")`. The main path only passes accepted submissions onward, so this malformed duplicate-index submission does not reach sparse decryption.

Executed `C:\Python314\python.exe -u t2c_validation_harness.py collector-path` from `aggregator/`. It called the real `collect_and_validate_submissions` using a synthetic duplicate-index sparse payload. Output:

```text
[M4] Rejected submission 0: Sparse nonzero_indices contain duplicates
collector_duplicate rejected RuntimeError Insufficient valid submissions (0 < 1)
```

The final `RuntimeError` is the collector's minimum-participant check after it rejects the only submitted item; the logged structural rejection confirms the duplicate guard fired before signature verification/decryption. This confirms duplicate-index validation in the production collector-to-aggregator sequence. The direct decryptor still accumulates duplicate entries if called outside that collector boundary, as demonstrated above. The harness change was limited to `aggregator/t2c_validation_harness.py`; no production code changed.
