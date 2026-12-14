import assert from "node:assert/strict";
import express from "express";
import request from "supertest";
import { Wallet } from "ethers";
import { after, before, test } from "node:test";
import authRoutes from "../src/api/authRoutes.js";
import { createM6PublicationRouter } from "../src/api/aggregatorRoutes.js";
import { hashWalletAuthNonce } from "../src/middleware/auth.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const taskID = `m6-auth-${Date.now()}`;
const selectedAggregator = Wallet.createRandom();
const otherWallet = Wallet.createRandom();
const issuedAddresses = new Set<string>();
const publishCalls: string[] = [];
const originalFindUnique = prisma.task.findUnique;
let taskRecord: { publisher: string; aggregatorAddress: string | null; status: string } | null = {
  publisher: "0x0000000000000000000000000000000000000003",
  aggregatorAddress: selectedAggregator.address.toLowerCase(),
  status: "AGGREGATING",
};

prisma.task.findUnique = (async () => taskRecord) as typeof prisma.task.findUnique;

const app = express();
app.use(express.json());
app.use("/auth", authRoutes);
app.use(
  "/aggregator/publish",
  createM6PublicationRouter(async (requestedTaskID) => {
    publishCalls.push(requestedTaskID);
    return "0xsynthetic-tx-hash";
  })
);
app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
  res.status(500).json({ error: err instanceof Error ? err.message : "unknown" });
});

async function issue(wallet: Wallet, resource = taskID, action = "aggregator.publish") {
  issuedAddresses.add(wallet.address.toLowerCase());
  const response = await request(app).post("/auth/nonce").send({
    address: wallet.address,
    action,
    resource,
  });
  assert.equal(response.status, 201, JSON.stringify(response.body));
  const message = response.body.message as string;
  return {
    address: wallet.address,
    message,
    signature: await wallet.signMessage(message),
    taskID,
  };
}

before(() => {
  assertDisposableTestDatabase();
});

after(async () => {
  prisma.task.findUnique = originalFindUnique;
  if (issuedAddresses.size > 0) {
    await prisma.walletAuthNonce.deleteMany({
      where: { address: { in: [...issuedAddresses] } },
    });
  }
  await prisma.$disconnect();
});

test("selected aggregator's task-scoped nonce reaches the publication service", async () => {
  publishCalls.length = 0;
  const proof = await issue(selectedAggregator);
  assert.equal(proof.message.includes("Action: aggregator.publish"), true);
  assert.equal(proof.message.includes(`Resource: ${taskID}`), true);

  const response = await request(app).post("/aggregator/publish").send(proof);
  assert.equal(response.status, 200, JSON.stringify(response.body));
  assert.equal(response.body.txHash, "0xsynthetic-tx-hash");
  assert.deepEqual(publishCalls, [taskID]);
});

test("wrong and non-selected wallets are rejected before publication", async () => {
  publishCalls.length = 0;
  taskRecord = {
    publisher: "0x0000000000000000000000000000000000000003",
    aggregatorAddress: selectedAggregator.address.toLowerCase(),
    status: "AGGREGATING",
  };
  const selectedProof = await issue(selectedAggregator);
  assert.equal(
    (await request(app).post("/aggregator/publish").send({ ...selectedProof, address: otherWallet.address })).status,
    401
  );

  const nonSelectedProof = await issue(otherWallet);
  assert.equal((await request(app).post("/aggregator/publish").send(nonSelectedProof)).status, 403);
  assert.deepEqual(publishCalls, []);
});

test("missing or ineligible tasks are rejected before publication", async () => {
  publishCalls.length = 0;
  const proof = await issue(selectedAggregator);

  taskRecord = null;
  assert.equal((await request(app).post("/aggregator/publish").send(proof)).status, 404);

  taskRecord = {
    publisher: "0x0000000000000000000000000000000000000003",
    aggregatorAddress: selectedAggregator.address.toLowerCase(),
    status: "OPEN",
  };
  const ineligibleProof = await issue(selectedAggregator);
  assert.equal((await request(app).post("/aggregator/publish").send(ineligibleProof)).status, 409);
  assert.deepEqual(publishCalls, []);

  taskRecord.status = "AGGREGATING";
});

test("wrong action and wrong task resource are rejected", async () => {
  const wrongAction = await issue(selectedAggregator, taskID, "task.create");
  assert.equal((await request(app).post("/aggregator/publish").send(wrongAction)).status, 401);

  const wrongResource = await issue(selectedAggregator, `${taskID}-other`);
  assert.equal((await request(app).post("/aggregator/publish").send(wrongResource)).status, 401);
  assert.deepEqual(publishCalls, []);
});

test("expired nonce and missing wallet fields are rejected", async () => {
  const nonce = "cd".repeat(32);
  const wallet = selectedAggregator;
  issuedAddresses.add(wallet.address.toLowerCase());
  const message = `HealChain Authentication\nAddress: ${wallet.address.toLowerCase()}\nAction: aggregator.publish\nResource: ${taskID}\nNonce: ${nonce}`;
  await prisma.walletAuthNonce.create({
    data: {
      nonceHash: hashWalletAuthNonce(nonce),
      address: wallet.address.toLowerCase(),
      action: "aggregator.publish",
      resource: taskID,
      expiresAt: new Date(Date.now() - 1),
    },
  });
  const expiredProof = { address: wallet.address, message, signature: await wallet.signMessage(message), taskID };
  assert.equal((await request(app).post("/aggregator/publish").send(expiredProof)).status, 401);
  assert.equal((await request(app).post("/aggregator/publish").send({ taskID })).status, 400);
});

test("consumed nonce cannot be replayed and concurrent reuse accepts at most one request", async () => {
  publishCalls.length = 0;
  const replayProof = await issue(selectedAggregator);
  assert.equal((await request(app).post("/aggregator/publish").send(replayProof)).status, 200);
  assert.equal((await request(app).post("/aggregator/publish").send(replayProof)).status, 401);

  const concurrentProof = await issue(selectedAggregator);
  const results = await Promise.all([
    request(app).post("/aggregator/publish").send(concurrentProof),
    request(app).post("/aggregator/publish").send(concurrentProof),
  ]);
  assert.deepEqual(results.map((result) => result.status).sort(), [200, 401]);
  assert.equal(publishCalls.filter((id) => id === taskID).length, 2);
});
