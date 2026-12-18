import { createHash } from "node:crypto";
import { Prisma, TaskStatus, GradientStatus } from "@prisma/client";
import { JsonRpcProvider, verifyMessage } from "ethers";
import { prisma } from "../config/database.config.js";
import { env } from "../config/env.js";
import { normalizeWalletAddress } from "../middleware/auth.js";
import { normalizeMinerPublicKey, normalizeMinerPublicKeyIdentity } from "../utils/publicKey.js";
import {
  canonicalNifeV2Json, nifeV2Sha256, sameP256Identity,
  verifyNifeV2ManifestSignature,
} from "../crypto/nifeV2.js";

const V2 = "nife_p256_coord_v2";
const HEX_32 = /^[0-9a-f]{64}$/;

function plainObject(value: unknown): value is Record<string, any> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function withoutDescriptorAuthFields(descriptor: Record<string, any>) {
  const { descriptorHash: _hash, authoritySignature: _signature, ...body } = descriptor;
  return body;
}

function hashCanonical(value: unknown): string {
  return createHash("sha256").update(canonicalNifeV2Json(value), "utf8").digest("hex");
}

function rejectLegacyFields(value: unknown): void {
  if (Array.isArray(value)) return value.forEach(rejectLegacyFields);
  if (!plainObject(value)) return;
  for (const [key, child] of Object.entries(value)) {
    if (["baseMask", "base_mask", "skFE", "functionalKey"].includes(key)) {
      throw new Error("Legacy baseMask/skFE fields are forbidden in NIFE v2 records");
    }
    rejectLegacyFields(child);
  }
}

export async function storeAuthorizedNifeV2Session(descriptor: unknown) {
  if (!plainObject(descriptor) || descriptor.protocolVersion !== V2) {
    throw new Error("A complete nife_p256_coord_v2 descriptor is required");
  }
  rejectLegacyFields(descriptor);
  const taskID = String(descriptor.taskID ?? "");
  const round = descriptor.round;
  const incentiveVersion = descriptor.incentiveVersion ?? 1;
  if (incentiveVersion !== 1 && incentiveVersion !== 2) throw new Error("Unsupported incentiveVersion");
  if (!taskID || !Number.isSafeInteger(round) || round < 1) throw new Error("Invalid v2 task or round");
  const descriptorBody = withoutDescriptorAuthFields(descriptor);
  const expectedHash = hashCanonical(descriptorBody);
  if (descriptor.descriptorHash !== expectedHash ||
      !verifyNifeV2ManifestSignature(
        String(descriptor.publisherP256PublicKey ?? ""), descriptorBody,
        String(descriptor.authoritySignature ?? ""),
      )) {
    throw new Error("Publisher-authorized NIFE v2 descriptor signature/hash is invalid");
  }
  if (descriptor.maxWeightSum > 25 || descriptor.minCoordinateContributors < 2 ||
      descriptor.quantizationScale !== 1_000_000 || descriptor.maxQuantizedAbs !== 10_000_000_000) {
    throw new Error("NIFE v2 session exceeds the supported threshold, quantization or BSGS policy");
  }

  return prisma.$transaction(async (tx) => {
    const task = await tx.task.findUnique({
      where: { taskID },
      include: { miners: { where: { proofVerified: true }, select: { address: true, publicKey: true } } },
    });
    if (!task) throw new Error("Task not found");
    if (task.protocolVersion !== V2) throw new Error("Task is not configured for NIFE v2");
    if (task.incentiveVersion !== incentiveVersion) throw new Error("Descriptor incentiveVersion differs from the task configuration");
    if (task.status !== TaskStatus.OPEN || task.currentRound !== round) throw new Error("Task is not open for this v2 round");
    if (!task.aggregatorAddress || normalizeWalletAddress(task.aggregatorAddress) !== normalizeWalletAddress(descriptor.aggregatorAddress)) {
      throw new Error("Descriptor aggregator does not match the selected task aggregator");
    }
    if (normalizeWalletAddress(task.publisher) !== normalizeWalletAddress(descriptor.publisher)) {
      throw new Error("Descriptor publisher does not match the task publisher");
    }
    if (!task.publisherPublicKey || !sameP256Identity(task.publisherPublicKey, descriptor.publisherP256PublicKey)) {
      throw new Error("Descriptor publisher P-256 key does not match the task enrollment key");
    }
    const modelDimension = descriptor.totalSize;
    if (!Number.isSafeInteger(modelDimension) || modelDimension < 1 || modelDimension > 10_000_000) {
      throw new Error("Descriptor model dimension is outside the supported limit");
    }
    const expectedParticipants = task.miners
      .filter((miner) => miner.publicKey)
      .map((miner) => ({
        address: normalizeWalletAddress(miner.address),
        nifePublicKey: normalizeMinerPublicKeyIdentity(miner.publicKey!),
      }))
      .sort((a, b) => a.address.localeCompare(b.address));
    const supplied = descriptor.participants;
    if (!Array.isArray(supplied) || supplied.length !== expectedParticipants.length || supplied.length < task.minMiners) {
      throw new Error("Descriptor participant roster differs from the verified task roster");
    }
    if (incentiveVersion === 2) {
      if (supplied.length > 64) throw new Error("incentiveVersion 2 supports at most 64 accepted participants");
      if (!env.REWARD_CONTRACT_ADDRESS || normalizeWalletAddress(String(descriptor.commitmentContractAddress ?? "")) !== normalizeWalletAddress(env.REWARD_CONTRACT_ADDRESS)) {
        throw new Error("incentive v2 commitmentContractAddress must match REWARD_CONTRACT_ADDRESS");
      }
      const chainId = descriptor.chainId;
      if (!Number.isSafeInteger(chainId) || chainId <= 0) throw new Error("incentive v2 descriptor chainId is invalid");
      const network = await new JsonRpcProvider(env.RPC_URL).getNetwork();
      if (network.chainId !== BigInt(chainId)) throw new Error("incentive v2 descriptor chainId differs from the backend chain");
    }
    const roster = supplied.map((participant: any) => ({
      address: normalizeWalletAddress(String(participant.address)),
      nifePublicKey: normalizeMinerPublicKeyIdentity(String(participant.nifePublicKey)),
      weight: participant.weight,
    }));
    roster.sort((a, b) => a.address.localeCompare(b.address));
    for (let index = 0; index < roster.length; index++) {
      if (roster[index].address !== expectedParticipants[index].address ||
          !sameP256Identity(roster[index].nifePublicKey, expectedParticipants[index].nifePublicKey) ||
          !Number.isSafeInteger(roster[index].weight) || roster[index].weight <= 0) {
        throw new Error("Descriptor contains an unverified miner, key or weight");
      }
    }
    if (hashCanonical(roster) !== descriptor.participantSetHash) {
      throw new Error("Descriptor participantSetHash does not match its canonical roster");
    }
    const sumWeight = roster.reduce((sum, participant) => sum + participant.weight, 0);
    if (sumWeight > descriptor.maxWeightSum || BigInt(2 * sumWeight * descriptor.maxQuantizedAbs) >= BigInt("0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551")) {
      throw new Error("Descriptor weight sum exceeds the configured safe recovery interval");
    }
    if (!Array.isArray(descriptor.weights) && !plainObject(descriptor.weights)) throw new Error("Descriptor weights are malformed");
    const weightMap = Object.fromEntries(roster.map((participant) => [participant.address, participant.weight]));
    const suppliedWeights: Record<string, number> = {};
    for (const [address, weight] of Object.entries(descriptor.weights)) {
      const normalized = normalizeWalletAddress(address);
      if (suppliedWeights[normalized] !== undefined) throw new Error("Descriptor weights contain duplicate normalized addresses");
      suppliedWeights[normalized] = Number(weight);
    }
    if (canonicalNifeV2Json(suppliedWeights) !== canonicalNifeV2Json(weightMap)) throw new Error("Descriptor weight map differs from participant weights");
    const sessionID = String(descriptor.sessionID ?? "").replaceAll("-", "").toLowerCase();
    if (!/^[0-9a-f]{32}$/.test(sessionID)) throw new Error("Descriptor sessionID must be a UUID");
    const descriptorCanonical = { ...descriptorBody, sessionID };
    if (hashCanonical(descriptorCanonical) !== descriptor.descriptorHash) throw new Error("Descriptor sessionID is not canonical");
    const authenticatedDescriptor = {
      ...descriptorCanonical,
      descriptorHash: expectedHash,
      authoritySignature: String(descriptor.authoritySignature),
    };

    const existing = await tx.nifeV2Session.findFirst({ where: { taskID, round } });
    if (existing) {
      if (existing.sessionID === sessionID && existing.descriptorHash === descriptor.descriptorHash) return existing;
      throw new Error("A different NIFE v2 session is already authorized for this task round");
    }
    return tx.nifeV2Session.create({
      data: { taskID, round, sessionID, descriptor: authenticatedDescriptor as Prisma.InputJsonValue,
        descriptorHash: expectedHash, status: "AUTHORIZED" },
    });
  }, { isolationLevel: Prisma.TransactionIsolationLevel.Serializable });
}

export async function submitNifeV2Gradient(input: {
  taskID: string; minerAddress: string; authenticatedWalletAddress: string;
  minerPublicKey: string; scoreCommit: string; encryptedHash: string;
  protocolVersion: string; round: number; sessionID: string; ctr: number;
  totalSize: number; nonzeroIndices: number[]; payloadHash: string; envelopeHash: string;
  descriptorHash: string; signedManifest: Record<string, any>; minerSignature: string;
  envelope: Record<string, any>;
}) {
  const address = normalizeWalletAddress(input.minerAddress);
  if (normalizeWalletAddress(input.authenticatedWalletAddress) !== address) throw new Error("Authenticated wallet does not match submitted minerAddress");
  if (input.protocolVersion !== V2) throw new Error("NIFE v2 submissions require the explicit v2 protocol identifier");
  if (!Number.isSafeInteger(input.round) || !Number.isSafeInteger(input.ctr) || input.ctr < 0 ||
      !Number.isSafeInteger(input.totalSize) || input.totalSize < 1) throw new Error("Invalid NIFE v2 round, counter or dimension");
  if (!Array.isArray(input.nonzeroIndices) || input.nonzeroIndices.length === 0 ||
      input.nonzeroIndices.some((index, position) => !Number.isSafeInteger(index) || index < 0 || index >= input.totalSize || (position > 0 && input.nonzeroIndices[position - 1] >= index))) {
    throw new Error("NIFE v2 coordinate indices must be sorted, unique and within the vector dimension");
  }
  if (!HEX_32.test(input.payloadHash) || !HEX_32.test(input.envelopeHash) || input.encryptedHash !== input.envelopeHash) {
    throw new Error("NIFE v2 envelope hashes are invalid");
  }
  rejectLegacyFields(input.envelope);
  const actualEnvelopeHash = hashCanonical(input.envelope);
  if (actualEnvelopeHash !== input.envelopeHash) throw new Error("Opaque envelope hash does not match the submitted envelope");
  const envelope = input.envelope;
  if (envelope.protocolVersion !== V2 || envelope.taskID !== input.taskID || envelope.round !== input.round ||
      envelope.sessionID !== input.sessionID || envelope.minerAddress !== address || envelope.ctr !== input.ctr ||
      envelope.totalSize !== input.totalSize || envelope.quantizationScale !== 1_000_000 ||
      canonicalNifeV2Json(envelope.nonzeroIndices) !== canonicalNifeV2Json(input.nonzeroIndices) ||
      envelope.payloadHash !== input.payloadHash) throw new Error("NIFE v2 envelope metadata differs from the signed submission");
  if (typeof input.scoreCommit !== "string" || !input.scoreCommit || !plainObject(input.signedManifest)) throw new Error("NIFE v2 signed metadata is incomplete");

  return prisma.$transaction(async (tx) => {
    const task = await tx.task.findUnique({ where: { taskID: input.taskID } });
    if (!task || task.protocolVersion !== V2 || task.status !== TaskStatus.OPEN || task.currentRound !== input.round) throw new Error("Task is not accepting NIFE v2 submissions for this round");
    const session = await tx.nifeV2Session.findFirst({ where: { taskID: input.taskID, round: input.round } });
    if (!session || session.status !== "AUTHORIZED" || session.sessionID !== input.sessionID || session.descriptorHash !== input.descriptorHash) throw new Error("No matching authorized NIFE v2 session exists");
    const descriptor = session.descriptor as any;
    const incentiveVersion = descriptor.incentiveVersion ?? 1;
    if (task.incentiveVersion !== incentiveVersion) throw new Error("Submission incentiveVersion differs from the task");
    if (Date.now() >= Number(descriptor.submissionDeadline) * 1000) throw new Error("NIFE v2 submission window is closed");
    const participant = (descriptor.participants as any[]).find((item) => normalizeWalletAddress(item.address) === address);
    if (!participant) throw new Error("Miner is not in the authorized NIFE v2 session roster");
    const miner = await tx.miner.findUnique({ where: { taskID_address: { taskID: input.taskID, address } } });
    if (!miner || !miner.proofVerified || !miner.publicKey || !sameP256Identity(miner.publicKey, input.minerPublicKey) ||
        !sameP256Identity(participant.nifePublicKey, input.minerPublicKey)) throw new Error("Submitted miner key is not the verified session key");

    const manifest = input.signedManifest;
    const expected = {
      protocolVersion: V2, taskID: input.taskID, round: input.round, sessionID: input.sessionID,
      minerAddress: address, minerPublicKey: normalizeMinerPublicKey(input.minerPublicKey),
      ctr: input.ctr, totalSize: input.totalSize, quantizationScale: 1_000_000,
      nonzeroIndices: input.nonzeroIndices, scoreCommit: input.scoreCommit,
      weight: participant.weight, payloadHash: input.payloadHash,
      envelopeHash: input.envelopeHash, descriptorHash: input.descriptorHash,
    };
    if (incentiveVersion === 2) {
      if (!/^(?:0x)?[0-9a-fA-F]{64}$/.test(input.scoreCommit)) throw new Error("Incentive v2 score commitment must be bytes32 hex");
      Object.assign(expected, {
        incentiveVersion: 2,
        commitmentChainId: descriptor.chainId,
        commitmentContractAddress: String(descriptor.commitmentContractAddress).toLowerCase(),
      });
    }
    if (canonicalNifeV2Json(manifest) !== canonicalNifeV2Json(expected) ||
        !verifyNifeV2ManifestSignature(input.minerPublicKey, manifest, input.minerSignature)) {
      throw new Error("Miner NIFE v2 manifest signature or fields are invalid");
    }
    if (input.totalSize !== descriptor.totalSize || input.sessionID !== descriptor.sessionID || input.descriptorHash !== session.descriptorHash) throw new Error("Submission does not match the authorized session descriptor");

    const ciphertext = canonicalNifeV2Json({
      protocolVersion: V2, sessionID: input.sessionID, signedManifest: manifest,
      minerSignature: input.minerSignature, envelope: input.envelope,
    });
    const created = await tx.nifeV2Submission.create({
      data: {
        taskID: input.taskID, round: input.round, sessionID: input.sessionID,
        minerAddress: address, counter: BigInt(input.ctr),
        manifest: manifest as Prisma.InputJsonValue, envelope: input.envelope as Prisma.InputJsonValue,
        signature: input.minerSignature, scoreCommit: input.scoreCommit,
        payloadHash: input.payloadHash, envelopeHash: input.envelopeHash,
      },
    });
    await tx.gradient.create({
      data: {
        taskID: input.taskID, minerAddress: address, round: input.round,
        scoreCommit: input.scoreCommit, encryptedHash: input.encryptedHash,
        ciphertext, signature: input.minerSignature, status: GradientStatus.COMMITTED,
      },
    });
    return created;
  }, { isolationLevel: Prisma.TransactionIsolationLevel.Serializable }).catch((error: any) => {
    if (error?.code === "P2002") throw new Error("Miner already submitted for this task round");
    throw error;
  });
}

export async function getNifeV2Session(taskID: string, callerAddress: string) {
  const task = await prisma.task.findUnique({ where: { taskID } });
  if (!task) throw new Error("Task not found");
  if (task.protocolVersion !== V2) throw new Error("Task is not configured for NIFE v2");
  if (!task.aggregatorAddress || normalizeWalletAddress(task.aggregatorAddress) !== normalizeWalletAddress(callerAddress)) throw new Error("Only the selected aggregator may retrieve this NIFE v2 session");
  const session = await prisma.nifeV2Session.findFirst({ where: { taskID, round: task.currentRound } });
  if (!session) throw new Error("No authorized NIFE v2 session exists for the current round");
  let functionalKeyEnvelope: Record<string, any> | null = null;
  if (session.functionalKeyEnvelope) {
    try {
      const parsed = JSON.parse(session.functionalKeyEnvelope);
      if (!plainObject(parsed)) throw new Error("stored envelope is not an object");
      functionalKeyEnvelope = parsed;
    } catch {
      throw new Error("Stored NIFE v2 functional-key envelope is malformed");
    }
  }
  return { descriptor: session.descriptor, status: session.status, finalManifest: session.finalManifest,
    finalManifestHash: session.finalManifestHash, functionalKeyEnvelope };
}

export async function getNifeV2Submissions(taskID: string, callerAddress: string) {
  const task = await prisma.task.findUnique({ where: { taskID } });
  if (!task) throw new Error("Task not found");
  if (!task.aggregatorAddress || normalizeWalletAddress(task.aggregatorAddress) !== normalizeWalletAddress(callerAddress)) throw new Error("Only the selected aggregator may retrieve NIFE v2 submissions");
  return prisma.nifeV2Submission.findMany({
    where: { taskID, round: task.currentRound }, orderBy: { createdAt: "asc" },
  });
}

export async function storeNifeV2Finalization(input: {
  taskID: string; callerAddress: string; sessionID: string;
  finalManifest: Record<string, any>; aggregatorSignature: string;
  publisherApproval?: string;
  functionalKeyEnvelope: Record<string, any>;
}) {
  return prisma.$transaction(async (tx) => {
    const task = await tx.task.findUnique({ where: { taskID: input.taskID } });
    if (!task || !task.aggregatorAddress || normalizeWalletAddress(task.aggregatorAddress) !== normalizeWalletAddress(input.callerAddress)) throw new Error("Only the selected aggregator may finalize NIFE v2");
    const session = await tx.nifeV2Session.findFirst({ where: { taskID: input.taskID, round: task.currentRound } });
    if (!session || session.sessionID !== input.sessionID) throw new Error("NIFE v2 session is missing or stale");
    const descriptor = session.descriptor as any;
    const incentiveVersion = descriptor.incentiveVersion ?? 1;
    const envelope = input.functionalKeyEnvelope;
    const aad = envelope?.associatedData;
    const finalManifestHash = hashCanonical(input.finalManifest);
    const manifest = input.finalManifest;
    if (manifest.protocolVersion !== V2 || manifest.taskID !== input.taskID ||
        manifest.round !== task.currentRound || manifest.sessionID !== input.sessionID ||
        manifest.descriptorHash !== session.descriptorHash ||
        normalizeWalletAddress(manifest.aggregatorAddress) !== normalizeWalletAddress(task.aggregatorAddress)) {
      throw new Error("Final manifest does not match the authorized task/session/aggregator");
    }
    if (task.incentiveVersion !== incentiveVersion) throw new Error("Finalization incentiveVersion differs from the task");
    if (incentiveVersion === 2) {
      const approvalMessage = {
        domain: "HealChain NIFE v2 publisher final-manifest approval",
        manifest: input.finalManifest,
      };
      if (!input.publisherApproval || !verifyNifeV2ManifestSignature(
        String(descriptor.publisherP256PublicKey ?? ""), approvalMessage, input.publisherApproval,
      )) throw new Error("Publisher did not approve this exact incentive v2 accepted set");
      if (!Array.isArray(manifest.submissions) || manifest.submissions.length > 64) {
        throw new Error("Incentive v2 accepted set exceeds the 64-participant contract limit");
      }
    }
    const stored = await tx.nifeV2Submission.findMany({
      where: { taskID: input.taskID, round: task.currentRound, sessionID: input.sessionID },
      select: { minerAddress: true, manifest: true, envelopeHash: true },
      orderBy: { minerAddress: "asc" },
    });
    const storedEntries = stored.map((row) => {
      const signed = row.manifest as Record<string, any>;
      return {
        minerAddress: normalizeWalletAddress(row.minerAddress),
        signedManifestHash: hashCanonical(signed),
        envelopeHash: row.envelopeHash,
        weight: signed.weight,
        ctr: signed.ctr,
        nonzeroIndices: signed.nonzeroIndices,
      };
    }).sort((a, b) => a.minerAddress.localeCompare(b.minerAddress));
    const finalEntries = Array.isArray(manifest.submissions) ? manifest.submissions : null;
    if (!finalEntries || canonicalNifeV2Json(finalEntries) !== canonicalNifeV2Json(storedEntries)) {
      throw new Error("Final accepted-set manifest does not match the stored signed submissions");
    }
    const aggregatorMessage = `HealChain NIFE v2 final accepted-set manifest\n${finalManifestHash}`;
    let signedAggregator: string;
    try { signedAggregator = normalizeWalletAddress(verifyMessage(aggregatorMessage, input.aggregatorSignature)); }
    catch { throw new Error("Final manifest aggregator signature is invalid"); }
    if (signedAggregator !== normalizeWalletAddress(task.aggregatorAddress)) throw new Error("Final manifest was not signed by the selected aggregator");
    if (!plainObject(aad) || envelope.purpose !== "functional-key" || aad.protocolVersion !== V2 ||
        aad.taskID !== input.taskID || aad.round !== task.currentRound || aad.sessionID !== input.sessionID ||
        aad.recipient !== normalizeWalletAddress(task.aggregatorAddress) || aad.finalManifestHash !== finalManifestHash ||
        !HEX_32.test(finalManifestHash)) throw new Error("Functional-key envelope is not bound to this task/session/manifest/recipient");
    const existing = session.finalManifestHash;
    if (existing && existing !== finalManifestHash) throw new Error("A different final manifest was already committed for this session");
    if (existing === finalManifestHash && session.functionalKeyEnvelope) {
      if (incentiveVersion === 2 && session.finalManifestApproval !== input.publisherApproval) {
        throw new Error("Publisher approval differs from the stored accepted-set approval");
      }
      return session;
    }
    return tx.nifeV2Session.update({
      where: { id: session.id },
      data: {
        finalManifestHash, finalManifest: input.finalManifest as Prisma.InputJsonValue,
        finalManifestApproval: input.publisherApproval ?? null,
        functionalKeyEnvelope: canonicalNifeV2Json(envelope), status: "KEYS_RELEASED",
      },
    });
  }, { isolationLevel: Prisma.TransactionIsolationLevel.Serializable });
}
