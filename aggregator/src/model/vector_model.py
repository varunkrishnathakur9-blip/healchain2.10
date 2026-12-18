"""
Lightweight vector model adapter for aggregator fallback mode.

Used only when AGGREGATOR_ALLOW_ZERO_BASE_MODEL=1 is explicitly enabled.
"""

from typing import List, Optional


class VectorModel:
    """
    Minimal model interface compatible with apply_update/evaluate/artifact.
    """

    def __init__(
        self,
        weights: List[float],
        static_accuracy: Optional[float] = None,
        *,
        parameter_layout: Optional[dict] = None,
        non_trainable_state: Optional[list] = None,
    ):
        self._weights = [float(w) for w in weights]
        self._static_accuracy = static_accuracy
        self.parameter_layout = parameter_layout
        self.non_trainable_state = list(non_trainable_state or [])

    def get_weights(self) -> List[float]:
        return list(self._weights)

    def set_weights(self, weights: List[float]):
        values = [float(w) for w in weights]
        if self.parameter_layout is not None and len(values) != self.parameter_layout["num_parameters"]:
            raise ValueError("Updated trainable vector does not match the model parameter layout")
        if self.parameter_layout is not None:
            # H5 model variables may be float32 while the update arithmetic and
            # recovered vector are Python/float64. Persist the result at each
            # source variable's dtype so the aggregator's next-round base is
            # exactly the model the FL-client restores from the artifact.
            import numpy as np

            typed_values = [None] * len(values)
            for entry in self.parameter_layout["variables"]:
                if not entry["trainable"]:
                    continue
                start, end = entry["start"], entry["end"]
                if not isinstance(start, int) or not isinstance(end, int) or not (0 <= start <= end <= len(values)):
                    raise ValueError("Trainable parameter offsets are invalid")
                typed = np.asarray(values[start:end], dtype=np.dtype(entry["dtype"]))
                typed_values[start:end] = typed.astype(np.float64).tolist()
            if any(value is None for value in typed_values):
                raise ValueError("Trainable parameter layout does not cover the complete update vector")
            values = typed_values
        self._weights = values

    def evaluate(self) -> float:
        if self._static_accuracy is None:
            raise RuntimeError(
                "No runtime evaluator available for VectorModel. "
                "Set AGGREGATOR_STATIC_ACCURACY (0.0-1.0) when using "
                "AGGREGATOR_ALLOW_ZERO_BASE_MODEL=1."
            )
        return float(self._static_accuracy)

