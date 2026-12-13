"""Compare real backend/aggregator key derivation and dense/sparse decryptors."""
import hashlib
import json
import math
import os
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, "src")

from Crypto.PublicKey import ECC
from aggregation.aggregator import secure_aggregate
from config.curve import G, N
from crypto.bsgs import recover_vector
from crypto.ec_utils import point_mul
from crypto.ndd_fe import ndd_fe_decrypt, ndd_fe_decrypt_sparse, parse_hex_point
from state.key_manager import KeyManager

path = os.path.join(tempfile.gettempdir(), "healchain_t4a_derivation_fixture.json")
with open(path, encoding="utf-8") as source:
    fixture = json.load(source)

key_manager = KeyManager(fixture["taskID"])
python_skfe = key_manager.derive_skfe_from_task(
    publisher_address=fixture["publisherAddress"],
    miner_public_keys=fixture["minerPublicKeys"],
    nonce_tp=fixture["nonceTP"],
)
backend_skfe = int(fixture["backendSkFE"])
assert python_skfe == backend_skfe
keypair_matches = {
    "publisher_pkTP": point_mul(G, fixture["skTP"]) == parse_hex_point(fixture["pkTP"]),
    "aggregator_pkA": point_mul(G, fixture["skA"]) == parse_hex_point(fixture["pkA"]),
    "miner_public_keys": [
        point_mul(G, scalar) == parse_hex_point(public_key)
        for scalar, public_key in zip(fixture["minerScalars"], fixture["minerPublicKeys"])
    ],
}
assert all(keypair_matches["miner_public_keys"])
assert keypair_matches["publisher_pkTP"] and keypair_matches["aggregator_pkA"]

expected = [
    sum(fixture["weights"][i] * fixture["vectors"][i][j] for i in range(len(fixture["weights"])))
    for j in range(len(fixture["vectors"][0]))
]
def generator_multiple(scalar):
    reduced = scalar % N
    return None if reduced == 0 else point_mul(G, reduced)

# Independently rebuild the actual miner mask scalars from the protocol inputs.
p256 = ECC._curves["P-256"]
py_g = ECC.EccPoint(
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
    curve="P-256",
)
mask_scalars = []
base_mask_point_matches = []
for miner_scalar, serialized_mask in zip(fixture["minerScalars"], fixture["baseMasks"]):
    shared = py_g * (fixture["skTP"] * miner_scalar)
    shared_bytes = int(shared.x).to_bytes(32, "big") + int(shared.y).to_bytes(32, "big")
    digest = hashlib.sha256(
        shared_bytes
        + int(fixture["ctr"]).to_bytes(8, "big")
        + fixture["taskID"].encode("utf-8")
    ).digest()
    r_i = int.from_bytes(digest, "big") % int(p256.order)
    mask_scalars.append(r_i)
    base_mask_point_matches.append(parse_hex_point(serialized_mask) == point_mul(G, r_i))

weighted_mask_scalar = sum(w * r for w, r in zip(fixture["weights"], mask_scalars)) % N
functional_mask_scalar = (fixture["skTP"] * python_skfe) % N
mask_residual_scalar = (weighted_mask_scalar - functional_mask_scalar) % N
inv_sk_a = pow(fixture["skA"], -1, N)

dense_points = ndd_fe_decrypt(
    ciphertexts=fixture["ciphertexts"],
    weights=fixture["weights"],
    pk_tp=parse_hex_point(fixture["pkTP"]),
    sk_fe=python_skfe,
    sk_agg=fixture["skA"],
)
oracle_points = [generator_multiple(value) for value in expected]
dense_point_matches = [actual == oracle for actual, oracle in zip(dense_points, oracle_points)]
equation_points = [
    generator_multiple(value + mask_residual_scalar * inv_sk_a)
    for value in expected
]
dense_equation_matches = [actual == equation for actual, equation in zip(dense_points, equation_points)]

sparse_submissions = []
for vector, ciphertext, base_mask in zip(fixture["vectors"], fixture["ciphertexts"], fixture["baseMasks"]):
    indices = [index for index, value in enumerate(vector) if value != 0]
    sparse_submissions.append({
        "protocol_version": "nddfe_sparse_v1",
        "ctr": fixture["ctr"],
        "total_size": len(vector),
        "nonzero_indices": indices,
        "base_mask": base_mask,
        "ciphertext": [ciphertext[index] for index in indices],
    })
sparse_indices, sparse_points, total_size = ndd_fe_decrypt_sparse(
    sparse_submissions=sparse_submissions,
    weights=fixture["weights"],
    sk_agg=fixture["skA"],
    ctr=fixture["ctr"],
)
sparse_oracle_matches = [
    point == generator_multiple(expected[index])
    for index, point in zip(sparse_indices, sparse_points)
]
sparse_recovered = recover_vector(sparse_points, weight_sum=sum(abs(w) for w in fixture["weights"]))
sparse_dense_recovered = [0] * total_size
for index, value in zip(sparse_indices, sparse_recovered):
    sparse_dense_recovered[index] = value

sparse_final = secure_aggregate(
    submissions=[{"format": "sparse", **submission} for submission in sparse_submissions],
    skFE=python_skfe,
    skA=fixture["skA"],
    pkTP=parse_hex_point(fixture["pkTP"]),
    weights=fixture["weights"],
)
normalized_oracle = [value / (1_000_000 * sum(fixture["weights"])) for value in expected]
normalized_matches = [
    math.isclose(actual, oracle, rel_tol=1e-15, abs_tol=1e-20)
    for actual, oracle in zip(sparse_final, normalized_oracle)
]

print(json.dumps({
    "key_manager_module": sys.modules["state.key_manager"].__file__,
    "ndd_fe_module": sys.modules["crypto.ndd_fe"].__file__,
    "bsgs_module": sys.modules["crypto.bsgs"].__file__,
    "backend_skFE": str(backend_skfe),
    "aggregator_skFE": str(python_skfe),
    "skFE_equal": backend_skfe == python_skfe,
    "keypair_public_key_matches": keypair_matches,
    "mask_scalars": [str(value) for value in mask_scalars],
    "base_mask_point_matches": base_mask_point_matches,
    "weighted_mask_scalar": str(weighted_mask_scalar),
    "functional_mask_scalar": str(functional_mask_scalar),
    "mask_residual_scalar": str(mask_residual_scalar),
    "mask_cancels": mask_residual_scalar == 0,
    "expected_weighted_integers": expected,
    "dense_points_match_plaintext": dense_point_matches,
    "dense_points_match_implemented_equation": dense_equation_matches,
    "dense_bsgs": "skipped because dense point equality failed" if not all(dense_point_matches) else recover_vector(dense_points, weight_sum=sum(abs(w) for w in fixture["weights"])),
    "sparse_indices": sparse_indices,
    "sparse_points_match_plaintext": sparse_oracle_matches,
    "sparse_recovered_integers": sparse_dense_recovered,
    "sparse_raw_match": sparse_dense_recovered == expected,
    "sparse_normalized_actual": sparse_final,
    "sparse_normalized_oracle": normalized_oracle,
    "sparse_normalized_coordinate_matches": normalized_matches,
    "sparse_normalized_match": all(normalized_matches),
}, sort_keys=True))
