import { prisma } from "../config/database.config.js";
import { TaskStatus, BlockStatus } from "@prisma/client";
import { verifyCandidateBlockSignatureForScaledAccuracy } from "../crypto/candidateSignature.js";
import { normalizeMinerPublicKeyIdentity } from "../utils/publicKey.js";

type CandidateMetadata = {
  round?: number;
  modelLink?: string;
  candidateHash?: string;
  participants?: string[];
  scoreCommits?: string[];
  aggregatorPK?: string;
  signatureA?: string;
  artifactHash?: string;
  modelMetadata?: unknown;
  candidateTimestamp?: bigint;
};

export class CandidateSubmissionError extends Error {
  constructor(message: string, readonly statusCode = 400) {
    super(message);
    this.name = "CandidateSubmissionError";
  }
}

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function candidateEquals(block: any, input: {
  taskID: string; modelHash: string; accuracy: bigint; metadata: CandidateMetadata;
}) {
  return block.taskID === input.taskID && block.modelHash === input.modelHash &&
    block.accuracy === input.accuracy && block.round === input.metadata.round &&
    block.modelLink === input.metadata.modelLink && block.candidateHash === input.metadata.candidateHash &&
    JSON.stringify(block.participants) === JSON.stringify(input.metadata.participants) &&
    JSON.stringify(block.scoreCommits) === JSON.stringify(input.metadata.scoreCommits) &&
    block.aggregatorPK === input.metadata.aggregatorPK && block.signatureA === input.metadata.signatureA &&
    block.candidateTimestamp === input.metadata.candidateTimestamp &&
    block.artifactHash === (input.metadata.artifactHash ?? null) &&
    stableJson(block.modelMetadata ?? null) === stableJson(input.metadata.modelMetadata ?? null);
}

function candidatePublicKeyIdentity(value: string, label: string): string {
  try {
    return normalizeMinerPublicKeyIdentity(value);
  } catch {
    throw new CandidateSubmissionError(`${label} is not a valid P-256 public key`);
  }
}

/**
 * M4: Accept aggregated model metadata
 * Aggregation is fully off-chain (aggregator)
 */
export async function submitCandidate(
  taskID: string,
  modelHash: string,
  accuracy: bigint,
  metadata: CandidateMetadata = {}
) {
  const task = await prisma.task.findUnique({ where: { taskID } });
  if (!task) {
    throw new CandidateSubmissionError("Task not found", 404);
  }
  const existingBeforeValidation = await prisma.block.findUnique({ where: { taskID } });
  const isExactRetryPhase = task.status === TaskStatus.AGGREGATING && existingBeforeValidation !== null;
  if (task.status !== TaskStatus.OPEN && !isExactRetryPhase) {
    throw new CandidateSubmissionError(`Task not accepting a candidate (status=${task.status})`, 409);
  }
  if (!task.aggregatorAddress || !Number.isSafeInteger(metadata.round) || metadata.round !== task.currentRound) {
    throw new CandidateSubmissionError("Candidate task, selected aggregator, or round is invalid", 409);
  }

  if (accuracy < 0n || accuracy > 1_000_000n) {
    throw new CandidateSubmissionError("Candidate accuracy is outside the supported [0,1] scaled range");
  }
  const selectedAggregator = await prisma.miner.findFirst({
    where: { taskID, address: task.aggregatorAddress, proofVerified: true },
    select: { publicKey: true },
  });
  if (!selectedAggregator?.publicKey ||
      candidatePublicKeyIdentity(selectedAggregator.publicKey, "Registered aggregator public key") !==
        candidatePublicKeyIdentity(String(metadata.aggregatorPK || ""), "Candidate aggregator public key")) {
    throw new CandidateSubmissionError("Candidate signer is not the selected task aggregator", 403);
  }

  const participants = metadata.participants;
  const commits = metadata.scoreCommits;
  if (!participants?.length || participants.length !== commits?.length ||
      new Set(participants.map((v) => candidatePublicKeyIdentity(v, "Candidate participant"))).size !== participants.length) {
    throw new CandidateSubmissionError("Candidate participant and score commitment metadata is invalid");
  }
  const normalizedParticipants = participants.map((v) => candidatePublicKeyIdentity(v, "Candidate participant"));
  const minerRows = await prisma.miner.findMany({
    where: { taskID, proofVerified: true },
    select: { address: true, publicKey: true },
  });
  const minerByKey = new Map<string, string>();
  for (const miner of minerRows) {
    if (miner.publicKey) minerByKey.set(candidatePublicKeyIdentity(miner.publicKey, "Registered miner public key"), miner.address.toLowerCase());
  }
  if (normalizedParticipants.some((key) => !minerByKey.has(key))) {
    throw new CandidateSubmissionError("Candidate contains an unverified or unregistered participant");
  }
  const gradients = await prisma.gradient.findMany({
    where: { taskID, round: task.currentRound },
    select: { minerAddress: true, scoreCommit: true },
  });
  const gradientByAddress = new Map(gradients.map((g) => [g.minerAddress.toLowerCase(), g.scoreCommit.toLowerCase().replace(/^0x/, "")]));
  for (let i = 0; i < normalizedParticipants.length; i++) {
    const address = minerByKey.get(normalizedParticipants[i])!;
    const expectedCommit = gradientByAddress.get(address);
    const suppliedCommit = String(commits![i]).toLowerCase().replace(/^0x/, "");
    if (!/^[0-9a-f]{64}$/.test(suppliedCommit) || suppliedCommit !== expectedCommit) {
      throw new CandidateSubmissionError("Candidate score commitment does not match the current-round submission");
    }
  }

  // The aggregator's existing candidate builder emits a SHA-256 digest as
  // 64 lowercase hex characters without an Ethereum-style prefix.  Keep that
  // signed candidate representation intact while also accepting prefixed
  // digests used by API callers.  Both forms are exactly 32 bytes; M6 converts
  // either form to bytes32 after the candidate signature has been verified.
  if (typeof modelHash !== "string" || !/^(?:0x)?[0-9a-fA-F]{64}$/.test(modelHash) ||
      typeof metadata.modelLink !== "string" || metadata.modelLink.trim().length === 0 ||
      typeof metadata.candidateHash !== "string" || !/^(?:0x)?[0-9a-fA-F]{64}$/.test(metadata.candidateHash) ||
      typeof metadata.signatureA !== "string" || typeof metadata.candidateTimestamp !== "bigint" || metadata.candidateTimestamp <= 0n) {
    throw new CandidateSubmissionError("Candidate required metadata is malformed");
  }
  const signatureValid = verifyCandidateBlockSignatureForScaledAccuracy({
    taskID, round: metadata.round!, modelHash, modelLink: metadata.modelLink, accuracyScaled: accuracy,
    participants, scoreCommits: commits!, aggregatorPK: String(metadata.aggregatorPK),
    candidateTimestamp: metadata.candidateTimestamp, candidateHash: metadata.candidateHash, signatureA: metadata.signatureA,
  });
  if (!signatureValid) throw new CandidateSubmissionError("Candidate signature or canonical hash is invalid", 401);

  const candidateInput = { taskID, modelHash, accuracy, metadata };
  const existing = existingBeforeValidation;
  if (existing) {
    if (candidateEquals(existing, candidateInput)) return existing;
    throw new CandidateSubmissionError("A different candidate already occupies this task slot", 409);
  }

  try {
    const block = await prisma.$transaction(async (tx) => {
    const taskClaim = await tx.task.updateMany({
      where: {
        taskID,
        currentRound: metadata.round,
        aggregatorAddress: task.aggregatorAddress,
        status: TaskStatus.OPEN,
      },
      data: {
        status: TaskStatus.AGGREGATING,
        ...(typeof metadata.modelLink === "string" && metadata.modelLink.trim()
          ? { initialModelLink: metadata.modelLink }
          : {}),
      },
    });
    if (taskClaim.count !== 1) {
      throw new CandidateSubmissionError("Task round or selected aggregator changed before candidate persistence", 409);
    }
    const created = await tx.block.create({
      data: {
        taskID,
        round: Number.isFinite(metadata.round as number)
          ? Number(metadata.round)
          : (task as any).currentRound ?? null,
        modelHash,
        modelLink: metadata.modelLink || null,
        accuracy,
        candidateHash: metadata.candidateHash?.trim() || null,
        participants: Array.isArray(metadata.participants) ? metadata.participants : [],
        scoreCommits: Array.isArray(metadata.scoreCommits) ? metadata.scoreCommits : [],
        aggregatorPK: metadata.aggregatorPK?.trim() || null,
        signatureA: metadata.signatureA?.trim() || null,
        artifactHash: metadata.artifactHash?.trim() || null,
        modelMetadata: (metadata.modelMetadata ?? null) as any,
        candidateTimestamp: metadata.candidateTimestamp ?? null,
        status: BlockStatus.FINALIZED
      }
    });

    return created;
  });
    return block;
  } catch (error: any) {
    if (error instanceof CandidateSubmissionError && error.statusCode === 409) {
      const racedBlock = await prisma.block.findUnique({ where: { taskID } });
      if (racedBlock && candidateEquals(racedBlock, candidateInput)) return racedBlock;
      throw error;
    }
    if (error?.code === "P2002") {
      const racedBlock = await prisma.block.findUnique({ where: { taskID } });
      if (racedBlock && candidateEquals(racedBlock, candidateInput)) return racedBlock;
      throw new CandidateSubmissionError("A different candidate already occupies this task slot", 409);
    }
    throw error;
  }
}

/**
 * Algorithm 4 (Lines 35-40): Reset task for a new FL round
 * - Clears all existing gradients for the task
 * - Increments the current round counter
 * - Resets task status to OPEN to allow new submissions
 */
export async function resetRound(taskID: string, modelLink: string | undefined, expectedRound: number) {
  const task = await prisma.task.findUnique({ where: { taskID } });

  if (!task) {
    throw new Error(`Task ${taskID} not found`);
  }

  // Validate early, then use a conditional round increment inside the transaction
  // so concurrent authenticated reset requests cannot both advance this task.
  if (!Number.isSafeInteger(expectedRound) || expectedRound < 1 || task.currentRound !== expectedRound) {
    throw new Error("Task round changed before reset could be applied");
  }

  const taskUpdate: any = { status: TaskStatus.OPEN };
  if (typeof modelLink === "string" && modelLink.trim().length > 0) {
    taskUpdate.initialModelLink = modelLink.trim();
  }

  return prisma.$transaction(async (tx) => {
    const claimed = await tx.task.updateMany({
      where: { taskID, currentRound: expectedRound },
      data: { ...taskUpdate, currentRound: { increment: 1 } }
    });
    if (claimed.count !== 1) {
      throw new Error("Task round changed before reset could be applied");
    }
    await tx.gradient.deleteMany({ where: { taskID } });
    return tx.task.findUniqueOrThrow({ where: { taskID } });
  });
}
