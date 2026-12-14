import assert from "node:assert/strict";
import { createECDH, createPrivateKey, randomBytes, sign } from "node:crypto";
import express from "express";
import request from "supertest";
import { Wallet } from "ethers";
import { after, before, test } from "node:test";
import authRoutes from "../src/api/authRoutes.js";
import aggregatorRoutes from "../src/api/aggregatorRoutes.js";
import { requireWalletAuth, buildWalletAuthMessage, hashWalletAuthNonce } from "../src/middleware/auth.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const app = express();
app.use(express.json());
app.use("/auth", authRoutes);
app.use("/aggregator", aggregatorRoutes);
app.post("/protected/:resource", requireWalletAuth("task.create", (req) => req.params.resource), (_req, res) => res.sendStatus(200));
app.post("/protected-update/:resource", requireWalletAuth("task.update-status", (req) => req.params.resource), (_req, res) => res.sendStatus(200));

async function issue(wallet: Wallet, action = "task.create", resource = "task-1") {
  const response = await request(app).post("/auth/nonce").send({ address: wallet.address, action, resource });
  assert.equal(response.status, 201);
  const message = response.body.message as string;
  const signature = await wallet.signMessage(message);
  return { message, signature, address: wallet.address };
}

before(async () => {
  assertDisposableTestDatabase();
  await prisma.walletAuthNonce.deleteMany();
});

after(async () => {
  await prisma.walletAuthNonce.deleteMany();
  await prisma.$disconnect();
});

test("server nonce is action/resource-bound, single-use, and rejects a wrong wallet without consuming it", async () => {
  const wallet = Wallet.createRandom();
  const other = Wallet.createRandom();
  const proof = await issue(wallet);

  assert.equal((await request(app).post("/protected/task-1").send({ ...proof, address: other.address })).status, 401);
  assert.equal((await request(app).post("/protected/task-2").send(proof)).status, 401);
  assert.equal((await request(app).post("/protected-update/task-1").send(proof)).status, 401);
  assert.equal((await request(app).post("/protected/task-1").send({ ...proof, address: wallet.address.toLowerCase() })).status, 200);
  assert.equal((await request(app).post("/protected/task-1").send(proof)).status, 401);
});

test("unknown and expired nonces are rejected", async () => {
  const wallet = Wallet.createRandom();
  const unknown = randomBytes(32).toString("hex");
  const unknownMessage = buildWalletAuthMessage(wallet.address.toLowerCase(), "task.create", "task-1", unknown);
  const unknownProof = { address: wallet.address, message: unknownMessage, signature: await wallet.signMessage(unknownMessage) };
  assert.equal((await request(app).post("/protected/task-1").send(unknownProof)).status, 401);

  const expired = randomBytes(32).toString("hex");
  await prisma.walletAuthNonce.create({ data: {
    nonceHash: hashWalletAuthNonce(expired),
    address: wallet.address.toLowerCase(),
    action: "task.create",
    resource: "task-1",
    expiresAt: new Date(Date.now() - 1000),
  } });
  const expiredMessage = buildWalletAuthMessage(wallet.address.toLowerCase(), "task.create", "task-1", expired);
  const expiredProof = { address: wallet.address, message: expiredMessage, signature: await wallet.signMessage(expiredMessage) };
  assert.equal((await request(app).post("/protected/task-1").send(expiredProof)).status, 401);
});

test("concurrent requests with the same nonce have exactly one accepted request", async () => {
  const wallet = Wallet.createRandom();
  const proof = await issue(wallet);
  const results = await Promise.all([
    request(app).post("/protected/task-1").send(proof),
    request(app).post("/protected/task-1").send(proof),
  ]);
  assert.deepEqual(results.map((result) => result.status).sort(), [200, 401]);
});

test("two independent wallets authenticate with their own issued nonces", async () => {
  const walletA = Wallet.createRandom();
  const walletB = Wallet.createRandom();
  const [proofA, proofB] = await Promise.all([issue(walletA), issue(walletB)]);
  const results = await Promise.all([
    request(app).post("/protected/task-1").send(proofA),
    request(app).post("/protected/task-1").send(proofB),
  ]);
  assert.deepEqual(results.map((result) => result.status), [200, 200]);
});

test("nonce issuance rejects unknown actions and malformed resources", async () => {
  const wallet = Wallet.createRandom();
  assert.equal((await request(app).post("/auth/nonce").send({ address: wallet.address, action: "unknown", resource: "x" })).status, 400);
  assert.equal((await request(app).post("/auth/nonce").send({ address: wallet.address, action: "task.create", resource: "line\nbreak" })).status, 400);
});

test("actual aggregator submission route accepts a valid wallet nonce and unchanged miner signature", async () => {
  const wallet = Wallet.createRandom();
  const taskID = `step5b-${randomBytes(8).toString("hex")}`;
  const scalar = Buffer.alloc(32);
  scalar.writeUInt32BE(7, 28);
  const ecdh = createECDH("prime256v1");
  ecdh.setPrivateKey(scalar);
  const point = ecdh.getPublicKey(undefined, "uncompressed");
  const x = point.subarray(1, 33);
  const y = point.subarray(33, 65);
  const minerPublicKey = `0x${x.toString("hex")},0x${y.toString("hex")}`;
  const minerPrivateKey = createPrivateKey({
    key: {
      kty: "EC",
      crv: "P-256",
      d: scalar.toString("base64url"),
      x: x.toString("base64url"),
      y: y.toString("base64url"),
      ext: true,
    },
    format: "jwk",
  });

  await prisma.task.create({ data: {
    taskID,
    publisher: wallet.address.toLowerCase(),
    commitHash: "test-commit",
    nonceTP: "00".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600),
    status: "OPEN",
    currentRound: 1,
  } });
  await prisma.miner.create({ data: {
    taskID,
    address: wallet.address.toLowerCase(),
    publicKey: minerPublicKey,
  } });

  const payload = {
    format: "sparse",
    protocolVersion: "nddfe_sparse_v1",
    ctr: 1,
    totalSize: 1,
    nonzeroIndices: [] as number[],
    values: [] as string[],
    baseMask: `${x.toString("hex")},${y.toString("hex")}`,
  };
  const canonicalCiphertext = JSON.stringify(Object.fromEntries(Object.entries(payload).sort(([a], [b]) => a.localeCompare(b))));
  const scoreCommit = "synthetic-score-commit";
  const minerMessage = [taskID, canonicalCiphertext, scoreCommit, minerPublicKey].join("|");
  const minerSignature = sign("sha256", Buffer.from(minerMessage), {
    key: minerPrivateKey,
    dsaEncoding: "ieee-p1363",
  }).toString("hex");
  const walletProof = await issue(wallet, "aggregator.submit-update", taskID);

  const response = await request(app).post("/aggregator/submit-update").send({
    taskID,
    address: wallet.address,
    minerAddress: wallet.address.toLowerCase(),
    miner_pk: minerPublicKey,
    scoreCommit,
    encryptedHash: "synthetic-encrypted-hash",
    ciphertext: canonicalCiphertext,
    ciphertext_concat: canonicalCiphertext,
    minerSignature,
    ...walletProof,
  });
  assert.equal(response.status, 200, JSON.stringify(response.body));
  const stored = await prisma.gradient.findFirst({ where: { taskID, minerAddress: wallet.address.toLowerCase() } });
  assert.ok(stored);
  assert.equal(stored.round, 1);

  await prisma.gradient.deleteMany({ where: { taskID } });
  await prisma.miner.deleteMany({ where: { taskID } });
  await prisma.task.delete({ where: { taskID } });
});
