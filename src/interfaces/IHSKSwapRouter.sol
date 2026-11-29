// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @notice Minimal interface of the HSKSwap SwapRouter02 (Uniswap V3 fork).
///         Only the single-hop exact-input swap the vault uses.
/// @dev    SwapRouter02's ExactInputSingleParams has NO deadline field
///         (unlike the older SwapRouter): the 7 fields below are exact.
///         A deadline, if wanted, is applied by wrapping the call in
///         multicall(deadline, ...) — the vault calls it directly, so the
///         transaction itself is the deadline.
interface IHSKSwapRouter {
    struct ExactInputSingleParams {
        address tokenIn;
        address tokenOut;
        uint24 fee;
        address recipient;
        uint256 amountIn;
        uint256 amountOutMinimum;
        uint160 sqrtPriceLimitX96;
    }

    function exactInputSingle(ExactInputSingleParams calldata params) external payable returns (uint256 amountOut);
}
