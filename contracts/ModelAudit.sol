// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";

/// @notice Registers model versions and records quality audits in the event log.
contract ModelAudit is AccessControl {
    /// @notice Authorizes the file registry to submit audits.
    bytes32 public constant REGISTRY_ROLE = keccak256("REGISTRY_ROLE");
    uint16 private constant MAX_SSIM = 10_000;

    struct ModelVersion {
        bytes32 artifactHash;
        bool active;
    }

    mapping(bytes32 modelId => ModelVersion) private _models;

    event ModelRegistered(bytes32 indexed modelId, bytes32 artifactHash);
    event ModelStatusChanged(bytes32 indexed modelId, bool active);
    event QualityAudited(
        bytes32 indexed fileId, bytes32 indexed modelId, address indexed auditor, uint16 score, bytes32 evidenceHash
    );

    error ModelExists();
    error UnknownModel();
    error InvalidInput();

    /// @notice Assigns the default administrator of the model registry.
    /// @param admin Nonzero address that can manage model versions and roles.
    constructor(address admin) {
        if (admin == address(0)) revert InvalidInput();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Registers a new active model version with an immutable artifact hash.
    /// @param modelId Nonzero identifier for this version.
    /// @param artifactHash SHA-256 digest of the model artifact.
    function registerModel(bytes32 modelId, bytes32 artifactHash) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (modelId == bytes32(0) || artifactHash == bytes32(0)) revert InvalidInput();
        if (_models[modelId].artifactHash != bytes32(0)) revert ModelExists();

        _models[modelId] = ModelVersion({artifactHash: artifactHash, active: true});
        emit ModelRegistered(modelId, artifactHash);
    }

    /// @notice Enables or disables new file registrations for a known model.
    /// @param modelId Identifier of the registered version.
    /// @param active Whether the model may be used for new registrations.
    function setActive(bytes32 modelId, bool active) external onlyRole(DEFAULT_ADMIN_ROLE) {
        ModelVersion storage model = _requireModel(modelId);
        model.active = active;
        emit ModelStatusChanged(modelId, active);
    }

    /// @notice Returns whether the version exists and is active.
    /// @param modelId Model identifier to check.
    /// @return Whether the model may be used for file registration.
    function isActive(bytes32 modelId) external view returns (bool) {
        return _models[modelId].active;
    }

    /// @notice Returns a known model version, including its artifact hash and current status.
    /// @param modelId Identifier of the registered version.
    /// @return Registered model version.
    function getModel(bytes32 modelId) external view returns (ModelVersion memory) {
        return _requireModel(modelId);
    }

    /// @notice Records an audit of a registered model version, including inactive versions.
    /// @param fileId Identifier of the audited file.
    /// @param modelId Model version originally recorded for the file.
    /// @param auditor Address that initiated the audit through the registry.
    /// @param score Recomputed audit score on the scale from 0 to 10,000.
    /// @param evidenceHash Nonzero hash of the off-chain audit evidence.
    function recordAudit(bytes32 fileId, bytes32 modelId, address auditor, uint16 score, bytes32 evidenceHash)
        external
        onlyRole(REGISTRY_ROLE)
    {
        _requireModel(modelId);
        if (fileId == bytes32(0) || auditor == address(0) || score > MAX_SSIM || evidenceHash == bytes32(0)) {
            revert InvalidInput();
        }

        emit QualityAudited(fileId, modelId, auditor, score, evidenceHash);
    }

    function _requireModel(bytes32 modelId) private view returns (ModelVersion storage model) {
        model = _models[modelId];
        if (model.artifactHash == bytes32(0)) revert UnknownModel();
    }
}
