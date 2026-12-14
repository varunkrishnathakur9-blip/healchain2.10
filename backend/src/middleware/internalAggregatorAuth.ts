import { createHash, timingSafeEqual } from "node:crypto";
import type { NextFunction, Request, Response } from "express";

export function requireInternalAggregatorAuth(req: Request, res: Response, next: NextFunction) {
  const configured = process.env.AGGREGATOR_INTERNAL_TOKEN;
  const supplied = req.header("authorization")?.replace(/^Bearer\s+/i, "");
  if (!configured || configured.length < 32) {
    return res.status(503).json({ error: "Internal aggregator authentication is unavailable" });
  }
  if (!supplied) return res.status(401).json({ error: "Unauthorized internal service request" });
  const expectedBytes = createHash("sha256").update(configured, "utf8").digest();
  const suppliedBytes = createHash("sha256").update(supplied, "utf8").digest();
  if (!timingSafeEqual(expectedBytes, suppliedBytes)) {
    return res.status(401).json({ error: "Unauthorized internal service request" });
  }
  return next();
}
