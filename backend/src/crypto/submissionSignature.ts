import { createPublicKey, createVerify } from "crypto";
import { normalizeMinerPublicKeyIdentity } from "../utils/publicKey.js";

type SubmissionSignatureInput = {
  taskID: string;
  ciphertext: string;
  scoreCommit: string;
  minerPk: string;
  registeredMinerPk: string;
  message: string;
  signatureHex: string;
};

function hexTo32Bytes(value: string, label: string): Buffer {
  const clean = value.trim().replace(/^0x/i, "");
  if (!/^[0-9a-fA-F]{1,64}$/.test(clean)) {
    throw new Error(`${label} must be a P-256 coordinate in hexadecimal`);
  }
  return Buffer.from(clean.padStart(64, "0"), "hex");
}

function toBase64Url(value: Buffer): string {
  return value.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function parseP256PublicKey(publicKey: string) {
  const coordinates = publicKey.split(",");
  if (coordinates.length !== 2) {
    throw new Error("miner_pk must use x_hex,y_hex format");
  }
  const x = hexTo32Bytes(coordinates[0], "miner_pk.x");
  const y = hexTo32Bytes(coordinates[1], "miner_pk.y");
  return createPublicKey({
    key: {
      kty: "EC",
      crv: "P-256",
      x: toBase64Url(x),
      y: toBase64Url(y),
      ext: true,
    },
    format: "jwk",
  });
}

/** Verify the FL-client's existing task|ciphertext|scoreCommit|minerPk signature. */
export function verifyMinerSubmissionSignature(input: SubmissionSignatureInput): boolean {
  if (normalizeMinerPublicKeyIdentity(input.minerPk) !== normalizeMinerPublicKeyIdentity(input.registeredMinerPk)) {
    throw new Error("Submitted miner_pk does not match the registered miner key");
  }

  const expectedMessage = [input.taskID, input.ciphertext, input.scoreCommit, input.minerPk].join("|");
  if (input.message !== expectedMessage) {
    throw new Error("Miner signature message does not match submitted fields");
  }

  const signature = input.signatureHex.trim().replace(/^0x/i, "");
  if (!/^[0-9a-fA-F]{128}$/.test(signature)) {
    throw new Error("minerSignature must be raw P-256 r||s hex");
  }

  const verifier = createVerify("sha256");
  verifier.update(Buffer.from(expectedMessage, "utf-8"));
  verifier.end();
  return verifier.verify(
    { key: parseP256PublicKey(input.registeredMinerPk), dsaEncoding: "ieee-p1363" },
    Buffer.from(signature, "hex")
  );
}
