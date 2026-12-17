from model.apply_update import apply_model_update


class VectorModel:
    def __init__(self, weights):
        self.weights = list(weights)

    def get_weights(self):
        return list(self.weights)

    def set_weights(self, weights):
        self.weights = list(weights)


def test_old_minus_trained_gradient_is_subtracted_for_global_descent():
    model = VectorModel([1.0, -2.0])

    result = apply_model_update(
        base_model=model,
        aggregate_update=[0.25, -0.5],
        learning_rate=2.0,
    )

    assert result is model
    assert model.get_weights() == [0.5, -1.0]
