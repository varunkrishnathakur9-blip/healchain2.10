// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "@openzeppelin/contracts/access/Ownable.sol";

interface IPublicationNotifier {
    function markTaskPublished(string calldata taskID) external returns (bool);
}

contract BlockPublisher is Ownable {

    // 🔹 Correct OZ v5 Ownable constructor
    constructor(address initialOwner) Ownable(initialOwner) {}

    uint256 public constant PUBLISHER_REVEAL_WINDOW = 1 days;
    uint256 public constant MAX_INCENTIVE_PARTICIPANTS = 64;
    bytes32 public constant ACCEPTED_SET_DOMAIN = keccak256("HealChain/NIFE/accepted-update-set/v2");
    address public rewardDistributor;
    mapping(address => bool) public authorizedPublishers;

    modifier onlyRewardDistributor() {
        require(msg.sender == rewardDistributor, "Only reward distributor");
        _;
    }

    // 🔹 Struct must be OUTSIDE of constructor
    struct BlockRecord {
        string taskID;
        bytes32 modelHash;           
        uint256 accuracy;
        address aggregator;
        address[] participants;
        bytes32[] scoreCommits;      
        uint256 timestamp;
        uint256 revealDeadline;
        bool distributed;
    }

    mapping(string => BlockRecord) public publishedBlocks;
    mapping(string => uint8) public taskCommitmentVersion;
    mapping(string => uint256) public taskRound;
    mapping(string => bytes16) public taskSessionID;
    mapping(string => bytes32) public taskFinalManifestHash;
    mapping(string => bytes32) public taskAcceptedSetHash;
    mapping(string => mapping(address => bytes32)) public acceptedPayloadHash;

    event BlockPublished(
        string indexed taskID,
        bytes32 modelHash,
        uint256 accuracy,
        address aggregator,
        uint256 revealDeadline
    );
    event RewardDistributorUpdated(address indexed rewardDistributor);
    event BlockDistributionMarked(string indexed taskID);
    event PublisherAuthorized(address indexed publisher);
    event PublisherRevoked(address indexed publisher);

    modifier onlyAuthorizedPublisher() {
        require(authorizedPublishers[msg.sender], "Only authorized publisher");
        _;
    }

    function setRewardDistributor(address distributor) external onlyOwner {
        require(distributor != address(0), "Invalid distributor");
        rewardDistributor = distributor;
        emit RewardDistributorUpdated(distributor);
    }

    function authorizePublisher(address publisher) external onlyOwner {
        require(publisher != address(0), "Invalid publisher");
        authorizedPublishers[publisher] = true;
        emit PublisherAuthorized(publisher);
    }

    function revokePublisher(address publisher) external onlyOwner {
        require(publisher != address(0), "Invalid publisher");
        authorizedPublishers[publisher] = false;
        emit PublisherRevoked(publisher);
    }

    // M6: Publish aggregated model block
    function publishBlock(
        string calldata taskID,
        bytes32 modelHash,
        uint256 accuracy,
        address aggregator,
        address[] calldata participants,
        bytes32[] calldata scoreCommits
    ) external onlyAuthorizedPublisher {
        _publishBlock(taskID, modelHash, accuracy, aggregator, participants, scoreCommits, 1);
    }

    // Backward-compatible overload. Prefer the explicit-aggregator variant above.
    function publishBlock(
        string calldata taskID,
        bytes32 modelHash,
        uint256 accuracy,
        address[] calldata participants,
        bytes32[] calldata scoreCommits
    ) external onlyAuthorizedPublisher {
        _publishBlock(taskID, modelHash, accuracy, msg.sender, participants, scoreCommits, 1);
    }

    /// @notice Publishes a publisher-approved NIFE v2 accepted set and binds
    /// each score commitment to its exact encrypted payload digest.
    function publishBlockV2(
        string calldata taskID,
        bytes32 modelHash,
        uint256 accuracy,
        address aggregator,
        address[] calldata participants,
        bytes32[] calldata scoreCommits,
        bytes32[] calldata payloadHashes,
        uint256 round,
        bytes16 sessionID,
        bytes32 finalManifestHash
    ) external onlyAuthorizedPublisher {
        require(participants.length > 0 && participants.length <= MAX_INCENTIVE_PARTICIPANTS, "Invalid incentive participant count");
        require(payloadHashes.length == participants.length, "Participants/payloadHashes length mismatch");
        require(scoreCommits.length == participants.length, "Participants/scoreCommits length mismatch");
        require(round > 0 && sessionID != bytes16(0), "Invalid incentive session");
        require(finalManifestHash != bytes32(0), "Invalid final manifest hash");

        for (uint256 i = 0; i < participants.length; ) {
            require(participants[i] != address(0), "Invalid participant");
            require(scoreCommits[i] != bytes32(0), "Invalid score commitment");
            require(payloadHashes[i] != bytes32(0), "Invalid payload hash");
            for (uint256 j = 0; j < i; ) {
                require(participants[j] != participants[i], "Duplicate participant");
                unchecked { ++j; }
            }
            acceptedPayloadHash[taskID][participants[i]] = payloadHashes[i];
            unchecked { ++i; }
        }

        taskRound[taskID] = round;
        taskSessionID[taskID] = sessionID;
        taskFinalManifestHash[taskID] = finalManifestHash;
        taskAcceptedSetHash[taskID] = keccak256(abi.encode(
            ACCEPTED_SET_DOMAIN, taskID, round, sessionID, finalManifestHash,
            participants, payloadHashes, scoreCommits
        ));
        _publishBlock(taskID, modelHash, accuracy, aggregator, participants, scoreCommits, 2);
    }

    function _publishBlock(
        string calldata taskID,
        bytes32 modelHash,
        uint256 accuracy,
        address aggregator,
        address[] calldata participants,
        bytes32[] calldata scoreCommits,
        uint8 commitmentVersion
    ) internal {

        require(publishedBlocks[taskID].timestamp == 0, "Block exists");
        require(modelHash != bytes32(0), "Invalid model hash");
        require(aggregator != address(0), "Invalid aggregator");
        require(participants.length > 0, "No participants");
        require(
            scoreCommits.length == participants.length,
            "Participants/scoreCommits length mismatch"
        );
        require(rewardDistributor != address(0), "Reward distributor not configured");

        publishedBlocks[taskID] = BlockRecord({
            taskID: taskID,
            modelHash: modelHash,
            accuracy: accuracy,
            aggregator: aggregator,
            participants: participants,
            scoreCommits: scoreCommits,
            timestamp: block.timestamp,
            revealDeadline: block.timestamp + PUBLISHER_REVEAL_WINDOW,
            distributed: false
        });
        taskCommitmentVersion[taskID] = commitmentVersion;

        require(
            IPublicationNotifier(rewardDistributor).markTaskPublished(taskID),
            "Escrow publication not recorded"
        );

        emit BlockPublished(
            taskID,
            modelHash,
            accuracy,
            aggregator,
            block.timestamp + PUBLISHER_REVEAL_WINDOW
        );
    }

    function getScoreCommits(string calldata taskID)
        external
        view
        returns (bytes32[] memory)
    {
        return publishedBlocks[taskID].scoreCommits;
    }

    function getParticipants(string calldata taskID)
        external
        view
        returns (address[] memory)
    {
        return publishedBlocks[taskID].participants;
    }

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
        )
    {
        BlockRecord storage b = publishedBlocks[taskID];
        return (
            b.modelHash,
            b.accuracy,
            b.aggregator,
            b.timestamp,
            b.revealDeadline,
            b.distributed
        );
    }

    function markDistributed(string calldata taskID) external onlyRewardDistributor {
        BlockRecord storage b = publishedBlocks[taskID];
        require(b.timestamp != 0, "Block missing");
        require(!b.distributed, "Already distributed");
        b.distributed = true;
        emit BlockDistributionMarked(taskID);
    }
}
