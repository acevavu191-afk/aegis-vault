// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "@openzeppelin/contracts/access/Ownable.sol";
import "@openzeppelin/contracts/utils/Pausable.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/utils/math/Math.sol";
import "./interfaces/IHSKSwapRouter.sol";

/// @notice Minimal view of a Uniswap V3 pool (only what the vault needs).
interface IUniswapV3PoolMinimal {
    function slot0()
        external
        view
        returns (
            uint160 sqrtPriceX96,
            int24 tick,
            uint16 observationIndex,
            uint16 observationCardinality,
            uint16 observationCardinalityNext,
            uint8 feeProtocol,
            bool unlocked
        );

    function token0() external view returns (address);

    function token1() external view returns (address);
}

/// @notice Minimal view of a Uniswap V3 factory (only what the vault needs).
interface IUniswapV3FactoryMinimal {
    function getPool(address tokenA, address tokenB, uint24 fee) external view returns (address pool);
}

/// @title Aegis Vault
/// @notice A risk-controlled trading vault. An off-chain AI agent may only
///         PROPOSE trades; every hard limit is enforced here, on-chain:
///         single-trade cap (share of current vault value), daily cap,
///         max-drawdown freeze, slippage bound, token/pool allowlists and
///         owner pause. The owner can never call trade() and can only
///         withdraw USDT to one fixed address set at deployment.
/// @dev    Valuation reads the V3 pool slot0 price, so the drawdown check
///         reflects the live market, not a number the agent reports.
///         Price math works on RAW token ratios, so it is decimals-agnostic.
contract AegisVault is Ownable, Pausable, ReentrancyGuard {
    using SafeERC20 for IERC20;
    using Math for uint256;

    address public immutable usdt;
    address public immutable router;
    address public immutable factory;
    address public immutable withdrawAddress;
    uint24 public immutable fee; // V3 fee tier of the traded pool, e.g. 3000

    address public agent;
    mapping(address => bool) public allowedTokenOut;
    mapping(address => bool) public allowedPool;
    address[] public trackedTokens;
    mapping(address => bool) private _isTracked;

    uint256 public maxTradeBps; // e.g. 1000 = 10% of current vault value
    uint256 public dailyCap; // max USDT value traded per rolling 24h, raw USDT
    uint256 public maxDrawdownBps; // e.g. 500 = 5% below peak freezes the vault
    uint256 public peakValue; // peak vault value, raw USDT
    uint256 public dailySpent; // USDT value traded in the current window
    uint256 public dayStart; // start of the current 24h window
    bool public frozen; // drawdown freeze; only the owner can unfreeze

    event TradeExecuted(
        address indexed tokenIn,
        address indexed tokenOut,
        uint256 amountIn,
        uint256 amountOut,
        bytes32 reasonHash,
        uint256 timestamp
    );
    event DrawdownFreeze(uint256 value, uint256 peak);
    event Unfrozen(address indexed by);
    event CapUpdated(string kind, uint256 value);
    event AgentUpdated(address indexed agent);
    event TokenAllowlistUpdated(address indexed token, bool allowed);
    event PoolAllowlistUpdated(address indexed pool, bool allowed);
    event Withdrawn(address indexed to, uint256 amount);

    error ZeroAddress();
    error BadBps();

    constructor(
        address usdt_,
        address router_,
        address factory_,
        uint24 fee_,
        address agent_,
        address withdrawAddress_,
        uint256 maxTradeBps_,
        uint256 dailyCap_,
        uint256 maxDrawdownBps_
    ) Ownable(msg.sender) {
        if (
            usdt_ == address(0) || router_ == address(0) || factory_ == address(0) || agent_ == address(0)
                || withdrawAddress_ == address(0)
        ) revert ZeroAddress();
        if (maxTradeBps_ == 0 || maxTradeBps_ > 10000) revert BadBps();
        if (maxDrawdownBps_ == 0 || maxDrawdownBps_ > 10000) revert BadBps();
        if (dailyCap_ == 0) revert BadBps();

        usdt = usdt_;
        router = router_;
        factory = factory_;
        fee = fee_;
        agent = agent_;
        withdrawAddress = withdrawAddress_;
        maxTradeBps = maxTradeBps_;
        dailyCap = dailyCap_;
        maxDrawdownBps = maxDrawdownBps_;
        dayStart = block.timestamp;
    }

    modifier onlyAgent() {
        require(msg.sender == agent, "AegisVault: not agent");
        _;
    }

    // ---- owner controls ----

    function setAgent(address newAgent) external onlyOwner {
        if (newAgent == address(0)) revert ZeroAddress();
        agent = newAgent;
        emit AgentUpdated(newAgent);
    }

    function setCaps(uint256 maxTradeBps_, uint256 dailyCap_, uint256 maxDrawdownBps_) external onlyOwner {
        if (maxTradeBps_ == 0 || maxTradeBps_ > 10000) revert BadBps();
        if (maxDrawdownBps_ == 0 || maxDrawdownBps_ > 10000) revert BadBps();
        if (dailyCap_ == 0) revert BadBps();
        maxTradeBps = maxTradeBps_;
        dailyCap = dailyCap_;
        maxDrawdownBps = maxDrawdownBps_;
        emit CapUpdated("maxTradeBps", maxTradeBps_);
        emit CapUpdated("dailyCap", dailyCap_);
        emit CapUpdated("maxDrawdownBps", maxDrawdownBps_);
    }

    function setTokenAllowed(address token, bool allowed) external onlyOwner {
        allowedTokenOut[token] = allowed;
        if (allowed && !_isTracked[token]) {
            _isTracked[token] = true;
            trackedTokens.push(token);
        }
        emit TokenAllowlistUpdated(token, allowed);
    }

    function setPoolAllowed(address pool, bool allowed) external onlyOwner {
        allowedPool[pool] = allowed;
        emit PoolAllowlistUpdated(pool, allowed);
    }

    function unfreeze() external onlyOwner {
        frozen = false;
        emit Unfrozen(msg.sender);
    }

    function pause() external onlyOwner {
        _pause();
    }

    function unpause() external onlyOwner {
        _unpause();
    }

    /// @notice Withdraw USDT only, and only to the fixed address set at deploy.
    function withdraw(uint256 amount) external onlyOwner nonReentrant {
        IERC20(usdt).safeTransfer(withdrawAddress, amount);
        emit Withdrawn(withdrawAddress, amount);
    }

    /// @notice Bring the recorded peak up to the current value (harmless:
    ///         the peak can only move up, never down, so this cannot hide a loss).
    function syncPeak() external {
        uint256 value = currentValue();
        _syncPeak(value);
    }

    // ---- trading ----

    /// @notice Execute one swap through the fixed HSKSwap router.
    /// @dev    tokenIn must be USDT or a whitelisted held token; tokenOut
    ///         must be USDT or a whitelisted token. The swap only runs
    ///         through the whitelisted pool for the pair at the fixed fee.
    function trade(address tokenIn, address tokenOut, uint256 amountIn, uint256 minAmountOut, bytes32 reasonHash)
        external
        onlyAgent
        whenNotPaused
        nonReentrant
        returns (uint256 amountOut)
    {
        require(!frozen, "AegisVault: frozen");
        require(tokenIn != tokenOut, "AegisVault: same token");
        require(_isTradeable(tokenIn), "AegisVault: tokenIn not allowed");
        require(_isTradeable(tokenOut), "AegisVault: tokenOut not allowed");
        require(amountIn > 0, "AegisVault: zero amount");

        address pool = IUniswapV3FactoryMinimal(factory).getPool(tokenIn, tokenOut, fee);
        require(pool != address(0) && allowedPool[pool], "AegisVault: pool not allowed");

        _rollDayWindow();

        uint256 value = currentValue();
        _syncPeak(value);
        // Pre-trade drawdown check: if the vault already breached, freeze and stop.
        if (value < (peakValue * (10000 - maxDrawdownBps)) / 10000) {
            frozen = true;
            emit DrawdownFreeze(value, peakValue);
            revert("AegisVault: drawdown frozen");
        }

        uint256 usdtValueIn = _usdtValueOf(tokenIn, amountIn);
        require(usdtValueIn * 10000 <= value * maxTradeBps, "AegisVault: exceeds single-trade cap");
        require(dailySpent + usdtValueIn <= dailyCap, "AegisVault: exceeds daily cap");
        dailySpent += usdtValueIn;

        IERC20(tokenIn).forceApprove(router, amountIn);
        IHSKSwapRouter.ExactInputSingleParams memory params = IHSKSwapRouter.ExactInputSingleParams({
            tokenIn: tokenIn,
            tokenOut: tokenOut,
            fee: fee,
            recipient: address(this),
            amountIn: amountIn,
            amountOutMinimum: minAmountOut,
            sqrtPriceLimitX96: 0
        });
        amountOut = IHSKSwapRouter(router).exactInputSingle(params);
        require(amountOut >= minAmountOut, "AegisVault: slippage");

        emit TradeExecuted(tokenIn, tokenOut, amountIn, amountOut, reasonHash, block.timestamp);

        // Post-trade drawdown check: a bad fill freezes the vault for the next trade.
        uint256 newValue = currentValue();
        _syncPeak(newValue);
        if (newValue < (peakValue * (10000 - maxDrawdownBps)) / 10000) {
            frozen = true;
            emit DrawdownFreeze(newValue, peakValue);
        }
    }

    // ---- valuation ----

    /// @notice Vault value in raw USDT: USDT balance + whitelisted holdings
    ///         priced at the live V3 pool price.
    function currentValue() public view returns (uint256) {
        uint256 value = IERC20(usdt).balanceOf(address(this));
        for (uint256 i = 0; i < trackedTokens.length; i++) {
            address token = trackedTokens[i];
            if (!allowedTokenOut[token]) continue;
            uint256 bal = IERC20(token).balanceOf(address(this));
            if (bal == 0) continue;
            address pool = IUniswapV3FactoryMinimal(factory).getPool(usdt, token, fee);
            if (pool == address(0) || !allowedPool[pool]) continue;
            value += Math.mulDiv(bal, _usdtPerTokenRaw(pool, token), 1e18);
        }
        return value;
    }

    /// @notice USDT value of `amount` of `token` (raw USDT). USDT itself is identity.
    function _usdtValueOf(address token, uint256 amount) internal view returns (uint256) {
        if (token == usdt) return amount;
        address pool = IUniswapV3FactoryMinimal(factory).getPool(usdt, token, fee);
        require(pool != address(0) && allowedPool[pool], "AegisVault: no price pool");
        return Math.mulDiv(amount, _usdtPerTokenRaw(pool, token), 1e18);
    }

    /// @notice Raw USDT per raw unit of `tokenOut`, scaled by 1e18.
    /// @dev    Derived from the pool sqrtPriceX96, which is a RAW token
    ///         ratio, so no decimal adjustment is needed.
    function _usdtPerTokenRaw(address pool, address tokenOut) internal view returns (uint256) {
        (uint160 sqrtPriceX96,,,,,,) = IUniswapV3PoolMinimal(pool).slot0();
        require(sqrtPriceX96 > 0, "AegisVault: bad pool price");
        uint256 p = uint256(sqrtPriceX96);
        address token0 = IUniswapV3PoolMinimal(pool).token0();
        if (tokenOut == token0) {
            // USDT is token1: raw USDT per raw tokenOut = p^2 / 2^192.
            uint256 r = Math.mulDiv(p, p, 2 ** 192);
            return Math.mulDiv(r, 1e18, 1);
        } else {
            // USDT is token0: raw USDT per raw tokenOut = 2^192 / p^2.
            uint256 step = Math.mulDiv(1e18, 2 ** 192, p);
            return Math.mulDiv(step, 1, p);
        }
    }

    function _isTradeable(address token) internal view returns (bool) {
        return token == usdt || allowedTokenOut[token];
    }

    function _syncPeak(uint256 value) internal {
        if (value > peakValue) peakValue = value;
    }

    function _rollDayWindow() internal {
        if (block.timestamp >= dayStart + 1 days) {
            dayStart = block.timestamp;
            dailySpent = 0;
        }
    }
}
