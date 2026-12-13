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

## T3-D — BSGS cache memory and group-order safety

### Cache construction and measured memory

**Source inspection:** `_BSGS_CTX_BY_BOUND` in `aggregator/src/crypto/bsgs.py` is a process-global dictionary keyed by `abs_bound`. `_get_bsgs_ctx()` constructs a new `_BsgsContext(-abs_bound,+abs_bound)` on a cache miss and retains it. Each context has `m=floor(sqrt(2*abs_bound))+1` baby-step entries plus point/table and offset/step state. There is no eviction, cleanup, or global context count limit. `BSGS_CACHE_LIMIT` controls the per-vector point-to-integer cache, not `_BSGS_CTX_BY_BOUND` or its baby-step tables.

**Executed bounded measurement:** `tracemalloc` deltas while creating contexts sequentially in one fresh process:

| `abs_bound` | `m` / table entries | Incremental traced bytes | Retained contexts |
|---:|---:|---:|---:|
| 10,000 | 142 | 64,072 | 1 |
| 1,000,000 | 1,415 | 359,676 | 2 |
| 100,000,000 | 14,143 | 3,637,336 | 3 |

These are Python traced-allocation measurements for this runtime, not total process RSS or a universal per-entry cost. Contexts remained in the cache under keys `[10000,1000000,100000000]` after all measurements. The configured full base context at `abs_bound=10^10` was not allocated in this memory test because its table would be substantially larger.

**Realistic bound diversity:** `backend/src/api/aggregatorRoutes.ts` currently emits uniform integer weights of 1 per participant, and aggregator code caps submission count with `MAX_MINERS=1000` (`aggregator/src/config/limits.py`). Thus normal generated weight sums are participant counts, not arbitrary real values, though task sizes can vary and yield distinct full bounds. The aggregator accepts arbitrary nonnegative integer weights at its API, and `_BSGS_CTX_BY_BOUND` has no limit, so repeated calls with many distinct sums can retain one context per bound. The practical number/risk depends on task mix and whether coordinates force recovery to later tiers. No hundreds-context stress test was run.

### P-256 group-order ambiguity

The curve order used by `aggregator/src/config/curve.py` is:

`N = 115792089210356248762697446949407573529996955224135760342422259061068512044369` (approximately `1.157921e77`).

Integer multiples of `G` are equal exactly when their scalars are congruent modulo `N`. `recover_vector`'s permitted signed interval is `[-B,+B]`, where `B=10^10*max(1,int(weight_sum))`. Distinct integers in that interval can collide once its width is at least `N`: require `2B < N` for unambiguous recovery. Since `N` is odd, the largest safe integer radius is `(N-1)//2 = 57896044605178124381348723474703786764998477612067880171211129530534256022184`. Therefore the corresponding maximum safe positive integer weight sum from this bound formula is:

`floor(((N-1)//2)/10^10) = 5789604460517812438134872347470378676499847761206788017121112953053`.

At `2B >= N`, two permitted integer values may represent the same EC point; no BSGS lookup strategy can distinguish them from the point alone. This is a mathematical ambiguity, not Python integer overflow. Existing `_validate_aggregation_weights` rejects negative weights and zero total but imposes no upper bound. `MAX_MINERS` limits participant count, not the numeric value of each weight. Current backend metadata produces unit weights, which keeps the normal route far below the threshold, but arbitrary accepted aggregator metadata/weights are not constrained by that source-level limit. No near-order BSGS search was attempted.

### Parallel recovery

**Source inspection:** `recover_vector` uses parallel mode only when `workers>1` and vector length exceeds `chunk_size`. It uses multiprocessing `spawn`, partitions contiguous chunks with starting indices, and submits `_recover_chunk`. The initializer resets `_WORKER_CTX_BY_BOUND={}` independently in each process; each worker lazily creates its own `_BsgsContext` tables, so cache memory is duplicated per worker rather than shared. Completed results are stored by chunk start and concatenated in original chunk order. `future.result()` exceptions enter the surrounding exception handler, which logs and falls back to the serial implementation; a serial recovery error then propagates as a `ValueError` with the failing coordinate index.

**Executed test:** from `aggregator/`, `C:\Python314\python.exe -u t3d_cache_parallel_harness.py parallel` ran with two spawned workers and chunk size 2. Expected `[5,-7,0,13,-2,5]`; actual `[5,-7,0,13,-2,5]`; match `true`; elapsed 0.9632 seconds. This verifies small parallel execution and ordering, not worker failure propagation or large-vector memory use.

### T3-D commands and files

Executed from `aggregator/`:

```powershell
C:\Python314\python.exe -u t3d_cache_parallel_harness.py memory
C:\Python314\python.exe -u t3d_cache_parallel_harness.py parallel
C:\Python314\python.exe -c "N=0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551; print('N',N); print('max_B',(N-1)//2); print('max_weight_sum',((N-1)//2)//10**10); print('N_approx',f'{N:.6e}')"
```

Created `aggregator/t3d_cache_parallel_harness.py`; appended this T3-D section to `T3Report.md`. No production code or configuration was modified.
