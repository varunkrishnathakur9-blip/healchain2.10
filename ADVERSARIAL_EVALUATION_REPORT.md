# HealChain Adversarial Evaluation Report

**Evaluation date:** 2026-12-18
**Overall status:** **PARTIALLY COMPLETE**
**Decision:** Experimental evidence supports several narrowly stated protections and exposes successful valid-update attacks. The full NIFE v2 trained M1-M7 workflow and attack-driven global accuracy remain unverified.

## 1. Scope and starting state

The requested adversarial evaluation was run against the current checkout and the user-supplied ChestXRay folder. Source code and the supplied audit reports were treated as authoritative over earlier status summaries.

- Starting branch: `codex/nife-v2-research-prototype`
- Starting HEAD: `a2a1ed943426f71ee8e824efb447386620fcc9f0`
- Starting working tree: clean
- Dataset root supplied by the user: `C:\Users\Lenovo\Documents\Sem7_Proj_IEEE_papers\ESB_FL\Healchain_Dataset\chest_xray`
- No FL-client production code, backend, aggregator cryptographic implementation, Prisma schema/migration, or Solidity production contract was changed. The only contract-tree edit is an experimental regression script adding settlement observations.

No production database query, migration, real Ganache transaction, external RPC call, or deployment was run. A backend process was already active in the environment and its prior terminal output reported a database connection; this evaluation did not contact that process. The TP authority tests used temporary synthetic SQLite state, and the contract tests used an in-process Hardhat chain.

## 2. Environment and dataset audit

The supplied dataset is class-folder JPEG data. The metadata audit excluded `__MACOSX`, did not copy image files, and did not print image names or pixels.

| Split | Images | NORMAL | PNEUMONIA |
|---|---:|---:|---:|
| train | 5,216 | 1,341 | 3,875 |
| test | 624 | 234 | 390 |
| val | 16 | 8 | 8 |

Partition manifests use seed 42. All five available client partitions (`train_iid_3_clients`, `train_iid_5_clients`, `train_iid_5_clients_2`, `train_non_iid_3_clients`, `train_non_iid_5_clients`) contain complete, unique path coverage of the 5,216 train paths. Path overlap between train/test, train/val, and test/val was zero. This did not compare file-content hashes, so renamed byte-identical copies are not ruled out.

The project’s actual local loader expects `.npy` image tensors and `labels.json`, not this JPEG tree. The evaluation therefore used a test-only adapter: TensorFlow JPEG decode, grayscale-to-RGB, resize to 224x224, no intensity normalization. This is an experimental input adapter, not a change to the FL-client or proof that it matches the preprocessing used to create any historical checkpoint.

An isolated Python 3.11.9 environment outside the repository installed TensorFlow 2.22.0. It reused existing repository `.venv` packages via a temporary `.pth` entry; no project dependencies or manifests were changed. TensorFlow ran CPU-only. The machine reported an Intel Core i5-10210U (4 cores/8 logical processors) and 7.8 GB RAM; peak process RSS was not recorded. Pytest and protocol attack tests ran on Python 3.14. The checked-in checkpoint `fl_client/models/task_iid_5c_clean_0_initial.h5` loaded successfully and reports input shape `(None, 224, 224, 3)` and **25,783,873** parameters. Its H5 metadata identifies a Sequential CNN (three Conv2D layers, flatten, Dense 256, sigmoid output), not ResNet-18.

Actual checkpoint/model and training settings inspected or exercised:

- Optimizer: SGD, learning rate 0.01; loss: BinaryCrossentropy.
- One local epoch per client; each bounded smoke client received one batch of two sampled train images.
- FL-client DGC threshold 0.9 (top 10% magnitude selection), gradient bound 10,000, quantization scale 1,000,000, and production quantized-range validation.
- The FL wrapper’s pseudo-gradient is `initial_weights - trained_weights`; no alternative update sign was introduced.
- Equal aggregation weight 1 was used only for the independent coordinate-overlap/oracle diagnostics. It is not described as sample-count weighting.
- Test and validation images were not used for training. No learning metrics were calculated because no complete global model update was reconstructed.

## 3. Bounded ChestXRay training and E12 measurements

`run_chest_xray_smoke.py` used the actual checkpoint loader, `local_train`, `compute_gradient`, `dgc_compress`, `quantize_gradients`, `validate_quantized_range`, and `gradient_l2_norm`. Four experiments trained 3 or 5 synthetic miners on the supplied IID/non-IID client partitions. Every client ran one epoch over two sampled images. These are bounded pipeline/suppression measurements only, not representative FL training or convergence.

| Partition | Clients | Coordinate union | Singleton coordinates | Suppression ratio | Compression distortion vs dense | Suppression distortion |
|---|---:|---:|---:|---:|---:|---:|
| IID 3 | 3 | 5,021,510 | 2,758,345 | 54.931% | 2.337% | 36.613% |
| IID 5 | 5 | 5,322,735 | 2,490,602 | 46.792% | 2.571% | 31.001% |
| Non-IID 3 | 3 | 5,433,624 | 3,515,744 | 64.703% | 1.831% | 72.535% |
| Non-IID 5 | 5 | 5,162,379 | 2,989,103 | 57.902% | 2.112% | 40.467% |

Two clients produced an empty quantized update in the IID-5 and non-IID-5 smoke runs. The actual v2 FL lifecycle rejects an empty sparse update, so those clients would fail closed at encryption. These two-image observations are not evidence that a class or partition always produces an empty update.

The harness also reconstructed plaintext B0 (uncompressed), B1 (DGC), and B2 (DGC plus contributor-threshold suppression) models and evaluated a fixed stratified subset of 32 held-out `test/` images. Under this JPEG adapter, the baseline classified all images as NORMAL, while all B0/B1/B2 checkpoints classified all images as PNEUMONIA; accuracy and balanced accuracy were 0.50 for each, and B0/B1/B2 cross-entropy was 8.059. These outputs are **not interpretable ChestXRay performance evidence**: the checkpoint's intended input scaling and exact resize path cannot be recovered from the absent production `.npy` dataset, and this adapter used raw 8-bit pixels without normalization. The metrics are retained in JSON to document the limitation. No attack-driven model accuracy figure was generated.

These suppression ratios depend on the actual tiny sampled updates and cannot be generalized to a full dataset, another seed, a full local epoch over each partition, or global model accuracy. Full-model NIFE encryption/key generation/BSGS over 25.8 million coordinates was not attempted. No peak RSS was recorded; reported times use `time.perf_counter` and are in the raw JSON.

## 4. Executed NIFE v2 miner attacks

`run_protocol_attacks.py` ran nine cases through actual FL-client `encrypt_v2_submission`, a local `PublisherAuthority` enrollment/session/finalization flow, actual aggregator `aggregate_v2_session`, and signed BSGS recovery. It used three synthetic miners with authorized weights 1, 2, and 3, four coordinates, and independent test-side integer-oracle calculation. The task descriptor used incentive version 2 and every score commitment was derived from the produced encrypted payload. No EVM call was part of this harness; the descriptor used synthetic chain/contract metadata. Cryptographic keys and score nonces were freshly generated synthetic values; attacker update vectors and attack factors were fixed.

All nine actual recovered vectors exactly matched their corresponding independent weighted-integer oracle. All attack variants were accepted as valid submissions. This is expected for a miner that controls its own signed input; it is not a signature bypass. The accepted update manipulations changed the aggregate, showing that NIFE integrity and score commitments do not establish honest training or prevent valid model poisoning.

| Case | Recovered weighted integer vector | Result |
|---|---|---|
| Honest baseline | `[-4, 28, 6, -19]` | Exact oracle match |
| Scale 2x | `[-22, 52, 15, -46]` | Accepted; exact oracle match |
| Scale 5x | `[-76, 124, 42, -127]` | Accepted; exact oracle match |
| Scale 10x | `[-166, 244, 87, -262]` | Accepted; exact oracle match |
| Scale 50x | `[-886, 1204, 447, -1342]` | Accepted; exact oracle match |
| Scale 100x | `[-1786, 2404, 897, -2692]` | Accepted; exact oracle match |
| Sign flip | `[32, -20, -12, 35]` | Accepted; exact oracle match |
| Norm-matched random replacement | `[44, -5, 15, -10]` | Accepted; exact oracle match |
| False-score-only, same updates | `[-4, 28, 6, -19]` | Accepted; exact oracle match; aggregate unchanged |

These values are four-coordinate protocol fixtures, not model test accuracy. The measurement confirms the score commitment can bind a reported score to a ciphertext digest while leaving the miner free to create a malicious but protocol-valid update and a false reported score.

## 5. Incentive v2 and selective-reveal contract results

The actual compiled Solidity contracts were run on Hardhat chain ID 31337 using `npx.cmd hardhat run scripts/incentive-v2-regression.ts`. The script passed **90 assertions**. No external chain was used.

### E1 — One-miner score inflation

For one inflated reporter among five, reported-score factors 1x, 2x, 5x, 10x, 50x, and 100x all produced median cap 100, effective scores `[100,100,100,100,100]`, and the same attacker payout of 0.18 ETH from a 1 ETH pool (18% of the total pool; 20% of the 0.9 ETH miner pool). The emitted uncapped comparison is analytical, not an executed uncapped contract settlement.

### E5 — Score-inflation collusion

| Inflated-score revealers | Median cap | Combined payout | Share of 0.9 ETH miner pool |
|---:|---:|---:|---:|
| 2 of 5 | 100 | 0.36 ETH | 40.00% |
| 3 of 5 | 10,000 | 0.894039735099337746 ETH | 99.33% |

Median capping mitigated the two-miner case in this score configuration. It did not resist a majority of valid revealers controlling the median.

### E6 — Selective non-revelation

| Case | Valid reveals | Median cap | Honest miner payout | Malicious miner payout | Aggregator | Publisher refund |
|---|---:|---:|---:|---:|---:|---:|
| One honest withheld | 4/5 | 25 | 0.90 ETH | 0 | 0.10 ETH | 0 |
| Two honest withheld | 3/5 | 20 | 0.90 ETH | 0 | 0.10 ETH | 0 |
| Two inflated colluders reveal with one honest miner | 3/5 | 10,000 | 0.004477611940298507 ETH | 0.895522388059701492 ETH | 0.100000000000000001 ETH | 0 |
| One valid reveal | 1/5 | 30 | 0.90 ETH | 0 | 0.10 ETH | 0 |
| No valid reveal | 0/5 | 0 | 0 | 0 | 0 | 1.00 ETH |

The contract cases conserved the pool. Unrevealed participants received zero; with no effective revealed score, the publisher received the tested refund. The two-colluder selective-reveal case also demonstrates that honest non-reveal can leave a malicious majority of the valid reveal set controlling the cap.

## 6. E7-E12 and baseline evidence classification

| Experiment | Classification | Evidence and boundary |
|---|---|---|
| E0 honest full-model baseline | **NOT EXECUTED** | The bounded real-image local-training/DGC smoke and plaintext B0/B1/B2 reconstructions ran, but input preprocessing was not verified, no full-model encrypted aggregate or NIFE-reconstructed global model ran, and no interpretable global validation or complete honest FL round was established. |
| E1 score inflation | **EXECUTED — EXPECTED PROTECTION VERIFIED** | Contract test held one miner payout constant through 100x false-score inflation under the tested five-miner valid-reveal set. |
| E2 gradient scaling | **EXECUTED — ATTACK REMAINS EFFECTIVE** | Actual NIFE v2 accepted 2x through 100x four-coordinate attacker updates and recovered each changed oracle result. No model accuracy was measured. |
| E3 sign flip | **EXECUTED — ATTACK REMAINS EFFECTIVE** | Actual NIFE v2 accepted and exactly reconstructed the sign-flipped update. |
| E4 norm-matched random update | **EXECUTED — ATTACK REMAINS EFFECTIVE** | Actual NIFE v2 accepted and exactly reconstructed the replacement update. |
| E5 collusion | **EXECUTED — PARTIAL MITIGATION OBSERVED** | Two of five inflated colluders received 40% of miner pool; three of five received 99.33% by moving the median. |
| E6 selective reveal | **EXECUTED — PARTIAL MITIGATION OBSERVED** | Non-revealers got zero; no reveals refunded the pool; valid reveal-set composition materially changed the distribution. |
| E7 commitment substitution | **EXECUTED — EXPECTED PROTECTION VERIFIED** | 17 Python commitment tests and the local Solidity harness exercised typed field changes, score/nonce mismatches, non-accepted miners, and accepted-set checks. |
| E8 replay | **EXECUTED — PARTIAL MITIGATION OBSERVED** | Session/round tampering failed closed; identical one-use key-release retry returned the existing envelope and conflicting manifest was rejected. Full HTTP/PostgreSQL replay behavior was skipped with the database-gated test. |
| E9 functional-key authorization | **EXECUTED — PARTIAL MITIGATION OBSERVED** | Local authority release was bound to an authorized session/final manifest; chain-binding invalid cases and minimum contributor policy were tested. A broad adversarial multi-instance/rollback or live-chain query campaign was not run. |
| E10 envelope/manifest tampering | **EXECUTED — PARTIAL MITIGATION OBSERVED** | Wrong-key and round-tamper transport checks rejected; the tests do not exhaustively mutate every serialized envelope/manifest field. |
| E11 singleton suppression | **EXECUTED — EXPECTED PROTECTION VERIFIED** | Three-miner actual NIFE fixture omitted the key and output for its single-contributor coordinate; the other eligible coordinates matched the oracle. |
| E12 coordinate overlap | **EXECUTED — PARTIAL MITIGATION OBSERVED** | Four bounded real-image DGC overlap runs measured singleton suppression and numerical suppression distortion. No attack/global accuracy curve was run. |

Baselines: plaintext local-update and sparse aggregation diagnostics plus plaintext B0/B1/B2 checkpoint reconstructions were computed for the smoke. The 32-image subset predictions are adapter-specific diagnostics, not valid performance estimates. The NIFE synthetic fixture independently checked raw integer recovery and normalized values. Incentive B3's uncapped payouts are analytical references; B4 settlement is actual Hardhat execution. For a fixed ciphertext/update set, changing only a miner's reported score did not change the recovered aggregate in the protocol harness. This does not prove score truthfulness.

## 7. Regression and validation commands

Commands and outcomes from the current evaluation:

| Command (working directory noted) | Result |
|---|---|
| `py -3.14 experimentation_and_result_Analysis\adversarial_evaluation\audit_chest_xray.py --dataset-root "C:\Users\Lenovo\Documents\Sem7_Proj_IEEE_papers\ESB_FL\Healchain_Dataset\chest_xray" --output experimentation_and_result_Analysis\adversarial_evaluation\results\dataset_audit.json` (repo root) | Exit 0; all partition/path checks recorded. |
| `py -3.14 -m pytest tests\nife_v2 -q -p no:cacheprovider --basetemp C:\Users\Lenovo\AppData\Local\Temp\healchain_adversarial_eval_20261218\pytest-nife` (repo root) | Exit 0; 27 passed, 1 skipped, 8.95s. The skipped case requires an explicit disposable PostgreSQL URL. |
| `py -3.14 -m pytest tests\nife_v2\test_incentive_commitment.py -q -p no:cacheprovider --basetemp C:\Users\Lenovo\AppData\Local\Temp\healchain_adversarial_eval_20261218\pytest-incentive` (repo root) | Exit 0; 17 passed, 0.24s. |
| `py -3.14 -m pytest tests\test_fl_client_validation.py -q -p no:cacheprovider --basetemp C:\Users\Lenovo\AppData\Local\Temp\healchain_adversarial_eval_20261218\pytest-fl` (repo root) | Exit 0; 12 passed, 41.29s. |
| `py -3.14 -m pytest -q -p no:cacheprovider --basetemp C:\Users\Lenovo\AppData\Local\Temp\healchain_adversarial_eval_20261218\pytest-aggregator` with `PYTHONPATH=C:\repos\healchain\aggregator\src` (from `aggregator/`) | Exit 1; 74 passed, 1 failed, 4 warnings, 85.14s. The known legacy dense `scripts/test_crypto.py::test_ndd_fe_pipeline` fails with `ValueError: Invalid ciphertext format`. |
| `npx.cmd tsc --noEmit --pretty false` (from `backend/`) | Exit 0. |
| `npx.cmd hardhat run scripts/incentive-v2-regression.ts` (from `contracts/`) | Exit 0; Hardhat chain ID 31337, status PASS, 90 assertions. |
| `C:\Users\Lenovo\AppData\Local\Temp\healchain_adversarial_eval_20261218\venv\Scripts\python.exe experimentation_and_result_Analysis\adversarial_evaluation\run_chest_xray_smoke.py --dataset-root "C:\Users\Lenovo\Documents\Sem7_Proj_IEEE_papers\ESB_FL\Healchain_Dataset\chest_xray" --samples-per-client 2 --seed 42 --output experimentation_and_result_Analysis\adversarial_evaluation\results\chest_xray_training_smoke.json` with `PYTHONPATH=C:\repos\healchain\fl_client\src` (repo root) | Exit 0; 4 partition runs, 16 local client batches, and B0/B1/B2 plaintext evaluation on a fixed 32-image test subset. |
| `py -3.14 experimentation_and_result_Analysis\adversarial_evaluation\run_protocol_attacks.py` (repo root) | Exit 0; 9 cases; every recovered vector exactly matched its independent integer oracle. |
| `$env:MPLBACKEND='Agg'; py -3.14 experimentation_and_result_Analysis\adversarial_evaluation\plot_results.py` (repo root) | Exit 0; five figures saved as PNG and PDF. |
| `py -3.14 -m py_compile experimentation_and_result_Analysis\adversarial_evaluation\audit_chest_xray.py experimentation_and_result_Analysis\adversarial_evaluation\run_chest_xray_smoke.py experimentation_and_result_Analysis\adversarial_evaluation\run_protocol_attacks.py experimentation_and_result_Analysis\adversarial_evaluation\plot_results.py` (repo root) | Exit 0. |

An initial smoke-harness import attempt used a nonexistent `DGC_THRESHOLD` export in `config.gradient_bounds`; it failed before training and was corrected to import the production setting from `config.settings`. The final smoke command above passed. The first attack harness cleanup attempt encountered a Windows SQLite file lock; the final harness writes output before process teardown and completed with exit 0. No production source was changed to resolve either harness issue.

The Python test suite used explicit `--basetemp` paths because the default Windows pytest temp location previously produced ACL errors. No backend unit suite, PostgreSQL-dependent integration, frontend build, or full M1-M7 workflow ran in this evaluation.

## 8. Artifacts and changed files

Created or modified for this evaluation:

- `ADVERSARIAL_EVALUATION_PROTOCOL.md`
- `ADVERSARIAL_EVALUATION_REPORT.md`
- `AGENTS.md`
- `README.md`
- `NIFE_PROTOCOL_V2.md`
- `INCENTIVE_MECHANISM_V2.md`
- `contracts/scripts/incentive-v2-regression.ts` (test-only: adds selective-reveal cases and emitted data)
- `experimentation_and_result_Analysis/adversarial_evaluation/audit_chest_xray.py`
- `experimentation_and_result_Analysis/adversarial_evaluation/run_chest_xray_smoke.py`
- `experimentation_and_result_Analysis/adversarial_evaluation/run_protocol_attacks.py`
- `experimentation_and_result_Analysis/adversarial_evaluation/plot_results.py`
- `experimentation_and_result_Analysis/adversarial_evaluation/results/dataset_audit.json`
- `experimentation_and_result_Analysis/adversarial_evaluation/results/chest_xray_training_smoke.json`
- `experimentation_and_result_Analysis/adversarial_evaluation/results/protocol_attack_results.json`
- `experimentation_and_result_Analysis/adversarial_evaluation/results/incentive_v2_contract_regression.json`
- `experimentation_and_result_Analysis/adversarial_evaluation/results/test_execution_summary.json`
- `experimentation_and_result_Analysis/adversarial_evaluation/figures/{e1_score_inflation_rewards,e5_collusion_reward_share,e6_selective_reveal_settlement,e12_suppression_iid_vs_noniid,e12_contributor_distribution}.{png,pdf}`

Raw outputs are generated from executed harnesses. No patient image or filename was copied to the repository. The protocol attack runner created temporary synthetic SQLite state under the Windows temp directory; it did not use the production database.

## 9. Threat-versus-defense matrix

| Threat | Adversary capability | Existing defense | Expected outcome | Observed outcome | Test/experiment | Remaining limitation |
|---|---|---|---|---|---|---|
| One miner inflates claimed score | Lie about its own score while other reveals remain representative | Payload-bound commitment and median cap | Prevent a lone extreme score from dominating payout | 1x-100x payout remained 0.18 ETH in the tested five-miner fixture | E1 Hardhat regression | Commitment does not prove true norm; other reveal-set distributions differ. |
| Score-inflation collusion | Multiple accepted miners coordinate inflated scores | Median cap | Mitigate minority coalition | 2/5 got 40% of miner pool; 3/5 got 99.33% | E5 Hardhat regression | Majority of valid reveals can control median; no general collusion resistance. |
| Selective reveal | Miner withholds score; coalition chooses who reveals | Reveal window, zero effective score for non-revealers, zero-denominator refund | Exclude non-revealer and settle deterministically | Contract settled all five measured patterns and conserved pool | E6 Hardhat regression | Valid reveal-set composition can advantage malicious revealers. |
| Scaled own update | Authorized miner scales its own coordinates | Session/manifest signature, range bounds, encryption | Reject malformed/out-of-range messages | 2x-100x in-range fixtures were accepted and recovered exactly | E2 protocol harness | No semantic norm/poisoning defense; model accuracy not measured. |
| Sign-flipped update | Authorized miner reverses its own update | Same as above | Reject if invalid, otherwise aggregate accepted update | Accepted and changed aggregate exactly as oracle predicts | E3 protocol harness | Cryptography authenticates the sender, not honest direction. |
| Norm-matched random update | Authorized miner replaces its own update | Same as above | Reject if invalid, otherwise aggregate accepted update | Accepted and changed aggregate exactly as oracle predicts | E4 protocol harness | No Byzantine-robust aggregator; no learning accuracy measured. |
| Commitment field substitution | Alter task/session/round/miner/payload/score/nonce fields | Typed Keccak commitment and contract recomputation | Reject substituted reveal | Field-mutation tests and Solidity mismatches rejected | E7, 17 Python tests and Hardhat assertions | Does not prove claimed score is truthful. |
| Session/round replay or conflicting release | Replay altered envelope/round or query a different final manifest | Signed descriptor, counter/session context, one-use authority release | Reject mismatch; identical retry can be idempotent | Round tamper/wrong key rejected; conflicting release rejected; identical release retry returned same envelope | E8 NIFE tests | Backend HTTP/PostgreSQL replay integration was skipped. |
| Unauthorized functional-key request | Wrong or altered release context | Publisher-approved descriptor/final manifest, chain binding, persistent release record | Reject unauthorized/conflicting query | Valid authorized path, locked/funded task binding, one-use state, and threshold checks passed | E9 NIFE tests/harness | No live-chain multi-instance/rollback campaign; publisher and aggregator collusion is not protected. |
| Transport/envelope tampering | Change authenticated envelope metadata or use wrong key | AES-GCM AAD and recipient/session checks | Reject modified envelope | Round mutation and wrong recipient key rejected | E10 NIFE tests | Not every encoded field was mutated in this run. |
| Singleton coordinate disclosure through authorized release | One miner contributes to a coordinate | Minimum two contributor threshold | Withhold functional key, output zero | Actual NIFE fixture suppressed singleton coordinate and matched eligible-coordinate oracle | E11 NIFE integration test | Publisher-aggregator collusion or out-of-protocol access is not prevented. |
| IID/non-IID coordinate suppression | DGC creates different sparse support | Threshold-two key release | Suppress singleton coordinates | Measured ratios varied 36.84%-73.80% across tiny smoke configurations | E12 training smoke | Distortion and global accuracy depend on full training/partition; only 2 samples/client. |
| Publisher/TP-aggregator collusion | Both roles share information or keys | None in current construction | No individual-update privacy guarantee against this coalition | Not attacked; source-level documented limitation | Threat-model/source inspection | Explicitly out of protection claim. |
| Legacy dense input | Dense record enters aggregator | Sparse-only entrypoint validation | Reject before dense decryption | Known legacy dense test still fails with invalid format | Aggregator full suite | Dense aggregation remains unsupported and unverified. |

## 10. Confirmed observations, limitations, and manuscript guidance

Confirmed in executed tests:

- The tested actual NIFE v2 encryption/authority/aggregation/BSGS path recovers the small eligible weighted integer vectors exactly.
- A valid miner can alter its own update by scaling, sign flipping, or replacement; the tested protocol authenticated and aggregated those valid malicious updates.
- The incentive median cap limits a single inflated score only while other valid reveals keep the median representative; a 3-of-5 coalition moved the median and received nearly all miner rewards.
- Singleton-coordinate functional-key release was suppressed in the synthetic actual NIFE v2 fixture.
- The full aggregator suite still has its known unsupported dense-path failure.

Not established:

- Interpretable global accuracy or validation loss for the encrypted/reconstructed ChestXRay model under honest or adversarial updates. The 32-image plaintext adapter metrics were trivial and are not valid model-performance evidence.
- A full local model training-to-submission execution through FL-client service, backend persistence, aggregator HTTP retrieval, M5, M6, and M7.
- Full-model NIFE encryption, key generation, BSGS runtime/memory, or practical scaling to 25.8M parameters.
- Disposable-PostgreSQL backend behavior in this evaluation; the gated test was skipped.
- Full EIP-191 service interoperability, frontend flows, live chain state, chain deployment configuration, or production migration safety.
- Formal NIFE privacy, differential privacy, score truthfulness, Byzantine robustness, or general collusion resistance.

Manuscripts may state that the specific tested commitment substitutions were rejected; one-miner score inflation was capped under the tested reveal set; singleton key release was withheld in the tested fixture; and accepted small synthetic aggregates matched their independent oracle. They should also report successful valid-update poisoning and majority-collusion reward capture. They must not claim global model robustness, formal security, score verification, full M1-M7 completion, or ChestXRay convergence based on this work.

## 11. Final status

**PARTIALLY COMPLETE.** The security and contract experiments, data-path audit, and bounded real-image local training/DGC smoke ran. The decisive remaining work is an isolated PostgreSQL-backed real HTTP lifecycle and a computationally bounded full-model NIFE/BSGS strategy, followed by global test-set evaluation across controlled honest and adversarial rounds. Until those execute, no global accuracy-under-attack claim or complete M1-M7 claim is supported.
