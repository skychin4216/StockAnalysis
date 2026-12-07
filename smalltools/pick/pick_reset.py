# -*- coding: utf-8 -*-
"""清空「今日」选股记录 / QMT 信号（2026-12-07 用户需求）。

为什么需要：中午试验轮、强制演练推出来的候选与模拟单会污染当天台账和胜率统计，
但历史台账不能删。本脚本只动**当日**数据，改之前全部备份到
`tmp/pick_reset_<时间戳>/`，随时可还原。

清空范围（--apply）：
  A 选股记录
    1. `data/push_latest.json` 的 `items.picks.rows` → []（header 保留）
    2. `data/selection_records/engine_live/pick_round_ledger.jsonl` 删今日行
    3. `data/round_tables/` 今日 CSV 移入备份目录
  B QMT 信号（--qmt）
    4. `data/qmt_bridge/orders.json` 清空未消费单（write_orders([])，live/token 保留）
    5. `data/qmt_bridge/fills.json` 删今日 SENT/DEAL/FAILED/ERROR/REJECTED
       （BLOCKED 默认保留：它是诊断信息、不是有效信号；--all-fills 才清）
    6. `data/qmt_bridge/sim_positions.json` positions → {}
    7. `data/_records/_auto_orders_state.json` sent → []（允许同日重新推）
    8. `data/qmt_bridge/cancel_orders.json` → 空

用法：
  python smalltools/pick/pick_reset.py --dry                  # 只看会动什么
  python smalltools/pick/pick_reset.py --apply                # 只清选股记录
  python smalltools/pick/pick_reset.py --apply --qmt          # 同时清 QMT 信号
  python smalltools/pick/pick_reset.py --apply --qmt --all-fills
"""
from __future__ import print_function

import json
import os
import shutil
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

BR = os.path.join(ROOT, "data", "qmt_bridge")
PUSH = os.path.join(ROOT, "data", "push_latest.json")
LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live",
                      "pick_round_ledger.jsonl")
ROUND_TABLES = os.path.join(ROOT, "data", "round_tables")
STATE = os.path.join(ROOT, "data", "_records", "_auto_orders_state.json")
TODAY = time.strftime("%Y-%m-%d")
STAMP = time.strftime("%Y%m%d_%H%M%S")
BACKUP = os.path.join(ROOT, "tmp", "pick_reset_" + STAMP)

SIGNAL_STATUS = {"SENT", "DEAL", "FAILED", "ERROR", "REJECTED", "ACCEPTED"}


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def _dump(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _backup(p):
    """复制到备份目录（保留相对 data/ 的层级，便于对比还原）。"""
    if not os.path.isfile(p):
        return ""
    rel = os.path.relpath(p, os.path.join(ROOT, "data"))
    dst = os.path.join(BACKUP, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(p, dst)
    return dst


def reset_picks(dry=True):
    """清今日选股记录（push_latest.picks / 轮次台账 / round_tables 当日 CSV）。"""
    todo = []
    # 1) push_latest items.picks.rows
    doc = _load(PUSH, {})
    sec = ((doc.get("items") or {}).get("picks") or {}) if isinstance(doc, dict) else {}
    rows = sec.get("rows") or []
    if rows:
        todo.append("push_latest: 清 %d 行候选（asof=%s）" % (len(rows), doc.get("asof")))
    # 2) 轮次台账今日行
    keep_lines, drop_lines = [], 0
    if os.path.isfile(LEDGER):
        with open(LEDGER, encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    keep_lines.append(line)
                    continue
                if str(d.get("ts") or "")[:10] == TODAY:
                    drop_lines += 1
                else:
                    keep_lines.append(line)
    if drop_lines:
        todo.append("pick_round_ledger: 删今日 %d 行" % drop_lines)
    # 3) round_tables 今日 CSV
    csvs = []
    if os.path.isdir(ROUND_TABLES):
        for name in os.listdir(ROUND_TABLES):
            if name.endswith(".csv") and name.startswith(TODAY.replace("-", "")):
                csvs.append(name)
    if csvs:
        todo.append("round_tables: 归档今日 %d 个 CSV" % len(csvs))
    if not todo:
        print("[pick_reset] 今日选股记录已是空的，无需清理")
        return 0
    print("[pick_reset] 选股记录待清：")
    for t in todo:
        print("  - " + t)
    if dry:
        return len(todo)
    os.makedirs(BACKUP, exist_ok=True)
    if rows:
        _backup(PUSH)
        sec["rows"] = []
        sec["note"] = "已按用户要求清空今日选股记录（%s）" % STAMP
        doc.setdefault("items", {})["picks"] = sec
        _dump(PUSH, doc)
    if drop_lines and keep_lines is not None:
        _backup(LEDGER)
        with open(LEDGER, "w", encoding="utf-8") as f:
            f.writelines(keep_lines)
    for name in csvs:
        src = os.path.join(ROUND_TABLES, name)
        dst = os.path.join(BACKUP, "round_tables", name)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
    print("[pick_reset] ✓ 选股记录已清（备份 %s）" % BACKUP)
    return len(todo)


def reset_qmt(dry=True, all_fills=False):
    """清今日 QMT 信号（orders / fills 今日有效回执 / sim_positions / 去重 state）。"""
    todo = []
    od = _load(os.path.join(BR, "orders.json"), {})
    pend = [o for o in (od.get("orders") or []) if not o.get("consumed")]
    if pend:
        todo.append("orders.json: 清 %d 笔未消费" % len(pend))
    fl = _load(os.path.join(BR, "fills.json"), {}).get("fills") or []
    keep_f, drop_f = [], 0
    for x in fl:
        same_day = str(x.get("ts") or "")[:10] == TODAY
        hit = same_day and (all_fills or str(x.get("status") or "") in SIGNAL_STATUS)
        if hit:
            drop_f += 1
        else:
            keep_f.append(x)
    if drop_f:
        todo.append("fills.json: 删今日 %d 条有效回执" % drop_f)
    sp = _load(os.path.join(BR, "sim_positions.json"), {})
    if sp.get("positions"):
        todo.append("sim_positions.json: 清 %d 只模拟持仓" % len(sp["positions"]))
    st = _load(STATE, {})
    if st.get("sent"):
        todo.append("auto_orders_state: 重置当日 sent %d 只" % len(st["sent"]))
    if not todo:
        print("[pick_reset] 今日 QMT 信号已是空的，无需清理")
        return 0
    print("[pick_reset] QMT 信号待清：")
    for t in todo:
        print("  - " + t)
    if dry:
        return len(todo)
    os.makedirs(BACKUP, exist_ok=True)
    # orders：走官方出口（保留 live/token 语义，清空指令）
    if pend:
        _backup(os.path.join(BR, "orders.json"))
        try:
            from qmt import qmt_inner_config as QC
            QC.write_orders([], meta={"source": "pick_reset", "sim": True,
                                      "reason": "用户清空今日 QMT 信号"}, live=True)
            QC.write_cancels([str(o.get("id") or "") for o in pend])
        except Exception as e:  # noqa: BLE001
            print("[pick_reset] ! orders 清空失败：%s" % str(e)[:100])
    if drop_f:
        _backup(os.path.join(BR, "fills.json"))
        _dump(os.path.join(BR, "fills.json"), {"fills": keep_f})
    if sp.get("positions"):
        _backup(os.path.join(BR, "sim_positions.json"))
        sp["positions"] = {}
        _dump(os.path.join(BR, "sim_positions.json"), sp)
    if st.get("sent"):
        _backup(STATE)
        st["date"] = TODAY
        st["sent"] = []
        _dump(STATE, st)
    print("[pick_reset] ✓ QMT 信号已清（备份 %s）" % BACKUP)
    return len(todo)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="清空今日选股记录 / QMT 信号")
    ap.add_argument("--apply", action="store_true", help="真正执行（默认 dry-run）")
    ap.add_argument("--dry", action="store_true",
                    help="只预览（默认即预览，显式写出更直观）")
    ap.add_argument("--qmt", action="store_true", help="同时清 QMT 信号")
    ap.add_argument("--all-fills", action="store_true",
                    help="连 BLOCKED 等今日全部回执一起清（默认只清有效信号）")
    a = ap.parse_args()
    dry = not a.apply
    print("=== pick_reset %s｜今日=%s ===" % ("DRY-RUN" if dry else "APPLY", TODAY))
    n1 = reset_picks(dry=dry)
    n2 = reset_qmt(dry=dry, all_fills=a.all_fills) if a.qmt else 0
    if dry:
        print("[pick_reset] 以上为预览；确认后加 --apply%s" % (" --qmt" if not a.qmt else ""))
    return 0 if (n1 or n2 or not a.apply) else 0


if __name__ == "__main__":
    sys.exit(main())
