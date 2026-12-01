// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {Test} from "forge-std/Test.sol";

import {FileRegistry} from "../../contracts/FileRegistry.sol";
import {StorageDeal} from "../../contracts/StorageDeal.sol";

contract ChainCompressHandler is Test {
    struct TrackedFile {
        bytes32 id;
        address owner;
        uint64 size;
        bytes32 snapshot;
    }

    struct TrackedDeal {
        uint256 id;
        bytes32 fileId;
        address owner;
        address provider;
        uint256 amount;
        uint64 term;
        uint64 deadline;
        uint64 endsAt;
        StorageDeal.Status status;
    }

    FileRegistry private immutable _registry;
    StorageDeal private immutable _storageDeal;
    address private immutable _admin;
    FileRegistry.FileInput private _template;
    address[3] private _actors;
    address[3] private _oracles;
    uint256 private _oracleIndex;
    TrackedFile[] private _files;
    TrackedDeal[] private _deals;

    mapping(address account => uint256 credit) public expectedCredit;
    uint256 public openLiability;
    uint256 public totalDeposited;
    uint256 public totalWithdrawn;
    uint256 public successfulActions;
    uint256 public rejectedActions;
    uint256 public settledDeals;
    uint256 public refundedDeals;

    constructor(
        FileRegistry registry_,
        StorageDeal storageDeal_,
        address admin_,
        address[3] memory actors_,
        address[3] memory oracles_,
        FileRegistry.FileInput memory template_
    ) {
        _registry = registry_;
        _storageDeal = storageDeal_;
        _admin = admin_;
        _actors = actors_;
        _oracles = oracles_;
        _template = template_;
        for (uint256 i = 0; i < _actors.length; i++) {
            vm.deal(_actors[i], 100 ether);
        }
    }

    function register(uint256 actorSeed, uint16 minimumSeed, uint16 actualSeed, uint64 sizeSeed) external {
        FileRegistry.FileInput memory input = _template;
        input.requestId = bytes32(_files.length + 1);
        input.owner = _actors[actorSeed % _actors.length];
        input.sizeBytes = uint64(_bound(sizeSeed, 1, 1_000_000));
        input.minSsim = uint16(_bound(minimumSeed, 0, 10_000));
        input.actualSsim = uint16(_bound(actualSeed, 0, 10_000));
        if (input.actualSsim < input.minSsim) {
            vm.expectRevert(FileRegistry.QualityBelowThreshold.selector);
            vm.prank(_oracles[_oracleIndex]);
            _registry.registerFile(input);
            rejectedActions++;
            return;
        }

        vm.prank(_oracles[_oracleIndex]);
        bytes32 id = _registry.registerFile(input);
        assertEq(id, input.requestId);
        _files.push(TrackedFile(id, input.owner, input.sizeBytes, keccak256(abi.encode(input))));
        successfulActions++;
    }

    function retryFile(uint256 fileSeed) external {
        TrackedFile storage file = _files[fileSeed % _files.length];
        FileRegistry.FileInput memory input = _template;
        input.requestId = file.id;
        input.owner = file.owner;
        input.compressedHash = bytes32("different fixture bytes");
        vm.expectRevert(FileRegistry.DuplicateRequest.selector);
        vm.prank(_oracles[_oracleIndex]);
        _registry.registerFile(input);
        rejectedActions++;
    }

    function rotateOracle(uint256 seed) external {
        _oracleIndex = (_oracleIndex + 1 + seed % (_oracles.length - 1)) % _oracles.length;
        vm.prank(_admin);
        _registry.replaceOracle(_oracles[_oracleIndex]);
        successfulActions++;
    }

    function createDeal(uint256 fileSeed, uint256 providerSeed, uint128 rateSeed, uint64 windowSeed, uint64 termSeed)
        external
    {
        TrackedFile storage file = _files[fileSeed % _files.length];
        address provider = _actors[providerSeed % _actors.length];
        uint128 rate = uint128(_bound(rateSeed, 1, 1e12));
        uint64 deadline = uint64(vm.getBlockTimestamp()) + uint64(_bound(windowSeed, 1, 86_400));
        uint64 term = uint64(_bound(termSeed, 1, 86_400));
        uint256 amount = uint256(file.size) * uint256(rate);
        vm.prank(file.owner);
        uint256 id = _storageDeal.createDeal{value: amount}(file.id, provider, rate, term, deadline);
        _deals.push(
            TrackedDeal(id, file.id, file.owner, provider, amount, term, deadline, 0, StorageDeal.Status.Created)
        );
        openLiability += amount;
        totalDeposited += amount;
        successfulActions++;
    }

    function acceptDeal(uint256 dealSeed) external {
        TrackedDeal storage deal = _deals[dealSeed % _deals.length];
        uint256 nowAt = vm.getBlockTimestamp();
        if (deal.status != StorageDeal.Status.Created || nowAt > deal.deadline) return;
        vm.prank(deal.provider);
        _storageDeal.acceptDeal(deal.id);
        deal.status = StorageDeal.Status.Active;
        deal.endsAt = uint64(nowAt) + deal.term;
        successfulActions++;
    }

    function advanceTime(uint64 secondsSeed) external {
        vm.warp(vm.getBlockTimestamp() + _bound(secondsSeed, 1, 86_400));
        successfulActions++;
    }

    function closeDeal(uint256 dealSeed) external {
        TrackedDeal storage deal = _deals[dealSeed % _deals.length];
        uint256 nowAt = vm.getBlockTimestamp();
        address beneficiary;
        if (deal.status == StorageDeal.Status.Active && nowAt >= deal.endsAt) {
            _storageDeal.settleDeal(deal.id);
            deal.status = StorageDeal.Status.Settled;
            beneficiary = deal.provider;
            settledDeals++;
        } else if (deal.status == StorageDeal.Status.Created && nowAt > deal.deadline) {
            _storageDeal.refundExpired(deal.id);
            deal.status = StorageDeal.Status.Refunded;
            beneficiary = deal.owner;
            refundedDeals++;
        } else {
            return;
        }
        openLiability -= deal.amount;
        expectedCredit[beneficiary] += deal.amount;
        successfulActions++;
    }

    function retryTerminal(uint256 dealSeed, uint256 actionSeed) external {
        TrackedDeal storage deal = _deals[dealSeed % _deals.length];
        if (deal.status != StorageDeal.Status.Settled && deal.status != StorageDeal.Status.Refunded) return;

        uint256 action = actionSeed % 3;
        vm.expectRevert(StorageDeal.InvalidState.selector);
        if (action == 0) {
            vm.prank(deal.provider);
            _storageDeal.acceptDeal(deal.id);
        } else if (action == 1) {
            _storageDeal.settleDeal(deal.id);
        } else {
            _storageDeal.refundExpired(deal.id);
        }
        rejectedActions++;
    }

    function withdraw(uint256 actorSeed) external {
        address account = _actors[actorSeed % _actors.length];
        uint256 amount = expectedCredit[account];
        if (amount == 0) {
            vm.expectRevert(StorageDeal.NoCredit.selector);
            vm.prank(account);
            _storageDeal.withdraw();
            rejectedActions++;
            return;
        }
        uint256 before = account.balance;
        vm.prank(account);
        _storageDeal.withdraw();
        assertEq(account.balance - before, amount);
        expectedCredit[account] = 0;
        totalWithdrawn += amount;
        successfulActions++;
    }

    function fileCount() external view returns (uint256) {
        return _files.length;
    }

    function fileAt(uint256 index) external view returns (TrackedFile memory) {
        return _files[index];
    }

    function dealCount() external view returns (uint256) {
        return _deals.length;
    }

    function dealAt(uint256 index) external view returns (TrackedDeal memory) {
        return _deals[index];
    }

    function expectedOracle() external view returns (address) {
        return _oracles[_oracleIndex];
    }
}
