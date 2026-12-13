# T3 — BSGS Vector Recovery and Numerical Correctness Audit

## Assessment: PARTIAL PASS

**Executed:** Actual `recover_vector()` recovered all tested signed vectors, zeros, repeated values and sparse zero-padded vectors exactly. Actual weight-scaled vector recovery recovered both ±20,000,000,000 boundaries for weight sum 2 and explicitly failed immediately outside them. Dequantization plus normalization matched an independent oracle.

**Limitations:** Cache testing covered small synthetic vectors and observed in-process context reuse, not long-running memory growth or parallel worker behavior. Extreme weight sums that make the supported interval approach/exceed the P-256 group order were not tested. No production file changed.

## Source and call flow

Inspected `aggregator/src/crypto/bsgs.py`, `aggregator/src/aggregation/aggregator.py`, `aggregator/src/crypto/ndd_fe.py`, `aggregator/src/crypto/ec_utils.py`, `aggregator/src/config/limits.py`, and the prior `T2Report.md`.

- Sparse production flow: `secure_aggregate()` validates integer nonnegative weights and positive total, dispatches to `_secure_aggregate_sparse()`, which calls `ndd_fe_decrypt_sparse()`, then `recover_vector(sparse_points, weight_sum=sum(abs(w)))`, `_verify_recovered_points()`, `dequantize_vector()`, and dense reconstruction. Finally `secure_aggregate()` normalizes by `sum(weights)`.
- Dense flow calls `ndd_fe_decrypt()` then `recover_vector()` and dequantization; both branches normalize at the outer `secure_aggregate()` level.
- `recover_vector()` calculates `weight_scale=max(1,int(weight_sum))`, `full_abs_bound=10,000,000,000*weight_scale`, selects tier bounds through `_tier_abs_bounds()`, and delegates to serial or parallel recovery. The normal aggregator path rejects negative weights before this point. Direct calls to `recover_vector()` itself coerce negative weight_sum to 1.
- `_BsgsContext.recover()` shifts the signed interval `[min_bound,max_bound]`, uses a baby-step table and giant steps, and raises when no logarithm is found. `recover_discrete_log()` is a separate scalar API using the base bound, not the weight-scaled vector path.
- Global BSGS contexts are cached in `_BSGS_CTX_BY_BOUND`, keyed by absolute bound. Serial vector recovery has a per-call point-to-integer cache; key is the EC point, and the call has one fixed bound configuration. Parallel workers have their own context caches keyed by bound. Large-vector deduplication, when enabled, maps identical EC points once within that call.
- Dequantization is integer divided by `QUANTIZATION_SCALE=1,000,000`; `_normalize_aggregate_update` then divides floats by sum of validated weights exactly once.

## Vector tests

**Executed with actual `recover_vector()` and actual curve points.** The independent oracle vectors were the integer inputs used to form `v*G` points; zero was represented as the point at infinity (`None`) because `point_mul(G,0)` explicitly raises.

| Case | Expected | Recovered | Match |
|---|---|---|:---:|
| Positive | `[1, 2, 9]` | `[1, 2, 9]` | Yes |
| Negative | `[-1, -2, -9]` | `[-1, -2, -9]` | Yes |
| Mixed signs and zero | `[0, 3, -4, 0]` | `[0, 3, -4, 0]` | Yes |
| Repeated coordinates | `[7, 7, -7, 7]` | `[7, 7, -7, 7]` | Yes |
| Sparse/zero padded | `[-5, 0, 0, 12, 0, -1]` | `[-5, 0, 0, 12, 0, -1]` | Yes |
| Different magnitudes | `[1, -100, 10000, -9999]` | `[1, -100, 10000, -9999]` | Yes |

## Weight-scaled vector bounds

The harness used validated weights `[2,0]`, giving `weight_sum=2` and effective bound ±20,000,000,000. Actual vector recovery results:

| Point log | Result |
|---:|---|
| +20,000,000,000 | Exact recovery |
| -20,000,000,000 | Exact recovery |
| +20,000,000,001 | `ValueError: BSGS failed at index 0` |
| -20,000,000,001 | `ValueError: BSGS failed at index 0` |

This validates the vector path’s weight scaling, rather than repeating only the scalar boundary checks from T2-C. Unequal `[2,3]` weighting and a zero-weight member were also verified in the T2 oracle test; T3 confirms the configured bound scales by weight sum. There is no arithmetic overflow in Python integer multiplication. No cap on the magnitude of input weights is established by this audit; very large weights expand the search interval and computational work.

## Cache checks and resource observations

**Executed:** Recoveries of the same small vector, a different vector, the original vector again, and a vector with a different dimension all returned exact outputs. Small-vector observed times were approximately 0.10–0.11 seconds per call. Within the vector call, repeated points may use the local point cache. The global context cache reported `[1,000,000]` after these small recovery tests.

**Source inspection:** The global context cache key includes the absolute search bound, so a context for one bound is not reused as a context for another. Cache entries are not evicted; callers using many different weight sums can accumulate baby-step tables. The test did not measure sustained memory growth or multiprocessing caches. Full-bound recovery required tens of seconds per boundary case in this environment; no overly large weight stress test was run.

## Dequantization and normalization

Independent weighted vectors were `[2,-1,0]`, `[4,3,0]`, `[-3,2,0]` with weights `[2,3,1]`. Independent integer oracle:

`q = [13, 9, 0]`, `sum(weights)=6`.

Actual recovered integers were `[13,9,0]`; actual final result `[2.1666666666666665e-06, 1.5e-06, 0.0]` exactly matched `q/(1,000,000*6)` in Python float equality. Weight validation rejects negative values, booleans, fractional floats, non-convertible types and zero total; zero individual weights are accepted if total weight remains positive. The denominator uses all accepted weights, including zero weights, which equals the active sum.

## Defects, limitations and unresolved questions

- No incorrect recovery occurred in tested values, dimensions, bounds, or cache sequence.
- `recover_vector()` itself does not validate `weight_sum`; it coerces via `int()` and clamps to at least 1. The production aggregation caller validates weights first, so this is an API-level caveat rather than a demonstrated production-path failure.
- BSGS point arithmetic works modulo the finite curve order. With extraordinarily large weights, the allowed integer interval could become wider than the group order and a point may have multiple integer representatives in that interval. The current audit did not determine a safe maximum weight or test that regime.
- Global bound-context caches are process-lifetime dictionaries with no eviction. Memory behavior under many distinct bounds remains unmeasured.
- Parallel vector recovery was not executed.

## Commands and files

Executed from `aggregator/`:

```powershell
C:\Python314\python.exe -u t3_bsgs_harness.py vectors
C:\Python314\python.exe -u t3_bsgs_harness.py normalization
C:\Python314\python.exe -u t3_bsgs_harness.py weighted-boundary
```

Files created: `aggregator/t3_bsgs_harness.py`, `T3Report.md`. No production source, configuration, dependencies, FL-client files, contracts, or protocol behavior were changed.
