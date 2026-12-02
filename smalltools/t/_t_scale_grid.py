# -*- coding: utf-8 -*-
"""做T合成 INST_SCALE 网格搜索（2026-10-07 新增）。

背景：_t_trade_backtest.py 只测「机构意图方向」，不走完整 _tt_synthesize，
所以调 INST_SCALE 不影响那个数字。本脚本走**完整合成**（八项打分 -> 正T/反T/观望），
对 INST_SCALE 做网格搜索，看意图项该给多少权重。

执行口径与 _t_decision.py --validate 一致（限价单，挂单未触发即不成交、不送收益）。
商品链 / 港股在回测里**强制置空**（无历史时序，且避免逐样本拉网络）。

用法：
  python smalltools/t/_t_scale_grid.py --sample 60 --start 2024-01-01
  python smalltools/t/_t_scale_grid.py --sample 60 --scales 0,0.2,0.4,0.7,1.0
"""
import os
import sys
import argparse
import datetime

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

import _t_trade_usecase as ttu  # noqa: E402
import _t_trade_backtest as bt  # noqa: E402

# 回测期禁用两个无历史数据的因子（且避免逐样本联网）
try:
    import _commodity_chain as _cc
    _cc._snapshot = lambda: {}
    _cc.chain_boost = lambda *a, **k: (0.0, "")
except Exception:
    pass
try:
    import _hk_sectors as _hk
    _hk.hk_sector_snapshot = lambda *a, **k: {}
    _hk.hk_boost = lambda *a, **k: (0, "")
except Exception:
    pass
# 价位区间不影响 action，回测里置空避免逐样本计算
ttu._tt_predict_tiers = lambda *a, **k: (0, 0, 0, [], [])


def run(scale, start, end, sample, cost, entry, tgt):
    ttu.INST_SCALE = float(scale)
    store = bt._load()
    keys = sorted(store.keys())[::max(1, sample)]
    rets = []
    n_sig = 0
    for k in keys:
        snaps = (store.get(k) or {}).get("snaps") or []
        if len(snaps) < 130:
            continue
        for i in range(120, len(snaps) - 1):
            d = str(snaps[i].get("date") or "")[:10]
            if d < start or d > end:
                continue
            nx = snaps[i + 1]
            o, h, l, c = nx.get("open"), nx.get("high"), nx.get("low"), nx.get("close")
            if not o or not c:
                continue
            win = snaps[max(0, i - 119):i + 1]
            basics = ttu._tt_basics(win, 20)
            if not basics:
                continue
            it = ttu._tt_inst_intent(win, basics)
            rec = ttu._tt_synthesize(
                {"code": k, "name": k, "qty": 0, "sector": ""},
                basics, it, win, d, {})
            act = rec.get("action") or ""
            if "正T" in act:
                r = bt._leg(o, h, l, c, entry, tgt, cost, True)
            elif "反T" in act:
                r = bt._leg(o, h, l, c, entry, tgt, cost, False)
            else:
                continue
            n_sig += 1
            if r is None:
                continue
            rets.append(r)
    return rets, n_sig


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2024-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--sample", type=int, default=60)
    ap.add_argument("--cost", type=float, default=0.15)
    ap.add_argument("--entry", type=float, default=0.01)
    ap.add_argument("--tgt", type=float, default=0.015)
    ap.add_argument("--scales", default="0,0.2,0.4,0.7,1.0")
    args = ap.parse_args()
    end = args.end or datetime.date.today().strftime("%Y-%m-%d")
    scales = [float(x) for x in args.scales.split(",") if x.strip()]
    print("INST_SCALE 网格搜索（完整合成 + 限价单口径）")
    print(" ", args.start, "~", end, " 样本步长", args.sample,
          " 成本", str(args.cost))
    print("")
    print("{:<8} {:>8} {:>8} {:>12} {:>8}".format(
        "scale", "成交", "胜率", "单笔均值", "盈亏比"))
    best = None
    for sc in scales:
        rets, n_sig = run(sc, args.start, end, args.sample, args.cost, args.entry, args.tgt)
        st = bt._stats(rets)
        print("{:<8} {:>8} {:>8} {:>12} {:>8}".format(
            str(sc), st["n"], str(st["win"]), str(st["mean"]), str(st["pf"])))
        if not st.get("n"):
            continue
        if best is None or st["mean"] > best[1]["mean"]:
            best = (sc, st)
    print("")
    if best:
        print("最优 scale =", best[0], " 单笔", best[1]["mean"],
              " 胜率", str(best[1]["win"]))


if __name__ == "__main__":
    main()
