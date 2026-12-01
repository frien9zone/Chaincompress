// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {FileRegistry} from "../../contracts/FileRegistry.sol";
import {StorageDeal} from "../../contracts/StorageDeal.sol";
import {ChainCompressFixture} from "../helpers/ChainCompressFixture.sol";
import {ChainCompressHandler} from "./ChainCompressHandler.sol";

contract ChainCompressInvariantTest is ChainCompressFixture {
    ChainCompressHandler private handler;
    address[3] private actors;
    address[3] private oracleCandidates;
    uint256 private seededActions;
    uint256 private seededDeals;

    function setUp() public override {
        super.setUp();
        actors = [owner, provider, outsider];
        oracleCandidates = [oracle, makeAddr("second oracle"), makeAddr("third oracle")];
        handler =
            new ChainCompressHandler(registry, storageDeal, admin, actors, oracleCandidates, _fileInput(REQUEST_ID));

        // Every run begins with independent owners and both terminal states.
        handler.register(0, 2_000, 9_000, 18);
        handler.register(1, 5_000, 7_100, 932);
        handler.createDeal(0, 2, 123, 20, 20);
        handler.createDeal(1, 0, 500, 20, 35);
        handler.acceptDeal(0);
        handler.advanceTime(21);
        handler.closeDeal(0);
        handler.closeDeal(1);
        handler.withdraw(2);
        handler.createDeal(0, 1, 17, 1_200, 30);
        seededActions = handler.successfulActions();
        seededDeals = handler.dealCount();

        bytes4[] memory selectors = new bytes4[](9);
        selectors[0] = handler.register.selector;
        selectors[1] = handler.retryFile.selector;
        selectors[2] = handler.rotateOracle.selector;
        selectors[3] = handler.createDeal.selector;
        selectors[4] = handler.acceptDeal.selector;
        selectors[5] = handler.advanceTime.selector;
        selectors[6] = handler.closeDeal.selector;
        selectors[7] = handler.retryTerminal.selector;
        selectors[8] = handler.withdraw.selector;
        targetContract(address(handler));
        targetSelector(FuzzSelector({addr: address(handler), selectors: selectors}));
    }

    function invariant_SolventWithExactAccountCredits() public view {
        uint256 outstanding = handler.openLiability();
        for (uint256 i = 0; i < actors.length; i++) {
            uint256 onChainCredit = storageDeal.credits(actors[i]);
            assertEq(onChainCredit, handler.expectedCredit(actors[i]));
            outstanding += onChainCredit;
        }
        assertGe(address(storageDeal).balance, outstanding);
        assertEq(handler.totalDeposited(), outstanding + handler.totalWithdrawn());
    }

    function invariant_DealStatesAndTerminalOutcomesMatchLedger() public view {
        uint256 settled;
        uint256 refunded;
        uint256 deals = handler.dealCount();
        for (uint256 i = 0; i < deals; i++) {
            ChainCompressHandler.TrackedDeal memory expected = handler.dealAt(i);
            StorageDeal.Deal memory actual = storageDeal.getDeal(expected.id);
            assertEq(actual.fileId, expected.fileId);
            assertEq(actual.owner, expected.owner);
            assertEq(actual.provider, expected.provider);
            assertEq(actual.amount, expected.amount);
            assertEq(actual.term, expected.term);
            assertEq(actual.acceptBy, expected.deadline);
            assertEq(actual.endsAt, expected.endsAt);
            assertEq(uint256(actual.status), uint256(expected.status));
            if (actual.status == StorageDeal.Status.Settled) settled++;
            if (actual.status == StorageDeal.Status.Refunded) refunded++;
        }
        assertEq(settled, handler.settledDeals());
        assertEq(refunded, handler.refundedDeals());
    }

    function invariant_RegisteredFilesMeetMeasuredThreshold() public view {
        uint256 files = handler.fileCount();
        for (uint256 i = 0; i < files; i++) {
            FileRegistry.FileRecord memory record = registry.getFile(handler.fileAt(i).id);
            assertLe(record.actualSsim, 10_000);
            assertGe(record.actualSsim, record.minSsim);
        }
    }

    function invariant_MetadataRemainsEqualToOriginalSubmission() public view {
        uint256 files = handler.fileCount();
        for (uint256 i = 0; i < files; i++) {
            ChainCompressHandler.TrackedFile memory expected = handler.fileAt(i);
            assertEq(keccak256(abi.encode(registry.getFile(expected.id))), expected.snapshot);
        }
    }

    function invariant_OnlyTheCurrentOracleHasTheRole() public view {
        address expected = handler.expectedOracle();
        assertEq(registry.oracle(), expected);
        bytes32 role = registry.ORACLE_ROLE();
        for (uint256 i = 0; i < oracleCandidates.length; i++) {
            assertEq(registry.hasRole(role, oracleCandidates[i]), oracleCandidates[i] == expected);
        }
    }

    function afterInvariant() public view {
        // Timestamp changes and role rotations alone cannot satisfy this check.
        assertGt(handler.dealCount() + handler.fileCount(), seededDeals + 2, "no escrow or file progress after setup");
        assertGt(handler.successfulActions(), seededActions);
    }

    function testHandlerMutatesStateAndRejectsDuplicateOperations() public {
        handler.register(2, 8_000, 9_000, 123);
        handler.retryFile(2);
        handler.createDeal(2, 1, 19, 20, 20);
        handler.acceptDeal(seededDeals);
        handler.advanceTime(21);
        handler.closeDeal(seededDeals);
        handler.retryTerminal(seededDeals, 1);
        handler.withdraw(1);
        assertEq(handler.fileCount(), 3);
        assertEq(handler.dealCount(), seededDeals + 1);
        assertEq(handler.settledDeals(), 2);
        assertEq(handler.refundedDeals(), 1);
        assertEq(handler.rejectedActions(), 2);
        assertGt(handler.totalWithdrawn(), 18 * 123);
        invariant_SolventWithExactAccountCredits();
        afterInvariant();
    }
}
