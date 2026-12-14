# -*- coding: utf-8 -*-
"""把指定个股/指数的日线补进 data/kline_store.json（2026-11-16）。

背景：kline_store 是「全池 714 只」宇宙，但**关注池/持仓里常有池外票**
（如伊利 sh600887），导致 _watch_resonance_buy / 大盘闸 / 因子页全部跳过它。
本脚本按代码抓全历史日线并 merge 进 store（只增不删、按 date 去重）。

用法：
  python data/add_kline_codes.py sh600887 sz000651
  python data/add_kline_codes.py --from-watch      # 关注池全部
  python data/add_kline_codes.py --from-holdings   # 实仓全部
  python data/add_kline_codes.py --from-watch --dry
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import datetime as dt
import json
import os
import sys

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, "smalltools"))

from kline import kline_store as _kline_store # noqa: E402
from ingest.expand_kstore import fetch_k, fetch_names, secid_of   # noqa: E402

BEG = "2015-01-01"


def _watch_codes():
    """关注池票源：内部 watch_pool + **APK 自选镜像**（2026-12-14 补）。

    起因：以前只读 `data/picks/watch_pool.json`（内部 7 只），手机自选同步下来的
    `data/picks/watchlist.json` 一直被忽略 → 用户自选的票永远不进 kline_store，
    选股/埋伏/雷达对它们全静默跳过（「某某票根本不在库」）。
    """
    out = []
    for p in (os.path.join(ROOT, "data", "picks", "watch_pool.json"),
              os.path.join(ROOT, "data", "picks", "watchlist.json")):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:                                        # noqa: BLE001
            continue
        items = d.get("items") if isinstance(d, dict) else d
        for it in (items or []):
            if isinstance(it, dict):
                c = it.get("code") or it.get("stock_code") or it.get("secid")
            else:
                c = it
            if c:
                out.append(str(c))
    return out


def _holdings_codes():
    p = os.path.join(ROOT, "data", "holdings.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        rows = d.get("holdings") if isinstance(d, dict) else d
        return [x.get("code") or x.get("stock_code") for x in (rows or []) if x]
    except Exception:  # noqa: BLE001
        return []


def _signal_codes(days=10):
    """策略信号票（2026-12-13 用户口径：持仓 + 策略信号必须自动补日线）。

    来源：① 选股轮台账 pick_round_ledger.jsonl 最近 N 天；② 雷达 TOP10 名单；
    ③ push_latest.json 本轮 picks。按 code 去重。
    """
    out = []
    try:
        p = os.path.join(ROOT, "data", "selection_records", "engine_live",
                         "pick_round_ledger.jsonl")
        cutoff = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        with open(p, encoding="utf-8") as f:
            for ln in f:
                try:
                    d = json.loads(ln)
                except Exception:
                    continue
                if str(d.get("asof") or "")[:10] < cutoff:
                    continue
                for it in (d.get("picks") or []):
                    if it.get("code"):
                        out.append(it["code"])
    except Exception:  # noqa: BLE001
        pass
    try:
        p = os.path.join(ROOT, "data", "picks", "ambush_top5.json")
        with open(p, encoding="utf-8") as f:
            out += [it["code"] for it in (json.load(f).get("items") or []) if it.get("code")]
    except Exception:  # noqa: BLE001
        pass
    try:
        p = os.path.join(ROOT, "data", "push_latest.json")
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        for it in ((doc.get("items") or {}).get("picks") or []):
            if it.get("code"):
                out.append(it["code"])
    except Exception:  # noqa: BLE001
        pass
    return out


def _secid(c):
    """裸码 → sh/sz 前缀；已是 sh/sz 前缀的原样返回（避免 secid_of 二次加前缀）。"""
    c = str(c or "").strip().lower()
    return c if c[:2] in ("sh", "sz") else secid_of(c)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--from-watch", action="store_true")
    ap.add_argument("--from-holdings", action="store_true")
    ap.add_argument("--from-signals", action="store_true",
                    help="策略信号票（选股台账 10 天内 + 雷达 TOP10 + push 本轮 picks）")
    ap.add_argument("--all", action="store_true", help="持仓 + 信号 + 关注池")
    ap.add_argument("--min-bars", type=int, default=120, help="少于这个根数才补")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    codes = list(a.codes)
    if a.from_watch:
        codes += _watch_codes()
    if a.from_holdings:
        codes += _holdings_codes()
    if a.from_signals:
        codes += _signal_codes()
    if a.all:
        codes += _holdings_codes() + _signal_codes() + _watch_codes()
    codes = [c for c in dict.fromkeys(codes) if c]
    if not codes:
        print("没有待补代码"); return

    store = _kline_store.load_store(raw=True)
    today = dt.date.today().isoformat()
    todo = [c for c in codes
            if len(((store.get(_secid(c)) or {}).get("snaps") or [])) < a.min_bars]
    print("待补 %d 只（已有足够日线 %d 只）：%s" % (len(todo), len(codes) - len(todo), ",".join(todo)))
    if not todo or a.dry:
        return

    names = fetch_names([_secid(c) for c in todo])
    added, failed = [], []
    for c in todo:
        secid = _secid(c)
        snaps = fetch_k(secid, BEG, today)
        if not snaps:
            failed.append(secid)
            print("  ✗ %s 抓取失败" % secid)
            continue
        snaps = _kline_store.sanitize_snaps(snaps)
        old = (store.get(secid) or {}).get("snaps") or []
        merged = {x["date"]: x for x in old}
        for x in snaps:
            merged[x["date"]] = x
        rows = [merged[k] for k in sorted(merged)]
        store[secid] = {"name": names.get(secid) or (store.get(secid) or {}).get("name") or secid,
                        "snaps": rows}
        added.append(secid)
        print("  ✓ %s %-8s %d 根（%s ~ %s）"
              % (secid, store[secid]["name"], len(rows), rows[0]["date"], rows[-1]["date"]))

    if added:
        _kline_store.save_store(store)
        print("已写入 %s：新增/更新 %d 只，store 共 %d 只"
              % (_kline_store.store_path(), len(added), len(store)))
    if failed:
        print("失败 %d 只：%s" % (len(failed), ",".join(failed)))


if __name__ == "__main__":
    main()
