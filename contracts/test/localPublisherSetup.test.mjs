import assert from "node:assert/strict";
import { test } from "node:test";
import { configureLocalPublicationStack } from "../scripts/localPublisherSetup.mjs";
import { configuredBackendPublisherAddress, configuredEscrowAddress } from "../scripts/publisherConfig.mjs";

const owner = "0x00000000000000000000000000000000000000a1";
const publisher = "0x00000000000000000000000000000000000000b2";
const reward = "0x00000000000000000000000000000000000000c3";
const escrowAddress = "0x00000000000000000000000000000000000000d4";

function tx() { return { wait: async () => undefined }; }
function fixture({ failAuthorization = false, wrongOwner = false } = {}) {
  const state = {
    owner: wrongOwner ? publisher : owner,
    blockReward: "0x0000000000000000000000000000000000000000",
    escrowReward: "0x0000000000000000000000000000000000000000",
    authorized: false,
  };
  return {
    state,
    blockPublisher: {
      owner: async () => state.owner,
      setRewardDistributor: async (address) => { state.blockReward = address; return tx(); },
      authorizePublisher: async () => {
        if (failAuthorization) throw new Error("authorization transaction failed");
        state.authorized = true;
        return tx();
      },
      rewardDistributor: async () => state.blockReward,
      authorizedPublishers: async () => state.authorized,
    },
    escrow: {
      setRewardDistributor: async (address) => { state.escrowReward = address; return tx(); },
      rewardDistributor: async () => state.escrowReward,
    },
    rewardContract: {
      escrow: async () => escrowAddress,
      blockPublisher: async () => "0x00000000000000000000000000000000000000e5",
    },
  };
}

test("local helper configuration rejects missing, malformed, and zero publisher or escrow addresses", () => {
  assert.throws(() => configuredBackendPublisherAddress(undefined, undefined), /required/);
  assert.throws(() => configuredBackendPublisherAddress("invalid", publisher), /valid Ethereum address/);
  assert.throws(() => configuredBackendPublisherAddress("0x0000000000000000000000000000000000000000", publisher), /zero address/);
  assert.throws(() => configuredEscrowAddress(undefined, undefined), /required/);
  assert.throws(() => configuredEscrowAddress("bad", escrowAddress), /valid Ethereum address/);
  assert.throws(() => configuredEscrowAddress("0x0000000000000000000000000000000000000000", escrowAddress), /zero address/);
  assert.equal(configuredEscrowAddress(undefined, escrowAddress), "0x00000000000000000000000000000000000000D4");
});

test("local setup wires both reward distributor references, authorizes backend publisher, and preserves owner", async () => {
  const contracts = fixture();
  const result = await configureLocalPublicationStack({
    ...contracts,
    deployerAddress: owner,
    escrowAddress,
    blockPublisherAddress: "0x00000000000000000000000000000000000000e5",
    rewardAddress: reward,
    backendPublisherAddress: publisher,
  });
  assert.equal(result.deployer.toLowerCase(), owner.toLowerCase());
  assert.equal(contracts.state.owner, owner);
  assert.equal(contracts.state.blockReward.toLowerCase(), reward.toLowerCase());
  assert.equal(contracts.state.escrowReward.toLowerCase(), reward.toLowerCase());
  assert.equal(contracts.state.authorized, true);
});

test("local setup fails on owner mismatch and propagates failed publisher authorization", async () => {
  await assert.rejects(configureLocalPublicationStack({
    ...fixture({ wrongOwner: true }),
    deployerAddress: owner,
    escrowAddress,
    blockPublisherAddress: "0x00000000000000000000000000000000000000e5",
    rewardAddress: reward,
    backendPublisherAddress: publisher,
  }), /owner does not match/);
  await assert.rejects(configureLocalPublicationStack({
    ...fixture({ failAuthorization: true }),
    deployerAddress: owner,
    escrowAddress,
    blockPublisherAddress: "0x00000000000000000000000000000000000000e5",
    rewardAddress: reward,
    backendPublisherAddress: publisher,
  }), /authorization transaction failed/);
});

test("local setup rejects failed reward and authorization read-back verification", async () => {
  const contracts = fixture();
  contracts.blockPublisher.authorizedPublishers = async () => false;
  await assert.rejects(configureLocalPublicationStack({
    ...contracts,
    deployerAddress: owner,
    escrowAddress,
    blockPublisherAddress: "0x00000000000000000000000000000000000000e5",
    rewardAddress: reward,
    backendPublisherAddress: publisher,
  }), /authorization read-back verification failed/);

  const wrongReward = fixture();
  wrongReward.blockPublisher.rewardDistributor = async () => "0x00000000000000000000000000000000000000ff";
  await assert.rejects(configureLocalPublicationStack({
    ...wrongReward,
    deployerAddress: owner,
    escrowAddress,
    blockPublisherAddress: "0x00000000000000000000000000000000000000e5",
    rewardAddress: reward,
    backendPublisherAddress: publisher,
  }), /Reward distributor read-back verification failed/);

  const wrongWiring = fixture();
  wrongWiring.rewardContract.blockPublisher = async () => escrowAddress;
  await assert.rejects(configureLocalPublicationStack({
    ...wrongWiring,
    deployerAddress: owner,
    escrowAddress,
    blockPublisherAddress: "0x00000000000000000000000000000000000000e5",
    rewardAddress: reward,
    backendPublisherAddress: publisher,
  }), /constructor wiring verification failed/);
});
