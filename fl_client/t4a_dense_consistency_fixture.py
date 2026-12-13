"""Generate a synthetic dense/sparse fixture using the production miner encryptor."""
import json
import os
import sys
import tempfile

sys.path.insert(0, "src")
from Crypto.PublicKey import ECC
from crypto.nddfe import encrypt_update
from crypto.keys import derive_public_key

N = int(ECC._curves["P-256"].order)
G = ECC.EccPoint(
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
    curve="P-256",
)
fmt = lambda point: f"0x{int(point.x):064x},0x{int(point.y):064x}"
vectors = [[1, -2, 0, 4, 0], [3, 0, -1, -4, 0], [-2, 5, 0, 1, 0]]
miner_scalars = [3, 4, 5]
weights = [2, 3, 1]
sk_tp = 11
sk_a = 7
task_id = "T4A-DENSE-SYNTHETIC"
ctr = 4
pk_tp = fmt(G * sk_tp)
pk_a = fmt(G * sk_a)
miner_public_keys = [derive_public_key(f"{scalar:064x}").replace("0x", "") for scalar in miner_scalars]

encrypted = []
base_masks = []
for scalar, vector in zip(miner_scalars, vectors):
    ciphertext, base_mask = encrypt_update(
        delta_prime=vector,
        pk_tp_hex=pk_tp,
        pk_agg_hex=pk_a,
        sk_miner=scalar,
        ctr=ctr,
        task_id=task_id,
        return_base_mask=True,
    )
    encrypted.append(ciphertext)
    base_masks.append(base_mask)

fixture = {
    "taskID": task_id,
    "ctr": ctr,
    "vectors": vectors,
    "weights": weights,
    "minerScalars": miner_scalars,
    "minerPublicKeys": miner_public_keys,
    "skTP": sk_tp,
    "pkTP": pk_tp,
    "skA": sk_a,
    "pkA": pk_a,
    "ciphertexts": encrypted,
    "baseMasks": base_masks,
    "nonceTP": "0x" + "a5" * 32,
}
path = os.path.join(tempfile.gettempdir(), "healchain_t4a_dense_fixture.json")
with open(path, "w", encoding="utf-8") as output:
    json.dump(fixture, output, separators=(",", ":"))
print("miner_encrypt_module=", sys.modules["crypto.nddfe"].__file__)
print("taskID=", task_id, "vectors=", vectors, "weights=", weights)
print("P256 miner public keys generated=", len(miner_public_keys))
print("fixture=", path)
