import assert from "node:assert/strict";
import { createPrivateKey, generateKeyPairSync, randomBytes, sign } from "node:crypto";
import express from "express";
import request from "supertest";
import { Wallet } from "ethers";
import { after, test } from "node:test";
import aggregatorRoutes from "../src/api/aggregatorRoutes.js";
import { computeCandidateHashHex } from "../src/crypto/candidateSignature.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const app = express();
app.use(express.json());
app.use("/aggregator", aggregatorRoutes);
app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
  res.status(500).json({ error: err instanceof Error ? err.message : "unknown" });
});

const previousToken = process.env.AGGREGATOR_INTERNAL_TOKEN;
const token = `batch-d-candidate-${randomBytes(32).toString("hex")}`;
process.env.AGGREGATOR_INTERNAL_TOKEN = token;
const taskIds: string[] = [];

const { privateKey, publicKey } = generateKeyPairSync("ec", { namedCurve: "prime256v1" });
const jwk = publicKey.export({ format: "jwk" });
const hex = (value: string) => Buffer.from(value, "base64url").toString("hex");
const aggregatorPK = `${hex(jwk.x!)},${hex(jwk.y!)}`;
const privateJwk = privateKey.export({ format: "jwk" });
const signingKey = createPrivateKey({ key: privateJwk, format: "jwk" });
const selectedWallet = Wallet.createRandom();
const modelLink = "https://models.invalid/candidate.bin";
const modelHash = `0x${"31".repeat(32)}`;
const scoreCommit = "ab".repeat(32);
const accuracy = 0.52123456;

async function createFixture(label: string) {
  const taskID = `batch-d-candidate-${label}-${randomBytes(6).toString("hex")}`;
  taskIds.push(taskID);
  await prisma.task.create({ data: {
    taskID,
    publisher: Wallet.createRandom().address.toLowerCase(),
    commitHash: "synthetic",
    nonceTP: "cd".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600),
    status: "OPEN",
    currentRound: 1,
    aggregatorAddress: selectedWallet.address.toLowerCase(),
  } });
  await prisma.miner.create({ data: {
    taskID,
    address: selectedWallet.address.toLowerCase(),
    publicKey: aggregatorPK,
    proof: "synthetic-proof",
    proofVerified: true,
  } });
  await prisma.gradient.create({ data: {
    taskID,
    minerAddress: selectedWallet.address.toLowerCase(),
    round: 1,
    scoreCommit,
    encryptedHash: "synthetic-hash",
    ciphertext: "{}",
  } });
  return taskID;
}

function candidate(taskID: string, overrides: Record<string, unknown> = {}) {
  const round = Number(overrides.round ?? 1);
  const hashModel = String(overrides.modelHash ?? modelHash);
  const timestamp = 1_800_000_000;
  const miners = (overrides.miners as string[] | undefined) ?? [aggregatorPK];
  const scoreCommits = (overrides.scoreCommits as string[] | undefined) ?? [scoreCommit];
  const hash = computeCandidateHashHex(taskID, round, hashModel, modelLink, accuracy, miners, scoreCommits, aggregatorPK, timestamp);
  const signatureA = sign("sha256", Buffer.from(hash, "hex"), {
    key: signingKey,
    dsaEncoding: "ieee-p1363",
  }).toString("hex");
  return {
    taskID,
    round,
    modelHash: hashModel,
    modelLink,
    accuracy: Math.trunc(accuracy * 1_000_000),
    miners,
    scoreCommits,
    aggregatorPK,
    hash,
    signatureA,
    timestamp,
    modelMetadata: { modelType: "synthetic" },
    ...overrides,
  };
}

async function postCandidate(payload: Record<string, unknown>, auth = true) {
  const req = request(app).post("/aggregator/submit-candidate").send(payload);
  if (auth) req.set("Authorization", `Bearer ${token}`);
  return req;
}

after(async () => {
  for (const taskID of taskIds) {
    await prisma.block.deleteMany({ where: { taskID } });
    await prisma.gradient.deleteMany({ where: { taskID } });
    await prisma.miner.deleteMany({ where: { taskID } });
    await prisma.task.deleteMany({ where: { taskID } });
  }
  if (previousToken === undefined) delete process.env.AGGREGATOR_INTERNAL_TOKEN;
  else process.env.AGGREGATOR_INTERNAL_TOKEN = previousToken;
  await prisma.$disconnect();
});

test("candidate requests authenticate and validate fully before reserving the Block row", async () => {
  assertDisposableTestDatabase();
  const taskID = await createFixture("validate");
  const base = candidate(taskID);

  const noAuth = await postCandidate(base, false);
  assert.equal(noAuth.status, 401);
  const badToken = await request(app).post("/aggregator/submit-candidate").set("Authorization", "Bearer wrong").send(base);
  assert.equal(badToken.status, 401);

  const invalidSignature = await postCandidate({ ...base, signatureA: "00".repeat(64) });
  assert.equal(invalidSignature.status, 401);
  const wrongRound = await postCandidate(candidate(taskID, { round: 2 }));
  assert.equal(wrongRound.status, 409);
  const badParticipant = await postCandidate(candidate(taskID, { miners: ["01,01"] }));
  assert.equal(badParticipant.status, 400);
  const unknownTask = await postCandidate(candidate(`unknown-${randomBytes(5).toString("hex")}`));
  assert.equal(unknownTask.status, 404);

  const wrongAggregatorTask = await createFixture("wrong-aggregator");
  await prisma.task.update({
    where: { taskID: wrongAggregatorTask },
    data: { aggregatorAddress: Wallet.createRandom().address.toLowerCase() },
  });
  const wrongAggregator = await postCandidate(candidate(wrongAggregatorTask));
  assert.equal(wrongAggregator.status, 403);

  const [block, task] = await Promise.all([
    prisma.block.findUnique({ where: { taskID } }),
    prisma.task.findUniqueOrThrow({ where: { taskID } }),
  ]);
  assert.equal(block, null);
  assert.equal(task.status, "OPEN");
});

test("valid selected-aggregator candidate is accepted idempotently; a different valid candidate conflicts", async () => {
  assertDisposableTestDatabase();
  const taskID = await createFixture("valid");
  const valid = candidate(taskID);
  const first = await postCandidate(valid);
  assert.equal(first.status, 200, JSON.stringify(first.body));
  const duplicate = await postCandidate(valid);
  assert.equal(duplicate.status, 200, JSON.stringify(duplicate.body));
  assert.equal(await prisma.block.count({ where: { taskID } }), 1);

  const differentValid = candidate(taskID, { modelHash: `0x${"32".repeat(32)}` });
  const conflict = await postCandidate(differentValid);
  assert.equal(conflict.status, 409);
  const block = await prisma.block.findUniqueOrThrow({ where: { taskID } });
  assert.equal(block.modelHash, modelHash);

  const concurrentTask = await createFixture("concurrent-identical");
  const sameCandidate = candidate(concurrentTask);
  const [left, right] = await Promise.all([
    postCandidate(sameCandidate),
    postCandidate(sameCandidate),
  ]);
  assert.deepEqual([left.status, right.status].sort(), [200, 200]);
  assert.equal(await prisma.block.count({ where: { taskID: concurrentTask } }), 1);
});

test("concurrent invalid submission cannot reserve the candidate slot ahead of a valid selected-aggregator request", async () => {
  assertDisposableTestDatabase();
  const taskID = await createFixture("race");
  const valid = candidate(taskID);
  const invalid = { ...valid, signatureA: "00".repeat(64) };
  const [invalidResponse, validResponse] = await Promise.all([
    postCandidate(invalid),
    postCandidate(valid),
  ]);
  assert.equal(invalidResponse.status, 401);
  assert.equal(validResponse.status, 200, JSON.stringify(validResponse.body));
  const block = await prisma.block.findUniqueOrThrow({ where: { taskID } });
  assert.equal(block.candidateHash, valid.hash);
  assert.equal((await prisma.task.findUniqueOrThrow({ where: { taskID } })).status, "AGGREGATING");
});
