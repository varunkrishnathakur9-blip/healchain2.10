# FL Baseline Validation Report

**Date:** 2026-12-18  
**Overall classification:** **PARTIALLY VALIDATED**  
**Starting branch/HEAD:** `codex/nife-v2-research-prototype` / `1d38aa13ef2db49e8f6d99c42603adbd0f72db6d`  
**Recovery checkpoint:** local branch `checkpoint/fl-learning-pipeline-2026-12-18` at starting HEAD. No commit, push, deployment, production database access, or live-chain operation was performed.

## Summary

The supplied `global_model_initial.h5` loads, but it is a 25,783,873-parameter Sequential CNN with no residual blocks or BatchNormalization, not the required ResNet-18. No inspected candidate was verified as ResNet-18. Therefore ResNet-18 training, centralized learning, IID/non-IID plaintext FL, compression diagnostics, and ResNet-18 reconstruction were not run.

Independent source inspection found that miner updates contain trainable parameters only, while the old aggregator H5 flatten/assignment path could include non-trainable state and guessed ordering. The code was corrected to use a canonical parameter layout, separate non-trainable state, preserve source dtypes, fail closed on model load, and support an explicit class-folder dataset path. The actual production extraction and aggregator reconstruction functions matched an independent plaintext weighted-average oracle in a two-round synthetic CNN fixture. That validates the tested numerical path, not ChestXRay learning performance.

## Environment and inputs

- Supplied checkpoint: `C:\Users\Lenovo\Downloads\global_model_initial.h5`, SHA-256 `405bb20d574b347ec06ca6905a35ba5e45f641e8f917e6dc2da16735657d4906`, 103,174,688 bytes.
- Dataset: user-provided ChestXRay directory. Images were read for audits and a loader smoke; source files were not modified or copied.
- FL Python: `C:\repos\healchain\fl_client\venv\Scripts\python.exe`, Python 3.11.9, TensorFlow 2.20, Keras 3.13.2, Torch 2.9.1, Pillow 12.1; pytest is not installed in this venv.
- Pytest runner: `C:\Python314\python.exe`; TensorFlow/h5py are not installed in that interpreter. It was used only for pure Python tests.
- The synthetic reconstruction workers used one process per component and `TF_ENABLE_ONEDNN_OPTS=0` to avoid a TensorFlow 2.22 oneDNN native crash seen in the temporary environment. This was harness-only.
- Available memory/disk limited large-model experiments; the primary blocker is the architecture mismatch, not a fabricated substitute model.

## Model and dataset results

Checkpoint details and candidate inventory are in `experimentation_and_result_Analysis/fl_baseline_validation/results/model_audit.json`. The selected file is a Sequential CNN, 224x224x3, one sigmoid output, binary-cross-entropy metadata, 25,783,873 trainable parameters, zero non-trainable parameters, and no embedded normalization. Pretrained status and intended input scaling cannot be established. A 16-image validation-only diagnostic tried raw pixels, `[0,1]`, and `[-1,1]`; each predicted NORMAL for every image and had accuracy/balanced accuracy 0.5. No preprocessing was selected; this sample is not sufficient for tuning. The test split was not read for this diagnostic.

For raw `[0,255]` input, probability min/max/mean/std were `6.15e-12 / 0.0036561 / 0.0002387 / 0.0008832`; BCE was `6.83345`. With `[0,1]`, these summary values were `0.47471 / 0.49450 / 0.48209 / 0.00578`, BCE `0.69158`; with `[-1,1]`, they were `0.45157 / 0.49469 / 0.47238 / 0.00964`, BCE `0.69297`. All predictions were NORMAL (TN=8, FP=0, FN=8, TP=0). The raw-input probabilities are near zero, but this bounded diagnostic does not establish whether scaling, checkpoint provenance, or another factor caused the prior single-class behavior.

The source dataset had 5,216 train files (1,341 NORMAL, 3,875 PNEUMONIA), 624 test files (234, 390), and 16 validation files (8, 8). All scanned image files decoded. Content SHA-256 identified 5,190 unique train contents, 618 unique test contents, and 16 unique validation contents; there was no content overlap between those source splits. Existing partitions covered all source training paths but had 11–23 duplicate-content excess images across clients, depending on the partition. Separate seed-42 manifests for IID-3/IID-5/non-IID-3/non-IID-5 allocate the 5,190 unique training contents with no cross-client duplicate hashes; they do not overwrite existing partitions and are not directly consumed by the production loader. Raw audits are in `dataset_path_audit.json`, `dataset_content_audit.json`, and `dataset_content_and_partition_audit.json`.

The production class-folder loader mapped NORMAL to 0 and PNEUMONIA to 1, decoded grayscale, converted to three channels, resized to 224x224 and kept values in `[0,255]`. One actual IID client partition yielded a finite batch `(16,224,224,3)` and scalar binary labels. No training or evaluation on the test split occurred.

## Numerical reconstruction results

The synthetic harness used the actual FL-client local training and update extraction, actual aggregator H5 loading/update application/artifact creation, and actual FL-client artifact reload. The independent oracle was computed from local trained weights and integer weights `[1,3]`, separately from the aggregator output. The fixture was a synthetic 275-parameter residual CNN with BatchNormalization and a projection shortcut; it was not ResNet-18 and did not use ChestXRay images.

| Measurement | Result |
|---|---:|
| Round 1 weighted direct-weight max absolute error | `5.960464477539063e-08` |
| Round 1 relative L2 error | `2.8449154949136656e-08` |
| Round 2 weighted direct-weight max absolute error | `5.960464477539063e-08` |
| Round 2 relative L2 error | `2.495695591038357e-08` |
| Zero-update max absolute error | `0.0` |
| Single-miner max absolute error | `5.820766091346741e-11` |
| Synthetic checkpoint weight reload error | `0.0` |
| Synthetic checkpoint prediction round-trip error | `0.0` |
| Supplied checkpoint FL/aggregator layout digest | exact match, `4d244cbc573bd3b838f63c0e5fd912fe290e9b989af7d8bfc7af07bcdbe0fe28` |
| Invalid layout fixture | rejected |
| Missing layout metadata at FL-client restore and aggregator JSON load | rejected by both |

The selected checkpoint's 25,783,873-parameter vector was inspected and its FL/aggregator layout digests matched. It was not locally trained or reconstructed through a ResNet-specific test because it is not ResNet-18. The exact harness output is `reconstruction_validation.json`.

The update convention was preserved: `g_i=W_t-W_i_local`, then `W_(t+1)=W_t-sum_i(y_i*g_i)/sum_i(y_i)`. Source inspection shows the legacy route uses unit participant weights; it does not establish sample-weighted FedAvg. V2 weights are session descriptor values. The synthetic `[1,3]` weights are test values only.

The existing aggregator `VectorModel`/runtime evaluator is not a general Keras image evaluator, so candidate accuracy on the supplied image dataset would also require a compatible task evaluator. This was inspected but not implemented here.

## Corrections and changed files

Production changes:

- `healchain_learning/__init__.py`, `healchain_learning/model_layout.py`: shared canonical ordered layout, digest, trainable-only flatten/assignment, H5 parsing, named non-trainable state preservation.
- `fl_client/src/training/model.py`: independent initial weight snapshots, shape/count checks, trainable-only vectors and explicit separate non-trainable state handling.
- `fl_client/src/model/loader.py`: require and validate artifact parameter count/layout and restore non-trainable state.
- `fl_client/src/tasks/lifecycle.py`: fail explicitly if task model cannot load; no silent SimpleCNN substitution; avoid logging weights.
- `fl_client/src/dataset/loader.py`: explicit `FL_LOCAL_DATASET_PATH` class-folder adapter; preserves `.npy` layout behavior.
- `aggregator/src/model/loader.py`: H5 order must be established from Keras metadata; no arbitrary HDF5 traversal fallback; flat JSON base artifacts must contain a validated layout.
- `aggregator/src/model/vector_model.py`: validate vector dimension/layout and cast updates back to source variable dtypes.
- `aggregator/src/model/artifact.py`: carry parameter layout and non-trainable state in artifacts.

These changes do not modify NIFE/NDD-FE, quantization, compression, signatures, score commitments, incentive rules, contracts, or encrypted protocol formats. A future protocol-level binding of the layout digest is not part of this change. Compatibility limitation: existing flat JSON model artifacts without parameter_layout are rejected by both the aggregator and FL-client because their parameter order cannot be verified from vector length. Re-serialize such artifacts against the matching H5 checkpoint before using them; no historical artifacts were modified in this task.

Documentation/evidence added or updated:

- `FL_LEARNING_PIPELINE_AUDIT.md`, this report, `AGENTS.md`, `fl_client/README.md`, `aggregator/README.md`, `experimentation_and_result_Analysis/README.md`.
- `experimentation_and_result_Analysis/fl_baseline_validation/README.md`, audit/harness scripts, result JSONs, and four deduplicated client manifests.

The original supplied checkpoint and existing IID/non-IID partitions were not changed. The new manifests contain path references and counts, not copied images.

## Commands and executed tests

The audit scripts were invoked from the repository root using the existing FL Python environment. The paths below are PowerShell variables for the supplied inputs:

```powershell
$py = 'C:\repos\healchain\fl_client\venv\Scripts\python.exe'
$dataset = 'C:\Users\Lenovo\Documents\Sem7_Proj_IEEE_papers\ESB_FL\Healchain_Dataset\chest_xray'
$checkpoint = 'C:\Users\Lenovo\Downloads\global_model_initial.h5'
& $py experimentation_and_result_Analysis/fl_baseline_validation/audit_model.py --checkpoint $checkpoint --dataset-root $dataset --output experimentation_and_result_Analysis/fl_baseline_validation/results/model_audit.json
& $py experimentation_and_result_Analysis/fl_baseline_validation/audit_dataset.py --dataset-root $dataset --source-only --include-nested --output experimentation_and_result_Analysis/fl_baseline_validation/results/dataset_content_audit.json
& $py experimentation_and_result_Analysis/fl_baseline_validation/audit_dataset.py --dataset-root $dataset --output experimentation_and_result_Analysis/fl_baseline_validation/results/dataset_content_and_partition_audit.json
& $py experimentation_and_result_Analysis/fl_baseline_validation/create_deduplicated_partition_manifests.py --dataset-root $dataset --output-dir experimentation_and_result_Analysis/fl_baseline_validation/results/deduplicated_manifests
& $py experimentation_and_result_Analysis/fl_baseline_validation/run_reconstruction_validation.py --checkpoint $checkpoint --output experimentation_and_result_Analysis/fl_baseline_validation/results/reconstruction_validation.json
```

The existing path-level audit command was:

```powershell
& $py experimentation_and_result_Analysis/adversarial_evaluation/audit_chest_xray.py --dataset-root $dataset --output experimentation_and_result_Analysis/fl_baseline_validation/results/dataset_path_audit.json
```

The class-folder loader smoke ran from `C:\repos\healchain\fl_client` with `FL_LOCAL_DATASET_PATH` set to the IID-3 `client_01` partition, `PYTHONPATH=src`, and bounded TensorFlow thread settings. It logged 1,739 samples (NORMAL 447/PNEUMONIA 1,292), returned finite images `(16,224,224,3)`, labels `(16,)` in `{0,1}`, and pixel range 0–255. Setup and the exact Python expression were:

```powershell
cd C:\repos\healchain\fl_client
$env:FL_LOCAL_DATASET_PATH = "$dataset\train_iid_3_clients\client_01"
$env:TF_ENABLE_ONEDNN_OPTS = '0'
$env:TF_NUM_INTRAOP_THREADS = '1'
$env:TF_NUM_INTEROP_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:TF_CPP_MIN_LOG_LEVEL = '2'
$env:PYTHONPATH = 'src'
& $py -c "import numpy as np; from dataset.loader import load_local_dataset; ds=load_local_dataset('chestxray'); x,y=next(iter(ds.take(1))); a=x.numpy(); b=y.numpy(); print({'images':a.shape,'labels':b.shape,'label_values':sorted(set(b.tolist())),'pixel_min':float(a.min()),'pixel_max':float(a.max()),'finite':bool(np.isfinite(a).all())})"
```

The numerical harness command exited 0 and wrote `reconstruction_validation.json`:

```powershell
& $py experimentation_and_result_Analysis/fl_baseline_validation/run_reconstruction_validation.py --checkpoint $checkpoint --output experimentation_and_result_Analysis/fl_baseline_validation/results/reconstruction_validation.json
```

Python syntax compilation of changed production and harness files passed:

```powershell
& $py -m py_compile healchain_learning\__init__.py healchain_learning\model_layout.py fl_client\src\training\model.py fl_client\src\model\loader.py fl_client\src\tasks\lifecycle.py fl_client\src\dataset\loader.py aggregator\src\model\loader.py aggregator\src\model\vector_model.py aggregator\src\model\artifact.py experimentation_and_result_Analysis\fl_baseline_validation\audit_model.py experimentation_and_result_Analysis\fl_baseline_validation\audit_dataset.py experimentation_and_result_Analysis\fl_baseline_validation\create_deduplicated_partition_manifests.py experimentation_and_result_Analysis\fl_baseline_validation\run_reconstruction_validation.py experimentation_and_result_Analysis\fl_baseline_validation\fl_worker.py experimentation_and_result_Analysis\fl_baseline_validation\aggregator_worker.py
```

The FL environment has no pytest, so no package was installed. The Python 3.14 runner executed the incentive commitment test with 17 passed:

```powershell
C:\Python314\python.exe -m pytest -p no:cacheprovider tests/nife_v2/test_incentive_commitment.py -q
```

Two focused aggregator tests each passed: `tests/integration/test_end_to_end.py` (mocked integration) and `tests/test_model_update_sign.py`.

The aggregator task-configuration concurrency test also passed all 5 tests:

```powershell
cd C:\repos\healchain\aggregator
C:\Python314\python.exe -c "import sys,pytest; sys.path.insert(0,'src'); raise SystemExit(pytest.main(['-p','no:cacheprovider','--basetemp=C:/repos/healchain/aggregator/.pytest-fl-baseline','-q','tests/test_task_configuration_concurrency.py']))"
```

The existing FL-client scoring validation harness passed its finite, zero, NaN, infinity, and over-bound inputs:

```powershell
cd C:\repos\healchain\fl_client
C:\Python314\python.exe t4_scoring_harness.py
```

It accepted finite `[3,4]` with quantized `[3000000,4000000]` and score `5.0`, accepted zero with score `0.0`, and rejected NaN, infinity, and a finite `1e30` gradient exceeding the bound `10000`.

Full aggregator suite, using a writable temporary directory:

```powershell
cd C:\repos\healchain\aggregator
C:\Python314\python.exe -c "import sys,pytest; sys.path.insert(0,'src'); raise SystemExit(pytest.main(['-p','no:cacheprovider','--basetemp=C:/repos/healchain/aggregator/.pytest-fl-baseline','-q']))"
```

**Final result after the JSON layout fail-closed change:** exit 1; 74 passed, 1 failed, 4 warnings in 80.85 seconds. The sole failure was `scripts/test_crypto.py::test_ndd_fe_pipeline`, raising `ValueError: Invalid ciphertext format` in the unsupported legacy dense path. Four existing `PytestReturnNotNoneWarning` warnings came from `simple_test.py`. An earlier attempt also hit a pytest temp-directory permission error; the corrected `--basetemp` run removed that setup error, not the dense-path failure.

Focused commands, each exit 0 / `1 passed`:

```powershell
C:\Python314\python.exe -c "import sys,pytest; sys.path.insert(0,'src'); raise SystemExit(pytest.main(['-p','no:cacheprovider','--basetemp=C:/repos/healchain/aggregator/.pytest-fl-baseline','-q','tests/integration/test_end_to_end.py']))"
C:\Python314\python.exe -c "import sys,pytest; sys.path.insert(0,'src'); raise SystemExit(pytest.main(['-p','no:cacheprovider','--basetemp=C:/repos/healchain/aggregator/.pytest-fl-baseline','-q','tests/test_model_update_sign.py']))"
```

The end-to-end pytest test uses mocks; it is not evidence of a live backend, database, or blockchain run.

The NIFE v2 pytest suite was rerun after the final model-layout changes with the isolated writable temp path; the final run completed with **27 passed, 1 skipped**. The skip reason was `explicit disposable NIFE_V2_INTEGRATION_DATABASE_URL is not set`. An earlier custom-temp run completed with 26 passed, 1 skipped, and one failure in `test_tp_chain_binding_with_disposable_hardhat_escrow` because the isolated child process's local escrow deployment failed. The existing test reports only the generic failure and suppresses the child stderr, so that transient failure's underlying cause is not established. A subsequent run and the final run passed this local-chain test. An initial run using pytest's default temp root had 22 passed and 6 setup errors because it could not scan `C:\Users\Lenovo\AppData\Local\Temp\pytest-of-Lenovo`; specifying `--basetemp` resolved those setup errors. Local-chain test reliability remains a limitation. The disposable PostgreSQL/backend HTTP integration was not run.

```powershell
cd C:\repos\healchain
C:\Python314\python.exe -m pytest -p no:cacheprovider --basetemp=C:/repos/healchain/fl_client/venv/pytest_tmp_nife_20261218 tests\nife_v2 -q -rs
```

The rerun exited 0. It did not access a production DB or remote chain; the environment-gated HTTP/PostgreSQL test was skipped.

## Failed, skipped, and unverified work

- **Architecture gate failed:** no verified ResNet-18 checkpoint was available among inspected candidates.
- Centralized training, actual ChestXRay client training, plaintext FedAvg with real images, IID/non-IID learning curves, held-out test metrics, quantitative compression diagnostics, and primary-model checkpoint round-trip were not executed.
- No 100/1,000/10,000/100,000-parameter performance benchmark or peak-memory measurement was generated. No figures were generated because there are no actual learning-curve metrics to plot.
- The 16-image validation diagnostic cannot establish intended checkpoint preprocessing.
- The prior single-class prediction behavior cannot be attributed to one cause from this audit. Raw `[0,255]` scaling produces near-zero probabilities on the small validation sample, while rescaled variants remain below the classification threshold; checkpoint provenance, representative validation data, and actual training are still needed to distinguish the causes.
- Existing content-duplicated partitions remain untouched; new content-deduplicated manifests are experimental artifacts.
- BatchNormalization preservation passed only on the synthetic residual-CNN fixture. No BatchNorm aggregation/recalibration rule was added.
- The existing aggregator dense test remains a failure; dense aggregation is not supported or validated.
- A NIFE v2 local Hardhat escrow integration attempt failed once and passed on rerun; since the test suppresses child stderr, investigate this test flake before treating the disposable local-chain check as stable. The PostgreSQL-gated HTTP integration remains unverified.
- No full M1–M7 workflow, production database, or live-chain operation was run.

## Exact changed-file inventory

Modified tracked files:

- `AGENTS.md`
- `aggregator/README.md`
- `aggregator/src/model/artifact.py`
- `aggregator/src/model/loader.py`
- `aggregator/src/model/vector_model.py`
- `experimentation_and_result_Analysis/README.md`
- `fl_client/README.md`
- `fl_client/src/dataset/loader.py`
- `fl_client/src/model/loader.py`
- `fl_client/src/tasks/lifecycle.py`
- `fl_client/src/training/model.py`

New source, test harness, documentation, and evidence files:

- `FL_BASELINE_VALIDATION_REPORT.md`
- `FL_LEARNING_PIPELINE_AUDIT.md`
- `healchain_learning/__init__.py`
- `healchain_learning/model_layout.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/README.md`
- `experimentation_and_result_Analysis/fl_baseline_validation/audit_dataset.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/audit_model.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/create_deduplicated_partition_manifests.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/fl_worker.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/aggregator_worker.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/run_reconstruction_validation.py`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/dataset_content_and_partition_audit.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/dataset_content_audit.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/dataset_path_audit.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/model_audit.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/reconstruction_validation.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/deduplicated_manifests/iid_3_clients.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/deduplicated_manifests/iid_5_clients.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/deduplicated_manifests/non_iid_3_clients.json`
- `experimentation_and_result_Analysis/fl_baseline_validation/results/deduplicated_manifests/non_iid_5_clients.json`

## Final assessment

The tested synthetic trainable-only plaintext reconstruction path is numerically correct to float32 precision across two rounds, and the local class-folder loader and dataset-content checks work as recorded. The requested learning baseline is **not established**: the supplied model is not ResNet-18, its preprocessing provenance is unknown, and no real-image training or global learning experiment was run. Current classification is **PARTIALLY VALIDATED**. Obtain and verify the intended ResNet-18 checkpoint before reporting ResNet-18 or ChestXRay FL performance.
