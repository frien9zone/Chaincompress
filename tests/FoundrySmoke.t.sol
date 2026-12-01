// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Test} from "forge-std/Test.sol";

contract SmokeAccessControl is AccessControl {
    /// @notice Grants the default admin role to the address used by the smoke test.
    constructor(address admin) {
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }
}

contract FoundrySmokeTest is Test {
    /// @notice Checks the configured compiler, forge-std cheatcodes, and OpenZeppelin imports.
    function testOpenZeppelinAccessControl() public {
        address admin = makeAddr("admin");
        SmokeAccessControl accessControl = new SmokeAccessControl(admin);
        bytes32 adminRole = accessControl.DEFAULT_ADMIN_ROLE();

        assertTrue(accessControl.hasRole(adminRole, admin));
        assertFalse(accessControl.hasRole(adminRole, address(this)));
    }
}
