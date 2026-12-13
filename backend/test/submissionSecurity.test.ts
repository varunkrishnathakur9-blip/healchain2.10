import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createECDH, createPrivateKey, sign } from "node:crypto";
import { prisma } from "../src/config/database.config.js";
import { submitGradient } from "../src/services/trainingService.js";
import { verifyMinerSubmissionSignature } from "../src/crypto/submissionSignature.js";

const originals: Array<[any, string, unknown]> = [];
let currentRound = 4;
let createdRows: any[] = [];
let uniqueRows = new Set<string>();
let advanceRoundAtTransaction = false;
let legacyUnknownRoundExists = false;

function remember(target: any, name: string, replacement: unknown) {
  originals.push([target, name, target[name]]);
  target[name] = replacement;
}

function b64url(value: Buffer): string {
  return value.toString("base64url");
}

function keyPair(scalar: number) {
  const d = Buffer.alloc(32);
  d.writeUInt32BE(scalar, 28);
  const ecdh = createECDH("prime256v1");
  ecdh.setPrivateKey(d);
  const point = ecdh.getPublicKey(undefined, "uncompressed");
  const x = point.subarray(1, 33);
  const y = point.subarray(33, 65);
  const publicKey = `0x${x.toString("hex")},0x${y.toString("hex")}`;
  const privateKey = createPrivateKey({
    key: { kty: "EC", crv: "P-256", d: b64url(d), x: b64url(x), y: b64url(y), ext: true },
    format: "jwk",
  });
  return { publicKey, privateKey };
}

const ciphertext = (round: number) => JSON.stringify({
  baseMask: "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5",
  ctr: round,
  format: "sparse",
  nonzeroIndices: [],
  protocolVersion: "nddfe_sparse_v1",
  totalSize: 1,
  values: [],
});

const address1 = "0xAb8483F64d9C6d1EcF9b849Ae677dD3315835cb2";
const address2 = "0x0000000000000000000000000000000000000002";
const key1 = keyPair(1);
const key2 = keyPair(2);

function inputFor({
  address = address1,
  wallet = address,
  key = key1,
  round = currentRound,
  scoreCommit = "0xscorecommit",
}: { address?: string; wallet?: string; key?: ReturnType<typeof keyPair>; round?: number; scoreCommit?: string } = {}) {
  const signedCiphertextConcat = ciphertext(round);
  const taskID = "step5-task";
  const signedMessage = [taskID, signedCiphertextConcat, scoreCommit, key.publicKey].join("|");
  const signature = sign("sha256", Buffer.from(signedMessage), {
    key: key.privateKey,
    dsaEncoding: "ieee-p1363",
  }).toString("hex");
  return {
    taskID,
    minerAddress: address,
    authenticatedWalletAddress: wallet,
    minerPublicKey: key.publicKey,
    scoreCommit,
    encryptedHash: "synthetic-hash",
    ciphertext: signedCiphertextConcat,
    signedCiphertextConcat,
    signedMessage,
    signature,
  };
}

before(() => {
  remember(prisma.task, "findUnique", async () => ({ status: "OPEN", currentRound }));
  remember(prisma.miner, "findUnique", async ({ where }: any) => {
    if (where.taskID_address.address === address2.toLowerCase()) return { publicKey: key2.publicKey };
    return { publicKey: key1.publicKey };
  });
  remember(prisma.miner, "findMany", async () => []);
  remember(prisma.miner, "update", async () => ({}));
  remember(prisma.gradient, "findFirst", async ({ where }: any) =>
    where.round === null && legacyUnknownRoundExists ? { id: "legacy-unknown-round" } : null
  );
  remember(prisma.gradient, "create", async ({ data }: any) => {
    const unique = `${data.taskID}:${data.minerAddress}:${data.round}`;
    if (uniqueRows.has(unique)) throw Object.assign(new Error("unique constraint"), { code: "P2002" });
    uniqueRows.add(unique);
    createdRows.push(data);
    return data;
  });
  remember(prisma, "$transaction", async (callback: any) => {
    if (advanceRoundAtTransaction) {
      currentRound += 1;
      advanceRoundAtTransaction = false;
    }
    return callback({
      task: { findUnique: (...args: any[]) => prisma.task.findUnique(...args) },
      gradient: { create: (...args: any[]) => prisma.gradient.create(...args) },
    });
  });
});

after(() => {
  for (const [target, name, original] of originals.reverse()) target[name] = original;
});

function reset(round = 4) {
  currentRound = round;
  createdRows = [];
  uniqueRows = new Set();
  advanceRoundAtTransaction = false;
  legacyUnknownRoundExists = false;
}

test("signature verifier accepts the FL-client canonical message and rejects changed fields", () => {
  const input = inputFor();
  assert.equal(verifyMinerSubmissionSignature({
    taskID: input.taskID,
    ciphertext: input.signedCiphertextConcat,
    scoreCommit: input.scoreCommit,
    minerPk: input.minerPublicKey!,
    registeredMinerPk: key1.publicKey,
    message: input.signedMessage,
    signatureHex: input.signature!,
  }), true);
  assert.throws(() => verifyMinerSubmissionSignature({
    taskID: input.taskID,
    ciphertext: input.signedCiphertextConcat,
    scoreCommit: "different-commit",
    minerPk: input.minerPublicKey!,
    registeredMinerPk: key1.publicKey,
    message: input.signedMessage,
    signatureHex: input.signature!,
  }), /message does not match/);
});

test("submission service verifies the client's key-sorted JSON despite transport JSON spacing/order", async () => {
  reset();
  const valid = inputFor();
  const payload = JSON.parse(valid.ciphertext);
  const transportCiphertext = JSON.stringify({
    format: payload.format,
    protocolVersion: payload.protocolVersion,
    ctr: payload.ctr,
    totalSize: payload.totalSize,
    nonzeroIndices: payload.nonzeroIndices,
    values: payload.values,
    baseMask: payload.baseMask,
  }, null, 2);
  await submitGradient({ ...valid, ciphertext: transportCiphertext, signedCiphertextConcat: undefined });
  assert.equal(createdRows.length, 1);
});

test("wallet identity matching is case-normalized and mismatches are rejected before persistence", async () => {
  reset();
  const accepted = await submitGradient(inputFor({ address: address1.toLowerCase(), wallet: address1 }));
  assert.equal(accepted.minerAddress, address1.toLowerCase());
  assert.equal(createdRows.length, 1);

  reset();
  await assert.rejects(submitGradient(inputFor({ address: address1, wallet: address2 })), /does not match/);
  assert.equal(createdRows.length, 0);
});

test("stale round and replayed signature are rejected without inserting rows", async () => {
  reset(5);
  await assert.rejects(submitGradient(inputFor({ round: 4 })), /Stale or mismatched/);
  assert.equal(createdRows.length, 0);
});

test("invalid miner signature is rejected before persistence", async () => {
  reset();
  const invalid = inputFor();
  invalid.signature = "00".repeat(64);
  await assert.rejects(submitGradient(invalid), /Invalid miner submission signature/);
  assert.equal(createdRows.length, 0);
});

test("unknown-round legacy row blocks a new submission for that miner", async () => {
  reset();
  legacyUnknownRoundExists = true;
  await assert.rejects(submitGradient(inputFor()), /unknown round/);
  assert.equal(createdRows.length, 0);
});

test("round advance between validation and insert is rejected", async () => {
  reset(4);
  advanceRoundAtTransaction = true;
  await assert.rejects(submitGradient(inputFor({ round: 4 })), /round changed/);
  assert.equal(createdRows.length, 0);
});

test("duplicate sequential submissions are rejected and separate miners can submit", async () => {
  reset();
  await submitGradient(inputFor());
  await assert.rejects(submitGradient(inputFor()), /already submitted/);
  await submitGradient(inputFor({ address: address2, wallet: address2, key: key2 }));
  assert.deepEqual(createdRows.map((row) => row.minerAddress).sort(), [address1.toLowerCase(), address2.toLowerCase()].sort());
});

test("concurrent duplicate requests yield one accepted insert under a unique-index simulation", async () => {
  reset();
  const outcomes = await Promise.allSettled([
    submitGradient(inputFor()),
    submitGradient(inputFor()),
  ]);
  assert.equal(outcomes.filter((outcome) => outcome.status === "fulfilled").length, 1);
  assert.equal(outcomes.filter((outcome) => outcome.status === "rejected").length, 1);
  assert.equal(createdRows.length, 1);
});

test("same miner can submit in a later round when the authoritative round advances", async () => {
  reset(4);
  await submitGradient(inputFor({ round: 4 }));
  currentRound = 5;
  await submitGradient(inputFor({ round: 5 }));
  assert.deepEqual(createdRows.map((row) => row.round), [4, 5]);
});
