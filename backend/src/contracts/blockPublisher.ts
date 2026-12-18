import { JsonRpcProvider, Contract, Wallet } from "ethers";
import { env } from "../config/env.js";

const provider = new JsonRpcProvider(env.RPC_URL);
const signer = new Wallet(env.BACKEND_PRIVATE_KEY, provider);

const BLOCK_PUBLISHER_ABI = [
  "function publishBlock(string taskID, bytes32 modelHash, uint256 accuracy, address aggregator, address[] participants, bytes32[] scoreCommits) external",
  "function publishBlockV2(string taskID, bytes32 modelHash, uint256 accuracy, address aggregator, address[] participants, bytes32[] scoreCommits, bytes32[] payloadHashes, uint256 round, bytes16 sessionID, bytes32 finalManifestHash) external",
  "function getBlockMeta(string taskID) view returns (bytes32 modelHash, uint256 accuracy, address aggregator, uint256 timestamp, uint256 revealDeadline, bool distributed)",
  "function getParticipants(string taskID) view returns (address[] participants)",
  "function getScoreCommits(string taskID) view returns (bytes32[] scoreCommits)",
  "function taskCommitmentVersion(string taskID) view returns (uint8)",
  "function taskRound(string taskID) view returns (uint256)",
  "function taskSessionID(string taskID) view returns (bytes16)",
  "function taskFinalManifestHash(string taskID) view returns (bytes32)",
  "function taskAcceptedSetHash(string taskID) view returns (bytes32)",
  "function acceptedPayloadHash(string taskID, address miner) view returns (bytes32)",
];

export const blockPublisher = env.BLOCK_PUBLISHER_ADDRESS
  ? new Contract(env.BLOCK_PUBLISHER_ADDRESS, BLOCK_PUBLISHER_ABI, signer)
  : null;
