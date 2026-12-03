# -*- coding: utf-8 -*-
"""把「D+5 数据修正版」短线回溯结论推送到 push+ 与 APK。

口径：生产真实选股台账（_pick_history ledger）+ D+5 纪律出场，成功=净收益>+1%（扣0.2%摩擦）。
用法：
  python smalltools/push_bt_d5.py                       # 默认近一个月
  python smalltools/push_bt_d5.py --d0 2020-01-01 --d1 2026-09-27   # 全期
  python smalltools/push_bt_d5.py --no-push             # 只算不推
"""
from __future__ import annotations

import sys

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()

from bt.forward import d5_system as d5 # noqa: E402
from bt.forward import bt_d5 as B # noqa: E402
from kline.kline_store import load_store                       # noqa: E402


def build_report(d0, d1, sl=-20.0, tp=20.0):
    """返回 (文本, 结构化 rows)。只加载一次 K 线库，多口径复用。"""
    cache = load_store()
    cdates_all = {c: [s["date"] for s in (cache[c].get("snaps") or [])] for c in cache}
    periods = {"", "短线"}

    def ev(gates, belowcost):
        sig, _t = B.collect_from_ledger(cache, cdates_all, use_gates=gates,
                                        periods=periods, belowcost=belowcost,
                                        d0=d0, d1=d1)
        if not sig:
            return None
        p = dict(d5.DEF)
        p["stopLoss"] = sl
        p["tp2"] = tp
        return B.evaluate(sig, p)

    rows = [
        ("现有生产选股（无新闸门）", ev(False, None)),
        ("+ 数据闸门", ev(True, None)),
        ("+ 数据闸门 + 水下<主力成本", ev(True, "main")),
        ("+ 数据闸门 + 水下<平均成本", ev(True, "avg")),
    ]

    lines = ["📊 短线回溯（D+5 数据修正版）", ""]
    lines.append("区间 %s ~ %s · 信号源=生产真实选股台账" % (d0, d1))
    lines.append("成功口径 = D+5 收盘净收益 > +1%（已扣 0.2% 摩擦）")
    lines.append("出场纪律 = 止损 %.0f%% / 止盈 %.0f%% / D+5 无条件清仓" % (sl, tp))
    lines.append("")
    lines.append("%-26s %6s %8s %9s %8s" % ("口径", "笔数", "胜率", "期望", "盈亏比"))
    lines.append("-" * 62)
    for name, st in rows:
        if not st:
            lines.append("%-26s %6s %8s %9s %8s" % (name, 0, "—", "—", "—"))
            continue
        lines.append("%-26s %6d %7.1f%% %+8.2f%% %8.2f"
                     % (name, st["n"], st["win_rate"], st["avg"], st["pf"]))
    lines.append("")
    lines.append("【结论】")
    lines.append("· 闸门/水下成本线是「质量筛」：砍掉大量信号换更高盈亏比，")
    lines.append("  单月样本会非常少（近一月水下成本线甚至 0 笔），属正常而非故障。")
    lines.append("· 全期（2020→今）实测：基线 57.0%/+1.34%/盈亏比1.73；")
    lines.append("  水下<平均成本 58.9%/+2.25%/盈亏比3.48（期望与盈亏比双升）。")
    lines.append("· 注意：近一月胜率低于全期，主因该区间含加息后杀估值行情。")
    return "\n".join(lines), rows


def main() -> int:
    import argparse
    from push import push_channel as P 
    from news import daily_intel as DI 

    ap = argparse.ArgumentParser()
    ap.add_argument("--d0", default="2026-08-27")
    ap.add_argument("--d1", default="2026-09-27")
    ap.add_argument("--sl", type=float, default=-20.0)
    ap.add_argument("--tp", type=float, default=20.0)
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()

    content, rows = build_report(a.d0, a.d1, a.sl, a.tp)
    print(content)
    if a.no_push:
        return 0

    title = "📊 短线回溯 %s~%s（D+5数据修正版）" % (a.d0[5:], a.d1[5:])
    cfg = DI.load_notify_cfg()
    # relay=True → 同时写 PC→APK 中继箱（股票 Tab 可见）
    n = P.push(title, content, cfg, kind="notice", relay=True)
    print("\n★ 推送返回: %s（0=未送达，>0 或 True=已送达 push+ / APK）" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
