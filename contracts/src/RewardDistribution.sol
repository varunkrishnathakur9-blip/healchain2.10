// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import "@openzeppelin/contracts/utils/math/Math.sol";

interface IEscrow {
    function escrowBalance(string calldata taskID) external view returns (uint256);
    function taskPublisher(string calldata taskID) external view returns (address);
    function taskAccuracyCommit(string calldata taskID) external view returns (bytes32);
    function releaseReward(string calldata taskID, address recipient, uint256 amount) external;
    function markTaskPublished(string calldata taskID) external;
}

interface IBlockPublisher {
    function PUBLISHER_REVEAL_WINDOW() external view returns (uint256);
    function getBlockMeta(string calldata taskID)
        external
        view
        returns (
            bytes32 modelHash,
            uint256 accuracy,
            address aggregator,
            uint256 timestamp,
            uint256 revealDeadline,
            bool distributed
        );

    function getParticipants(string calldata taskID) external view returns (address[] memory);
    function getScoreCommits(string calldata taskID) external view returns (bytes32[] memory);
    function taskCommitmentVersion(string calldata taskID) external view returns (uint8);
    function taskRound(string calldata taskID) external view returns (uint256);
    function taskSessionID(string calldata taskID) external view returns (bytes16);
    function acceptedPayloadHash(string calldata taskID, address miner) external view returns (bytes32);
    function markDistributed(string calldata taskID) external;
}

contract RewardDistribution is ReentrancyGuard {
    uint256 public constant MAX_INCENTIVE_SCORE = type(uint128).max;
    uint256 public constant MAX_INCENTIVE_PARTICIPANTS = 64;
    bytes32 public constant SCORE_UPDATE_COMMITMENT_DOMAIN = keccak256("HealChain/score-update-commitment/v2");

    IEscrow public escrow;
    IBlockPublisher public blockPublisher;

    // Algorithm-7 runtime knobs
    uint256 public immutable SCORE_REVEAL_WINDOW;
    uint256 public immutable DISPUTE_GRACE;
    uint16 public immutable AGGREGATOR_SHARE_BPS;

    struct Reveal {
        uint256 score;
        bool revealed;
    }

    struct IncentiveSettlement {
        bool finalized;
        uint256 medianCap;
        uint256 effectiveTotal;
        uint256 rewardPool;
        uint256 minerPool;
        uint256 aggregatorReward;
        uint256 revealCount;
    }

    mapping(string => mapping(address => Reveal)) public minerReveals;
    mapping(string => uint256) public totalScore;
    mapping(string => bool) public accuracyRevealed;
    mapping(string => bool) public rewardsDistributed;
    mapping(string => uint256) public minersRevealDeadline;
    mapping(string => uint256) public revealedAccuracy;
    mapping(string => IncentiveSettlement) public incentiveSettlements;
    mapping(string => mapping(address => uint256)) public effectiveRewardScore;

    event AccuracyRevealed(string indexed taskID, uint256 accuracy);
    event ScoreRevealed(string indexed taskID, address miner, uint256 score);
    event RewardsDistributed(string indexed taskID, uint256 totalReward, uint256 aggregatorReward);
    event RewardsPaid(string indexed taskID);
    event IncentiveScoresFinalized(string indexed taskID, uint256 medianCap, uint256 effectiveTotal, uint256 revealCount);

    constructor(
        address escrowAddr,
        address blockPublisherAddr,
        uint256 scoreRevealWindowSec,
        uint256 disputeGraceSec,
        uint16 aggregatorShareBps
    ) {
        require(escrowAddr != address(0), "Invalid escrow");
        require(blockPublisherAddr != address(0), "Invalid block publisher");
        require(aggregatorShareBps <= 10_000, "Invalid aggregator share");

        escrow = IEscrow(escrowAddr);
        blockPublisher = IBlockPublisher(blockPublisherAddr);
        DISPUTE_GRACE = disputeGraceSec == 0 ? 1 days : disputeGraceSec;
        uint256 publisherRevealWindow = IBlockPublisher(blockPublisherAddr).PUBLISHER_REVEAL_WINDOW();
        SCORE_REVEAL_WINDOW = scoreRevealWindowSec == 0
            ? publisherRevealWindow + DISPUTE_GRACE
            : scoreRevealWindowSec;
        require(
            SCORE_REVEAL_WINDOW >= publisherRevealWindow + DISPUTE_GRACE,
            "Score reveal window too short"
        );
        AGGREGATOR_SHARE_BPS = aggregatorShareBps;
    }

    // =============================================================
    // M7a: Publisher reveals true accuracy (Commit-Reveal)
    // =============================================================
    function revealAccuracy(
        string calldata taskID,
        uint256 accuracy,
        bytes32 nonce,
        bytes32 commitHash // kept for frontend compatibility; checked against stored commit when provided
    ) external {
        require(!accuracyRevealed[taskID], "Accuracy already revealed");

        (
            bytes32 modelHash,
            ,
            ,
            ,
            uint256 revealDeadline,
            bool distributed
        ) = blockPublisher.getBlockMeta(taskID);

        require(modelHash != bytes32(0), "No published block");
        require(!distributed, "Block already distributed");
        require(block.timestamp < revealDeadline, "Publisher reveal window closed");

        address publisher = escrow.taskPublisher(taskID);
        require(publisher != address(0), "Unknown task");
        require(msg.sender == publisher, "Only publisher");

        bytes32 expectedCommit = escrow.taskAccuracyCommit(taskID);
        require(expectedCommit != bytes32(0), "Missing task commit");

        bytes32 computedCommit = keccak256(abi.encodePacked(accuracy, nonce));
        require(computedCommit == expectedCommit, "Invalid accuracy reveal");
        if (commitHash != bytes32(0)) {
            require(commitHash == expectedCommit, "Commit mismatch");
        }

        accuracyRevealed[taskID] = true;
        revealedAccuracy[taskID] = accuracy;
        minersRevealDeadline[taskID] = block.timestamp + SCORE_REVEAL_WINDOW;

        emit AccuracyRevealed(taskID, accuracy);
    }

    function markTaskPublished(string calldata taskID) external returns (bool) {
        require(msg.sender == address(blockPublisher), "Only block publisher");
        escrow.markTaskPublished(taskID);
        return true;
    }

    // =============================================================
    // M7b: Miner reveals contribution score
    // =============================================================
    function revealScore(
        string calldata taskID,
        uint256 score,
        bytes32 nonce,
        bytes32 scoreCommit // kept for frontend compatibility; strict check is against on-chain block commit
    ) external {
        (bytes32 modelHash, , , , , bool distributed) = blockPublisher.getBlockMeta(taskID);
        require(modelHash != bytes32(0), "No published block");
        require(!distributed, "Block already distributed");
        require(accuracyRevealed[taskID], "Publisher not revealed");
        require(
            block.timestamp < minersRevealDeadline[taskID],
            "Miner reveal window closed"
        );
        require(!minerReveals[taskID][msg.sender].revealed, "Already revealed");

        bytes32 expected;
        if (blockPublisher.taskCommitmentVersion(taskID) == 2) {
            require(score <= MAX_INCENTIVE_SCORE, "Score exceeds incentive limit");
            bytes32 payloadHash = blockPublisher.acceptedPayloadHash(taskID, msg.sender);
            require(payloadHash != bytes32(0), "Miner update not accepted");
            expected = computeScoreCommitment(
                address(this),
                taskID,
                blockPublisher.taskRound(taskID),
                blockPublisher.taskSessionID(taskID),
                msg.sender,
                payloadHash,
                score,
                nonce
            );
            require(scoreCommit == expected, "scoreCommit arg mismatch");
        } else {
            expected = keccak256(abi.encodePacked(score, nonce, taskID, msg.sender));
            if (scoreCommit != bytes32(0)) {
                require(scoreCommit == expected, "scoreCommit arg mismatch");
            }
        }

        address[] memory participants = blockPublisher.getParticipants(taskID);
        bytes32[] memory commits = blockPublisher.getScoreCommits(taskID);
        require(participants.length > 0, "No participants");
        require(participants.length == commits.length, "Block commits mismatch");

        uint256 idx = _participantIndex(participants, msg.sender);
        require(expected == commits[idx], "Invalid score reveal");

        minerReveals[taskID][msg.sender] = Reveal(score, true);
        totalScore[taskID] += score;

        emit ScoreRevealed(taskID, msg.sender, score);
    }

    /// @notice Computes the typed, chain/contract/task/session/miner/update-bound v2 commitment.
    function computeScoreCommitment(
        address verifyingContract,
        string memory taskID,
        uint256 round,
        bytes16 sessionID,
        address miner,
        bytes32 payloadHash,
        uint256 score,
        bytes32 nonce
    ) public view returns (bytes32) {
        return keccak256(abi.encode(
            SCORE_UPDATE_COMMITMENT_DOMAIN,
            uint256(2),
            block.chainid,
            verifyingContract,
            taskID,
            round,
            sessionID,
            miner,
            payloadHash,
            score,
            nonce
        ));
    }

    /// @notice Freezes the median and capped scores after the reveal and dispute windows.
    /// If there is no positive capped denominator, distribute() refunds the full escrow to the publisher.
    function finalizeRewardScores(string calldata taskID) external {
        _requireSettlementWindowClosed(taskID);
        require(blockPublisher.taskCommitmentVersion(taskID) == 2, "Not an incentive v2 task");
        IncentiveSettlement storage settlement = incentiveSettlements[taskID];
        require(!settlement.finalized, "Incentive scores already finalized");

        address[] memory participants = blockPublisher.getParticipants(taskID);
        require(participants.length > 0 && participants.length <= MAX_INCENTIVE_PARTICIPANTS, "Invalid incentive participant count");
        uint256[] memory scores = new uint256[](participants.length);
        uint256 count;
        for (uint256 i = 0; i < participants.length; ) {
            Reveal memory reveal = minerReveals[taskID][participants[i]];
            if (reveal.revealed) {
                require(reveal.score <= MAX_INCENTIVE_SCORE, "Stored score exceeds incentive limit");
                scores[count] = reveal.score;
                count++;
            }
            unchecked { ++i; }
        }

        _sort(scores, count);
        uint256 medianCap = count == 0 ? 0 : _median(scores, count);
        uint256 effectiveTotal;
        for (uint256 i = 0; i < participants.length; ) {
            Reveal memory reveal = minerReveals[taskID][participants[i]];
            uint256 effective = reveal.revealed && reveal.score < medianCap ? reveal.score : (reveal.revealed ? medianCap : 0);
            effectiveRewardScore[taskID][participants[i]] = effective;
            effectiveTotal += effective;
            unchecked { ++i; }
        }

        uint256 pool = escrow.escrowBalance(taskID);
        require(pool > 0, "No reward");
        uint256 aggregatorReward = (pool * AGGREGATOR_SHARE_BPS) / 10_000;
        settlement.finalized = true;
        settlement.medianCap = medianCap;
        settlement.effectiveTotal = effectiveTotal;
        settlement.rewardPool = pool;
        settlement.aggregatorReward = aggregatorReward;
        settlement.minerPool = pool - aggregatorReward;
        settlement.revealCount = count;
        emit IncentiveScoresFinalized(taskID, medianCap, effectiveTotal, count);
    }

    // =============================================================
    // M7c: Proportional reward distribution
    // =============================================================
    function distribute(string calldata taskID) external nonReentrant {
        _distribute(taskID);
    }

    // Backward-compatible overload used by existing frontend calls.
    function distribute(
        string calldata taskID,
        address[] calldata /*miners*/
    ) external nonReentrant {
        _distribute(taskID);
    }

    function _distribute(string calldata taskID) internal {
        (
            bytes32 modelHash,
            ,
            address aggregator,
            ,
            uint256 revealDeadline,
            bool blockDistributed
        ) = blockPublisher.getBlockMeta(taskID);

        require(modelHash != bytes32(0), "No published block");
        require(!blockDistributed, "Block already distributed");
        require(!rewardsDistributed[taskID], "Rewards already distributed");
        require(accuracyRevealed[taskID], "Accuracy not revealed");
        require(
            block.timestamp > revealDeadline + DISPUTE_GRACE,
            "Dispute grace not elapsed"
        );
        require(
            block.timestamp >= minersRevealDeadline[taskID],
            "Score reveal window not closed"
        );

        if (blockPublisher.taskCommitmentVersion(taskID) == 2) {
            _distributeIncentiveV2(taskID, aggregator);
            return;
        }

        uint256 rewardPool = escrow.escrowBalance(taskID);
        require(rewardPool > 0, "No reward");

        address[] memory participants = blockPublisher.getParticipants(taskID);
        require(participants.length > 0, "No participants");

        uint256 revealedTotal = 0;
        for (uint256 i = 0; i < participants.length; ) {
            Reveal memory r = minerReveals[taskID][participants[i]];
            if (r.revealed && r.score > 0) {
                revealedTotal += r.score;
            }
            unchecked {
                ++i;
            }
        }

        uint256 aggregatorReward = (rewardPool * AGGREGATOR_SHARE_BPS) / 10_000;
        uint256 remaining = rewardPool - aggregatorReward;
        uint256 paidToParticipants = revealedTotal == 0
            ? _distributeFallbackEqual(taskID, participants, remaining)
            : _distributeProportional(taskID, participants, remaining, revealedTotal);

        // Carry rounding residue + configured aggregator cut to aggregator.
        uint256 participantResidue = remaining - paidToParticipants;
        uint256 finalAggregatorReward = aggregatorReward + participantResidue;
        if (finalAggregatorReward > 0) {
            require(aggregator != address(0), "Invalid aggregator");
            escrow.releaseReward(taskID, aggregator, finalAggregatorReward);
        }

        rewardsDistributed[taskID] = true;
        blockPublisher.markDistributed(taskID);

        emit RewardsDistributed(taskID, rewardPool, finalAggregatorReward);
        emit RewardsPaid(taskID);
    }

    function _distributeIncentiveV2(string calldata taskID, address aggregator) internal {
        IncentiveSettlement storage settlement = incentiveSettlements[taskID];
        require(settlement.finalized, "Incentive scores not finalized");
        require(escrow.escrowBalance(taskID) == settlement.rewardPool, "Escrow pool changed after finalization");
        address[] memory participants = blockPublisher.getParticipants(taskID);
        uint256 paidToParticipants;

        if (settlement.effectiveTotal == 0) {
            address publisher = escrow.taskPublisher(taskID);
            require(publisher != address(0), "Unknown publisher");
            escrow.releaseReward(taskID, publisher, settlement.rewardPool);
        } else {
            for (uint256 i = 0; i < participants.length; ) {
                uint256 effective = effectiveRewardScore[taskID][participants[i]];
                if (effective > 0) {
                    uint256 share = Math.mulDiv(settlement.minerPool, effective, settlement.effectiveTotal);
                    if (share > 0) {
                        escrow.releaseReward(taskID, participants[i], share);
                        paidToParticipants += share;
                    }
                }
                unchecked { ++i; }
            }
            uint256 finalAggregatorReward = settlement.aggregatorReward + settlement.minerPool - paidToParticipants;
            if (finalAggregatorReward > 0) {
                require(aggregator != address(0), "Invalid aggregator");
                escrow.releaseReward(taskID, aggregator, finalAggregatorReward);
            }
        }

        rewardsDistributed[taskID] = true;
        blockPublisher.markDistributed(taskID);
        uint256 aggregatorPaid = settlement.effectiveTotal == 0 ? 0 : settlement.aggregatorReward + settlement.minerPool - paidToParticipants;
        emit RewardsDistributed(taskID, settlement.rewardPool, aggregatorPaid);
        emit RewardsPaid(taskID);
    }

    function _requireSettlementWindowClosed(string calldata taskID) internal view {
        (bytes32 modelHash, , , , uint256 revealDeadline, bool distributed) = blockPublisher.getBlockMeta(taskID);
        require(modelHash != bytes32(0), "No published block");
        require(!distributed && !rewardsDistributed[taskID], "Block already distributed");
        require(accuracyRevealed[taskID], "Accuracy not revealed");
        require(block.timestamp > revealDeadline + DISPUTE_GRACE, "Dispute grace not elapsed");
        require(block.timestamp >= minersRevealDeadline[taskID], "Score reveal window not closed");
    }

    function _sort(uint256[] memory values, uint256 length) private pure {
        for (uint256 i = 1; i < length; ) {
            uint256 value = values[i];
            uint256 j = i;
            while (j > 0 && values[j - 1] > value) {
                values[j] = values[j - 1];
                unchecked { --j; }
            }
            values[j] = value;
            unchecked { ++i; }
        }
    }

    function _median(uint256[] memory sorted, uint256 length) private pure returns (uint256) {
        uint256 middle = length / 2;
        if (length % 2 == 1) return sorted[middle];
        uint256 lower = sorted[middle - 1];
        uint256 upper = sorted[middle];
        return lower / 2 + upper / 2 + ((lower % 2 + upper % 2) / 2);
    }

    function _distributeFallbackEqual(
        string calldata taskID,
        address[] memory participants,
        uint256 remaining
    ) internal returns (uint256 paidToParticipants) {
        // Fallback distribution (Algorithm 7): equal split among participants.
        uint256 equalShare = remaining / participants.length;
        if (equalShare == 0) {
            return 0;
        }

        for (uint256 i = 0; i < participants.length; ) {
            escrow.releaseReward(taskID, participants[i], equalShare);
            paidToParticipants += equalShare;
            unchecked {
                ++i;
            }
        }
    }

    function _distributeProportional(
        string calldata taskID,
        address[] memory participants,
        uint256 remaining,
        uint256 revealedTotal
    ) internal returns (uint256 paidToParticipants) {
        for (uint256 i = 0; i < participants.length; ) {
            Reveal memory r = minerReveals[taskID][participants[i]];
            if (r.revealed && r.score > 0) {
                uint256 share = (remaining * r.score) / revealedTotal;
                if (share > 0) {
                    escrow.releaseReward(taskID, participants[i], share);
                    paidToParticipants += share;
                }
            }
            unchecked {
                ++i;
            }
        }
    }

    function _participantIndex(address[] memory participants, address miner)
        internal
        pure
        returns (uint256)
    {
        for (uint256 i = 0; i < participants.length; ) {
            if (participants[i] == miner) {
                return i;
            }
            unchecked {
                ++i;
            }
        }
        revert("Miner not in participants");
    }
}
