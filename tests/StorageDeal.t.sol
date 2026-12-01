// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

import {FileRegistry} from "../contracts/FileRegistry.sol";
import {StorageDeal} from "../contracts/StorageDeal.sol";
import {ChainCompressFixture} from "./helpers/ChainCompressFixture.sol";

contract RejectingReceiver {
    error EtherRejected();

    receive() external payable {
        revert EtherRejected();
    }

    function withdrawFrom(StorageDeal deal) external {
        deal.withdraw();
    }
}

contract GuardCheckingReceiver {
    StorageDeal private immutable _storageDeal;
    bytes4 public nestedError;
    uint256 public callbacks;

    error UnexpectedNestedSuccess();

    constructor(StorageDeal storageDeal_) {
        _storageDeal = storageDeal_;
    }

    function withdraw() external {
        _storageDeal.withdraw();
    }

    receive() external payable {
        callbacks++;
        try _storageDeal.withdraw() {
            revert UnexpectedNestedSuccess();
        } catch (bytes memory reason) {
            nestedError = bytes4(reason);
        }
    }
}

contract StorageDealTest is ChainCompressFixture {
    function setUp() public override {
        super.setUp();
        _registerFile();
    }

    function testCreatesEscrowWithMeasuredSizeAndExactTerms() public {
        uint256 ownerBefore = owner.balance;
        vm.expectEmit(true, true, true, true, address(storageDeal));
        emit StorageDeal.DealCreated(1, REQUEST_ID, provider, PAYMENT);

        uint256 dealId = _createDeal(provider);
        StorageDeal.Deal memory deal = storageDeal.getDeal(dealId);
        assertEq(dealId, 1);
        assertEq(deal.dealId, dealId);
        assertEq(deal.fileId, REQUEST_ID);
        assertEq(deal.owner, owner);
        assertEq(deal.provider, provider);
        assertEq(deal.rate, RATE);
        assertEq(deal.term, TERM);
        assertEq(deal.acceptBy, ACCEPT_BY);
        assertEq(deal.endsAt, 0);
        assertEq(uint256(deal.status), uint256(StorageDeal.Status.Created));
        assertEq(deal.amount, PAYMENT);
        assertEq(owner.balance, ownerBefore - PAYMENT);
        assertEq(address(storageDeal).balance, PAYMENT);
        assertEq(storageDeal.credits(provider), 0);
        assertEq(storageDeal.credits(owner), 0);
    }

    function testRejectsUnderpaymentOverpaymentAndChecksWidePrice() public {
        vm.expectRevert(StorageDeal.IncorrectPayment.selector);
        vm.prank(owner);
        storageDeal.createDeal{value: PAYMENT - 1}(REQUEST_ID, provider, RATE, TERM, ACCEPT_BY);
        vm.expectRevert(StorageDeal.IncorrectPayment.selector);
        vm.prank(owner);
        storageDeal.createDeal{value: PAYMENT + 1}(REQUEST_ID, provider, RATE, TERM, ACCEPT_BY);
        vm.expectRevert(StorageDeal.IncorrectPayment.selector);
        vm.prank(owner);
        storageDeal.createDeal{value: PAYMENT}(REQUEST_ID, provider, type(uint128).max, TERM, ACCEPT_BY);
        assertEq(address(storageDeal).balance, 0);
    }

    function testOnlyRegisteredFileOwnerMayCreateDeal() public {
        vm.expectRevert(FileRegistry.UnknownFile.selector);
        vm.prank(owner);
        storageDeal.createDeal(bytes32("unknown"), provider, RATE, TERM, ACCEPT_BY);
        vm.expectRevert(StorageDeal.NotFileOwner.selector);
        vm.prank(outsider);
        storageDeal.createDeal(REQUEST_ID, provider, RATE, TERM, ACCEPT_BY);
        assertEq(address(storageDeal).balance, 0);
    }

    function testRejectsInvalidTermsIncludingTimeOverflow() public {
        _expectInvalidTerms(address(0), RATE, TERM, ACCEPT_BY);
        _expectInvalidTerms(provider, 0, TERM, ACCEPT_BY);
        _expectInvalidTerms(provider, RATE, 0, ACCEPT_BY);
        _expectInvalidTerms(provider, RATE, TERM, uint64(block.timestamp));
        _expectInvalidTerms(provider, RATE, TERM, type(uint64).max);
    }

    function testRejectsNonexistentDealsForEveryTransition() public {
        vm.expectRevert(StorageDeal.UnknownDeal.selector);
        storageDeal.getDeal(0);
        vm.expectRevert(StorageDeal.UnknownDeal.selector);
        vm.prank(provider);
        storageDeal.acceptDeal(1);
        vm.expectRevert(StorageDeal.UnknownDeal.selector);
        storageDeal.settleDeal(1);
        vm.expectRevert(StorageDeal.UnknownDeal.selector);
        storageDeal.refundExpired(1);
    }

    function testAcceptsOnlyDesignatedProviderAtDeadlineAndOnlyOnce() public {
        uint256 dealId = _createDeal(provider);
        vm.expectRevert(StorageDeal.ForbiddenProvider.selector);
        vm.prank(outsider);
        storageDeal.acceptDeal(dealId);

        vm.warp(ACCEPT_BY);
        vm.expectEmit(true, false, false, true, address(storageDeal));
        emit StorageDeal.DealAccepted(dealId, ACCEPT_BY + TERM);
        vm.prank(provider);
        storageDeal.acceptDeal(dealId);
        StorageDeal.Deal memory deal = storageDeal.getDeal(dealId);
        assertEq(deal.endsAt, ACCEPT_BY + TERM);
        assertEq(uint256(deal.status), uint256(StorageDeal.Status.Active));

        vm.expectRevert(StorageDeal.InvalidState.selector);
        vm.prank(provider);
        storageDeal.acceptDeal(dealId);
        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.refundExpired(dealId);
    }

    function testSettlesOnceAtEndAndPaysProviderViaCredit() public {
        uint256 dealId = _createDeal(provider);
        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.settleDeal(dealId);
        vm.warp(1_025);
        vm.prank(provider);
        storageDeal.acceptDeal(dealId);
        uint64 endsAt = storageDeal.getDeal(dealId).endsAt;
        assertEq(endsAt, 1_025 + TERM);

        vm.warp(endsAt - 1);
        vm.expectRevert(StorageDeal.TooEarly.selector);
        storageDeal.settleDeal(dealId);

        vm.warp(endsAt);
        uint256 providerBefore = provider.balance;
        vm.expectEmit(true, false, false, true, address(storageDeal));
        emit StorageDeal.DealSettled(dealId, PAYMENT);
        vm.prank(outsider);
        storageDeal.settleDeal(dealId);
        assertEq(uint256(storageDeal.getDeal(dealId).status), uint256(StorageDeal.Status.Settled));
        assertEq(storageDeal.credits(provider), PAYMENT);
        assertEq(provider.balance, providerBefore);

        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.settleDeal(dealId);
        assertEq(storageDeal.credits(provider), PAYMENT);
        vm.expectEmit(true, false, false, true, address(storageDeal));
        emit StorageDeal.Withdrawal(provider, PAYMENT);
        vm.prank(provider);
        storageDeal.withdraw();
        assertEq(storageDeal.credits(provider), 0);
        assertEq(provider.balance, providerBefore + PAYMENT);
        assertEq(address(storageDeal).balance, 0);

        vm.expectRevert(StorageDeal.NoCredit.selector);
        vm.prank(provider);
        storageDeal.withdraw();
    }

    function testRefundsOnlyExpiredUnacceptedDealToOwner() public {
        uint256 ownerBefore = owner.balance;
        uint256 dealId = _createDeal(provider);
        vm.warp(ACCEPT_BY);
        vm.expectRevert(StorageDeal.TooEarly.selector);
        storageDeal.refundExpired(dealId);

        vm.warp(ACCEPT_BY + 1);
        vm.expectRevert(StorageDeal.DeadlinePassed.selector);
        vm.prank(provider);
        storageDeal.acceptDeal(dealId);
        vm.expectEmit(true, false, false, true, address(storageDeal));
        emit StorageDeal.DealRefunded(dealId, PAYMENT);
        vm.prank(outsider);
        storageDeal.refundExpired(dealId);
        assertEq(uint256(storageDeal.getDeal(dealId).status), uint256(StorageDeal.Status.Refunded));
        assertEq(storageDeal.credits(owner), PAYMENT);
        assertEq(storageDeal.credits(provider), 0);
        assertEq(owner.balance, ownerBefore - PAYMENT);

        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.refundExpired(dealId);
        vm.prank(owner);
        storageDeal.withdraw();
        assertEq(owner.balance, ownerBefore);
        assertEq(storageDeal.credits(owner), 0);
    }

    function testWithdrawalRevertPreservesCreditAndEscrowBalance() public {
        RejectingReceiver receiver = new RejectingReceiver();
        uint256 dealId = _createDeal(address(receiver));
        vm.prank(address(receiver));
        storageDeal.acceptDeal(dealId);
        vm.warp(storageDeal.getDeal(dealId).endsAt);
        storageDeal.settleDeal(dealId);

        vm.expectRevert(StorageDeal.TransferFailed.selector);
        receiver.withdrawFrom(storageDeal);
        assertEq(storageDeal.credits(address(receiver)), PAYMENT);
        assertEq(address(storageDeal).balance, PAYMENT);
        assertEq(address(receiver).balance, 0);
    }

    function _expectInvalidTerms(address dealProvider, uint128 rate, uint64 term, uint64 acceptBy) private {
        vm.expectRevert(StorageDeal.InvalidTerms.selector);
        vm.prank(owner);
        storageDeal.createDeal(REQUEST_ID, dealProvider, rate, term, acceptBy);
    }
}

contract StorageDealExtendedTest is ChainCompressFixture {
    function setUp() public override {
        super.setUp();
        _registerFile();
    }

    function testRejectsInvalidDeploymentConfiguration() public {
        vm.expectRevert(StorageDeal.InvalidConfiguration.selector);
        new StorageDeal(FileRegistry(outsider), admin);
        vm.expectRevert(StorageDeal.InvalidConfiguration.selector);
        new StorageDeal(registry, address(0));
    }

    function testWithdrawalGuardRejectsNestedCallAndPaysCreditOnce() public {
        GuardCheckingReceiver receiver = new GuardCheckingReceiver(storageDeal);
        uint256 id = _createDeal(address(receiver));
        vm.prank(address(receiver));
        storageDeal.acceptDeal(id);
        vm.warp(storageDeal.getDeal(id).endsAt);
        storageDeal.settleDeal(id);

        vm.expectEmit(true, false, false, true, address(storageDeal));
        emit StorageDeal.Withdrawal(address(receiver), PAYMENT);
        receiver.withdraw();
        assertEq(receiver.nestedError(), ReentrancyGuard.ReentrancyGuardReentrantCall.selector);
        assertEq(receiver.callbacks(), 1);
        assertEq(address(receiver).balance, PAYMENT);
        assertEq(storageDeal.credits(address(receiver)), 0);
        assertEq(address(storageDeal).balance, 0);
        vm.expectRevert(StorageDeal.NoCredit.selector);
        receiver.withdraw();
    }

    function testPauseEventsAndUnpauseRestoresCreatingAndAccepting() public {
        uint256 pendingId = _createDeal(provider);
        vm.expectEmit(false, false, false, true, address(storageDeal));
        emit Pausable.Paused(admin);
        vm.prank(admin);
        storageDeal.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(admin);
        storageDeal.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(provider);
        storageDeal.acceptDeal(pendingId);
        assertEq(uint256(storageDeal.getDeal(pendingId).status), uint256(StorageDeal.Status.Created));

        vm.expectEmit(false, false, false, true, address(storageDeal));
        emit Pausable.Unpaused(admin);
        vm.prank(admin);
        storageDeal.unpause();
        vm.expectRevert(Pausable.ExpectedPause.selector);
        vm.prank(admin);
        storageDeal.unpause();

        uint256 newId = _createDeal(provider);
        assertGt(newId, pendingId);
        vm.prank(provider);
        storageDeal.acceptDeal(pendingId);
        assertEq(uint256(storageDeal.getDeal(pendingId).status), uint256(StorageDeal.Status.Active));
        assertEq(address(storageDeal).balance, 2 * PAYMENT);
    }

    function testTerminalDealsCannotBeAcceptedOrSwitchedToOtherTerminalState() public {
        uint256 activeId = _createDeal(provider);
        uint256 pendingId = _createDeal(provider);
        vm.prank(provider);
        storageDeal.acceptDeal(activeId);
        vm.warp(storageDeal.getDeal(activeId).endsAt);
        storageDeal.settleDeal(activeId);
        storageDeal.refundExpired(pendingId);

        vm.startPrank(provider);
        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.acceptDeal(activeId);
        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.acceptDeal(pendingId);
        vm.stopPrank();
        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.refundExpired(activeId);
        vm.expectRevert(StorageDeal.InvalidState.selector);
        storageDeal.settleDeal(pendingId);
        assertEq(uint256(storageDeal.getDeal(activeId).status), uint256(StorageDeal.Status.Settled));
        assertEq(uint256(storageDeal.getDeal(pendingId).status), uint256(StorageDeal.Status.Refunded));
        assertEq(storageDeal.credits(provider), PAYMENT);
        assertEq(storageDeal.credits(owner), PAYMENT);
        assertEq(address(storageDeal).balance, 2 * PAYMENT);
    }

    function testTwoExpiredOffersAccumulateOneOwnerCredit() public {
        uint256 firstId = _createDeal(provider);
        uint256 secondId = _createDeal(outsider);
        vm.warp(ACCEPT_BY + 1);
        storageDeal.refundExpired(firstId);
        storageDeal.refundExpired(secondId);

        assertEq(storageDeal.credits(owner), 2 * PAYMENT);
        assertEq(storageDeal.credits(provider), 0);
        assertEq(storageDeal.credits(outsider), 0);
        uint256 before = owner.balance;
        vm.prank(owner);
        storageDeal.withdraw();
        assertEq(owner.balance, before + 2 * PAYMENT);
        assertEq(address(storageDeal).balance, 0);
    }

    function testSettlementsAccumulateCreditAndLeavePendingEscrowLocked() public {
        uint256 firstId = _createDeal(provider);
        uint256 secondId = _createDeal(provider);
        uint256 pendingId = _createDeal(provider);
        vm.startPrank(provider);
        storageDeal.acceptDeal(firstId);
        storageDeal.acceptDeal(secondId);
        vm.stopPrank();
        vm.warp(storageDeal.getDeal(firstId).endsAt);
        storageDeal.settleDeal(firstId);
        storageDeal.settleDeal(secondId);

        assertEq(storageDeal.credits(provider), 2 * PAYMENT);
        uint256 before = provider.balance;
        vm.prank(provider);
        storageDeal.withdraw();
        assertEq(provider.balance, before + 2 * PAYMENT);
        assertEq(address(storageDeal).balance, PAYMENT);
        assertEq(uint256(storageDeal.getDeal(pendingId).status), uint256(StorageDeal.Status.Created));
    }

    function testAcceptsLargestRepresentableEndTimestamp() public {
        uint64 deadline = type(uint64).max - 1;
        vm.prank(owner);
        uint256 id = storageDeal.createDeal{value: PAYMENT}(REQUEST_ID, provider, RATE, 1, deadline);
        vm.warp(deadline);
        vm.prank(provider);
        storageDeal.acceptDeal(id);
        assertEq(storageDeal.getDeal(id).endsAt, type(uint64).max);
        vm.expectRevert(StorageDeal.TooEarly.selector);
        storageDeal.settleDeal(id);
        vm.warp(type(uint64).max);
        storageDeal.settleDeal(id);
        assertEq(storageDeal.credits(provider), PAYMENT);
    }

    function testUncreditedAccountCannotWithdrawAnotherAccountsCredit() public {
        uint256 id = _createDeal(provider);
        vm.prank(provider);
        storageDeal.acceptDeal(id);
        vm.warp(storageDeal.getDeal(id).endsAt);
        storageDeal.settleDeal(id);
        uint256 before = outsider.balance;

        vm.expectRevert(StorageDeal.NoCredit.selector);
        vm.prank(outsider);
        storageDeal.withdraw();
        assertEq(outsider.balance, before);
        assertEq(storageDeal.credits(provider), PAYMENT);
        assertEq(address(storageDeal).balance, PAYMENT);
    }
}
