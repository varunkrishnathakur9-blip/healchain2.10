import assert from "node:assert/strict";
import { createECDH, randomBytes } from "node:crypto";
import express from "express";
import request from "supertest";
import { Wallet } from "ethers";
import { after, test } from "node:test";
import aggregatorRoutes from "../src/api/aggregatorRoutes.js";
import authRoutes from "../src/api/authRoutes.js";
import { hashWalletAuthNonce } from "../src/middleware/auth.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const app = express();
app.use(express.json());
app.use("/auth", authRoutes);
app.use("/aggregator", aggregatorRoutes);
app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
  res.status(500).json({ error: err instanceof Error ? err.message : "unknown" });
});

const taskIds: string[] = [];
const selected = Wallet.createRandom();
const wrongWallet = Wallet.createRandom();
const gradientID = `batch-d-gradient-${randomBytes(8).toString("hex")}`;

function publicKey(scalar: number) {
  const privateScalar = Buffer.alloc(32);
  privateScalar.writeUInt32BE(scalar, 28);
  const ecdh = createECDH("prime256v1");
  ecdh.setPrivateKey(privateScalar);
  const point = ecdh.getPublicKey(undefined, "uncompressed");
  return `${point.subarray(1, 33).toString("hex")},${point.subarray(33, 65).toString("hex")}`;
}

async function issue(wallet: Wallet, action: string, resource: string) {
  const response = await request(app).post("/auth/nonce").send({ address: wallet.address, action, resource });
  assert.equal(response.status, 201, JSON.stringify(response.body));
  const message = response.body.message as string;
  return {
    "X-Wallet-Address": wallet.address,
    "X-Wallet-Message-Base64": Buffer.from(message, "utf8").toString("base64url"),
    "X-Wallet-Signature": await wallet.signMessage(message),
  };
}

after(async () => {
  for (const taskID of taskIds) {
    await prisma.gradient.deleteMany({ where: { taskID } });
    await prisma.miner.deleteMany({ where: { taskID } });
    await prisma.task.deleteMany({ where: { taskID } });
  }
  await prisma.$disconnect();
});

test("submission metadata and ciphertext require a fresh proof from the selected task aggregator", async () => {
  assertDisposableTestDatabase();
  const taskID = `batch-d-retrieval-${randomBytes(8).toString("hex")}`;
  taskIds.push(taskID);
  await prisma.task.create({ data: {
    taskID,
    publisher: Wallet.createRandom().address.toLowerCase(),
    commitHash: "synthetic",
    nonceTP: "cd".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600),
    status: "OPEN",
    currentRound: 1,
    aggregatorAddress: selected.address.toLowerCase(),
  } });
  await prisma.miner.create({ data: {
    taskID,
    address: "0x0000000000000000000000000000000000000021",
    publicKey: publicKey(17),
    proof: "synthetic",
    proofVerified: true,
  } });
  const gradient = await prisma.gradient.create({ data: {
    id: gradientID,
    taskID,
    minerAddress: "0x0000000000000000000000000000000000000021",
    round: 1,
    scoreCommit: "ef".repeat(32),
    encryptedHash: "synthetic-hash",
    ciphertext: JSON.stringify({ format: "nddfe_sparse_v1", values: ["synthetic-ciphertext"] }),
  } });

  const listPath = `/aggregator/${taskID}/submissions`;
  const ciphertextPath = `/aggregator/${taskID}/submissions/${gradient.id}/ciphertext`;
  const noCredentials = await request(app).get(listPath);
  assert.equal(noCredentials.status, 401);
  assert.equal(JSON.stringify(noCredentials.body).includes(gradient.id), false);

  const wrongWalletProof = await issue(wrongWallet, "aggregator.list-submissions", taskID);
  const wrongWalletResponse = await request(app).get(listPath).set(wrongWalletProof);
  assert.equal(wrongWalletResponse.status, 403);
  assert.equal(JSON.stringify(wrongWalletResponse.body).includes(gradient.id), false);

  const wrongResourceProof = await issue(selected, "aggregator.list-submissions", `${taskID}:other`);
  assert.equal((await request(app).get(listPath).set(wrongResourceProof)).status, 401);

  const expiredProof = await issue(selected, "aggregator.list-submissions", taskID);
  const issuedNonce = expiredProof["X-Wallet-Message-Base64"];
  const decodedMessage = Buffer.from(issuedNonce, "base64url").toString("utf8");
  const nonce = decodedMessage.split("Nonce: ")[1];
  await prisma.walletAuthNonce.update({
    where: { nonceHash: hashWalletAuthNonce(nonce) },
    data: { expiresAt: new Date(Date.now() - 1000) },
  });
  assert.equal((await request(app).get(listPath).set(expiredProof)).status, 401);

  const invalidProof = await issue(selected, "aggregator.list-submissions", taskID);
  invalidProof["X-Wallet-Signature"] = `0x${"00".repeat(65)}`;
  assert.equal((await request(app).get(listPath).set(invalidProof)).status, 401);

  const otherTaskID = `batch-d-retrieval-other-${randomBytes(8).toString("hex")}`;
  taskIds.push(otherTaskID);
  await prisma.task.create({ data: {
    taskID: otherTaskID,
    publisher: Wallet.createRandom().address.toLowerCase(),
    commitHash: "synthetic",
    nonceTP: "ef".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600),
    status: "OPEN",
    currentRound: 1,
    aggregatorAddress: wrongWallet.address.toLowerCase(),
  } });
  const selectedForOtherTask = await issue(selected, "aggregator.list-submissions", otherTaskID);
  const wrongTaskResponse = await request(app).get(`/aggregator/${otherTaskID}/submissions`).set(selectedForOtherTask);
  assert.equal(wrongTaskResponse.status, 403);
  assert.equal(JSON.stringify(wrongTaskResponse.body).includes(gradient.id), false);

  const listProof = await issue(selected, "aggregator.list-submissions", taskID);
  const listResponse = await request(app).get(listPath).set(listProof);
  assert.equal(listResponse.status, 200, JSON.stringify(listResponse.body));
  assert.equal(listResponse.body.length, 1);
  assert.equal(listResponse.body[0].id, gradient.id);
  assert.equal(listResponse.body[0].ciphertext, null);
  assert.equal((await request(app).get(listPath).set(listProof)).status, 401, "a consumed GET nonce cannot be replayed");

  const noCipherAuth = await request(app).get(ciphertextPath);
  assert.equal(noCipherAuth.status, 401);
  assert.equal(JSON.stringify(noCipherAuth.body).includes("synthetic-ciphertext"), false);

  const unauthorizedCipherProof = await issue(wrongWallet, "aggregator.get-submission-ciphertext", `${taskID}:${gradient.id}`);
  const unauthorizedCipher = await request(app).get(ciphertextPath).set(unauthorizedCipherProof);
  assert.equal(unauthorizedCipher.status, 403);
  assert.equal(JSON.stringify(unauthorizedCipher.body).includes("synthetic-ciphertext"), false);

  const cipherProof = await issue(selected, "aggregator.get-submission-ciphertext", `${taskID}:${gradient.id}`);
  const cipherResponse = await request(app).get(ciphertextPath).set(cipherProof);
  assert.equal(cipherResponse.status, 200, JSON.stringify(cipherResponse.body));
  assert.deepEqual(cipherResponse.body.ciphertext.values, ["synthetic-ciphertext"]);
});
