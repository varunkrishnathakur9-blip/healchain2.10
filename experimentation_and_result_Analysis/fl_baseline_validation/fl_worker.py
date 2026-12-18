"""Isolated FL-client worker for the plaintext model-reconstruction audit."""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_NUM_INTRAOP_THREADS", "1")
os.environ.setdefault("TF_NUM_INTEROP_THREADS", "1")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FL_SOURCE = REPOSITORY_ROOT / "fl_client" / "src"
for candidate in (str(FL_SOURCE), str(REPOSITORY_ROOT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

import numpy as np
import tensorflow as tf

from healchain_learning.model_layout import serialize_non_trainable_state
from model.loader import _apply_model_artifact
from training.gradient import compute_gradient
from training.model import KerasModelWrapper, load_model_checkpoint
from training.trainer import local_train


def _build_small_residual_bn_model():
    """Tiny deterministic residual model used only for serialization tests."""
    inputs = tf.keras.Input(shape=(8, 8, 1), name="input")
    x = tf.keras.layers.Conv2D(2, 3, padding="same", use_bias=False, name="stem_conv")(inputs)
    x = tf.keras.layers.BatchNormalization(name="stem_bn")(x)
    x = tf.keras.layers.ReLU(name="stem_relu")(x)

    residual = tf.keras.layers.Conv2D(
        4, 3, strides=2, padding="same", use_bias=False, name="block_conv1"
    )(x)
    residual = tf.keras.layers.BatchNormalization(name="block_bn1")(residual)
    residual = tf.keras.layers.ReLU(name="block_relu1")(residual)
    residual = tf.keras.layers.Conv2D(
        4, 3, padding="same", use_bias=False, name="block_conv2"
    )(residual)
    residual = tf.keras.layers.BatchNormalization(name="block_bn2")(residual)

    shortcut = tf.keras.layers.Conv2D(
        4, 1, strides=2, padding="same", use_bias=False, name="projection_conv"
    )(x)
    shortcut = tf.keras.layers.BatchNormalization(name="projection_bn")(shortcut)
    x = tf.keras.layers.Add(name="residual_add")([residual, shortcut])
    x = tf.keras.layers.ReLU(name="block_relu2")(x)
    x = tf.keras.layers.GlobalAveragePooling2D(name="global_pool")(x)
    outputs = tf.keras.layers.Dense(1, activation="sigmoid", name="classifier")(x)
    return tf.keras.Model(inputs, outputs, name="tiny_residual_bn_fixture")


def _read_artifact(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _inspect_checkpoint(args) -> dict:
    from training import model as production_model

    wrapped = load_model_checkpoint(args.checkpoint)
    model = wrapped.model
    return {
        "model_module": str(Path(production_model.__file__).resolve()),
        "keras_class": model.__class__.__name__,
        "input_shape": model.input_shape,
        "output_shape": model.output_shape,
        "layers": [
            {"name": layer.name, "class": layer.__class__.__name__}
            for layer in model.layers
        ],
        "layout_sha256": wrapped.parameter_layout["sha256"],
        "trainable_parameters": wrapped.parameter_layout["num_parameters"],
        "serialized_weight_count": len(model.weights),
        "trainable_weight_count": len(model.trainable_variables),
    }


def _create_base(args) -> dict:
    tf.keras.utils.set_random_seed(42)
    model = _build_small_residual_bn_model()
    _ = model(np.zeros((1, 8, 8, 1), dtype=np.float32), training=False)
    Path(args.checkpoint).parent.mkdir(parents=True, exist_ok=True)
    model.save(args.checkpoint, include_optimizer=False)
    wrapped = load_model_checkpoint(args.checkpoint)
    return {
        "checkpoint": str(Path(args.checkpoint).resolve()),
        "layout_sha256": wrapped.parameter_layout["sha256"],
        "trainable_parameters": wrapped.parameter_layout["num_parameters"],
        "trainable_variables": len(wrapped.model.trainable_variables),
        "non_trainable_state": serialize_non_trainable_state(wrapped.model),
        "layer_classes": [layer.__class__.__name__ for layer in wrapped.model.layers],
    }


def _make_miner(args) -> dict:
    """Train one synthetic miner in one process, matching runtime isolation."""
    miner_index = args.miner_index
    if miner_index not in (0, 1):
        raise ValueError("Synthetic miner index must be 0 or 1")
    local = load_model_checkpoint(args.checkpoint)
    if args.artifact:
        _apply_model_artifact(local, _read_artifact(args.artifact))

    layout = local.parameter_layout
    base_trainable = local.get_weights_custom()
    base_state = serialize_non_trainable_state(local.model)
    reference = np.linspace(0.0, 1.0, 8 * 8, dtype=np.float32).reshape(1, 8, 8, 1)
    base_prediction = local.model(reference, training=False).numpy().reshape(-1).tolist()
    start = np.asarray(base_trainable, dtype=np.float64)

    sample_offset = 11 * miner_index
    rng = np.random.default_rng(1000 + 97 * args.round_number + sample_offset)
    images = rng.uniform(0.0, 1.0, size=(6, 8, 8, 1)).astype(np.float32)
    labels = np.asarray([0, 1, 1, 0, 1, 0], dtype=np.int64)
    labels = np.roll(labels, miner_index)
    dataset = tf.data.Dataset.from_tensor_slices((images, labels)).batch(2)

    print(f"[harness] miner {miner_index + 1}: before production local_train", flush=True)
    local = local_train(local, dataset, epochs=1)
    print(f"[harness] miner {miner_index + 1}: after production local_train", flush=True)
    extracted = compute_gradient(local).detach().cpu().numpy().astype(np.float64).reshape(-1)
    print(f"[harness] miner {miner_index + 1}: after production compute_gradient", flush=True)
    trained = np.asarray(local.get_weights_custom(), dtype=np.float64)
    expected_delta = start - trained
    extraction_error = float(np.max(np.abs(extracted - expected_delta))) if len(extracted) else 0.0
    local_state = serialize_non_trainable_state(local.model)
    result = {
        "round": int(args.round_number),
        "checkpoint": str(Path(args.checkpoint).resolve()),
        "layout": layout,
        "base_trainable_weights": base_trainable,
        "base_non_trainable_state": base_state,
        "base_prediction": base_prediction,
        "miner": {
            "name": f"miner-{miner_index + 1}",
            "weight": [1, 3][miner_index],
            "trained_weights": trained.tolist(),
            "pseudo_gradient": extracted.tolist(),
            "gradient_l2": float(np.linalg.norm(extracted)),
            "gradient_max_abs": float(np.max(np.abs(extracted))) if len(extracted) else 0.0,
            "gradient_finite": bool(np.isfinite(extracted).all()),
            "extraction_max_abs_error": extraction_error,
            "local_non_trainable_state": local_state,
            "local_state_changed": local_state != base_state,
            "training_samples": int(len(labels)),
            "class_counts": {"0": int((labels == 0).sum()), "1": int((labels == 1).sum())},
        },
    }
    # One training run per process avoids sharing tf.data thread pools between
    # participants, matching the separate miner-process execution model.
    del local, dataset
    gc.collect()
    return result


def _restore_artifact(args) -> dict:
    wrapped = load_model_checkpoint(args.checkpoint)
    base_state = serialize_non_trainable_state(wrapped.model)
    artifact = _read_artifact(args.artifact)
    expected_weights = np.asarray(artifact["weights"], dtype=np.float64)
    reference = np.linspace(0.0, 1.0, 8 * 8, dtype=np.float32).reshape(1, 8, 8, 1)
    _apply_model_artifact(wrapped, artifact)
    before_save = np.asarray(wrapped.get_weights_custom(), dtype=np.float64)
    restored_state = serialize_non_trainable_state(wrapped.model)
    prediction_before = wrapped.model(reference, training=False).numpy()

    out_checkpoint = Path(args.output_checkpoint)
    out_checkpoint.parent.mkdir(parents=True, exist_ok=True)
    wrapped.model.save(out_checkpoint, include_optimizer=False)
    reloaded = load_model_checkpoint(out_checkpoint)
    after_reload = np.asarray(reloaded.get_weights_custom(), dtype=np.float64)
    prediction_after = reloaded.model(reference, training=False).numpy()
    reloaded_state = serialize_non_trainable_state(reloaded.model)
    return {
        "checkpoint": str(out_checkpoint.resolve()),
        "layout_sha256": reloaded.parameter_layout["sha256"],
        "artifact_weights_match": bool(np.array_equal(before_save, expected_weights)),
        "reload_max_abs_weight_error": float(np.max(np.abs(after_reload - before_save))) if len(before_save) else 0.0,
        "prediction_max_abs_error": float(np.max(np.abs(prediction_after - prediction_before))),
        "non_trainable_state_preserved_from_base": restored_state == base_state,
        "non_trainable_state_round_trip_exact": reloaded_state == restored_state,
        "trainable_parameters": int(len(after_reload)),
    }


def _reject_bad_layout(args) -> dict:
    wrapped = load_model_checkpoint(args.checkpoint)
    artifact = _read_artifact(args.artifact)
    from healchain_learning.model_layout import _layout_from_specs

    original = artifact["parameter_layout"]
    entries = [dict(entry) for entry in original["variables"]]
    if not entries:
        raise AssertionError("Artifact parameter layout unexpectedly has no variables")
    entries[0]["name"] = entries[0]["name"] + ".tampered"
    artifact["parameter_layout"] = _layout_from_specs(
        (
            entry["name"],
            tuple(entry["shape"]),
            entry["dtype"],
            entry["trainable"],
        )
        for entry in entries
    )
    try:
        _apply_model_artifact(wrapped, artifact)
    except ValueError as exc:
        return {
            "rejected": True,
            "error": str(exc),
            "original_layout_sha256": original["sha256"],
            "tampered_layout_sha256": artifact["parameter_layout"]["sha256"],
        }
    raise AssertionError("Mismatched model parameter layout was accepted")


def _reject_missing_layout(args) -> dict:
    wrapped = load_model_checkpoint(args.checkpoint)
    artifact = _read_artifact(args.artifact)
    artifact.pop("parameter_layout", None)
    try:
        _apply_model_artifact(wrapped, artifact)
    except ValueError as exc:
        return {"rejected": True, "error": str(exc)}
    raise AssertionError("Model artifact with no parameter layout was accepted")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("inspect", "create-base", "make-miner", "restore", "reject-layout", "reject-missing-layout"))
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--artifact")
    parser.add_argument("--output-checkpoint")
    parser.add_argument("--round-number", type=int, default=1)
    parser.add_argument("--miner-index", type=int, default=0)
    args = parser.parse_args()

    if args.mode == "inspect":
        result = _inspect_checkpoint(args)
    elif args.mode == "create-base":
        result = _create_base(args)
    elif args.mode == "make-miner":
        result = _make_miner(args)
    elif args.mode == "restore":
        if not args.artifact or not args.output_checkpoint:
            parser.error("restore requires --artifact and --output-checkpoint")
        result = _restore_artifact(args)
    elif args.mode == "reject-layout":
        if not args.artifact:
            parser.error("reject-layout requires --artifact")
        result = _reject_bad_layout(args)
    else:
        if not args.artifact:
            parser.error("reject-missing-layout requires --artifact")
        result = _reject_missing_layout(args)
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
