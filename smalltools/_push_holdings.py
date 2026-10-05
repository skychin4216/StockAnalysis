# -*- coding: utf-8 -*-
"""实仓一键推送 → APK「股票」Tab（2026-09-23 用户需求 ③）。

## 为什么单独成脚本

盘段推送（`_publish_candidates`）只在固定时刻表跑，实仓段随选股轮一起发；
用户希望在**实仓页 / 对话里随时**把当前实仓按「与选股**同一套列**」推一次。

列口径**完全复用** `_publish_candidates`：
  `_TABLE_HEAD` + `_unified_cells` + `_annotate_contracts` + `_annotate_fundamentals`
→ 主力 / 机构股 / 国家队 / PE静 / PB / 营收% / 净利% / ROE% / PEG / 距60日高 /
  今日 / 所属ETF / 趋势图谱 / 星后形态 / RSI / SAR / MACD / OBV / KDJ / BOLL /
  均线粘合 / 换手 / 量比 / VOL / 趋势图 / 合同市值 / 备注 —— 全部填写，
  与选股推送逐列对齐（APK 端可点行看详情、长按复制）。

用法：
  python _push_holdings.py          # 构造并推送到 APK「股票」Tab（COS 中继）
  python _push_holdings.py --dry    # 只打印，不推送（自检用）
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

import _publish_candidates as P  # noqa: E402

HOLDINGS_JSON = os.path.join(ROOT, "data", "_holdings.json")


def _relay_rows_payload(sections, files=None):
    """把统一表段转成 APK 原生渲染的结构化 payload。

    原实现在 `_publish_candidates._relay_rows_payload`，随 _publish_candidates 重构被移除；
    这里本地恢复（self-contained），避免 _push_holdings 依赖已删除的符号。
    归一用 `_table_csv.normalize`（统一段 rows + 自定义段 header/body 两种形态都处理）。
    """
    try:
        import _table_csv as tcsv
        secs = tcsv.normalize(sections or [], P._TABLE_HEAD)
    except Exception as e:  # noqa: BLE001
        print("  → 表格段归一失败（回退原始 rows）: %s" % e)
        secs = []
        for s in (sections or []):
            rows = s.get("rows") or []
            if rows:
                secs.append((s.get("title") or "",
                             list(s.get("header") or P._TABLE_HEAD),
                             [list(r) for r in rows]))
    out = []
    for title, header, rows in secs:
        if not rows:
            continue
        out.append({
            "title": title,
            "header": [str(h) for h in (header or [])],
            "rows": [[str(c) if c is not None else "" for c in r] for r in rows],
        })
    return {"header": list(P._TABLE_HEAD), "sections": out, "files": files or []}


def _store_key(code6):
    return ("sh" if code6[:1] in ("5", "6", "9") else "sz") + code6


def _snaps_of(store, code6):
    """kline_store 每票 = {name, snaps[], src}；不在池返回 []。"""
    ent = store.get(_store_key(code6))
    if isinstance(ent, dict):
        return ent.get("snaps") or []
    return ent or []


def build_sections():
    """读 data/_holdings.json → 与选股统一口径的一段表。无持仓返回 []。"""
    if not os.path.isfile(HOLDINGS_JSON):
        return []
    try:
        with open(HOLDINGS_JSON, encoding="utf-8") as f:
            hold = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(hold, list) or not hold:
        return []

    try:
        import _kline_store as ks
        store = ks.load_store()
    except Exception as e:  # noqa: BLE001
        print("[warn] kline_store 不可用（技术列将显示 —）: %s" % e)
        store = {}

    rows = []
    for h in hold:
        code6 = str(h.get("code") or "")[-6:]
        if not code6 or not code6.isdigit():
            continue
        # 2026-09-25：跳过 qty=0 的僵尸条目（历史观察名单遗留，并非真实持仓）
        try:
            if float(h.get("qty") or 0) <= 0:
                continue
        except (TypeError, ValueError):
            continue
        snaps = _snaps_of(store, code6)
        # 备注格：持仓数量 + 成本（用户要「成本 / 持仓」信息在表内可见）
        # 字段名兼容：_holdings.json 用 qty/avg；APK 侧镜像可能用 quantity/avg_buy_price
        qty = h.get("qty") if h.get("qty") is not None else h.get("quantity")
        cost = h.get("avg") if h.get("avg") is not None else h.get("avg_buy_price")
        parts = []
        if qty:
            parts.append("持仓%s股" % qty)
        if cost:
            parts.append("成本%s" % cost)
        note = " ".join(parts) or "—"
        extra = str(h.get("note") or "").strip()
        if extra:
            note += " " + extra[:16]
        cells = P._unified_cells(
            snaps[-120:], tech="", etf_tag="", note=note, note_cap=48,
            inst=P._inst_cell(code6), nat=P._nat_cell(code6))
        rows.append({"name": h.get("name") or "", "code": code6, "cells": cells})

    if not rows:
        return []
    secs = [{"title": "💼 实仓·一键推送（与选股同一套列：主力/机构/国家队/PE/PB/PEG…）",
             "header": P._TABLE_HEAD, "rows": rows, "target": "p3"}]
    # 导出前回填：基本面 6 列（PE静/PB/营收%/净利%/ROE%/PEG）——用户明确要求。
    # 合同/市值列（_annotate_contracts）需逐票抓公告、最慢，按需推送场景**跳过**
    # （该列显示「—」），把等待时间从 ~2 分钟压到 ~40 秒。
    try:
        P._annotate_fundamentals(secs)
    except Exception as e:  # noqa: BLE001
        print("[warn] 基本面回填失败（PE/PB/PEG 列显示 —）: %s" % e)
    return secs


def main():
    ap = argparse.ArgumentParser(description="实仓一键推送（APK 股票 Tab，与选股同列）")
    ap.add_argument("--dry", action="store_true", help="只打印，不推送")
    a = ap.parse_args()

    secs = build_sections()
    if not secs:
        print("无实仓数据（%s 为空或缺失）" % HOLDINGS_JSON)
        return 1

    n = sum(len(s.get("rows") or []) for s in secs)
    if a.dry:
        print("段=%d 行=%d" % (len(secs), n))
        print("表头(%d): %s" % (len(P._TABLE_HEAD), " | ".join(P._TABLE_HEAD)))
        for s in secs:
            for r in (s.get("rows") or []):
                print("  %-8s %s  %s" % (r.get("name"), r.get("code"),
                                         " | ".join(str(c) for c in (r.get("cells") or []))))
        return 0

    payload = _relay_rows_payload(secs)
    try:
        import push_channel as PC
        PC.relay_push("💼 实仓推送（%d 只 · 主力/PE/PEG 全列）" % n,
                      "实仓 %d 只已推送到「股票」Tab（与选股同一套列，点行看详情）。" % n,
                      {}, kind="candidates", payload=payload)
        print("✓ 已推送实仓 %d 只 → APK「股票」Tab" % n)
    except Exception as e:  # noqa: BLE001
        print("✗ 推送失败: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
