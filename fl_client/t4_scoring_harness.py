import sys

sys.path.insert(0, "src")
import torch

from config.gradient_bounds import MAX_GRAD_MAGNITUDE, QUANTIZATION_SCALE
from model_compression.dgc import dgc_compress
from scoring.norm import gradient_l2_norm
from training.gradient import validate_gradient_bounds
from utils.quantize_gradients import quantize_gradients, validate_quantized_range


for label, values in {
    "finite": [3.0, 4.0],
    "zero": [0.0, 0.0],
    "nan": [float("nan"), 1.0],
    "inf": [float("inf"), 1.0],
    "finite_huge": [1e30, -1e30],
}.items():
    tensor = torch.tensor(values, dtype=torch.float32)
    try:
        bounded = validate_gradient_bounds(tensor, MAX_GRAD_MAGNITUDE)
        compressed = dgc_compress(bounded, threshold=0.0, max_magnitude=MAX_GRAD_MAGNITUDE)
        quantized, scale = quantize_gradients(compressed, QUANTIZATION_SCALE)
        valid_range = validate_quantized_range(quantized)
        score = gradient_l2_norm(quantized, scale)
        print(
            label,
            "bounds=accepted",
            "quantized=", quantized.tolist(),
            "range_valid=", valid_range,
            "score=", score,
            "finite_score=", torch.isfinite(torch.tensor(score)).item(),
        )
    except Exception as error:
        print(label, "rejected=", type(error).__name__, str(error))
