import assert from "node:assert/strict";
import { test } from "node:test";
import { configuredBackendPublisherAddress } from "../scripts/publisherConfig.mjs";

const publisher = "0x00000000000000000000000000000000000000a1";

test("uses and checksum-normalizes the explicit backend publisher address", () => {
  assert.equal(
    configuredBackendPublisherAddress(publisher, "0x00000000000000000000000000000000000000b2"),
    "0x00000000000000000000000000000000000000A1"
  );
});

test("uses the backend environment-file publisher when no process value is supplied", () => {
  assert.equal(
    configuredBackendPublisherAddress(undefined, publisher),
    "0x00000000000000000000000000000000000000A1"
  );
});

test("rejects missing, malformed, and zero publisher configuration", () => {
  assert.throws(() => configuredBackendPublisherAddress(undefined, undefined), /is required/);
  assert.throws(() => configuredBackendPublisherAddress("not-an-address", publisher), /not a valid/);
  assert.throws(
    () => configuredBackendPublisherAddress("0x0000000000000000000000000000000000000000", publisher),
    /zero address/
  );
});

test("does not silently fall back when an explicit publisher value is malformed", () => {
  assert.throws(
    () => configuredBackendPublisherAddress("invalid-explicit-value", publisher),
    /not a valid Ethereum address/
  );
});
