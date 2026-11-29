"""Aegis Vault 确定性守卫层（纯函数，可单元测试）。

所有守卫只做算术判断，不读链、不调网络、不做任何交易。
每个守卫返回 (passed, reason)：passed 为 True 表示通过，
reason 是给日志 / 看板看的短字符串（英文 snake_case，便于检索）。
基点（bps）：10000 bps = 100%。
"""

# 默认阈值（main.py 会用环境变量覆盖这些默认值）
DEFAULT_SEATBELT_BPS = 300          # 池价偏离公允价超 3% 则拒绝
DEFAULT_SIGNAL_THRESHOLD_BPS = 80   # 偏离约 0.8% 才考虑交易
DEFAULT_MAX_SLIPPAGE_BPS = 100      # 滑点上限 1%
DEFAULT_TWAP_MAX_DEV_BPS = 500      # TWAP 与现价偏离超 5% 视为异常


def deviation_bps(spot: float, fair: float) -> float:
    """现价相对公允价的偏离（基点，恒为正）。fair <= 0 时返回无穷大。"""
    if fair <= 0:
        return float("inf")
    return abs(spot - fair) / fair * 10000.0


def seatbelt(spot: float, fair: float, max_bps: int = DEFAULT_SEATBELT_BPS):
    """Chainlink 式安全带：池价偏离公允价超过 max_bps 则拒绝交易。"""
    if spot <= 0 or fair <= 0:
        return False, "seatbelt_bad_price"
    dev = deviation_bps(spot, fair)
    if dev > max_bps:
        return False, f"seatbelt_tripped_dev_{dev:.0f}bps"
    return True, f"seatbelt_ok_dev_{dev:.0f}bps"


def signal_threshold(spot: float, fair: float, threshold_bps: int = DEFAULT_SIGNAL_THRESHOLD_BPS):
    """信号阈值：偏离小于阈值不做（池子来回手续费约 0.60%，小偏离不值得做）。"""
    if spot <= 0 or fair <= 0:
        return False, "signal_bad_price"
    dev = deviation_bps(spot, fair)
    if dev < threshold_bps:
        return False, f"signal_too_small_dev_{dev:.0f}bps"
    return True, f"signal_ok_dev_{dev:.0f}bps"


def single_trade_cap(amount_usdt_value: int, vault_value: int, max_trade_bps: int):
    """单笔上限：amount 的 USDT 价值不得超过金库当前价值的 max_trade_bps。"""
    if vault_value <= 0:
        return False, "cap_zero_vault_value"
    if amount_usdt_value <= 0:
        return False, "cap_zero_amount"
    if amount_usdt_value * 10000 > vault_value * max_trade_bps:
        return False, "single_trade_cap_exceeded"
    return True, "single_trade_cap_ok"


def daily_cap(daily_spent: int, amount_usdt_value: int, cap: int):
    """单日上限：当日已用 + 本笔不得超过 dailyCap（raw USDT）。"""
    if amount_usdt_value < 0 or daily_spent < 0:
        return False, "daily_cap_bad_input"
    if daily_spent + amount_usdt_value > cap:
        return False, "daily_cap_exceeded"
    return True, "daily_cap_ok"


def slippage_ok(min_amount_out: int, expected_amount_out: int, max_slippage_bps: int = DEFAULT_MAX_SLIPPAGE_BPS):
    """滑点校验：minAmountOut 不得低于预期成交量的 (10000 - max_slippage_bps)/10000。"""
    if expected_amount_out <= 0:
        return False, "slippage_zero_expected"
    if min_amount_out < expected_amount_out * (10000 - max_slippage_bps) // 10000:
        return False, "slippage_too_high"
    return True, "slippage_ok"


def twap_sanity(spot: float, twap, max_dev_bps: int = DEFAULT_TWAP_MAX_DEV_BPS):
    """TWAP 平稳性：TWAP 与现价偏离过大视为异常；TWAP 不可用时放行并标注。"""
    if twap is None:
        return True, "twap_unavailable_yet"
    if spot <= 0 or twap <= 0:
        return False, "twap_bad_price"
    dev = abs(spot - twap) / twap * 10000.0
    if dev > max_dev_bps:
        return False, f"twap_unstable_dev_{dev:.0f}bps"
    return True, f"twap_ok_dev_{dev:.0f}bps"


def vault_state_ok(frozen: bool, paused: bool):
    """金库状态：冻结或暂停时一律不交易。"""
    if paused:
        return False, "vault_paused"
    if frozen:
        return False, "vault_frozen"
    return True, "vault_state_ok"


def drawdown_ok(value: int, peak: int, max_drawdown_bps: int):
    """回撤检查：当前净值低于峰值 (10000 - max_drawdown_bps)/10000 即将冻结。"""
    if peak <= 0:
        return True, "drawdown_no_peak_yet"
    if value * 10000 < peak * (10000 - max_drawdown_bps):
        return False, "drawdown_breached"
    return True, "drawdown_ok"


def run_all_guards(checks):
    """把一组 (passed, reason) 结果汇总：全部通过才算通过。

    checks: list[(bool, str)]。返回 (passed, reasons)，reasons 为全部 reason 的列表。
    """
    reasons = [reason for _, reason in checks]
    passed = all(ok for ok, _ in checks)
    return passed, reasons
