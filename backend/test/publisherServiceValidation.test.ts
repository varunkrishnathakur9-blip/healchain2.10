import assert from "node:assert/strict";
import { test } from "node:test";
import { assertStrictM6CandidateMetadata } from "../src/services/publisherService.js";

const validCandidate = {
  candidateHash: "0xhash",
  signatureA: "0xsignature",
  aggregatorPK: "synthetic-pk",
  candidateTimestamp: 1n,
  modelHash: "0xmodel",
  modelLink: "ipfs://synthetic",
  round: 1,
  participants: ["0x0000000000000000000000000000000000000001"],
  scoreCommits: ["0xcommit"],
};

test("accepts complete candidate metadata with aligned participants and commits", () => {
  assert.doesNotThrow(() => assertStrictM6CandidateMetadata(validCandidate));
});

test("rejects incomplete candidate metadata before publication", () => {
  const { signatureA: _signatureA, ...incomplete } = validCandidate;
  assert.throws(() => assertStrictM6CandidateMetadata(incomplete), /Candidate block is incomplete/);
});

test("rejects participant and score-commit count mismatches", () => {
  assert.throws(
    () => assertStrictM6CandidateMetadata({ ...validCandidate, scoreCommits: [] }),
    /scoreCommits are missing/
  );
  assert.throws(
    () => assertStrictM6CandidateMetadata({ ...validCandidate, scoreCommits: ["a", "b"] }),
    /participants\/scoreCommits mismatch/
  );
});
