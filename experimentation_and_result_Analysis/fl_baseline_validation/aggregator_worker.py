"""Isolated aggregator worker for production model-loader/update/artifact calls."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
AGGREGATOR_SOURCE = REPOSITORY_ROOT / "aggregator" / "src"
if str(AGGREGATOR_SOURCE) not in sys.path:
    sys.path.insert(0, str(AGGREGATOR_SOURCE))
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.append(str(REPOSITORY_ROOT))


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _inspect(args) -> dict:
    from model import loader as production_loader
    from model.loader import _load_h5_vector_model

    model = _load_h5_vector_model(Path(args.checkpoint), None)
    return {
        "loader_module": str(Path(production_loader.__file__).resolve()),
        "layout_sha256": model.parameter_layout["sha256"],
        "trainable_parameters": model.parameter_layout["num_parameters"],
        "non_trainable_variables": [item["name"] for item in model.non_trainable_state],
    }


def _apply(args) -> dict:
    input_data = _read_json(args.input)
    os.environ["MODEL_ARTIFACT_DIR"] = args.output_dir
    os.environ["MODEL_ARTIFACT_USE_IPFS"] = "0"

    from model.apply_update import apply_model_update
    from model.artifact import publish_model_artifact
    from model.loader import load_base_model_from_link
    from model import loader as production_loader

    base_model = load_base_model_from_link(
        task_id=f"fl_baseline_r{input_data['round']}",
        model_link=input_data["base_checkpoint"],
    )
    expected_layout = input_data.get("layout_sha256")
    if expected_layout and base_model.parameter_layout["sha256"] != expected_layout:
        raise ValueError("Aggregator H5 layout differs from the FL update layout")
    update = input_data["aggregate_update"]
    if len(update) != len(base_model.get_weights()):
        raise ValueError("Aggregate update dimension does not match trainable model parameters")

    updated = apply_model_update(
        base_model=base_model,
        aggregate_update=update,
        learning_rate=1.0,
    )
    link, artifact_hash = publish_model_artifact(
        updated,
        task_id=f"fl_baseline_r{input_data['round']}",
        round_no=int(input_data["round"]),
    )
    artifact_path = Path(link)
    artifact = _read_json(str(artifact_path))
    return {
        "artifact_path": str(artifact_path.resolve()),
        "artifact_hash": artifact_hash,
        "num_parameters": artifact["num_parameters"],
        "layout_sha256": artifact["parameter_layout"]["sha256"],
        "weights": artifact["weights"],
        "non_trainable_state": artifact["non_trainable_state"],
        "model_module": str(Path(production_loader.__file__).resolve()),
        "update_length": len(update),
    }


def _reject_json_without_layout(args) -> dict:
    from model.loader import _load_json_vector_model

    try:
        _load_json_vector_model(Path(args.input), None)
    except ValueError as exc:
        return {"rejected": True, "error": str(exc)}
    raise AssertionError("Aggregator accepted a JSON model artifact with no parameter layout")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("inspect", "apply", "reject-json-without-layout"))
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--input")
    parser.add_argument("--output-dir")
    args = parser.parse_args()
    if args.mode == "inspect":
        result = _inspect(args)
    elif args.mode == "reject-json-without-layout":
        if not args.input:
            parser.error("reject-json-without-layout requires --input")
        result = _reject_json_without_layout(args)
    else:
        if not args.input or not args.output_dir:
            parser.error("apply requires --input and --output-dir")
        result = _apply(args)
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
