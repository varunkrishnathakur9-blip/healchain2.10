import json
import os
import tempfile
import sys

sys.path.insert(0, "src")
from Crypto.PublicKey import ECC
from crypto.nddfe import encrypt_update

G = ECC.EccPoint(
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
    curve="P-256",
)
fmt = lambda point: f"0x{int(point.x):064x},0x{int(point.y):064x}"
vectors = [[1, -2, 0], [3, 0, -1]]
weights = [2, 3]
sk_agg = 7
ciphertexts = []
for index, vector in enumerate(vectors):
    encrypted = encrypt_update(
        delta_prime=vector,
        pk_tp_hex=fmt(G * 11),
        pk_agg_hex=fmt(G * sk_agg),
        sk_miner=3 + index,
        ctr=4,
        task_id="T4-DENSE",
        return_base_mask=False,
    )
    ciphertexts.append(encrypted)

path = os.path.join(tempfile.gettempdir(), "healchain_t4_dense_fixture.json")
with open(path, "w", encoding="utf-8") as output:
    json.dump(
        {
            "vectors": vectors,
            "weights": weights,
            "skA": sk_agg,
            "skFE": 13,
            "pkTP": fmt(G * 11),
            "ciphertexts": ciphertexts,
        },
        output,
    )
print("module=", sys.modules["crypto.nddfe"].__file__)
print("fixture=", path)
print("vectors=", vectors, "weights=", weights)
