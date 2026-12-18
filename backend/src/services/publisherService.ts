import { createHash } from "node:crypto";
import { prisma } from "../config/database.config.js";
import { blockPublisher } from "../contracts/blockPublisher.js";
import { TaskStatus } from "@prisma/client";
import { env } from "../config/env.js";
import { verifyCandidateBlockSignatureForScaledAccuracy } from "../crypto/candidateSignature.js";
import { canonicalNifeV2Json, verifyNifeV2ManifestSignature } from "../crypto/nifeV2.js";
import {
  normalizeMinerPublicKey,
  normalizeMinerPublicKeyIdentity,
} from "../utils/publicKey.js";

export function assertStrictM6CandidateMetadata(candidate: Record<string, unknown>): void {
  if (
    !candidate.candidateHash ||
    !candidate.signatureA ||
    !candidate.aggregatorPK ||
    candidate.candidateTimestamp == null ||
    !candidate.modelHash ||
    !candidate.modelLink ||
    typeof candidate.round !== "number" ||
    candidate.round <= 0
  ) {
    throw new Error(
      "Candidate block is incomplete for strict M6 publish (round/modelLink/hash/signature/aggregatorPK required)"
    );
  }
  if (!Array.isArray(candidate.participants) || candidate.participants.length === 0) {
    throw new Error("Candidate block participants are missing for strict M6 publish");
  }
  if (!Array.isArray(candidate.scoreCommits) || candidate.scoreCommits.length === 0) {
    throw new Error("Candidate block scoreCommits are missing for strict M6 publish");
  }
  if (candidate.participants.length !== candidate.scoreCommits.length) {
    throw new Error(
      `Candidate block participants/scoreCommits mismatch (${candidate.participants.length}/${candidate.scoreCommits.length})`
    );
  }
}

/**
 * M6: Publish block on-chain after verification
 */
export async function publishOnChain(
  taskID: string,
  _modelHash?: string,
  _accuracy?: bigint,
  _miners: string[] = [],
  _scoreCommits: string[] = []
) {
  if (!blockPublisher) {
    throw new Error(
      "BLOCK_PUBLISHER_ADDRESS is not configured in backend environment. " +
      "Set it in backend/.env.development (or production env) to enable M6 publish."
    );
  }

  const task = await prisma.task.findUnique({ where: { taskID } });
  const block = await prisma.block.findUnique({ where: { taskID } });

  if (!task || !block) {
    throw new Error("Task not ready for publishing");
  }

  // Check if this task is already published on-chain.
  // If yes, treat M6 publish as idempotent after strict metadata validation.
  let onChainBlockAlreadyExists = false;
  try {
    const meta = await (blockPublisher as any).getBlockMeta(taskID);
    const existingModelHash = String(meta?.[0] || "");
    if (existingModelHash && !/^0x0{64}$/i.test(existingModelHash)) {
      onChainBlockAlreadyExists = true;
    }
  } catch {
    // If getter is unavailable/incompatible, continue to publish path where
    // a clearer compatibility error is raised.
  }

  const publishableStatuses = new Set<TaskStatus>([
    TaskStatus.AGGREGATING,
    TaskStatus.VERIFIED,
    TaskStatus.REVEAL_OPEN,
  ]);
  if (!publishableStatuses.has(task.status as TaskStatus)) {
    throw new Error("Task not ready for publishing");
  }
  if (!task.aggregatorAddress) {
    throw new Error("Task has no selected aggregator. Cannot execute strict M6 publish.");
  }

  const b = block as any;
  assertStrictM6CandidateMetadata(b);

  const signatureOk = verifyCandidateBlockSignatureForScaledAccuracy({
    taskID,
    round: b.round,
    modelHash: String(b.modelHash),
    modelLink: String(b.modelLink),
    accuracyScaled: BigInt(b.accuracy),
    participants: Array.isArray(b.participants) ? b.participants.map((v: unknown) => String(v)) : [],
    scoreCommits: Array.isArray(b.scoreCommits) ? b.scoreCommits.map((v: unknown) => String(v)) : [],
    aggregatorPK: String(b.aggregatorPK),
    candidateTimestamp: b.candidateTimestamp,
    candidateHash: String(b.candidateHash),
    signatureA: String(b.signatureA),
  });
  if (!signatureOk) {
    throw new Error("Candidate signature verification failed");
  }

  // Strict M6 gating: require majority VALID on the current candidate hash.
  const verifications = await prisma.verification.findMany({
    where: {
      taskID,
      candidateHash: String(b.candidateHash),
    },
    select: { verdict: true },
  });
  const participantCount = Array.isArray(b.participants) ? b.participants.length : 0;
  const totalMiners = participantCount;
  const majorityRequired = Math.ceil(totalMiners * 0.5);
  const validVotes = verifications.filter((v) => v.verdict === "VALID").length;
  if (validVotes < majorityRequired) {
    throw new Error(
      `Cannot publish: insufficient valid feedback (${validVotes}/${majorityRequired})`
    );
  }

  const toBytes32 = (value: string, label: string): `0x${string}` => {
    const raw = String(value || "").trim().toLowerCase().replace(/^0x/, "");
    if (!/^[0-9a-f]{64}$/.test(raw)) {
      throw new Error(`${label} must be 32-byte hex, got: ${value}`);
    }
    return `0x${raw}`;
  };

  // Canonical M6 source of truth is the signed candidate metadata in DB.
  const normalizedModelHash = toBytes32(String(b.modelHash), "modelHash");
  const normalizedAccuracy = BigInt(b.accuracy);
  const normalizedScoreCommits: `0x${string}`[] = b.scoreCommits.map((v: unknown, i: number) =>
    toBytes32(String(v), `scoreCommits[${i}]`)
  );
  const isAddressHex = (value: string): boolean =>
    /^0x[0-9a-fA-F]{40}$/.test(String(value || "").trim());

  // Build pk->address lookup so legacy candidate participants encoded as miner_pk
  // can still be published in strict M6 contracts expecting address[].
  const taskMiners = await prisma.miner.findMany({
    where: { taskID },
    select: { address: true, publicKey: true },
  });
  const pkToAddress = new Map<string, string>();
  for (const m of taskMiners) {
    if (!m.publicKey) continue;
    try {
      pkToAddress.set(normalizeMinerPublicKeyIdentity(m.publicKey), m.address.toLowerCase());
    } catch {
      // Ignore malformed stored keys; they will fail mapping later if needed.
    }
  }

  const selectedAggregatorMiner = taskMiners.find(
    (m) => m.address.toLowerCase() === String(task.aggregatorAddress).toLowerCase()
  );
  if (!selectedAggregatorMiner?.publicKey) {
    throw new Error(
      "Selected aggregator public key is missing from miner registry; strict M6 identity binding failed"
    );
  }
  const normalizedCandidateAggregatorPK = normalizeMinerPublicKeyIdentity(String(b.aggregatorPK));
  const normalizedSelectedAggregatorPK = normalizeMinerPublicKeyIdentity(
    String(selectedAggregatorMiner.publicKey)
  );
  if (normalizedCandidateAggregatorPK !== normalizedSelectedAggregatorPK) {
    throw new Error(
      "Candidate aggregatorPK does not match selected task aggregator public key"
    );
  }

  const toAddress = (value: string, label: string): `0x${string}` => {
    const raw = String(value || "").trim();

    // Normal path: participant is already an EVM address.
    if (isAddressHex(raw)) {
      return raw.toLowerCase() as `0x${string}`;
    }

    // Legacy path: participant is miner_pk "x,y". Map it to registered miner address.
    try {
      const normalizedPk = normalizeMinerPublicKeyIdentity(raw);
      const mapped = pkToAddress.get(normalizedPk);
      if (mapped && isAddressHex(mapped)) {
        return mapped.toLowerCase() as `0x${string}`;
      }
    } catch {
      // Fall through to throw below.
    }

    throw new Error(
      `${label} must be address hex or mappable miner_pk, got: ${value}`
    );
  };

  const participantSource: string[] = b.participants.map((v: unknown) => String(v));
  const normalizedParticipants = participantSource.map((v, i) =>
    toAddress(v, `participants[${i}]`)
  );
  const normalizedAggregator = toAddress(
    String((task as any).aggregatorAddress || ""),
    "aggregatorAddress"
  );
  if (normalizedParticipants.length == 0) {
    throw new Error("participants must not be empty for M6 publish");
  }
  if (normalizedParticipants.length !== normalizedScoreCommits.length) {
    throw new Error(
      `participants/scoreCommits length mismatch (${normalizedParticipants.length}/${normalizedScoreCommits.length})`
    );
  }

  let incentiveBinding: {
    round: number; sessionID: `0x${string}`; finalManifestHash: `0x${string}`;
    payloadHashes: `0x${string}`[];
  } | null = null;
  if (task.incentiveVersion === 2) {
    if (task.protocolVersion !== "nife_p256_coord_v2" || !env.REWARD_CONTRACT_ADDRESS) {
      throw new Error("Incentive v2 M6 requires an NIFE v2 task and configured RewardDistribution");
    }
    if (normalizedParticipants.length > 64 || Number(b.round) !== task.currentRound) {
      throw new Error("Incentive v2 candidate has an invalid participant count or task round");
    }
    const session = await prisma.nifeV2Session.findFirst({ where: { taskID, round: task.currentRound } });
    const descriptor = session?.descriptor as Record<string, any> | undefined;
    const finalManifest = session?.finalManifest as Record<string, any> | undefined;
    if (!session || !descriptor || !finalManifest || !session.finalManifestHash || !session.finalManifestApproval) {
      throw new Error("Incentive v2 M6 requires the stored publisher-approved final accepted set");
    }
    if (descriptor.incentiveVersion !== 2 ||
        String(descriptor.commitmentContractAddress).toLowerCase() !== env.REWARD_CONTRACT_ADDRESS.toLowerCase() ||
        Number(descriptor.chainId) <= 0 || finalManifest.taskID !== taskID ||
        Number(finalManifest.round) !== task.currentRound || finalManifest.sessionID !== session.sessionID ||
        session.finalManifestHash !== createHash("sha256").update(canonicalNifeV2Json(finalManifest), "utf8").digest("hex")) {
      throw new Error("Incentive v2 final manifest does not match the task, round, contract or session");
    }
    const approvalMessage = {
      domain: "HealChain NIFE v2 publisher final-manifest approval",
      manifest: finalManifest,
    };
    if (!verifyNifeV2ManifestSignature(
      String(descriptor.publisherP256PublicKey ?? ""), approvalMessage, session.finalManifestApproval,
    )) throw new Error("Incentive v2 final manifest publisher approval is invalid");

    const entries = Array.isArray(finalManifest.submissions) ? finalManifest.submissions : [];
    if (entries.length === 0 || entries.length !== normalizedParticipants.length || entries.length > 64) {
      throw new Error("Candidate participant set differs from the approved incentive v2 set");
    }
    const rows = await prisma.nifeV2Submission.findMany({
      where: { taskID, round: task.currentRound, sessionID: session.sessionID },
      select: { minerAddress: true, manifest: true, payloadHash: true, envelopeHash: true, scoreCommit: true },
    });
    const entryByMiner = new Map<string, Record<string, any>>();
    for (const entry of entries) {
      const address = String(entry.minerAddress ?? "").toLowerCase();
      if (!/^0x[0-9a-f]{40}$/.test(address) || entryByMiner.has(address)) {
        throw new Error("Approved incentive v2 manifest has an invalid or duplicate miner");
      }
      entryByMiner.set(address, entry);
    }
    const rowByMiner = new Map(rows.map((row) => [row.minerAddress.toLowerCase(), row]));
    if (rowByMiner.size !== entries.length) throw new Error("Stored incentive v2 submissions differ from the approved manifest");
    const payloadHashes: `0x${string}`[] = [];
    const seen = new Set<string>();
    for (let index = 0; index < normalizedParticipants.length; index++) {
      const address = normalizedParticipants[index].toLowerCase();
      if (seen.has(address)) throw new Error("Candidate contains a duplicate incentive v2 participant");
      seen.add(address);
      const entry = entryByMiner.get(address);
      const row = rowByMiner.get(address);
      if (!entry || !row) throw new Error("Candidate includes a miner outside the publisher-approved accepted set");
      const signed = row.manifest as Record<string, any>;
      const signedHash = createHash("sha256").update(canonicalNifeV2Json(signed), "utf8").digest("hex");
      if (signedHash !== entry.signedManifestHash || row.envelopeHash !== entry.envelopeHash ||
          signed.minerAddress?.toLowerCase() !== address || signed.payloadHash !== row.payloadHash ||
          signed.scoreCommit !== row.scoreCommit || toBytes32(row.scoreCommit, "accepted scoreCommit") !== normalizedScoreCommits[index]) {
        throw new Error("Candidate commitment or payload digest differs from the publisher-approved submission");
      }
      payloadHashes.push(toBytes32(row.payloadHash, "accepted payloadHash"));
    }
    if (seen.size !== entryByMiner.size) throw new Error("Candidate omits a publisher-approved accepted miner");
    const sessionID = String(session.sessionID).replaceAll("-", "");
    if (!/^[0-9a-fA-F]{32}$/.test(sessionID)) throw new Error("Incentive v2 sessionID is not bytes16");
    incentiveBinding = {
      round: task.currentRound,
      sessionID: `0x${sessionID}`,
      finalManifestHash: toBytes32(session.finalManifestHash, "finalManifestHash"),
      payloadHashes,
    };
  } else if (task.incentiveVersion !== 1) {
    throw new Error("Unsupported task incentiveVersion");
  }

  const assertOnChainMetadataMatches = async () => {
    // Strict Algorithm-6 metadata verification on-chain.
    let meta: any;
    let onChainParticipants: string[] = [];
    let onChainScoreCommits: string[] = [];
    try {
      meta = await (blockPublisher as any).getBlockMeta(taskID);
      onChainParticipants = (await (blockPublisher as any).getParticipants(taskID)).map(
        (v: unknown) => String(v).toLowerCase()
      );
      onChainScoreCommits = (await (blockPublisher as any).getScoreCommits(taskID)).map(
        (v: unknown) => String(v).toLowerCase()
      );
    } catch {
      throw new Error(
        "Strict M6 metadata validation failed: BlockPublisher getters unavailable/incompatible. " +
          "Redeploy M6/M7 contracts with current BlockPublisher.sol."
      );
    }

    const onChainAggregator = String(meta?.[2] || "").toLowerCase();
    const onChainModelHash = String(meta?.[0] || "").toLowerCase();
    const onChainAccuracy = BigInt(meta?.[1] ?? 0);
    const expectedParticipants = normalizedParticipants.map((v) => v.toLowerCase());
    const expectedScoreCommits = normalizedScoreCommits.map((v: `0x${string}`) =>
      String(v).toLowerCase()
    );

    if (onChainAggregator !== normalizedAggregator.toLowerCase()) {
      throw new Error(
        `Strict M6 metadata mismatch: on-chain aggregator ${onChainAggregator} != expected ${normalizedAggregator.toLowerCase()}`
      );
    }
    if (onChainModelHash !== normalizedModelHash.toLowerCase()) {
      throw new Error(
        `Strict M6 metadata mismatch: on-chain modelHash ${onChainModelHash} != expected ${normalizedModelHash.toLowerCase()}`
      );
    }
    if (onChainAccuracy !== normalizedAccuracy) {
      throw new Error(
        `Strict M6 metadata mismatch: on-chain accuracy ${onChainAccuracy.toString()} != expected ${normalizedAccuracy.toString()}`
      );
    }
    if (onChainParticipants.length !== expectedParticipants.length) {
      throw new Error(
        `Strict M6 metadata mismatch: participants length ${onChainParticipants.length} != expected ${expectedParticipants.length}`
      );
    }
    for (let i = 0; i < expectedParticipants.length; i++) {
      if (onChainParticipants[i] !== expectedParticipants[i]) {
        throw new Error(
          `Strict M6 metadata mismatch at participants[${i}]: ${onChainParticipants[i]} != expected ${expectedParticipants[i]}`
        );
      }
    }
    if (onChainScoreCommits.length !== expectedScoreCommits.length) {
      throw new Error(
        `Strict M6 metadata mismatch: scoreCommits length ${onChainScoreCommits.length} != expected ${expectedScoreCommits.length}`
      );
    }
    for (let i = 0; i < expectedScoreCommits.length; i++) {
      if (onChainScoreCommits[i] !== expectedScoreCommits[i]) {
        throw new Error(
          `Strict M6 metadata mismatch at scoreCommits[${i}]: ${onChainScoreCommits[i]} != expected ${expectedScoreCommits[i]}`
        );
      }
    }
    if (incentiveBinding) {
      const [version, round, sessionID, manifestHash] = await Promise.all([
        (blockPublisher as any).taskCommitmentVersion(taskID),
        (blockPublisher as any).taskRound(taskID),
        (blockPublisher as any).taskSessionID(taskID),
        (blockPublisher as any).taskFinalManifestHash(taskID),
      ]);
      if (Number(version) !== 2 || Number(round) !== incentiveBinding.round ||
          String(sessionID).toLowerCase() !== incentiveBinding.sessionID.toLowerCase() ||
          String(manifestHash).toLowerCase() !== incentiveBinding.finalManifestHash.toLowerCase()) {
        throw new Error("Strict M6 incentive binding does not match the approved accepted set");
      }
      for (let i = 0; i < normalizedParticipants.length; i++) {
        const onChainPayload = await (blockPublisher as any).acceptedPayloadHash(taskID, normalizedParticipants[i]);
        if (String(onChainPayload).toLowerCase() !== incentiveBinding.payloadHashes[i].toLowerCase()) {
          throw new Error(`Strict M6 accepted payload hash mismatch for participant ${i}`);
        }
      }
    }
  };

  if (onChainBlockAlreadyExists) {
    await assertOnChainMetadataMatches();

    await prisma.task.update({
      where: { taskID },
      data: {
        // Idempotent M6 path: block already exists on-chain, so transition to reveal phase.
        status: TaskStatus.REVEAL_OPEN,
      },
    });

    // Keep existing publishTx if present. If absent, return deterministic marker.
    return String(task.publishTx || "already_on_chain");
  }

  // Strict M6 publish with explicit aggregator address to avoid
  // msg.sender/backend-relayer identity drift in on-chain rewards.
  let tx: any;
  try {
    if (incentiveBinding) {
      tx = await (blockPublisher as any).publishBlockV2(
        taskID, normalizedModelHash, normalizedAccuracy, normalizedAggregator,
        normalizedParticipants, normalizedScoreCommits, incentiveBinding.payloadHashes,
        incentiveBinding.round, incentiveBinding.sessionID, incentiveBinding.finalManifestHash,
      );
    } else {
      tx = await (blockPublisher as any)[
        "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
      ](
        taskID, normalizedModelHash, normalizedAccuracy, normalizedAggregator,
        normalizedParticipants, normalizedScoreCommits,
      );
    }
  } catch (err: any) {
    const msg = String(err?.shortMessage || err?.message || err || "");
    const looksLikeAbiMismatch =
      msg.includes("missing revert data") || msg.includes("CALL_EXCEPTION");
    if (looksLikeAbiMismatch) {
      throw new Error(
        "Strict M6 publish requires BlockPublisher with explicit aggregator overload and metadata getters. " +
          "Current contract appears legacy/incompatible. Redeploy M6/M7 contracts and update BACKEND/FRONTEND addresses."
      );
    }
    throw err;
  }

  // Wait for mining so strict post-publish validation can run deterministically.
  const receipt = await tx.wait();
  const receiptStatus = receipt ? String((receipt as any).status ?? "") : "";
  if (!receipt || receiptStatus !== "1") {
    throw new Error(
      `M6 publish transaction failed on-chain (tx=${String(tx.hash || "unknown")}, status=${receiptStatus || "missing"})`
    );
  }

  await assertOnChainMetadataMatches();

  await prisma.task.update({
    where: { taskID },
    data: {
      // M6 complete -> M7 reveal window opens.
      status: TaskStatus.REVEAL_OPEN,
      publishTx: tx.hash,
    },
  });

  return tx.hash;
}
