import assert from "node:assert/strict";
import hre from "hardhat";
import { hexlify, keccak256, parseEther, randomBytes, solidityPacked } from "ethers";

async function expectRevert(label: string, action: () => Promise<unknown>, reason: string) {
  try {
    await action();
  } catch (error: any) {
    const message = String(error?.shortMessage || error?.message || error);
    assert(message.includes(reason), `${label}: expected '${reason}', got '${message}'`);
    console.log(`${label}=PASS (${reason})`);
    return;
  }
  assert.fail(`${label}: transaction unexpectedly succeeded`);
}

function receiptHasEvent(receipt: any, contract: any, eventName: string): boolean {
  return receipt.logs.some((log: any) => {
    try {
      return contract.interface.parseLog(log)?.name === eventName;
    } catch {
      return false;
    }
  });
}

async function main() {
  const { ethers } = await hre.network.connect();
  const [owner, publisher, miner, outsider, aggregator, backendPublisher] = await ethers.getSigners();

  const escrow = await (await ethers.getContractFactory("HealChainEscrow")).deploy(owner.address);
  await escrow.waitForDeployment();
  const blockPublisher = await (await ethers.getContractFactory("BlockPublisher")).deploy(owner.address);
  await blockPublisher.waitForDeployment();
  const reward = await (await ethers.getContractFactory("RewardDistribution")).deploy(
    await escrow.getAddress(), await blockPublisher.getAddress(), 100, 50, 1000
  );
  await reward.waitForDeployment();
  await (await escrow.setRewardDistributor(await reward.getAddress())).wait();
  await (await blockPublisher.setRewardDistributor(await reward.getAddress())).wait();

  assert.equal(await blockPublisher.owner(), owner.address, "owner remains the administrator");
  assert.equal(await blockPublisher.authorizedPublishers(backendPublisher.address), false);
  await expectRevert("zero_publisher_rejected", () => blockPublisher.authorizePublisher(ethers.ZeroAddress), "Invalid publisher");
  await expectRevert("non_owner_cannot_authorize", () => blockPublisher.connect(outsider).authorizePublisher(backendPublisher.address), "OwnableUnauthorizedAccount");
  const grantReceipt = await (await blockPublisher.connect(owner).authorizePublisher(backendPublisher.address)).wait();
  assert(receiptHasEvent(grantReceipt, blockPublisher, "PublisherAuthorized"), "grant event should be emitted");
  assert.equal(await blockPublisher.authorizedPublishers(backendPublisher.address), true);
  await expectRevert("non_owner_cannot_revoke", () => blockPublisher.connect(outsider).revokePublisher(backendPublisher.address), "OwnableUnauthorizedAccount");
  assert.equal(await blockPublisher.authorizedPublishers(backendPublisher.address), true, "non-owner revoke must preserve authorization");

  const latest = await ethers.provider.getBlock("latest");
  assert(latest);
  const accuracy = 87n;
  const accuracyNonce = hexlify(randomBytes(32));
  const accuracyCommit = keccak256(solidityPacked(["uint256", "bytes32"], [accuracy, accuracyNonce]));
  const score = 9n;
  const scoreNonce = hexlify(randomBytes(32));
  const modelHash = keccak256("0x1234");
  const taskId = "SECURITY-REMEDIATION-PUBLISHED";
  const taskDeadline = BigInt(latest.timestamp + 2);

  await (await escrow.connect(publisher).publishTask(taskId, accuracyCommit, taskDeadline, { value: parseEther("1") })).wait();

  await expectRevert("unauthorized_explicit_publish", () => blockPublisher.connect(outsider)[
    "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
  ](taskId, modelHash, accuracy, aggregator.address, [miner.address], [
    keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, taskId, miner.address]))
  ]), "Only authorized publisher");

  const secondTaskId = "SECURITY-REMEDIATION-LEGACY-OVERLOAD";
  await (await escrow.connect(publisher).publishTask(secondTaskId, accuracyCommit, BigInt(latest.timestamp + 1000), { value: parseEther("1") })).wait();
  await expectRevert("unauthorized_compatibility_publish", () => blockPublisher.connect(outsider)[
    "publishBlock(string,bytes32,uint256,address[],bytes32[])"
  ](secondTaskId, modelHash, accuracy, [miner.address], [
    keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, secondTaskId, miner.address]))
  ]), "Only authorized publisher");

  const revokeReceipt = await (await blockPublisher.connect(owner).revokePublisher(backendPublisher.address)).wait();
  assert(receiptHasEvent(revokeReceipt, blockPublisher, "PublisherRevoked"), "revoke event should be emitted");
  assert.equal(await blockPublisher.authorizedPublishers(backendPublisher.address), false);
  await expectRevert("revoked_publisher_rejected", () => blockPublisher.connect(backendPublisher)[
    "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
  ](taskId, modelHash, accuracy, aggregator.address, [miner.address], [
    keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, taskId, miner.address]))
  ]), "Only authorized publisher");
  await (await blockPublisher.connect(owner).authorizePublisher(backendPublisher.address)).wait();
  assert.equal(await blockPublisher.owner(), owner.address, "authorization changes must not transfer ownership");

  assert.equal((await escrow.tasks(taskId)).status, 1n, "unauthorized attempt must not change escrow status");
  assert.equal((await blockPublisher.getBlockMeta(taskId))[3], 0n, "unauthorized attempt must not occupy block slot");

  const scoreCommit = keccak256(solidityPacked(
    ["uint256", "bytes32", "string", "address"], [score, scoreNonce, taskId, miner.address]
  ));
  await (await blockPublisher.connect(backendPublisher)[
    "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
  ](taskId, modelHash, accuracy, aggregator.address, [miner.address], [scoreCommit])).wait();
  assert.equal((await escrow.tasks(taskId)).status, 2n, "successful publication must mark escrow PUBLISHED");
  assert.equal((await blockPublisher.getBlockMeta(taskId))[2].toLowerCase(), aggregator.address.toLowerCase());
  console.log("authorized_backend_publisher_publish_and_escrow_marker=PASS");

  await (await reward.connect(publisher).revealAccuracy(taskId, accuracy, accuracyNonce, accuracyCommit)).wait();
  const firstRevealDeadline = await reward.minersRevealDeadline(taskId);
  await expectRevert("duplicate_accuracy_reveal", () => reward.connect(publisher).revealAccuracy(
    taskId, accuracy, accuracyNonce, accuracyCommit
  ), "Accuracy already revealed");
  assert.equal(await reward.minersRevealDeadline(taskId), firstRevealDeadline, "rejected duplicate must not extend deadline");
  console.log("first_accuracy_reveal_and_unchanged_retry_deadline=PASS");

  await ethers.provider.send("evm_increaseTime", [4]);
  await ethers.provider.send("evm_mine", []);
  await expectRevert("refund_after_publication", () => escrow.connect(publisher).refundPublisher(taskId), "Task already published");
  assert.equal(await escrow.escrowBalance(taskId), parseEther("1"));
  console.log("published_escrow_balance_preserved=PASS");

  const minerBalanceBefore = await ethers.provider.getBalance(miner.address);
  await (await reward.connect(miner).revealScore(taskId, score, scoreNonce, scoreCommit)).wait();
  await ethers.provider.send("evm_increaseTime", [86_500]);
  await ethers.provider.send("evm_mine", []);
  await (await reward.connect(outsider).distribute(taskId)).wait();
  assert.equal(await reward.rewardsDistributed(taskId), true);
  assert.equal((await escrow.tasks(taskId)).status, 4n, "full payout must mark escrow COMPLETED");
  assert.equal(await escrow.escrowBalance(taskId), 0n);
  assert((await ethers.provider.getBalance(miner.address)) > minerBalanceBefore, "miner should receive its committed reward share");
  console.log("score_reveal_and_reward_distribution_after_publication=PASS");

  const refundTaskId = "SECURITY-REMEDIATION-REFUND-BEFORE-PUBLISH";
  const refundLatest = await ethers.provider.getBlock("latest");
  assert(refundLatest);
  const refundDeadline = BigInt(refundLatest.timestamp + 2);
  await (await escrow.connect(publisher).publishTask(refundTaskId, accuracyCommit, refundDeadline, { value: parseEther("0.2") })).wait();
  await ethers.provider.send("evm_increaseTime", [4]);
  await ethers.provider.send("evm_mine", []);
  await (await escrow.connect(publisher).refundPublisher(refundTaskId)).wait();
  assert.equal((await escrow.tasks(refundTaskId)).status, 5n, "pre-publication refund must mark task FAILED");
  assert.equal(await escrow.escrowBalance(refundTaskId), 0n);
  console.log("refund_before_publication=PASS");

  await (await blockPublisher.connect(backendPublisher)[
    "publishBlock(string,bytes32,uint256,address[],bytes32[])"
  ](secondTaskId, modelHash, accuracy, [miner.address], [
    keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, secondTaskId, miner.address]))
  ])).wait();
  assert.equal((await escrow.tasks(secondTaskId)).status, 2n, "authorized compatibility overload must preserve publication workflow");
  assert.equal((await blockPublisher.getBlockMeta(secondTaskId))[2].toLowerCase(), backendPublisher.address.toLowerCase());
  console.log("authorized_compatibility_publish=PASS");

  const failureEscrow = await (await ethers.getContractFactory("HealChainEscrow")).deploy(owner.address);
  await failureEscrow.waitForDeployment();
  const failureBlockPublisher = await (await ethers.getContractFactory("BlockPublisher")).deploy(owner.address);
  await failureBlockPublisher.waitForDeployment();
  const failureReward = await (await ethers.getContractFactory("RewardDistribution")).deploy(
    await failureEscrow.getAddress(), await failureBlockPublisher.getAddress(), 100, 50, 1000
  );
  await failureReward.waitForDeployment();
  await (await failureEscrow.setRewardDistributor(await failureReward.getAddress())).wait();
  await (await failureBlockPublisher.setRewardDistributor(outsider.address)).wait();
  await (await failureBlockPublisher.authorizePublisher(backendPublisher.address)).wait();
  const failureTaskId = "SECURITY-REMEDIATION-FAILED-HANDOFF";
  const failureLatest = await ethers.provider.getBlock("latest");
  assert(failureLatest);
  await (await failureEscrow.connect(publisher).publishTask(
    failureTaskId, accuracyCommit, BigInt(failureLatest.timestamp + 1000), { value: parseEther("0.1") }
  )).wait();
  let handoffFailed = false;
  try {
    await (await failureBlockPublisher.connect(backendPublisher)[
      "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
    ](failureTaskId, modelHash, accuracy, aggregator.address, [miner.address], [
      keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, failureTaskId, miner.address]))
    ])).wait();
  } catch {
    handoffFailed = true;
  }
  assert.equal(handoffFailed, true, "publication must fail when its state handoff fails");
  assert.equal((await failureBlockPublisher.getBlockMeta(failureTaskId))[3], 0n, "failed handoff must roll back the block record");
  assert.equal((await failureEscrow.tasks(failureTaskId)).status, 1n, "failed handoff must leave escrow LOCKED");
  console.log("failed_publication_handoff_atomic_rollback=PASS");

  console.log("ALL_SECURITY_REMEDIATION_REGRESSIONS=PASS");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
