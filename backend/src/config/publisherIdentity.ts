import { getAddress, ZeroAddress, Wallet } from "ethers";

/**
 * Fail closed unless the configured transaction signer is exactly the
 * independently configured publisher address authorized in BlockPublisher.
 * Error messages intentionally never include the private key.
 */
export function validateBackendPublisherIdentity(
  privateKeyValue: unknown,
  publisherAddressValue: unknown
): string {
  if (typeof privateKeyValue !== "string" || privateKeyValue.length === 0) {
    throw new Error("BACKEND_PRIVATE_KEY is required for publisher identity validation");
  }
  if (typeof publisherAddressValue !== "string" || publisherAddressValue.length === 0) {
    throw new Error("BACKEND_PUBLISHER_ADDRESS is required");
  }

  let publisherAddress: string;
  try {
    publisherAddress = getAddress(publisherAddressValue);
  } catch {
    throw new Error("BACKEND_PUBLISHER_ADDRESS is not a valid Ethereum address");
  }
  if (publisherAddress === ZeroAddress) {
    throw new Error("BACKEND_PUBLISHER_ADDRESS cannot be the zero address");
  }

  let signerAddress: string;
  try {
    signerAddress = new Wallet(privateKeyValue).address;
  } catch {
    throw new Error("BACKEND_PRIVATE_KEY is invalid for publisher identity validation");
  }

  if (signerAddress.toLowerCase() !== publisherAddress.toLowerCase()) {
    throw new Error(
      "BACKEND_PRIVATE_KEY signer address does not match BACKEND_PUBLISHER_ADDRESS"
    );
  }

  return publisherAddress;
}
