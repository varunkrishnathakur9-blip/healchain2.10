import { createHash } from "node:crypto";
import { Request, Response, NextFunction } from "express";
import { getAddress, verifyMessage } from "ethers";
import { prisma } from "../config/database.config.js";

export const WALLET_AUTH_ACTIONS = [
  "task.create",
  "task.update-status",
  "miner.register",
  "miner.start-training",
  "miner.submit-gradient-trigger",
  "aggregator.submit-update",
  "aggregator.publish",
  "aggregator.start",
  "aggregator.list-submissions",
  "aggregator.get-submission-ciphertext",
  "aggregator.key-status",
  "aggregator.clear-gradients",
  "aggregator.reset-round",
  "aggregator.nife-v2-finalize",
] as const;

export type WalletAuthAction = typeof WALLET_AUTH_ACTIONS[number];

export function normalizeWalletAddress(address: string): string {
  return getAddress(address).toLowerCase();
}

export function buildWalletAuthMessage(address: string, action: string, resource: string, nonce: string): string {
  return `HealChain Authentication\nAddress: ${address}\nAction: ${action}\nResource: ${resource}\nNonce: ${nonce}`;
}

export function hashWalletAuthNonce(nonce: string): string {
  return createHash("sha256").update(nonce, "utf8").digest("hex");
}

type ResourceResolver = (req: Request) => string | undefined;

export function requireWalletAuth(action: WalletAuthAction, resourceResolver: ResourceResolver = (req) => {
  const value = req.params.taskID ?? req.body?.taskID;
  return typeof value === "string" ? value : undefined;
}) {
  return async (req: Request, res: Response, next: NextFunction) => {
    try {
      // GET retrieval routes carry the same signed, single-use wallet proof in
      // headers so authentication material never appears in URLs or access logs.
      const addressValue = req.body?.address ?? req.body?.publisher ?? req.header("x-wallet-address");
      let headerMessage: string | undefined;
      const encodedHeaderMessage = req.header("x-wallet-message-base64");
      if (encodedHeaderMessage) {
        try { headerMessage = Buffer.from(encodedHeaderMessage, "base64url").toString("utf8"); } catch { /* rejected below */ }
      }
      const message = req.body?.message ?? headerMessage;
      const signature = req.body?.signature ?? req.header("x-wallet-signature");
      const resource = resourceResolver(req);
      if (typeof addressValue !== "string" || typeof message !== "string" || typeof signature !== "string" || !resource) {
        return res.status(401).json({ error: "Missing wallet authentication fields" });
      }

      let address: string;
      try {
        address = normalizeWalletAddress(addressValue);
      } catch {
        return res.status(401).json({ error: "Invalid wallet authentication" });
      }

      const match = /^HealChain Authentication\nAddress: (0x[0-9a-fA-F]{40})\nAction: ([a-z0-9.-]+)\nResource: ([^\r\n]{1,256})\nNonce: ([0-9a-fA-F]{64})$/.exec(message);
      if (!match) return res.status(401).json({ error: "Invalid wallet authentication" });

      const [, messageAddress, messageAction, messageResource, nonce] = match;
      const nonceHash = hashWalletAuthNonce(nonce.toLowerCase());
      let normalizedMessageAddress: string;
      try {
        normalizedMessageAddress = normalizeWalletAddress(messageAddress);
      } catch {
        return res.status(401).json({ error: "Invalid wallet authentication" });
      }
      const now = new Date();
      const issued = await prisma.walletAuthNonce.findUnique({ where: { nonceHash } });
      if (!issued || issued.address !== address || issued.action !== action || issued.resource !== resource ||
          issued.expiresAt <= now || issued.consumedAt !== null ||
          normalizedMessageAddress !== address || messageAction !== action || messageResource !== resource) {
        return res.status(401).json({ error: "Invalid or expired wallet authentication" });
      }

      let recovered: string;
      try {
        recovered = normalizeWalletAddress(verifyMessage(message, signature));
      } catch {
        return res.status(401).json({ error: "Invalid wallet authentication" });
      }
      if (recovered !== address) return res.status(401).json({ error: "Invalid wallet authentication" });

      // Compare-and-set makes nonce consumption single-use under concurrent requests.
      const consumedAt = new Date();
      const consumed = await prisma.walletAuthNonce.updateMany({
        where: {
          nonceHash,
          address,
          action,
          resource,
          expiresAt: { gt: consumedAt },
          consumedAt: null,
        },
        data: { consumedAt },
      });
      if (consumed.count !== 1) return res.status(401).json({ error: "Invalid or expired wallet authentication" });

      (req as any).walletAddress = recovered;
      return next();
    } catch (error) {
      return next(error);
    }
  };
}
