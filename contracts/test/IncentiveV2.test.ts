import { expect } from "chai";
import hre from "hardhat";
import { hexlify, keccak256, parseEther, randomBytes, solidityPacked, toUtf8Bytes } from "ethers";

describe("Incentive v2 accepted-update commitments and capped rewards", function () {
  let ethers: any;
  let owner: any;
  let publisher: any;
  let backendPublisher: any;
  let aggregator: any;
  let miners: any[];
  let escrow: any;
  let blockPublisher: any;
  let reward: any;
  let chainId: bigint;

  before(async function () {
    ({ ethers } = await hre.network.connect());
  });

  beforeEach(async function () {
    [owner, publisher, backendPublisher, aggregator, ...miners] = await ethers.getSigners();
    miners = miners.slice(0, 8);
    chainId = (await ethers.provider.getNetwork()).chainId;
    escrow = await (await ethers.getContractFactory("HealChainEscrow")).deploy(owner.address);
    await escrow.waitForDeployment();
    blockPublisher = await (await ethers.getContractFactory("BlockPublisher")).deploy(owner.address);
    await blockPublisher.waitForDeployment();
    reward = await (await ethers.getContractFactory("RewardDistribution")).deploy(
      await escrow.getAddress(), await blockPublisher.getAddress(), 172801, 86400, 1000,
    );
    await reward.waitForDeployment();
    await escrow.setRewardDistributor(await reward.getAddress());
    await blockPublisher.setRewardDistributor(await reward.getAddress());
    await blockPublisher.authorizePublisher(backendPublisher.address);
  });

  async function publishV2(taskID: string, participants: any[], scores: bigint[]) {
    const accuracy = 88n;
    const accuracyNonce = hexlify(randomBytes(32));
    const accuracyCommit = keccak256(solidityPacked(["uint256", "bytes32"], [accuracy, accuracyNonce]));
    const latest = await ethers.provider.getBlock("latest");
    await escrow.connect(publisher).publishTask(taskID, accuracyCommit, BigInt(latest.timestamp + 1000), {
      value: parseEther("1"),
    });

    const round = 7n;
    const sessionID = `0x${"123456789abcdef0123456789abcdef0"}`;
    const payloadHashes = participants.map((_: any, index: number) => keccak256(toUtf8Bytes(`${taskID}:payload:${index}`)));
    const scoreNonces = participants.map((_: any, index: number) => `0x${(index + 1).toString(16).padStart(64, "0")}`);
    const rewardAddress = await reward.getAddress();
    const scoreCommits = await Promise.all(participants.map((miner: any, index: number) =>
      reward.computeScoreCommitment(rewardAddress, taskID, round, sessionID, miner.address, payloadHashes[index], scores[index], scoreNonces[index])
    ));
    const manifestHash = keccak256(toUtf8Bytes(`${taskID}:approved-manifest`));
    const modelHash = keccak256(toUtf8Bytes(`${taskID}:model`));
    const receipt = await (await blockPublisher.connect(backendPublisher).publishBlockV2(
      taskID, modelHash, accuracy, aggregator.address,
      participants.map((miner: any) => miner.address), scoreCommits, payloadHashes,
      round, sessionID, manifestHash,
    )).wait();
    await reward.connect(publisher).revealAccuracy(taskID, accuracy, accuracyNonce, accuracyCommit);
    return { accuracy, accuracyNonce, accuracyCommit, round, sessionID, payloadHashes, scoreNonces, scoreCommits, manifestHash, receipt };
  }

  async function revealAndFinalize(taskID: string, participants: any[], scores: bigint[], fixture: any) {
    for (let index = 0; index < participants.length; index++) {
      await reward.connect(participants[index]).revealScore(
        taskID, scores[index], fixture.scoreNonces[index], fixture.scoreCommits[index],
      );
    }
    await ethers.provider.send("evm_increaseTime", [172801]);
    await ethers.provider.send("evm_mine", []);
    const finalizeReceipt = await (await reward.finalizeRewardScores(taskID)).wait();
    return finalizeReceipt;
  }

  it("matches the deterministic Python and TypeScript ABI-encoding vector", async function () {
    expect(chainId).to.equal(31337n);
    const actual = await reward.computeScoreCommitment(
      "0x1111111111111111111111111111111111111111",
      "INCENTIVE-V2-FIXTURE", 7,
      "0x12345678123456789abcdef012345678",
      "0x2222222222222222222222222222222222222222",
      `0x${"33".repeat(32)}`, 123456789n, `0x${"44".repeat(32)}`,
    );
    expect(actual).to.equal("0xdf87564e8880bb4957913bac9b999d99483c94530e73070a1e1043bd00d63c12");
  });

  it("caps a five-miner score inflation case and conserves the escrow pool", async function () {
    const taskID = "INCENTIVE-V2-INFLATION";
    const participants = miners.slice(0, 5);
    const scores = [100n, 100n, 100n, 100n, 10000n];
    const fixture = await publishV2(taskID, participants, scores);
    expect(await blockPublisher.taskCommitmentVersion(taskID)).to.equal(2n);
    expect(await blockPublisher.taskAcceptedSetHash(taskID)).not.to.equal(ethers.ZeroHash);
    expect(await blockPublisher.acceptedPayloadHash(taskID, participants[4].address)).to.equal(fixture.payloadHashes[4]);
    const before = await Promise.all(participants.map((miner: any) => ethers.provider.getBalance(miner.address)));
    const finalizeReceipt = await revealAndFinalize(taskID, participants, scores, fixture);
    const settlement = await reward.incentiveSettlements(taskID);
    expect(settlement.finalized).to.equal(true);
    expect(settlement.medianCap).to.equal(100n);
    expect(settlement.effectiveTotal).to.equal(500n);
    expect(settlement.revealCount).to.equal(5n);
    for (const miner of participants) expect(await reward.effectiveRewardScore(taskID, miner.address)).to.equal(100n);
    const distributionReceipt = await (await reward.connect(owner).distribute(taskID)).wait();
    const after = await Promise.all(participants.map((miner: any) => ethers.provider.getBalance(miner.address)));
    for (let i = 0; i < participants.length; i++) expect(after[i] - before[i]).to.equal(parseEther("0.18"));
    expect(await escrow.escrowBalance(taskID)).to.equal(0n);
    expect((await escrow.tasks(taskID)).status).to.equal(4n);
    console.log(`INCENTIVE_GAS acceptedSet=${fixture.receipt.gasUsed} reveal=${"recorded per tx"} finalize=${finalizeReceipt.gasUsed} distribute=${distributionReceipt.gasUsed}`);
  });

  it("uses the floor mean for an even median and caps heterogeneous honest scores", async function () {
    const taskID = "INCENTIVE-V2-EVEN-MEDIAN";
    const participants = miners.slice(0, 4);
    const scores = [10n, 20n, 30n, 40n];
    const fixture = await publishV2(taskID, participants, scores);
    await revealAndFinalize(taskID, participants, scores, fixture);
    const settlement = await reward.incentiveSettlements(taskID);
    expect(settlement.medianCap).to.equal(25n);
    expect(settlement.effectiveTotal).to.equal(80n);
    expect(await Promise.all(participants.map((miner: any) => reward.effectiveRewardScore(taskID, miner.address))))
      .to.deep.equal([10n, 20n, 25n, 25n]);
  });

  it("rejects an update-digest substitution and duplicate reveal", async function () {
    const taskID = "INCENTIVE-V2-BINDING";
    const participants = miners.slice(0, 1);
    const scores = [9n];
    const fixture = await publishV2(taskID, participants, scores);
    await expect(reward.connect(participants[0]).revealScore(
      taskID, scores[0], fixture.scoreNonces[0], keccak256(toUtf8Bytes("wrong commitment")),
    )).to.be.revertedWith("scoreCommit arg mismatch");
    expect((await reward.minerReveals(taskID, participants[0].address)).revealed).to.equal(false);
    await reward.connect(participants[0]).revealScore(taskID, scores[0], fixture.scoreNonces[0], fixture.scoreCommits[0]);
    await expect(reward.connect(participants[0]).revealScore(
      taskID, scores[0], fixture.scoreNonces[0], fixture.scoreCommits[0],
    )).to.be.revertedWith("Already revealed");
  });

  it("refunds the publisher when all finalized effective scores are zero", async function () {
    const taskID = "INCENTIVE-V2-ZERO-SCORES";
    const participants = miners.slice(0, 2);
    const scores = [0n, 0n];
    const fixture = await publishV2(taskID, participants, scores);
    await revealAndFinalize(taskID, participants, scores, fixture);
    expect((await reward.incentiveSettlements(taskID)).effectiveTotal).to.equal(0n);
    const before = await ethers.provider.getBalance(publisher.address);
    await reward.connect(owner).distribute(taskID);
    const after = await ethers.provider.getBalance(publisher.address);
    expect(after - before).to.equal(parseEther("1"));
    expect(await escrow.escrowBalance(taskID)).to.equal(0n);
    expect(await reward.rewardsDistributed(taskID)).to.equal(true);
  });

  it("rejects an accepted set above the bounded on-chain participant limit", async function () {
    const taskID = "INCENTIVE-V2-LIMIT";
    const latest = await ethers.provider.getBlock("latest");
    const commit = keccak256(solidityPacked(["uint256", "bytes32"], [1n, `0x${"01".repeat(32)}`]));
    await escrow.connect(publisher).publishTask(taskID, commit, BigInt(latest.timestamp + 1000), { value: parseEther("0.1") });
    const wallets = Array.from({ length: 65 }, () => ethers.Wallet.createRandom().address);
    await expect(blockPublisher.connect(backendPublisher).publishBlockV2(
      taskID, keccak256(toUtf8Bytes("model")), 1n, aggregator.address,
      wallets, wallets.map(() => `0x${"11".repeat(32)}`), wallets.map(() => `0x${"22".repeat(32)}`),
      1n, `0x${"12".repeat(16)}`, keccak256(toUtf8Bytes("manifest")),
    )).to.be.revertedWith("Invalid incentive participant count");
  });

  it("accepts the 64-participant upper bound and records measured publication gas", async function () {
    const taskID = "INCENTIVE-V2-MAX-64";
    const latest = await ethers.provider.getBlock("latest");
    const accuracyNonce = `0x${"01".repeat(32)}`;
    const accuracyCommit = keccak256(solidityPacked(["uint256", "bytes32"], [1n, accuracyNonce]));
    await escrow.connect(publisher).publishTask(taskID, accuracyCommit, BigInt(latest.timestamp + 1000), { value: parseEther("0.1") });
    const participants = Array.from({ length: 64 }, () => ethers.Wallet.createRandom().address);
    const commits = participants.map((_: string, index: number) => keccak256(toUtf8Bytes(`commit-${index}`)));
    const hashes = participants.map((_: string, index: number) => keccak256(toUtf8Bytes(`payload-${index}`)));
    const receipt = await (await blockPublisher.connect(backendPublisher).publishBlockV2(
      taskID, keccak256(toUtf8Bytes("model-64")), 1n, aggregator.address,
      participants, commits, hashes, 1n, `0x${"ab".repeat(16)}`, keccak256(toUtf8Bytes("manifest-64")),
    )).wait();
    expect(await blockPublisher.taskCommitmentVersion(taskID)).to.equal(2n);
    expect(await blockPublisher.getParticipants(taskID)).to.have.length(64);
    console.log(`INCENTIVE_GAS acceptedSet64=${receipt.gasUsed}`);
  });
});
