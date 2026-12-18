# FL baseline audit tools

This directory contains the FL model-layout and dataset audit artifacts for the 2026-12-18 learning-pipeline task.

## Current evidence

- The supplied `global_model_initial.h5` is a Keras Sequential CNN, not ResNet-18. See root `FL_LEARNING_PIPELINE_AUDIT.md` and `FL_BASELINE_VALIDATION_REPORT.md`.
- Dataset path/content reports and seed-42 deduplicated experimental partition manifests are under `results/`.
- `run_reconstruction_validation.py` runs the FL-client and aggregator workers in separate processes and compares production delta reconstruction with an independent direct-weight oracle on a small synthetic model. It is not a ChestXRay learning run.
- The generated manifests reference images and do not copy or modify the original dataset or existing partitions.

## Re-run commands

From the repository root, with the FL-client Python environment:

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

For a production loader smoke, set `FL_LOCAL_DATASET_PATH` to one partition directory containing `NORMAL/` and `PNEUMONIA/`. The loader uses `NORMAL=0`, `PNEUMONIA=1`, resize 224x224 RGB, and raw float values in `[0,255]`; confirm checkpoint preprocessing compatibility before training.

The reports distinguish code correctness from actual learning effectiveness. Do not reuse synthetic outputs as ChestXRay metrics and do not claim ResNet-18 validation from this checkpoint.
