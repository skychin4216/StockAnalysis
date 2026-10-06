"""实盘/模拟持仓与交易记录（core.records）。

现有记录分散在两处：
  - 实盘交易流水：data/_trade_orders.jsonl(.enc)   （加密落盘，密钥在本地）
  - 选股记忆/复盘账本：smalltools/_records/
      (_pick_ledger.jsonl / _pick_reviews.json / _selfreview_report.json)
本层提供统一读取入口，供 core.review / exe 直接调用。
"""
from __future__ import annotations

import json
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(_ROOT, "data")
RECORDS = os.path.join(_ROOT, "smalltools", "_records")


def trade_ledger_path(encrypted: bool = False) -> str:
    return os.path.join(DATA, "_trade_orders.jsonl" + (".enc" if encrypted else ""))


def review_records_dir() -> str:
    return RECORDS


def read_trade_ledger(encrypted: bool = False, master_key=None):
    """读取交易流水。

    返回 (rows, status)：
      - 明文版：逐行解析 JSON → (list, "ok")
      - 加密版：无 master_key 时返回 (None, "encrypted")，调用方用本地密钥解密后回灌
      - 文件缺失：([], "missing")
    """
    path = trade_ledger_path(encrypted)
    if not os.path.exists(path):
        return ([], "missing")
    if encrypted:
        return (None, "encrypted")
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    pass
    return (rows, "ok")


# ── 对齐 auto_trader 真实产物（量化持仓仓库 / 模拟盘账户）──
def quant_holdings_path():
    """auto_trader 量化持仓仓库（主账户等价物）。"""
    return os.path.join(_ROOT, "data", "_quant_holdings.json")


def read_quant_holdings():
    p = quant_holdings_path()
    if not os.path.exists(p):
        return ([], "missing")
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return (data, "ok")
    except Exception as e:  # noqa: BLE001
        return (None, "error:%s" % e)


def paper_account_path():
    return os.path.join(_ROOT, "data", "_paper_account.json")


def read_paper_account():
    p = paper_account_path()
    if not os.path.exists(p):
        return ({}, "missing")
    try:
        with open(p, encoding="utf-8") as f:
            return (json.load(f), "ok")
    except Exception as e:  # noqa: BLE001
        return ({}, "error:%s" % e)
