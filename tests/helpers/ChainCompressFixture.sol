// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {Test} from "forge-std/Test.sol";

import {FileRegistry} from "../../contracts/FileRegistry.sol";
import {ModelAudit} from "../../contracts/ModelAudit.sol";
import {StorageDeal} from "../../contracts/StorageDeal.sol";

abstract contract ChainCompressFixture is Test {
    bytes32 internal constant MODEL_ID = bytes32("model-v1");
    bytes32 internal constant REQUEST_ID = bytes32("request-1");
    bytes32 internal constant MODEL_INPUT_HASH = 0x3d094705b74880df183a573a274b43a2ec514d4d692cf707596e1595577aa18b;
    string internal constant RAW_CID = "bafkreid3k56p6qkktx3xaiciqd2zw6ddbwh3fp3uqdcalquxxw4vslkq3q";
    uint64 internal constant SIZE_BYTES = 18;
    uint128 internal constant RATE = 123;
    uint256 internal constant PAYMENT = uint256(SIZE_BYTES) * RATE;
    uint64 internal constant TERM = 600;
    uint64 internal constant ACCEPT_BY = 1_100;

    address internal admin;
    address internal oracle;
    address internal auditor;
    address internal owner;
    address internal provider;
    address internal outsider;

    ModelAudit internal modelAudit;
    FileRegistry internal registry;
    StorageDeal internal storageDeal;

    function setUp() public virtual {
        admin = makeAddr("admin");
        oracle = makeAddr("oracle");
        auditor = makeAddr("auditor");
        owner = makeAddr("owner");
        provider = makeAddr("provider");
        outsider = makeAddr("outsider");
        vm.warp(1_000);
        vm.deal(owner, 1 ether);

        modelAudit = new ModelAudit(admin);
        registry = new FileRegistry(modelAudit, admin, oracle, auditor);
        storageDeal = new StorageDeal(registry, admin);
        bytes32 registryRole = modelAudit.REGISTRY_ROLE();
        vm.startPrank(admin);
        modelAudit.grantRole(registryRole, address(registry));
        modelAudit.registerModel(MODEL_ID, sha256("model artifact"));
        vm.stopPrank();
    }

    function _fileInput(bytes32 requestId) internal view returns (FileRegistry.FileInput memory) {
        return FileRegistry.FileInput({
            requestId: requestId,
            owner: owner,
            originalHash: sha256("original fixture"),
            compressedHash: sha256("compressed fixture"),
            cid: RAW_CID,
            sizeBytes: SIZE_BYTES,
            codec: uint8(FileRegistry.Codec.WebP),
            quality: 85,
            modelId: MODEL_ID,
            minSsim: 9_500,
            actualSsim: 9_700,
            predictedSsim: 9_400,
            predictedSizeBytes: 16,
            modelInputHash: MODEL_INPUT_HASH
        });
    }

    function _registerFile() internal returns (bytes32) {
        FileRegistry.FileInput memory input = _fileInput(REQUEST_ID);
        vm.prank(oracle);
        return registry.registerFile(input);
    }

    function _createDeal(address dealProvider) internal returns (uint256) {
        vm.prank(owner);
        return storageDeal.createDeal{value: PAYMENT}(REQUEST_ID, dealProvider, RATE, TERM, ACCEPT_BY);
    }
}
