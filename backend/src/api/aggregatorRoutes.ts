import { Router } from "express";
import { submitGradient } from "../services/trainingService.js";
import { CandidateSubmissionError, submitCandidate } from "../services/aggregationService.js";
import { publishOnChain } from "../services/publisherService.js";
import { triggerAggregation, getAggregatorStatus } from "../services/aggregatorOrchestrationService.js";
import { requireFields } from "../middleware/validation.js";
import { normalizeWalletAddress, requireWalletAuth } from "../middleware/auth.js";
import { requireInternalAggregatorAuth } from "../middleware/internalAggregatorAuth.js";
import {
  getNifeV2Session, getNifeV2Submissions, storeAuthorizedNifeV2Session,
  storeNifeV2Finalization, submitNifeV2Gradient,
} from "../services/nifeV2Service.js";

const router = Router();

// NIFE v2 opaque session relay. The descriptor is publisher-authority signed;
// this endpoint stores no publisher or aggregator private key material.
router.post("/nife-v2/session", requireInternalAggregatorAuth, async (req, res, next) => {
  try {
    const session = await storeAuthorizedNifeV2Session(req.body?.descriptor);
    res.status(201).json({ sessionID: session.sessionID, descriptorHash: session.descriptorHash, status: session.status });
  } catch (error) { next(error); }
});

router.get("/nife-v2/session/:taskID", requireWalletAuth("aggregator.list-submissions"), async (req, res, next) => {
  try {
    const session = await getNifeV2Session(req.params.taskID, (req as any).walletAddress);
    res.json(session);
  } catch (error) { next(error); }
});

router.get("/nife-v2/submissions/:taskID", requireWalletAuth("aggregator.list-submissions"), async (req, res, next) => {
  try {
    const submissions = await getNifeV2Submissions(req.params.taskID, (req as any).walletAddress);
    res.json(_serializeBigInts(submissions));
  } catch (error) { next(error); }
});

router.post(
  "/nife-v2/submit-update",
  requireWalletAuth("aggregator.submit-update"),
  async (req, res, next) => {
    try {
      const body = req.body || {};
      const result = await submitNifeV2Gradient({
        taskID: body.taskID,
        minerAddress: body.minerAddress,
        authenticatedWalletAddress: (req as any).walletAddress,
        minerPublicKey: body.miner_pk,
        scoreCommit: body.scoreCommit,
        encryptedHash: body.encryptedHash,
        protocolVersion: body.protocolVersion,
        round: body.round,
        sessionID: body.sessionID,
        ctr: body.ctr,
        totalSize: body.totalSize,
        nonzeroIndices: body.nonzeroIndices,
        payloadHash: body.payloadHash,
        envelopeHash: body.envelopeHash,
        descriptorHash: body.descriptorHash,
        signedManifest: body.signedManifest,
        minerSignature: body.minerSignature,
        envelope: body.envelope,
      });
      res.status(201).json({ status: "SUBMITTED", id: result.id });
    } catch (error) { next(error); }
  },
);

router.post(
  "/nife-v2/finalize",
  requireWalletAuth("aggregator.nife-v2-finalize"),
  async (req, res, next) => {
    try {
      const result = await storeNifeV2Finalization({
        taskID: req.body?.taskID,
        callerAddress: (req as any).walletAddress,
        sessionID: req.body?.sessionID,
        finalManifest: req.body?.finalManifest,
        aggregatorSignature: req.body?.aggregatorSignature,
        publisherApproval: req.body?.publisherApproval,
        functionalKeyEnvelope: req.body?.functionalKeyEnvelope,
      });
      res.json({ status: result.status, sessionID: result.sessionID,
        finalManifestHash: result.finalManifestHash });
    } catch (error) { next(error); }
  },
);

function _toStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((v) => String(v));
}

function _serializeBigInts<T>(obj: T): T {
  return JSON.parse(
    JSON.stringify(obj, (_key, value) =>
      typeof value === "bigint" ? value.toString() : value
    )
  ) as T;
}

/**
 * M3: Miner submits encrypted update metadata
 * Algorithm 3: Accepts ciphertext (encrypted gradient) for aggregator decryption
 */
router.post(
  "/submit-update",
  requireFields([
    "taskID",
    "minerAddress",
    "miner_pk",
    "scoreCommit",
    "encryptedHash",
    "ciphertext",
    "minerSignature",
    "message",
    "signature"
  ]),
  requireWalletAuth("aggregator.submit-update"),
  async (req, res, next) => {
    try {
      await submitGradient({
        taskID: req.body.taskID,
        minerAddress: req.body.minerAddress,
        authenticatedWalletAddress: (req as any).walletAddress,
        minerPublicKey: req.body.miner_pk, // Public key used for miner signature verification
        scoreCommit: req.body.scoreCommit,
        encryptedHash: req.body.encryptedHash,
        ciphertext: typeof req.body.ciphertext === "string"
          ? req.body.ciphertext
          : req.body.ciphertext_concat,
        signedCiphertextConcat: req.body.ciphertext_concat,
        signature: req.body.minerSignature // P-256 signature; wallet auth uses req.body.signature
      });

      res.json({ status: "SUBMITTED" });
    } catch (err) {
      next(err);
    }
  }
);

/**
 * M4: Aggregator submits candidate block metadata
 */
router.post(
  "/submit-candidate",
  requireInternalAggregatorAuth,
  requireFields([
    "taskID",
    "round",
    "modelHash",
    "modelLink",
    "accuracy",
    "miners",
    "scoreCommits",
    "aggregatorPK",
    "hash",
    "signatureA",
    "timestamp",
  ]),
  async (req, res, next) => {
    try {
      const {
        taskID,
        round,
        modelHash,
        modelLink,
        accuracy,
        miners,
        scoreCommits,
        aggregatorPK,
        hash,
        signatureA,
        artifactHash,
        modelMetadata,
        timestamp,
      } = req.body;

      const parsedAccuracy = BigInt(accuracy);
      const parsedTimestamp = BigInt(timestamp);

      const block = await submitCandidate(
        taskID,
        modelHash,
        parsedAccuracy,
        {
          modelLink,
          round: Number(round),
          participants: _toStringArray(miners),
          scoreCommits: _toStringArray(scoreCommits),
          aggregatorPK: typeof aggregatorPK === "string" ? aggregatorPK : String(aggregatorPK),
          candidateHash: typeof hash === "string" ? hash : String(hash),
          signatureA: typeof signatureA === "string" ? signatureA : String(signatureA),
          artifactHash: artifactHash === undefined || artifactHash === null ? undefined : String(artifactHash),
          modelMetadata,
          candidateTimestamp: parsedTimestamp,
        }
      );

      res.json(_serializeBigInts(block));
    } catch (err) {
      if (err instanceof CandidateSubmissionError) {
        return res.status(err.statusCode).json({ error: err.message });
      }
      next(err);
    }
  }
);

/**
 * M6 publication route factory lets tests replace only the chain service while
 * keeping the production wallet-auth and selected-aggregator checks intact.
 */
export function createM6PublicationRouter(
  publishTask: typeof publishOnChain = publishOnChain
) {
  const publicationRouter = Router();
  publicationRouter.post(
    "/",
    requireFields(["taskID", "address", "message", "signature"]),
    requireWalletAuth("aggregator.publish"),
    async (req, res, next) => {
      try {
        const { taskID } = req.body;
        if (typeof taskID !== "string" || taskID.length === 0) {
          return res.status(400).json({ error: "taskID must be a non-empty string" });
        }
        const authenticatedAddress = ((req as any).walletAddress || "").toLowerCase();
        const { prisma } = await import("../config/database.config.js");

        const task = await prisma.task.findUnique({
          where: { taskID },
          select: { publisher: true, aggregatorAddress: true, status: true },
        });

        if (!task) {
          return res.status(404).json({ error: "Task not found" });
        }

        if (!task.aggregatorAddress) {
          return res.status(400).json({
            error: "Task has no selected aggregator yet",
            taskID,
          });
        }

        if ((task.aggregatorAddress || "").toLowerCase() !== authenticatedAddress) {
          return res.status(403).json({
            error: "Unauthorized: only selected aggregator can publish block (strict M6)",
            taskID,
            aggregator: task.aggregatorAddress,
            publisher: task.publisher,
            caller: authenticatedAddress,
          });
        }

        if (!["AGGREGATING", "VERIFIED", "REVEAL_OPEN"].includes(String(task.status))) {
          return res.status(409).json({
            error: "Task is not eligible for publication",
            taskID,
          });
        }

        const txHash = await publishTask(taskID);
        res.json({ txHash });
      } catch (err) {
        next(err);
      }
    }
  );
  return publicationRouter;
}

router.use("/publish", createM6PublicationRouter());

/**
 * M2: Fetch delivered skFE key for aggregator
 * Algorithm 2.3: Returns encrypted key (for verification)
 * 
 * NOTE: Since encryption is hash-based (not reversible), aggregator should
 * derive skFE directly using /key-derivation/:taskID endpoint instead.
 */
router.get(
  "/key/:taskID",
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const { aggregatorAddress } = req.query;

      if (!aggregatorAddress) {
        return res.status(400).json({ error: "aggregatorAddress required" });
      }

      const { fetchDeliveredKey } = await import("../crypto/keyDelivery.js");
      const encryptedKey = await fetchDeliveredKey(taskID, aggregatorAddress as string);

      if (!encryptedKey) {
        return res.status(404).json({ error: "Key not delivered for this task" });
      }

      res.json({ encryptedKey });
    } catch (err) {
      next(err);
    }
  }
);

/**
 * M2: Get key derivation metadata for aggregator
 * Algorithm 2.2: Returns inputs needed to derive skFE deterministically
 * 
 * Since key derivation is deterministic, aggregator can derive skFE
 * using the same method as backend: H(publisher || minerPKs || taskID || nonceTP)
 */
router.get(
  "/key-derivation/:taskID",
  requireInternalAggregatorAuth,
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const { prisma } = await import("../config/database.config.js");
      const { getVerifiedParticipantPublicKeys } = await import("../crypto/verifiedParticipants.js");

      const task = await prisma.task.findUnique({
        where: { taskID },
      });

      if (!task) {
        return res.status(404).json({ error: "Task not found" });
      }
      if (task.protocolVersion === "nife_p256_coord_v2") {
        return res.status(409).json({ error: "Legacy key derivation is disabled for NIFE v2 tasks" });
      }

      // Check if aggregator is selected
      if (!task.aggregatorAddress) {
        const minMinersRequired = task.minMiners || 3;
        return res.status(400).json({
          error: `Aggregator not selected yet. Need at least ${minMinersRequired} verified miners.`
        });
      }

      let participants: string[];
      try {
        participants = await getVerifiedParticipantPublicKeys(taskID);
      } catch (error: any) {
        return res.status(400).json({ error: error?.message || "Invalid verified participant set" });
      }
      if (participants.length < (task.minMiners || 3)) {
        return res.status(400).json({ error: "Insufficient verified miners for key derivation" });
      }

      // Aggregation metadata (Algorithm 4):
      // Use deterministic participant ordering and uniform integer weights.
      // Aggregator expects weights.length === participants.length.
      const weights = participants.map(() => 1);

      // Return metadata for key derivation
      res.json({
        taskID: task.taskID,
        publisher: task.publisher.toLowerCase(),
        minerPublicKeys: participants,
        participants,
        weights,
        nonceTP: task.nonceTP,
        aggregatorAddress: task.aggregatorAddress,
        minerCount: participants.length,
        minMiners: task.minMiners || 3,
        maxMiners: task.maxMiners || 5,
        targetAccuracy: (task as any).targetAccuracy || 0.8,
        currentRound: (task as any).currentRound || 1
      });
    } catch (err) {
      next(err);
    }
  }
);

/**
 * POST /aggregator/:taskID/start
 * Trigger aggregator for a specific task
 */
router.post(
  "/:taskID/start",
  requireWalletAuth("aggregator.start"),
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const aggregatorAddress = (req as any).walletAddress || req.body.aggregatorAddress;

      if (!aggregatorAddress) {
        return res.status(400).json({
          error: "Aggregator address is required"
        });
      }

      const result = await triggerAggregation(taskID, aggregatorAddress);

      if (result.success) {
        res.json({ success: true, message: result.message });
      } else {
        res.status(400).json({
          success: false,
          error: result.message,
          message: result.message
        });
      }
    } catch (err: any) {
      // Handle errors from triggerAggregation (task not found, address mismatch, etc.)
      const errorMessage = err?.message || "Failed to start aggregation";
      return res.status(400).json({
        success: false,
        error: errorMessage,
        message: errorMessage
      });
    }
  }
);

/**
 * GET /aggregator/:taskID/status
 * Get aggregator status for a task
 */
router.get(
  "/:taskID/status",
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const status = await getAggregatorStatus(taskID);
      res.json(status);
    } catch (err) {
      next(err);
    }
  }
);

/**
 * GET /aggregator/:taskID/submissions
 * Algorithm 3: Get all miner submissions with ciphertext for aggregator (local service)
 * Returns full submission data including encrypted gradients (ciphertext)
 * SECURITY: Requires a fresh wallet proof from the selected task aggregator.
 * 
 * Used by the task-scoped aggregator receiver. Wallet proof is sent in headers
 * so the signed message and nonce do not appear in the URL.
 */
router.get(
  "/:taskID/submissions",
  requireWalletAuth("aggregator.list-submissions"),
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const { prisma } = await import("../config/database.config.js");

      // Get task to verify aggregator
      const task = await prisma.task.findUnique({ where: { taskID } });

      if (!task) {
        return res.status(404).json({ error: "Task not found" });
      }
      if (task.protocolVersion === "nife_p256_coord_v2") {
        return res.status(409).json({ error: "NIFE v2 submissions require the opaque v2 retrieval route" });
      }

      const authenticatedAddress = (req as any).walletAddress as string;
      if (!task.aggregatorAddress || normalizeWalletAddress(task.aggregatorAddress) !== authenticatedAddress) {
        return res.status(403).json({ error: "Only the selected task aggregator can retrieve submissions" });
      }

      // IMPORTANT:
      // Return lightweight submission metadata only.
      // Full ciphertext is fetched per-submission via dedicated endpoint to avoid
      // huge JSON payloads causing `RangeError: Invalid string length`.
      const gradients = await prisma.gradient.findMany({
        where: { taskID, round: task.currentRound },
        select: {
          id: true,
          taskID: true,
          minerAddress: true,
          round: true,
          scoreCommit: true,
          encryptedHash: true,
          signature: true,
          createdAt: true,
          miner: {
            select: {
              address: true,
              publicKey: true
            }
          }
        },
        orderBy: { createdAt: "asc" }
      });

      const submissions = gradients.map((grad) => ({
        id: grad.id,
        taskID: taskID,
        task_id: taskID, // python aggregator compatibility
        miner_address: (grad.miner?.address || grad.minerAddress).toLowerCase(),
        miner_pk: grad.miner?.publicKey || null,
        encrypted_hash: grad.encryptedHash,
        encryptedHash: grad.encryptedHash, // camelCase compatibility
        score_commit: grad.scoreCommit,
        scoreCommit: grad.scoreCommit, // camelCase compatibility
        signature: grad.signature,
        submitted_at: grad.createdAt.toISOString(),
        ciphertext: null, // fetched via per-submission endpoint
      }));

      res.json(submissions);
    } catch (err) {
      next(err);
    }
  }
);

/**
 * GET /aggregator/:taskID/submissions/:gradientID/ciphertext
 * Fetch full ciphertext for a single submission after selected-aggregator wallet authentication.
 */
router.get(
  "/:taskID/submissions/:gradientID/ciphertext",
  requireWalletAuth("aggregator.get-submission-ciphertext", (req) => `${req.params.taskID}:${req.params.gradientID}`),
  async (req, res, next) => {
    try {
      const { taskID, gradientID } = req.params;
      const { prisma } = await import("../config/database.config.js");

      const task = await prisma.task.findUnique({
        where: { taskID },
        select: { aggregatorAddress: true, protocolVersion: true },
      });
      const authenticatedAddress = (req as any).walletAddress as string;
      if (!task) return res.status(404).json({ error: "Task not found" });
      if (task.protocolVersion === "nife_p256_coord_v2") return res.status(409).json({ error: "Legacy ciphertext retrieval is disabled for NIFE v2 tasks" });
      if (!task.aggregatorAddress || normalizeWalletAddress(task.aggregatorAddress) !== authenticatedAddress) {
        return res.status(403).json({ error: "Only the selected task aggregator can retrieve ciphertext" });
      }

      // Fetch ciphertext only for the requested submission after authorization.
      // Use unique-id lookup to reduce DB work, then enforce task match in code.
      const gradient = await prisma.gradient.findUnique({
        where: { id: gradientID },
        select: {
          id: true,
          taskID: true,
          ciphertext: true
        }
      });

      if (!gradient) {
        return res.status(404).json({ error: "Submission not found" });
      }
      if (gradient.taskID !== taskID) {
        return res.status(404).json({ error: "Submission not found for task" });
      }

      let ciphertext: any = gradient.ciphertext;
      if (typeof ciphertext === "string") {
        try {
          ciphertext = JSON.parse(ciphertext);
        } catch {
          ciphertext = [ciphertext];
        }
      }

      res.json({
        id: gradient.id,
        taskID: gradient.taskID,
        ciphertext
      });
    } catch (err) {
      next(err);
    }
  }
);

/**
 * POST /aggregator/:taskID/submissions
 * Algorithm 3: Get all miner submissions with ciphertext for aggregator
 * Returns full submission data including encrypted gradients (ciphertext)
 * SECURITY: Only accessible by the selected aggregator
 * 
 * Note: Changed to POST to support wallet authentication (signature in body)
 * This endpoint is for frontend/UI access with wallet authentication
 */
router.post(
  "/:taskID/submissions",
  requireWalletAuth("aggregator.list-submissions"),
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const { prisma } = await import("../config/database.config.js");

      // Get authenticated aggregator address from wallet auth
      const authenticatedAddress = (req as any).walletAddress;
      if (!authenticatedAddress) {
        return res.status(401).json({ error: "Wallet authentication required" });
      }

      // Get task to verify aggregator
      const task = await prisma.task.findUnique({
        where: { taskID },
        include: {
          miners: {
            where: { proofVerified: true },
            orderBy: { address: 'asc' },
            select: {
              address: true
            }
          }
        }
      });

      if (!task) {
        return res.status(404).json({ error: "Task not found" });
      }
      if (task.protocolVersion === "nife_p256_coord_v2") {
        return res.status(409).json({ error: "NIFE v2 submissions require the opaque v2 retrieval route" });
      }

      // Use aggregator from database (set by PoS selection in finalizeMiners)
      // If not set, try to trigger PoS selection
      let aggregatorAddress = task.aggregatorAddress;
      if (!aggregatorAddress && task.miners.length >= (task.minMiners || 3)) {
        // Check if miners have verified proofs (required for PoS)
        const minersWithProofs = task.miners.filter((m: any) => m.proofVerified);
        if (minersWithProofs.length >= (task.minMiners || 3)) {
          try {
            const { finalizeMiners } = await import("../services/minerSelectionService.js");
            const result = await finalizeMiners(taskID);
            aggregatorAddress = result.aggregator;
          } catch (err: any) {
            console.warn(`Failed to finalize miners for task ${taskID}:`, err.message);
            // Don't fallback to first miner - return error instead
            return res.status(400).json({
              error: "Aggregator not selected yet. PoS selection failed.",
              details: err.message
            });
          }
        }
      }

      // SECURITY: Verify authenticated address is the selected aggregator
      if (!aggregatorAddress || authenticatedAddress.toLowerCase() !== aggregatorAddress.toLowerCase()) {
        return res.status(403).json({
          error: "Unauthorized: Only the selected aggregator can access submissions",
          message: aggregatorAddress
            ? `This endpoint is restricted to aggregator ${aggregatorAddress}. Your address: ${authenticatedAddress}`
            : "Aggregator not selected yet for this task"
        });
      }

      // Get all gradients (submissions) for this task
      // NOTE: For the dashboard view we intentionally do NOT load the
      // ciphertext blob to avoid huge string allocations in Node/Prisma.
      const gradients = await prisma.gradient.findMany({
        where: { taskID },
        select: {
          id: true,
          taskID: true,
          minerAddress: true,
          scoreCommit: true,
          encryptedHash: true,
          signature: true,
          status: true,
          createdAt: true,
          miner: {
            select: {
              address: true,
              publicKey: true,
            },
          },
        },
        orderBy: { createdAt: "asc" },
      });

      // Transform to aggregator-expected format (without ciphertext)
      const submissions = gradients.map((grad) => ({
        id: grad.id,
        taskID: grad.taskID,
        minerAddress: grad.minerAddress,
        miner_pk: grad.minerAddress, // For aggregator compatibility
        publicKey: grad.miner?.publicKey || null,
        scoreCommit: grad.scoreCommit,
        encryptedHash: grad.encryptedHash,
        ciphertext: null,
        signature: grad.signature || null,
        status: grad.status,
        submittedAt: grad.createdAt.toISOString(),
      }));

      res.json(submissions);
    } catch (err) {
      next(err);
    }
  }
);

/**
 * POST /aggregator/:taskID/submissions/:gradientID
 * Fetch full ciphertext for a single submission (dashboard on-demand view).
 *
 * SECURITY: Only accessible by the selected aggregator (wallet-authenticated).
 */
router.post(
  "/:taskID/submissions/:gradientID",
  requireWalletAuth("aggregator.get-submission-ciphertext", (req) => `${req.params.taskID}:${req.params.gradientID}`),
  async (req, res, next) => {
    try {
      const { taskID, gradientID } = req.params;
      const { prisma } = await import("../config/database.config.js");

      // Get authenticated aggregator address from wallet auth
      const authenticatedAddress = (req as any).walletAddress;
      if (!authenticatedAddress) {
        return res.status(401).json({ error: "Wallet authentication required" });
      }

      // Get task to verify aggregator
      const task = await prisma.task.findUnique({
        where: { taskID },
        select: {
          aggregatorAddress: true,
          minMiners: true,
          protocolVersion: true,
        },
      });

      if (!task) {
        return res.status(404).json({ error: "Task not found" });
      }
      if (task.protocolVersion === "nife_p256_coord_v2") {
        return res.status(409).json({ error: "Legacy ciphertext retrieval is disabled for NIFE v2 tasks" });
      }

      const { aggregatorAddress } = task;

      // SECURITY: Verify authenticated address is the selected aggregator
      if (!aggregatorAddress || authenticatedAddress.toLowerCase() !== aggregatorAddress.toLowerCase()) {
        return res.status(403).json({
          error: "Unauthorized: Only the selected aggregator can access submissions",
          message: aggregatorAddress
            ? `This endpoint is restricted to aggregator ${aggregatorAddress}. Your address: ${authenticatedAddress}`
            : "Aggregator not selected yet for this task",
        });
      }

      // Fetch the specific gradient with ciphertext
      const gradient = await prisma.gradient.findFirst({
        where: {
          id: gradientID,
          taskID,
        },
        include: {
          miner: {
            select: {
              address: true,
              publicKey: true,
            },
          },
        },
      });

      if (!gradient) {
        return res.status(404).json({ error: "Submission not found" });
      }

      // Parse ciphertext JSON (single row -> safe for memory)
      let ciphertext: any = null;
      if (gradient.ciphertext) {
        if (typeof gradient.ciphertext === "string") {
          try {
            ciphertext = JSON.parse(gradient.ciphertext);
          } catch {
            ciphertext = [gradient.ciphertext];
          }
        }
      }

      const submission = {
        id: gradient.id,
        taskID: gradient.taskID,
        minerAddress: gradient.minerAddress,
        miner_pk: gradient.miner?.address || gradient.minerAddress,
        publicKey: gradient.miner?.publicKey || null,
        scoreCommit: gradient.scoreCommit,
        encryptedHash: gradient.encryptedHash,
        ciphertext,
        signature: gradient.signature || null,
        status: gradient.status,
        submittedAt: gradient.createdAt.toISOString(),
      };

      res.json(submission);
    } catch (err) {
      next(err);
    }
  }
);

/**
 * POST /aggregator/:taskID/key-status
 * Algorithm 2: Get skFE derivation status and metadata
 * Returns key derivation information for the aggregator dashboard
 * SECURITY: Only accessible by the selected aggregator
 * 
 * Note: Changed to POST to support wallet authentication (signature in body)
 */
router.post(
  "/:taskID/key-status",
  requireWalletAuth("aggregator.key-status"),
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const { prisma } = await import("../config/database.config.js");

      // Get authenticated aggregator address from wallet auth
      const authenticatedAddress = (req as any).walletAddress;
      if (!authenticatedAddress) {
        return res.status(401).json({ error: "Wallet authentication required" });
      }

      // Get task with miners
      const task = await prisma.task.findUnique({
        where: { taskID },
        include: {
          miners: {
            where: { proofVerified: true },
            orderBy: { address: 'asc' },
            select: {
              address: true,
              publicKey: true
            }
          }
        }
      });

      if (!task) {
        return res.status(404).json({ error: "Task not found" });
      }

      // Use aggregator from database (set by PoS selection in finalizeMiners)
      // If not set, try to trigger PoS selection
      let aggregatorAddress = task.aggregatorAddress;
      if (!aggregatorAddress && task.miners.length >= (task.minMiners || 3)) {
        // Check if miners have verified proofs (required for PoS)
        const minersWithProofs = task.miners.filter((m: any) => m.proofVerified);
        if (minersWithProofs.length >= (task.minMiners || 3)) {
          try {
            const { finalizeMiners } = await import("../services/minerSelectionService.js");
            const result = await finalizeMiners(taskID);
            aggregatorAddress = result.aggregator;
          } catch (err: any) {
            console.warn(`Failed to finalize miners for task ${taskID}:`, err.message);
            // Don't fallback to first miner - return error instead
            return res.status(400).json({
              error: "Aggregator not selected yet. PoS selection failed.",
              details: err.message
            });
          }
        }
      }

      // Check if aggregator is selected (either in DB or computed)
      if (!aggregatorAddress) {
        const minMinersRequired = task.minMiners || 3;
        return res.json({
          taskID,
          keyDerived: false,
          aggregatorSelected: false,
          message: `Aggregator not selected yet. Need at least ${minMinersRequired} verified miners.`,
          minerCount: task.miners.length,
          requiredMiners: minMinersRequired
        });
      }

      // SECURITY: Verify authenticated address is the selected aggregator
      if (authenticatedAddress.toLowerCase() !== aggregatorAddress.toLowerCase()) {
        return res.status(403).json({
          error: "Unauthorized: Only the selected aggregator can access key derivation metadata",
          message: `This endpoint is restricted to aggregator ${aggregatorAddress}. Your address: ${authenticatedAddress}`
        });
      }

      // Check if key delivery exists
      const keyDelivery = await prisma.keyDelivery.findUnique({
        where: {
          taskID_aggregatorAddress: {
            taskID,
            aggregatorAddress: aggregatorAddress.toLowerCase()
          }
        }
      });

      // Prepare derivation metadata
      const minersWithPKs = task.miners.filter(m => m.publicKey);
      const minMinersRequired = task.minMiners || 3;
      const canDerive = minersWithPKs.length === task.miners.length && task.miners.length >= minMinersRequired;

      return res.json({
        taskID,
        keyDerived: !!keyDelivery || canDerive,
        aggregatorSelected: true,
        aggregatorAddress: aggregatorAddress,
        publisher: task.publisher.toLowerCase(),
        minerCount: task.miners.length,
        minersWithPublicKeys: minersWithPKs.length,
        canDerive,
        derivationMetadata: canDerive ? {
          publisher: task.publisher.toLowerCase(),
          minerPublicKeys: minersWithPKs.map(m => m.publicKey).sort(),
          nonceTP: task.nonceTP,
          aggregatorAddress: aggregatorAddress.toLowerCase()
        } : null,
        keyDelivered: !!keyDelivery,
        keyDeliveredAt: keyDelivery?.deliveredAt.toISOString() || null,
        derivationMethod: "Algorithm 2.2: H(publisher || minerPKs || taskID || nonceTP)"
      });
    } catch (err) {
      next(err);
    }
  }
);

/**
 * Algorithm 4 (Lines 35-40): Aggregator triggers a new round
 * This happens if accuracy is below target.
 * It clears previous gradients and increments the round counter.
 */
router.post(
  "/:taskID/reset-round",
  requireWalletAuth("aggregator.reset-round", (req) => {
    const round = req.body?.expectedRound;
    return Number.isSafeInteger(round) && round >= 1
      ? `${req.params.taskID}:round:${round}`
      : undefined;
  }),
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const { modelLink } = req.body || {};
      const expectedRound = req.body?.expectedRound;
      const authenticatedAddress = (req as any).walletAddress as string | undefined;
      const { prisma } = await import("../config/database.config.js");
      const authorizationTask = await prisma.task.findUnique({
        where: { taskID }, select: { aggregatorAddress: true, currentRound: true }
      });
      if (!authorizationTask) return res.status(404).json({ error: "Task not found" });
      if (!authenticatedAddress || !authorizationTask.aggregatorAddress ||
          normalizeWalletAddress(authenticatedAddress) !== normalizeWalletAddress(authorizationTask.aggregatorAddress)) {
        return res.status(403).json({ error: "Only the selected aggregator may reset this task round" });
      }
      if (authorizationTask.currentRound !== expectedRound) {
        return res.status(409).json({ error: "Task round changed before reset could be applied" });
      }
      const { resetRound } = await import("../services/aggregationService.js");

      let task;
      try {
        task = await resetRound(taskID, modelLink, expectedRound);
      } catch (error: any) {
        if (error?.message === "Task round changed before reset could be applied") {
          return res.status(409).json({ error: error.message });
        }
        throw error;
      }

      res.json(_serializeBigInts({
        success: true,
        message: `Task ${taskID} reset to round ${(task as any).currentRound}`,
        currentRound: (task as any).currentRound,
        status: task.status,
        initialModelLink: (task as any).initialModelLink || null
      }));
    } catch (err: any) {
      next(err);
    }
  }
);

/**
 * POST /aggregator/:taskID/admin/clear-gradients
 * Admin utility: clear all gradients for a task so miners can resubmit.
 *
 * Security:
 * - Requires wallet auth
 * - Caller must be task publisher
 */
router.post(
  "/:taskID/admin/clear-gradients",
  requireWalletAuth("aggregator.clear-gradients"),
  async (req, res, next) => {
    try {
      const { taskID } = req.params;
      const authenticatedAddress = (req as any).walletAddress as string | undefined;
      const { prisma } = await import("../config/database.config.js");

      if (!authenticatedAddress) {
        return res.status(401).json({ error: "Wallet authentication required" });
      }

      const task = await prisma.task.findUnique({
        where: { taskID },
        select: {
          taskID: true,
          publisher: true,
          aggregatorAddress: true,
          status: true
        }
      });

      if (!task) {
        return res.status(404).json({ error: "Task not found" });
      }

      const caller = authenticatedAddress.toLowerCase();
      const isPublisher = task.publisher?.toLowerCase() === caller;
      if (!isPublisher) {
        return res.status(403).json({
          error: "Unauthorized: only task publisher can clear gradients",
          taskID,
          caller: authenticatedAddress
        });
      }

      const deleted = await prisma.gradient.deleteMany({
        where: { taskID }
      });

      // If aggregation was in progress, reopen task for fresh submissions.
      let statusChanged = false;
      if (task.status === "AGGREGATING") {
        await prisma.task.update({
          where: { taskID },
          data: { status: "OPEN" as any }
        });
        statusChanged = true;
      }

      res.json({
        success: true,
        taskID,
        deletedGradients: deleted.count,
        statusChangedToOpen: statusChanged
      });
    } catch (err) {
      next(err);
    }
  }
);

export default router;
