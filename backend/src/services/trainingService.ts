import { prisma } from "../config/database.config.js";
import { Prisma, TaskStatus, GradientStatus } from "@prisma/client";
import { normalizeMinerPublicKey } from "../utils/publicKey.js";
import { getAddress } from "ethers";
import { verifyMinerSubmissionSignature } from "../crypto/submissionSignature.js";

const HEX_POINT_RE = /^(0x)?[0-9a-fA-F]+,(0x)?[0-9a-fA-F]+$/;
const SPARSE_PROTOCOL_VERSION = "nddfe_sparse_v1";
const P256_FIELD = BigInt("0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff");
const P256_B = BigInt("0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b");

type SparseCiphertextPayload = {
  format: "sparse";
  protocolVersion: string;
  ctr: number;
  totalSize: number;
  nonzeroIndices: number[];
  values: string[];
  baseMask: string;
};

function isHexPointEncoding(value: unknown): value is string {
  return typeof value === "string" && HEX_POINT_RE.test(value.trim());
}

function validateP256Point(value: unknown): value is string {
  if (!isHexPointEncoding(value)) return false;
  const [xText, yText] = value.trim().split(",").map((coordinate) => coordinate.replace(/^0x/i, ""));
  const x = BigInt(`0x${xText}`);
  const y = BigInt(`0x${yText}`);
  if (x >= P256_FIELD || y >= P256_FIELD || (x === 0n && y === 0n)) return false;
  const mod = (n: bigint) => ((n % P256_FIELD) + P256_FIELD) % P256_FIELD;
  return mod(y * y) === mod(x * x * x - 3n * x + P256_B);
}

function sortJsonKeys(value: any): any {
  if (Array.isArray(value)) return value.map(sortJsonKeys);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.keys(value).sort().map((key) => [key, sortJsonKeys(value[key])])
    );
  }
  return value;
}

export function parseAndValidateSparseCiphertext(raw: string): string {
  let parsed: any;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error(
      "ciphertext must be a JSON object in sparse format: " +
      "{format,protocolVersion,ctr,totalSize,nonzeroIndices,values,baseMask}"
    );
  }

  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("ciphertext must be a JSON object in sparse format");
  }

  if (parsed.format !== "sparse") {
    throw new Error("ciphertext.format must be 'sparse'");
  }
  if (parsed.protocolVersion !== SPARSE_PROTOCOL_VERSION) {
    throw new Error(
      `ciphertext.protocolVersion must be '${SPARSE_PROTOCOL_VERSION}'`
    );
  }
  const ctr = parsed.ctr;
  if (!Number.isInteger(ctr) || ctr < 0) {
    throw new Error("ciphertext.ctr must be an integer >= 0");
  }

  const totalSize = parsed.totalSize;
  if (!Number.isInteger(totalSize) || totalSize <= 0) {
    throw new Error("ciphertext.totalSize must be a positive integer");
  }

  const nonzeroIndices = parsed.nonzeroIndices;
  if (!Array.isArray(nonzeroIndices)) {
    throw new Error("ciphertext.nonzeroIndices must be an array of integers");
  }

  const values = parsed.values ?? parsed.ciphertext;
  if (!Array.isArray(values)) {
    throw new Error("ciphertext.values must be an array of EC points");
  }

  const baseMask = parsed.baseMask;
  if (!validateP256Point(baseMask)) {
    throw new Error("ciphertext.baseMask must be a valid P-256 point x_hex,y_hex");
  }

  if (nonzeroIndices.length !== values.length) {
    throw new Error("ciphertext nonzeroIndices/values length mismatch");
  }

  const seen = new Set<number>();
  for (const idx of nonzeroIndices) {
    if (!Number.isInteger(idx) || idx < 0 || idx >= totalSize) {
      throw new Error("ciphertext.nonzeroIndices contains out-of-range index");
    }
    if (seen.has(idx)) {
      throw new Error("ciphertext.nonzeroIndices contains duplicates");
    }
    seen.add(idx);
  }

  for (const point of values) {
    if (!validateP256Point(point)) {
      throw new Error("ciphertext.values contains an invalid P-256 point");
    }
  }

  const normalized: SparseCiphertextPayload = {
    format: "sparse",
    protocolVersion: SPARSE_PROTOCOL_VERSION,
    ctr,
    totalSize,
    nonzeroIndices,
    values,
    baseMask,
  };

  // Store canonical sparse payload structure for downstream consumers.
  return JSON.stringify(normalized);
}

/**
 * M3: Store encrypted update metadata
 * Algorithm 3: Stores ciphertext (encrypted gradient) for aggregator decryption
 */
export async function submitGradient(input: {
  taskID: string;
  minerAddress: string;
  authenticatedWalletAddress: string;
  minerPublicKey?: string; // Public key used to sign the submission
  scoreCommit: string;
  encryptedHash: string;
  ciphertext: string; // JSON array of EC points ["x_hex,y_hex", ...]
  signedCiphertextConcat?: string;
  signature?: string; // Miner signature for submission verification
}) {
  let normalizedAddress: string;
  let authenticatedAddress: string;
  try {
    normalizedAddress = getAddress(input.minerAddress).toLowerCase();
    authenticatedAddress = getAddress(input.authenticatedWalletAddress).toLowerCase();
  } catch {
    throw new Error("Invalid miner or authenticated wallet address");
  }
  if (normalizedAddress !== authenticatedAddress) {
    throw new Error("Authenticated wallet does not match submitted minerAddress");
  }
  const normalizedPublicKey = input.minerPublicKey?.trim()
    ? normalizeMinerPublicKey(input.minerPublicKey)
    : undefined;

  const task = await prisma.task.findUnique({
    where: { taskID: input.taskID }
  });

  if (!task || task.status !== TaskStatus.OPEN) {
    throw new Error("Task not accepting updates");
  }
  if (task.protocolVersion === "nife_p256_coord_v2") {
    throw new Error("NIFE v2 task rejects legacy nddfe_sparse_v1 submissions");
  }

  if (!normalizedPublicKey) {
    throw new Error("miner_pk (public key) is required for gradient submission");
  }

  if (typeof input.ciphertext !== "string" || !input.ciphertext.trim()) {
    throw new Error("ciphertext is required for gradient submission");
  }
  if (/mockpoint|0xmock/i.test(input.ciphertext)) {
    throw new Error(
      "Invalid ciphertext payload: mock point markers detected. " +
      "Client must submit real NDD-FE ciphertext."
    );
  }
  const ciphertextForSignature = input.signedCiphertextConcat ?? input.ciphertext;
  if (typeof ciphertextForSignature !== "string" || !ciphertextForSignature.trim()) {
    throw new Error("Canonical ciphertext used for miner signature is required");
  }
  const normalizedCiphertext = parseAndValidateSparseCiphertext(ciphertextForSignature);
  const parsedCiphertext = JSON.parse(normalizedCiphertext) as SparseCiphertextPayload;
  const signedCanonicalCiphertext = JSON.stringify(sortJsonKeys(parsedCiphertext));
  if (parsedCiphertext.ctr !== task.currentRound) {
    throw new Error(
      `Stale or mismatched submission counter: expected task round ${task.currentRound}, received ${parsedCiphertext.ctr}`
    );
  }

  const miner = await prisma.miner.findUnique({
    where: {
      taskID_address: {
        taskID: input.taskID,
        address: normalizedAddress
      }
    },
    select: {
      publicKey: true
    }
  });
  if (!miner) {
    throw new Error(`Miner ${normalizedAddress} is not registered for task ${input.taskID}`);
  }

  const unknownRoundLegacySubmission = await prisma.gradient.findFirst({
    where: {
      taskID: input.taskID,
      minerAddress: normalizedAddress,
      round: null,
    },
    select: { id: true },
  });
  if (unknownRoundLegacySubmission) {
    throw new Error(
      "An existing submission has an unknown round; review it before accepting another submission for this task"
    );
  }

  // Enforce one unique keypair per miner and uniqueness across miners in same task.
  const minerRegisteredPk = miner.publicKey
    ? (() => {
        try {
          return normalizeMinerPublicKey(miner.publicKey);
        } catch {
          return miner.publicKey.trim().toLowerCase();
        }
      })()
    : null;

  if (minerRegisteredPk && minerRegisteredPk !== normalizedPublicKey) {
    throw new Error(
      "Submitted miner_pk does not match registered publicKey for this miner. " +
      "Key rotation during a task is not allowed."
    );
  }

  const taskMiners = await prisma.miner.findMany({
    where: {
      taskID: input.taskID,
      address: {
        not: normalizedAddress
      }
    },
    select: {
      address: true,
      publicKey: true
    }
  });
  const duplicateKeyMiner = taskMiners.find((m) => {
    if (!m.publicKey) return false;
    try {
      return normalizeMinerPublicKey(m.publicKey) === normalizedPublicKey;
    } catch {
      return m.publicKey.trim().toLowerCase() === normalizedPublicKey;
    }
  });
  if (duplicateKeyMiner) {
    throw new Error(
      `miner_pk is already used by miner ${duplicateKeyMiner.address} in task ${input.taskID}. ` +
      "Each miner must use a unique keypair."
    );
  }

  if (!input.signature) {
    throw new Error("minerSignature is required for gradient submission");
  }
  const signatureValid = verifyMinerSubmissionSignature({
    taskID: input.taskID,
    ciphertext: signedCanonicalCiphertext,
    scoreCommit: input.scoreCommit,
    minerPk: input.minerPublicKey!,
    registeredMinerPk: miner.publicKey || normalizedPublicKey,
    message: [input.taskID, signedCanonicalCiphertext, input.scoreCommit, input.minerPublicKey!].join("|"),
    signatureHex: input.signature,
  });
  if (!signatureValid) {
    throw new Error("Invalid miner submission signature");
  }

  // Backfill only for legacy rows where publicKey was missing.
  if (!miner.publicKey) {
    await prisma.miner.update({
      where: {
        taskID_address: {
          taskID: input.taskID,
          address: normalizedAddress
        }
      },
      data: {
        publicKey: normalizedPublicKey
      }
    });
  }

  try {
    return await prisma.$transaction(async (tx) => {
      const currentTask = await tx.task.findUnique({
        where: { taskID: input.taskID },
        select: { status: true, currentRound: true },
      });
      if (
        !currentTask ||
        currentTask.status !== TaskStatus.OPEN ||
        currentTask.currentRound !== task.currentRound
      ) {
        throw new Error("Task round changed while submission was being validated");
      }

      return tx.gradient.create({
        data: {
          taskID: input.taskID,
          minerAddress: normalizedAddress,
          round: currentTask.currentRound,
          scoreCommit: input.scoreCommit,
          encryptedHash: input.encryptedHash,
          ciphertext: normalizedCiphertext, // Canonical sparse encrypted gradient payload
          signature: input.signature,
          status: GradientStatus.COMMITTED
        }
      });
    }, { isolationLevel: Prisma.TransactionIsolationLevel.Serializable });
  } catch (error: any) {
    if (error?.code === "P2002") {
      throw new Error("Gradient already submitted by this miner for this task round");
    }
    throw error;
  }
}
