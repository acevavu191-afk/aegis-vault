// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "../../src/interfaces/IHSKSwapRouter.sol";

/// @notice Test-only mock of the HSKSwap router: swaps at a fixed,
///         test-settable rate (raw tokenOut per raw tokenIn, 1e18-scaled,
///         per ordered pair). Reverts if the output is below the minimum,
///         like the real router. Must be pre-funded with tokenOut.
contract MockRouter is IHSKSwapRouter {
    mapping(bytes32 => uint256) public rate; // 1e18-scaled
    bool public enforceMinimum = true;

    function setRate(address tokenIn, address tokenOut, uint256 rate_) external {
        rate[keccak256(abi.encode(tokenIn, tokenOut))] = rate_;
    }

    function setEnforceMinimum(bool v) external {
        enforceMinimum = v;
    }

    function exactInputSingle(ExactInputSingleParams calldata params)
        external
        payable
        override
        returns (uint256 amountOut)
    {
        uint256 r = rate[keccak256(abi.encode(params.tokenIn, params.tokenOut))];
        require(r > 0, "MockRouter: no rate");
        amountOut = (params.amountIn * r) / 1e18;
        if (enforceMinimum) {
            require(amountOut >= params.amountOutMinimum, "MockRouter: too little output");
        }
        require(
            IERC20(params.tokenOut).balanceOf(address(this)) >= amountOut, "MockRouter: insufficient output balance"
        );
        IERC20(params.tokenIn).transferFrom(msg.sender, address(this), params.amountIn);
        IERC20(params.tokenOut).transfer(params.recipient, amountOut);
    }
}
