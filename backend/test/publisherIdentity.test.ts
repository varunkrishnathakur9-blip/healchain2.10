import assert from "node:assert/strict";
import { Wallet, ZeroAddress } from "ethers";
import { test } from "node:test";
import { validateBackendPublisherIdentity } from "../src/config/publisherIdentity.js";

const syntheticPrivateKey = `0x${"0".repeat(63)}1`;
const syntheticAddress = new Wallet(syntheticPrivateKey).address;

test("accepts a matching backend transaction signer and publisher address", () => {
  assert.equal(
    validateBackendPublisherIdentity(syntheticPrivateKey, syntheticAddress.toLowerCase()),
    syntheticAddress
  );
});

test("rejects a mismatched backend publisher address without exposing the private key", () => {
  assert.throws(
    () => validateBackendPublisherIdentity(syntheticPrivateKey, "0x0000000000000000000000000000000000000002"),
    (error: Error) => {
      assert.match(error.message, /does not match/);
      assert.equal(error.message.includes(syntheticPrivateKey), false);
      return true;
    }
  );
});

test("rejects missing, invalid, and zero backend publisher identities", () => {
  assert.throws(() => validateBackendPublisherIdentity(undefined, syntheticAddress), /BACKEND_PRIVATE_KEY is required/);
  assert.throws(() => validateBackendPublisherIdentity("invalid", syntheticAddress), /BACKEND_PRIVATE_KEY is invalid/);
  assert.throws(() => validateBackendPublisherIdentity(syntheticPrivateKey, undefined), /BACKEND_PUBLISHER_ADDRESS is required/);
  assert.throws(() => validateBackendPublisherIdentity(syntheticPrivateKey, "invalid"), /not a valid Ethereum address/);
  assert.throws(() => validateBackendPublisherIdentity(syntheticPrivateKey, ZeroAddress), /zero address/);
});
