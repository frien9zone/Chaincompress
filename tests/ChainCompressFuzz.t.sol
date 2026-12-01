// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {FileRegistry} from "../contracts/FileRegistry.sol";
import {StorageDeal} from "../contracts/StorageDeal.sol";
import {ChainCompressFixture} from "./helpers/ChainCompressFixture.sol";

contract ChainCompressFuzzTest is ChainCompressFixture {
    function testFuzz_ExactPriceAcrossFullSizeAndRateWidths(uint64 sizeSeed, uint128 rateSeed) public {
        uint64 size = uint64(bound(sizeSeed, 1, type(uint64).max));
        uint128 rate = uint128(bound(rateSeed, 1, type(uint128).max));
        _registerWithSize(size);
        uint256 expected = uint256(size) * uint256(rate);
        vm.deal(owner, expected + 1);

        vm.expectRevert(StorageDeal.IncorrectPayment.selector);
        vm.prank(owner);
        storageDeal.createDeal{value: expected - 1}(REQUEST_ID, provider, rate, TERM, ACCEPT_BY);
        vm.expectRevert(StorageDeal.IncorrectPayment.selector);
        vm.prank(owner);
        storageDeal.createDeal{value: expected + 1}(REQUEST_ID, provider, rate, TERM, ACCEPT_BY);
        assertEq(address(storageDeal).balance, 0);

        vm.prank(owner);
        uint256 id = storageDeal.createDeal{value: expected}(REQUEST_ID, provider, rate, TERM, ACCEPT_BY);
        StorageDeal.Deal memory deal = storageDeal.getDeal(id);
        assertEq(deal.amount, expected);
        assertEq(deal.rate, rate);
        assertEq(address(storageDeal).balance, expected);
        assertEq(owner.balance, 1);
    }

    function testFuzz_AcceptsMeasuredSsimAtOrAboveThreshold(uint16 minSeed, uint16 actualSeed, uint16 predictionSeed)
        public
    {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.minSsim = uint16(bound(minSeed, 0, 10_000));
        input.actualSsim = uint16(bound(actualSeed, input.minSsim, 10_000));
        input.predictedSsim = uint16(bound(predictionSeed, 0, 10_000));

        vm.prank(oracle);
        registry.registerFile(input);
        FileRegistry.FileRecord memory saved = registry.getFile(REQUEST_ID);
        assertEq(saved.minSsim, input.minSsim);
        assertEq(saved.actualSsim, input.actualSsim);
        assertEq(saved.predictedSsim, input.predictedSsim);
        assertGe(saved.actualSsim, saved.minSsim);
    }

    function testFuzz_RejectsMeasuredSsimBelowThresholdEvenWithHigherPrediction(uint16 minSeed, uint16 actualSeed)
        public
    {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.minSsim = uint16(bound(minSeed, 1, 10_000));
        input.actualSsim = uint16(bound(actualSeed, 0, input.minSsim - 1));
        input.predictedSsim = 10_000;

        vm.expectRevert(FileRegistry.QualityBelowThreshold.selector);
        vm.prank(oracle);
        registry.registerFile(input);
        vm.expectRevert(FileRegistry.UnknownFile.selector);
        registry.getFile(REQUEST_ID);
    }

    function testFuzz_AcceptanceAndSettlementRespectTimeBounds(uint64 termSeed, uint64 deadlineSeed, uint64 acceptSeed)
        public
    {
        _registerFile();
        uint64 nowAt = uint64(vm.getBlockTimestamp());
        uint64 term = uint64(bound(termSeed, 1, type(uint64).max - nowAt - 1));
        uint64 deadline = uint64(bound(deadlineSeed, nowAt + 1, type(uint64).max - term));
        uint64 acceptedAt = uint64(bound(acceptSeed, nowAt, deadline));
        uint64 expectedEnd = acceptedAt + term;

        vm.prank(owner);
        uint256 id = storageDeal.createDeal{value: PAYMENT}(REQUEST_ID, provider, RATE, term, deadline);
        vm.warp(acceptedAt);
        vm.prank(provider);
        storageDeal.acceptDeal(id);
        assertEq(storageDeal.getDeal(id).endsAt, expectedEnd);

        vm.warp(expectedEnd - 1);
        vm.expectRevert(StorageDeal.TooEarly.selector);
        storageDeal.settleDeal(id);
        vm.warp(expectedEnd);
        storageDeal.settleDeal(id);
        assertEq(storageDeal.credits(provider), PAYMENT);
    }

    function testFuzz_CreditEqualsEscrowAndCannotBeWithdrawnTwice(uint64 sizeSeed, uint128 rateSeed, bool accept)
        public
    {
        uint64 size = uint64(bound(sizeSeed, 1, type(uint64).max));
        uint128 rate = uint128(bound(rateSeed, 1, type(uint128).max));
        _registerWithSize(size);
        uint256 value = uint256(size) * uint256(rate);
        vm.deal(owner, value);
        vm.prank(owner);
        uint256 id = storageDeal.createDeal{value: value}(REQUEST_ID, provider, rate, TERM, ACCEPT_BY);

        if (accept) {
            vm.prank(provider);
            storageDeal.acceptDeal(id);
            vm.warp(storageDeal.getDeal(id).endsAt);
            storageDeal.settleDeal(id);
            vm.expectRevert(StorageDeal.InvalidState.selector);
            storageDeal.settleDeal(id);
        } else {
            vm.warp(ACCEPT_BY + 1);
            storageDeal.refundExpired(id);
            vm.expectRevert(StorageDeal.InvalidState.selector);
            storageDeal.refundExpired(id);
        }

        address beneficiary = accept ? provider : owner;
        assertEq(storageDeal.credits(beneficiary), value);
        assertEq(storageDeal.credits(accept ? owner : provider), 0);
        uint256 before = beneficiary.balance;
        vm.prank(beneficiary);
        storageDeal.withdraw();
        assertEq(beneficiary.balance, before + value);
        assertEq(storageDeal.credits(beneficiary), 0);
        assertEq(address(storageDeal).balance, 0);

        vm.expectRevert(StorageDeal.NoCredit.selector);
        vm.prank(beneficiary);
        storageDeal.withdraw();
    }

    function _registerWithSize(uint64 size) private {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.sizeBytes = size;
        vm.prank(oracle);
        registry.registerFile(input);
    }
}
