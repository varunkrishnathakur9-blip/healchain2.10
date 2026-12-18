"""Cross-process numerical audit of the production FL model update path.

The harness keeps FL-client and aggregator imports in separate interpreters.
Synthetic training examples are used only for deterministic reconstruction
tests; this is not a ChestXRay learning result.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
FL_WORKER = Path(__file__).with_name("fl_worker.py")
AGGREGATOR_WORKER = Path(__file__).with_name("aggregator_worker.py")


def _worker(
    script: Path,
    args: list[str],
    *,
    cwd: Path,
    source_path: Path,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(source_path), str(ROOT)])
    env["TF_NUM_INTRAOP_THREADS"] = "1"
    env["TF_NUM_INTEROP_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    # oneDNN training kernels crash natively in this Windows TensorFlow runtime
    # for one deterministic fixture; the reference CPU kernels complete cleanly.
    env["TF_ENABLE_ONEDNN_OPTS"] = "0"
    completed = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Worker failed ({completed.returncode}): {script.name} {' '.join(args)}\n"
            f"stdout:\n{completed.stdout[-5000:]}\nstderr:\n{completed.stderr[-5000:]}"
        )
    for line in reversed(completed.stdout.splitlines()):
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    raise RuntimeError(f"Worker did not emit JSON: {script.name}\n{completed.stdout[-2000:]}")


def _weighted_mean(vectors: list[list[float]], weights: list[int]) -> np.ndarray:
    values = np.asarray(vectors, dtype=np.float64)
    coeffs = np.asarray(weights, dtype=np.float64)
    return np.sum(values * coeffs[:, None], axis=0) / float(np.sum(coeffs))


def _read_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _make_round_fixture(checkpoint: Path, round_number: int) -> dict[str, Any]:
    miner_results = []
    for miner_index in range(2):
        result = _worker(
            FL_WORKER,
            [
                "make-miner",
                "--checkpoint", str(checkpoint),
                "--round-number", str(round_number),
                "--miner-index", str(miner_index),
            ],
            cwd=ROOT,
            source_path=ROOT / "fl_client" / "src",
        )
        miner_results.append(result)

    first = miner_results[0]
    for other in miner_results[1:]:
        if other["layout"]["sha256"] != first["layout"]["sha256"]:
            raise AssertionError("Synthetic miners loaded different model parameter layouts")
        if other["base_trainable_weights"] != first["base_trainable_weights"]:
            raise AssertionError("Synthetic miners did not start from identical global trainable weights")
        if other["base_non_trainable_state"] != first["base_non_trainable_state"]:
            raise AssertionError("Synthetic miners did not start from identical global non-trainable state")
    return {
        **first,
        "round": round_number,
        "miners": [result["miner"] for result in miner_results],
    }


def _apply_round(
    *,
    round_number: int,
    checkpoint: Path,
    fixture: dict[str, Any],
    temp_root: Path,
) -> tuple[dict[str, Any], Path]:
    miners = fixture["miners"]
    weights = [int(item["weight"]) for item in miners]
    trained_vectors = [item["trained_weights"] for item in miners]
    gradients = [item["pseudo_gradient"] for item in miners]
    base = np.asarray(fixture["base_trainable_weights"], dtype=np.float64)

    # Independent direct-weight oracle, held in this harness process only.
    direct_oracle = _weighted_mean(trained_vectors, weights)
    aggregate_delta = _weighted_mean(gradients, weights)
    delta_path_result = base - aggregate_delta
    oracle_error = delta_path_result - direct_oracle

    input_path = temp_root / f"aggregator_round_{round_number}_input.json"
    input_path.write_text(
        json.dumps({
            "round": round_number,
            "base_checkpoint": str(checkpoint.resolve()),
            "layout_sha256": fixture["layout"]["sha256"],
            "aggregate_update": aggregate_delta.tolist(),
        }, separators=(",", ":")),
        encoding="utf-8",
    )
    output_dir = temp_root / f"aggregator_round_{round_number}_artifacts"
    agg = _worker(
        AGGREGATOR_WORKER,
        ["apply", "--checkpoint", str(checkpoint), "--input", str(input_path), "--output-dir", str(output_dir)],
        cwd=ROOT / "aggregator",
        source_path=ROOT / "aggregator" / "src",
    )
    actual = np.asarray(agg["weights"], dtype=np.float64)
    error = actual - direct_oracle
    state_match = agg["non_trainable_state"] == fixture["base_non_trainable_state"]
    result = {
        "round": round_number,
        "miners": [
            {
                "name": miner["name"],
                "aggregation_weight": miner["weight"],
                "training_samples": miner["training_samples"],
                "synthetic_class_counts": miner["class_counts"],
                "pseudo_gradient_l2": miner["gradient_l2"],
                "pseudo_gradient_max_abs": miner["gradient_max_abs"],
                "pseudo_gradient_finite": miner["gradient_finite"],
                "production_extraction_max_abs_error": miner["extraction_max_abs_error"],
                "local_batchnorm_state_changed": miner["local_state_changed"],
            }
            for miner in miners
        ],
        "dimension": int(len(base)),
        "layout_sha256": fixture["layout"]["sha256"],
        "weighted_trainable_direct_oracle_max_abs_error": float(np.max(np.abs(error))),
        "weighted_trainable_direct_oracle_relative_l2_error": float(
            np.linalg.norm(error) / max(np.linalg.norm(direct_oracle), 1e-30)
        ),
        "delta_equation_identity_max_abs_error": float(np.max(np.abs(oracle_error))),
        "non_trainable_global_state_preserved": state_match,
        "artifact_hash": agg["artifact_hash"],
    }
    if not state_match:
        raise AssertionError("Aggregator artifact changed non-trainable global checkpoint state")
    if len(actual) != len(direct_oracle):
        raise AssertionError("Aggregator output dimension differs from direct oracle")
    if result["weighted_trainable_direct_oracle_max_abs_error"] > 1e-6:
        raise AssertionError("Aggregator output differs from the direct-weight FedAvg oracle")
    if any(not miner["gradient_finite"] for miner in miners):
        raise AssertionError("Production pseudo-gradient extraction produced non-finite values")
    if any(miner["extraction_max_abs_error"] > 1e-7 for miner in miners):
        raise AssertionError("Production pseudo-gradient differs from initial minus trained weights")
    return result, Path(agg["artifact_path"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.checkpoint.is_file():
        raise FileNotFoundError(args.checkpoint)

    fl_inspection = _worker(
        FL_WORKER,
        ["inspect", "--checkpoint", str(args.checkpoint.resolve())],
        cwd=ROOT,
        source_path=ROOT / "fl_client" / "src",
    )
    aggregator_inspection = _worker(
        AGGREGATOR_WORKER,
        ["inspect", "--checkpoint", str(args.checkpoint.resolve())],
        cwd=ROOT / "aggregator",
        source_path=ROOT / "aggregator" / "src",
    )
    if fl_inspection["layout_sha256"] != aggregator_inspection["layout_sha256"]:
        raise AssertionError("FL-client and aggregator parameter layouts differ for the selected checkpoint")
    if fl_inspection["trainable_parameters"] != aggregator_inspection["trainable_parameters"]:
        raise AssertionError("FL-client and aggregator trainable dimensions differ")

    with tempfile.TemporaryDirectory(prefix="healchain_fl_reconstruction_") as temporary:
        temp_root = Path(temporary)
        base_checkpoint = temp_root / "tiny_residual_bn_base.h5"
        base_info = _worker(
            FL_WORKER,
            ["create-base", "--checkpoint", str(base_checkpoint)],
            cwd=ROOT,
            source_path=ROOT / "fl_client" / "src",
        )

        round1_fixture = _make_round_fixture(base_checkpoint, 1)
        round1, round1_artifact = _apply_round(
            round_number=1,
            checkpoint=base_checkpoint,
            fixture=round1_fixture,
            temp_root=temp_root,
        )

        round1_global = temp_root / "round1_global.h5"
        round1_restore = _worker(
            FL_WORKER,
            [
                "restore",
                "--checkpoint", str(base_checkpoint),
                "--artifact", str(round1_artifact),
                "--output-checkpoint", str(round1_global),
            ],
            cwd=ROOT,
            source_path=ROOT / "fl_client" / "src",
        )
        if not round1_restore["artifact_weights_match"]:
            raise AssertionError("FL-client did not load the aggregator round-1 artifact weights")
        if round1_restore["reload_max_abs_weight_error"] != 0.0 or round1_restore["prediction_max_abs_error"] != 0.0:
            raise AssertionError("H5 checkpoint round trip changed weights or predictions")
        if not round1_restore["non_trainable_state_round_trip_exact"]:
            raise AssertionError("H5 checkpoint round trip changed non-trainable state")

        round2_fixture = _make_round_fixture(round1_global, 2)
        round2, round2_artifact = _apply_round(
            round_number=2,
            checkpoint=round1_global,
            fixture=round2_fixture,
            temp_root=temp_root,
        )
        round2_global = temp_root / "round2_global.h5"
        round2_restore = _worker(
            FL_WORKER,
            [
                "restore",
                "--checkpoint", str(round1_global),
                "--artifact", str(round2_artifact),
                "--output-checkpoint", str(round2_global),
            ],
            cwd=ROOT,
            source_path=ROOT / "fl_client" / "src",
        )
        if not round2_restore["artifact_weights_match"]:
            raise AssertionError("FL-client did not load the aggregator round-2 artifact weights")
        if round2_restore["reload_max_abs_weight_error"] != 0.0 or round2_restore["prediction_max_abs_error"] != 0.0:
            raise AssertionError("Round-2 H5 checkpoint round trip changed weights or predictions")
        if not round2_restore["non_trainable_state_round_trip_exact"]:
            raise AssertionError("Round-2 H5 checkpoint round trip changed non-trainable state")

        # Verify the actual zero-update and one-miner production update cases.
        zero_input = temp_root / "zero_update_input.json"
        zero_input.write_text(json.dumps({
            "round": 0,
            "base_checkpoint": str(base_checkpoint.resolve()),
            "layout_sha256": base_info["layout_sha256"],
            "aggregate_update": [0.0] * base_info["trainable_parameters"],
        }, separators=(",", ":")), encoding="utf-8")
        zero_result = _worker(
            AGGREGATOR_WORKER,
            ["apply", "--checkpoint", str(base_checkpoint), "--input", str(zero_input), "--output-dir", str(temp_root / "zero")],
            cwd=ROOT / "aggregator",
            source_path=ROOT / "aggregator" / "src",
        )
        zero_error = float(np.max(np.abs(np.asarray(zero_result["weights"]) - np.asarray(round1_fixture["base_trainable_weights"]))))
        if zero_error != 0.0:
            raise AssertionError("Zero update changed the global trainable parameters")

        single = round1_fixture["miners"][0]
        single_input = temp_root / "single_miner_input.json"
        single_input.write_text(json.dumps({
            "round": 1,
            "base_checkpoint": str(base_checkpoint.resolve()),
            "layout_sha256": base_info["layout_sha256"],
            "aggregate_update": single["pseudo_gradient"],
        }, separators=(",", ":")), encoding="utf-8")
        single_result = _worker(
            AGGREGATOR_WORKER,
            ["apply", "--checkpoint", str(base_checkpoint), "--input", str(single_input), "--output-dir", str(temp_root / "single")],
            cwd=ROOT / "aggregator",
            source_path=ROOT / "aggregator" / "src",
        )
        single_error = float(np.max(np.abs(np.asarray(single_result["weights"]) - np.asarray(single["trained_weights"]))))
        if single_error > 1e-7:
            raise AssertionError("One-miner delta reconstruction differs from its trained weights")

        bad_artifact = _read_json(str(round1_artifact))
        bad_artifact["parameter_layout"]["variables"] = list(reversed(bad_artifact["parameter_layout"]["variables"]))
        bad_artifact_path = temp_root / "bad_layout.json"
        bad_artifact_path.write_text(json.dumps(bad_artifact), encoding="utf-8")
        rejected_layout = _worker(
            FL_WORKER,
            ["reject-layout", "--checkpoint", str(base_checkpoint), "--artifact", str(bad_artifact_path)],
            cwd=ROOT,
            source_path=ROOT / "fl_client" / "src",
        )
        if not rejected_layout["rejected"]:
            raise AssertionError("Mismatched parameter layout was not rejected")

        missing_layout_artifact = _read_json(str(round1_artifact))
        missing_layout_artifact.pop("parameter_layout", None)
        missing_layout_path = temp_root / "missing_layout.json"
        missing_layout_path.write_text(json.dumps(missing_layout_artifact), encoding="utf-8")
        rejected_missing_layout_fl = _worker(
            FL_WORKER,
            ["reject-missing-layout", "--checkpoint", str(base_checkpoint), "--artifact", str(missing_layout_path)],
            cwd=ROOT,
            source_path=ROOT / "fl_client" / "src",
        )
        rejected_missing_layout_aggregator = _worker(
            AGGREGATOR_WORKER,
            ["reject-json-without-layout", "--checkpoint", str(base_checkpoint), "--input", str(missing_layout_path)],
            cwd=ROOT / "aggregator",
            source_path=ROOT / "aggregator" / "src",
        )
        if not rejected_missing_layout_fl["rejected"] or not rejected_missing_layout_aggregator["rejected"]:
            raise AssertionError("FL-client or aggregator accepted a model artifact with no layout")

        result = {
            "evidence_type": "isolated production-function numerical test using synthetic inputs",
            "selected_checkpoint": str(args.checkpoint.resolve()),
            "selected_checkpoint_architecture": fl_inspection["keras_class"],
            "selected_checkpoint_layout_sha256": fl_inspection["layout_sha256"],
            "fl_module_path": fl_inspection["model_module"],
            "aggregator_module_path": aggregator_inspection["loader_module"],
            "cross_process_layout_match": True,
            "selected_checkpoint_trainable_parameters": fl_inspection["trainable_parameters"],
            "synthetic_model": {
                "architecture": "tiny residual CNN with BatchNormalization and projection shortcut; not ResNet-18",
                "layout_sha256": base_info["layout_sha256"],
                "trainable_parameters": base_info["trainable_parameters"],
                "round1": round1,
                "round2": round2,
                "round1_checkpoint_round_trip": round1_restore,
                "round2_checkpoint_round_trip": round2_restore,
                "zero_update_max_abs_error": zero_error,
                "single_miner_max_abs_error": single_error,
                "mismatched_layout_rejected": rejected_layout["rejected"],
                "missing_layout_rejected_fl_client": rejected_missing_layout_fl["rejected"],
                "missing_layout_rejected_aggregator": rejected_missing_layout_aggregator["rejected"],
            },
            "plaintext_fedavg_status": "numerically verified for the synthetic two-round fixture only",
            "chestxray_training_performed": False,
        }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output.resolve()),
        "cross_process_layout_match": result["cross_process_layout_match"],
        "round1_max_abs_error": round1["weighted_trainable_direct_oracle_max_abs_error"],
        "round2_max_abs_error": round2["weighted_trainable_direct_oracle_max_abs_error"],
        "checkpoint_roundtrip_error": round1_restore["reload_max_abs_weight_error"],
        "zero_update_max_abs_error": zero_error,
        "single_miner_max_abs_error": single_error,
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
