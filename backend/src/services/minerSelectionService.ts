import { prisma } from "../config/database.config.js";
import { TaskStatus } from "@prisma/client";
import { selectAggregatorViaPoS, getMinerStake } from "../crypto/posSelection.js";
import { deriveFunctionalEncryptionKey, validateKeyDerivationInputs } from "../crypto/keyDerivation.js";
import { secureDeliverKey } from "../crypto/keyDelivery.js";
import { verifyMinerProof } from "./minerProofVerification.js";
import { isMinerEligible, getMinStake, getAvailableStake } from "../contracts/stakeRegistry.js";
import { normalizeMinerPublicKey } from "../utils/publicKey.js";
import { randomUUID } from "node:crypto";

const FINALIZATION_LEASE_MS = 5 * 60 * 1000;
const FINALIZATION_HEARTBEAT_MS = 30 * 1000;
const FINALIZATION_MAX_ATTEMPTS = 5;

/**
 * M2: Register a miner for a task
 * Algorithm 2 from BTP Report Section 4.3
 * 
 * Algorithm 2 Requirements:
 * 1. Miner submits response with public key (pki) and proof (proofi)
 * 2. VerifyMinerProof(r.pki, r.proofi, taskPool[taskID].meta.D) must return TRUE
 * 3. Only if proof is valid, miner is added to validMiners
 * 4. Miner selection and key derivation proceed only after proof verification
 */
export async function registerMiner(
  taskID: string,
  address: string,
  publicKey?: string,
  stake?: bigint,
  proof?: string,  // Algorithm 2: Miner proof (IPFS link or system proof)
  flClientUrl?: string  // FL Client service URL for distributed training
) {
  const normalizedAddress = address.toLowerCase();
  const normalizedPublicKey = publicKey?.trim()
    ? normalizeMinerPublicKey(publicKey)
    : undefined;

  // Check if task exists
  const task = await prisma.task.findUnique({
    where: { taskID }
  });

  if (!task) {
    throw new Error(`Task ${taskID} not found`);
  }

  if (task.aggregatorAddress) {
    throw new Error(`Task ${taskID} participant set is finalized`);
  }

  // Check if task is in a valid state for registration
  if (task.status !== TaskStatus.CREATED && task.status !== TaskStatus.OPEN) {
    throw new Error(`Task ${taskID} is not accepting miner registrations (status: ${task.status})`);
  }

  // Check if deadline has passed
  const now = BigInt(Math.floor(Date.now() / 1000));
  if (task.deadline < now) {
    throw new Error(`Task ${taskID} registration deadline has passed`);
  }

  // Algorithm 2: Verify miner proof (REQUIRED)
  if (!proof || proof.trim() === '') {
    throw new Error("Miner proof is required (Algorithm 2). Please provide IPFS link or system proof.");
  }
  if (!normalizedPublicKey) {
    throw new Error("Miner publicKey is required (Algorithm 2) and must be unique per miner.");
  }

  // Algorithm 2: VerifyMinerProof(r.pki, r.proofi, taskPool[taskID].meta.D)
  const proofValid = await verifyMinerProof(
    normalizedPublicKey,  // r.pki (miner public key)
    proof,                    // r.proofi (miner proof)
    task.dataset             // taskPool[taskID].meta.D (dataset requirements)
  );

  if (!proofValid) {
    throw new Error(`Miner proof verification failed (Algorithm 2). Proof must be valid IPFS link or system proof matching dataset requirements (${task.dataset}).`);
  }

  // Check if miner is already registered (using unique constraint)
  const existingMiner = await prisma.miner.findUnique({
    where: {
      taskID_address: {
        taskID,
        address: normalizedAddress
      }
    }
  });

  if (existingMiner) {
    throw new Error(`Miner ${address} is already registered for task ${taskID}`);
  }

  // Enforce unique miner public key per task.
  const taskMiners = await prisma.miner.findMany({
    where: {
      taskID,
      address: {
        not: normalizedAddress
      }
    },
    select: {
      address: true,
      publicKey: true
    }
  });
  const duplicateKeyMiner = taskMiners.find((m) => {
    if (!m.publicKey) return false;
    try {
      return normalizeMinerPublicKey(m.publicKey) === normalizedPublicKey;
    } catch {
      return m.publicKey.trim().toLowerCase() === normalizedPublicKey;
    }
  });
  if (duplicateKeyMiner) {
    throw new Error(
      `publicKey already registered by miner ${duplicateKeyMiner.address} for task ${taskID}. ` +
      "Each miner must use a unique keypair."
    );
  }

  // Algorithm 2.1: Validate miner has sufficient on-chain stake for PoS selection
  // Check eligibility from StakeRegistry contract
  let onChainStake: bigint;
  let isEligible: boolean;

  try {
    onChainStake = await getAvailableStake(address);
    isEligible = await isMinerEligible(address);
  } catch (error) {
    console.warn(`Error checking on-chain stake for miner ${address}:`, error);
    // If contract call fails, warn but allow registration (may be network issue)
    // PoS selection will validate stakes again and fail if invalid
    onChainStake = BigInt(0);
    isEligible = false;
  }

  // Warn if miner is not eligible (but allow registration - PoS selection will filter)
  if (!isEligible) {
    const minStake = await getMinStake().catch(() => BigInt(0));
    console.warn(
      `Miner ${address} registered for task ${taskID} but may not be eligible for aggregator selection. ` +
      `On-chain stake: ${onChainStake.toString()} wei, required: ${minStake.toString()} wei. ` +
      `Miner will not be selected as aggregator unless stake is sufficient.`
    );
  }

  // Algorithm 2: Only create miner if proof is valid
  // Create miner registration with public key, on-chain stake, verified proof, and FL client URL
  // Use on-chain stake for record-keeping (stake parameter is ignored, always use on-chain value)
  const miner = await prisma.$transaction(async (tx) => {
    // This row update is the registration/finalization lock. Finalization claims
    // the same task row before reading its verified participant set.
    const registrationSlot = await tx.task.updateMany({
      where: {
        taskID,
        status: { in: [TaskStatus.CREATED, TaskStatus.OPEN] },
        aggregatorAddress: null,
      },
      data: { updatedAt: new Date() },
    });
    if (registrationSlot.count !== 1) {
      throw new Error(`Task ${taskID} participant set is finalized`);
    }
    return tx.miner.create({
      data: {
        taskID,
        address: normalizedAddress,
        publicKey: normalizedPublicKey,
        stake: onChainStake,        // Use on-chain stake from StakeRegistry
        proof,
        proofVerified: true,
        flClientUrl: flClientUrl || null
      }
    });
  });

  // Algorithm 2: Only proceed with miner selection and key derivation after proof verification
  // Auto-finalize miners if we have enough (>= task.minMiners) with verified proofs
  const currentMiners = await prisma.miner.findMany({
    where: {
      taskID,
      proofVerified: true  // Only count miners with verified proofs
    }
  });

  // Get task-specific min miners requirement
  const minMinersRequired = task.minMiners || 3; // Default to 3 if not set (for legacy tasks)

  if (currentMiners.length >= minMinersRequired && task.status === TaskStatus.CREATED) {
    // Automatically finalize miners and select aggregator (Algorithm 2)
    // This only happens after all miners have verified proofs
    try {
      await finalizeMiners(taskID);
    } catch (err) {
      // If finalization fails, log but don't fail registration
      console.warn(`Failed to auto-finalize miners for task ${taskID}:`, err);
    }
  }

  return miner;
}

/**
 * M2: Finalize miners & select aggregator
 * Implements Algorithm 2 from BTP Report Section 4.3
 * 
 * Steps:
 * 1. PoS-based aggregator selection (Algorithm 2.1)
 * 2. NDD-FE key derivation (Algorithm 2.2)
 * 3. Secure key delivery (Algorithm 2.3)
 */
type FinalizeMinersOverrides = {
  selectAggregator?: typeof selectAggregatorViaPoS;
  validateKeyInputs?: typeof validateKeyDerivationInputs;
  deriveFunctionalKey?: typeof deriveFunctionalEncryptionKey;
  deliverFunctionalKey?: typeof secureDeliverKey;
};

export async function finalizeMiners(taskID: string, overrides: FinalizeMinersOverrides = {}) {
  const selectAggregator = overrides.selectAggregator ?? selectAggregatorViaPoS;
  const validateKeyInputs = overrides.validateKeyInputs ?? validateKeyDerivationInputs;
  const deriveFunctionalKey = overrides.deriveFunctionalKey ?? deriveFunctionalEncryptionKey;
  const deliverFunctionalKey = overrides.deliverFunctionalKey ?? secureDeliverKey;
  const task = await prisma.task.findUnique({ where: { taskID } });
  if (!task) throw new Error(`Task ${taskID} not found`);
  if (task.aggregatorAddress && task.status !== TaskStatus.AGGREGATING) {
    throw new Error(`Task ${taskID} participant set is already finalized`);
  }
  if (task.finalizationAttempts >= FINALIZATION_MAX_ATTEMPTS) {
    throw new Error(`Task ${taskID} M2 finalization retry limit reached; operator recovery is required`);
  }

  const now = new Date();
  const claimId = randomUUID();
  let claimed = 0;
  let previousStatus: TaskStatus | null = null;

  if (task.status === TaskStatus.CREATED || task.status === TaskStatus.OPEN) {
    previousStatus = task.status;
    const result = await prisma.task.updateMany({
      where: {
        taskID,
        status: task.status,
        finalizationAttempts: task.finalizationAttempts,
        aggregatorAddress: null,
        finalizationClaimId: null,
        finalizationLeaseExpiresAt: null,
      },
      data: {
        status: TaskStatus.AGGREGATING,
        finalizationClaimId: claimId,
        finalizationLeaseExpiresAt: new Date(now.getTime() + FINALIZATION_LEASE_MS),
        finalizationPreviousStatus: previousStatus,
        finalizationAttempts: { increment: 1 },
      },
    });
    claimed = result.count;
  } else if (task.status === TaskStatus.AGGREGATING) {
    // New claims are recoverable when their database-backed lease expires.
    // Legacy interrupted claims have no lease fields; recover those only after
    // the task row has been inactive for a full lease interval.
    const legacyStaleBefore = new Date(now.getTime() - FINALIZATION_LEASE_MS);
    const expiredClaim = task.finalizationLeaseExpiresAt !== null && task.finalizationLeaseExpiresAt <= now;
    const abandonedLegacyClaim = task.aggregatorAddress === null &&
      task.finalizationLeaseExpiresAt === null && task.finalizationClaimId === null &&
      task.updatedAt <= legacyStaleBefore;
    if (expiredClaim || abandonedLegacyClaim) {
      const result = await prisma.task.updateMany({
        where: {
          taskID,
          status: TaskStatus.AGGREGATING,
          finalizationAttempts: task.finalizationAttempts,
          aggregatorAddress: task.aggregatorAddress,
          ...(expiredClaim
            ? { finalizationLeaseExpiresAt: { lte: now } }
            : { aggregatorAddress: null, finalizationLeaseExpiresAt: null, finalizationClaimId: null, updatedAt: { lte: legacyStaleBefore } }),
        },
        data: {
          finalizationClaimId: claimId,
          finalizationLeaseExpiresAt: new Date(now.getTime() + FINALIZATION_LEASE_MS),
          finalizationAttempts: { increment: 1 },
        },
      });
      claimed = result.count;
      previousStatus = task.finalizationPreviousStatus;
    }
  }

  if (claimed !== 1) {
    throw new Error(`Task ${taskID} finalization is active, completed, or not recoverable yet`);
  }

  let selectedAggregator = task.aggregatorAddress;
  let leaseLost = false;
  const heartbeat = setInterval(() => {
    void prisma.task.updateMany({
      where: { taskID, status: TaskStatus.AGGREGATING, finalizationClaimId: claimId },
      data: { finalizationLeaseExpiresAt: new Date(Date.now() + FINALIZATION_LEASE_MS) },
    }).then((result) => {
      if (result.count !== 1) leaseLost = true;
    }).catch(() => { leaseLost = true; });
  }, FINALIZATION_HEARTBEAT_MS);
  heartbeat.unref?.();

  const assertClaim = async () => {
    if (leaseLost) throw new Error(`Task ${taskID} finalization lease was lost`);
    const renewed = await prisma.task.updateMany({
      where: { taskID, status: TaskStatus.AGGREGATING, finalizationClaimId: claimId },
      data: { finalizationLeaseExpiresAt: new Date(Date.now() + FINALIZATION_LEASE_MS) },
    });
    if (renewed.count !== 1) throw new Error(`Task ${taskID} finalization lease was lost`);
  };

  try {

  // Get task-specific min/max miners requirements
  const minMinersRequired = task.minMiners || 3; // Default to 3 if not set (for legacy tasks)
  const maxMinersAllowed = task.maxMiners || 5; // Default to 5 if not set (for legacy tasks)

  // Algorithm 2: Only consider miners with verified proofs
  const miners = await prisma.miner.findMany({
    where: {
      taskID,
      proofVerified: true  // Algorithm 2: Only miners with verified proofs
    },
    orderBy: {
      address: 'asc' // Deterministic order
    }
  });

  if (miners.length < minMinersRequired) {
    throw new Error(`Insufficient miners with verified proofs (Algorithm 2). Need at least ${minMinersRequired}, have ${miners.length}`);
  }

  // Check if we exceed max miners (warn - aggregator will cap submissions during aggregation)
  if (miners.length > maxMinersAllowed) {
    console.warn(
      `Task ${taskID} has ${miners.length} miners with verified proofs, but maxMiners is set to ${maxMinersAllowed}. ` +
      `Aggregator will cap submissions at ${maxMinersAllowed} during aggregation.`
    );
  }

  // Step 1: PoS-based aggregator selection (Algorithm 2.1)
  // Note: All eligible miners can be selected as aggregator, but aggregation will cap at maxMiners
  const aggregatorAddress = selectedAggregator || await selectAggregator(taskID);
  if (!selectedAggregator) {
    const persistedSelection = await prisma.task.updateMany({
      where: { taskID, status: TaskStatus.AGGREGATING, finalizationClaimId: claimId, aggregatorAddress: null },
      data: {
        aggregatorAddress: aggregatorAddress.toLowerCase(),
        finalizationLeaseExpiresAt: new Date(Date.now() + FINALIZATION_LEASE_MS),
      },
    });
    if (persistedSelection.count !== 1) throw new Error(`Task ${taskID} lost its finalization claim while storing aggregator selection`);
    selectedAggregator = aggregatorAddress.toLowerCase();
  }
  await assertClaim();

  // Legacy NDD-FE tasks use the historical metadata-derived key path. NIFE v2
  // receives coordinate keys only from the publisher-operated authority after
  // its exact accepted-set manifest is finalized; do not derive or deliver a
  // legacy skFE during v2 M2 finalization.
  let skFE: bigint | null = null;
  let keyDelivered = false;

  if (task.protocolVersion !== "nife_p256_coord_v2") {
    const canDeriveKey = await validateKeyInputs(taskID);
    if (!canDeriveKey) {
      console.warn(`Cannot derive key for task ${taskID}: missing public keys or nonce`);
      // Continue without key derivation (fallback mode) for legacy tasks only.
    }
    if (canDeriveKey) {
      try {
        skFE = await deriveFunctionalKey(taskID);

        // Step 4: Secure key delivery (Algorithm 2.3)
        await deliverFunctionalKey(taskID, aggregatorAddress, skFE);
        keyDelivered = true;
      } catch (err) {
        console.warn(`Key derivation/delivery failed for task ${taskID}:`, err);
        // Continue without key derivation (fallback: aggregator uses env var)
      }
    }
  }

  // Update task status and store aggregator
  const completed = await prisma.task.updateMany({
    where: { taskID, status: TaskStatus.AGGREGATING, finalizationClaimId: claimId },
    data: {
      status: TaskStatus.OPEN,
      aggregatorAddress: aggregatorAddress.toLowerCase(),
      finalizationClaimId: null,
      finalizationLeaseExpiresAt: null,
      finalizationPreviousStatus: null,
      finalizationFailedAt: null,
    }
  });
  if (completed.count !== 1) throw new Error(`Task ${taskID} finalization completion lost its claim`);

  return {
    aggregator: aggregatorAddress,
    minerCount: miners.length,
    keyDerived: skFE !== null,
    keyDelivered
  };
  } catch (error) {
    if (!selectedAggregator) {
      // No selection was committed and no participant-set dependent metadata
      // was written; restore the prior registration state when it is known.
      await prisma.task.updateMany({
        where: { taskID, status: TaskStatus.AGGREGATING, finalizationClaimId: claimId, aggregatorAddress: null },
        data: {
          status: previousStatus ?? TaskStatus.AGGREGATING,
          finalizationClaimId: null,
          finalizationLeaseExpiresAt: null,
          finalizationPreviousStatus: null,
          finalizationFailedAt: new Date(),
        },
      });
    } else {
      // Keep the participant set locked and the same aggregator selected. An
      // immediate retry can reclaim this expired claim and repeat idempotently.
      await prisma.task.updateMany({
        where: { taskID, status: TaskStatus.AGGREGATING, finalizationClaimId: claimId },
        data: {
          finalizationClaimId: null,
          finalizationLeaseExpiresAt: new Date(),
          finalizationFailedAt: new Date(),
        },
      });
    }
    throw error;
  } finally {
    clearInterval(heartbeat);
  }
}
