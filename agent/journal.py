"""Aegis Vault 哈希链 JSONL 日志（append-only）。

每条记录字段（task-brief §3.3 要求）：
  timestamp, decision, reason, reasonHash, spot, twap, fair,
  executed, txHash, blockNumber
再加链式字段：
  prevHash —— 上一条的 hash（创世条为 64 个 0）
  hash     —— sha256(prevHash + 本条规范 JSON)

规范 JSON = json.dumps(除 hash 外的全部字段, sort_keys=True, separators=(",", ":"))。
任何一条被改动，verify_chain() 都会失败（hash 对不上，或 prevHash 断链）。

注意：reasonHash 是 keccak256(reason 文本) 的 hex（与链上 TradeExecuted
事件里的 reasonHash 同一个值），由 main.py 算好传进来；本模块不算它，
只负责把整条记录串进哈希链。
"""

import hashlib
import json
import os

GENESIS_PREV_HASH = "0" * 64


def _canonical(entry_without_hash: dict) -> str:
    """规范 JSON：键排序、紧凑分隔符，保证同一内容每次序列化结果相同。"""
    return json.dumps(entry_without_hash, sort_keys=True, separators=(",", ":"))


def _entry_hash(prev_hash: str, entry_without_hash: dict) -> str:
    payload = prev_hash + _canonical(entry_without_hash)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _last_hash(path: str) -> str:
    """读文件最后一条的 hash；文件不存在或为空时返回创世 prevHash。"""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return GENESIS_PREV_HASH
    last = None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                last = line
    if last is None:
        return GENESIS_PREV_HASH
    return json.loads(last)["hash"]


def append_entry(path: str, entry: dict) -> dict:
    """追加一条记录，返回写盘后的完整记录（含 prevHash 与 hash）。

    entry 必须包含除 prevHash / hash 之外的全部字段；本函数不修改入参。
    """
    prev_hash = _last_hash(path)
    record = dict(entry)
    record["prevHash"] = prev_hash
    record["hash"] = _entry_hash(prev_hash, record)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
    return record


def read_entries(path: str, limit: int | None = None) -> list[dict]:
    """按写入顺序读出全部记录；limit 非空时只返回最后 limit 条。"""
    if not os.path.exists(path):
        return []
    entries = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    if limit is not None:
        return entries[-limit:]
    return entries


def verify_chain(path: str) -> tuple[bool, str]:
    """逐条重算整条链。返回 (ok, message)；ok 为 False 时 message 说明断点。"""
    entries = read_entries(path)
    prev_hash = GENESIS_PREV_HASH
    for i, entry in enumerate(entries):
        if entry.get("prevHash") != prev_hash:
            return False, f"entry {i}: prevHash mismatch (chain broken)"
        record = {k: v for k, v in entry.items() if k != "hash"}
        expected = _entry_hash(entry["prevHash"], record)
        if entry.get("hash") != expected:
            return False, f"entry {i}: hash mismatch (tampered)"
        prev_hash = entry["hash"]
    return True, f"chain ok: {len(entries)} entries verified"
