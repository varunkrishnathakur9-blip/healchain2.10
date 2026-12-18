from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import socket
import sys
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import pytest
from Crypto.PublicKey import ECC
from eth_account import Account
from eth_account.messages import encode_defunct

ROOT = Path(__file__).resolve().parents[2]
AGGREGATOR_SRC = ROOT / "aggregator" / "src"
if str(AGGREGATOR_SRC) not in sys.path:
    sys.path.insert(0, str(AGGREGATOR_SRC))

from nife_protocol_v2.protocol import (  # noqa: E402
    PROTOCOL_VERSION, canonical_json, normalize_address, public_point,
    sha256_hex, sign_manifest,
)
from tp_client.authority import (  # noqa: E402
    PublisherAuthority, aggregator_key_binding_message, enrollment_message,
    final_manifest_message, publisher_final_approval_message,
    publisher_session_approval_message,
)
from tp_client import authority as authority_module  # noqa: E402
from aggregator.src.crypto.nife_v2 import (  # noqa: E402
    aggregate_v2_session, build_final_manifest,
)
from crypto.bsgs import recover_vector  # noqa: E402
from nife_protocol_v2.protocol import decrypt_json_envelope  # noqa: E402


def _wallet():
    account = Account.create()
    return account, int.from_bytes(account.key, "big")


def _wallet_sign(account, message: str) -> str:
    return Account.sign_message(encode_defunct(text=message), private_key=account.key).signature.hex()


def _new_fixture(
    tmp_path: Path, task_id: str = "nife-v2-test-task",
    submission_window_seconds: int = 300, defer_authority_writes: bool = False,
    total_size: int = 4,
):
    publisher_wallet, _ = _wallet()
    aggregator_wallet, _ = _wallet()
    publisher_key = ECC.generate(curve="P-256")
    checked_bindings = []
    authority = PublisherAuthority(
        publisher_key, tmp_path / "tp-state.sqlite",
        chain_task_verifier=lambda binding: checked_bindings.append(dict(binding)),
    )

    miners = []
    for _ in range(3):
        wallet, _ = _wallet()
        nife_key = ECC.generate(curve="P-256")
        transport_key = ECC.generate(curve="P-256")
        miners.append({
            "wallet": wallet,
            "address": normalize_address(wallet.address),
            "nife": int(nife_key.d),
            "nifePublicKey": public_point(int(nife_key.d)),
            "transport": int(transport_key.d),
            "transportPublicKey": public_point(int(transport_key.d)),
        })
    miners.sort(key=lambda item: item["address"])

    aggregator_transport = int(ECC.generate(curve="P-256").d)
    selected = next(item for item in miners if item["address"] == normalize_address(aggregator_wallet.address)) if any(
        item["address"] == normalize_address(aggregator_wallet.address) for item in miners
    ) else None
    if selected is None:
        # The authorized aggregator must be a roster participant.
        aggregator_wallet = miners[0]["wallet"]
        aggregator_address = miners[0]["address"]
        agg_key = int.from_bytes(aggregator_wallet.key, "big")
        selected = miners[0]
    else:
        aggregator_address = selected["address"]
        agg_key = int.from_bytes(aggregator_wallet.key, "big")
    aggregator_nife = selected["nife"]
    assert aggregator_nife != aggregator_transport

    participant_roster = [
        {"address": item["address"], "nifePublicKey": item["nifePublicKey"], "weight": weight}
        for item, weight in zip(miners, (1, 2, 3))
    ]
    participant_roster.sort(key=lambda item: item["address"])
    weights = {item["address"]: item["weight"] for item in participant_roster}
    publisher_address = normalize_address(publisher_wallet.address)
    enrollment = {
        "taskID": task_id,
        "publisher": publisher_address,
        "publisherP256PublicKey": authority.public_key,
        "protocolVersion": PROTOCOL_VERSION,
        "chainId": 31337,
        "escrowContractAddress": "0x" + "11" * 20,
        "taskCommitHash": "ab" * 32,
        "enrollmentNonce": uuid.uuid4().hex,
        "validUntil": int(time.time()) + 300,
    }
    enrollment_bundle = {
        "statement": enrollment,
        "walletSignature": _wallet_sign(publisher_wallet, enrollment_message(enrollment)),
        "p256Proof": authority.enrollment_proof(enrollment),
    }
    if not defer_authority_writes:
        authority.register_enrollment(
            enrollment, enrollment_bundle["walletSignature"], enrollment_bundle["p256Proof"],
        )
    session_id = uuid.uuid4().hex
    descriptor = {
        "protocolVersion": PROTOCOL_VERSION,
        "taskID": enrollment["taskID"],
        "round": 1,
        "sessionID": session_id,
        "publisher": publisher_address,
        "publisherP256PublicKey": authority.public_key,
        "aggregatorAddress": aggregator_address,
        "aggregatorNifePublicKey": public_point(aggregator_nife),
        "aggregatorTransportPublicKey": public_point(aggregator_transport),
        "participants": participant_roster,
        "totalSize": total_size,
        "quantizationScale": 1_000_000,
        "minCoordinateContributors": 2,
        "weights": weights,
        "participantSetHash": sha256_hex(canonical_json(participant_roster)),
        "modelIdentifier": "synthetic-vector-v1",
        "submissionDeadline": int(time.time()) + submission_window_seconds,
        "chainId": 31337,
        "escrowContractAddress": enrollment["escrowContractAddress"],
        "taskCommitHash": enrollment["taskCommitHash"],
        "maxWeightSum": 6,
        "maxQuantizedAbs": 10_000_000_000,
    }
    binding_message = aggregator_key_binding_message(descriptor)
    descriptor["aggregatorNifeKeyProof"] = sign_manifest(aggregator_nife, {
        "domain": "HealChain NIFE v2 aggregator key binding",
        "message": binding_message, "role": "nife",
    })
    descriptor["aggregatorTransportKeyProof"] = sign_manifest(aggregator_transport, {
        "domain": "HealChain NIFE v2 aggregator key binding",
        "message": binding_message, "role": "transport",
    })
    session_bundle = {
        "descriptor": descriptor,
        "aggregatorWalletSignature": _wallet_sign(aggregator_wallet, binding_message),
        "publisherApproval": authority.approve_session_descriptor(descriptor),
    }
    if not defer_authority_writes:
        descriptor = authority.authorize_session(
            descriptor, session_bundle["aggregatorWalletSignature"],
            session_bundle["publisherApproval"],
        )
        assert len(checked_bindings) == 2
    return {
        "authority": authority, "publisherWallet": publisher_wallet,
        "publisherAddress": publisher_address, "aggregatorWallet": aggregator_wallet,
        "aggregatorAddress": aggregator_address, "aggregatorNife": aggregator_nife,
        "aggregatorTransport": aggregator_transport, "miners": miners,
        "enrollmentBundle": enrollment_bundle, "sessionBundle": session_bundle,
        "descriptor": descriptor,
    }


def _submissions(fixture, tmp_path, metrics_out=None):
    descriptor = fixture["descriptor"]
    plaintexts = {
        fixture["miners"][0]["address"]: {0: 100, 2: -50},
        fixture["miners"][1]["address"]: {0: -20, 1: 40},
        fixture["miners"][2]["address"]: {1: 60, 2: 25, 3: -10},
    }
    by_address = {item["address"]: item for item in fixture["miners"]}
    submissions = []
    module_path = ROOT / "fl_client" / "src" / "crypto" / "nife_v2.py"
    spec = importlib.util.spec_from_file_location("healchain_fl_nife_v2_test", module_path)
    fl_nife_v2 = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(fl_nife_v2)
    previous_counter_db = os.environ.get("NIFE_V2_COUNTER_DB")
    os.environ["NIFE_V2_COUNTER_DB"] = str(tmp_path / "fl-counters.sqlite")
    for address in sorted(plaintexts):
        miner = by_address[address]
        values_by_index = plaintexts[address]
        indices = sorted(values_by_index)
        score_commit = sha256_hex((address + "-score-commit").encode())
        miner_metrics = {}
        submissions.append(fl_nife_v2.encrypt_v2_submission(
            task={"taskID": descriptor["taskID"], "currentRound": descriptor["round"],
                  "totalSize": descriptor["totalSize"], "nifeV2Session": descriptor},
            miner_address=address, miner_private_scalar=miner["nife"],
            quantized_values=[values_by_index[index] for index in indices],
            nonzero_indices=indices, score_commit=score_commit,
            metrics=miner_metrics,
        ))
        if metrics_out is not None:
            metrics_out[address] = miner_metrics
    if previous_counter_db is None:
        os.environ.pop("NIFE_V2_COUNTER_DB", None)
    else:
        os.environ["NIFE_V2_COUNTER_DB"] = previous_counter_db
    return plaintexts, submissions


def test_actual_authority_transport_aggregation_and_bsgs_match_plaintext_oracle(tmp_path):
    fixture = _new_fixture(tmp_path)
    descriptor = fixture["descriptor"]
    plaintexts, submissions = _submissions(fixture, tmp_path)
    final_manifest, _ = build_final_manifest(submissions, descriptor, fixture["aggregatorAddress"])
    # The authorized submission window closes before functional keys are released.
    # Advance only the authority clock; the signed descriptor stays unchanged.
    original_clock = fixture["authority"]._clock
    fixture["authority"]._clock = lambda: original_clock() + 400
    try:
        key_envelope = fixture["authority"].release_keys(
            final_manifest=final_manifest,
            aggregator_wallet_signature=_wallet_sign(
                fixture["aggregatorWallet"], final_manifest_message(final_manifest)
            ),
                publisher_approval=fixture["authority"].approve_final_manifest(final_manifest),
            submissions=submissions,
        )
    finally:
        fixture["authority"]._clock = original_clock

    actual, metrics = aggregate_v2_session(
        submissions=submissions, descriptor=fixture["descriptor"],
        key_envelope=key_envelope,
        aggregator_nife_private_scalar=fixture["aggregatorNife"],
        aggregator_transport_private_scalar=fixture["aggregatorTransport"],
        task_publisher_public_key=fixture["authority"].public_key,
        aggregator_address=fixture["aggregatorAddress"],
        bsgs_recover_vector=recover_vector,
    )
    weights = fixture["descriptor"]["weights"]
    integer_oracle = [
        sum(weights[address] * values.get(index, 0) for address, values in plaintexts.items())
        for index in range(4)
    ]
    expected = [integer_oracle[0] / 6_000_000,
                integer_oracle[1] / 6_000_000,
                integer_oracle[2] / 6_000_000,
                0.0]
    assert integer_oracle == [60, 260, 25, -30]
    assert actual == pytest.approx(expected, abs=1e-15)
    assert metrics["eligibleCoordinateCount"] == 3
    assert metrics["suppressedCoordinateCount"] == 1
    assert metrics["contributorCountDistribution"] == {"1": 1, "2": 3}
    key_aad = key_envelope["associatedData"]
    key_payload = decrypt_json_envelope(
        key_envelope, fixture["aggregatorTransport"], key_aad, purpose="functional-key"
    )
    assert key_payload["eligibleCoordinates"] == [0, 1, 2]
    assert key_payload["suppressedCoordinates"] == [3]
    assert "3" not in key_payload["coordinateKeys"]


def test_transport_and_session_replay_tampering_fail_closed(tmp_path):
    fixture = _new_fixture(tmp_path)
    _, submissions = _submissions(fixture, tmp_path)
    envelope = submissions[0]["envelope"]
    changed = dict(envelope)
    changed["round"] = 2
    with pytest.raises(ValueError):
        from nife_protocol_v2.protocol import decrypt_transport
        decrypt_transport(changed, fixture["aggregatorTransport"])
    with pytest.raises(ValueError):
        from nife_protocol_v2.protocol import decrypt_transport
        decrypt_transport(envelope, fixture["aggregatorNife"])


def test_v2_runtime_config_keeps_three_key_roles_independent(tmp_path, monkeypatch):
    from aggregator.src.state.nife_v2_config import NifeV2TaskConfiguration

    fixture = _new_fixture(tmp_path)
    wallet = fixture["aggregatorWallet"]
    entry = {
        "evmPrivateKey": "0x" + bytes(wallet.key).hex(),
        "nifePrivateScalar": hex(fixture["aggregatorNife"]),
        "transportPrivateScalar": hex(fixture["aggregatorTransport"]),
    }
    monkeypatch.setenv("NIFE_V2_AGGREGATOR_KEYRING", json.dumps({fixture["aggregatorAddress"]: entry}))
    config = NifeV2TaskConfiguration.from_environment(
        task_id=fixture["descriptor"]["taskID"],
        selected_address=fixture["aggregatorAddress"],
        descriptor=fixture["descriptor"],
    )
    assert config.aggregator_private_scalar == int.from_bytes(wallet.key, "big")
    assert config.aggregator_nife_private_scalar == fixture["aggregatorNife"]
    assert config.aggregator_transport_private_scalar == fixture["aggregatorTransport"]
    assert len({config.evm_private_scalar, config.aggregator_nife_private_scalar,
                config.aggregator_transport_private_scalar}) == 3
    assert str(config.evm_private_scalar) not in repr(config)
    mutated = config.descriptor
    mutated["taskID"] = "other-task"
    assert config.descriptor["taskID"] == fixture["descriptor"]["taskID"]


def test_tp_release_is_one_use_and_retry_survives_authority_restart(tmp_path):
    fixture = _new_fixture(tmp_path)
    descriptor = fixture["descriptor"]
    _, submissions = _submissions(fixture, tmp_path)
    final_manifest, _ = build_final_manifest(submissions, descriptor, fixture["aggregatorAddress"])
    approval = fixture["authority"].approve_final_manifest(final_manifest)
    original_clock = fixture["authority"]._clock
    fixture["authority"]._clock = lambda: original_clock() + 400
    try:
        first = fixture["authority"].release_keys(
            final_manifest=final_manifest,
            aggregator_wallet_signature=_wallet_sign(fixture["aggregatorWallet"], final_manifest_message(final_manifest)),
            publisher_approval=approval,
            submissions=submissions,
        )
        reopened = PublisherAuthority(
            fixture["authority"]._key, tmp_path / "tp-state.sqlite",
            chain_task_verifier=lambda _binding: None,
        )
        retry = reopened.release_keys(
            final_manifest=final_manifest,
            aggregator_wallet_signature="unused-on-identical-retry",
            publisher_approval="unused-on-identical-retry",
            submissions=[],
        )
        assert retry == first
        conflicting = dict(final_manifest)
        conflicting["submissions"] = []
        with pytest.raises(ValueError, match="conflicting manifest"):
            reopened.release_keys(
                final_manifest=conflicting,
                aggregator_wallet_signature="unused",
                publisher_approval="unused",
                submissions=[],
            )
    finally:
        fixture["authority"]._clock = original_clock


def test_tp_rejects_contributor_threshold_below_two(tmp_path):
    fixture = _new_fixture(tmp_path)
    descriptor = dict(fixture["descriptor"])
    descriptor.pop("descriptorHash", None)
    descriptor.pop("authoritySignature", None)
    descriptor["sessionID"] = uuid.uuid4().hex
    descriptor["minCoordinateContributors"] = 1
    binding = aggregator_key_binding_message(descriptor)
    nife = fixture["aggregatorNife"]
    transport = fixture["aggregatorTransport"]
    descriptor["aggregatorNifeKeyProof"] = sign_manifest(nife, {
        "domain": "HealChain NIFE v2 aggregator key binding", "message": binding, "role": "nife",
    })
    descriptor["aggregatorTransportKeyProof"] = sign_manifest(transport, {
        "domain": "HealChain NIFE v2 aggregator key binding", "message": binding, "role": "transport",
    })
    with pytest.raises(ValueError, match="at least two"):
        fixture["authority"].authorize_session(
            descriptor,
            _wallet_sign(fixture["aggregatorWallet"], binding),
            fixture["authority"].approve_session_descriptor(descriptor),
        )


@pytest.mark.parametrize(
    ("status", "balance", "deadline", "accepted"),
    [(1, 5, 200, True), (5, 5, 200, False), (1, 0, 200, False), (1, 5, 99, False)],
)
def test_tp_chain_binding_requires_locked_funded_unexpired_task(
    monkeypatch, status, balance, deadline, accepted,
):
    publisher = "0x" + "12" * 20
    task_id = "nife-v2-chain-test"
    commit = "ab" * 32
    chain_time = 100

    def word(value: int) -> bytes:
        return value.to_bytes(32, "big")

    task_id_bytes = task_id.encode("utf-8")
    task_tuple = b"".join((
        word(6 * 32), word(int(publisher[2:], 16)), word(5),
        bytes.fromhex(commit), word(deadline), word(status),
        word(len(task_id_bytes)), task_id_bytes.ljust(((len(task_id_bytes) + 31) // 32) * 32, b"\x00"),
    ))
    selectors = {
        "eth_call": {
            authority_module.keccak(text="taskPublisher(string)")[:4].hex(): "0x" + word(int(publisher[2:], 16)).hex(),
            authority_module.keccak(text="taskAccuracyCommit(string)")[:4].hex(): "0x" + commit,
            authority_module.keccak(text="tasks(string)")[:4].hex(): "0x" + task_tuple.hex(),
            authority_module.keccak(text="escrowBalance(string)")[:4].hex(): "0x" + word(balance).hex(),
        }
    }

    class RpcResponse:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            return None

        def json(self):
            return self.body

    def fake_post(_url, *, json, timeout):
        method = json["method"]
        if method == "eth_chainId":
            result = hex(31337)
        elif method == "eth_getCode":
            result = "0x6000"
        elif method == "eth_getBlockByNumber":
            result = {"timestamp": hex(chain_time)}
        elif method == "eth_call":
            selector = json["params"][0]["data"][2:10]
            result = selectors[method][selector]
        else:
            raise AssertionError("unexpected RPC method " + method)
        return RpcResponse({"jsonrpc": "2.0", "id": 1, "result": result})

    monkeypatch.setenv("TP_RPC_URL", "http://127.0.0.1:8545")
    monkeypatch.setattr(authority_module.requests, "post", fake_post)
    binding = {
        "taskID": task_id, "publisher": publisher, "chainId": 31337,
        "escrowContractAddress": "0x" + "34" * 20, "taskCommitHash": commit,
    }
    if accepted:
        PublisherAuthority._verify_chain_task(binding)
    else:
        with pytest.raises(ValueError, match="not locked, funded, and within its deadline"):
            PublisherAuthority._verify_chain_task(binding)


def test_tp_chain_binding_with_disposable_hardhat_escrow(monkeypatch):
    contracts = ROOT / "contracts"
    hardhat_cli = contracts / "node_modules" / "hardhat" / "dist" / "src" / "cli.js"
    artifact_path = contracts / "artifacts" / "src" / "HealChainEscrow.sol" / "HealChainEscrow.json"
    node = shutil.which("node")
    if not node or not hardhat_cli.exists() or not artifact_path.exists():
        pytest.skip("local Hardhat runtime or compiled HealChainEscrow artifact is unavailable")
    with socket.socket() as local_socket:
        local_socket.bind(("127.0.0.1", 0))
        port = local_socket.getsockname()[1]
    rpc_url = "http://127.0.0.1:" + str(port)
    empty_env_path = Path(tempfile.gettempdir()) / ("healchain-nife-v2-empty-" + uuid.uuid4().hex)
    empty_env_path.write_text("", encoding="utf-8")
    node_env = os.environ.copy()
    node_env["DOTENV_CONFIG_PATH"] = str(empty_env_path)
    process = subprocess.Popen(
        [node, str(hardhat_cli), "node", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=contracts, env=node_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    private_key = None
    try:
        startup_deadline = time.time() + 30
        while time.time() < startup_deadline and process.poll() is None:
            line = process.stdout.readline() if process.stdout else ""
            match = re.search(r"Private Key:\s*(0x[0-9a-fA-F]{64})", line)
            if match:
                private_key = match.group(1)
                break
        if not private_key:
            pytest.fail("disposable Hardhat node did not expose a local test signer to the harness")

        deploy_script = r"""
import fs from "node:fs";
import { ContractFactory, JsonRpcProvider, Wallet, keccak256, toUtf8Bytes } from "ethers";
const rpc = process.env.NIFE_V2_LOCAL_RPC_URL;
const provider = new JsonRpcProvider(rpc);
const wallet = new Wallet(process.env.NIFE_V2_LOCAL_TEST_KEY, provider);
const artifact = JSON.parse(fs.readFileSync(process.env.NIFE_V2_ESCROW_ARTIFACT, "utf8"));
const factory = new ContractFactory(artifact.abi, artifact.bytecode, wallet);
const escrow = await factory.deploy(wallet.address);
await escrow.waitForDeployment();
const taskID = "nife-v2-local-chain";
const commit = keccak256(toUtf8Bytes("synthetic-nife-v2-task-commit"));
const latest = await provider.getBlock("latest");
const deadline = BigInt(latest.timestamp + 3600);
await (await escrow.publishTask(taskID, commit, deadline, { value: 1000n })).wait();
console.log(JSON.stringify({
  chainId: Number((await provider.getNetwork()).chainId),
  taskID,
  publisher: wallet.address,
  escrowContractAddress: await escrow.getAddress(),
  taskCommitHash: commit.slice(2),
}));
await provider.destroy();
"""
        env = os.environ.copy()
        env.update({
            "NIFE_V2_LOCAL_RPC_URL": rpc_url,
            "NIFE_V2_LOCAL_TEST_KEY": private_key,
            "NIFE_V2_ESCROW_ARTIFACT": str(artifact_path),
            "DOTENV_CONFIG_PATH": str(empty_env_path),
        })
        deployed = subprocess.run(
            [node, "--input-type=module", "-e", deploy_script],
            cwd=contracts, env=env, capture_output=True, text=True, timeout=45,
        )
        if deployed.returncode != 0:
            pytest.fail("local Hardhat escrow deployment failed in the isolated test")
        result = json.loads(deployed.stdout.strip().splitlines()[-1])
        monkeypatch.setenv("TP_RPC_URL", rpc_url)
        PublisherAuthority._verify_chain_task(result)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if process.stdout:
            process.stdout.close()
        empty_env_path.unlink(missing_ok=True)
