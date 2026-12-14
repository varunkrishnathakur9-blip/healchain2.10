// src/config/env.ts
import dotenv from "dotenv";
import { getAddress, isHexString } from "ethers";
import { validateBackendPublisherIdentity } from "./publisherIdentity.js";

dotenv.config({
  path:
    process.env.NODE_ENV === "production"
      ? ".env.production"
      : process.env.NODE_ENV === "test"
        ? ".env.test"
        : ".env.development",
  override: true,
});

function requireEnv(name: string): string {
  const value = process.env[name];
  if (!value) {
    throw new Error(`Missing required env var: ${name}`);
  }
  return value;
}

function requirePrivateKey(name: string): string {
  const value = requireEnv(name);
  if (!isHexString(value, 32)) {
    throw new Error(`Invalid private key for ${name}`);
  }
  return value;
}

function requireAddress(name: string): string {
  const value = requireEnv(name);
  try {
    return getAddress(value);
  } catch {
    throw new Error(`Invalid Ethereum address for ${name}`);
  }
}

function optionalAddress(name: string): string | undefined {
  const value = process.env[name];
  if (!value) {
    return undefined;
  }
  try {
    return getAddress(value);
  } catch {
    throw new Error(`Invalid Ethereum address for ${name}`);
  }
}

const backendPrivateKey = requirePrivateKey("BACKEND_PRIVATE_KEY");
const backendPublisherAddress = validateBackendPublisherIdentity(
  backendPrivateKey,
  requireEnv("BACKEND_PUBLISHER_ADDRESS")
);

export const env = {
  NODE_ENV: process.env.NODE_ENV ?? "development",
  PORT: Number(process.env.PORT ?? 3000),

  DATABASE_URL: requireEnv("DATABASE_URL"),
  RPC_URL: requireEnv("RPC_URL"),

  BACKEND_PRIVATE_KEY: backendPrivateKey,
  BACKEND_PUBLISHER_ADDRESS: backendPublisherAddress,
  ESCROW_ADDRESS: requireAddress("ESCROW_ADDRESS"),
  BLOCK_PUBLISHER_ADDRESS: optionalAddress("BLOCK_PUBLISHER_ADDRESS"),
  REWARD_CONTRACT_ADDRESS: optionalAddress("REWARD_CONTRACT_ADDRESS"),
  STAKE_REGISTRY_ADDRESS: optionalAddress("STAKE_REGISTRY_ADDRESS"), // Optional: can be undefined if not deployed yet
};
