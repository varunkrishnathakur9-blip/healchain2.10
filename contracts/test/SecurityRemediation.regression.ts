import assert from "node:assert/strict";
import hre from "hardhat";
import { hexlify, keccak256, parseEther, randomBytes, solidityPacked } from "ethers";

let executedAssertions = 0;
let passedScenarios = 0;

function check(condition: unknown, message?: string) {
  assert(condition, message);
  executedAssertions += 1;
}

function checkEqual(actual: unknown, expected: unknown, message?: string) {
  assert.equal(actual, expected, message);
  executedAssertions += 1;
}

function passed(label: string) {
  passedScenarios += 1;
  console.log(`${label}=PASS`);
}

async function expectRevert(label: string, action: () => Promise<unknown>, reason: string) {
  try {
    await action();
  } catch (error: any) {
    const message = String(error?.shortMessage || error?.message || error);
    check(message.includes(reason), `${label}: expected '${reason}', got '${message}'`);
    passed(`${label} (${reason})`);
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
  const rewardFactory = await ethers.getContractFactory("RewardDistribution");
  const escrowAddress = await escrow.getAddress();
  const blockPublisherAddress = await blockPublisher.getAddress();
  await expectRevert("score_window_before_safe_boundary_rejected", () => rewardFactory.deploy(
    escrowAddress, blockPublisherAddress, 86_449, 50, 1000
  ), "Score reveal window too short");
  const reward = await rewardFactory.deploy(
    escrowAddress, blockPublisherAddress, 86_450, 50, 1000
  );
  await reward.waitForDeployment();
  checkEqual(await reward.SCORE_REVEAL_WINDOW(), 86_450n, "exact safe timing boundary should deploy");
  await expectRevert("score_window_below_default_requirement_rejected", () => rewardFactory.deploy(
    escrowAddress, blockPublisherAddress, 1, 0, 1000
  ), "Score reveal window too short");
  const defaultTimingReward = await rewardFactory.deploy(
    escrowAddress, blockPublisherAddress, 0, 0, 1000
  );
  await defaultTimingReward.waitForDeployment();
  checkEqual(await defaultTimingReward.SCORE_REVEAL_WINDOW(), 172_800n, "zero score window defaults to publisher plus dispute period");
  checkEqual(await defaultTimingReward.DISPUTE_GRACE(), 86_400n, "zero dispute grace retains one-day default");
  await (await escrow.setRewardDistributor(await reward.getAddress())).wait();
  await (await blockPublisher.setRewardDistributor(await reward.getAddress())).wait();

  checkEqual(await blockPublisher.owner(), owner.address, "owner remains the administrator");
  checkEqual(await blockPublisher.authorizedPublishers(backendPublisher.address), false);
  await expectRevert("zero_publisher_rejected", () => blockPublisher.authorizePublisher(ethers.ZeroAddress), "Invalid publisher");
  await expectRevert("non_owner_cannot_authorize", () => blockPublisher.connect(outsider).authorizePublisher(backendPublisher.address), "OwnableUnauthorizedAccount");
  const grantReceipt = await (await blockPublisher.connect(owner).authorizePublisher(backendPublisher.address)).wait();
  check(receiptHasEvent(grantReceipt, blockPublisher, "PublisherAuthorized"), "grant event should be emitted");
  checkEqual(await blockPublisher.authorizedPublishers(backendPublisher.address), true);
  await expectRevert("non_owner_cannot_revoke", () => blockPublisher.connect(outsider).revokePublisher(backendPublisher.address), "OwnableUnauthorizedAccount");
  checkEqual(await blockPublisher.authorizedPublishers(backendPublisher.address), true, "non-owner revoke must preserve authorization");

  const latest = await ethers.provider.getBlock("latest");
  check(latest);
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
  check(receiptHasEvent(revokeReceipt, blockPublisher, "PublisherRevoked"), "revoke event should be emitted");
  checkEqual(await blockPublisher.authorizedPublishers(backendPublisher.address), false);
  await expectRevert("revoked_publisher_rejected", () => blockPublisher.connect(backendPublisher)[
    "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
  ](taskId, modelHash, accuracy, aggregator.address, [miner.address], [
    keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, taskId, miner.address]))
  ]), "Only authorized publisher");
  await (await blockPublisher.connect(owner).authorizePublisher(backendPublisher.address)).wait();
  checkEqual(await blockPublisher.owner(), owner.address, "authorization changes must not transfer ownership");

  checkEqual((await escrow.tasks(taskId)).status, 1n, "unauthorized attempt must not change escrow status");
  checkEqual((await blockPublisher.getBlockMeta(taskId))[3], 0n, "unauthorized attempt must not occupy block slot");

  const scoreCommit = keccak256(solidityPacked(
    ["uint256", "bytes32", "string", "address"], [score, scoreNonce, taskId, miner.address]
  ));
  await (await blockPublisher.connect(backendPublisher)[
    "publishBlock(string,bytes32,uint256,address,address[],bytes32[])"
  ](taskId, modelHash, accuracy, aggregator.address, [miner.address], [scoreCommit])).wait();
  checkEqual((await escrow.tasks(taskId)).status, 2n, "successful publication must mark escrow PUBLISHED");
  checkEqual((await blockPublisher.getBlockMeta(taskId))[2].toLowerCase(), aggregator.address.toLowerCase());
  passed("authorized_backend_publisher_publish_and_escrow_marker");

  await (await reward.connect(publisher).revealAccuracy(taskId, accuracy, accuracyNonce, accuracyCommit)).wait();
  const firstRevealDeadline = await reward.minersRevealDeadline(taskId);
  await expectRevert("duplicate_accuracy_reveal", () => reward.connect(publisher).revealAccuracy(
    taskId, accuracy, accuracyNonce, accuracyCommit
  ), "Accuracy already revealed");
  checkEqual(await reward.minersRevealDeadline(taskId), firstRevealDeadline, "rejected duplicate must not extend deadline");
  passed("first_accuracy_reveal_and_unchanged_retry_deadline");

  await ethers.provider.send("evm_increaseTime", [4]);
  await ethers.provider.send("evm_mine", []);
  await expectRevert("refund_after_publication", () => escrow.connect(publisher).refundPublisher(taskId), "Task already published");
  checkEqual(await escrow.escrowBalance(taskId), parseEther("1"));
  passed("published_escrow_balance_preserved");

  const minerBalanceBefore = await ethers.provider.getBalance(miner.address);
  await (await reward.connect(miner).revealScore(taskId, score, scoreNonce, scoreCommit)).wait();
  await ethers.provider.send("evm_increaseTime", [86_500]);
  await ethers.provider.send("evm_mine", []);
  await (await reward.connect(outsider).distribute(taskId)).wait();
  checkEqual(await reward.rewardsDistributed(taskId), true);
  checkEqual((await escrow.tasks(taskId)).status, 4n, "full payout must mark escrow COMPLETED");
  checkEqual(await escrow.escrowBalance(taskId), 0n);
  check((await ethers.provider.getBalance(miner.address)) > minerBalanceBefore, "miner should receive its committed reward share");
  passed("score_reveal_and_reward_distribution_after_publication");

  const refundTaskId = "SECURITY-REMEDIATION-REFUND-BEFORE-PUBLISH";
  const refundLatest = await ethers.provider.getBlock("latest");
  check(refundLatest);
  const refundDeadline = BigInt(refundLatest.timestamp + 2);
  await (await escrow.connect(publisher).publishTask(refundTaskId, accuracyCommit, refundDeadline, { value: parseEther("0.2") })).wait();
  await ethers.provider.send("evm_increaseTime", [4]);
  await ethers.provider.send("evm_mine", []);
  await (await escrow.connect(publisher).refundPublisher(refundTaskId)).wait();
  checkEqual((await escrow.tasks(refundTaskId)).status, 5n, "pre-publication refund must mark task FAILED");
  checkEqual(await escrow.escrowBalance(refundTaskId), 0n);
  passed("refund_before_publication");

  const secondScoreCommit = keccak256(solidityPacked(
    ["uint256", "bytes32", "string", "address"], [score, scoreNonce, secondTaskId, miner.address]
  ));
  await (await blockPublisher.connect(backendPublisher)[
    "publishBlock(string,bytes32,uint256,address[],bytes32[])"
  ](secondTaskId, modelHash, accuracy, [miner.address], [
    secondScoreCommit
  ])).wait();
  checkEqual((await escrow.tasks(secondTaskId)).status, 2n, "authorized compatibility overload must preserve publication workflow");
  checkEqual((await blockPublisher.getBlockMeta(secondTaskId))[2].toLowerCase(), backendPublisher.address.toLowerCase());
  passed("authorized_compatibility_publish");

  const lateBlockMeta = await blockPublisher.getBlockMeta(secondTaskId);
  await ethers.provider.send("evm_setNextBlockTimestamp", [Number(lateBlockMeta[4]) - 10]);
  await ethers.provider.send("evm_mine", []);
  // Accuracy is revealed near the end of the publisher window, starting a fresh score window.
  await (await reward.connect(publisher).revealAccuracy(
    secondTaskId, accuracy, accuracyNonce, accuracyCommit
  )).wait();
  const lateRevealDeadline = await reward.minersRevealDeadline(secondTaskId);
  const distributionThreshold = Number(lateBlockMeta[4] + await reward.DISPUTE_GRACE() + 1n);
  await ethers.provider.send("evm_setNextBlockTimestamp", [distributionThreshold]);
  await ethers.provider.send("evm_mine", []);
  const beforeScoreDeadline = await ethers.provider.getBlock("latest");
  check(beforeScoreDeadline && BigInt(beforeScoreDeadline.timestamp) < lateRevealDeadline);
  await expectRevert(
    "distribution_waits_for_late_score_window",
    () => reward.connect(outsider).distribute(secondTaskId),
    "Score reveal window not closed"
  );
  await (await reward.connect(miner).revealScore(secondTaskId, score, scoreNonce, secondScoreCommit)).wait();
  checkEqual((await reward.minerReveals(secondTaskId, miner.address)).revealed, true);
  passed("late_accuracy_reveal_keeps_score_window_open_before_distribution");

  const failureEscrow = await (await ethers.getContractFactory("HealChainEscrow")).deploy(owner.address);
  await failureEscrow.waitForDeployment();
  const failureBlockPublisher = await (await ethers.getContractFactory("BlockPublisher")).deploy(owner.address);
  await failureBlockPublisher.waitForDeployment();
  const failureReward = await (await ethers.getContractFactory("RewardDistribution")).deploy(
    await failureEscrow.getAddress(), await failureBlockPublisher.getAddress(), 86_450, 50, 1000
  );
  await failureReward.waitForDeployment();
  await (await failureEscrow.setRewardDistributor(await failureReward.getAddress())).wait();
  await (await failureBlockPublisher.setRewardDistributor(outsider.address)).wait();
  await (await failureBlockPublisher.authorizePublisher(backendPublisher.address)).wait();
  const failureTaskId = "SECURITY-REMEDIATION-FAILED-HANDOFF";
  const failureLatest = await ethers.provider.getBlock("latest");
  check(failureLatest);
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
  checkEqual(handoffFailed, true, "publication must fail when its state handoff fails");
  checkEqual((await failureBlockPublisher.getBlockMeta(failureTaskId))[3], 0n, "failed handoff must roll back the block record");
  checkEqual((await failureEscrow.tasks(failureTaskId)).status, 1n, "failed handoff must leave escrow LOCKED");
  passed("failed_publication_handoff_atomic_rollback");

  console.log(`SECURITY_REMEDIATION_SUMMARY=PASS scenarios=${passedScenarios} assertions=${executedAssertions}`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
