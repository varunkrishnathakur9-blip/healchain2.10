import hashlib
import json
import os
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, "src")

from ecdsa import NIST256p, SigningKey
from aggregation.aggregator import secure_aggregate
from aggregation.collector import _normalize_submission, collect_and_validate_submissions
from config.curve import G
from crypto.ec_utils import point_mul
from crypto.ndd_fe import ndd_fe_decrypt, parse_hex_point


tmp = tempfile.gettempdir()
dense_path = os.path.join(tmp, "healchain_t4_dense_fixture.json")
with open(dense_path, encoding="utf-8") as source:
    dense = json.load(source)
expected = [
    sum(dense["weights"][i] * dense["vectors"][i][j] for i in range(len(dense["weights"])))
    for j in range(len(dense["vectors"][0]))
]
actual_points = ndd_fe_decrypt(
    ciphertexts=dense["ciphertexts"],
    weights=dense["weights"],
    pk_tp=parse_hex_point(dense["pkTP"]),
    sk_fe=dense["skFE"],
    sk_agg=dense["skA"],
)
expected_points = [point_mul(G, coordinate) for coordinate in expected]
point_matches = [actual == oracle for actual, oracle in zip(actual_points, expected_points)]
print("dense_module=", sys.modules["crypto.ndd_fe"].__file__)
print("dense_expected=", expected, "point_matches=", point_matches)

# This case captures the collector's optional-message fast path. The signature
# is valid over `original_message`, while normalized ciphertext has changed.
sk = SigningKey.from_secret_exponent(5, curve=NIST256p)
pub = sk.verifying_key.pubkey.point
pk = f"{pub.x():064x},{pub.y():064x}"
task = "T4-MESSAGE-MISMATCH"
score_commit = "0x" + "11" * 32
original_payload = {
    "format": "sparse", "protocolVersion": "nddfe_sparse_v1", "ctr": 7,
    "totalSize": 1, "nonzeroIndices": [0], "values": ["01,02"], "baseMask": "03,04",
}
changed_payload = dict(original_payload, values=["05,06"])
original_canonical = json.dumps(original_payload, sort_keys=True, separators=(",", ":"))
original_message = "|".join([task, original_canonical, score_commit, pk])
signature = sk.sign_deterministic(original_message.encode(), hashfunc=hashlib.sha256).hex()
candidate = {
    "taskID": task, "minerAddress": "0x" + "aa" * 20, "miner_pk": pk,
    "scoreCommit": score_commit, "signature": signature, "message": original_message,
    "ciphertext_concat": original_canonical, "ciphertext": changed_payload,
}
accepted = collect_and_validate_submissions(
    submissions=[candidate], task_id=task, min_participants=1
)
print("stale_message_signature_accepts_changed_payload=", accepted[0]["ciphertext"] == ["05,06"])

# A valid synthetic miner signature over an off-curve point passes structural
# collection, then causes the real secure aggregation/BSGS path to fail.
sparse_path = os.path.join(tmp, "healchain_t2_sparse_fixture.json")
with open(sparse_path, encoding="utf-8") as source:
    fixture = json.load(source)
item = fixture["submissions"][0]
values = list(item["values"])
values[0] = "1,2"
payload = {
    "format": "sparse", "protocolVersion": item["protocolVersion"],
    "ctr": item["ctr"], "totalSize": item["totalSize"],
    "nonzeroIndices": item["nonzeroIndices"], "values": values,
    "baseMask": item["baseMask"],
}
miner_key = SigningKey.from_secret_exponent(3, curve=NIST256p)
miner_point = miner_key.verifying_key.pubkey.point
miner_pk = f"{miner_point.x():064x},{miner_point.y():064x}"
task = "T4-OFFCURVE"
commit = "0x" + "22" * 32
offcurve = {
    "taskID": task, "minerAddress": "0x" + "bb" * 20,
    "miner_pk": miner_pk, "scoreCommit": commit, "signature": "00",
    "ciphertext": payload,
}
normalized = _normalize_submission(offcurve)
message = "|".join([task, normalized["signed_ciphertext_concat"], commit, miner_pk]).encode()
offcurve["signature"] = miner_key.sign_deterministic(message, hashfunc=hashlib.sha256).hex()
accepted = collect_and_validate_submissions(
    submissions=[offcurve], task_id=task, min_participants=1
)
print("signed_offcurve_collector_accepts=", len(accepted) == 1)
try:
    secure_aggregate(
        submissions=accepted, skFE=1, skA=fixture["skA"], pkTP=G,
        weights=[1], task_id=None,
    )
    print("signed_offcurve_secure_aggregate=UNEXPECTED_SUCCESS")
except Exception as error:
    print("signed_offcurve_secure_aggregate=", type(error).__name__, str(error))
