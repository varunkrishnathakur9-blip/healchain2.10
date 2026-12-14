import assert from "node:assert/strict";
import { createECDH, randomBytes } from "node:crypto";
import express from "express";
import request from "supertest";
import { Wallet } from "ethers";
import { after, test } from "node:test";
import aggregatorRoutes from "../src/api/aggregatorRoutes.js";
import { deriveFunctionalEncryptionKey } from "../src/crypto/keyDerivation.js";
import { getVerifiedParticipantPublicKeys } from "../src/crypto/verifiedParticipants.js";
import { finalizeMiners, registerMiner } from "../src/services/minerSelectionService.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const app = express();
app.use(express.json());
app.use("/aggregator", aggregatorRoutes);
const priorToken = process.env.AGGREGATOR_INTERNAL_TOKEN;
const token = `synthetic-${randomBytes(32).toString("hex")}`;
process.env.AGGREGATOR_INTERNAL_TOKEN = token;
const taskIds: string[] = [];

function publicKey(scalar: number) {
  const privateScalar = Buffer.alloc(32);
  privateScalar.writeUInt32BE(scalar, 28);
  const ecdh = createECDH("prime256v1");
  ecdh.setPrivateKey(privateScalar);
  const point = ecdh.getPublicKey(undefined, "uncompressed");
  return `${point.subarray(1, 33).toString("hex")},${point.subarray(33, 65).toString("hex")}`;
}

after(async () => {
  for (const taskID of taskIds) {
    await prisma.miner.deleteMany({ where: { taskID } });
    await prisma.task.deleteMany({ where: { taskID } });
  }
  if (priorToken === undefined) delete process.env.AGGREGATOR_INTERNAL_TOKEN;
  else process.env.AGGREGATOR_INTERNAL_TOKEN = priorToken;
  await prisma.$disconnect();
});

test("derivation and authenticated aggregator metadata use the identical verified canonical participant set", async () => {
  assertDisposableTestDatabase();
  const taskID = `batchB-m2-${randomBytes(8).toString("hex")}`;
  taskIds.push(taskID);
  const publisher = Wallet.createRandom();
  const selectedAggregator = Wallet.createRandom();
  await prisma.task.create({ data: {
    taskID, publisher: publisher.address.toLowerCase(), commitHash: "synthetic", nonceTP: "ab".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600), status: "OPEN", currentRound: 1,
    aggregatorAddress: selectedAggregator.address.toLowerCase(), minMiners: 3,
  } });
  const participants = [1, 2, 3].map((index) => ({
    taskID,
    address: `0x${index.toString(16).padStart(40, "0")}`,
    publicKey: index === 2 ? publicKey(index).toUpperCase() : publicKey(index),
    proofVerified: true,
  }));
  await prisma.miner.createMany({ data: [
    ...participants,
    { taskID, address: "0x00000000000000000000000000000000000000ff", publicKey: publicKey(4), proofVerified: false },
  ] });

  const expectedKeys = participants.map((participant) => participant.publicKey.toLowerCase()).sort();
  const derivedBefore = await deriveFunctionalEncryptionKey(taskID);
  await prisma.miner.update({
    where: { taskID_address: { taskID, address: "0x00000000000000000000000000000000000000ff" } },
    data: { publicKey: publicKey(5) },
  });
  assert.equal(await deriveFunctionalEncryptionKey(taskID), derivedBefore, "unverified key must not influence skFE");

  const unauthenticated = await request(app).get(`/aggregator/key-derivation/${taskID}`);
  assert.equal(unauthenticated.status, 401);
  const response = await request(app)
    .get(`/aggregator/key-derivation/${taskID}`)
    .set("Authorization", `Bearer ${token}`);
  assert.equal(response.status, 200, JSON.stringify(response.body));
  assert.deepEqual(response.body.minerPublicKeys, expectedKeys);
  assert.deepEqual(response.body.participants, expectedKeys);
  assert.deepEqual(response.body.weights, [1, 1, 1]);
  assert.equal(response.body.minerCount, 3);
  await assert.rejects(
    registerMiner(taskID, "0x00000000000000000000000000000000000000aa", publicKey(6), undefined, "unused-proof"),
    /participant set is finalized/
  );
});

test("verified participant collection rejects case-duplicate addresses and duplicate public-key identities", async () => {
  assertDisposableTestDatabase();
  const publisher = Wallet.createRandom();
  let duplicateAddress = Wallet.createRandom().address;
  while (duplicateAddress === duplicateAddress.toLowerCase()) duplicateAddress = Wallet.createRandom().address;

  const addressTask = `batchB-m2-address-${randomBytes(6).toString("hex")}`;
  taskIds.push(addressTask);
  await prisma.task.create({ data: {
    taskID: addressTask, publisher: publisher.address.toLowerCase(), commitHash: "synthetic", nonceTP: "00",
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600), status: "OPEN", currentRound: 1,
  } });
  await prisma.miner.createMany({ data: [
    { taskID: addressTask, address: duplicateAddress, publicKey: publicKey(1), proofVerified: true },
    { taskID: addressTask, address: duplicateAddress.toLowerCase(), publicKey: publicKey(2), proofVerified: true },
  ] });
  await assert.rejects(getVerifiedParticipantPublicKeys(addressTask), /duplicate normalized wallet addresses/);

  const keyTask = `batchB-m2-key-${randomBytes(6).toString("hex")}`;
  taskIds.push(keyTask);
  await prisma.task.create({ data: {
    taskID: keyTask, publisher: publisher.address.toLowerCase(), commitHash: "synthetic", nonceTP: "00",
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600), status: "OPEN", currentRound: 1,
  } });
  await prisma.miner.createMany({ data: [
    { taskID: keyTask, address: "0x0000000000000000000000000000000000000011", publicKey: publicKey(1), proofVerified: true },
    { taskID: keyTask, address: "0x0000000000000000000000000000000000000012", publicKey: publicKey(1).toUpperCase(), proofVerified: true },
  ] });
  await assert.rejects(getVerifiedParticipantPublicKeys(keyTask), /duplicate public keys/);
});

test("failed participant finalization releases the temporary task-state lock", async () => {
  assertDisposableTestDatabase();
  const taskID = `batchB-m2-finalize-${randomBytes(6).toString("hex")}`;
  taskIds.push(taskID);
  const publisher = Wallet.createRandom();
  await prisma.task.create({ data: {
    taskID, publisher: publisher.address.toLowerCase(), commitHash: "synthetic", nonceTP: "00",
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600), status: "OPEN", currentRound: 1,
  } });
  await assert.rejects(finalizeMiners(taskID), /Insufficient miners with verified proofs/);
  const restored = await prisma.task.findUniqueOrThrow({ where: { taskID } });
  assert.equal(restored.status, "OPEN");
  assert.equal(restored.aggregatorAddress, null);
});
