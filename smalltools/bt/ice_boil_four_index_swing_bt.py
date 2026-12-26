# -*- coding: utf-8 -*-
"""冰点/沸点买卖 + 四大指数三共振（含上证）波段胜率/盈亏比统计（2026-12-26）。

口径：
  · 宽度历史：`market/ice_boil_stats.build_breadth`（本地池 882 只 A 股，2010-12~2026-12，
    冰点=上涨占比<=20%，沸点=>=80%）；
  · 四指数 = 上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001；
    UP = close>MA20 且 MA20(今)>MA20(5日前)（与 four_index_up / 抄底闸一致）；
    up3_sh = 上证 UP 且 四指数 UP 数>=3（用户口径「三大指数同步共振上证时买入」）；
  · 收益口径：信号日收盘买，持有 H 个交易日收盘卖（H=5/10/20/60），
    个股=全池当日有数据个股等权；同时给上证指数与池等权指数；
    胜率=收益>0 占比；盈亏比=均盈/|均亏|；PF=总盈/|总亏|；
  · 配对波段：冰点日收盘买 → 首个后续沸点日收盘卖（最多持 60 交易日到期卖），
    以及反向沸点卖 → 首冰点买；按个股逐笔统计。

产物：`data/stats_archive/ice_boil_four_index_swing.json`
用法：`python smalltools/bt/ice_boil_four_index_swing_bt.py`
"""
from __future__ import print_function

import collections
import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for p in (TOOLS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from kline import kline_store as K              # noqa: E402
from market import ice_boil_stats as IBS        # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "ice_boil_four_index_swing.json")
IDX = {"sh000001": "上证", "sh000688": "科创50", "sz399006": "创业板", "sz399001": "深证成指"}
HORIZONS = (5, 10, 20, 60)


def stats(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    wins = [x for x in xs if x > 0]
    losses = [x for x in xs if x <= 0]
    aw = statistics.mean(wins) if wins else 0.0
    al = statistics.mean(losses) if losses else 0.0
    gw, gl = sum(wins), -sum(losses)
    return {
        "n": len(xs),
        "win_pct": round(len(wins) / len(xs) * 100.0, 1),
        "avg_pct": round(statistics.mean(xs), 3),
        "median_pct": round(statistics.median(xs), 3),
        "avg_win_pct": round(aw, 3),
        "avg_loss_pct": round(al, 3),
        "payoff_ratio": round(aw / abs(al), 2) if al < 0 else 0.0,
        "profit_factor": round(gw / gl, 2) if gl > 0 else (99.0 if gw > 0 else 0.0),
    }


def _idx_state(store):
    """每指数 date -> UP/MID/DOWN；返回 state_by_code + 全部交易日 sorted。"""
    out = {}
    for c in IDX:
        snaps = ((store.get(c) or {}).get("snaps")) or []
        rows = [(str(s.get("date"))[:10], float(s.get("close") or 0)) for s in snaps
                if s.get("close") and float(s.get("close")) > 0]
        cl = [v for _, v in rows]
        dates = [d for d, _ in rows]
        st = {}
        for i in range(25, len(cl)):
            ma20 = sum(cl[i - 19:i + 1]) / 20.0
            ma20p = sum(cl[i - 24:i - 4]) / 20.0
            st[dates[i]] = "UP" if (cl[i] > ma20 and ma20 > ma20p) else (
                "DOWN" if (cl[i] < ma20 and ma20 < ma20p) else "MID")
        out[c] = {"dates": dates, "close": cl, "state": st,
                  "close_by_date": dict(rows)}
    return out


def _fwd_from_series(dates, vals, d, h):
    try:
        i = dates.index(d)
    except ValueError:
        return None
    if i + h >= len(dates) or vals[i] <= 0 or vals[i + h] <= 0:
        return None
    return (vals[i + h] / vals[i] - 1.0) * 100.0


def main():
    t0 = time.time()
    print("加载 kline_store…", flush=True)
    store = K.load_store()
    breadth, n_stock = IBS.build_breadth(store)
    idx = _idx_state(store)
    all_dates = sorted(breadth)
    date_pos = {d: i for i, d in enumerate(all_dates)}
    sh = idx["sh000001"]
    sh_dates, sh_close = sh["dates"], sh["close"]

    # 池等权指数（逐年复利全池日涨跌均值，代理「买全池个股」）
    per_stock = {}
    for code, item in store.items():
        if not IBS._is_stock(code):
            continue
        snaps = ((item or {}).get("snaps")) or []
        rows = []
        for s in snaps:
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                continue
            if c > 0:
                rows.append((str(s.get("date"))[:10], c))
        if len(rows) >= 30:
            per_stock[code] = rows
    daily = collections.defaultdict(list)
    for code, rows in per_stock.items():
        for i in range(1, len(rows)):
            d, c = rows[i]
            pc = rows[i - 1][1]
            if pc > 0 and abs(c / pc - 1) <= 0.25:
                daily[d].append((c / pc - 1.0) * 100.0)
    pool_dates = sorted(daily)
    pool_val = [100.0]
    for d in pool_dates[1:]:
        pool_val.append(pool_val[-1] * (1.0 + statistics.mean(daily[d]) / 100.0))
    pool_by_date = dict(zip(pool_dates, pool_val))

    print("宽度 %d 日 / %d 只；池等权 %d 日；上证 %d 日 (%.1fs)"
          % (len(all_dates), n_stock, len(pool_dates), len(sh_dates), time.time() - t0), flush=True)

    # 四指数合成状态
    combo = {}
    for d in all_dates:
        ups = sum(1 for c in IDX if idx[c]["state"].get(d) == "UP")
        sh_up = idx["sh000001"]["state"].get(d) == "UP"
        combo[d] = {"ups": ups, "sh_up": sh_up,
                    "up3": ups >= 3, "up3_sh": (sh_up and ups >= 3),
                    "up4": ups == 4}

    def group_of(d):
        u = breadth[d]["up_ratio"]
        return "冰点" if u <= 0.20 else ("沸点" if u >= 0.80 else "其它")

    conditions = {
        "冰点(<=20%)": lambda d: group_of(d) == "冰点",
        "沸点(>=80%)": lambda d: group_of(d) == "沸点",
        "四指数>=3UP": lambda d: combo[d]["up3"],
        "上证UP且>=3UP": lambda d: combo[d]["up3_sh"],
        "四指数4/4UP": lambda d: combo[d]["up4"],
        "上证单独UP": lambda d: combo[d]["sh_up"],
        "冰点+上证UP且>=3UP": lambda d: group_of(d) == "冰点" and combo[d]["up3_sh"],
        "沸点+上证UP且>=3UP": lambda d: group_of(d) == "沸点" and combo[d]["up3_sh"],
        "冰点+缩量(vr<0.8原文)": lambda d: False,   # 占位，下面用当日量比另算
    }
    conditions.pop("冰点+缩量(vr<0.8原文)")

    # 预计算：每个宽度日 d 的「h 日后个股逐笔收益」（O(股票×日×H) 一次算完）
    stock_px = {code: dict(rows) for code, rows in per_stock.items()}
    fwd_stock = {h: collections.defaultdict(list) for h in HORIZONS}
    for code, px in stock_px.items():
        for i, d in enumerate(all_dates):
            p0 = px.get(d)
            if not p0:
                continue
            for h in HORIZONS:
                if i + h >= len(all_dates):
                    continue
                p1 = px.get(all_dates[i + h])
                if p1 and p1 > 0:
                    fwd_stock[h][d].append((p1 / p0 - 1.0) * 100.0)

    # 每个条件的指数/池等权/个股收益
    result = {"window": [all_dates[0], all_dates[-1]], "n_breadth_days": len(all_dates),
              "n_stock": n_stock, "horizons": list(HORIZONS), "groups": {}}
    for name, pred in conditions.items():
        sig_days = [d for d in all_dates if pred(d)]
        block = {"signal_days": len(sig_days), "by_h": {}}
        for h in HORIZONS:
            sh_r, pool_r, stock_r = [], [], []
            for d in sig_days:
                i = date_pos[d]
                if i + h >= len(all_dates):
                    continue
                rs = _fwd_from_series(sh_dates, sh_close, d, h)
                if rs is not None:
                    sh_r.append(rs)
                rp = pool_by_date.get(d)
                # 池等权按 all_dates 的后续第 h 个宽度日近似
                if rp and all_dates[i + h] in pool_by_date:
                    pool_end = pool_by_date[all_dates[i + h]]
                    pool_r.append((pool_end / rp - 1.0) * 100.0)
                stock_r.extend(fwd_stock[h].get(d) or ())
            block["by_h"][str(h)] = {
                "上证": stats(sh_r), "池等权": stats(pool_r), "个股等权": stats(stock_r),
            }
        result["groups"][name] = block
        s5 = block["by_h"]["5"]["个股等权"]
        s20 = block["by_h"]["20"]["个股等权"]
        print("%-22s 日=%-4d fwd5 n=%-5d 胜%5.1f%% 均%+6.2f%% PF%5.2f 盈亏比%4.2f | fwd20 胜%5.1f%% 均%+6.2f%% PF%5.2f"
              % (name, len(sig_days), s5.get("n", 0), s5.get("win_pct", 0), s5.get("avg_pct", 0),
                 s5.get("profit_factor", 0), s5.get("payoff_ratio", 0),
                 s20.get("win_pct", 0), s20.get("avg_pct", 0), s20.get("profit_factor", 0)), flush=True)

    # 配对波段：冰点买→首沸点卖 / 沸点卖→首冰点买（全池个股逐笔）
    def paired(first_kind, second_kind, max_hold=60):
        rets, holds = [], []
        starts = [i for i, d in enumerate(all_dates) if group_of(d) == first_kind]
        for i in starts:
            j = next((k for k in range(i + 1, min(len(all_dates), i + 1 + max_hold))
                      if group_of(all_dates[k]) == second_kind), None)
            if j is None:
                continue
            d0, d1 = all_dates[i], all_dates[j]
            for code, px in stock_px.items():
                p0, p1 = px.get(d0), px.get(d1)
                if p0 and p1 and p0 > 0:
                    r = (p1 / p0 - 1.0) * 100.0
                    rets.append(r if first_kind == "冰点" else -r)
                    holds.append(j - i)
        st = stats(rets)
        st["avg_hold_days"] = round(statistics.mean(holds), 1) if holds else 0
        st["pairs"] = len(starts)
        return st

    result["paired_swing"] = {
        "冰点买→首沸点卖(≤60日)": paired("冰点", "沸点"),
        "沸点卖→首冰点买(≤60日)": paired("沸点", "冰点"),
    }
    print("\n配对波段:")
    for k, v in result["paired_swing"].items():
        print("  %-24s 段=%d n=%d 胜%.1f%% 均%+.2f%% 盈亏比%.2f PF%.2f 均持%.1f日"
              % (k, v.get("pairs", 0), v.get("n", 0), v.get("win_pct", 0), v.get("avg_pct", 0),
                 v.get("payoff_ratio", 0), v.get("profit_factor", 0), v.get("avg_hold_days", 0)))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("saved:", OUT, "(%.1fs)" % (time.time() - t0))


if __name__ == "__main__":
    main()
