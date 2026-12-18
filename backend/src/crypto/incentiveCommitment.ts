import { AbiCoder, getAddress, keccak256, toUtf8Bytes } from "ethers";

export const INCENTIVE_COMMITMENT_DOMAIN_TEXT = "HealChain/score-update-commitment/v2";
export const INCENTIVE_COMMITMENT_DOMAIN = keccak256(toUtf8Bytes(INCENTIVE_COMMITMENT_DOMAIN_TEXT));
export const MAX_INCENTIVE_SCORE = (1n << 128n) - 1n;

const ABI = AbiCoder.defaultAbiCoder();

export interface IncentiveCommitmentFields {
  chainId: bigint | number;
  verifyingContract: string;
  taskID: string;
  round: bigint | number;
  sessionID: string;
  minerAddress: string;
  payloadHash: string;
  score: bigint;
  nonce: string;
}

export function incentiveScoreCommitment(fields: IncentiveCommitmentFields): string {
  const toUnsigned = (value: bigint | number, name: string): bigint => {
    if (typeof value === "number" && !Number.isSafeInteger(value)) throw new Error(`${name} must be a safe integer or bigint`);
    return BigInt(value);
  };
  const chainId = toUnsigned(fields.chainId, "chainId");
  const round = toUnsigned(fields.round, "round");
  if (chainId <= 0n || chainId >= (1n << 256n)) throw new Error("chainId is outside uint256 range");
  if (round <= 0n || round >= (1n << 256n)) throw new Error("round is outside uint256 range");
  if (!/^[A-Za-z0-9._:-]{1,256}$/.test(fields.taskID)) throw new Error("taskID is not canonical ASCII");
  if (fields.score < 0n || fields.score > MAX_INCENTIVE_SCORE) throw new Error("score is outside incentive v2 range");
  if (!/^0x[0-9a-fA-F]{64}$/.test(fields.payloadHash) || !/^0x[0-9a-fA-F]{64}$/.test(fields.nonce)) {
    throw new Error("payloadHash and nonce must be bytes32 hex");
  }
  const session = fields.sessionID.replaceAll("-", "");
  if (!/^[0-9a-fA-F]{32}$/.test(session)) throw new Error("sessionID must be a UUID");
  const encoded = ABI.encode(
    ["bytes32", "uint256", "uint256", "address", "string", "uint256", "bytes16", "address", "bytes32", "uint256", "bytes32"],
    [
      INCENTIVE_COMMITMENT_DOMAIN,
      2n,
      chainId,
      getAddress(fields.verifyingContract),
      fields.taskID,
      round,
      `0x${session}`,
      getAddress(fields.minerAddress),
      fields.payloadHash,
      fields.score,
      fields.nonce,
    ],
  );
  return keccak256(encoded);
}
