import { createHash, createPublicKey, createVerify } from "node:crypto";
import { normalizeMinerPublicKey, normalizeMinerPublicKeyIdentity } from "../utils/publicKey.js";

const SIGN_DOMAIN = Buffer.from("HealChain/NIFE/P-256/signed-manifest/v2\0", "utf8");

function sortCanonical(value: any): any {
  if (Array.isArray(value)) return value.map(sortCanonical);
  if (value && typeof value === "object") {
    const result: Record<string, unknown> = {};
    for (const key of Object.keys(value).sort()) result[key] = sortCanonical(value[key]);
    return result;
  }
  return value;
}

export function canonicalNifeV2Json(value: unknown): string {
  const json = JSON.stringify(sortCanonical(value));
  if (typeof json !== "string" || /[^\x00-\x7f]/.test(json)) {
    throw new Error("NIFE v2 signed objects must have a canonical ASCII JSON encoding");
  }
  return json;
}

export function nifeV2Sha256(value: Buffer | string): string {
  return createHash("sha256").update(value).digest("hex");
}

function p256Key(publicKey: string) {
  const normalized = normalizeMinerPublicKey(publicKey);
  const [x, y] = normalized.split(",");
  const b64url = (hex: string) => Buffer.from(hex, "hex").toString("base64url");
  return createPublicKey({
    key: { kty: "EC", crv: "P-256", x: b64url(x), y: b64url(y), ext: true },
    format: "jwk",
  });
}

export function verifyNifeV2ManifestSignature(
  publicKey: string,
  manifest: unknown,
  signatureHex: string,
): boolean {
  try {
    const signature = signatureHex.trim().replace(/^0x/i, "");
    if (!/^[0-9a-fA-F]{128}$/.test(signature)) return false;
    const message = Buffer.concat([
      SIGN_DOMAIN,
      Buffer.from(canonicalNifeV2Json(manifest), "utf8"),
    ]);
    const verifier = createVerify("sha256");
    verifier.update(message);
    verifier.end();
    return verifier.verify(
      { key: p256Key(publicKey), dsaEncoding: "ieee-p1363" },
      Buffer.from(signature, "hex"),
    );
  } catch {
    return false;
  }
}

export function sameP256Identity(left: string, right: string): boolean {
  try {
    return normalizeMinerPublicKeyIdentity(left) === normalizeMinerPublicKeyIdentity(right);
  } catch {
    return false;
  }
}
