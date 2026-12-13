import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
from aggregation import aggregator as agg
from config.curve import G
from crypto import ndd_fe, bsgs

path = os.path.join(tempfile.gettempdir(), "healchain_t2_sparse_fixture.json")
with open(path, encoding="utf-8") as stream:
    fixture = json.load(stream)
weights = fixture["weights"]
submissions = []
for item in fixture["submissions"]:
    submissions.append({
        "format": "sparse", "protocol_version": item["protocolVersion"],
        "ctr": item["ctr"], "total_size": item["totalSize"],
        "nonzero_indices": item["nonzeroIndices"],
        "base_mask": item["baseMask"], "ciphertext": item["values"],
    })

# Independent plaintext oracle: deliberately separate from fixture and crypto path.
oracle_vectors = [[-2, 0, 3, 0, 1], [0, 4, -1, 0, -1]]
expected = [sum(weights[i] * oracle_vectors[i][j] for i in range(len(weights)))
            for j in range(5)]
captured = {}
recover = agg.recover_vector
def capture(points, *, weight_sum=1):
    result = recover(points, weight_sum=weight_sum)
    captured["sparse"] = result
    return result
agg.recover_vector = capture
actual_float = agg.secure_aggregate(
    submissions=submissions, skFE=1, skA=fixture["skA"], pkTP=G,
    weights=weights, task_id="T2-SYNTHETIC",
)
union = sorted({j for item in fixture["submissions"] for j in item["nonzeroIndices"]})
recovered_dense = [0] * fixture["totalSize"]
for index, value in zip(union, captured["sparse"]):
    recovered_dense[index] = value
print(json.dumps({
    "module_aggregator": agg.__file__, "module_ndd_fe": ndd_fe.__file__,
    "module_bsgs": bsgs.__file__, "fixture": path,
    "expected": expected, "recovered": recovered_dense,
    "sparse_indices": union, "raw_match": expected == recovered_dense,
    "normalized_float": actual_float,
}, sort_keys=True))
