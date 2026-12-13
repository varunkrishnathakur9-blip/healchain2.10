import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
from crypto.nddfe import encrypt_update
from Crypto.PublicKey import ECC

gx = 0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296
gy = 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5
G = ECC.EccPoint(gx, gy, curve="P-256")
fmt = lambda p: f"0x{int(p.x):064x},0x{int(p.y):064x}"
skA = 7
vectors = [[-2, 0, 3, 0, 1], [0, 4, -1, 0, -1]]
weights = [2, 3]
submissions = []
for i, vector in enumerate(vectors):
    indices = [j for j, value in enumerate(vector) if value != 0]
    values = [vector[j] for j in indices]
    ciphertext, base_mask = encrypt_update(
        delta_prime=values,
        pk_tp_hex=fmt(G * 11),
        pk_agg_hex=fmt(G * skA),
        sk_miner=3 + i,
        ctr=9,
        task_id="T2-SYNTHETIC",
        return_base_mask=True,
    )
    submissions.append({
        "format": "sparse", "protocolVersion": "nddfe_sparse_v1", "ctr": 9,
        "totalSize": len(vector), "nonzeroIndices": indices,
        "values": ciphertext, "baseMask": base_mask,
    })
fixture = {
    "taskID": "T2-SYNTHETIC", "protocolVersion": "nddfe_sparse_v1",
    "ctr": 9, "totalSize": 5, "weights": weights, "skA": skA,
    "submissions": submissions,
}
path = os.path.join(tempfile.gettempdir(), "healchain_t2_sparse_fixture.json")
with open(path, "w", encoding="utf-8") as stream:
    json.dump(fixture, stream, separators=(",", ":"))
print(json.dumps({"fixture": path, "module": sys.modules["crypto.nddfe"].__file__,
                  "encrypted_miners": len(submissions), "vector_dimension": 5,
                  "weights": weights, "protocolVersion": fixture["protocolVersion"],
                  "ctr": 9}))
