# -*- coding: utf-8 -*-
"""把指定代码补进统一行情库 data/kline_store.json（2026-10-25）。

## 为什么需要
`data/kline_store.json` 是本项目的**全样本宇宙**（选股/回测/扫面/热力图都只读它）。
历史上它只覆盖 714 只，用户点名关注的热门票可能根本不在库里 —— 例如：
    影石创新 sh688775、税友股份 sh603171（2026-10 实测都不在库）
→ 无论算法多好，宇宙里没有这只票就永远选不到。本脚本按需把票的全历史日K拉下来并入库，
merge 只增不删（与 `cybc_pool.py --history` 同口径）。

## 用法
    python smalltools/_kline_add_codes.py 688775 603171          # 补两只
    python smalltools/_kline_add_codes.py --file codes.txt       # 从文件读（每行一个）
    python smalltools/_kline_add_codes.py 688775 --dry-run       # 只看能不能拉到，不落盘
"""
import argparse
import datetime
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()


def full_code(code):
    """6 位裸代码 → sh/sz/bj 前缀（与 _t_range.full_code 同口径）。"""
    c = str(code or "").strip()
    if c[:2].lower() in ("sh", "sz", "bj"):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def _fetch(secid, beg, end):
    """多源 qfq 日K（兼容 3/4 元组返回）。"""
    from ingest import multi_source as MS 
    r = MS.fetch_one_qfq(secid, beg, end)
    if isinstance(r, tuple):
        if len(r) >= 4:
            _sid, name, snaps, _src = r[0], r[1], r[2], r[3]
        elif len(r) == 3:
            _sid, name, snaps = r
        else:                                   # (ok, name, snaps)
            name, snaps = (r[1], r[2]) if len(r) == 3 else (None, [])
        return name, snaps or []
    return None, []


def _fetch_all(secid, beg, end, max_pages=5):
    """翻页拉全历史（腾讯/东财单次约 640 根上限，超过则按最早日期往前续拉）。"""
    name, acc = None, {}
    cur_end = end
    for _ in range(max_pages):
        n, snaps = _fetch(secid, beg, cur_end)
        name = name or n
        if not snaps:
            break
        before = len(acc)
        for s in snaps:
            d = str(s.get("date"))[:10]
            if d:
                acc[d] = s
        first = min(acc)
        if first <= beg or len(acc) == before:
            break
        cur_end = (datetime.date.fromisoformat(first) - datetime.timedelta(days=1)).isoformat()
    return name, [acc[d] for d in sorted(acc)]


def add_codes(codes, dry=False, beg="2008-01-01", end=None):
    from kline.kline_store import load_store, save_store
    store = load_store(raw=True)
    end = end or datetime.date.today().isoformat()
    added, merged, failed = [], [], []
    for raw in codes:
        secid = full_code(raw)
        if not secid:
            continue
        try:
            name, snaps = _fetch_all(secid, beg, end)
        except Exception as e:                  # noqa: BLE001
            failed.append("%s 拉取异常: %s" % (secid, e))
            continue
        if not snaps:
            failed.append("%s 无数据（退市/停牌/源不可达）" % secid)
            continue
        old = (store.get(secid) or {}).get("snaps") or []
        by_date = {str(s.get("date"))[:10]: s for s in old}
        for s in snaps:
            d = str(s.get("date"))[:10]
            if d:
                by_date[d] = s
        new_snaps = [by_date[d] for d in sorted(by_date)]
        store[secid] = {
            "name": name or (store.get(secid) or {}).get("name") or secid,
            "snaps": new_snaps,
        }
        msg = "%s %s  %d → %d 根（%s ~ %s）" % (
            secid, store[secid]["name"], len(old), len(new_snaps),
            new_snaps[0]["date"] if new_snaps else "-",
            new_snaps[-1]["date"] if new_snaps else "-")
        (merged if old else added).append(msg)
    if not dry and (added or merged):
        save_store(store)
    return added, merged, failed


def main():
    ap = argparse.ArgumentParser(description="补票进 kline_store（只增不删）")
    ap.add_argument("codes", nargs="*", help="股票代码（688775 / sh688775 均可）")
    ap.add_argument("--file", default=None, help="代码清单文件（每行一个）")
    ap.add_argument("--dry-run", action="store_true", help="只拉取不落盘")
    ap.add_argument("--beg", default="2008-01-01")
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    codes = list(a.codes)
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            codes += [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    if not codes:
        print("用法: python _kline_add_codes.py 688775 603171 [--dry-run]")
        return 2
    added, merged, failed = add_codes(codes, dry=a.dry_run, beg=a.beg, end=a.end)
    for tag, rows in (("新增", added), ("合并", merged)):
        if rows:
            print("[%s] %d 只" % (tag, len(rows)))
            for r in rows:
                print("  +", r)
    if failed:
        print("[失败] %d 只" % len(failed))
        for r in failed:
            print("  -", r)
    if a.dry_run:
        print("（--dry-run，未落盘）")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
