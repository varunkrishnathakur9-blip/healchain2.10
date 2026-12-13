import hre from "hardhat";
import { keccak256, solidityPacked, parseEther, randomBytes, toUtf8Bytes, hexlify } from "ethers";

async function expectRevert(label: string, action: () => Promise<unknown>) {
  try {
    await action();
    console.log(`${label}=UNEXPECTED_SUCCESS`);
  } catch (error: any) {
    console.log(`${label}=REJECTED ${String(error?.shortMessage || error?.message).split("\n")[0]}`);
  }
}

async function main() {
  const { ethers } = await hre.network.connect();
  console.log("connected_ethers=", Boolean(ethers));
  const [owner, publisher, miner, outsider, aggregator] = await ethers.getSigners();
  const escrow = await (await ethers.getContractFactory("HealChainEscrow")).deploy(owner.address);
  await escrow.waitForDeployment();
  const blockPublisher = await (await ethers.getContractFactory("BlockPublisher")).deploy(owner.address);
  await blockPublisher.waitForDeployment();
  const reward = await (await ethers.getContractFactory("RewardDistribution")).deploy(
    await escrow.getAddress(), await blockPublisher.getAddress(), 3600, 3600, 1000
  );
  await reward.waitForDeployment();
  await escrow.setRewardDistributor(await reward.getAddress());
  await blockPublisher.setRewardDistributor(await reward.getAddress());

  const task = "T4-LOCAL-SYNTHETIC";
  const accuracy = 91n;
  const accuracyNonce = hexlify(randomBytes(32));
  const accuracyCommit = keccak256(solidityPacked(["uint256", "bytes32"], [accuracy, accuracyNonce]));
  const deadline = BigInt(Math.floor(Date.now() / 1000) + 86400);
  await escrow.connect(publisher).publishTask(task, accuracyCommit, deadline, { value: parseEther("1") });
  await expectRevert("duplicate_task_commit", () => escrow.connect(publisher).publishTask(task, accuracyCommit, deadline, { value: parseEther("1") }));

  const score = 7n;
  const scoreNonce = hexlify(randomBytes(32));
  const scoreCommit = keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, task, miner.address]));
  await blockPublisher.connect(outsider)["publishBlock(string,bytes32,uint256,address,address[],bytes32[])"](
    task, keccak256(toUtf8Bytes("synthetic-model")), accuracy, aggregator.address, [miner.address], [scoreCommit]
  );
  console.log("permissionless_block_publish=ACCEPTED (caller=outsider)");
  await expectRevert("wrong_accuracy_preimage", () => reward.connect(publisher).revealAccuracy(task, accuracy + 1n, accuracyNonce, accuracyCommit));
  await reward.connect(publisher).revealAccuracy(task, accuracy, accuracyNonce, accuracyCommit);
  const firstScoreDeadline = await reward.minersRevealDeadline(task);
  await reward.connect(publisher).revealAccuracy(task, accuracy, accuracyNonce, accuracyCommit);
  const secondScoreDeadline = await reward.minersRevealDeadline(task);
  console.log("duplicate_accuracy_reveal=ACCEPTED", "score_deadline_extended=", secondScoreDeadline > firstScoreDeadline);
  const outsiderCommit = keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, scoreNonce, task, outsider.address]));
  await expectRevert("nonparticipant_score_reveal", () => reward.connect(outsider).revealScore(task, score, scoreNonce, outsiderCommit));
  await expectRevert("wrong_score_preimage", () => reward.connect(miner).revealScore(task, score + 1n, scoreNonce, `0x${"00".repeat(32)}`));
  await reward.connect(miner).revealScore(task, score, scoreNonce, scoreCommit);
  await expectRevert("duplicate_score_reveal", () => reward.connect(miner).revealScore(task, score, scoreNonce, scoreCommit));

  await ethers.provider.send("evm_increaseTime", [86401 + 3601]);
  await ethers.provider.send("evm_mine", []);
  await reward.connect(outsider).distribute(task);
  console.log("permissionless_distribution_trigger=ACCEPTED (caller=outsider)");
  await expectRevert("repeated_distribution", () => reward.connect(owner).distribute(task));

  const refundTask = "T4-LOCAL-REFUND";
  const refundAccuracy = 88n;
  const refundNonce = hexlify(randomBytes(32));
  const refundCommit = keccak256(solidityPacked(["uint256", "bytes32"], [refundAccuracy, refundNonce]));
  const latestBlock = await ethers.provider.getBlock("latest");
  const shortDeadline = BigInt(Number(latestBlock!.timestamp) + 3600);
  await escrow.connect(publisher).publishTask(refundTask, refundCommit, shortDeadline, { value: parseEther("1") });
  const refundScoreNonce = hexlify(randomBytes(32));
  const refundScoreCommit = keccak256(solidityPacked(["uint256", "bytes32", "string", "address"], [score, refundScoreNonce, refundTask, miner.address]));
  await blockPublisher["publishBlock(string,bytes32,uint256,address,address[],bytes32[])"](
    refundTask, keccak256(toUtf8Bytes("synthetic-refund-model")), refundAccuracy, aggregator.address, [miner.address], [refundScoreCommit]
  );
  await reward.connect(publisher).revealAccuracy(refundTask, refundAccuracy, refundNonce, refundCommit);
  await ethers.provider.send("evm_increaseTime", [86401]);
  await ethers.provider.send("evm_mine", []);
  await expectRevert("late_accuracy_reveal", () => reward.connect(publisher).revealAccuracy(refundTask, refundAccuracy, refundNonce, refundCommit));
  await escrow.connect(publisher).refundPublisher(refundTask);
  console.log("refund_after_block_publication=ACCEPTED", "escrow_balance=", (await escrow.escrowBalance(refundTask)).toString());
  await ethers.provider.send("evm_increaseTime", [3601]);
  await ethers.provider.send("evm_mine", []);
  await expectRevert("distribution_after_refund", () => reward.connect(outsider).distribute(refundTask));
  console.log("local_hardhat_contract_audit=COMPLETE");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
