"""Aegis Vault Agent 主循环（每 POLL_SECONDS 秒一轮）。

一轮的顺序（task-brief §3.3）：
  1. 读 HSKSwap 池子 slot0 现价 + 5 分钟 TWAP（observe 失败则用现价代替，
     记 twap_unavailable_yet）。
  2. 从 Gate.io 公开 API 拿 BTC 公允价（不用 key）。
  3. 安全带：池价偏离公允价超 SEATBELT_BPS（默认 300 = 3%）则跳过。
  4. 确定性守卫先过一遍（金库状态、TWAP 平稳、信号阈值），不过直接跳过，不问模型。
  5. 守卫通过后问 DeepSeek（trade/skip + 书面理由）。
  6. 模型决定后守卫再验一遍（单笔上限、单日上限、滑点、回撤、安全带复核），
     有一票否决权；通过才调 vault.trade() 执行。
  7. 每一次决策（成交与否）都写进哈希链 JSONL 日志；成交后核对链上
     TradeExecuted 事件的 reasonHash 与日志一致。

用法：
  python -m agent.main --rounds 3 --dry-run   # 只读不交易，跑 3 轮退出
  python -m agent.main --rounds 1             # 交易模式跑 1 轮
  python agent/main.py --rounds 10            # 同上（直接跑文件亦可）

环境变量见 .env.example。DeepSeek 不可用时记 llm_unavailable 并跳过交易
（降级模式：守卫 + 日志照常工作）。
"""

import argparse
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from web3 import Web3

# 让 `python agent/main.py` 与 `python -m agent.main` 都能找到同目录模块。
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import guards  # noqa: E402
from agent.journal import append_entry  # noqa: E402
from agent.llm import LLMAvailableError, decide  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
UA_HEADERS = {
    # web3 7.x drops its own default headers when request_kwargs carries
    # "headers", so Content-Type must be set here explicitly — without it
    # the HSK RPC answers 415 Unsupported Media Type. (Verified 2026-11-29.)
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
}
GATEIO_TICKERS_URL = "https://api.gateio.ws/api/v4/spot/tickers"

ERC20_ABI = json.loads(
    '[{"constant":true,"inputs":[{"name":"a","type":"address"}],"name":"balanceOf",'
    '"outputs":[{"name":"","type":"uint256"}],"type":"function"},'
    '{"constant":true,"inputs":[],"name":"decimals","outputs":[{"name":"","type":"uint8"}],"type":"function"},'
    '{"constant":true,"inputs":[],"name":"symbol","outputs":[{"name":"","type":"string"}],"type":"function"}]'
)

POOL_ABI = json.loads(
    '[{"inputs":[],"name":"slot0","outputs":[{"name":"sqrtPriceX96","type":"uint160"},'
    '{"name":"tick","type":"int24"},{"name":"observationIndex","type":"uint16"},'
    '{"name":"observationCardinality","type":"uint16"},{"name":"observationCardinalityNext","type":"uint16"},'
    '{"name":"feeProtocol","type":"uint8"},{"name":"unlocked","type":"bool"}],"type":"function"},'
    '{"inputs":[],"name":"token0","outputs":[{"name":"","type":"address"}],"type":"function"},'
    '{"inputs":[],"name":"token1","outputs":[{"name":"","type":"address"}],"type":"function"},'
    '{"inputs":[{"name":"secondsAgos","type":"uint32[]"}], "name":"observe",'
    '"outputs":[{"name":"tickCumulatives","type":"int56[]"},'
    '{"name":"secondsPerLiquidityCumulativeX128","type":"uint160[]"}],"type":"function"}]'
)

# Uniswap V3 QuoterV2 — quoteExactInputSingle takes ONE struct tuple:
#   (address tokenIn, address tokenOut, uint256 amountIn, uint24 fee,
#    uint160 sqrtPriceLimitX96)
# NOTE: amountIn comes BEFORE fee in the struct, and it is a single tuple
# param — the 5-separate-args form does not exist and reverts on-chain
# (verified by the parent on the HSK testnet fork, 2026-11-29).
# The quoter is only used to cross-check the slot0-based expected output;
# if it is unconfigured or the call fails, the agent falls back to slot0 math.
QUOTER_ABI = json.loads(
    '[{"inputs":[{"components":[{"name":"tokenIn","type":"address"},'
    '{"name":"tokenOut","type":"address"},{"name":"amountIn","type":"uint256"},'
    '{"name":"fee","type":"uint24"},{"name":"sqrtPriceLimitX96","type":"uint160"}],'
    '"name":"params","type":"tuple"}], "name":"quoteExactInputSingle",'
    '"outputs":[{"name":"amountOut","type":"uint256"},'
    '{"name":"sqrtPriceX96After","type":"uint160"},'
    '{"name":"initializedTicksCrossed","type":"uint32"},'
    '{"name":"gasEstimate","type":"uint256"}],'
    '"stateMutability":"nonpayable","type":"function"}]'
)


def load_config():
    """读 .env + 环境变量，返回配置 dict（不含任何密钥的打印）。"""
    load_dotenv(REPO_ROOT / ".env")
    load_dotenv()
    cfg = {
        "rpc_url": os.environ.get("RPC_URL", "https://testnet.hsk.xyz"),
        "chain_id": int(os.environ.get("CHAIN_ID", "133")),
        "vault": os.environ.get("VAULT_ADDRESS", ""),
        "pool": os.environ.get("POOL_ADDRESS", ""),
        "usdt": os.environ.get("USDT_ADDRESS", ""),
        "wbtc": os.environ.get("WBTC_ADDRESS", ""),
        "router": os.environ.get("ROUTER_ADDRESS", ""),
        "quoter": os.environ.get("QUOTER_ADDRESS", ""),
        "agent_key": os.environ.get("AGENT_PRIVATE_KEY", ""),
        "gateio_pair": os.environ.get("GATEIO_PAIR", "BTC_USDT"),
        "poll_seconds": int(os.environ.get("POLL_SECONDS", "30")),
        "max_slippage_bps": int(os.environ.get("MAX_SLIPPAGE_BPS", "100")),
        "signal_threshold_bps": int(os.environ.get("SIGNAL_THRESHOLD_BPS", "80")),
        "seatbelt_bps": int(os.environ.get("SEATBELT_BPS", "300")),
        "journal_path": os.environ.get("JOURNAL_PATH", str(REPO_ROOT / "journal" / "aegis-journal.jsonl")),
    }
    return cfg


def connect(rpc_url: str) -> Web3:
    """连 HSK 链。沙箱出口代理会挡 urllib 默认 UA，所以用 requests 风格的 UA。"""
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"headers": UA_HEADERS}))
    if not w3.is_connected():
        raise RuntimeError(f"cannot connect to RPC {rpc_url}")
    return w3


def load_vault_abi() -> list:
    path = REPO_ROOT / "out" / "AegisVault.sol" / "AegisVault.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)["abi"]


def price_from_sqrt(sqrt_price_x96: int, token0_is_usdt: bool, dec_factor: float) -> float:
    """sqrtPriceX96 → 1 WBTC 值多少 USDT（人类单位）。

    dec_factor = 10 ** (wbtc_decimals - usdt_decimals)，测试网 mUSDT 6dp /
    mWBTC 8dp 时为 100。sqrtPrice 是 raw token 比率的平方根，所以要先
    把小数位因子折进去。
    """
    ratio = (sqrt_price_x96 / (2 ** 96)) ** 2  # raw token1 per raw token0
    if token0_is_usdt:
        return dec_factor / ratio  # token1 是 WBTC：USDT/WBTC = 因子 / 比率
    return ratio * dec_factor  # token1 是 USDT：USDT/WBTC = 比率 × 因子


def price_from_tick(tick: float, token0_is_usdt: bool, dec_factor: float) -> float:
    """V3 tick → 1 WBTC 值多少 USDT（人类单位）。raw 比率 = 1.0001 ** tick。"""
    ratio = 1.0001 ** tick
    if token0_is_usdt:
        return dec_factor / ratio
    return ratio * dec_factor


def read_pool(w3: Web3, pool_addr: str, usdt_addr: str, wbtc_addr: str,
              usdt_dec: int = 6, wbtc_dec: int = 8):
    """读池子现价与 5 分钟 TWAP。返回 (spot, twap, twap_available)。

    TWAP 用 pool.observe([300, 0]) 的累计 tick 差；新池子观测历史不足
    会 revert，此时 twap=None 并记 twap_unavailable_yet（由守卫放行并标注）。
    """
    pool = w3.eth.contract(address=Web3.to_checksum_address(pool_addr), abi=POOL_ABI)
    sqrt_price_x96, _, _, _, _, _, _ = pool.functions.slot0().call()
    token0 = pool.functions.token0().call()
    token0_is_usdt = token0.lower() == usdt_addr.lower()
    dec_factor = float(10 ** (wbtc_dec - usdt_dec))
    spot = price_from_sqrt(sqrt_price_x96, token0_is_usdt, dec_factor)
    twap = None
    twap_available = False
    try:
        tick_cums, _ = pool.functions.observe([300, 0]).call()
        avg_tick = (tick_cums[1] - tick_cums[0]) / 300.0
        twap = price_from_tick(avg_tick, token0_is_usdt, dec_factor)
        twap_available = True
    except Exception as exc:  # 新池子观测历史不足等：回退到现价
        print(f"[pool] TWAP unavailable, falling back to spot: twap_unavailable_yet ({exc})", flush=True)
    return spot, twap, twap_available


def gateio_fair_price(pair: str = "BTC_USDT") -> float:
    """Gate.io 公开行情：GET /spot/tickers?currency_pair=BTC_USDT，取 last。"""
    resp = requests.get(GATEIO_TICKERS_URL, params={"currency_pair": pair},
                        headers=UA_HEADERS, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    tickers = data if isinstance(data, list) else [data]
    for t in tickers:
        if t.get("currency_pair") == pair and t.get("last"):
            return float(t["last"])
    raise RuntimeError(f"Gate.io: no ticker for {pair}: {str(data)[:200]}")


def read_vault_state(vault) -> dict:
    """一次读齐主循环需要的金库视图。"""
    return {
        "value_raw": vault.functions.currentValue().call(),
        "peak_raw": vault.functions.peakValue().call(),
        "daily_spent_raw": vault.functions.dailySpent().call(),
        "daily_cap_raw": vault.functions.dailyCap().call(),
        "max_trade_bps": vault.functions.maxTradeBps().call(),
        "max_drawdown_bps": vault.functions.maxDrawdownBps().call(),
        "frozen": vault.functions.frozen().call(),
        "paused": vault.functions.paused().call(),
        "agent": vault.functions.agent().call(),
    }


def quote_exact_input_single(w3: Web3, quoter_addr: str, token_in: str, token_out: str,
                             amount_in: int, fee: int = 3000):
    """用 QuoterV2 预估一笔 exact-input swap 的 amountOut。

    调用形式是单个 struct 元组 (tokenIn, tokenOut, amountIn, fee,
    sqrtPriceLimitX96)——amountIn 在 fee 之前。返回 int，或调用失败时返回 None
    （调用方回退到 slot0 现价换算）。
    """
    quoter = w3.eth.contract(address=Web3.to_checksum_address(quoter_addr), abi=QUOTER_ABI)
    params = (Web3.to_checksum_address(token_in), Web3.to_checksum_address(token_out),
              int(amount_in), int(fee), 0)
    amount_out, _, _, _ = quoter.functions.quoteExactInputSingle(params).call()
    return int(amount_out)


def compute_trade(amount_usdt_human: float, side: str, spot: float,
                  usdt_dec: int = 6, wbtc_dec: int = 8):
    """按池价把 USDT 金额换算成 amountIn / expectedOut（均为 raw 单位）。

    买（USDT→WBTC）：amountIn 为 raw USDT；
    卖（WBTC→USDT）：amountIn 为 raw WBTC。
    """
    if side == "buy":
        amount_in = int(amount_usdt_human * (10 ** usdt_dec))
        expected_out = int(amount_in * (10 ** (wbtc_dec - usdt_dec)) / spot)
    else:
        amount_in = int(amount_usdt_human / spot * (10 ** wbtc_dec))
        expected_out = int(amount_in * spot / (10 ** (wbtc_dec - usdt_dec)))
    return amount_in, expected_out


def execute_trade(w3: Web3, vault, cfg: dict, token_in: str, token_out: str,
                  amount_in: int, min_amount_out: int, reason_hash_hex: str) -> dict:
    """调 vault.trade() 并等回执，核对 TradeExecuted 事件的 reasonHash。

    返回 {"tx_hash": str, "block_number": int, "amount_out": int}。
    交易 revert 或事件对不上时抛 RuntimeError。
    """
    account = w3.eth.account.from_key(cfg["agent_key"])
    reason_bytes = bytes.fromhex(reason_hash_hex.removeprefix("0x"))
    fn = vault.functions.trade(
        Web3.to_checksum_address(token_in), Web3.to_checksum_address(token_out),
        amount_in, min_amount_out, reason_bytes)
    # Gas margin: eth_estimateGas can UNDERSHOOT the real cost on this fork.
    # Observed 2026-11-29: an estimate of 257,568 ran out of gas in the real
    # tx (trace: OOG in the post-trade valuation), while the same call with a
    # 400,000 limit succeeded using 236,561 gas. The gap is likely the pool
    # writing a new observation checkpoint when the mined block's timestamp
    # advances past the estimator's pending-block timestamp. A 25% margin
    # covers it; never send a tx with the bare estimate.
    estimated = fn.estimate_gas({"from": account.address})
    gas_limit = int(estimated * 1.25)
    tx = fn.build_transaction({
        "from": account.address,
        "nonce": w3.eth.get_transaction_count(account.address),
        "gas": gas_limit,
        "gasPrice": w3.eth.gas_price,
        "chainId": cfg["chain_id"],
    })
    signed = account.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=180)
    if receipt["status"] != 1:
        raise RuntimeError(f"trade tx reverted: {tx_hash.hex()}")
    events = vault.events.TradeExecuted().process_receipt(receipt)
    if not events:
        raise RuntimeError(f"no TradeExecuted event in {tx_hash.hex()}")
    ev = events[0]["args"]
    if ev["reasonHash"].hex() != reason_hash_hex.removeprefix("0x"):
        raise RuntimeError(
            f"reasonHash mismatch: on-chain {ev['reasonHash'].hex()} != journal {reason_hash_hex}")
    return {"tx_hash": tx_hash.hex(), "block_number": receipt["blockNumber"],
            "amount_out": ev["amountOut"]}


def journal_skip(cfg, reason, spot, twap, fair, extra=None):
    """写一条 skip 决策进日志并打印。返回写盘后的记录。"""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "decision": "skip",
        "reason": reason,
        "reasonHash": "0x" + Web3.keccak(text=reason).hex(),
        "spot": spot, "twap": twap, "fair": fair,
        "executed": False, "txHash": None, "blockNumber": None,
    }
    if extra:
        entry.update(extra)
    record = append_entry(cfg["journal_path"], entry)
    print(f"[journal] skip: {reason} (entry {record['hash'][:12]}…)", flush=True)
    return record


def run_round(w3: Web3, vault, cfg: dict, dry_run: bool, round_no: int):
    """跑一轮：读数 → 守卫 → LLM → 复核守卫 →（可能）执行 → 记日志。"""
    print(f"\n=== round {round_no} ===", flush=True)
    try:
        state = read_vault_state(vault)
    except Exception as exc:
        print(f"[vault] read failed: {exc}", flush=True)
        return journal_skip(cfg, "vault_read_failed", None, None, None)

    value_human = state["value_raw"] / 1e6
    peak_human = state["peak_raw"] / 1e6
    daily_spent_human = state["daily_spent_raw"] / 1e6
    daily_cap_human = state["daily_cap_raw"] / 1e6
    max_trade_human = value_human * state["max_trade_bps"] / 10000
    daily_remaining_human = max(daily_cap_human - daily_spent_human, 0.0)
    print(f"[vault] value={value_human:.2f} peak={peak_human:.2f} "
          f"dailySpent={daily_spent_human:.2f}/{daily_cap_human:.2f} "
          f"frozen={state['frozen']} paused={state['paused']}", flush=True)

    try:
        spot, twap, twap_available = read_pool(w3, cfg["pool"], cfg["usdt"], cfg["wbtc"])
    except Exception as exc:
        print(f"[pool] read failed: {exc}", flush=True)
        return journal_skip(cfg, "pool_read_failed", None, None, None)
    try:
        fair = gateio_fair_price(cfg["gateio_pair"])
    except Exception as exc:
        print(f"[gateio] fair price failed: {exc}", flush=True)
        return journal_skip(cfg, "fair_price_failed", spot, twap, None)
    print(f"[market] spot={spot:.2f} twap={twap if twap is not None else 'n/a'} "
          f"fair={fair:.2f} dev={guards.deviation_bps(spot, fair):.0f}bps "
          f"twap_available={twap_available}", flush=True)

    # ---- 第一遍确定性守卫（不过直接跳过，不问模型）----
    pre_checks = [
        guards.vault_state_ok(state["frozen"], state["paused"]),
        guards.seatbelt(spot, fair, cfg["seatbelt_bps"]),
        guards.twap_sanity(spot, twap),
        guards.signal_threshold(spot, fair, cfg["signal_threshold_bps"]),
    ]
    ok, reasons = guards.run_all_guards(pre_checks)
    if not ok:
        failed = [r for (p, r) in pre_checks if not p]
        return journal_skip(cfg, f"guard_blocked:{';'.join(failed)}", spot, twap, fair)
    print(f"[guards] pre-check passed: {reasons}", flush=True)

    # ---- 问 DeepSeek ----
    market = {
        "spot": spot, "twap": twap, "fair": fair,
        "dev_bps": guards.deviation_bps(spot, fair),
        "threshold_bps": cfg["signal_threshold_bps"],
        "vault_value_usdt": value_human,
        "max_trade_usdt": max_trade_human,
        "daily_remaining_usdt": daily_remaining_human,
    }
    try:
        decision = decide(market)
    except LLMAvailableError as exc:
        print(f"[llm] llm_unavailable: {exc}", flush=True)
        return journal_skip(cfg, "llm_unavailable", spot, twap, fair)
    print(f"[llm] {decision}", flush=True)
    if decision["action"] == "skip":
        return journal_skip(cfg, decision["reason"], spot, twap, fair,
                            extra={"side": None, "amountUsdt": None})

    # ---- 交易：金额夹紧到限额内，再跑一遍最终否决守卫 ----
    amount = decision.get("amountUsdt")
    if amount is None or amount <= 0:
        return journal_skip(cfg, "llm_no_amount", spot, twap, fair,
                            extra={"side": decision.get("side"), "amountUsdt": None})
    amount = min(float(amount), max_trade_human, daily_remaining_human)
    if amount <= 0:
        return journal_skip(cfg, "guard_blocked:no_trade_room", spot, twap, fair,
                            extra={"side": decision.get("side"), "amountUsdt": 0})
    side = decision["side"]
    token_in = cfg["usdt"] if side == "buy" else cfg["wbtc"]
    token_out = cfg["wbtc"] if side == "buy" else cfg["usdt"]
    amount_in, expected_out = compute_trade(amount, side, spot)
    expected_source = "slot0"
    if cfg.get("quoter"):
        try:
            quoted = quote_exact_input_single(w3, cfg["quoter"], token_in, token_out, amount_in)
            if quoted and quoted > 0:
                expected_out = quoted
                expected_source = "quoter"
        except Exception as exc:
            print(f"[quoter] quote failed, falling back to slot0 math: {exc}", flush=True)
    print(f"[trade] {side} {amount:.2f} USDT amountIn={amount_in} "
          f"expectedOut={expected_out} (via {expected_source})", flush=True)
    min_amount_out = expected_out * (10000 - cfg["max_slippage_bps"]) // 10000

    post_checks = [
        guards.seatbelt(spot, fair, cfg["seatbelt_bps"]),
        guards.signal_threshold(spot, fair, cfg["signal_threshold_bps"]),
        guards.single_trade_cap(int(amount * 1e6), state["value_raw"], state["max_trade_bps"]),
        guards.daily_cap(state["daily_spent_raw"], int(amount * 1e6), state["daily_cap_raw"]),
        guards.slippage_ok(min_amount_out, expected_out, cfg["max_slippage_bps"]),
        guards.drawdown_ok(state["value_raw"], state["peak_raw"], state["max_drawdown_bps"]),
    ]
    ok, reasons = guards.run_all_guards(post_checks)
    if not ok:
        failed = [r for (p, r) in post_checks if not p]
        return journal_skip(cfg, f"guard_veto:{';'.join(failed)}", spot, twap, fair,
                            extra={"side": side, "amountUsdt": amount})
    print(f"[guards] final veto passed: {reasons}", flush=True)

    reason = decision["reason"]
    reason_hash_hex = "0x" + Web3.keccak(text=reason).hex()
    if dry_run:
        print(f"[dry-run] would trade {side} {amount:.2f} USDT "
              f"(amountIn={amount_in}, minOut={min_amount_out}) reasonHash={reason_hash_hex}",
              flush=True)
        record = append_entry(cfg["journal_path"], {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "decision": "trade", "reason": reason, "reasonHash": reason_hash_hex,
            "spot": spot, "twap": twap, "fair": fair,
            "executed": False, "txHash": None, "blockNumber": None,
            "side": side, "amountUsdt": amount, "dryRun": True,
        })
        print(f"[journal] dry-run trade logged (entry {record['hash'][:12]}…)", flush=True)
        return record

    try:
        result = execute_trade(w3, vault, cfg, token_in, token_out,
                               amount_in, min_amount_out, reason_hash_hex)
    except Exception as exc:
        print(f"[trade] execution failed: {exc}", flush=True)
        return append_entry(cfg["journal_path"], {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "decision": "trade", "reason": f"tx_failed:{exc}"[:200],
            "reasonHash": reason_hash_hex,
            "spot": spot, "twap": twap, "fair": fair,
            "executed": False, "txHash": None, "blockNumber": None,
            "side": side, "amountUsdt": amount,
        })
    print(f"[trade] executed: tx={result['tx_hash']} block={result['block_number']} "
          f"amountOut={result['amount_out']}", flush=True)
    return append_entry(cfg["journal_path"], {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "decision": "trade", "reason": reason, "reasonHash": reason_hash_hex,
        "spot": spot, "twap": twap, "fair": fair,
        "executed": True, "txHash": result["tx_hash"], "blockNumber": result["block_number"],
        "side": side, "amountUsdt": amount,
    })


def main():
    parser = argparse.ArgumentParser(description="Aegis Vault agent loop")
    parser.add_argument("--rounds", type=int, default=None,
                        help="run N rounds then exit (default: run forever)")
    parser.add_argument("--dry-run", action="store_true",
                        help="read-only: log decisions, never send a transaction")
    args = parser.parse_args()

    cfg = load_config()
    for key in ("vault", "pool", "usdt", "wbtc"):
        if not cfg[key]:
            raise SystemExit(f"missing {key.upper()}_ADDRESS in .env (see .env.example)")
    if not args.dry_run and not cfg["agent_key"]:
        raise SystemExit("missing AGENT_PRIVATE_KEY in .env (or use --dry-run)")

    w3 = connect(cfg["rpc_url"])
    print(f"[agent] connected: chainId={w3.eth.chain_id} (expect {cfg['chain_id']})", flush=True)
    vault = w3.eth.contract(address=Web3.to_checksum_address(cfg["vault"]), abi=load_vault_abi())
    print(f"[agent] vault={cfg['vault']} pool={cfg['pool']} "
          f"dry_run={args.dry_run} rounds={args.rounds or 'infinite'}", flush=True)

    round_no = 0
    while args.rounds is None or round_no < args.rounds:
        round_no += 1
        try:
            run_round(w3, vault, cfg, args.dry_run, round_no)
        except Exception as exc:  # 单轮异常不杀死整个循环
            print(f"[round {round_no}] unexpected error: {exc}", flush=True)
        if args.rounds is None or round_no < args.rounds:
            time.sleep(cfg["poll_seconds"])
    print(f"[agent] done after {round_no} round(s).", flush=True)


if __name__ == "__main__":
    main()
