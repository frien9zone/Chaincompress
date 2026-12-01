// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";

import {FileRegistry} from "../contracts/FileRegistry.sol";
import {ModelAudit} from "../contracts/ModelAudit.sol";
import {ChainCompressFixture} from "./helpers/ChainCompressFixture.sol";

contract FileRegistryTest is ChainCompressFixture {
    function testStoresFullRecordWhenMeasuredSsimEqualsThreshold() public {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.actualSsim = input.minSsim;

        vm.expectEmit(true, true, true, true, address(registry));
        emit FileRegistry.FileRegistered(REQUEST_ID, owner, MODEL_ID);
        vm.prank(oracle);
        assertEq(registry.registerFile(input), REQUEST_ID);

        FileRegistry.FileRecord memory record = registry.getFile(REQUEST_ID);
        assertEq(record.requestId, input.requestId);
        assertEq(record.owner, input.owner);
        assertEq(record.originalHash, input.originalHash);
        assertEq(record.compressedHash, input.compressedHash);
        assertEq(record.cid, input.cid);
        assertEq(record.sizeBytes, input.sizeBytes);
        assertEq(record.codec, input.codec);
        assertEq(record.quality, input.quality);
        assertEq(record.modelId, input.modelId);
        assertEq(record.minSsim, input.minSsim);
        assertEq(record.actualSsim, input.actualSsim);
        assertEq(record.predictedSsim, input.predictedSsim);
        assertLt(record.predictedSsim, record.minSsim);
        assertEq(record.predictedSizeBytes, input.predictedSizeBytes);
        assertEq(
            record.modelInputHash,
            sha256(
                hex"436861696e436f6d70726573732f6d6f64656c2d696e7075742f763100406000000000000040290000000000004017000000000000400000000000000040320000000000000155"
            )
        );
    }

    function testRejectsLowMeasuredSsimDespiteHighPrediction() public {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.actualSsim = input.minSsim - 1;
        input.predictedSsim = 10_000;

        vm.expectRevert(FileRegistry.QualityBelowThreshold.selector);
        vm.prank(oracle);
        registry.registerFile(input);
        vm.expectRevert(FileRegistry.UnknownFile.selector);
        registry.getFile(REQUEST_ID);
    }

    function testRejectsInactiveAndUnknownModelVersions() public {
        vm.prank(admin);
        modelAudit.setActive(MODEL_ID, false);
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);

        vm.expectRevert(FileRegistry.InactiveModel.selector);
        vm.prank(oracle);
        registry.registerFile(input);

        input.modelId = bytes32("missing");
        vm.expectRevert(FileRegistry.InactiveModel.selector);
        vm.prank(oracle);
        registry.registerFile(input);
    }

    function testRejectsDuplicateRequestAndKeepsOriginalRecord() public {
        _registerFile();
        FileRegistry.FileInput memory replacement = _fileInput(REQUEST_ID);
        replacement.owner = outsider;
        replacement.compressedHash = sha256("replacement");

        vm.expectRevert(FileRegistry.DuplicateRequest.selector);
        vm.prank(oracle);
        registry.registerFile(replacement);
        FileRegistry.FileRecord memory record = registry.getFile(REQUEST_ID);
        assertEq(record.owner, owner);
        assertEq(record.compressedHash, sha256("compressed fixture"));
    }

    function testEnforcesOracleAndAuditorRolesAndAuditableFields() public {
        bytes32 oracleRole = registry.ORACLE_ROLE();
        bytes32 auditorRole = registry.AUDITOR_ROLE();
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, outsider, oracleRole)
        );
        vm.prank(outsider);
        registry.registerFile(input);
        _registerFile();

        bytes32 evidence = sha256("quality evidence");
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, oracle, auditorRole)
        );
        vm.prank(oracle);
        registry.auditFile(REQUEST_ID, 9_500, evidence);
        vm.expectRevert(FileRegistry.UnknownFile.selector);
        vm.prank(auditor);
        registry.auditFile(bytes32("missing"), 9_500, evidence);
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        vm.prank(auditor);
        registry.auditFile(REQUEST_ID, 9_500, bytes32(0));
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        vm.prank(auditor);
        registry.auditFile(REQUEST_ID, 10_001, evidence);
    }

    function testValidatesMetadataAndSsimRanges() public {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.requestId = bytes32(0);
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.owner = address(0);
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.originalHash = bytes32(0);
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.compressedHash = bytes32(0);
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.modelId = bytes32(0);
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.modelInputHash = bytes32(0);
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.sizeBytes = 0;
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.predictedSizeBytes = 0;
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.codec = 3;
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.quality = 84;
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.minSsim = 10_001;
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.actualSsim = 10_001;
        _expectInvalidInput(input);
        input = _fileInput(REQUEST_ID);
        input.predictedSsim = 10_001;
        _expectInvalidInput(input);
    }

    function testValidatesSupportedCidForms() public {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.cid = "";
        _expectInvalidInput(input);
        input.cid = "bafkreid3k56p6qkktx3xaiciqd2zw6ddbwh3fp3uqdcalquxxw4vslkq3p";
        _expectInvalidInput(input);
        input.cid = "bafkreid3k56p6qkkTx3xaiciqd2zw6ddbwh3fp3uqdcalquxxw4vslkq3q";
        _expectInvalidInput(input);
        input.cid = "QmYwAPJzv5CZsnAzt8auVZRnF9gY2pqAbPvfEwsgnzySQ0";
        _expectInvalidInput(input);
        input.cid = "QmNLei78zWmzUdbeRB3CiUfAizWUrbeeZh5K1rhAQKCh4z";
        _expectInvalidInput(input);
        input.cid = "QmfZy5bvk7a3DQAjCbGNtmrPXWkyVvPrdnZMyBZ5q5ieKH";
        _expectInvalidInput(input);

        input.cid = "QmYwAPJzv5CZsnAzt8auVZRnF9gY2pqAbPvfEwsgnzySQ5";
        vm.prank(oracle);
        registry.registerFile(input);
        assertEq(registry.getFile(REQUEST_ID).cid, input.cid);

        input.requestId = bytes32("dag-pb file");
        input.cid = "bafybeiaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        vm.prank(oracle);
        registry.registerFile(input);
        assertEq(registry.getFile(input.requestId).cid, input.cid);
    }

    function testReplacesOracleAtomicallyAndBlocksGenericRoleChanges() public {
        bytes32 oracleRole = registry.ORACLE_ROLE();
        vm.expectRevert(FileRegistry.ManagedOracleRole.selector);
        vm.prank(admin);
        registry.grantRole(oracleRole, outsider);
        vm.expectRevert(FileRegistry.ManagedOracleRole.selector);
        vm.prank(admin);
        registry.revokeRole(oracleRole, oracle);
        vm.expectRevert(FileRegistry.InvalidOracle.selector);
        vm.prank(admin);
        registry.replaceOracle(oracle);
        vm.expectRevert(FileRegistry.InvalidOracle.selector);
        vm.prank(admin);
        registry.replaceOracle(address(0));
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, outsider, bytes32(0))
        );
        vm.prank(outsider);
        registry.replaceOracle(outsider);

        vm.expectEmit(true, true, false, true, address(registry));
        emit FileRegistry.OracleReplaced(oracle, outsider);
        vm.prank(admin);
        registry.replaceOracle(outsider);
        assertEq(registry.oracle(), outsider);
        assertFalse(registry.hasRole(oracleRole, oracle));
        assertTrue(registry.hasRole(oracleRole, outsider));

        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, oracle, oracleRole)
        );
        vm.prank(oracle);
        registry.registerFile(input);
        vm.prank(outsider);
        assertEq(registry.registerFile(input), REQUEST_ID);
    }

    function testPausesAndReinstallsOracleAfterSelfRenunciation() public {
        bytes32 oracleRole = registry.ORACLE_ROLE();
        vm.prank(admin);
        registry.pause();

        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(oracle);
        registry.registerFile(input);
        vm.prank(oracle);
        registry.renounceRole(oracleRole, oracle);
        assertEq(registry.oracle(), address(0));
        assertFalse(registry.hasRole(oracleRole, oracle));

        vm.startPrank(admin);
        registry.replaceOracle(outsider);
        assertTrue(registry.paused());
        registry.unpause();
        vm.stopPrank();
        vm.prank(outsider);
        assertEq(registry.registerFile(input), REQUEST_ID);
    }

    function _expectInvalidInput(FileRegistry.FileInput memory input) private {
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        vm.prank(oracle);
        registry.registerFile(input);
    }
}

contract FileRegistryExtendedTest is ChainCompressFixture {
    function testRejectsInvalidDeploymentConfiguration() public {
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        new FileRegistry(ModelAudit(outsider), admin, oracle, auditor);
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        new FileRegistry(modelAudit, address(0), oracle, auditor);
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        new FileRegistry(modelAudit, admin, address(0), auditor);
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        new FileRegistry(modelAudit, admin, oracle, address(0));
    }

    function testGrantedAuditorCanAuditWithoutChangingMetadata() public {
        bytes32 fileId = _registerFile();
        bytes32 role = registry.AUDITOR_ROLE();
        bytes32 evidence = sha256("independent result");
        bytes32 originalRecord = keccak256(abi.encode(registry.getFile(fileId)));

        vm.expectEmit(true, true, true, true, address(registry));
        emit IAccessControl.RoleGranted(role, outsider, admin);
        vm.prank(admin);
        registry.grantRole(role, outsider);

        vm.expectEmit(true, true, true, true, address(modelAudit));
        emit ModelAudit.QualityAudited(fileId, MODEL_ID, outsider, 0, evidence);
        vm.prank(outsider);
        registry.auditFile(fileId, 0, evidence);
        assertEq(keccak256(abi.encode(registry.getFile(fileId))), originalRecord);
    }

    function testRevokedAuditorCannotSubmitAudit() public {
        bytes32 fileId = _registerFile();
        bytes32 role = registry.AUDITOR_ROLE();
        bytes32 evidence = sha256("checked file");

        vm.expectEmit(true, true, true, true, address(registry));
        emit IAccessControl.RoleRevoked(role, auditor, admin);
        vm.prank(admin);
        registry.revokeRole(role, auditor);
        assertFalse(registry.hasRole(role, auditor));
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, auditor, role));
        vm.prank(auditor);
        registry.auditFile(fileId, 9_700, evidence);
        assertEq(registry.getFile(fileId).owner, owner);
    }

    function testOnlyAuditorAdministratorCanGrantOrRevokeOrdinaryRoles() public {
        bytes32 role = registry.AUDITOR_ROLE();
        bytes memory unauthorized =
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, outsider, bytes32(0));
        vm.expectRevert(unauthorized);
        vm.prank(outsider);
        registry.grantRole(role, outsider);
        vm.expectRevert(unauthorized);
        vm.prank(outsider);
        registry.revokeRole(role, auditor);
        assertTrue(registry.hasRole(role, auditor));
        assertFalse(registry.hasRole(role, outsider));
    }

    function testRenouncingAnOrdinaryRolePreservesTheCurrentOracle() public {
        bytes32 role = registry.AUDITOR_ROLE();
        vm.expectRevert(IAccessControl.AccessControlBadConfirmation.selector);
        vm.prank(outsider);
        registry.renounceRole(role, auditor);
        vm.prank(auditor);
        registry.renounceRole(role, auditor);

        assertFalse(registry.hasRole(role, auditor));
        assertEq(registry.oracle(), oracle);
        assertEq(_registerFile(), REQUEST_ID);
    }

    function testPauseAdministrationAndEvents() public {
        bytes memory unauthorized =
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, oracle, bytes32(0));
        vm.expectRevert(unauthorized);
        vm.prank(oracle);
        registry.pause();

        vm.expectEmit(false, false, false, true, address(registry));
        emit Pausable.Paused(admin);
        vm.prank(admin);
        registry.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(admin);
        registry.pause();
        vm.expectRevert(unauthorized);
        vm.prank(oracle);
        registry.unpause();

        vm.expectEmit(false, false, false, true, address(registry));
        emit Pausable.Unpaused(admin);
        vm.prank(admin);
        registry.unpause();
        vm.expectRevert(Pausable.ExpectedPause.selector);
        vm.prank(admin);
        registry.unpause();
        assertEq(_registerFile(), REQUEST_ID);
    }

    function testAcceptsZeroAndMaximumSsimAtTheirExactThresholds() public {
        FileRegistry.FileInput memory low = _fileInput(REQUEST_ID);
        low.minSsim = 0;
        low.actualSsim = 0;
        low.predictedSsim = 10_000;
        vm.prank(oracle);
        registry.registerFile(low);

        bytes32 highId = bytes32("maximum-ssim");
        FileRegistry.FileInput memory high = _fileInput(highId);
        high.minSsim = 10_000;
        high.actualSsim = 10_000;
        high.predictedSsim = 0;
        vm.prank(oracle);
        registry.registerFile(high);

        assertEq(registry.getFile(REQUEST_ID).actualSsim, 0);
        assertEq(registry.getFile(REQUEST_ID).predictedSsim, 10_000);
        assertEq(registry.getFile(highId).minSsim, 10_000);
        assertEq(registry.getFile(highId).predictedSsim, 0);
    }

    function testAcceptsAllowedCodecAndQualityCombinations() public {
        uint8[4] memory qualities = [uint8(55), 70, 85, 95];
        for (uint8 codec = 0; codec <= uint8(FileRegistry.Codec.AVIF); codec++) {
            for (uint256 i = 0; i < qualities.length; i++) {
                bytes32 fileId = bytes32(uint256(1 + codec * 4 + i));
                FileRegistry.FileInput memory input = _fileInput(fileId);
                input.codec = codec;
                input.quality = qualities[i];
                vm.prank(oracle);
                registry.registerFile(input);
                FileRegistry.FileRecord memory record = registry.getFile(fileId);
                assertEq(record.codec, codec);
                assertEq(record.quality, qualities[i]);
            }
        }
    }

    function testRejectsWrongCidV1CodecAndDigestHeader() public {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        input.cid = "bafyreid3k56p6qkktx3xaiciqd2zw6ddbwh3fp3uqdcalquxxw4vslkq3q";
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        vm.prank(oracle);
        registry.registerFile(input);

        input.cid = "bafkreii3k56p6qkktx3xaiciqd2zw6ddbwh3fp3uqdcalquxxw4vslkq3q";
        vm.expectRevert(FileRegistry.InvalidInput.selector);
        vm.prank(oracle);
        registry.registerFile(input);
        vm.expectRevert(FileRegistry.UnknownFile.selector);
        registry.getFile(REQUEST_ID);
    }
}
