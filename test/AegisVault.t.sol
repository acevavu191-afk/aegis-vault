// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "@openzeppelin/contracts/utils/math/Math.sol";
import "../src/AegisVault.sol";
import "../src/MockERC20.sol";
import "./mocks/MockPool.sol";
import "./mocks/MockFactory.sol";
import "./mocks/MockRouter.sol";

/// @notice Unit tests for AegisVault. Every hard limit in the spec has a test.
/// @dev    forge 1.10.1 pitfall (from the Horizon Trader notes): reading
///         block.timestamp inline inside vm.warp(...) returns a stale value,
///         so the timestamp is always read into a local first.
contract AegisVaultTest is Test {
    MockERC20 usdt;
    MockERC20 wbtc;
    MockPool pool;
    MockFactory factory;
    MockRouter router;
    AegisVault vault;

    address agent = address(0xA11CE);
    address withdraw = address(0xBEEF);
    address attacker = address(0xBAD);

    bytes32 constant REASON = keccak256("test reason");
    uint256 constant PRICE = 60000; // USDT per WBTC (both mocks are 6dp)
    uint256 constant FUND = 10_000e6; // vault starts with 10,000 USDT

    function setUp() public {
        usdt = new MockERC20("Mock USDT", "mUSDT", 6);
        wbtc = new MockERC20("Mock WBTC", "mWBTC", 6);

        (address token0, address token1) =
            address(usdt) < address(wbtc) ? (address(usdt), address(wbtc)) : (address(wbtc), address(usdt));
        pool = new MockPool(token0, token1, _sqrtPrice(token0 == address(usdt), PRICE));

        factory = new MockFactory();
        factory.setPool(address(usdt), address(wbtc), 3000, address(pool));

        router = new MockRouter();
        router.setRate(address(usdt), address(wbtc), 1e18 / PRICE);
        router.setRate(address(wbtc), address(usdt), PRICE * 1e18);
        wbtc.mint(address(router), 100e6);

        // caps: single trade 10% of value, daily 10,000 USDT, drawdown 5%
        vault = new AegisVault(
            address(usdt), address(router), address(factory), 3000, agent, withdraw, 1000, 10_000e6, 500
        );
        vault.setTokenAllowed(address(wbtc), true);
        vault.setPoolAllowed(address(pool), true);
        usdt.mint(address(vault), FUND);
    }

    // ---- helpers ----

    /// @dev sqrtPriceX96 for a target USDT-per-WBTC price (6dp mocks).
    function _sqrtPrice(bool token0IsUsdt, uint256 price) internal pure returns (uint160) {
        if (token0IsUsdt) {
            // raw WBTC per raw USDT = 1/price
            return uint160(Math.sqrt((2 ** 192) / price));
        } else {
            // raw USDT per raw WBTC = price
            return uint160(Math.sqrt((2 ** 192) * price));
        }
    }

    function _setPoolPrice(uint256 price) internal {
        pool.setSqrtPrice(_sqrtPrice(pool.token0() == address(usdt), price));
    }

    function _buy(uint256 amountIn, uint256 minOut) internal returns (uint256) {
        vm.prank(agent);
        return vault.trade(address(usdt), address(wbtc), amountIn, minOut, REASON);
    }

    function _sell(uint256 amountIn, uint256 minOut) internal returns (uint256) {
        vm.prank(agent);
        return vault.trade(address(wbtc), address(usdt), amountIn, minOut, REASON);
    }

    // ---- happy path ----

    function test_BuyWithinCaps() public {
        uint256 out = _buy(1000e6, 0);
        assertEq(out, 16666, "unexpected WBTC out");
        assertEq(usdt.balanceOf(address(vault)), 9000e6);
        assertEq(wbtc.balanceOf(address(vault)), 16666);
        assertEq(vault.dailySpent(), 1000e6);
        assertEq(vault.peakValue(), FUND);
        assertFalse(vault.frozen());
    }

    function test_SellWithinCaps() public {
        _buy(1000e6, 0);
        uint256 out = _sell(8333, 0);
        assertEq(out, 499980000, "unexpected USDT out");
        assertApproxEqAbs(usdt.balanceOf(address(vault)), 9500e6, 1e6);
        assertEq(wbtc.balanceOf(address(vault)), 16666 - 8333);
    }

    function test_ValueMathFollowsPoolPrice() public {
        _buy(1000e6, 0);
        assertApproxEqAbs(vault.currentValue(), FUND, 1e6);
        _setPoolPrice(120000);
        assertApproxEqAbs(vault.currentValue(), 11_000e6, 1e6);
        _setPoolPrice(30000);
        assertApproxEqAbs(vault.currentValue(), 9500e6, 1e6);
    }

    function test_ValueMathSwappedOrientation() public {
        // Second vault whose pool has token0/token1 swapped, exercising the
        // other branch of the vault's price math.
        (address t0, address t1) = (address(wbtc), address(usdt));
        MockPool pool2 = new MockPool(t0, t1, _sqrtPrice(t0 == address(usdt), PRICE));
        MockFactory factory2 = new MockFactory();
        factory2.setPool(address(usdt), address(wbtc), 3000, address(pool2));
        AegisVault vault2 = new AegisVault(
            address(usdt), address(router), address(factory2), 3000, agent, withdraw, 1000, 10_000e6, 500
        );
        vault2.setTokenAllowed(address(wbtc), true);
        vault2.setPoolAllowed(address(pool2), true);
        usdt.mint(address(vault2), FUND);
        vm.prank(agent);
        vault2.trade(address(usdt), address(wbtc), 1000e6, 0, REASON);
        assertApproxEqAbs(vault2.currentValue(), FUND, 1e6);
    }

    // ---- caps ----

    function test_SingleTradeCapReverts() public {
        vm.prank(agent);
        vm.expectRevert("AegisVault: exceeds single-trade cap");
        vault.trade(address(usdt), address(wbtc), 1001e6, 0, REASON);
    }

    function test_DailyCapRevertsAndResets() public {
        vault.setCaps(1000, 1500e6, 500);
        // 999e6 trades divide exactly by the 60,000 price, so no dust
        // shrinks the vault value below the 10% single-trade cap.
        _buy(999e6, 0);
        vm.prank(agent);
        vm.expectRevert("AegisVault: exceeds daily cap");
        vault.trade(address(usdt), address(wbtc), 999e6, 0, REASON);

        uint256 t = block.timestamp;
        vm.warp(t + 25 hours);
        _buy(999e6, 0); // new 24h window: works again
        assertEq(vault.dailySpent(), 999e6);
    }

    // ---- drawdown ----

    function test_DrawdownBlocksTradeWhenCrashed() public {
        _buy(1000e6, 0); // peak = 10,000 USDT
        _setPoolPrice(20000); // WBTC value 333e6 -> vault ~9,333e6 < 9,500e6
        assertApproxEqAbs(vault.currentValue(), 9333e6, 1e6);
        vm.prank(agent);
        vm.expectRevert("AegisVault: drawdown frozen");
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
        // price recovers -> trading works again
        _setPoolPrice(PRICE);
        _buy(100e6, 0);
    }

    function test_PostTradeFreezeOnBadFill() public {
        // Router fills at 40% of the fair rate: the trade itself destroys
        // >5% of value, so the vault freezes for the NEXT trade.
        router.setRate(address(usdt), address(wbtc), (1e18 / PRICE) * 4 / 10);
        _buy(1000e6, 0);
        assertTrue(vault.frozen(), "vault should freeze after a value-destroying fill");
        vm.prank(agent);
        vm.expectRevert("AegisVault: frozen");
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
        // Owner unfreeze alone does not help while value is still down;
        // value must recover above the threshold first.
        vault.unfreeze();
        vm.prank(agent);
        vm.expectRevert("AegisVault: drawdown frozen");
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
        _setPoolPrice(80000); // WBTC recovers: value back above 9,500e6
        _buy(100e6, 0);
    }

    // ---- slippage / access / pause / allowlists ----

    function test_SlippageReverts() public {
        router.setEnforceMinimum(false); // router returns the bad fill instead of reverting
        vm.prank(agent);
        vm.expectRevert("AegisVault: slippage");
        vault.trade(address(usdt), address(wbtc), 1000e6, 16667, REASON);
    }

    function test_NonAgentCannotTrade() public {
        vm.prank(attacker);
        vm.expectRevert("AegisVault: not agent");
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
    }

    function test_OwnerCannotTrade() public {
        vm.prank(address(this));
        vm.expectRevert("AegisVault: not agent");
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
    }

    function test_PauseBlocksTrade() public {
        vault.pause();
        vm.prank(agent);
        vm.expectRevert();
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
        vault.unpause();
        _buy(100e6, 0);
    }

    function test_NonWhitelistedTokenReverts() public {
        MockERC20 other = new MockERC20("Other", "OTH", 6);
        vm.prank(agent);
        vm.expectRevert("AegisVault: tokenOut not allowed");
        vault.trade(address(usdt), address(other), 100e6, 0, REASON);
    }

    function test_NonWhitelistedPoolReverts() public {
        vault.setPoolAllowed(address(pool), false);
        vm.prank(agent);
        vm.expectRevert("AegisVault: pool not allowed");
        vault.trade(address(usdt), address(wbtc), 100e6, 0, REASON);
    }

    function test_ZeroAmountReverts() public {
        vm.prank(agent);
        vm.expectRevert("AegisVault: zero amount");
        vault.trade(address(usdt), address(wbtc), 0, 0, REASON);
    }

    // ---- withdraw ----

    function test_WithdrawGoesToFixedAddress() public {
        uint256 before = usdt.balanceOf(withdraw);
        vault.withdraw(100e6);
        assertEq(usdt.balanceOf(withdraw), before + 100e6);
    }

    function test_NonOwnerCannotWithdraw() public {
        vm.prank(attacker);
        vm.expectRevert();
        vault.withdraw(100e6);
    }
}
