import assert from "node:assert/strict";
import { createECDH, randomBytes } from "node:crypto";
import { Wallet } from "ethers";
import { after, test } from "node:test";
import { prisma } from "../src/config/database.config.js";
import { finalizeMiners } from "../src/services/minerSelectionService.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const taskIds: string[] = [];
const makePublicKey = (scalar: number) => {
  const privateScalar = Buffer.alloc(32);
  privateScalar.writeUInt32BE(scalar, 28);
  const ecdh = createECDH("prime256v1");
  ecdh.setPrivateKey(privateScalar);
  const point = ecdh.getPublicKey(undefined, "uncompressed");
  return `${point.subarray(1, 33).toString("hex")},${point.subarray(33, 65).toString("hex")}`;
};

async function fixture(label: string, state: {
  status?: "OPEN" | "CREATED" | "AGGREGATING";
  aggregatorAddress?: string | null;
  claimId?: string | null;
  leaseExpiresAt?: Date | null;
  previousStatus?: "OPEN" | "CREATED" | null;
  attempts?: number;
  updatedAt?: Date;
} = {}) {
  const taskID = `batch-d-m2-${label}-${randomBytes(6).toString("hex")}`;
  taskIds.push(taskID);
  const addresses = [Wallet.createRandom().address, Wallet.createRandom().address, Wallet.createRandom().address]
    .map((address) => address.toLowerCase());
  const selected = state.aggregatorAddress ?? addresses[0];
  await prisma.task.create({ data: {
    taskID,
    publisher: Wallet.createRandom().address.toLowerCase(),
    publisherPublicKey: makePublicKey(7),
    commitHash: "synthetic",
    nonceTP: "ab".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600),
    status: state.status ?? "OPEN",
    currentRound: 1,
    minMiners: 3,
    aggregatorAddress: state.aggregatorAddress ?? null,
    finalizationClaimId: state.claimId ?? null,
    finalizationLeaseExpiresAt: state.leaseExpiresAt ?? null,
    finalizationPreviousStatus: state.previousStatus ?? null,
    finalizationAttempts: state.attempts ?? 0,
    ...(state.updatedAt ? { updatedAt: state.updatedAt } : {}),
  } });
  await prisma.miner.createMany({ data: addresses.map((address, index) => ({
    taskID,
    address,
    publicKey: makePublicKey(index + 11),
    proof: "synthetic-proof",
    proofVerified: true,
  })) });
  return { taskID, addresses, selected };
}

const select = (address: string) => async (_taskID: string) => address;

after(async () => {
  for (const taskID of taskIds) {
    await prisma.keyDelivery.deleteMany({ where: { taskID } });
    await prisma.miner.deleteMany({ where: { taskID } });
    await prisma.task.deleteMany({ where: { taskID } });
  }
  await prisma.$disconnect();
});

test("normal finalization fixes the verified set and cannot be repeated", async () => {
  assertDisposableTestDatabase();
  const data = await fixture("normal");
  const result = await finalizeMiners(data.taskID, { selectAggregator: select(data.selected) });
  assert.equal(result.aggregator.toLowerCase(), data.selected);
  const task = await prisma.task.findUniqueOrThrow({ where: { taskID: data.taskID } });
  assert.equal(task.status, "OPEN");
  assert.equal(task.aggregatorAddress, data.selected);
  assert.equal(task.finalizationClaimId, null);
  assert.equal(task.finalizationLeaseExpiresAt, null);
  assert.equal(await prisma.keyDelivery.count({ where: { taskID: data.taskID, aggregatorAddress: data.selected } }), 1);
  await assert.rejects(finalizeMiners(data.taskID), /already finalized/);
});

test("an expired claim after selection recovers using the persisted aggregator and same participant set", async () => {
  assertDisposableTestDatabase();
  const data = await fixture("selected-crash", {
    status: "AGGREGATING",
    aggregatorAddress: Wallet.createRandom().address.toLowerCase(),
    claimId: null,
    leaseExpiresAt: new Date(Date.now() - 1000),
    previousStatus: "OPEN",
  });
  const before = await prisma.miner.findMany({ where: { taskID: data.taskID, proofVerified: true }, orderBy: { address: "asc" }, select: { address: true, publicKey: true } });
  const result = await finalizeMiners(data.taskID, {
    selectAggregator: async () => { throw new Error("recovery must not select a different aggregator"); },
  });
  assert.equal(result.aggregator.toLowerCase(), data.selected);
  const afterMiners = await prisma.miner.findMany({ where: { taskID: data.taskID, proofVerified: true }, orderBy: { address: "asc" }, select: { address: true, publicKey: true } });
  assert.deepEqual(afterMiners, before);
  assert.equal(await prisma.keyDelivery.count({ where: { taskID: data.taskID, aggregatorAddress: data.selected } }), 1);
});

test("ordinary failure after selection retains the participant lock and retries with the same aggregator", async () => {
  assertDisposableTestDatabase();
  const data = await fixture("selected-failure");
  await assert.rejects(finalizeMiners(data.taskID, {
    selectAggregator: select(data.selected),
    validateKeyInputs: async () => { throw new Error("synthetic key metadata failure"); },
  }), /synthetic key metadata failure/);
  const failed = await prisma.task.findUniqueOrThrow({ where: { taskID: data.taskID } });
  assert.equal(failed.status, "AGGREGATING");
  assert.equal(failed.aggregatorAddress, data.selected);
  assert.equal(failed.finalizationClaimId, null);
  assert.ok(failed.finalizationFailedAt);
  assert.ok(failed.finalizationLeaseExpiresAt && failed.finalizationLeaseExpiresAt <= new Date());

  const recovered = await finalizeMiners(data.taskID, {
    selectAggregator: async () => { throw new Error("recovery must reuse stored selection"); },
  });
  assert.equal(recovered.aggregator.toLowerCase(), data.selected);
  assert.equal((await prisma.task.findUniqueOrThrow({ where: { taskID: data.taskID } })).status, "OPEN");
  assert.equal(await prisma.keyDelivery.count({ where: { taskID: data.taskID, aggregatorAddress: data.selected } }), 1);
});

test("expired claim acquired before selection is recoverable; active claims cannot be stolen", async () => {
  assertDisposableTestDatabase();
  const abandoned = await fixture("claim-crash", {
    status: "AGGREGATING",
    claimId: "crashed-worker",
    leaseExpiresAt: new Date(Date.now() - 1000),
    previousStatus: "OPEN",
  });
  const recovered = await finalizeMiners(abandoned.taskID, { selectAggregator: select(abandoned.selected) });
  assert.equal(recovered.aggregator.toLowerCase(), abandoned.selected);

  const active = await fixture("active-claim", {
    status: "AGGREGATING",
    claimId: "active-worker",
    leaseExpiresAt: new Date(Date.now() + 60_000),
    previousStatus: "OPEN",
  });
  await assert.rejects(finalizeMiners(active.taskID, { selectAggregator: select(active.selected) }), /active, completed, or not recoverable/);
  assert.equal((await prisma.task.findUniqueOrThrow({ where: { taskID: active.taskID } })).finalizationClaimId, "active-worker");

  const exhausted = await fixture("retry-limit", {
    status: "AGGREGATING",
    claimId: null,
    leaseExpiresAt: new Date(Date.now() - 1000),
    attempts: 5,
  });
  await assert.rejects(finalizeMiners(exhausted.taskID, { selectAggregator: select(exhausted.selected) }), /retry limit reached/);
});

test("legacy AGGREGATING row without lease fields is recovered only after the stale threshold", async () => {
  assertDisposableTestDatabase();
  const legacy = await fixture("legacy-crash", {
    status: "AGGREGATING",
    claimId: null,
    leaseExpiresAt: null,
    previousStatus: null,
    updatedAt: new Date(Date.now() - 6 * 60 * 1000),
  });
  const result = await finalizeMiners(legacy.taskID, { selectAggregator: select(legacy.selected) });
  assert.equal(result.aggregator.toLowerCase(), legacy.selected);
  const recovered = await prisma.task.findUniqueOrThrow({ where: { taskID: legacy.taskID } });
  assert.equal(recovered.status, "OPEN");
  assert.equal(recovered.aggregatorAddress, legacy.selected);
});

test("ordinary pre-selection failure restores state and concurrent workers cannot both finalize", async () => {
  assertDisposableTestDatabase();
  const failed = await fixture("ordinary-failure");
  await assert.rejects(finalizeMiners(failed.taskID, {
    selectAggregator: async () => { throw new Error("synthetic selection failure"); },
  }), /synthetic selection failure/);
  const restored = await prisma.task.findUniqueOrThrow({ where: { taskID: failed.taskID } });
  assert.equal(restored.status, "OPEN");
  assert.equal(restored.finalizationClaimId, null);

  const concurrent = await fixture("concurrent");
  let enterSelection!: () => void;
  let releaseSelection!: () => void;
  const entered = new Promise<void>((resolve) => { enterSelection = resolve; });
  const gate = new Promise<void>((resolve) => { releaseSelection = resolve; });
  let selectionCalls = 0;
  const first = finalizeMiners(concurrent.taskID, {
    selectAggregator: async () => { selectionCalls++; enterSelection(); await gate; return concurrent.selected; },
  });
  await entered;
  await assert.rejects(finalizeMiners(concurrent.taskID, { selectAggregator: select(concurrent.selected) }), /active, completed, or not recoverable/);
  releaseSelection();
  await first;
  assert.equal(selectionCalls, 1);
  assert.equal((await prisma.task.findUniqueOrThrow({ where: { taskID: concurrent.taskID } })).status, "OPEN");
});
