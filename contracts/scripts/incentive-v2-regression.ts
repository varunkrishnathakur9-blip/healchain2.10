import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import hre from "hardhat";
import { AbiCoder, hexlify, keccak256, parseEther, randomBytes, solidityPacked, toUtf8Bytes, Wallet } from "ethers";

async function main() {
  const { ethers } = await hre.network.connect();
  const [owner, publisher, backendPublisher, aggregator, ...miners] = await ethers.getSigners();
  const chainId = (await ethers.provider.getNetwork()).chainId;
  let assertionCount = 0;
  const equal = (actual: unknown, expected: unknown) => { assertionCount++; assert.equal(actual, expected); };
  const deepEqual = (actual: unknown, expected: unknown) => { assertionCount++; assert.deepEqual(actual, expected); };
  const notEqual = (actual: unknown, expected: unknown) => { assertionCount++; assert.notEqual(actual, expected); };
  const rejects = async (promise: Promise<unknown>, pattern: RegExp) => { assertionCount++; await assert.rejects(promise, pattern); };
  equal(chainId, 31337n);

  const escrow = await (await ethers.getContractFactory("HealChainEscrow")).deploy(owner.address);
  await escrow.waitForDeployment();
  const blockPublisher = await (await ethers.getContractFactory("BlockPublisher")).deploy(owner.address);
  await blockPublisher.waitForDeployment();
  const reward = await (await ethers.getContractFactory("RewardDistribution")).deploy(
    await escrow.getAddress(), await blockPublisher.getAddress(), 172801, 86400, 1000,
  );
  await reward.waitForDeployment();
  await escrow.setRewardDistributor(await reward.getAddress());
  await blockPublisher.setRewardDistributor(await reward.getAddress());
  await blockPublisher.authorizePublisher(backendPublisher.address);

  const vector = await reward.computeScoreCommitment(
    "0x1111111111111111111111111111111111111111", "INCENTIVE-V2-FIXTURE", 7,
    "0x12345678123456789abcdef012345678", "0x2222222222222222222222222222222222222222",
    `0x${"33".repeat(32)}`, 123456789n, `0x${"44".repeat(32)}`,
  );
  equal(vector, "0xdf87564e8880bb4957913bac9b999d99483c94530e73070a1e1043bd00d63c12");

  async function publish(taskID: string, taskMiners: any[], scores: bigint[]) {
    const accuracy = 88n;
    const accuracyNonce = hexlify(randomBytes(32));
    const accuracyCommit = keccak256(solidityPacked(["uint256", "bytes32"], [accuracy, accuracyNonce]));
    const latest = await ethers.provider.getBlock("latest");
    await escrow.connect(publisher).publishTask(taskID, accuracyCommit, BigInt(latest.timestamp + 1000), { value: parseEther("1") });
    const round = 7n;
    const sessionID = `0x${"123456789abcdef0123456789abcdef0"}`;
    const payloadHashes = taskMiners.map((_: unknown, index: number) => keccak256(toUtf8Bytes(`${taskID}:payload:${index}`)));
    const nonces = taskMiners.map((_: unknown, index: number) => `0x${(index + 1).toString(16).padStart(64, "0")}`);
    const rewardAddress = await reward.getAddress();
    const scoreCommits = await Promise.all(taskMiners.map((miner: any, index: number) =>
      reward.computeScoreCommitment(rewardAddress, taskID, round, sessionID, miner.address, payloadHashes[index], scores[index], nonces[index])
    ));
    const manifestHash = keccak256(toUtf8Bytes(`${taskID}:approved-manifest`));
    const receipt = await (await blockPublisher.connect(backendPublisher).publishBlockV2(
      taskID, keccak256(toUtf8Bytes(`${taskID}:model`)), accuracy, aggregator.address,
      taskMiners.map((miner: any) => miner.address), scoreCommits, payloadHashes,
      round, sessionID, manifestHash,
    )).wait();
    await reward.connect(publisher).revealAccuracy(taskID, accuracy, accuracyNonce, accuracyCommit);
    return { accuracy, accuracyNonce, accuracyCommit, sessionID, payloadHashes, nonces, scoreCommits, manifestHash, receipt };
  }

  async function revealAndFinalize(taskID: string, taskMiners: any[], scores: bigint[], fixture: any) {
    let revealGas = 0n;
    const revealGasEach: bigint[] = [];
    for (let i = 0; i < taskMiners.length; i++) {
      const receipt = await (await reward.connect(taskMiners[i]).revealScore(
        taskID, scores[i], fixture.nonces[i], fixture.scoreCommits[i],
      )).wait();
      revealGas += receipt.gasUsed;
      revealGasEach.push(receipt.gasUsed);
    }
    await ethers.provider.send("evm_increaseTime", [172801]);
    await ethers.provider.send("evm_mine", []);
    const finalizeReceipt = await (await reward.finalizeRewardScores(taskID)).wait();
    return { revealGas, revealGasEach, finalizeGas: finalizeReceipt.gasUsed };
  }

  async function selectiveRevealCase(
    label: string, scores: bigint[], revealIndices: number[], expectedMedian: bigint,
    expectedEffective: bigint[], expectedTotal: bigint, maliciousIndices: number[] = [],
  ) {
    const taskID = `INCENTIVE-V2-SELECTIVE-${label}`;
    const taskMiners = miners.slice(0, 5);
    const fixture = await publish(taskID, taskMiners, scores);
    for (const index of revealIndices) {
      await reward.connect(taskMiners[index]).revealScore(
        taskID, scores[index], fixture.nonces[index], fixture.scoreCommits[index],
      );
    }
    await ethers.provider.send("evm_increaseTime", [172801]);
    await ethers.provider.send("evm_mine", []);
    await reward.finalizeRewardScores(taskID);

    const settlement = await reward.incentiveSettlements(taskID);
    const effective = await Promise.all(taskMiners.map((miner: any) =>
      reward.effectiveRewardScore(taskID, miner.address)));
    equal(settlement.revealCount, BigInt(revealIndices.length));
    equal(settlement.medianCap, expectedMedian);
    equal(settlement.effectiveTotal, expectedTotal);
    deepEqual(effective, expectedEffective);

    const minerBefore = await Promise.all(taskMiners.map((miner: any) => ethers.provider.getBalance(miner.address)));
    const aggregatorBefore = await ethers.provider.getBalance(aggregator.address);
    const publisherBefore = await ethers.provider.getBalance(publisher.address);
    await reward.connect(owner).distribute(taskID);
    const minerAfter = await Promise.all(taskMiners.map((miner: any) => ethers.provider.getBalance(miner.address)));
    const minerPayouts = minerAfter.map((balance: bigint, index: number) => balance - minerBefore[index]);
    const aggregatorReward = (await ethers.provider.getBalance(aggregator.address)) - aggregatorBefore;
    const publisherRefund = (await ethers.provider.getBalance(publisher.address)) - publisherBefore;
    const minerRewardTotal = minerPayouts.reduce((sum: bigint, value: bigint) => sum + value, 0n);
    const attackerReward = maliciousIndices.reduce((sum, index) => sum + minerPayouts[index], 0n);
    const pool = parseEther("1");
    equal(minerRewardTotal + aggregatorReward + publisherRefund, pool);
    equal(await escrow.escrowBalance(taskID), 0n);
    selectiveRevealResults.push({
      label,
      acceptedCount: taskMiners.length,
      validRevealCount: revealIndices.length,
      validRevealIndices: revealIndices,
      withheldIndices: taskMiners.map((_: unknown, index: number) => index).filter(index => !revealIndices.includes(index)),
      maliciousIndices,
      medianCap: String(settlement.medianCap),
      effectiveScores: effective.map(String),
      effectiveTotal: String(settlement.effectiveTotal),
      minerPayoutsWei: minerPayouts.map(String),
      maliciousPayoutWei: String(attackerReward),
      honestPayoutWei: String(minerRewardTotal - attackerReward),
      aggregatorRewardWei: String(aggregatorReward),
      publisherRefundWei: String(publisherRefund),
      rewardPoolWei: String(pool),
      rewardPoolConserved: minerRewardTotal + aggregatorReward + publisherRefund === pool,
    });
  }

  const selectiveRevealResults: any[] = [];

  const inflationTask = "INCENTIVE-V2-INFLATION";
  const inflationMiners = miners.slice(0, 5);
  const inflationScores = [100n, 100n, 100n, 100n, 10000n];
  const inflation = await publish(inflationTask, inflationMiners, inflationScores);
  equal(await blockPublisher.taskCommitmentVersion(inflationTask), 2n);
  notEqual(await blockPublisher.taskAcceptedSetHash(inflationTask), ethers.ZeroHash);
  equal(await blockPublisher.acceptedPayloadHash(inflationTask, inflationMiners[4].address), inflation.payloadHashes[4]);
  const inflationGas = await revealAndFinalize(inflationTask, inflationMiners, inflationScores, inflation);
  const inflationState = await reward.incentiveSettlements(inflationTask);
  equal(inflationState.medianCap, 100n);
  equal(inflationState.effectiveTotal, 500n);
  for (const miner of inflationMiners) equal(await reward.effectiveRewardScore(inflationTask, miner.address), 100n);
  await rejects(reward.finalizeRewardScores(inflationTask), /Incentive scores already finalized/);
  const balancesBeforeDistribution = await Promise.all(inflationMiners.map((miner: any) => ethers.provider.getBalance(miner.address)));
  const distributionReceipt = await (await reward.connect(owner).distribute(inflationTask)).wait();
  const balancesAfterDistribution = await Promise.all(inflationMiners.map((miner: any) => ethers.provider.getBalance(miner.address)));
  for (let i = 0; i < inflationMiners.length; i++) equal(balancesAfterDistribution[i] - balancesBeforeDistribution[i], parseEther("0.18"));
  equal(await escrow.escrowBalance(inflationTask), 0n);
  equal((await escrow.tasks(inflationTask)).status, 4n);
  await rejects(reward.distribute(inflationTask), /Block already distributed/);

  const evenTask = "INCENTIVE-V2-EVEN";
  const evenMiners = miners.slice(0, 4);
  const evenScores = [10n, 21n, 30n, 41n];
  const even = await publish(evenTask, evenMiners, evenScores);
  await revealAndFinalize(evenTask, evenMiners, evenScores, even);
  const evenState = await reward.incentiveSettlements(evenTask);
  equal(evenState.medianCap, 25n);
  deepEqual(await Promise.all(evenMiners.map((miner: any) => reward.effectiveRewardScore(evenTask, miner.address))), [10n, 21n, 25n, 25n]);

  const heterogeneousTask = "INCENTIVE-V2-HETEROGENEOUS";
  const heterogeneousMiners = miners.slice(0, 5);
  const heterogeneousScores = [20n, 40n, 60n, 80n, 1000n];
  const heterogeneous = await publish(heterogeneousTask, heterogeneousMiners, heterogeneousScores);
  await revealAndFinalize(heterogeneousTask, heterogeneousMiners, heterogeneousScores, heterogeneous);
  const heterogeneousState = await reward.incentiveSettlements(heterogeneousTask);
  equal(heterogeneousState.medianCap, 60n);
  deepEqual(await Promise.all(heterogeneousMiners.map((miner: any) => reward.effectiveRewardScore(heterogeneousTask, miner.address))), [20n, 40n, 60n, 60n, 60n]);
  const heterogeneousBefore = await Promise.all(heterogeneousMiners.map((miner: any) => ethers.provider.getBalance(miner.address)));
  await (await reward.connect(owner).distribute(heterogeneousTask)).wait();
  const heterogeneousAfter = await Promise.all(heterogeneousMiners.map((miner: any) => ethers.provider.getBalance(miner.address)));
  deepEqual(heterogeneousAfter.map((v: bigint, i: number) => v - heterogeneousBefore[i]), [parseEther("0.075"), parseEther("0.15"), parseEther("0.225"), parseEther("0.225"), parseEther("0.225")]);

  const zeroTask = "INCENTIVE-V2-ZERO";
  const zeroMiners = miners.slice(0, 2);
  const zeroScores = [0n, 0n];
  const zero = await publish(zeroTask, zeroMiners, zeroScores);
  await revealAndFinalize(zeroTask, zeroMiners, zeroScores, zero);
  equal((await reward.incentiveSettlements(zeroTask)).effectiveTotal, 0n);
  const publisherBeforeRefund = await ethers.provider.getBalance(publisher.address);
  await reward.connect(owner).distribute(zeroTask);
  equal((await ethers.provider.getBalance(publisher.address)) - publisherBeforeRefund, parseEther("1"));
  equal(await escrow.escrowBalance(zeroTask), 0n);
  const experimentRows: any[] = [];
  const minerPool = parseEther("0.9");
  const inflationFactors = [1, 2, 5, 10, 50, 100];
  for (const factor of inflationFactors) {
    const taskID = `INCENTIVE-V2-INFLATION-${factor}X`;
    const participants = miners.slice(0, 5);
    const scores = [100n, 100n, 100n, 100n, BigInt(100 * factor)];
    let attackerPayout: bigint;
    let medianCap: bigint;
    let effectiveScores: bigint[];
    let publicationGas: bigint;
    let revealGas: bigint;
    let finalizationGas: bigint;
    let settlementGas: bigint;
    if (factor === 100) {
      attackerPayout = balancesAfterDistribution[4] - balancesBeforeDistribution[4];
      medianCap = inflationState.medianCap;
      effectiveScores = await Promise.all(participants.map((m: any) => reward.effectiveRewardScore(inflationTask, m.address)));
      publicationGas = inflation.receipt.gasUsed;
      revealGas = inflationGas.revealGas;
      finalizationGas = inflationGas.finalizeGas;
      settlementGas = distributionReceipt.gasUsed;
    } else {
      const fixture = await publish(taskID, participants, scores);
      const gas = await revealAndFinalize(taskID, participants, scores, fixture);
      medianCap = (await reward.incentiveSettlements(taskID)).medianCap;
      effectiveScores = await Promise.all(participants.map((m: any) => reward.effectiveRewardScore(taskID, m.address)));
      const before = await ethers.provider.getBalance(participants[4].address);
      const settleReceipt = await (await reward.connect(owner).distribute(taskID)).wait();
      attackerPayout = (await ethers.provider.getBalance(participants[4].address)) - before;
      publicationGas = fixture.receipt.gasUsed;
      revealGas = gas.revealGas;
      finalizationGas = gas.finalizeGas;
      settlementGas = settleReceipt.gasUsed;
    }
    const rawTotal = scores.reduce((sum, score) => sum + score, 0n);
    const uncappedReference = minerPool * scores[4] / rawTotal;
    experimentRows.push({
      category: "single_reported_score_inflation",
      factor,
      rawScores: scores.map(String),
      medianCap: String(medianCap),
      effectiveScores: effectiveScores.map(String),
      contractAttackerPayoutWei: String(attackerPayout),
      uncappedAllocationReferenceWei: String(uncappedReference),
      cappedGainVs1xWei: String(attackerPayout - parseEther("0.18")),
      gas: {
        acceptedSet: String(publicationGas),
        allRevealsTotal: String(revealGas),
        finalization: String(finalizationGas),
        distribution: String(settlementGas),
      },
    });
  }

  const collusionRows: any[] = [];
  for (const colluders of [2, 3]) {
    const taskID = `INCENTIVE-V2-COLLUSION-${colluders}`;
    const participants = miners.slice(0, 5);
    const scores = Array.from({ length: 5 }, (_, index) => BigInt(index < 5 - colluders ? 100 : 10000));
    const fixture = await publish(taskID, participants, scores);
    const gas = await revealAndFinalize(taskID, participants, scores, fixture);
    const medianCap = (await reward.incentiveSettlements(taskID)).medianCap;
    const effectiveScores = await Promise.all(participants.map((m: any) => reward.effectiveRewardScore(taskID, m.address)));
    const before = await Promise.all(participants.map((m: any) => ethers.provider.getBalance(m.address)));
    const settleReceipt = await (await reward.connect(owner).distribute(taskID)).wait();
    const after = await Promise.all(participants.map((m: any) => ethers.provider.getBalance(m.address)));
    const attackerPayout = after.slice(5 - colluders).reduce((sum: bigint, value: bigint, offset: number) => sum + value - before[5 - colluders + offset], 0n);
    collusionRows.push({
      category: "colluding_score_inflation",
      colluders,
      rawScores: scores.map(String),
      medianCap: String(medianCap),
      effectiveScores: effectiveScores.map(String),
      contractAttackerGroupPayoutWei: String(attackerPayout),
      contractAttackerGroupShareOfMinerPoolBps: String(attackerPayout * 10000n / minerPool),
      gas: {
        acceptedSet: String(fixture.receipt.gasUsed),
        allRevealsTotal: String(gas.revealGas),
        finalization: String(gas.finalizeGas),
        distribution: String(settleReceipt.gasUsed),
      },
    });
  }

  const partialTask = "INCENTIVE-V2-UNREVEALED-EXCLUDED";
  const partialMiners = miners.slice(0, 3);
  const partialScores = [10n, 100n, 1000n];
  const partial = await publish(partialTask, partialMiners, partialScores);
  await reward.connect(partialMiners[0]).revealScore(partialTask, partialScores[0], partial.nonces[0], partial.scoreCommits[0]);
  await ethers.provider.send("evm_increaseTime", [172801]);
  await ethers.provider.send("evm_mine", []);
  await reward.finalizeRewardScores(partialTask);
  const partialState = await reward.incentiveSettlements(partialTask);
  equal(partialState.revealCount, 1n);
  equal(partialState.medianCap, 10n);
  deepEqual(await Promise.all(partialMiners.map((miner: any) => reward.effectiveRewardScore(partialTask, miner.address))), [10n, 0n, 0n]);

  const partialTwoTask = "INCENTIVE-V2-TWO-ELIGIBLE";
  const partialTwoScores = [10n, 40n, 1000n];
  const partialTwo = await publish(partialTwoTask, partialMiners, partialTwoScores);
  await reward.connect(partialMiners[0]).revealScore(partialTwoTask, 10n, partialTwo.nonces[0], partialTwo.scoreCommits[0]);
  await reward.connect(partialMiners[1]).revealScore(partialTwoTask, 40n, partialTwo.nonces[1], partialTwo.scoreCommits[1]);
  await ethers.provider.send("evm_increaseTime", [172801]);
  await ethers.provider.send("evm_mine", []);
  await reward.finalizeRewardScores(partialTwoTask);
  const partialTwoState = await reward.incentiveSettlements(partialTwoTask);
  equal(partialTwoState.revealCount, 2n);
  equal(partialTwoState.medianCap, 25n);
  deepEqual(await Promise.all(partialMiners.map((miner: any) => reward.effectiveRewardScore(partialTwoTask, miner.address))), [10n, 25n, 0n]);

  await selectiveRevealCase(
    "one_honest_withheld", [10n, 20n, 30n, 40n, 50n], [0, 1, 2, 3],
    25n, [10n, 20n, 25n, 25n, 0n], 80n,
  );
  await selectiveRevealCase(
    "two_honest_withheld", [10n, 20n, 30n, 40n, 50n], [0, 1, 2],
    20n, [10n, 20n, 20n, 0n, 0n], 50n,
  );
  await selectiveRevealCase(
    "colluders_majority_valid", [100n, 200n, 300n, 10000n, 10000n], [0, 3, 4],
    10000n, [100n, 0n, 0n, 10000n, 10000n], 20100n, [3, 4],
  );
  await selectiveRevealCase(
    "single_valid_reveal", [30n, 40n, 50n, 60n, 70n], [0],
    30n, [30n, 0n, 0n, 0n, 0n], 30n,
  );
  await selectiveRevealCase(
    "no_valid_reveals", [0n, 0n, 0n, 0n, 0n], [],
    0n, [0n, 0n, 0n, 0n, 0n], 0n,
  );

  const maximumScore = (BigInt(1) << BigInt(128)) - BigInt(1);
  const maximumScoreTask = "INCENTIVE-V2-MAX-SCORE";
  const maximumScoreFixture = await publish(maximumScoreTask, [miners[0]], [maximumScore]);
  const maximumScoreGas = await revealAndFinalize(maximumScoreTask, [miners[0]], [maximumScore], maximumScoreFixture);
  const maximumScoreState = await reward.incentiveSettlements(maximumScoreTask);
  equal(maximumScoreState.medianCap, maximumScore);
  equal(await reward.effectiveRewardScore(maximumScoreTask, miners[0].address), maximumScore);

  const bindingTask = "INCENTIVE-V2-REPLAY";
  const bindingMiners = miners.slice(0, 1);
  const bindingScores = [9n];
  const binding = await publish(bindingTask, bindingMiners, bindingScores);
  await rejects(
    reward.connect(bindingMiners[0]).revealScore(bindingTask, 9n, binding.nonces[0], keccak256(toUtf8Bytes("wrong"))),
    /scoreCommit arg mismatch/,
  );
  equal((await reward.minerReveals(bindingTask, bindingMiners[0].address)).revealed, false);
  await rejects(reward.connect(bindingMiners[0]).revealScore(bindingTask, 10n, binding.nonces[0], binding.scoreCommits[0]), /scoreCommit arg mismatch/);
  const mutatedNonce = `0x${"99".repeat(32)}`;
  await rejects(reward.connect(bindingMiners[0]).revealScore(bindingTask, 9n, mutatedNonce, binding.scoreCommits[0]), /scoreCommit arg mismatch/);
  const rewardAddress = await reward.getAddress();
  const mutatedCommitments = await Promise.all([
    reward.computeScoreCommitment(rewardAddress, bindingTask, 8, binding.sessionID, bindingMiners[0].address, binding.payloadHashes[0], 9n, binding.nonces[0]),
    reward.computeScoreCommitment(rewardAddress, bindingTask, 7, `0x${"56".repeat(16)}`, bindingMiners[0].address, binding.payloadHashes[0], 9n, binding.nonces[0]),
    reward.computeScoreCommitment(rewardAddress, "OTHER-TASK", 7, binding.sessionID, bindingMiners[0].address, binding.payloadHashes[0], 9n, binding.nonces[0]),
    reward.computeScoreCommitment(rewardAddress, bindingTask, 7, binding.sessionID, bindingMiners[0].address, `0x${"77".repeat(32)}`, 9n, binding.nonces[0]),
    reward.computeScoreCommitment("0x1111111111111111111111111111111111111111", bindingTask, 7, binding.sessionID, bindingMiners[0].address, binding.payloadHashes[0], 9n, binding.nonces[0]),
    reward.computeScoreCommitment(rewardAddress, bindingTask, 7, binding.sessionID, miners[6].address, binding.payloadHashes[0], 9n, binding.nonces[0]),
  ]);
  const domainSeparator = await reward.SCORE_UPDATE_COMMITMENT_DOMAIN();
  const wrongChainCommitment = keccak256(AbiCoder.defaultAbiCoder().encode(
    ["bytes32", "uint256", "uint256", "address", "string", "uint256", "bytes16", "address", "bytes32", "uint256", "bytes32"],
    [domainSeparator, 2n, chainId + 1n, rewardAddress, bindingTask, 7n, binding.sessionID, bindingMiners[0].address, binding.payloadHashes[0], 9n, binding.nonces[0]],
  ));
  mutatedCommitments.push(wrongChainCommitment);
  for (const mutated of mutatedCommitments) {
    await rejects(reward.connect(bindingMiners[0]).revealScore(bindingTask, 9n, binding.nonces[0], mutated), /scoreCommit arg mismatch/);
  }
  await rejects(reward.connect(miners[6]).revealScore(bindingTask, 9n, binding.nonces[0], binding.scoreCommits[0]), /Miner update not accepted/);
  await reward.connect(bindingMiners[0]).revealScore(bindingTask, 9n, binding.nonces[0], binding.scoreCommits[0]);
  await rejects(
    reward.connect(bindingMiners[0]).revealScore(bindingTask, 9n, binding.nonces[0], binding.scoreCommits[0]),
    /Already revealed/,
  );
  await ethers.provider.send("evm_increaseTime", [172801]);
  await ethers.provider.send("evm_mine", []);
  await reward.finalizeRewardScores(bindingTask);
  equal((await reward.incentiveSettlements(bindingTask)).revealCount, 1n);
  equal((await reward.incentiveSettlements(bindingTask)).medianCap, 9n);
  await rejects(blockPublisher.connect(backendPublisher).publishBlockV2(
    bindingTask, keccak256(toUtf8Bytes("replacement-model")), 1n, aggregator.address,
    [bindingMiners[0].address], [binding.scoreCommits[0]], [binding.payloadHashes[0]],
    7n, binding.sessionID, binding.manifestHash,
  ), /Block exists/);

  const maxTask = "INCENTIVE-V2-MAX-64";
  const latest = await ethers.provider.getBlock("latest");
  const accuracyNonce = `0x${"01".repeat(32)}`;
  const accuracyCommit = keccak256(solidityPacked(["uint256", "bytes32"], [1n, accuracyNonce]));
  await escrow.connect(publisher).publishTask(maxTask, accuracyCommit, BigInt(latest.timestamp + 1000), { value: parseEther("0.1") });
  const maximumWallets = Array.from({ length: 64 }, () => Wallet.createRandom());
  const addresses = maximumWallets.map((wallet) => wallet.address);
  const maximumScores = maximumWallets.map((_: unknown, index: number) => BigInt(index + 1));
  const hashes = addresses.map((_: string, index: number) => keccak256(toUtf8Bytes(`cap-payload-${index}`)));
  const maximumNonces = addresses.map((_: string, index: number) => `0x${(index + 1000).toString(16).padStart(64, "0")}`);
  const maximumSession = `0x${"ab".repeat(16)}`;
  const maxRewardAddress = await reward.getAddress();
  const commits = await Promise.all(maximumWallets.map((wallet, index) => reward.computeScoreCommitment(
    maxRewardAddress, maxTask, 1n, maximumSession, wallet.address, hashes[index], maximumScores[index], maximumNonces[index],
  )));
  await rejects(blockPublisher.connect(miners[7]).publishBlockV2(
    maxTask, keccak256(toUtf8Bytes("unauthorized-model")), 1n, aggregator.address,
    [addresses[0]], [commits[0]], [hashes[0]], 1n, `0x${"ab".repeat(16)}`, keccak256(toUtf8Bytes("unauthorized-manifest")),
  ), /Only authorized publisher/);
  const maxReceipt = await (await blockPublisher.connect(backendPublisher).publishBlockV2(
    maxTask, keccak256(toUtf8Bytes("max-model")), 1n, aggregator.address, addresses, commits, hashes,
    1n, maximumSession, keccak256(toUtf8Bytes("max-manifest")),
  )).wait();
  equal((await blockPublisher.getParticipants(maxTask)).length, 64);
  await reward.connect(publisher).revealAccuracy(maxTask, 1n, accuracyNonce, accuracyCommit);
  const maximumRevealGas: bigint[] = [];
  for (let i = 0; i < maximumWallets.length; i++) {
    await ethers.provider.send("hardhat_setBalance", [addresses[i], "0x56BC75E2D63100000"]);
    await ethers.provider.send("hardhat_impersonateAccount", [addresses[i]]);
    const signer = await ethers.getSigner(addresses[i]);
    const receipt = await (await reward.connect(signer).revealScore(maxTask, maximumScores[i], maximumNonces[i], commits[i])).wait();
    maximumRevealGas.push(receipt.gasUsed);
    await ethers.provider.send("hardhat_stopImpersonatingAccount", [addresses[i]]);
  }
  await ethers.provider.send("evm_increaseTime", [172801]);
  await ethers.provider.send("evm_mine", []);
  const maximumFinalizeReceipt = await (await reward.finalizeRewardScores(maxTask)).wait();
  const maximumSettlement = await reward.incentiveSettlements(maxTask);
  equal(maximumSettlement.revealCount, 64n);
  equal(maximumSettlement.medianCap, 32n);
  equal(maximumSettlement.effectiveTotal, 1552n);
  const maximumDistributionReceipt = await (await reward.distribute(maxTask)).wait();
  equal(await escrow.escrowBalance(maxTask), 0n);
  const overTask = "INCENTIVE-V2-MAX-65";
  const latestForOverTask = await ethers.provider.getBlock("latest");
  await escrow.connect(publisher).publishTask(overTask, accuracyCommit, BigInt(latestForOverTask.timestamp + 1000), { value: parseEther("0.1") });
  await rejects(
    blockPublisher.connect(backendPublisher).publishBlockV2(
      overTask, keccak256(toUtf8Bytes("over-model")), 1n, aggregator.address,
      [...addresses, Wallet.createRandom().address], [...commits, commits[0]], [...hashes, hashes[0]],
      1n, `0x${"ac".repeat(16)}`, keccak256(toUtf8Bytes("over-manifest")),
    ),
    /Invalid incentive participant count/,
  );

  const measured: any = {
    status: "PASS",
    assertions: assertionCount,
    chainId: chainId.toString(),
    vector,
    inflationMedian: inflationState.medianCap.toString(),
    inflationEffectiveScores: await Promise.all(inflationMiners.map(async (miner: any) => String(await reward.effectiveRewardScore(inflationTask, miner.address)))),
    heterogeneousEvenMedian: evenState.medianCap.toString(),
    heterogeneousFiveMedian: heterogeneousState.medianCap.toString(),
    heterogeneousFiveEffectiveScores: [20, 40, 60, 60, 60],
    unrevealedScoreExcludedMedian: partialState.medianCap.toString(),
    twoEligibleMedian: partialTwoState.medianCap.toString(),
    selectiveRevealResults,
    maximumPermittedScore: maximumScore.toString(),
    maximumParticipantMedian: maximumSettlement.medianCap.toString(),
    maximumParticipantEffectiveTotal: maximumSettlement.effectiveTotal.toString(),
    zeroDenominatorRefundWei: parseEther("1").toString(),
    scoreInflationExperiments: experimentRows,
    collusionExperiments: collusionRows,
    gas: {
      acceptedSet5: inflation.receipt.gasUsed.toString(),
      scoreReveal5Total: inflationGas.revealGas.toString(),
      medianFinalize5: inflationGas.finalizeGas.toString(),
      distribute5: distributionReceipt.gasUsed.toString(),
      acceptedSet64: maxReceipt.gasUsed.toString(),
      scoreReveal1: maximumScoreGas.revealGasEach[0].toString(),
      scoreReveal64Average: (maximumRevealGas.reduce((sum, gas) => sum + gas, 0n) / BigInt(maximumRevealGas.length)).toString(),
      medianFinalize64: maximumFinalizeReceipt.gasUsed.toString(),
      distribute64: maximumDistributionReceipt.gasUsed.toString(),
    },
    escrowPoolConserved: true,
  };
  console.log(JSON.stringify(measured, null, 2));
  const artifactPath = path.resolve(process.cwd(), "../experimentation_and_result_Analysis/experimentation_results/incentive_v2_contract_regression.json");
  await mkdir(path.dirname(artifactPath), { recursive: true });
  await writeFile(artifactPath, `${JSON.stringify(measured, null, 2)}\n`, "utf8");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
