"""Canonical trainable-parameter layout for Keras H5 model artifacts.

The FL update vector contains trainable variables only. Non-trainable model
state, including Batch Normalization moving statistics, is carried separately
with a model artifact and is never included in the update vector.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


LAYOUT_SCHEMA = "healchain.keras-trainable-layout.v1"


def _canonical_name(value: Any) -> str:
    name = getattr(value, "path", None) or getattr(value, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError("Model variable has no stable name")
    return name.removesuffix(":0")


def _layout_from_specs(specs: Iterable[tuple[str, tuple[int, ...], str, bool]]) -> dict[str, Any]:
    entries = []
    offset = 0
    seen_names: set[str] = set()
    for name, shape, dtype, trainable in specs:
        canonical = name.removesuffix(":0")
        if canonical in seen_names:
            raise ValueError(f"Duplicate model variable name in parameter layout: {canonical}")
        seen_names.add(canonical)
        size = 1
        for dimension in shape:
            size *= int(dimension)
        start = offset if trainable else None
        end = offset + size if trainable else None
        if trainable:
            offset = int(end)
        entries.append({
            "name": canonical,
            "shape": [int(dimension) for dimension in shape],
            "dtype": str(dtype),
            "num_elements": size,
            "start": start,
            "end": end,
            "trainable": bool(trainable),
        })

    body = {"schema": LAYOUT_SCHEMA, "variables": entries, "num_parameters": offset}
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    return {**body, "sha256": digest}


def build_model_parameter_layout(model: Any) -> dict[str, Any]:
    """Describe Keras model weights in stable model order.

    Offsets index the flattened trainable-only update vector. Non-trainable
    variables have null offsets and remain in the layout digest so a model
    with a different state structure cannot be mistaken for a compatible one.
    """
    all_weights = list(getattr(model, "weights", ()))
    trainable_variables = list(getattr(model, "trainable_variables", ()))
    trainable_ids = {id(variable) for variable in trainable_variables}
    ordered_trainable = [weight for weight in all_weights if id(weight) in trainable_ids]
    if len(ordered_trainable) != len(trainable_variables):
        raise ValueError("Keras trainable-variable order cannot be mapped to model.weights")

    specs = []
    for variable in all_weights:
        name = _canonical_name(variable)
        shape = tuple(int(dimension) for dimension in variable.shape)
        dtype = getattr(variable.dtype, "name", str(variable.dtype))
        specs.append((name, shape, dtype, id(variable) in trainable_ids))

    layout = _layout_from_specs(specs)
    trainable_specs = [
        (name, shape, dtype)
        for name, shape, dtype, is_trainable in specs
        if is_trainable
    ]
    actual_order = [(_canonical_name(variable), tuple(int(d) for d in variable.shape)) for variable in trainable_variables]
    expected_order = [(name, shape) for name, shape, _dtype in trainable_specs]
    if actual_order != expected_order:
        raise ValueError("Keras trainable-variable order differs from model weight order")
    return layout


def validate_parameter_layout(layout: Any) -> dict[str, Any]:
    """Validate a serialized layout and return a canonical copy."""
    if not isinstance(layout, dict) or layout.get("schema") != LAYOUT_SCHEMA:
        raise ValueError("Unsupported or missing model parameter layout")
    variables = layout.get("variables")
    if not isinstance(variables, list):
        raise ValueError("Model parameter layout variables must be a list")
    specs = []
    for entry in variables:
        if not isinstance(entry, dict):
            raise ValueError("Malformed model parameter layout entry")
        name = entry.get("name")
        shape = entry.get("shape")
        dtype = entry.get("dtype")
        trainable = entry.get("trainable")
        if not isinstance(name, str) or not isinstance(shape, list) or not isinstance(dtype, str) or not isinstance(trainable, bool):
            raise ValueError("Malformed model parameter layout entry fields")
        specs.append((name, tuple(int(d) for d in shape), dtype, trainable))
    canonical = _layout_from_specs(specs)
    if layout.get("sha256") != canonical["sha256"]:
        raise ValueError("Model parameter layout digest does not match its contents")
    if layout.get("num_parameters") != canonical["num_parameters"]:
        raise ValueError("Model parameter layout parameter count is inconsistent")
    if layout.get("variables") != canonical["variables"]:
        raise ValueError("Model parameter layout offsets or variable metadata are inconsistent")
    return canonical


def flatten_trainable_variables(variables: Iterable[Any]) -> list[float]:
    """Flatten an explicitly ordered iterable of Keras variables."""
    result: list[float] = []
    for variable in variables:
        values = variable.numpy().reshape(-1)
        result.extend(float(value) for value in values)
    return result


def serialize_non_trainable_state(model: Any) -> list[dict[str, Any]]:
    """Return named non-trainable Keras weights in checkpoint form."""
    trainable_ids = {id(variable) for variable in model.trainable_variables}
    result = []
    for variable in model.weights:
        if id(variable) in trainable_ids:
            continue
        array = variable.numpy()
        result.append({
            "name": _canonical_name(variable),
            "shape": [int(dimension) for dimension in array.shape],
            "dtype": getattr(variable.dtype, "name", str(variable.dtype)),
            "values": array.tolist(),
        })
    return result


def read_h5_trainable_parameters(path: str | Path) -> tuple[list[float], dict[str, Any], list[dict[str, Any]]]:
    """Read trainable H5 weights and retain non-trainable checkpoint state.

    The parser uses the H5 layer and weight order. For BatchNormalization,
    moving_mean and moving_variance are non-trainable state. Unknown H5 layouts
    fail closed instead of guessing a parameter order.
    """
    import h5py
    import numpy as np

    trainable_values: list[float] = []
    non_trainable_state: list[dict[str, Any]] = []
    specs: list[tuple[str, tuple[int, ...], str, bool]] = []
    with h5py.File(path, "r") as handle:
        root = handle["model_weights"] if "model_weights" in handle else handle
        layer_names = root.attrs.get("layer_names")
        raw_model_config = handle.attrs.get("model_config")
        if layer_names is None or raw_model_config is None:
            raise ValueError("H5 checkpoint lacks ordered Keras model metadata")
        if isinstance(raw_model_config, bytes):
            raw_model_config = raw_model_config.decode("utf-8")
        model_config = json.loads(raw_model_config)
        config = model_config.get("config", {})
        layer_configs = config.get("layers", []) if isinstance(config, dict) else []
        config_by_name = {
            item.get("config", {}).get("name"): item
            for item in layer_configs
            if isinstance(item, dict) and isinstance(item.get("config"), dict)
        }

        for raw_layer_name in layer_names:
            layer_name = raw_layer_name.decode() if isinstance(raw_layer_name, bytes) else str(raw_layer_name)
            if layer_name not in root:
                raise ValueError(f"H5 layer listed in metadata is missing: {layer_name}")
            layer_group = root[layer_name]
            raw_weight_names = layer_group.attrs.get("weight_names", [])
            layer_config = config_by_name.get(layer_name, {})
            layer_class = layer_config.get("class_name")
            if len(raw_weight_names) > 0 and not layer_class:
                raise ValueError(f"H5 layer lacks a recognized Keras configuration entry: {layer_name}")
            layer_trainable = layer_config.get("config", {}).get("trainable", True)
            for raw_weight_name in raw_weight_names:
                weight_name = raw_weight_name.decode() if isinstance(raw_weight_name, bytes) else str(raw_weight_name)
                if weight_name in root:
                    dataset = root[weight_name]
                elif weight_name in layer_group:
                    dataset = layer_group[weight_name]
                else:
                    raise ValueError(f"H5 weight listed in metadata is missing: {weight_name}")
                array = np.asarray(dataset[()])
                canonical_name = weight_name.removesuffix(":0")
                leaf_name = canonical_name.rsplit("/", 1)[-1]
                is_bn_state = layer_class == "BatchNormalization" and leaf_name in {
                    "moving_mean", "moving_variance"
                }
                is_trainable = bool(layer_trainable) and not is_bn_state
                specs.append((canonical_name, tuple(array.shape), array.dtype.name, is_trainable))
                if is_trainable:
                    trainable_values.extend(float(value) for value in array.reshape(-1))
                else:
                    non_trainable_state.append({
                        "name": canonical_name,
                        "shape": [int(value) for value in array.shape],
                        "dtype": array.dtype.name,
                        "values": array.tolist(),
                    })

    layout = _layout_from_specs(specs)
    if layout["num_parameters"] != len(trainable_values):
        raise ValueError("H5 trainable parameter count does not match its layout")
    validate_parameter_layout(layout)
    return trainable_values, layout, non_trainable_state


def assign_trainable_parameters(
    model: Any,
    values: Iterable[float],
    *,
    expected_layout_sha256: str | None = None,
) -> dict[str, Any]:
    """Assign a trainable-only flattened vector without touching model state."""
    import numpy as np

    layout = build_model_parameter_layout(model)
    if expected_layout_sha256 is not None and expected_layout_sha256 != layout["sha256"]:
        raise ValueError("Model parameter layout does not match the artifact layout")
    flat_values = list(values)
    if len(flat_values) != layout["num_parameters"]:
        raise ValueError(
            f"Trainable parameter count mismatch: expected {layout['num_parameters']}, got {len(flat_values)}"
        )
    offset = 0
    for variable in model.trainable_variables:
        size = int(variable.shape.num_elements()) if hasattr(variable.shape, "num_elements") else int(np.prod(variable.shape))
        array = np.asarray(flat_values[offset:offset + size], dtype=variable.dtype)
        variable.assign(array.reshape(tuple(int(d) for d in variable.shape)))
        offset += size
    return layout


def assign_non_trainable_state(model: Any, state: Any) -> None:
    """Restore named non-trainable checkpoint arrays, preserving exact shapes."""
    import numpy as np

    if not isinstance(state, list):
        raise ValueError("Non-trainable model state must be a list")
    variables = {
        _canonical_name(variable): variable
        for variable in model.weights
        if id(variable) not in {id(item) for item in model.trainable_variables}
    }
    supplied: set[str] = set()
    for entry in state:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ValueError("Malformed non-trainable model state entry")
        name = entry["name"].removesuffix(":0")
        variable = variables.get(name)
        if variable is None or name in supplied:
            raise ValueError(f"Unexpected or duplicate non-trainable model state: {name}")
        shape = tuple(int(value) for value in entry.get("shape", []))
        values = np.asarray(entry.get("values"))
        variable_dtype = getattr(variable.dtype, "name", str(variable.dtype))
        if (
            shape != tuple(int(value) for value in variable.shape)
            or tuple(values.shape) != shape
            or entry.get("dtype") != variable_dtype
        ):
            raise ValueError(f"Non-trainable model state shape or dtype mismatch for {name}")
        variable.assign(values.astype(variable.dtype).reshape(shape))
        supplied.add(name)
    if supplied != set(variables):
        missing = sorted(set(variables) - supplied)
        raise ValueError(f"Non-trainable model state is incomplete: {len(missing)} variable(s) missing")
