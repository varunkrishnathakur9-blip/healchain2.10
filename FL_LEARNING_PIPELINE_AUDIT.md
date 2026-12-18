# FL Learning Pipeline Audit

**Date:** 2026-12-18  
**Overall status:** **PARTIALLY VALIDATED**. The supplied checkpoint does not satisfy the requested ResNet-18 architecture gate. The synthetic numerical reconstruction path passed, but no primary-model training, centralized baseline, IID/non-IID plaintext FL experiment, or performance claim is established.

## Scope and evidence

This audit used the user-supplied checkpoint `C:\Users\Lenovo\Downloads\global_model_initial.h5` and ChestXRay dataset directory. It inspected the actual FL-client and aggregator loading, training, update, artifact, and dataset paths; audited dataset paths and image contents; and ran a two-process numerical test against production functions using a small synthetic model. The original checkpoint, dataset images, original partition definitions, NIFE construction, incentive logic, and contracts were not changed.

Machine-readable outputs are in [`experimentation_and_result_Analysis/fl_baseline_validation/results`](experimentation_and_result_Analysis/fl_baseline_validation/results/). Exact commands and test outcomes are in [FL_BASELINE_VALIDATION_REPORT.md](FL_BASELINE_VALIDATION_REPORT.md).

## Checkpoint and architecture

The supplied file is 103,174,688 bytes with SHA-256 `405bb20d574b347ec06ca6905a35ba5e45f641e8f917e6dc2da16735657d4906`. Keras loaded it as a 10-layer `Sequential` model: Conv2D, MaxPooling2D, Conv2D, MaxPooling2D, Conv2D, MaxPooling2D, Flatten, Dense, Dropout, Dense. It has input `(None,224,224,3)`, output `(None,1)`, sigmoid activation, 25,783,873 trainable parameters, zero non-trainable parameters, no residual Add layers, no BatchNormalization layers, and no embedded preprocessing layers. Its stored compile metadata names binary cross-entropy and Adam at approximately `1e-4`; the current production local trainer uses SGD at `0.01`, so compile metadata does not establish the optimizer used to create the checkpoint. Deterministically sampled weight statistics were finite: min `-0.1519936472`, max `0.1456054300`, mean `-4.6705e-7`, standard deviation `0.00500612`, sampled 1st/50th/99th percentiles `[-0.00758793, 0.00001970, 0.00759111]`. These statistics do not establish pretraining.

The architecture is not ResNet-18 and is not a documented ResNet-18 adaptation. The inspected candidate checkpoints either share this CNN architecture, are not loadable as Keras models, or are not valid HDF5/Keras files. The supplied checkpoint's training/pretraining provenance cannot be established from its weights or available metadata. No other checkpoint was verified as ResNet-18. Therefore the required ResNet-18 production reconstruction and learning experiments are blocked pending a verified ResNet-18 checkpoint and its preprocessing provenance.

## Dataset integrity and partitions

The supplied dataset contains:

| Split | NORMAL | PNEUMONIA | Files |
|---|---:|---:|---:|
| Train | 1,341 | 3,875 | 5,216 |
| Test | 234 | 390 | 624 |
| Validation | 8 | 8 | 16 |

All scanned images decoded successfully. SHA-256 content comparison found 5,190 unique train images with 24 duplicate groups and 26 excess copies; 618 unique test images with six excess copies; and 16 unique validation images. No identical image content was found across train, validation, and test. A nested `chest_xray` copy contained the same image contents as the outer source splits.

The existing IID/non-IID partition manifests have complete path coverage of the 5,216 training paths, but content-level analysis found duplicates split across clients: 16 excess copies for IID-3, 23 for IID-5 and IID-5_2, 11 for non-IID-3, and 17 for non-IID-5. Thus path completeness did not establish unique example allocation. Separate content-deduplicated manifests were generated for IID-3, IID-5, non-IID-3, and non-IID-5 using seed 42. Each covers the 5,190 unique train contents once with zero cross-client content duplicates. Original partitions were preserved. The new JSON manifests are audit/experimental outputs and are not wired into the production loader.

For the deduplicated manifests, IID-3 client class counts `(NORMAL,PNEUMONIA)` are `(447,1284)`, `(447,1283)`, `(446,1283)`; IID-5 clients each have `(268,770)`. Non-IID-3 counts are `(536,385)`, `(268,3080)`, `(536,385)`; non-IID-5 counts are `(358,257)`, `(134,1540)`, `(357,257)`, `(134,1540)`, `(357,256)`. The non-IID partitions use label-skew allocation, not a verified Dirichlet process. Their assignment rules are recorded in `dataset_content_and_partition_audit.json` and the manifest files.

## Preprocessing, labels, and classifier compatibility

The checkpoint expects channels-last 224x224 RGB input, has one sigmoid output, and records binary cross-entropy. The supplied class-folder loader explicitly maps `NORMAL=0`, `PNEUMONIA=1`, decodes grayscale files, replicates grayscale to RGB, resizes to 224x224, and supplies finite float tensors without intensity normalization (observed pixel range `[0,255]`). A production-loader smoke on one actual IID client partition returned a batch of shape `(16,224,224,3)` and scalar labels in `{0,1}`.

The checkpoint contains no embedded rescaling/normalization. Its expected external pixel scaling and training provenance are unknown. A bounded diagnostic on the 16 validation images compared `[0,255]`, `[0,1]`, and `[-1,1]`; every variant predicted NORMAL for all 16 and had 0.5 accuracy and balanced accuracy. The diagnostic is too small to select preprocessing. The test split was not accessed. Consequently preprocessing is **not established as checkpoint-compatible**, and the validation diagnostic is not model-performance evidence.

Raw-input probabilities had min/max/mean/std `6.15e-12 / 0.0036561 / 0.0002387 / 0.0008832`, with 1/10/50/90/99 percentiles `7.29e-12 / 2.47e-11 / 1.05e-9 / 8.04e-5 / 0.0031314`; BCE was `6.83345`. For `[0,1]`, the corresponding min/max/mean/std were `0.47471 / 0.49450 / 0.48209 / 0.00578`, BCE `0.69158`. For `[-1,1]`, they were `0.45157 / 0.49469 / 0.47238 / 0.00964`, BCE `0.69297`. All candidate confusion matrices were TN=8, FP=0, FN=8, TP=0. This shows that raw scaling yields near-zero probabilities on this diagnostic; it does not identify the root cause without checkpoint provenance and a representative validation set.

## Production path and corrections

Inspected source includes `fl_client/src/training/model.py`, `trainer.py`, `gradient.py`, `model/loader.py`, `dataset/loader.py`, `tasks/lifecycle.py`, DGC and quantization helpers, plus aggregator `model/apply_update.py`, `model/loader.py`, `model/vector_model.py`, and `model/artifact.py`.

The miner's update convention is `g_i = W_t - W_i_local`; initial values are captured before training. The aggregator applies `W_(t+1) = W_t - sum_i(y_i*g_i)/sum_i(y_i)`. If every local model starts from the same `W_t`, parameter ordering agrees, and weights are positive with a nonzero sum, this is algebraically the direct weighted average of local trainable weights. This does not establish that protocol weights equal sample counts. The legacy backend metadata path assigns unit weights; v2 uses session metadata weights. Do not describe either as sample-weighted FedAvg without run-specific evidence.

The implementation exposed a trainable/non-trainable layout mismatch: miners form vectors from trainable variables, while aggregator H5 traversal and whole-model setters could include non-trainable state such as BatchNormalization moving statistics. Equal vector lengths alone also do not establish equal parameter ordering. The bounded correction introduces `healchain_learning/model_layout.py` with ordered variable names, shapes, dtypes, trainability, trainable offsets, strict H5 metadata parsing, and a deterministic digest. Trainable values are transferred as the update vector; named non-trainable checkpoint state is carried separately. It also fails closed on unknown H5 ordering, layout mismatch, or missing layout metadata in JSON model artifacts. Older flat model JSONs without a layout digest can no longer be used directly as a base/update artifact; they must be recreated or reserialized against the matching H5 checkpoint. This compatibility restriction is needed because matching vector length alone cannot establish parameter order.

Other corrections in scope:

- `KerasModelWrapper` now keeps independent copies of the initial trainable arrays and checks variable count/shape when extracting `W_t-W_local`.
- Aggregator reconstruction stores trainable-only values and casts the result back to each source variable dtype before serialization. Non-trainable global state is retained rather than federated or recalibrated.
- Model artifact reload validates parameter count/layout and restores named non-trainable state.
- FL task loading now raises on failure instead of silently substituting `SimpleCNN`; logging reports model structure without dumping weights.
- `FL_LOCAL_DATASET_PATH` provides an explicit class-folder input path while leaving the existing `.npy`/`labels.json` path intact.

The BatchNormalization policy is explicit for the first baseline: aggregate trainable parameters only and retain the global base checkpoint's non-trainable state. A synthetic test confirms preservation and round-trip, but there was no ResNet-18 checkpoint on which to validate its BatchNormalization behavior. Federated BN aggregation/recalibration is not introduced.

The currently inspected aggregator `VectorModel`/runtime evaluation path is not a general Keras image evaluator; an appropriate Keras evaluator hook or compatible task evaluator is needed to report ChestXRay candidate accuracy for this checkpoint. That downstream evaluation integration was not implemented in this task. No candidate or learning metric was generated from the synthetic reconstruction harness.

## Numerical evidence

`run_reconstruction_validation.py` used separate FL-client and aggregator processes and production training/update extraction, H5 reading, update application, artifact generation, and model restore functions. It trained two synthetic six-sample client batches per round on a 275-trainable-parameter residual CNN with BatchNormalization and a projection shortcut, using integer weights 1 and 3. This test model is **not ResNet-18** and its samples are synthetic.

| Check | Result |
|---|---:|
| Round 1 max absolute error vs direct-weight oracle | `5.960464477539063e-08` |
| Round 1 relative L2 error | `2.8449154949136656e-08` |
| Round 2 max absolute error vs direct-weight oracle | `5.960464477539063e-08` |
| Round 2 relative L2 error | `2.495695591038357e-08` |
| Zero-update max absolute error | `0.0` |
| Single-miner max absolute error | `5.820766091346741e-11` |
| Checkpoint weight reload max error | `0.0` |
| Prediction round-trip max error | `0.0` |
| Cross-process layout digest for supplied checkpoint | exact match |
| Deliberately incompatible layout | rejected |
| Missing layout metadata at FL-client artifact restore | rejected |
| Missing layout metadata at aggregator JSON load | rejected |

These results establish numerical agreement for the small synthetic fixture. They do not validate reconstruction/training of the 25.8-million-parameter supplied checkpoint, ChestXRay FedAvg, convergence, or secure aggregation. The shared layout digest of the supplied checkpoint verifies both code paths read the same layout metadata; it is not evidence the checkpoint is ResNet-18.

## Classification and remaining gates

| Area | Classification | Basis |
|---|---|---|
| ResNet-18 checkpoint verification | **FAILED** | Supplied model and inspected candidates are not verified ResNet-18. |
| Dataset integrity | **PARTIALLY VERIFIED** | Content-hashed splits are disjoint and readable; original client partitions have cross-client duplicate content. |
| Preprocessing correctness | **PARTIALLY VERIFIED** | Loader behavior and labels observed; checkpoint normalization provenance unknown. |
| Local training correctness | **PARTIALLY VERIFIED** | Production local training/update extraction exercised on synthetic model/data only. |
| Pseudo-gradient extraction | **VERIFIED for synthetic fixture** | Compared against independently captured initial and trained arrays. |
| Parameter ordering | **CORRECTED AND VERIFIED for tested layouts** | Same checkpoint digest cross-process; incompatible test layout rejected. |
| BatchNormalization handling | **PARTIALLY VERIFIED** | Synthetic BN state retained and round-tripped; no actual ResNet checkpoint. |
| Global reconstruction | **VERIFIED for synthetic fixture** | Two rounds matched independent direct-weight oracle within float32 tolerance. |
| Checkpoint round trip | **VERIFIED for synthetic fixture** | Synthetic weights and predictions reloaded exactly. |
| Centralized learning diagnostic | **NOT EXECUTED** | Required ResNet-18 model unavailable; 16-image preprocessing check is not training. |
| IID plaintext FL | **NOT EXECUTED** | No selected ResNet-18 and no real-image training run. |
| Non-IID plaintext FL | **NOT EXECUTED** | Same blocker. |
| Quantization/compression diagnostics | **NOT EXECUTED** | This task did not replay updates through compression or quantization. |
| Regression compatibility | **PARTIALLY VERIFIED** | Focused and full aggregator results are in the validation report; known legacy dense failure remains. |

The next learning experiment requires a verified ResNet-18 checkpoint (or an explicit decision to change the architecture requirement), and checkpoint-specific preprocessing provenance or a documented, bounded validation-selection protocol. Only then should centralized and plaintext IID/non-IID FL baselines be run. Do not treat this audit as a performance or privacy validation.
