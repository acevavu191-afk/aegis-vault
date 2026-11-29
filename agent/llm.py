"""DeepSeek 决策客户端（两条路径，环境变量优先）。

路径 (a)：环境变量 DEEPSEEK_API_KEY 已设置 → 直接调
    https://api.deepseek.com/chat/completions（model deepseek-chat，
    temperature 0.2，max_tokens 300）。
路径 (b)：否则调 DEEPSEEK_CLI 指向的 CLI（默认 custom.deepseek 连接器的
    deepseek.py），用法：
    chat --model deepseek-chat --prompt "..." --system "..."
         --temperature 0.2 --max-tokens 300
    CLI 输出 = 助手文本 + 一行 ---usage--- + usage JSON；只解析助手文本。

返回：{"action": "trade"|"skip", "side": "buy"|"sell"|None,
       "amountUsdt": float|None, "reason": str}
解析失败 → {"action": "skip", ..., "reason": "llm_unparseable"}。
key 与 CLI 都不可用（或调用失败）→ 抛 LLMAvailableError，
主循环捕获后记 llm_unavailable 并跳过本轮交易（降级模式）。

安全：本模块绝不把 key 写进文件、日志或文档；key 只从环境变量读，
只出现在发往 api.deepseek.com 的请求头里。
"""

import json
import os
import re
import subprocess
import sys

import requests

DEFAULT_CLI = "/home/hatch/workspace/custom-connectors/custom.deepseek/bin/deepseek.py"
API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"
TEMPERATURE = 0.2
MAX_TOKENS = 300

SYSTEM_PROMPT = (
    "You are a risk-averse trading advisor for Aegis Vault, a vault that "
    "holds USDT and may swap to WBTC. Reply ONLY with one JSON object: "
    '{"action":"trade"|"skip","side":"buy"|"sell"|null,'
    '"amountUsdt":number|null,"reason":"short reason"}. '
    "Trade only when the pool price deviates from the fair price by more "
    "than the threshold and the trade reverts toward fair value. "
    "Never invent prices. Keep the reason under 20 words."
)


class LLMAvailableError(Exception):
    """DeepSeek 两条路径都不可用（无 key 且 CLI 失败/不存在）。"""


def build_prompt(market: dict) -> str:
    """把市场数据压成几十个 token 的短提示词。market 字段见 decide()。"""
    twap = market.get("twap")
    twap_s = f"{twap:.2f}" if twap else "n/a"
    return (
        f"spot={market['spot']:.2f} twap5m={twap_s} fair={market['fair']:.2f} "
        f"dev_bps={market['dev_bps']:.0f} threshold_bps={market['threshold_bps']} "
        f"vault_value_usdt={market['vault_value_usdt']:.2f} "
        f"max_trade_usdt={market['max_trade_usdt']:.2f} "
        f"daily_remaining_usdt={market['daily_remaining_usdt']:.2f}. "
        f"Decide trade or skip. amountUsdt must be <= max_trade_usdt."
    )


def _parse_reply(text: str) -> dict:
    """从助手文本里解析 JSON；失败则返回 llm_unparseable 的 skip。"""
    if not text:
        return {"action": "skip", "side": None, "amountUsdt": None, "reason": "llm_unparseable"}
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return {"action": "skip", "side": None, "amountUsdt": None, "reason": "llm_unparseable"}
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {"action": "skip", "side": None, "amountUsdt": None, "reason": "llm_unparseable"}
    action = data.get("action")
    if action not in ("trade", "skip"):
        return {"action": "skip", "side": None, "amountUsdt": None, "reason": "llm_unparseable"}
    side = data.get("side")
    if action == "trade" and side not in ("buy", "sell"):
        return {"action": "skip", "side": None, "amountUsdt": None, "reason": "llm_unparseable"}
    amount = data.get("amountUsdt")
    try:
        amount = float(amount) if amount is not None else None
    except (TypeError, ValueError):
        amount = None
    reason = str(data.get("reason") or "llm_no_reason")[:200]
    return {"action": action, "side": side if action == "trade" else None,
            "amountUsdt": amount, "reason": reason}


def _call_api(api_key: str, prompt: str) -> str:
    """路径 (a)：直接调 DeepSeek API。HTTP/解析失败时抛错，由上层转降级。"""
    resp = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": MODEL,
              "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                           {"role": "user", "content": prompt}],
              "temperature": TEMPERATURE, "max_tokens": MAX_TOKENS, "stream": False},
        timeout=90,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _call_cli(cli_path: str, prompt: str) -> str:
    """路径 (b)：调本地 CLI；输出为 助手文本 + ---usage--- + usage JSON。"""
    if not cli_path or not os.path.exists(cli_path):
        raise LLMAvailableError(f"deepseek CLI not found: {cli_path}")
    if cli_path.endswith(".py"):
        cmd = [sys.executable, cli_path]
    else:
        cmd = [cli_path]
    cmd += ["chat", "--model", MODEL, "--prompt", prompt, "--system", SYSTEM_PROMPT,
            "--temperature", str(TEMPERATURE), "--max-tokens", str(MAX_TOKENS)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise LLMAvailableError(f"deepseek CLI failed: {exc}") from exc
    if proc.returncode != 0:
        raise LLMAvailableError(f"deepseek CLI exit {proc.returncode}: {proc.stderr[:200]}")
    # 助手文本在 ---usage--- 之前；usage JSON 不需要解析。
    return proc.stdout.split("---usage---")[0].strip()


def decide(market: dict, api_key: str | None = None, cli_path: str | None = None) -> dict:
    """问 DeepSeek 一次，返回解析后的决策 dict。

    api_key / cli_path 不传时从环境变量读（DEEPSEEK_API_KEY / DEEPSEEK_CLI）。
    两条路径都不可用 → 抛 LLMAvailableError。
    """
    prompt = build_prompt(market)
    key = api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "")
    cli = cli_path if cli_path is not None else os.environ.get("DEEPSEEK_CLI", DEFAULT_CLI)
    if key:
        try:
            return _parse_reply(_call_api(key, prompt))
        except Exception as exc:
            raise LLMAvailableError(f"deepseek API call failed: {exc}") from exc
    return _parse_reply(_call_cli(cli, prompt))


def explain(question: str, context: dict, api_key: str | None = None,
            cli_path: str | None = None) -> str | None:
    """看板聊天用的解释调用：只解释本地状态，不做交易决策。

    DeepSeek 不可用时返回 None（调用方改用本地状态回答）。
    """
    prompt = (
        f"Vault state: value_usdt={context.get('value_usdt')}, "
        f"peak_usdt={context.get('peak_usdt')}, "
        f"usdt_balance={context.get('usdt_balance')}, "
        f"wbtc_balance={context.get('wbtc_balance')}, "
        f"frozen={context.get('frozen')}, paused={context.get('paused')}, "
        f"last_decision={context.get('last_decision')}, "
        f"last_reason={context.get('last_reason')}. "
        f"Question: {question} Answer briefly in the user's language."
    )
    key = api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "")
    cli = cli_path if cli_path is not None else os.environ.get("DEEPSEEK_CLI", DEFAULT_CLI)
    try:
        if key:
            text = _call_api(key, prompt)
        else:
            text = _call_cli(cli, prompt)
    except Exception:
        return None
    return text.strip()[:1000] or None
