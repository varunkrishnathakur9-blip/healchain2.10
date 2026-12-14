import assert from "node:assert/strict";
import { after, test } from "node:test";
import { parseAndValidateSparseCiphertext, submitGradient } from "../src/services/trainingService.js";
import { prisma } from "../src/config/database.config.js";
import { assertDisposableTestDatabase } from "./testDatabaseGuard.js";

const P = BigInt("0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff");
const GENERATOR = "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5";
const HIGH_X_VALID_POINT = "ffffffff00000001000000000000000000000000fffffffffffffffffffffffc,19719bebf6aea13f25c96dfd7c71f5225d4c8fc09eb5a0ab9f39e9178e55c121";

function sparse(baseMask = GENERATOR, values: string[] = []) {
  return JSON.stringify({
    format: "sparse", protocolVersion: "nddfe_sparse_v1", ctr: 1,
    totalSize: 1, nonzeroIndices: values.length ? [0] : [], values, baseMask,
  });
}

test("actual sparse parser accepts valid P-256 generator and a valid near-field-boundary point", () => {
  assert.doesNotThrow(() => parseAndValidateSparseCiphertext(sparse()));
  assert.doesNotThrow(() => parseAndValidateSparseCiphertext(sparse(HIGH_X_VALID_POINT)));
});

test("actual sparse parser rejects malformed, negative, out-of-range, off-curve and infinity encodings", () => {
  for (const point of [
    "0xzz,1",
    "-1,1",
    `${P.toString(16)},1`,
    "1,1",
    "infinity",
    "0,0",
  ]) {
    assert.throws(() => parseAndValidateSparseCiphertext(sparse(point)), /valid P-256 point/);
  }
  assert.throws(() => parseAndValidateSparseCiphertext(sparse(GENERATOR, ["1,1"])), /invalid P-256 point/);
});

test("invalid point submission is rejected before any Gradient row is persisted", async () => {
  assertDisposableTestDatabase();
  const taskID = `batchB-b1-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const minerAddress = "0x0000000000000000000000000000000000000001";
  await prisma.task.create({ data: {
    taskID, publisher: minerAddress, commitHash: "synthetic", nonceTP: "00".repeat(32),
    deadline: BigInt(Math.floor(Date.now() / 1000) + 3600), status: "OPEN", currentRound: 1,
  } });
  try {
    await assert.rejects(submitGradient({
      taskID, minerAddress, authenticatedWalletAddress: minerAddress,
      minerPublicKey: GENERATOR, scoreCommit: "synthetic", encryptedHash: "synthetic",
      ciphertext: sparse("1,1"), signature: "not-reached",
    }), /valid P-256 point/);
    assert.equal(await prisma.gradient.count({ where: { taskID } }), 0);
  } finally {
    await prisma.gradient.deleteMany({ where: { taskID } });
    await prisma.task.delete({ where: { taskID } });
  }
});

after(async () => { await prisma.$disconnect(); });
