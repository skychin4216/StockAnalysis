"""K 线数据体检 + 修复（2026-11-04）

背景
----
`data/kline_store.json` 部分票的「前复权」实为**加法复权**，历史上出现过
`close <= 0`（如 sh601398 2010-09 收 -0.158）与 -300%/日 的假收益。
这类脏点会同时污染四相链与旧 DAG 链的回测、分桶统计与回归系数标定
（详见 docs/选股思路/02_量化模型与系统/四相链归因诊断_2008-2026.md）。

用法
----
    python data/kline_sanitize.py --check            # 只体检 → data/_kline_health.json
    python data/kline_sanitize.py --check --top 30   # 顺带打印最脏的 30 只
    python data/kline_sanitize.py --fix --apply      # 备份后修复并写回 kline_store

修复口径（保守）
----------------
① `close <= 0`（或非数字）→ 该票历史**截断到第一个坏点之后**（无法还原复权因子）。
② 2016 年以前单日 |涨跌| > 21% 的跳变 → 判定为「未复权早期数据」，
   把该票历史**截断到 2016-01-01**（只保留可信段）。
③ 2016 年以后仍有 ≥3 次 >21% 跳变的票 → 只在报告里标记 `needs_manual`，
   **不改数据**（其中多数是次新股连板 / 长期停牌复牌，属真实行情）。

任何写回都先备份为 `kline_store.json.bak_YYYYmmdd_HHMMSS`，
并顺手删掉 `kline_store.json.pklcache`（`_kline_store.save_store` 会自己刷新）。
"""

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
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kline.kline_store import load_store, save_store, store_path  # noqa: E402

CUT_YEAR = "2016-01-01"
JUMP = 0.21          # 单日涨跌阈值（A股最大 20%，>21% 必非常规交易）
MANUAL_MIN = 3       # 2016 后跳变次数达到该值 → 交人工


def _snaps_of(v):
    return v.get("snaps") if isinstance(v, dict) else v


def jumps_of(snaps):
    out, prev = [], None
    for i, s in enumerate(snaps):
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if prev and prev > 0 and c > 0 and abs(c / prev - 1) > JUMP:
            out.append({"idx": i, "date": s.get("date"), "pct": round(c / prev - 1, 4)})
        if c > 0:
            prev = c
    return out


def audit(store):
    rows = []
    for code, v in store.items():
        snaps = _snaps_of(v) or []
        name = (v.get("name") if isinstance(v, dict) else "") or ""
        bad = [i for i, s in enumerate(snaps)
               if not isinstance(s.get("close"), (int, float)) or float(s.get("close") or 0) <= 0]
        js = jumps_of(snaps)
        old = [j for j in js if str(j["date"]) < CUT_YEAR]
        new = [j for j in js if str(j["date"]) >= CUT_YEAR]
        if not bad and not old and len(new) < MANUAL_MIN:
            continue
        rows.append({
            "code": code, "name": name, "bars": len(snaps),
            "first": snaps[0].get("date") if snaps else None,
            "last": snaps[-1].get("date") if snaps else None,
            "bad_close": len(bad),
            "jumps_pre2016": len(old),
            "jumps_post2016": len(new),
            "action": ("truncate_bad" if bad else
                       "truncate_pre2016" if old else
                       "needs_manual" if len(new) >= MANUAL_MIN else "ok"),
        })
    rows.sort(key=lambda r: (-r["bad_close"], -r["jumps_pre2016"], -r["jumps_post2016"]))
    return rows


def fix_store(store, rows, cutoff=CUT_YEAR):
    """按审计结果就地裁剪（返回统计）。"""
    stat = {"truncate_bad": 0, "truncate_pre2016": 0, "removed_bars": 0}
    by_code = {r["code"]: r for r in rows}
    for code, r in by_code.items():
        v = store.get(code)
        snaps = _snaps_of(v) or []
        if not snaps:
            continue
        keep = snaps
        if r["action"] == "truncate_bad":
            bad = [i for i, s in enumerate(snaps)
                   if not isinstance(s.get("close"), (int, float)) or float(s.get("close") or 0) <= 0]
            keep = snaps[bad[-1] + 1:] if bad else snaps
            stat["truncate_bad"] += 1
        elif r["action"] == "truncate_pre2016":
            keep = [s for s in snaps if str(s.get("date")) >= cutoff]
            stat["truncate_pre2016"] += 1
        if len(keep) != len(snaps):
            stat["removed_bars"] += len(snaps) - len(keep)
            if isinstance(v, dict):
                v["snaps"] = keep
            else:
                store[code] = keep
    return stat


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只体检")
    ap.add_argument("--fix", action="store_true", help="准备修复（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="配合 --fix：真正写回")
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()
    if not (args.check or args.fix):
        args.check = True

    root = _ROOT
    store = load_store(raw=True)
    rows = audit(store)
    n_bad = sum(1 for r in rows if r["action"] == "truncate_bad")
    n_old = sum(1 for r in rows if r["action"] == "truncate_pre2016")
    n_man = sum(1 for r in rows if r["action"] == "needs_manual")
    print("kline_store=%s codes=%d" % (store_path(), len(store)))
    print("脏票总计 %d 只：坏收盘 %d / 2016前未复权 %d / 2016后需人工 %d"
          % (len(rows), n_bad, n_old, n_man))
    for r in rows[:max(0, args.top)]:
        print("  %-9s %-8s bars=%-5d bad=%-3d pre16=%-4d post16=%-3d → %s"
              % (r["code"], r["name"][:8], r["bars"], r["bad_close"],
                 r["jumps_pre2016"], r["jumps_post2016"], r["action"]))

    out = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "codes": len(store),
        "dirty": len(rows),
        "truncate_bad": n_bad,
        "truncate_pre2016": n_old,
        "needs_manual": n_man,
        "rows": rows,
    }
    p = os.path.join(root, "data", "_kline_health.json")
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("报告 → %s" % p)
    except Exception as e:
        print("报告写入失败：%s" % e)

    if args.fix:
        stat = fix_store(store, rows)
        print("修复预案：坏收盘截断 %d 只 / 2016前截断 %d 只 / 共删 %d 根"
              % (stat["truncate_bad"], stat["truncate_pre2016"], stat["removed_bars"]))
        if not args.apply:
            print("dry-run：加 --apply 才真正写回")
            return
        src = store_path()
        bak = src + ".bak_" + time.strftime("%Y%m%d_%H%M%S")
        shutil.copy2(src, bak)
        print("已备份 → %s" % bak)
        save_store(store)
        print("已写回 %s" % src)


if __name__ == "__main__":
    main()
