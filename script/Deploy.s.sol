// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Script.sol";
import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/utils/math/Math.sol";
import "../src/AegisVault.sol";
import "../src/MockERC20.sol";

/// @notice Minimal NonfungiblePositionManager surface used for seeding a pool.
interface INPM {
    function createAndInitializePoolIfNecessary(address token0, address token1, uint24 fee, uint160 sqrtPriceX96)
        external
        payable
        returns (address pool);

    struct MintParams {
        address token0;
        address token1;
        uint24 fee;
        int24 tickLower;
        int24 tickUpper;
        uint256 amount0Desired;
        uint256 amount1Desired;
        uint256 amount0Min;
        uint256 amount1Min;
        address recipient;
        uint256 deadline;
    }

    function mint(MintParams calldata params)
        external
        payable
        returns (uint256 tokenId, uint128 liquidity, uint256 amount0, uint256 amount1);
}

struct DeployConfig {
    address router;
    address factory;
    address npm;
    uint24 fee;
    address agent;
    address withdraw;
    uint256 maxTradeBps;
    uint256 dailyCap;
    uint256 maxDrawdownBps;
    bool mocks;
    uint256 btcPrice;
    uint256 seedUsdt;
    uint256 fundAmount;
    address usdt;
    address wbtc;
    address pool;
    string deploymentsFile;
}

/// @notice Deploy AegisVault.
///         Testnet mode (DEPLOY_MOCKS=true, default): deploys mUSDT/mWBTC,
///         creates a full-range HSKSwap pool seeded near the live BTC price,
///         funds the vault and wires the allowlists.
///         Mainnet mode (DEPLOY_MOCKS=false): uses USDT/WBTC/POOL from env;
///         no pool is created and no funding happens (owner funds manually).
/// @dev    Env vars (all except PRIVATE_KEY/ROUTER/FACTORY/NPM have defaults):
///         PRIVATE_KEY, ROUTER, FACTORY, NPM, DEPLOY_MOCKS, FEE, AGENT,
///         WITHDRAW, MAX_TRADE_BPS, DAILY_CAP, MAX_DRAWDOWN_BPS,
///         BTC_PRICE (integer USD, testnet only), SEED_USDT (raw mUSDT),
///         FUND_AMOUNT (raw mUSDT), USDT, WBTC, POOL (mainnet only),
///         DEPLOYMENTS_FILE (default deployments-testnet.json).
contract Deploy is Script {
    using Math for uint256;

    function run() external {
        uint256 pk = vm.envUint("PRIVATE_KEY");
        address deployer = vm.addr(pk);
        DeployConfig memory cfg = _readConfig();

        vm.startBroadcast(pk);
        (address usdt, address wbtc, address pool) = _deployMocks(cfg, deployer);
        if (!cfg.mocks) {
            usdt = cfg.usdt;
            wbtc = cfg.wbtc;
            pool = cfg.pool;
        }

        AegisVault vault = new AegisVault(
            usdt,
            cfg.router,
            cfg.factory,
            cfg.fee,
            cfg.agent,
            cfg.withdraw,
            cfg.maxTradeBps,
            cfg.dailyCap,
            cfg.maxDrawdownBps
        );
        vault.setTokenAllowed(wbtc, true);
        vault.setPoolAllowed(pool, true);

        if (cfg.fundAmount > 0) {
            IERC20(usdt).transfer(address(vault), cfg.fundAmount);
        }
        vm.stopBroadcast();

        console.log("deployer:", deployer);
        console.log("usdt:", usdt);
        console.log("wbtc:", wbtc);
        console.log("pool:", pool);
        console.log("vault:", address(vault));
        console.log("agent:", cfg.agent);
        console.log("withdraw:", cfg.withdraw);

        vm.writeFile(cfg.deploymentsFile, _deploymentsJson(usdt, wbtc, pool, address(vault), cfg));
        console.log("deployments written to", cfg.deploymentsFile);
    }

    function _readConfig() internal returns (DeployConfig memory cfg) {
        cfg.router = vm.envAddress("ROUTER");
        cfg.factory = vm.envAddress("FACTORY");
        cfg.npm = vm.envAddress("NPM");
        cfg.fee = uint24(vm.envOr("FEE", uint256(3000)));
        cfg.agent = vm.envOr("AGENT", vm.addr(vm.envUint("PRIVATE_KEY")));
        cfg.withdraw = vm.envOr("WITHDRAW", vm.addr(vm.envUint("PRIVATE_KEY")));
        cfg.maxTradeBps = vm.envOr("MAX_TRADE_BPS", uint256(1000));
        cfg.dailyCap = vm.envOr("DAILY_CAP", uint256(10_000e6));
        cfg.maxDrawdownBps = vm.envOr("MAX_DRAWDOWN_BPS", uint256(500));
        cfg.mocks = vm.envOr("DEPLOY_MOCKS", true);
        cfg.btcPrice = vm.envOr("BTC_PRICE", uint256(60000));
        cfg.seedUsdt = vm.envOr("SEED_USDT", uint256(300_000e6));
        cfg.fundAmount = vm.envOr("FUND_AMOUNT", uint256(0));
        cfg.deploymentsFile = vm.envOr("DEPLOYMENTS_FILE", string("deployments-testnet.json"));
        if (!cfg.mocks) {
            cfg.usdt = vm.envAddress("USDT");
            cfg.wbtc = vm.envAddress("WBTC");
            cfg.pool = vm.envAddress("POOL");
        }
    }

    function _deployMocks(DeployConfig memory cfg, address deployer)
        internal
        returns (address usdt, address wbtc, address pool)
    {
        if (!cfg.mocks) return (address(0), address(0), address(0));

        MockERC20 mUsdt = new MockERC20("Mock USDT", "mUSDT", 6);
        MockERC20 mWbtc = new MockERC20("Mock WBTC", "mWBTC", 8);
        usdt = address(mUsdt);
        wbtc = address(mWbtc);
        mUsdt.mint(deployer, 1_000_000e6);
        mWbtc.mint(deployer, 100e8);

        (address token0, address token1) = usdt < wbtc ? (usdt, wbtc) : (wbtc, usdt);
        bool token0IsUsdt = token0 == usdt;
        uint160 sqrtPriceX96 = _sqrtPriceX96(cfg.btcPrice, token0IsUsdt);
        pool = INPM(cfg.npm).createAndInitializePoolIfNecessary(token0, token1, cfg.fee, sqrtPriceX96);

        // Full-range position (-887220..887220, spacing 60): no tick math
        // needed, behaves like constant-product. Seed ~300k USDT of depth.
        uint256 amount0Desired;
        uint256 amount1Desired;
        if (token0IsUsdt) {
            amount0Desired = cfg.seedUsdt;
            amount1Desired = (cfg.seedUsdt * 100) / cfg.btcPrice; // raw mWBTC
        } else {
            amount0Desired = (cfg.seedUsdt * 100) / cfg.btcPrice; // raw mWBTC
            amount1Desired = cfg.seedUsdt;
        }
        IERC20(token0).approve(cfg.npm, amount0Desired);
        IERC20(token1).approve(cfg.npm, amount1Desired);
        _mintPosition(cfg.npm, token0, token1, cfg.fee, amount0Desired, amount1Desired, deployer);
    }

    function _mintPosition(
        address npm,
        address token0,
        address token1,
        uint24 fee,
        uint256 amount0Desired,
        uint256 amount1Desired,
        address recipient
    ) internal {
        INPM(npm)
            .mint(
                INPM.MintParams({
                    token0: token0,
                    token1: token1,
                    fee: fee,
                    tickLower: -887220,
                    tickUpper: 887220,
                    amount0Desired: amount0Desired,
                    amount1Desired: amount1Desired,
                    amount0Min: 0,
                    amount1Min: 0,
                    recipient: recipient,
                    deadline: block.timestamp + 3600
                })
            );
    }

    function _deploymentsJson(address usdt, address wbtc, address pool, address vault, DeployConfig memory cfg)
        internal
        view
        returns (string memory)
    {
        return string.concat(
            "{\n",
            '  "usdt": "',
            vm.toString(usdt),
            '",\n',
            '  "wbtc": "',
            vm.toString(wbtc),
            '",\n',
            '  "pool": "',
            vm.toString(pool),
            '",\n',
            '  "vault": "',
            vm.toString(vault),
            '",\n',
            '  "agent": "',
            vm.toString(cfg.agent),
            '",\n',
            '  "withdraw": "',
            vm.toString(cfg.withdraw),
            '",\n',
            '  "router": "',
            vm.toString(cfg.router),
            '",\n',
            '  "factory": "',
            vm.toString(cfg.factory),
            '",\n',
            '  "fee": ',
            vm.toString(cfg.fee),
            ",\n",
            '  "chainId": ',
            vm.toString(block.chainid),
            "\n",
            "}\n"
        );
    }

    /// @dev sqrtPriceX96 for 1 human WBTC = `price` human USDT.
    ///      mUSDT is 6dp, mWBTC is 8dp, so the raw ratio carries a 100x factor.
    function _sqrtPriceX96(uint256 price, bool token0IsUsdt) internal pure returns (uint160) {
        uint256 scaled;
        if (token0IsUsdt) {
            // raw WBTC per raw USDT = 100 / price
            scaled = Math.mulDiv(2 ** 192, 100, price);
        } else {
            // raw USDT per raw WBTC = price / 100
            scaled = Math.mulDiv(2 ** 192, price, 100);
        }
        return uint160(Math.sqrt(scaled));
    }
}
