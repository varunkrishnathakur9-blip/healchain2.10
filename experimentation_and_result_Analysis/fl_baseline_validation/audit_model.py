"""Inspect Keras checkpoint candidates and run validation-only input-scale diagnostics."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import random
from pathlib import Path
from typing import Any

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")
os.environ.setdefault("TF_NUM_INTRAOP_THREADS", "1")
os.environ.setdefault("TF_NUM_INTEROP_THREADS", "1")

import h5py
import numpy as np
import tensorflow as tf


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _weight_summary(model: Any) -> dict[str, Any]:
    variables = list(model.trainable_weights)
    parameter_count = sum(int(np.prod(variable.shape)) for variable in variables)
    total = 0
    sum_values = 0.0
    sum_squares = 0.0
    minimum = float("inf")
    maximum = float("-inf")
    finite = True
    sample_parts = []
    sampler = random.Random(20261218)
    for variable in variables:
        values = np.asarray(variable.numpy()).reshape(-1)
        total += int(values.size)
        finite = finite and bool(np.isfinite(values).all())
        if values.size:
            as64 = values.astype(np.float64, copy=False)
            sum_values += float(np.sum(as64, dtype=np.float64))
            sum_squares += float(np.dot(as64, as64))
            minimum = min(minimum, float(np.min(values)))
            maximum = max(maximum, float(np.max(values)))
            sample_budget = 100_000
            proportional_count = max(1, round(sample_budget * values.size / max(1, parameter_count)))
            sample_indices = sampler.sample(range(values.size), min(values.size, proportional_count))
            sample_parts.append(values[sample_indices].astype(np.float64, copy=False))
    sample = np.concatenate(sample_parts) if sample_parts else np.asarray([], dtype=np.float64)
    mean = sum_values / total if total else 0.0
    variance = max(0.0, sum_squares / total - mean * mean) if total else 0.0
    percentiles = np.percentile(sample, [1, 50, 99]).tolist() if sample.size else [0, 0, 0]
    return {
        "count": total,
        "all_finite": finite,
        "minimum": minimum if total else None,
        "maximum": maximum if total else None,
        "mean": mean,
        "standard_deviation": variance ** 0.5,
        "sampled_percentiles_1_50_99": percentiles,
        "percentile_method": "deterministic uniform-index sample proportional to each variable size, at most 100000 values overall",
    }


def _activation_name(layer: Any) -> str | None:
    activation = getattr(layer, "activation", None)
    return getattr(activation, "__name__", None)


def _model_info(path: Path, *, load_model: bool) -> dict[str, Any]:
    info: dict[str, Any] = {
        "path": str(path.resolve()),
        "size_bytes": path.stat().st_size,
        "sha256": _sha256(path),
        "hdf5_container": bool(h5py.is_hdf5(path)),
        "keras_loadable": False,
    }
    if not load_model or not info["hdf5_container"]:
        return info
    model = None
    try:
        model = tf.keras.models.load_model(path, compile=True)
        trainable = sum(int(np.prod(weight.shape)) for weight in model.trainable_weights)
        non_trainable = sum(int(np.prod(weight.shape)) for weight in model.non_trainable_weights)
        info.update({
            "keras_loadable": True,
            "model_class": model.__class__.__name__,
            "input_shape": model.input_shape,
            "output_shape": model.output_shape,
            "layer_count": len(model.layers),
            "layer_classes": [layer.__class__.__name__ for layer in model.layers],
            "add_layer_count": sum(layer.__class__.__name__ == "Add" for layer in model.layers),
            "batch_normalization_layer_count": sum(
                layer.__class__.__name__ == "BatchNormalization" for layer in model.layers
            ),
            "trainable_parameter_count": trainable,
            "non_trainable_weight_count": non_trainable,
            "total_parameter_count": int(model.count_params()),
            "output_activation": _activation_name(model.layers[-1]) if model.layers else None,
            "loss": (
                getattr(model.loss, "name", None)
                or getattr(model.loss, "__name__", None)
                or type(model.loss).__name__
            ) if model.loss is not None else None,
            "optimizer_class": model.optimizer.__class__.__name__ if model.optimizer else None,
            "optimizer_learning_rate": (
                float(tf.keras.backend.get_value(model.optimizer.learning_rate))
                if model.optimizer and hasattr(model.optimizer, "learning_rate") else None
            ),
            "preprocessing_layers": [
                {"name": layer.name, "class": layer.__class__.__name__}
                for layer in model.layers
                if layer.__class__.__name__ in {"Rescaling", "Normalization", "Lambda"}
            ],
            "trainable_weight_characteristics": _weight_summary(model),
        })
    except Exception as exc:
        info["load_error_type"] = type(exc).__name__
    finally:
        if model is not None:
            del model
            tf.keras.backend.clear_session()
            gc.collect()
    return info


def _validation_images(dataset_root: Path, model_input_shape: Any) -> tuple[np.ndarray, np.ndarray]:
    if not isinstance(model_input_shape, tuple) or len(model_input_shape) != 4:
        raise ValueError("Preprocessing diagnostic requires a channels-last 2D image model")
    height, width, channels = model_input_shape[1:]
    if height is None or width is None or channels not in (1, 3):
        raise ValueError("Preprocessing diagnostic requires fixed H/W and one or three channels")
    images, labels = [], []
    for class_name, label in (("NORMAL", 0), ("PNEUMONIA", 1)):
        paths = sorted((dataset_root / "val" / class_name).glob("*.jpeg"))
        for path in paths:
            encoded = tf.io.read_file(str(path))
            image = tf.image.decode_jpeg(encoded, channels=1)
            if channels == 3:
                image = tf.image.grayscale_to_rgb(image)
            image = tf.image.resize(image, (int(height), int(width))).numpy().astype(np.float32)
            images.append(image)
            labels.append(label)
    return np.stack(images), np.asarray(labels, dtype=np.int64)


def _metrics(labels: np.ndarray, probabilities: np.ndarray) -> dict[str, Any]:
    clipped = np.clip(probabilities, 1e-7, 1 - 1e-7)
    predicted = (probabilities >= 0.5).astype(np.int64)
    tn = int(np.sum((labels == 0) & (predicted == 0)))
    fp = int(np.sum((labels == 0) & (predicted == 1)))
    fn = int(np.sum((labels == 1) & (predicted == 0)))
    tp = int(np.sum((labels == 1) & (predicted == 1)))
    recall = tp / (tp + fn) if tp + fn else 0.0
    specificity = tn / (tn + fp) if tn + fp else 0.0
    return {
        "sample_count": int(labels.size),
        "accuracy": float(np.mean(predicted == labels)),
        "balanced_accuracy": float((recall + specificity) / 2),
        "binary_crossentropy": float(-np.mean(labels * np.log(clipped) + (1 - labels) * np.log(1 - clipped))),
        "confusion_matrix_tn_fp_fn_tp": [[tn, fp], [fn, tp]],
        "predicted_class_counts": {"NORMAL_0": int(np.sum(predicted == 0)), "PNEUMONIA_1": int(np.sum(predicted == 1))},
        "probability_min_max_mean_std": [
            float(np.min(probabilities)), float(np.max(probabilities)),
            float(np.mean(probabilities)), float(np.std(probabilities)),
        ],
        "probability_percentiles_1_10_50_90_99": np.percentile(
            probabilities, [1, 10, 50, 90, 99]
        ).tolist(),
    }


def _preprocessing_diagnostics(checkpoint: Path, dataset_root: Path) -> dict[str, Any]:
    model = tf.keras.models.load_model(checkpoint, compile=True)
    images, labels = _validation_images(dataset_root, model.input_shape)
    configs = {
        "raw_0_255": images,
        "rescale_0_1": images / 255.0,
        "rescale_minus1_plus1": images / 127.5 - 1.0,
    }
    results = {}
    for name, values in configs.items():
        output = model(tf.convert_to_tensor(values, dtype=tf.float32), training=False).numpy()
        if output.ndim != 2 or output.shape[1] != 1:
            raise ValueError("Binary preprocessing diagnostic requires one model output")
        probabilities = output.reshape(-1).astype(np.float64)
        results[name] = _metrics(labels, probabilities)
    result = {
        "validation_sample_count": int(labels.size),
        "class_counts": {"NORMAL": int(np.sum(labels == 0)), "PNEUMONIA": int(np.sum(labels == 1))},
        "resize_and_channels": "TensorFlow JPEG decode; grayscale-to-RGB for 3-channel input; tf.image.resize; channels-last",
        "candidates": results,
        "selection": "none; 16 validation examples are too small and checkpoint preprocessing provenance is unavailable",
    }
    del model
    tf.keras.backend.clear_session()
    gc.collect()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.checkpoint.is_file() or not args.dataset_root.is_dir():
        raise FileNotFoundError("Checkpoint or dataset root is unavailable")

    root = Path(__file__).resolve().parents[2]
    candidate_paths = {args.checkpoint.resolve(), root / "global_model_initial_test.h5"}
    for directory in (root / "fl_client" / "models", root / "aggregator" / "artifacts", root / "experimentation_and_result_Analysis"):
        if directory.is_dir():
            candidate_paths.update(path.resolve() for path in directory.rglob("*.h5"))
    candidates = [
        _model_info(path, load_model=bool(h5py.is_hdf5(path)))
        for path in sorted(candidate_paths)
        if path.is_file()
    ]
    selected = next(item for item in candidates if Path(item["path"]) == args.checkpoint.resolve())
    if not selected["keras_loadable"]:
        raise ValueError("Selected checkpoint is not loadable by the current Keras environment")
    selected["architecture_assessment"] = (
        "ResNet-18" if selected["batch_normalization_layer_count"] > 0 and selected["add_layer_count"] == 8
        else "not verified as ResNet-18"
    )
    selected["pretrained_status"] = "cannot be established from checkpoint weights or available provenance"
    preprocessing = _preprocessing_diagnostics(args.checkpoint, args.dataset_root)
    report = {
        "selected_checkpoint": selected,
        "checkpoint_candidates": candidates,
        "preprocessing_diagnostic_scope": "validation only; supplied checkpoint is not ResNet-18",
        "preprocessing_diagnostics": preprocessing,
        "training_performed": False,
        "test_split_accessed": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output.resolve()),
        "selected_checkpoint": selected,
        "preprocessing_diagnostics": preprocessing,
        "candidate_count": len(candidates),
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
