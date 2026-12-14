import { getAddress, ZeroAddress } from "ethers";

function nonzeroAddress(value, label) {
  if (typeof value !== "string" || !/^0x[0-9a-fA-F]{40}$/.test(value.trim())) {
    throw new Error(`${label} is not a valid Ethereum address`);
  }
  const address = getAddress(value.trim());
  if (address === ZeroAddress) throw new Error(`${label} cannot be the zero address`);
  return address;
}

export async function configureLocalPublicationStack({
  blockPublisher,
  escrow,
  rewardContract,
  deployerAddress,
  escrowAddress,
  blockPublisherAddress,
  rewardAddress,
  backendPublisherAddress,
}) {
  const deployer = nonzeroAddress(deployerAddress, "Deployer address");
  const reward = nonzeroAddress(rewardAddress, "Reward distributor address");
  const publisher = nonzeroAddress(backendPublisherAddress, "Backend publisher address");
  if (getAddress(await blockPublisher.owner()) !== deployer) {
    throw new Error("New BlockPublisher owner does not match the deployment signer");
  }
  if (getAddress(await rewardContract.escrow()) !== nonzeroAddress(escrowAddress, "Escrow address") ||
      getAddress(await rewardContract.blockPublisher()) !== nonzeroAddress(blockPublisherAddress, "BlockPublisher address")) {
    throw new Error("RewardDistribution constructor wiring verification failed");
  }

  await (await escrow.setRewardDistributor(reward)).wait();
  await (await blockPublisher.setRewardDistributor(reward)).wait();
  await (await blockPublisher.authorizePublisher(publisher)).wait();

  const [ownerAfter, blockRewardAfter, escrowRewardAfter, authorized] = await Promise.all([
    blockPublisher.owner(),
    blockPublisher.rewardDistributor(),
    escrow.rewardDistributor(),
    blockPublisher.authorizedPublishers(publisher),
  ]);
  if (getAddress(ownerAfter) !== deployer) throw new Error("BlockPublisher owner read-back verification failed");
  if (getAddress(blockRewardAfter) !== reward || getAddress(escrowRewardAfter) !== reward) {
    throw new Error("Reward distributor read-back verification failed");
  }
  if (authorized !== true) throw new Error("Backend publisher authorization read-back verification failed");
  return { deployer, reward, publisher };
}
