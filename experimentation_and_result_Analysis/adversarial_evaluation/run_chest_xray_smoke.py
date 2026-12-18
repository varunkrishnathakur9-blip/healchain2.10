"""Bounded real-image training and DGC overlap smoke for adversarial evaluation.

This uses the checked-in FL-client model/training/compression/quantization/score
functions. The JPEG adapter is experimental because the production loader reads
preprocessed .npy files. It trains one tiny sampled batch per synthetic miner;
it is not a convergence or full M1-M7 experiment.
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import io
import json
import os
import random
import sys
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("TF_NUM_INTRAOP_THREADS", "2")
os.environ.setdefault("TF_NUM_INTEROP_THREADS", "2")

import numpy as np
import tensorflow as tf
import torch


def l2_chunked(values: np.ndarray) -> float:
    total = 0.0
    chunk = 1_000_000
    for start in range(0, values.size, chunk):
        part = values[start : start + chunk].astype(np.float64, copy=False)
        total += float(np.dot(part, part))
    return total**0.5


def diff_l2_chunked(left: np.ndarray, right: np.ndarray) -> float:
    total = 0.0
    chunk = 1_000_000
    for start in range(0, left.size, chunk):
        delta = left[start : start + chunk].astype(np.float64)
        delta -= right[start : start + chunk].astype(np.float64)
        total += float(np.dot(delta, delta))
    return total**0.5


def image_batch(paths: list[Path], size: int) -> tuple[np.ndarray, np.ndarray, Counter]:
    images = []
    labels = []
    label_counts: Counter = Counter()
    for path in paths:
        encoded = tf.io.read_file(str(path))
        image = tf.image.decode_jpeg(encoded, channels=1)
        image = tf.image.grayscale_to_rgb(image)
        image = tf.image.resize(image, (size, size)).numpy().astype(np.float32)
        label = 0 if path.parent.name.upper() == "NORMAL" else 1
        images.append(image)
        labels.append([label])
        label_counts[path.parent.name.upper()] += 1
    return np.stack(images), np.asarray(labels, dtype=np.int64), label_counts


def selected_images(client_dir: Path, count: int, seed: int) -> list[Path]:
    candidates = sorted(p for p in client_dir.glob("*/*.jpeg") if p.parent.name.upper() in {"NORMAL", "PNEUMONIA"})
    if len(candidates) < count:
        raise ValueError(f"Client has fewer than requested {count} JPEG samples")
    return sorted(random.Random(seed).sample(candidates, count))


def evaluate_checkpoint(
    checkpoint: Path, images: np.ndarray, labels: np.ndarray, *, update_sum: np.ndarray | None,
    contributor_counts: np.ndarray | None, quantization_scale: int, participant_count: int,
) -> dict:
    from training.model import load_model_checkpoint

    model = load_model_checkpoint(str(checkpoint))
    offset = 0
    if update_sum is not None:
        for variable in model.model.trainable_variables:
            size = int(np.prod(variable.shape))
            update = update_sum[offset : offset + size].astype(np.float64)
            if contributor_counts is not None:
                eligible = contributor_counts[offset : offset + size] >= 2
                update[~eligible] = 0.0
            current = variable.numpy().reshape(-1).astype(np.float64)
            current -= update / (quantization_scale * participant_count)
            variable.assign(current.astype(np.float32).reshape(variable.shape))
            offset += size
        if offset != update_sum.size:
            raise AssertionError("Reconstruction parameter order/dimension differs from model")

    probabilities = []
    for start in range(0, len(images), 8):
        batch = tf.convert_to_tensor(images[start : start + 8], dtype=tf.float32)
        probabilities.extend(model.model(batch, training=False).numpy().reshape(-1).tolist())
    probabilities_np = np.asarray(probabilities, dtype=np.float64)
    y = labels.reshape(-1).astype(np.int64)
    predicted = (probabilities_np >= 0.5).astype(np.int64)
    tp = int(np.sum((predicted == 1) & (y == 1)))
    tn = int(np.sum((predicted == 0) & (y == 0)))
    fp = int(np.sum((predicted == 1) & (y == 0)))
    fn = int(np.sum((predicted == 0) & (y == 1)))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    specificity = tn / (tn + fp) if tn + fp else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    clipped = np.clip(probabilities_np, 1e-7, 1 - 1e-7)
    loss = float(-np.mean(y * np.log(clipped) + (1 - y) * np.log(1 - clipped)))
    result = {
        "sample_count": int(y.size),
        "accuracy": float(np.mean(predicted == y)),
        "balanced_accuracy": float((recall + specificity) / 2),
        "precision": float(precision),
        "recall": float(recall),
        "f1": float(f1),
        "binary_crossentropy": loss,
        "confusion_matrix_tn_fp_fn_tp": [[tn, fp], [fn, tp]],
    }
    del model
    tf.keras.backend.clear_session()
    gc.collect()
    return result


def run_partition(
    root: Path, name: str, client_count: int, samples: int, seed: int, checkpoint: Path,
    test_images: np.ndarray, test_labels: np.ndarray,
) -> dict:
    fl_src = Path(__file__).resolve().parents[2] / "fl_client" / "src"
    sys.path.insert(0, str(fl_src))
    from config.gradient_bounds import MAX_GRAD_MAGNITUDE, QUANTIZATION_SCALE
    from config.settings import DGC_THRESHOLD
    from model_compression.dgc import dgc_compress
    from scoring.norm import gradient_l2_norm
    from training.gradient import compute_gradient
    from training.model import load_model_checkpoint
    from training.trainer import local_train
    from utils.quantize_gradients import quantize_gradients, validate_quantized_range

    clients_root = root / name
    clients = [clients_root / f"client_{index:02d}" for index in range(1, client_count + 1)]
    if any(not p.is_dir() for p in clients):
        raise FileNotFoundError(f"Partition {name} does not contain {client_count} client directories")
    sparse_indices: list[np.ndarray] = []
    sparse_values: list[np.ndarray] = []
    client_rows = []
    dense_sum: np.ndarray | None = None
    sparse_sum: np.ndarray | None = None
    total_start = time.perf_counter()
    param_count = None
    input_shape = None

    for index, client_dir in enumerate(clients, start=1):
        tf.keras.utils.set_random_seed(seed + index)
        torch.manual_seed(seed + index)
        paths = selected_images(client_dir, samples, seed + index)
        x, y, class_counts = image_batch(paths, size=224)
        model = load_model_checkpoint(str(checkpoint))
        param_count = int(model.model.count_params())
        input_shape = [int(v) if v is not None else None for v in model.model.input_shape]
        if dense_sum is None:
            dense_sum = np.zeros(param_count, dtype=np.int64)
            sparse_sum = np.zeros(param_count, dtype=np.int64)
        train_start = time.perf_counter()
        with contextlib.redirect_stdout(io.StringIO()):
            model = local_train(model, [(x, y)], epochs=1)
        train_seconds = time.perf_counter() - train_start
        grad = compute_gradient(model).detach().cpu()
        if grad.numel() != param_count:
            raise AssertionError("FL pseudo-gradient parameter order/dimension differs from model parameter count")
        full_q, scale = quantize_gradients(grad, QUANTIZATION_SCALE)
        if not validate_quantized_range(full_q):
            raise AssertionError("Full update quantization failed production range validator")
        dense_sum += full_q.numpy()
        score = gradient_l2_norm(full_q, scale)
        compressed = dgc_compress(grad, DGC_THRESHOLD, MAX_GRAD_MAGNITUDE)
        quantized, compressed_scale = quantize_gradients(compressed, QUANTIZATION_SCALE)
        if compressed_scale != scale or not validate_quantized_range(quantized):
            raise AssertionError("Compressed update quantization failed production validation")
        nz = torch.nonzero(quantized != 0, as_tuple=False).reshape(-1).cpu().numpy().astype(np.int64)
        vals = quantized[torch.from_numpy(nz.copy())].cpu().numpy().astype(np.int64, copy=False)
        np.add.at(sparse_sum, nz, vals)
        sparse_indices.append(nz)
        sparse_values.append(vals)
        client_rows.append({
            "client_id": client_dir.name,
            "client_seed": seed + index,
            "training_examples": int(len(paths)),
            "sampled_class_counts": dict(sorted(class_counts.items())),
            "local_epochs": 1,
            "batch_size": int(len(paths)),
            "training_seconds": train_seconds,
            "quantization_scale": int(scale),
            "quantized_l2_score": score,
            "total_parameters": int(grad.numel()),
            "dgc_nonzero_quantized_coordinates": int(nz.size),
            "dgc_nonzero_fraction": float(nz.size / grad.numel()),
            "aggregation_weight": 1,
        })
        del model, grad, full_q, compressed, quantized, x, y
        tf.keras.backend.clear_session()
        gc.collect()

    assert dense_sum is not None and sparse_sum is not None
    concat_indices = np.concatenate(sparse_indices)
    contributor_counts = np.bincount(concat_indices, minlength=param_count)
    nonzero_union = int(np.count_nonzero(contributor_counts))
    singleton_count = int(np.count_nonzero(contributor_counts == 1))
    histogram = Counter(int(v) for v in contributor_counts[contributor_counts > 0])
    eligible_mask = contributor_counts >= 2
    eligible_norm_sq = 0.0
    suppressed_norm_sq = 0.0
    chunk = 1_000_000
    for start in range(0, param_count, chunk):
        end = min(start + chunk, param_count)
        vals = sparse_sum[start:end].astype(np.float64)
        mask = eligible_mask[start:end]
        eligible_vals = vals[mask]
        suppressed_vals = vals[~mask]
        eligible_norm_sq += float(np.dot(eligible_vals, eligible_vals))
        suppressed_norm_sq += float(np.dot(suppressed_vals, suppressed_vals))
    sparse_norm = l2_chunked(sparse_sum)
    full_norm = l2_chunked(dense_sum)
    compression_distortion = diff_l2_chunked(dense_sum, sparse_sum) / full_norm if full_norm else 0.0
    suppression_distortion = (suppressed_norm_sq**0.5) / sparse_norm if sparse_norm else 0.0
    baseline_metrics = evaluate_checkpoint(
        checkpoint, test_images, test_labels, update_sum=None, contributor_counts=None,
        quantization_scale=QUANTIZATION_SCALE, participant_count=client_count,
    )
    b0_metrics = evaluate_checkpoint(
        checkpoint, test_images, test_labels, update_sum=dense_sum, contributor_counts=None,
        quantization_scale=QUANTIZATION_SCALE, participant_count=client_count,
    )
    b1_metrics = evaluate_checkpoint(
        checkpoint, test_images, test_labels, update_sum=sparse_sum, contributor_counts=None,
        quantization_scale=QUANTIZATION_SCALE, participant_count=client_count,
    )
    b2_metrics = evaluate_checkpoint(
        checkpoint, test_images, test_labels, update_sum=sparse_sum,
        contributor_counts=contributor_counts, quantization_scale=QUANTIZATION_SCALE,
        participant_count=client_count,
    )
    pairwise = []
    for left in range(len(sparse_indices)):
        for right in range(left + 1, len(sparse_indices)):
            intersection = int(np.intersect1d(sparse_indices[left], sparse_indices[right], assume_unique=True).size)
            union = int(sparse_indices[left].size + sparse_indices[right].size - intersection)
            pairwise.append({
                "client_a": f"client_{left + 1:02d}",
                "client_b": f"client_{right + 1:02d}",
                "intersection": intersection,
                "union": union,
                "jaccard": float(intersection / union) if union else 0.0,
            })
    return {
        "partition": name,
        "seed": seed,
        "selected_client_count": client_count,
        "sampling_per_client": samples,
        "jpeg_adapter": "TensorFlow JPEG decode, grayscale-to-RGB, resize 224x224; no intensity normalization",
        "checkpoint": checkpoint.name,
        "model_input_shape": input_shape,
        "model_parameter_count": param_count,
        "dgc_retained_fraction_config": float(1.0 - DGC_THRESHOLD),
        "quantization_scale": int(QUANTIZATION_SCALE),
        "min_contributors_for_v2_key_release": 2,
        "client_results": client_rows,
        "coordinate_union": nonzero_union,
        "singleton_coordinate_count": singleton_count,
        "contributor_count_histogram": {str(k): int(histogram.get(k, 0)) for k in range(1, client_count + 1)},
        "suppression_ratio": float(singleton_count / nonzero_union) if nonzero_union else 0.0,
        "pairwise_jaccard": pairwise,
        "plaintext_sparse_l2_norm": sparse_norm,
        "eligible_sparse_l2_norm": eligible_norm_sq**0.5,
        "relative_suppression_distortion": suppression_distortion,
        "relative_compression_distortion_vs_uncompressed": compression_distortion,
        "held_out_test_metrics_smoke_subset": {
            "protocol": "fixed 32-image stratified subset of test split; 16 per class; descriptive only",
            "baseline_initial_checkpoint": baseline_metrics,
            "B0_uncompressed_plaintext_update": b0_metrics,
            "B1_DGC_plaintext_update": b1_metrics,
            "B2_DGC_with_threshold_two_suppression": b2_metrics,
        },
        "partition_training_coordinate_analysis_and_test_eval_seconds": time.perf_counter() - total_start,
        "cryptographic_recovery": "not_run_on_full_model_dimension; see protocol microtests",
        "global_learning_metrics": "plaintext B0/B1/B2 checkpoint reconstruction evaluated on the fixed 32-image test subset; no NIFE ciphertext aggregate",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-root", required=True, type=Path)
    parser.add_argument("--checkpoint", type=Path, default=Path("fl_client/models/task_iid_5c_clean_0_initial.h5"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples-per-client", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if not args.dataset_root.is_dir() or not args.checkpoint.is_file():
        raise FileNotFoundError("Dataset root or checkpoint is unavailable")
    tf.config.threading.set_intra_op_parallelism_threads(2)
    tf.config.threading.set_inter_op_parallelism_threads(2)
    plan = [
        ("train_iid_3_clients", 3), ("train_iid_5_clients", 5),
        ("train_non_iid_3_clients", 3), ("train_non_iid_5_clients", 5),
    ]
    test_files = []
    for category in ("NORMAL", "PNEUMONIA"):
        candidates = sorted((args.dataset_root / "test" / category).glob("*.jpeg"))
        if len(candidates) < 16:
            raise ValueError("Held-out test split has fewer than 16 images in a class")
        test_files.extend(random.Random(args.seed + 999 + len(test_files)).sample(candidates, 16))
    test_images, test_labels, test_class_counts = image_batch(test_files, size=224)
    results = [run_partition(
        args.dataset_root, name, count, args.samples_per_client, args.seed, args.checkpoint.resolve(),
        test_images, test_labels,
    ) for name, count in plan]
    payload = {
        "status": "EXECUTED_BOUNDED_REAL_IMAGE_TRAINING_SMOKE",
        "random_seed": args.seed,
        "dataset_root_label": "user_supplied_chest_xray_dataset",
        "training_samples_per_client": args.samples_per_client,
        "held_out_test_and_val_used_for_training": False,
        "held_out_evaluation_subset": {
            "split": "test",
            "sample_count": int(len(test_labels)),
            "class_counts": dict(sorted(test_class_counts.items())),
            "selection_seed": args.seed,
            "metrics_are_full_dataset": False,
        },
        "runs": results,
        "limitations": [
            "One two-image local epoch per client is a smoke test, not representative local training or convergence evidence.",
            "The experimental JPEG adapter does not match the production .npy local-data input contract exactly.",
            "B0/B1/B2 are independent plaintext reconstructions; NIFE encryption/recovery was not run over the full approximately 25.8 million-coordinate model.",
            "Accuracy, balanced accuracy, precision, recall, F1 and loss use only a fixed 32-image stratified test subset and are descriptive smoke metrics, not ChestXRay performance evidence.",
            "No backend persistence, M5, M6, or reward settlement was run by this script.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output.resolve()), "runs": len(results), "model_parameters": results[0]["model_parameter_count"], "suppression_ratios": {r["partition"]: r["suppression_ratio"] for r in results}}, indent=2))


if __name__ == "__main__":
    main()
