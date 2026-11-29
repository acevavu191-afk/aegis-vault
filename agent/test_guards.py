"""guards.py 单元测试（pytest：python -m pytest agent/test_guards.py -v）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guards import (  # noqa: E402
    daily_cap, deviation_bps, drawdown_ok, run_all_guards, seatbelt,
    signal_threshold, single_trade_cap, slippage_ok, twap_sanity, vault_state_ok,
)


def test_deviation_bps():
    assert deviation_bps(60600, 60000) == 100.0
    assert deviation_bps(60000, 60000) == 0.0
    assert deviation_bps(60000, 0) == float("inf")


def test_seatbelt_trips_over_3pct():
    ok, _ = seatbelt(63000, 60000, 300)  # 偏离 5% > 3%
    assert not ok
    ok, _ = seatbelt(61500, 60000, 300)  # 偏离 2.5% < 3%
    assert ok
    ok, _ = seatbelt(61800, 60000, 300)  # 正好 3%：边界通过
    assert ok
    ok, _ = seatbelt(0, 60000, 300)
    assert not ok


def test_signal_threshold():
    ok, _ = signal_threshold(60480, 60000, 80)  # 0.8% 正好达到阈值
    assert ok
    ok, _ = signal_threshold(60300, 60000, 80)  # 0.5% 不够
    assert not ok
    ok, _ = signal_threshold(59520, 60000, 80)  # 反向 0.8% 也算信号
    assert ok


def test_single_trade_cap():
    # 金库价值 10,000 USDT，上限 10% → 单笔最多 1,000
    ok, _ = single_trade_cap(1000_000000, 10_000_000000, 1000)
    assert ok
    ok, _ = single_trade_cap(1000_000001, 10_000_000000, 1000)
    assert not ok
    ok, _ = single_trade_cap(100, 0, 1000)
    assert not ok


def test_daily_cap():
    ok, _ = daily_cap(9000_000000, 1000_000000, 10_000_000000)
    assert ok
    ok, _ = daily_cap(9000_000000, 1000_000001, 10_000_000000)
    assert not ok


def test_slippage():
    ok, _ = slippage_ok(9900, 10000, 100)  # 刚好 1% 滑点
    assert ok
    ok, _ = slippage_ok(9899, 10000, 100)
    assert not ok
    ok, _ = slippage_ok(10000, 10000, 100)
    assert ok
    ok, _ = slippage_ok(1, 0, 100)
    assert not ok


def test_twap_sanity():
    ok, reason = twap_sanity(60000, None)
    assert ok and reason == "twap_unavailable_yet"
    ok, _ = twap_sanity(60000, 60100, 500)
    assert ok
    ok, _ = twap_sanity(66000, 60000, 500)  # 偏离 10% > 5%
    assert not ok


def test_vault_state():
    assert vault_state_ok(False, False)[0]
    assert not vault_state_ok(True, False)[0]
    assert not vault_state_ok(False, True)[0]


def test_drawdown():
    assert drawdown_ok(9600, 10000, 500)[0]      # 回撤 4% < 5%
    assert not drawdown_ok(9400, 10000, 500)[0]  # 回撤 6% > 5%
    assert drawdown_ok(0, 0, 500)[0]             # 无峰值时放行


def test_run_all_guards():
    ok, reasons = run_all_guards([(True, "a"), (True, "b")])
    assert ok and reasons == ["a", "b"]
    ok, reasons = run_all_guards([(True, "a"), (False, "b")])
    assert not ok and reasons == ["a", "b"]
