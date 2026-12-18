/** Disposable-only backend process used by the NIFE v2 HTTP integration test. */
import fs from "node:fs";
import { app } from "../src/app.js";
import { prisma } from "../src/config/database.config.js";
import { finalizeMiners } from "../src/services/minerSelectionService.js";

const seedPath = process.env.NIFE_V2_TEST_SEED;
const port = Number(process.env.NIFE_V2_TEST_BACKEND_PORT);
if (!seedPath || !Number.isSafeInteger(port) || port < 1) {
  throw new Error("NIFE v2 disposable test seed and port are required");
}

const seed = JSON.parse(fs.readFileSync(seedPath, "utf8"));
await prisma.task.create({
  data: {
    taskID: seed.taskID,
    protocolVersion: "nife_p256_coord_v2",
    publisher: seed.publisher,
    publisherPublicKey: seed.publisherPublicKey,
    commitHash: seed.taskCommitHash,
    nonceTP: "00".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600),
    status: "OPEN",
    // M2 starts before a selected aggregator is persisted; the actual service
    // below completes this selection through its claim/update flow.
    aggregatorAddress: null,
    minMiners: 2,
    maxMiners: seed.miners.length,
    currentRound: 1,
    targetAccuracy: 0.8,
    initialModelLink: seed.initialModelLink ?? null,
    miners: {
      create: seed.miners.map((miner: any) => ({
        address: miner.address,
        publicKey: miner.publicKey,
        proof: "synthetic-disposable-test-proof",
        proofVerified: true,
        stake: 1n,
      })),
    },
  },
});
const m2 = await finalizeMiners(seed.taskID, {
  selectAggregator: async () => seed.aggregatorAddress,
  validateKeyInputs: async () => { throw new Error("v2 M2 must not validate legacy skFE inputs"); },
  deriveFunctionalKey: async () => { throw new Error("v2 M2 must not derive legacy skFE"); },
  deliverFunctionalKey: async () => { throw new Error("v2 M2 must not deliver legacy skFE"); },
});
if (m2.keyDerived || m2.keyDelivered) {
  throw new Error("NIFE v2 M2 unexpectedly derived or delivered a legacy functional key");
}
await prisma.$connect();
const server = app.listen(port, "127.0.0.1", () => {
  process.stdout.write("NIFE_V2_DISPOSABLE_BACKEND_READY\n");
});

async function stop() {
  server.close(async () => {
    await prisma.$disconnect();
    process.exit(0);
  });
}
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
