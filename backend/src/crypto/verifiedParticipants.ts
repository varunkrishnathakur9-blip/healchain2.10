import { prisma } from "../config/database.config.js";
import { normalizeMinerPublicKey, normalizeMinerPublicKeyIdentity } from "../utils/publicKey.js";
import { getAddress } from "ethers";

/** Canonical, address-independent participant public-key set used by M2 derivation and metadata. */
export async function getVerifiedParticipantPublicKeys(taskID: string): Promise<string[]> {
  const miners = await prisma.miner.findMany({
    where: { taskID, proofVerified: true },
    orderBy: { address: "asc" },
    select: { address: true, publicKey: true },
  });
  if (miners.length === 0) throw new Error(`No verified miners for task ${taskID}`);

  const normalizedAddresses = miners.map((miner) => {
    try {
      return getAddress(miner.address).toLowerCase();
    } catch {
      throw new Error(`Verified miner has an invalid wallet address in task ${taskID}`);
    }
  });
  if (new Set(normalizedAddresses).size !== normalizedAddresses.length) {
    throw new Error("Verified participant set contains duplicate normalized wallet addresses");
  }

  const keys = miners.map((miner) => {
    if (!miner.publicKey) throw new Error(`Verified miner ${miner.address} has no public key`);
    return normalizeMinerPublicKey(miner.publicKey);
  });
  const identities = keys.map(normalizeMinerPublicKeyIdentity);
  if (new Set(identities).size !== identities.length) {
    throw new Error("Verified participant set contains duplicate public keys");
  }
  return keys.sort();
}
