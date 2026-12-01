// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

import {FileRegistry} from "./FileRegistry.sol";

/// @notice Escrows payment for storage and credits the provider or owner when the deal ends.
contract StorageDeal is AccessControl, Pausable, ReentrancyGuard {
    enum Status {
        Created,
        Active,
        Settled,
        Refunded
    }

    struct Deal {
        uint256 dealId;
        address owner;
        address provider;
        bytes32 fileId;
        uint128 rate;
        uint256 amount;
        uint64 term;
        uint64 acceptBy;
        uint64 endsAt;
        Status status;
    }

    // The mapping key supplies dealId. Group provider and rate with the fields read during transitions.
    struct StoredDeal {
        address owner;
        address provider;
        uint64 term;
        Status status;
        bytes32 fileId;
        uint128 rate;
        uint64 acceptBy;
        uint64 endsAt;
        uint256 amount;
    }

    /// @notice Registry that supplies the file owner and measured size.
    FileRegistry public immutable fileRegistry;
    /// @notice ETH owed to each beneficiary, in wei.
    mapping(address account => uint256 credit) public credits;

    uint256 private _lastDealId;
    mapping(uint256 dealId => StoredDeal) private _deals;

    event DealCreated(uint256 indexed dealId, bytes32 indexed fileId, address indexed provider, uint256 amount);
    event DealAccepted(uint256 indexed dealId, uint64 endsAt);
    event DealSettled(uint256 indexed dealId, uint256 amount);
    event DealRefunded(uint256 indexed dealId, uint256 amount);
    event Withdrawal(address indexed account, uint256 amount);

    error InvalidConfiguration();
    error NotFileOwner();
    error InvalidTerms();
    error IncorrectPayment();
    error UnknownDeal();
    error ForbiddenProvider();
    error InvalidState();
    error DeadlinePassed();
    error TooEarly();
    error NoCredit();
    error TransferFailed();

    /// @notice Links the file registry and assigns the administrator of the emergency pause.
    /// @param fileRegistry_ Previously deployed file registry.
    /// @param admin Nonzero administrator address.
    constructor(FileRegistry fileRegistry_, address admin) {
        if (address(fileRegistry_).code.length == 0 || admin == address(0)) revert InvalidConfiguration();
        fileRegistry = fileRegistry_;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Creates a storage offer and escrows the exact file-size-based payment.
    /// @param fileId Identifier of a file registered to the caller.
    /// @param provider Address authorized to accept the offer.
    /// @param rate Agreed storage price in wei per byte for the full storage term.
    /// @param term Storage duration in seconds starting at acceptance.
    /// @param acceptBy Latest timestamp at which the provider may accept the offer.
    /// @return dealId New deal identifier.
    function createDeal(bytes32 fileId, address provider, uint128 rate, uint64 term, uint64 acceptBy)
        external
        payable
        whenNotPaused
        returns (uint256 dealId)
    {
        FileRegistry.FileRecord memory file = fileRegistry.getFile(fileId);
        if (file.owner != msg.sender) revert NotFileOwner();
        if (
            provider == address(0) || rate == 0 || term == 0 || acceptBy <= block.timestamp
                || uint256(acceptBy) + uint256(term) > type(uint64).max
        ) revert InvalidTerms();

        uint256 amount = uint256(file.sizeBytes) * uint256(rate);
        if (msg.value != amount) revert IncorrectPayment();

        dealId = ++_lastDealId;
        _deals[dealId] = StoredDeal({
            owner: msg.sender,
            provider: provider,
            term: term,
            status: Status.Created,
            fileId: fileId,
            rate: rate,
            acceptBy: acceptBy,
            endsAt: 0,
            amount: amount
        });
        emit DealCreated(dealId, fileId, provider, amount);
    }

    /// @notice Activates a pending offer when called by the designated provider by the deadline.
    /// @param dealId Identifier of the created deal.
    function acceptDeal(uint256 dealId) external whenNotPaused {
        StoredDeal storage deal = _requireDeal(dealId);
        if (deal.status != Status.Created) revert InvalidState();
        if (msg.sender != deal.provider) revert ForbiddenProvider();
        if (block.timestamp > deal.acceptBy) revert DeadlinePassed();

        uint64 endsAt = uint64(block.timestamp + uint256(deal.term));
        deal.endsAt = endsAt;
        deal.status = Status.Active;
        emit DealAccepted(dealId, endsAt);
    }

    /// @notice Credits the provider when the storage term of an active deal has elapsed.
    /// @param dealId Identifier of the active deal.
    function settleDeal(uint256 dealId) external {
        StoredDeal storage deal = _requireDeal(dealId);
        if (deal.status != Status.Active) revert InvalidState();
        if (block.timestamp < deal.endsAt) revert TooEarly();

        deal.status = Status.Settled;
        credits[deal.provider] += deal.amount;
        emit DealSettled(dealId, deal.amount);
    }

    /// @notice Credits the owner after an unaccepted offer has expired.
    /// @param dealId Identifier of the pending deal.
    function refundExpired(uint256 dealId) external {
        StoredDeal storage deal = _requireDeal(dealId);
        if (deal.status != Status.Created) revert InvalidState();
        if (block.timestamp <= deal.acceptBy) revert TooEarly();

        deal.status = Status.Refunded;
        credits[deal.owner] += deal.amount;
        emit DealRefunded(dealId, deal.amount);
    }

    /// @notice Withdraws the caller's full credit. A failed transfer preserves the credit.
    function withdraw() external nonReentrant {
        uint256 amount = credits[msg.sender];
        if (amount == 0) revert NoCredit();

        credits[msg.sender] = 0;
        (bool success,) = payable(msg.sender).call{value: amount}("");
        if (!success) revert TransferFailed();
        emit Withdrawal(msg.sender, amount);
    }

    /// @notice Returns the terms and current state of a known storage deal.
    /// @param dealId Identifier of the deal.
    /// @return Deal with its terms, timestamps and status.
    function getDeal(uint256 dealId) external view returns (Deal memory) {
        StoredDeal storage deal = _requireDeal(dealId);
        return Deal({
            dealId: dealId,
            owner: deal.owner,
            provider: deal.provider,
            fileId: deal.fileId,
            rate: deal.rate,
            amount: deal.amount,
            term: deal.term,
            acceptBy: deal.acceptBy,
            endsAt: deal.endsAt,
            status: deal.status
        });
    }

    /// @notice Blocks creating and accepting deals while preserving settlement, refunds and withdrawals.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Resumes creating and accepting storage deals.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    function _requireDeal(uint256 dealId) private view returns (StoredDeal storage deal) {
        deal = _deals[dealId];
        if (deal.owner == address(0)) revert UnknownDeal();
    }
}
