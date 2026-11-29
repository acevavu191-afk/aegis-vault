"""journal.py 单元测试（pytest：python -m pytest agent/test_journal.py -v）。
含篡改测试：改动任意一条记录后 verify_chain() 必须失败。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from journal import GENESIS_PREV_HASH, append_entry, read_entries, verify_chain  # noqa: E402


def _sample(i):
    return {
        "timestamp": f"2026-11-29T00:00:0{i}Z",
        "decision": "skip",
        "reason": f"test_reason_{i}",
        "reasonHash": "0x" + "ab" * 32,
        "spot": 60000.0 + i,
        "twap": 60000.0,
        "fair": 60000.0,
        "executed": False,
        "txHash": None,
        "blockNumber": None,
    }


def test_append_and_verify(tmp_path):
    path = str(tmp_path / "journal.jsonl")
    r1 = append_entry(path, _sample(0))
    r2 = append_entry(path, _sample(1))
    assert r1["prevHash"] == GENESIS_PREV_HASH
    assert r2["prevHash"] == r1["hash"]
    assert r1["hash"] != r2["hash"]
    entries = read_entries(path)
    assert len(entries) == 2
    ok, msg = verify_chain(path)
    assert ok, msg
    assert "2 entries" in msg


def test_verify_empty_file(tmp_path):
    path = str(tmp_path / "empty.jsonl")
    Path(path).touch()
    ok, _ = verify_chain(path)
    assert ok


def test_verify_missing_file(tmp_path):
    ok, msg = verify_chain(str(tmp_path / "nope.jsonl"))
    assert ok and "0 entries" in msg


def test_tamper_middle_entry_fails(tmp_path):
    path = str(tmp_path / "journal.jsonl")
    for i in range(3):
        append_entry(path, _sample(i))
    ok, _ = verify_chain(path)
    assert ok
    # 篡改中间一条的 reason（不改 hash）
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[1])
    entry["reason"] = "tampered_reason"
    lines[1] = json.dumps(entry, sort_keys=True)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, msg = verify_chain(path)
    assert not ok, "tampered chain must fail verification"
    assert "entry 1" in msg


def test_tamper_last_entry_fails(tmp_path):
    path = str(tmp_path / "journal.jsonl")
    append_entry(path, _sample(0))
    append_entry(path, _sample(1))
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[-1])
    entry["spot"] = 1.0
    lines[-1] = json.dumps(entry, sort_keys=True)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, _ = verify_chain(path)
    assert not ok


def test_delete_entry_breaks_chain(tmp_path):
    path = str(tmp_path / "journal.jsonl")
    for i in range(3):
        append_entry(path, _sample(i))
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    Path(path).write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    ok, _ = verify_chain(path)
    assert not ok


def test_read_limit(tmp_path):
    path = str(tmp_path / "journal.jsonl")
    for i in range(5):
        append_entry(path, _sample(i % 10))
    assert len(read_entries(path, limit=2)) == 2
    assert read_entries(path, limit=2)[-1]["reason"] == "test_reason_4"
