import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import express from "express";
import request from "supertest";
import { Wallet } from "ethers";
import { after, before, test } from "node:test";
import authRoutes from "../src/api/authRoutes.js";
import aggregatorRoutes from "../src/api/aggregatorRoutes.js";
import { buildWalletAuthMessage, hashWalletAuthNonce } from "../src/middleware/auth.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const app = express();
app.use(express.json());
app.use("/auth", authRoutes);
app.use("/aggregator", aggregatorRoutes);
const taskIds: string[] = [];

async function makeTask(aggregator: Wallet, taskID = `batchB-reset-${randomBytes(8).toString("hex")}`) {
  taskIds.push(taskID);
  await prisma.task.create({ data: {
    taskID, publisher: aggregator.address.toLowerCase(), commitHash: "synthetic", nonceTP: "00".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600), status: "OPEN", currentRound: 1,
    aggregatorAddress: aggregator.address.toLowerCase(),
  } });
  return taskID;
}

const resource = (taskID: string, round: number) => `${taskID}:round:${round}`;

async function proof(wallet: Wallet, taskID: string, round = 1) {
  const response = await request(app).post("/auth/nonce").send({
    address: wallet.address, action: "aggregator.reset-round", resource: resource(taskID, round),
  });
  assert.equal(response.status, 201, JSON.stringify(response.body));
  const message = response.body.message as string;
  return { address: wallet.address, message, signature: await wallet.signMessage(message), expectedRound: round };
}

before(async () => {
  assertDisposableTestDatabase();
});

after(async () => {
  for (const taskID of taskIds) {
    await prisma.gradient.deleteMany({ where: { taskID } });
    await prisma.miner.deleteMany({ where: { taskID } });
    await prisma.task.deleteMany({ where: { taskID } });
  }
  await prisma.walletAuthNonce.deleteMany({ where: { resource: { contains: "batchB-reset-" } } });
  await prisma.$disconnect();
});

test("round reset rejects missing/invalid authentication, wrong task scope, expired and replayed nonces", async () => {
  const selected = Wallet.createRandom();
  const taskID = await makeTask(selected);
  assert.equal((await request(app).post(`/aggregator/${taskID}/reset-round`).send({ expectedRound: 1 })).status, 401);

  const badSignature = await proof(selected, taskID);
  assert.equal((await request(app).post(`/aggregator/${taskID}/reset-round`).send({ ...badSignature, signature: "0x00" })).status, 401);

  const wrongScope = await proof(selected, `${taskID}-other`);
  assert.equal((await request(app).post(`/aggregator/${taskID}/reset-round`).send(wrongScope)).status, 401);

  const nonce = randomBytes(32).toString("hex");
  const expiredMessage = buildWalletAuthMessage(selected.address.toLowerCase(), "aggregator.reset-round", resource(taskID, 1), nonce);
  await prisma.walletAuthNonce.create({ data: {
    nonceHash: hashWalletAuthNonce(nonce), address: selected.address.toLowerCase(),
    action: "aggregator.reset-round", resource: resource(taskID, 1), expiresAt: new Date(Date.now() - 1000),
  } });
  const expired = { address: selected.address, message: expiredMessage, signature: await selected.signMessage(expiredMessage), expectedRound: 1 };
  assert.equal((await request(app).post(`/aggregator/${taskID}/reset-round`).send(expired)).status, 401);

  const valid = await proof(selected, taskID);
  const first = await request(app).post(`/aggregator/${taskID}/reset-round`).send(valid);
  assert.equal(first.status, 200, JSON.stringify(first.body));
  assert.equal(first.body.currentRound, 2);
  assert.equal((await request(app).post(`/aggregator/${taskID}/reset-round`).send(valid)).status, 401);
});

test("only the selected aggregator can reset and concurrent resets advance one round once", async () => {
  const selected = Wallet.createRandom();
  const outsider = Wallet.createRandom();
  const taskID = await makeTask(selected);
  const outsiderProof = await proof(outsider, taskID);
  assert.equal((await request(app).post(`/aggregator/${taskID}/reset-round`).send(outsiderProof)).status, 403);
  assert.equal((await prisma.task.findUniqueOrThrow({ where: { taskID } })).currentRound, 1);

  const [proofA, proofB] = await Promise.all([proof(selected, taskID), proof(selected, taskID)]);
  const responses = await Promise.all([
    request(app).post(`/aggregator/${taskID}/reset-round`).send(proofA),
    request(app).post(`/aggregator/${taskID}/reset-round`).send(proofB),
  ]);
  assert.deepEqual(responses.map((response) => response.status).sort(), [200, 409]);
  assert.equal((await prisma.task.findUniqueOrThrow({ where: { taskID } })).currentRound, 2);
});
