// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";

import {FileRegistry} from "../contracts/FileRegistry.sol";
import {ModelAudit} from "../contracts/ModelAudit.sol";
import {StorageDeal} from "../contracts/StorageDeal.sol";
import {ChainCompressFixture} from "./helpers/ChainCompressFixture.sol";

contract ChainCompressIntegrationTest is ChainCompressFixture {
    function testPausedSystemStillAllowsHistoricalAuditSettlementRefundAndWithdrawal() public {
        bytes32 fileId = _registerFile();
        uint256 ownerBefore = owner.balance;
        uint256 providerBefore = provider.balance;
        uint256 activeId = _createDeal(provider);
        uint256 pendingId = _createDeal(provider);
        vm.prank(provider);
        storageDeal.acceptDeal(activeId);
        uint64 endsAt = storageDeal.getDeal(activeId).endsAt;

        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, outsider, bytes32(0))
        );
        vm.prank(outsider);
        storageDeal.pause();

        vm.startPrank(admin);
        modelAudit.setActive(MODEL_ID, false);
        registry.pause();
        vm.expectEmit(false, false, false, true, address(storageDeal));
        emit Pausable.Paused(admin);
        storageDeal.pause();
        vm.stopPrank();

        FileRegistry.FileInput memory newInput = _fileInput(bytes32("second file"));
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(oracle);
        registry.registerFile(newInput);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(owner);
        storageDeal.createDeal{value: PAYMENT}(fileId, provider, RATE, TERM, ACCEPT_BY);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(provider);
        storageDeal.acceptDeal(pendingId);
        assertEq(uint256(storageDeal.getDeal(pendingId).status), uint256(StorageDeal.Status.Created));

        bytes32 evidence = sha256("evidence for the historical version");
        vm.expectEmit(true, true, true, true, address(modelAudit));
        emit ModelAudit.QualityAudited(fileId, MODEL_ID, auditor, 9_650, evidence);
        vm.prank(auditor);
        registry.auditFile(fileId, 9_650, evidence);

        vm.warp(endsAt);
        vm.startPrank(outsider);
        storageDeal.settleDeal(activeId);
        storageDeal.refundExpired(pendingId);
        vm.stopPrank();
        assertEq(uint256(storageDeal.getDeal(activeId).status), uint256(StorageDeal.Status.Settled));
        assertEq(uint256(storageDeal.getDeal(pendingId).status), uint256(StorageDeal.Status.Refunded));
        assertEq(storageDeal.credits(provider), PAYMENT);
        assertEq(storageDeal.credits(owner), PAYMENT);

        vm.prank(provider);
        storageDeal.withdraw();
        vm.prank(owner);
        storageDeal.withdraw();
        assertEq(provider.balance, providerBefore + PAYMENT);
        assertEq(owner.balance, ownerBefore - PAYMENT);
        assertEq(address(storageDeal).balance, 0);
        assertEq(storageDeal.credits(provider), 0);
        assertEq(storageDeal.credits(owner), 0);
        assertEq(registry.getFile(fileId).modelId, MODEL_ID);

        vm.prank(admin);
        storageDeal.unpause();
        assertFalse(storageDeal.paused());
    }

    function testOwnerCanUseExistingFileAfterModelDeactivation() public {
        bytes32 id = _registerFile();
        vm.prank(admin);
        modelAudit.setActive(MODEL_ID, false);

        FileRegistry.FileInput memory fresh = _fileInput(bytes32("new-after-deactivation"));
        vm.expectRevert(FileRegistry.InactiveModel.selector);
        vm.prank(oracle);
        registry.registerFile(fresh);
        FileRegistry.FileRecord memory original = registry.getFile(id);
        assertEq(original.modelId, MODEL_ID);
        assertEq(original.owner, owner);
        assertGe(original.actualSsim, original.minSsim);

        uint256 dealId = _createDeal(provider);
        vm.prank(provider);
        storageDeal.acceptDeal(dealId);
        vm.warp(storageDeal.getDeal(dealId).endsAt);
        storageDeal.settleDeal(dealId);
        assertEq(storageDeal.credits(provider), PAYMENT);
        uint256 previousBalance = provider.balance;
        vm.prank(provider);
        storageDeal.withdraw();
        assertEq(provider.balance, previousBalance + PAYMENT);
        assertEq(address(storageDeal).balance, 0);
    }

    function testOracleRotationKeepsEarlierRecordAndDealUsable() public {
        bytes32 id = _registerFile();
        bytes32 oldSnapshot = keccak256(abi.encode(registry.getFile(id)));
        uint256 pendingDeal = _createDeal(provider);
        address successor = makeAddr("successor oracle");
        vm.prank(admin);
        registry.replaceOracle(successor);

        FileRegistry.FileInput memory next = _fileInput(bytes32("next-oracle"));
        next.owner = outsider;
        bytes32 oracleRole = registry.ORACLE_ROLE();
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, oracle, oracleRole)
        );
        vm.prank(oracle);
        registry.registerFile(next);
        vm.prank(successor);
        assertEq(registry.registerFile(next), next.requestId);
        assertEq(registry.getFile(next.requestId).owner, outsider);
        assertEq(keccak256(abi.encode(registry.getFile(id))), oldSnapshot);

        vm.prank(provider);
        storageDeal.acceptDeal(pendingDeal);
        assertEq(storageDeal.getDeal(pendingDeal).owner, owner);
        assertEq(uint256(storageDeal.getDeal(pendingDeal).status), uint256(StorageDeal.Status.Active));
    }

    function testIndependentOwnersAndProvidersKeepPaymentsIsolated() public {
        _registerFile();
        address secondProvider = makeAddr("second provider");
        vm.deal(outsider, 1 ether);
        bytes32 secondId = bytes32("file-for-second-owner");
        FileRegistry.FileInput memory second = _fileInput(secondId);
        second.owner = outsider;
        second.sizeBytes = 2 * SIZE_BYTES;
        vm.prank(oracle);
        registry.registerFile(second);

        vm.expectRevert(StorageDeal.NotFileOwner.selector);
        vm.prank(owner);
        storageDeal.createDeal(secondId, secondProvider, RATE, TERM, ACCEPT_BY);

        uint256 activeDeal = _createDeal(provider);
        vm.prank(outsider);
        uint256 pendingDeal =
            storageDeal.createDeal{value: 2 * PAYMENT}(secondId, secondProvider, RATE, TERM, ACCEPT_BY);
        vm.expectRevert(StorageDeal.ForbiddenProvider.selector);
        vm.prank(secondProvider);
        storageDeal.acceptDeal(activeDeal);
        vm.prank(provider);
        storageDeal.acceptDeal(activeDeal);
        vm.warp(storageDeal.getDeal(activeDeal).endsAt);
        storageDeal.settleDeal(activeDeal);
        storageDeal.refundExpired(pendingDeal);

        assertEq(storageDeal.credits(provider), PAYMENT);
        assertEq(storageDeal.credits(outsider), 2 * PAYMENT);
        assertEq(storageDeal.credits(owner), 0);
        assertEq(storageDeal.credits(secondProvider), 0);
        uint256 balanceBefore = outsider.balance;
        vm.prank(outsider);
        storageDeal.withdraw();
        assertEq(outsider.balance, balanceBefore + 2 * PAYMENT);
        assertEq(address(storageDeal).balance, PAYMENT);
    }

    function testAuditRequiresTheInterContractRoleAndCanResumeAfterRegrant() public {
        bytes32 id = _registerFile();
        bytes32 registryRole = modelAudit.REGISTRY_ROLE();
        bytes32 evidence = sha256("audit proof");
        vm.prank(admin);
        modelAudit.revokeRole(registryRole, address(registry));
        vm.expectRevert(
            abi.encodeWithSelector(
                IAccessControl.AccessControlUnauthorizedAccount.selector, address(registry), registryRole
            )
        );
        vm.prank(auditor);
        registry.auditFile(id, 9_700, evidence);
        assertEq(registry.getFile(id).actualSsim, 9_700);

        vm.prank(admin);
        modelAudit.grantRole(registryRole, address(registry));
        vm.expectEmit(true, true, true, true, address(modelAudit));
        emit ModelAudit.QualityAudited(id, MODEL_ID, auditor, 9_650, evidence);
        vm.prank(auditor);
        registry.auditFile(id, 9_650, evidence);
        assertEq(registry.getFile(id).actualSsim, 9_700);
    }
}
