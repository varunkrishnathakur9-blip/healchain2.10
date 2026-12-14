import { randomBytes } from "node:crypto";
import { Router } from "express";
import { prisma } from "../config/database.config.js";
import {
  buildWalletAuthMessage,
  hashWalletAuthNonce,
  normalizeWalletAddress,
  WALLET_AUTH_ACTIONS,
} from "../middleware/auth.js";

const router = Router();
const NONCE_TTL_MS = 5 * 60 * 1000;

router.post("/nonce", async (req, res, next) => {
  try {
    const { address: addressValue, action, resource } = req.body ?? {};
    if (typeof addressValue !== "string" || typeof action !== "string" || typeof resource !== "string") {
      return res.status(400).json({ error: "address, action and resource are required" });
    }
    if (!(WALLET_AUTH_ACTIONS as readonly string[]).includes(action)) {
      return res.status(400).json({ error: "Unsupported wallet authentication action" });
    }
    if (resource.length < 1 || resource.length > 256 || /[\r\n\x00-\x1f\x7f]/.test(resource)) {
      return res.status(400).json({ error: "Invalid wallet authentication resource" });
    }

    let address: string;
    try {
      address = normalizeWalletAddress(addressValue);
    } catch {
      return res.status(400).json({ error: "Invalid wallet address" });
    }

    const issuedAt = new Date();
    await prisma.walletAuthNonce.deleteMany({ where: { expiresAt: { lte: issuedAt } } });

    const nonce = randomBytes(32).toString("hex");
    const expiresAt = new Date(issuedAt.getTime() + NONCE_TTL_MS);
    await prisma.walletAuthNonce.create({
      data: {
        nonceHash: hashWalletAuthNonce(nonce),
        address,
        action,
        resource,
        expiresAt,
      },
    });

    return res.status(201).json({
      message: buildWalletAuthMessage(address, action, resource, nonce),
      expiresAt: expiresAt.toISOString(),
    });
  } catch (error) {
    return next(error);
  }
});

export default router;
