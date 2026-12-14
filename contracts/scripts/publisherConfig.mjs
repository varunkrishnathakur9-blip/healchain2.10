import { getAddress, ZeroAddress } from "ethers";

/**
 * Resolve and validate the backend wallet that must be allowed to publish.
 * An explicitly supplied environment value takes precedence; malformed explicit
 * configuration is rejected rather than silently replaced by the env-file value.
 */
export function configuredBackendPublisherAddress(environmentValue, backendFileValue) {
  const rawValue = environmentValue === undefined ? backendFileValue : environmentValue;
  if (typeof rawValue !== "string" || rawValue.trim() === "") {
    throw new Error("BACKEND_PUBLISHER_ADDRESS is required");
  }

  let address;
  try {
    address = getAddress(rawValue.trim());
  } catch {
    throw new Error("BACKEND_PUBLISHER_ADDRESS is not a valid Ethereum address");
  }

  if (address === ZeroAddress) {
    throw new Error("BACKEND_PUBLISHER_ADDRESS cannot be the zero address");
  }
  return address;
}

export function configuredEscrowAddress(environmentValue, backendFileValue, contractFileValue) {
  const rawValue = environmentValue === undefined
    ? (backendFileValue || contractFileValue)
    : environmentValue;
  if (typeof rawValue !== "string" || rawValue.trim() === "") {
    throw new Error("ESCROW_ADDRESS is required for the local BlockPublisher helper");
  }
  let address;
  try {
    address = getAddress(rawValue.trim());
  } catch {
    throw new Error("ESCROW_ADDRESS is not a valid Ethereum address");
  }
  if (address === ZeroAddress) throw new Error("ESCROW_ADDRESS cannot be the zero address");
  return address;
}
