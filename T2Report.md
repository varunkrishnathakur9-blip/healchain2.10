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
