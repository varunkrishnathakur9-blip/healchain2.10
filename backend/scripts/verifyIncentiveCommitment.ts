import assert from "node:assert/strict";
import { incentiveScoreCommitment } from "../src/crypto/incentiveCommitment.js";

const actual = incentiveScoreCommitment({
  chainId: 31337,
  verifyingContract: "0x1111111111111111111111111111111111111111",
  taskID: "INCENTIVE-V2-FIXTURE",
  round: 7,
  sessionID: "12345678-1234-5678-9abc-def012345678",
  minerAddress: "0x2222222222222222222222222222222222222222",
  payloadHash: `0x${"33".repeat(32)}`,
  score: 123456789n,
  nonce: `0x${"44".repeat(32)}`,
});
assert.equal(actual, "0xdf87564e8880bb4957913bac9b999d99483c94530e73070a1e1043bd00d63c12");
const fields = {
  chainId: 31337,
  verifyingContract: "0x1111111111111111111111111111111111111111",
  taskID: "INCENTIVE-V2-FIXTURE",
  round: 7,
  sessionID: "12345678-1234-5678-9abc-def012345678",
  minerAddress: "0x2222222222222222222222222222222222222222",
  payloadHash: `0x${"33".repeat(32)}`,
  score: 123456789n,
  nonce: `0x${"44".repeat(32)}`,
};
const mutations = [
  { chainId: 31338 }, { verifyingContract: "0x3333333333333333333333333333333333333333" },
  { taskID: "INCENTIVE-V2-OTHER" }, { round: 8 },
  { sessionID: "22345678-1234-5678-9abc-def012345678" },
  { minerAddress: "0x3333333333333333333333333333333333333333" },
  { payloadHash: `0x${"34".repeat(32)}` }, { score: 123456790n },
  { nonce: `0x${"45".repeat(32)}` },
];
for (const mutation of mutations) {
  assert.notEqual(incentiveScoreCommitment({ ...fields, ...mutation }), actual);
}
assert.throws(() => incentiveScoreCommitment({ ...fields, score: 1n << 128n }), /score/);
assert.throws(() => incentiveScoreCommitment({ ...fields, payloadHash: "0x12" }), /bytes32/);
assert.throws(() => incentiveScoreCommitment({ ...fields, sessionID: "bad-session" }), /UUID/);
console.log(JSON.stringify({ status: "PASS", vector: actual, boundValueMutations: mutations.length, malformedCases: 3 }));
