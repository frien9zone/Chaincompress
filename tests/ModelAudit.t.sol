// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {Test} from "forge-std/Test.sol";

import {ModelAudit} from "../contracts/ModelAudit.sol";

contract ModelAuditTest is Test {
    bytes32 private constant MODEL_ID = bytes32("model-v1");
    bytes32 private constant FILE_ID = bytes32("file");
    bytes32 private artifact;
    bytes32 private evidence;
    address private registry;
    address private auditor;
    ModelAudit private modelAudit;

    function setUp() public {
        artifact = sha256("artifact");
        evidence = sha256("evidence");
        registry = makeAddr("registry");
        auditor = makeAddr("auditor");
        modelAudit = new ModelAudit(address(this));
    }

    function testRegistersAndChangesModelStatus() public {
        vm.expectEmit(true, false, false, true, address(modelAudit));
        emit ModelAudit.ModelRegistered(MODEL_ID, artifact);
        modelAudit.registerModel(MODEL_ID, artifact);

        ModelAudit.ModelVersion memory model = modelAudit.getModel(MODEL_ID);
        assertEq(model.artifactHash, artifact);
        assertTrue(model.active);
        assertTrue(modelAudit.isActive(MODEL_ID));

        vm.expectEmit(true, false, false, true, address(modelAudit));
        emit ModelAudit.ModelStatusChanged(MODEL_ID, false);
        modelAudit.setActive(MODEL_ID, false);
        assertFalse(modelAudit.isActive(MODEL_ID));

        modelAudit.setActive(MODEL_ID, true);
        assertTrue(modelAudit.isActive(MODEL_ID));
        assertEq(modelAudit.getModel(MODEL_ID).artifactHash, artifact);
    }

    function testRejectsDuplicateModelAndZeroInput() public {
        modelAudit.registerModel(MODEL_ID, artifact);
        bytes32 differentArtifact = sha256("different artifact");
        vm.expectRevert(ModelAudit.ModelExists.selector);
        modelAudit.registerModel(MODEL_ID, differentArtifact);
        assertEq(modelAudit.getModel(MODEL_ID).artifactHash, artifact);

        vm.expectRevert(ModelAudit.InvalidInput.selector);
        modelAudit.registerModel(bytes32(0), artifact);
        vm.expectRevert(ModelAudit.InvalidInput.selector);
        modelAudit.registerModel(bytes32("other"), bytes32(0));
    }

    function testAdminOnlyAndUnknownModelHandling() public {
        bytes memory unauthorized =
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, auditor, bytes32(0));
        vm.expectRevert(unauthorized);
        vm.prank(auditor);
        modelAudit.registerModel(MODEL_ID, artifact);

        assertFalse(modelAudit.isActive(MODEL_ID));
        vm.expectRevert(ModelAudit.UnknownModel.selector);
        modelAudit.getModel(MODEL_ID);
        vm.expectRevert(ModelAudit.UnknownModel.selector);
        modelAudit.setActive(MODEL_ID, true);

        modelAudit.registerModel(MODEL_ID, artifact);
        vm.expectRevert(unauthorized);
        vm.prank(auditor);
        modelAudit.setActive(MODEL_ID, false);
        assertTrue(modelAudit.isActive(MODEL_ID));
    }

    function testOnlyRegistryCanAuditAnInactiveKnownModel() public {
        modelAudit.registerModel(MODEL_ID, artifact);
        modelAudit.setActive(MODEL_ID, false);
        bytes32 registryRole = modelAudit.REGISTRY_ROLE();
        modelAudit.grantRole(registryRole, registry);

        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, auditor, registryRole)
        );
        vm.prank(auditor);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, auditor, 9_500, evidence);

        vm.expectRevert(ModelAudit.UnknownModel.selector);
        vm.prank(registry);
        modelAudit.recordAudit(FILE_ID, bytes32("missing"), auditor, 9_500, evidence);
        vm.expectRevert(ModelAudit.InvalidInput.selector);
        vm.prank(registry);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, auditor, 10_001, evidence);

        vm.expectEmit(true, true, true, true, address(modelAudit));
        emit ModelAudit.QualityAudited(FILE_ID, MODEL_ID, auditor, 9_500, evidence);
        vm.prank(registry);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, auditor, 9_500, evidence);
        assertFalse(modelAudit.isActive(MODEL_ID));
    }

    function testRejectsZeroAdministratorAtDeployment() public {
        vm.expectRevert(ModelAudit.InvalidInput.selector);
        new ModelAudit(address(0));
    }

    function testAuditsActiveVersionAtMaximumScoreWithoutChangingIt() public {
        modelAudit.registerModel(MODEL_ID, artifact);
        modelAudit.grantRole(modelAudit.REGISTRY_ROLE(), registry);

        vm.expectEmit(true, true, true, true, address(modelAudit));
        emit ModelAudit.QualityAudited(FILE_ID, MODEL_ID, auditor, 10_000, evidence);
        vm.prank(registry);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, auditor, 10_000, evidence);
        assertTrue(modelAudit.isActive(MODEL_ID));
        assertEq(modelAudit.getModel(MODEL_ID).artifactHash, artifact);
    }

    function testRejectsMissingAuditIdentity() public {
        modelAudit.registerModel(MODEL_ID, artifact);
        modelAudit.grantRole(modelAudit.REGISTRY_ROLE(), registry);

        vm.startPrank(registry);
        vm.expectRevert(ModelAudit.InvalidInput.selector);
        modelAudit.recordAudit(bytes32(0), MODEL_ID, auditor, 0, evidence);
        vm.expectRevert(ModelAudit.InvalidInput.selector);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, address(0), 0, evidence);
        vm.stopPrank();
        assertTrue(modelAudit.isActive(MODEL_ID));
    }

    function testRejectsEmptyEvidenceForOtherwiseValidAudit() public {
        modelAudit.registerModel(MODEL_ID, artifact);
        modelAudit.grantRole(modelAudit.REGISTRY_ROLE(), registry);

        vm.expectRevert(ModelAudit.InvalidInput.selector);
        vm.prank(registry);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, auditor, 9_500, bytes32(0));
    }

    function testRevokedRegistryCannotAppendHistory() public {
        bytes32 role = modelAudit.REGISTRY_ROLE();
        modelAudit.registerModel(MODEL_ID, artifact);
        modelAudit.grantRole(role, registry);
        modelAudit.revokeRole(role, registry);

        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, registry, role)
        );
        vm.prank(registry);
        modelAudit.recordAudit(FILE_ID, MODEL_ID, auditor, 9_500, evidence);
        assertFalse(modelAudit.hasRole(role, registry));
        assertTrue(modelAudit.isActive(MODEL_ID));
    }
}
