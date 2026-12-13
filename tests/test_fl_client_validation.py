import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
FL_CLIENT_SRC = ROOT / "fl_client" / "src"


def _run_in_fl_client(code: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=FL_CLIENT_SRC,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


@pytest.mark.parametrize("value", ["float('nan')", "float('inf')", "float('-inf')"])
def test_compute_gradient_rejects_non_finite_before_compression(value):
    _run_in_fl_client(
        f"""
import torch
from training.gradient import compute_gradient

class Parameter:
    def __init__(self):
        self.grad = torch.tensor([{value}], dtype=torch.float32)
    def parameters(self):
        return [self]

try:
    compute_gradient(Parameter())
except ValueError:
    pass
else:
    raise AssertionError("compute_gradient accepted a non-finite gradient")
"""
    )


@pytest.mark.parametrize("value", ["float('nan')", "float('inf')", "float('-inf')"])
def test_quantizer_rejects_non_finite_before_clamping(value):
    _run_in_fl_client(
        f"""
import torch
from utils.quantize_gradients import quantize_gradients

try:
    quantize_gradients(torch.tensor([{value}], dtype=torch.float32))
except ValueError:
    pass
else:
    raise AssertionError("quantize_gradients accepted a non-finite value")
"""
    )


@pytest.mark.parametrize("value", ["float('nan')", "float('inf')", "float('-inf')"])
def test_norm_rejects_non_finite_score_inputs(value):
    _run_in_fl_client(
        f"""
import torch
from scoring.norm import gradient_l2_norm

try:
    gradient_l2_norm(torch.tensor([{value}], dtype=torch.float32))
except ValueError:
    pass
else:
    raise AssertionError("gradient_l2_norm accepted a non-finite input")
"""
    )


def test_norm_rejects_overflowed_non_finite_result():
    _run_in_fl_client(
        """
import torch
from scoring.norm import gradient_l2_norm

try:
    gradient_l2_norm(torch.tensor([3.4e38, 3.4e38], dtype=torch.float32))
except ValueError:
    pass
else:
    raise AssertionError("gradient_l2_norm accepted an infinite result")
"""
    )


def test_finite_gradient_path_preserves_compression_quantization_and_score():
    _run_in_fl_client(
        """
import torch
from training.gradient import compute_gradient
from model_compression.dgc import dgc_compress
from utils.quantize_gradients import QUANTIZATION_SCALE, quantize_gradients, validate_quantized_range
from scoring.norm import gradient_l2_norm

class Parameter:
    def __init__(self):
        self.grad = torch.zeros(100, dtype=torch.float32)
        self.grad[0] = 0.25
    def parameters(self):
        return [self]

gradient = compute_gradient(Parameter())
compressed = dgc_compress(gradient, threshold=0.9, max_magnitude=10000)
quantized, scale = quantize_gradients(compressed, QUANTIZATION_SCALE)
assert scale == QUANTIZATION_SCALE
assert validate_quantized_range(quantized)
assert quantized[0].item() == 250000
assert gradient_l2_norm(quantized, scale) == 0.25
"""
    )


def test_quantized_range_accepts_symmetric_boundaries_and_rejects_int64_minimum():
    _run_in_fl_client(
        """
import torch
from config.gradient_bounds import MAX_QUANTIZED_VALUE
from utils.quantize_gradients import validate_quantized_range

inside_and_at_bounds = torch.tensor(
    [-MAX_QUANTIZED_VALUE, -MAX_QUANTIZED_VALUE + 1,
     MAX_QUANTIZED_VALUE - 1, MAX_QUANTIZED_VALUE], dtype=torch.int64
)
assert validate_quantized_range(inside_and_at_bounds)
int64_minimum = torch.tensor([-(2 ** 63)], dtype=torch.int64)
assert not validate_quantized_range(int64_minimum)
above_positive_boundary = torch.tensor([MAX_QUANTIZED_VALUE + 1], dtype=torch.uint64)
assert not validate_quantized_range(above_positive_boundary)
"""
    )
