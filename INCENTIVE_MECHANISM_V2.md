# HealChain incentive mechanism v2

## Status

Incentive v2 is an opt-in settlement mechanism for `nife_p256_coord_v2` tasks. New tasks default to incentive version 1. The task form exposes an explicit version selector; selecting version 2 requires the updated `BlockPublisher` and `RewardDistribution`, a TP-authorized v2 session, publisher approval of the final accepted manifest, and no more than 64 accepted miners. Historical commitments remain version 1.

Evidence in this checkout includes a local Hardhat contract harness (60 assertions), Python/TypeScript/Solidity commitment-vector agreement, and existing NIFE v2 component tests. It does not include a complete M1–M7 run or a fresh real FL training run. See `INCENTIVE_REDESIGN_IMPLEMENTATION_REPORT.md`.

## Contribution score and cap

The miner's score definition is unchanged. The FL-client computes the L2 norm of its quantized local update after dequantizing by the existing scale, then encodes it with `SCORE_PRECISION = 10^6`:

```text
rawScore_i = floor(gradient_l2_norm(delta_prime_i, 10^6) * 10^6)
```

The v2 commitment accepts an unsigned score up to `2^128 - 1`. Non-finite/negative score handling remains at the existing miner validation boundaries. The contract does not recalculate or prove this norm.

At settlement, let `V` be the miners in the published accepted set whose score reveals passed the contract commitment checks. Sort their raw integer scores. The median cap `m` is the middle score for odd `|V|`, and the floor of the mean of the two middle scores for even `|V|`. The contract uses overflow-safe arithmetic for the even median.

```text
c_i = min(rawScore_i, m)   if miner i has a valid reveal
c_i = 0                   otherwise
C = sum_i c_i
```

Unrevealed miners are excluded from the median and have effective reward score zero. An invalid reveal reverts and does not enter settlement. The contract freezes the median, effective scores, denominator, escrow pool, and configured aggregator cut once, after both reveal and dispute windows close.

## Payout and rounding

For escrow pool `R` and configured aggregator basis points `b`:

```text
aggregatorCut = floor(R * b / 10,000)
minerPool = R - aggregatorCut
```

If `C == 0`, the whole frozen pool is returned to the task publisher and the aggregator receives zero. Otherwise each positive-score miner receives `floor(minerPool * c_i / C)`. Integer-division residue is added to the aggregator's configured cut. The contract checks that escrow still equals the frozen pool before distributing. Escrow release and reward/block completion happen in the same EVM transaction.

This policy conserves the escrowed pool. A zero denominator does not use the legacy equal-share fallback.

## Commitment and accepted-set binding

The FL-client first creates the actual sparse EC ciphertext object. Its `payloadHash` is SHA-256 over the protocol's canonical UTF-8 JSON encoding of that object. The transport envelope carries the same digest as authenticated metadata; the envelope's separate `envelopeHash` is SHA-256 over canonical JSON of the complete envelope. `scoreCommit` is calculated after the ciphertext digest exists and is not included in that digest, so there is no circular dependency.

The commitment uses Keccak-256 over Solidity `abi.encode` with these typed values in exactly this order:

```text
bytes32 domain = keccak256("HealChain/score-update-commitment/v2")
uint256 version = 2
uint256 chainId
address RewardDistribution (verifying contract)
string taskID
uint256 round
bytes16 session UUID
address miner
bytes32 payloadHash
uint256 scoreUint
bytes32 nonce
```

The Python helper `nife_protocol_v2/incentive.py`, TypeScript helper `backend/src/crypto/incentiveCommitment.ts`, and Solidity `RewardDistribution.computeScoreCommitment` use this encoding. A v2 reveal is recomputed by the deployed contract from its chain ID, own address, published task/round/session, caller address, and M6-accepted payload hash, and compared with the commitment in the published block. Legacy commitment verification remains a separate branch.

During v2 M6 publication, the backend verifies the publisher's approval of the exact final manifest and checks accepted submissions against the persisted task/session records. It passes aligned participants, commitments, payload hashes, round, session ID, and manifest hash to `BlockPublisher.publishBlockV2`. The contract stores these bindings and an accepted-set root. The contract does not independently verify the off-chain publisher signature: the authorized backend publisher is a trust boundary and must submit only backend-verified metadata.

## Lifecycle and source entry points

1. Task creation records `incentiveVersion` (`1` by default; `2` only with NIFE v2).
2. The publisher-authorized session descriptor binds incentive version, chain and RewardDistribution address.
3. The FL-client preserves the existing L2 score, encrypts the sparse update, derives the digest-bound v2 commitment, signs the manifest, and saves local reveal metadata.
4. Backend validates task/session/miner/round and the signed manifest, then stores the commitment and digest. It does not calculate an authoritative score.
5. Aggregator finalization carries the exact publisher-approved accepted set to the backend; M6 publication binds it on chain.
6. Miner reveal verifies the accepted update-bound commitment. Repeat reveals are rejected.
7. After the configured windows close, any caller may finalize the median settlement. The backend reward service and frontend wallet flow finalize before distribution. V2 settlement state is read from chain.

Relevant sources: `fl_client/src/tasks/lifecycle.py`, `fl_client/src/crypto/nife_v2.py`, `nife_protocol_v2/incentive.py`, `backend/src/services/nifeV2Service.ts`, `backend/src/services/publisherService.ts`, `backend/src/services/rewardService.ts`, `contracts/src/BlockPublisher.sol`, `contracts/src/RewardDistribution.sol`, `frontend/src/components/forms/ScoreRevealForm.tsx`, and `frontend/src/hooks/useContract.ts`.

## Limits and threat model

Median capping limits the score-weighted payout of a single high report when the valid-reveal median remains representative. It does not remove an update from aggregation, validate that the reported norm is true, prove honest training, prevent model poisoning, or provide Byzantine robustness. A false score and a valid encrypted update can be committed together. Two of five equal-score colluders preserve the honest median in the executed fixture; three of five inflated colluders move the median and captured 99.33% of the miner pool in the executed fixture. The method is not general collusion resistance.

The M6 accepted-set record relies on publisher approval checked by the backend and the authorized publisher caller. It is not a zero-knowledge proof of accepted-set correctness. Existing NIFE v2 privacy/trust assumptions, sparse metadata leakage, publisher/aggregator collusion risks, and lack of a formal security proof remain unchanged.

The 64-miner cap bounds insertion-sort median finalization (`O(n^2)`), accepted-set duplicate detection (`O(n^2)`), and payout loops (`O(n)`) in this prototype. These limits do not constitute a gas guarantee for all target chains.

### Adversarial evaluation update (2026-12-18)

The expanded local Hardhat regression passed 90 assertions and added actual selective-reveal settlement cases. In the tested one-inflator fixture, the attacker's 0.18 ETH payout stayed fixed across reported-score multipliers 1x through 100x. With two of five colluding inflated-score revealers, their combined reward was 40% of the miner pool; with three of five, they controlled the valid-reveal median and captured 99.33% of the miner pool. Selective-reveal cases conserved the 1 ETH pool; no valid reveals caused a full publisher refund. These are specific in-process Hardhat outcomes, not guarantees for arbitrary participation patterns or a defense against collusion. See `ADVERSARIAL_EVALUATION_REPORT.md` and `experimentation_and_result_Analysis/adversarial_evaluation/results/incentive_v2_contract_regression.json`.

## Reproduction

From the repository root (Python 3.14 was used for these checks):

```powershell
C:\Python314\python.exe -m pytest tests\nife_v2\test_incentive_commitment.py -q
```

```powershell
cd backend
npx.cmd tsx scripts/verifyIncentiveCommitment.ts
npx.cmd tsc --noEmit
```

```powershell
cd contracts
npm.cmd run compile
npx.cmd hardhat run scripts/incentive-v2-regression.ts
```

The Hardhat script deploys the actual compiled contracts on a disposable in-process chain. The normal Hardhat test command currently discovers no TypeScript test runner; invoke the regression script above for executed assertions. It writes actual execution output to `experimentation_and_result_Analysis/experimentation_results/incentive_v2_contract_regression.json`.

The additive Prisma migration is `20261218120000_incentive_v2` in both the canonical and fresh-install migration paths. Validate and deploy only to an explicitly disposable database. Existing database migration recovery and production rollout are separate operations.
