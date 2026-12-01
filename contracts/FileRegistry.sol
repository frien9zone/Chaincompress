// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";

import {ModelAudit} from "./ModelAudit.sol";

/// @notice Stores immutable compression metadata submitted by the authorized oracle.
contract FileRegistry is AccessControl, Pausable {
    /// @notice Authorizes the single current oracle to register files.
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");
    /// @notice Authorizes off-chain auditors to record quality checks.
    bytes32 public constant AUDITOR_ROLE = keccak256("AUDITOR_ROLE");

    uint16 private constant MAX_SSIM = 10_000;
    // Bounds of the base58btc encodings of 0x1220 followed by a 32-byte digest.
    bytes32 private constant CID_V0_MIN_PREFIX = "QmNLei78zWmzUdbeRB3CiUfAizWUrbee";
    bytes14 private constant CID_V0_MIN_SUFFIX = "Zh5K1rhAQKCh51";
    bytes32 private constant CID_V0_MAX_PREFIX = "QmfZy5bvk7a3DQAjCbGNtmrPXWkyVvPr";
    bytes14 private constant CID_V0_MAX_SUFFIX = "dnZMyBZ5q5ieKG";

    /// @notice Defines the codec numbers used in the registry and the model input.
    enum Codec {
        JPEG,
        WebP,
        AVIF
    }

    struct FileInput {
        bytes32 requestId;
        address owner;
        bytes32 originalHash;
        bytes32 compressedHash;
        string cid;
        uint64 sizeBytes;
        uint8 codec;
        uint8 quality;
        bytes32 modelId;
        uint16 minSsim;
        uint16 actualSsim;
        uint16 predictedSsim;
        uint64 predictedSizeBytes;
        bytes32 modelInputHash;
    }

    struct FileRecord {
        bytes32 requestId;
        address owner;
        bytes32 originalHash;
        bytes32 compressedHash;
        string cid;
        uint64 sizeBytes;
        uint8 codec;
        uint8 quality;
        bytes32 modelId;
        uint16 minSsim;
        uint16 actualSsim;
        uint16 predictedSsim;
        uint64 predictedSizeBytes;
        bytes32 modelInputHash;
    }

    // The mapping key supplies requestId. Adjacent small fields pack into two slots with owner.
    struct StoredFile {
        address owner;
        uint64 sizeBytes;
        uint8 codec;
        uint8 quality;
        uint16 minSsim;
        uint16 actualSsim;
        uint16 predictedSsim;
        uint64 predictedSizeBytes;
        bytes32 originalHash;
        bytes32 compressedHash;
        bytes32 modelId;
        bytes32 modelInputHash;
        string cid;
    }

    /// @notice Contract that checks model versions and emits audit events.
    ModelAudit public immutable modelAudit;
    /// @notice Current oracle address, or zero after it renounces its role.
    address public oracle;

    mapping(bytes32 fileId => StoredFile) private _files;

    event FileRegistered(bytes32 indexed fileId, address indexed owner, bytes32 indexed modelId);
    event OracleReplaced(address indexed previousOracle, address indexed newOracle);

    error DuplicateRequest();
    error InvalidInput();
    error QualityBelowThreshold();
    error InactiveModel();
    error UnknownFile();
    error ManagedOracleRole();
    error InvalidOracle();

    /// @notice Configures the model registry and assigns initial administrative, oracle and audit roles.
    /// @param modelAudit_ Previously deployed model audit contract.
    /// @param admin Nonzero administrator address.
    /// @param initialOracle Nonzero initial oracle address.
    /// @param initialAuditor Nonzero initial auditor address.
    constructor(ModelAudit modelAudit_, address admin, address initialOracle, address initialAuditor) {
        if (
            address(modelAudit_).code.length == 0 || admin == address(0) || initialOracle == address(0)
                || initialAuditor == address(0)
        ) revert InvalidInput();

        modelAudit = modelAudit_;
        oracle = initialOracle;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(ORACLE_ROLE, initialOracle);
        _grantRole(AUDITOR_ROLE, initialAuditor);
    }

    /// @notice Registers one immutable record for a request using an active model.
    /// @dev The measured SSIM determines eligibility. File digests are SHA-256 of raw file bytes.
    /// @param input Compression metadata and prediction attested by the current oracle.
    /// @return fileId Identifier equal to the submitted request ID.
    function registerFile(FileInput calldata input)
        external
        onlyRole(ORACLE_ROLE)
        whenNotPaused
        returns (bytes32 fileId)
    {
        fileId = input.requestId;
        if (_files[fileId].owner != address(0)) revert DuplicateRequest();
        _validateInput(input);
        if (input.actualSsim < input.minSsim) revert QualityBelowThreshold();
        if (!modelAudit.isActive(input.modelId)) revert InactiveModel();

        _files[fileId] = StoredFile({
            owner: input.owner,
            sizeBytes: input.sizeBytes,
            codec: input.codec,
            quality: input.quality,
            minSsim: input.minSsim,
            actualSsim: input.actualSsim,
            predictedSsim: input.predictedSsim,
            predictedSizeBytes: input.predictedSizeBytes,
            originalHash: input.originalHash,
            compressedHash: input.compressedHash,
            modelId: input.modelId,
            modelInputHash: input.modelInputHash,
            cid: input.cid
        });

        emit FileRegistered(fileId, input.owner, input.modelId);
    }

    /// @notice Returns the immutable registration for a known file.
    /// @param fileId Identifier equal to the original request ID.
    /// @return Recorded compression metadata and prediction.
    function getFile(bytes32 fileId) external view returns (FileRecord memory) {
        StoredFile storage file = _files[fileId];
        if (file.owner == address(0)) revert UnknownFile();
        return FileRecord({
            requestId: fileId,
            owner: file.owner,
            originalHash: file.originalHash,
            compressedHash: file.compressedHash,
            cid: file.cid,
            sizeBytes: file.sizeBytes,
            codec: file.codec,
            quality: file.quality,
            modelId: file.modelId,
            minSsim: file.minSsim,
            actualSsim: file.actualSsim,
            predictedSsim: file.predictedSsim,
            predictedSizeBytes: file.predictedSizeBytes,
            modelInputHash: file.modelInputHash
        });
    }

    /// @notice Forwards an audit of a registered file to the model audit log.
    /// @param fileId Identifier of the registered file.
    /// @param score Recomputed audit score on the scale from 0 to 10,000.
    /// @param evidenceHash Nonzero hash of the off-chain audit evidence.
    function auditFile(bytes32 fileId, uint16 score, bytes32 evidenceHash) external onlyRole(AUDITOR_ROLE) {
        StoredFile storage file = _files[fileId];
        if (file.owner == address(0)) revert UnknownFile();
        if (score > MAX_SSIM || evidenceHash == bytes32(0)) revert InvalidInput();

        modelAudit.recordAudit(fileId, file.modelId, msg.sender, score, evidenceHash);
    }

    /// @notice Atomically revokes the old oracle and authorizes a different nonzero address.
    /// @param newOracle Address that will be the sole authorized oracle.
    function replaceOracle(address newOracle) external onlyRole(DEFAULT_ADMIN_ROLE) {
        address previousOracle = oracle;
        if (newOracle == address(0) || newOracle == previousOracle) revert InvalidOracle();

        if (previousOracle != address(0)) _revokeRole(ORACLE_ROLE, previousOracle);
        oracle = newOracle;
        _grantRole(ORACLE_ROLE, newOracle);
        emit OracleReplaced(previousOracle, newOracle);
    }

    /// @notice Blocks registration while allowing reads, audits and oracle replacement.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Resumes file registration.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    /// @notice Grants an ordinary role. The oracle role is assigned via replacement.
    /// @param role Identifier of the non-oracle role to grant.
    /// @param account Address to authorize.
    function grantRole(bytes32 role, address account) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.grantRole(role, account);
    }

    /// @notice Revokes an ordinary role. The oracle role is revoked via replacement or self-renunciation.
    /// @param role Identifier of the non-oracle role to revoke.
    /// @param account Address to deauthorize.
    function revokeRole(bytes32 role, address account) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.revokeRole(role, account);
    }

    /// @notice Renounces a role and clears the oracle address if the current oracle steps down.
    /// @param role Identifier of the role to renounce.
    /// @param callerConfirmation Address of the caller confirming the renunciation.
    function renounceRole(bytes32 role, address callerConfirmation) public override {
        super.renounceRole(role, callerConfirmation);
        if (role == ORACLE_ROLE && callerConfirmation == oracle) {
            oracle = address(0);
            emit OracleReplaced(callerConfirmation, address(0));
        }
    }

    function _validateInput(FileInput calldata input) private pure {
        if (
            input.requestId == bytes32(0) || input.owner == address(0) || input.originalHash == bytes32(0)
                || input.compressedHash == bytes32(0) || input.modelId == bytes32(0) || input.modelInputHash == bytes32(0)
                || input.sizeBytes == 0 || input.predictedSizeBytes == 0 || input.codec > uint8(Codec.AVIF)
                || input.minSsim > MAX_SSIM || input.actualSsim > MAX_SSIM || input.predictedSsim > MAX_SSIM
        ) revert InvalidInput();

        uint8 quality = input.quality;
        if (quality != 55 && quality != 70 && quality != 85 && quality != 95) revert InvalidInput();
        if (!_isSupportedCid(bytes(input.cid))) revert InvalidInput();
    }

    function _isSupportedCid(bytes calldata cid) private pure returns (bool) {
        if (cid.length == 59) {
            bytes7 prefix = bytes7(cid);
            // CIDv1 (dag-pb or raw), sha2-256 and a 32-byte digest in lowercase base32.
            if (prefix != "bafybei" && prefix != "bafkrei") return false;
            if (cid[7] < "a" || cid[7] > "h") return false;
            for (uint256 i = 8; i < cid.length; ++i) {
                bytes1 c = cid[i];
                if (!((c >= "a" && c <= "z") || (c >= "2" && c <= "7"))) return false;
            }
            bytes1 last = cid[58];
            // Two padding bits at the end of the last base32 symbol must be zero.
            return last == "a" || last == "e" || last == "i" || last == "m" || last == "q" || last == "u" || last == "y"
                || last == "4";
        }

        if (cid.length != 46) return false;
        bytes32 prefixV0 = bytes32(cid);
        if (prefixV0 < CID_V0_MIN_PREFIX || prefixV0 > CID_V0_MAX_PREFIX) return false;
        bytes14 suffixV0 = bytes14(cid[32:]);
        if (
            (prefixV0 == CID_V0_MIN_PREFIX && suffixV0 < CID_V0_MIN_SUFFIX)
                || (prefixV0 == CID_V0_MAX_PREFIX && suffixV0 > CID_V0_MAX_SUFFIX)
        ) return false;
        // CIDv0 uses the base58btc alphabet.
        for (uint256 i = 2; i < cid.length; ++i) {
            bytes1 c = cid[i];
            if (
                !(
                    (c >= "1" && c <= "9") || (c >= "A" && c <= "Z" && c != "I" && c != "O")
                        || (c >= "a" && c <= "z" && c != "l")
                )
            ) return false;
        }
        return true;
    }
}
