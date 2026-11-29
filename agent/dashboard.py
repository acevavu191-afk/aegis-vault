"""Aegis Vault 看板与聊天（FastAPI + 单个静态 HTML 页）。

端点：
  GET  /                看板页
  GET  /api/status      金库仓位 / 净值 / 限额 / 冻结状态 + 最新一条日志
  GET  /api/journal?limit=50   最新日志（倒序）
  POST /api/chat {"question": "..."}  问仓位 / 问上一笔决策理由

聊天规则（task-brief §3.4）：
  - 问仓位、问决策理由：用本地状态回答；DeepSeek 可用时可用来组织解释，
    不可用时只用本地状态回答。
  - 想改限额：绝不直接改链上限额。只返回说明 + 一份待签交易预览
    （preview 对象），改限额必须由 owner 用钱包签名后才上链。
"""

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.journal import read_entries  # noqa: E402
from agent.main import (  # noqa: E402
    ERC20_ABI, connect, gateio_fair_price, load_config, load_vault_abi, read_pool,
)
from agent.llm import explain  # noqa: E402

try:
    from fastapi import FastAPI, Query
    from fastapi.responses import FileResponse, JSONResponse
    from web3 import Web3
except ImportError:  # 只在没装 fastapi/web3 时也能 import 本模块做轻量测试
    FastAPI = None

STATIC_DIR = Path(__file__).resolve().parent / "static"
LIMIT_WORDS = ("cap", "limit", "max_trade", "daily_cap", "drawdown", "threshold",
               "seatbelt", "slippage", "限额", "上限", "改", "调", "设置", "提高", "降低")

app = FastAPI(title="Aegis Vault Dashboard") if FastAPI else None


def _cfg():
    return load_config()


def _vault_and_w3(cfg):
    w3 = connect(cfg["rpc_url"])
    vault = w3.eth.contract(address=Web3.to_checksum_address(cfg["vault"]), abi=load_vault_abi())
    return w3, vault


def _token_balance(w3, token_addr, holder):
    token = w3.eth.contract(address=Web3.to_checksum_address(token_addr), abi=ERC20_ABI)
    return token.functions.balanceOf(Web3.to_checksum_address(holder)).call()


def get_status(cfg=None):
    """读金库链上状态 + 最新日志，返回给 /api/status 的 dict。"""
    cfg = cfg or _cfg()
    w3, vault = _vault_and_w3(cfg)
    usdt_raw = _token_balance(w3, cfg["usdt"], cfg["vault"])
    wbtc_raw = _token_balance(w3, cfg["wbtc"], cfg["vault"])
    spot = twap = fair = None
    try:
        spot, twap, _ = read_pool(w3, cfg["pool"], cfg["usdt"], cfg["wbtc"])
    except Exception:
        pass
    try:
        fair = gateio_fair_price(cfg["gateio_pair"])
    except Exception:
        pass
    entries = read_entries(cfg["journal_path"], limit=1)
    return {
        "vault": cfg["vault"],
        "chainId": w3.eth.chain_id,
        "usdtBalance": usdt_raw,
        "usdtBalanceHuman": usdt_raw / 1e6,
        "wbtcBalance": wbtc_raw,
        "wbtcBalanceHuman": wbtc_raw / 1e8,
        "currentValue": vault.functions.currentValue().call(),
        "currentValueHuman": vault.functions.currentValue().call() / 1e6,
        "peakValue": vault.functions.peakValue().call(),
        "peakValueHuman": vault.functions.peakValue().call() / 1e6,
        "dailySpent": vault.functions.dailySpent().call(),
        "dailySpentHuman": vault.functions.dailySpent().call() / 1e6,
        "dailyCap": vault.functions.dailyCap().call(),
        "dailyCapHuman": vault.functions.dailyCap().call() / 1e6,
        "maxTradeBps": vault.functions.maxTradeBps().call(),
        "maxDrawdownBps": vault.functions.maxDrawdownBps().call(),
        "frozen": vault.functions.frozen().call(),
        "paused": vault.functions.paused().call(),
        "agent": vault.functions.agent().call(),
        "spot": spot,
        "twap": twap,
        "fair": fair,
        "lastDecision": entries[-1] if entries else None,
    }


def _looks_like_limit_change(question: str) -> bool:
    q = question.lower()
    has_limit_word = any(w in q for w in LIMIT_WORDS)
    has_change_word = any(w in q for w in
                          ("change", "set", "update", "raise", "lower", "increase",
                           "decrease", "改", "调", "设置", "提高", "降低", "调高", "调低"))
    return has_limit_word and has_change_word


def _parse_limit_preview(question: str):
    """从问题里抠出想改的限额数字（只做预览，不上链）。返回 dict，可能为空。"""
    preview = {}
    m = re.search(r"(?:max_?trade|单笔|single)[^\d]{0,20}(\d+(?:\.\d+)?)\s*(%|bps|基点)?", question, re.I)
    if m:
        preview["maxTradeBps"] = m.group(1) + (m.group(2) or "")
    m = re.search(r"(?:daily_?cap|单日|daily)[^\d]{0,20}(\d+(?:\.\d+)?)", question, re.I)
    if m:
        preview["dailyCap"] = m.group(1)
    m = re.search(r"(?:drawdown|max_?drawdown|回撤)[^\d]{0,20}(\d+(?:\.\d+)?)\s*(%|bps|基点)?", question, re.I)
    if m:
        preview["maxDrawdownBps"] = m.group(1) + (m.group(2) or "")
    return preview


def answer_chat(question: str, cfg=None) -> dict:
    """回答聊天问题。返回 {"answer": str, "applied": False, "preview": ...|None}。"""
    cfg = cfg or _cfg()
    if _looks_like_limit_change(question):
        preview = _parse_limit_preview(question)
        return {
            "answer": ("Limit changes cannot be applied from chat. They need an "
                       "owner-signed transaction (vault.setCaps). Here is only a "
                       "preview of what you asked for — nothing was changed on-chain."),
            "applied": False,
            "preview": preview or None,
            "previewNote": "Owner must sign vault.setCaps(maxTradeBps, dailyCap, "
                           "maxDrawdownBps) with their wallet to apply this.",
        }
    # 本地状态回答（DeepSeek 不可用时也走这条路）。
    try:
        status = get_status(cfg)
    except Exception as exc:
        return {"answer": f"Cannot read vault state right now: {exc}", "applied": False, "preview": None}
    last = status.get("lastDecision") or {}
    local_context = {
        "value_usdt": status["currentValueHuman"],
        "peak_usdt": status["peakValueHuman"],
        "usdt_balance": status["usdtBalanceHuman"],
        "wbtc_balance": status["wbtcBalanceHuman"],
        "frozen": status["frozen"],
        "paused": status["paused"],
        "last_decision": last.get("decision"),
        "last_reason": last.get("reason"),
    }
    local_answer = (
        f"Vault value {status['currentValueHuman']:.2f} USDT "
        f"(peak {status['peakValueHuman']:.2f}), "
        f"holdings {status['usdtBalanceHuman']:.2f} USDT + "
        f"{status['wbtcBalanceHuman']:.8f} WBTC, "
        f"daily spent {status['dailySpentHuman']:.2f}/{status['dailyCapHuman']:.2f} USDT, "
        f"frozen={status['frozen']}, paused={status['paused']}. "
        f"Last decision: {last.get('decision')} — {last.get('reason')}."
    )
    q = question.lower()
    if any(w in q for w in ("position", "仓位", "balance", "余额", "value", "净值", "hold")):
        return {"answer": local_answer, "applied": False, "preview": None}
    if any(w in q for w in ("why", "reason", "为什么", "理由", "last", "上一笔", "上一次")):
        answer = (f"Last decision was '{last.get('decision')}' because: {last.get('reason')}. "
                  f"Spot {status.get('spot')}, TWAP {status.get('twap')}, "
                  f"fair {status.get('fair')}.")
        return {"answer": answer, "applied": False, "preview": None}
    # 其他问题：DeepSeek 可用时让它用本地状态解释，否则返回本地状态摘要。
    llm_answer = explain(question, local_context)
    if llm_answer:
        return {"answer": llm_answer, "applied": False, "preview": None}
    return {"answer": local_answer, "applied": False, "preview": None}


if app is not None:
    @app.get("/")
    def index():
        index_file = STATIC_DIR / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return JSONResponse({"error": "dashboard static page missing"})

    @app.get("/api/status")
    def api_status():
        try:
            return get_status()
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    @app.get("/api/journal")
    def api_journal(limit: int = Query(50, ge=1, le=500)):
        cfg = _cfg()
        entries = read_entries(cfg["journal_path"], limit=limit)
        return list(reversed(entries))

    @app.post("/api/chat")
    def api_chat(payload: dict):
        question = str(payload.get("question") or "").strip()
        if not question:
            return JSONResponse({"error": "empty question"}, status_code=400)
        return answer_chat(question)


def main():
    import uvicorn
    cfg = _cfg()
    port = int(os.environ.get("DASHBOARD_PORT", cfg.get("dashboard_port", 8000)))
    print(f"[dashboard] http://127.0.0.1:{port}  (vault {cfg['vault']})", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
