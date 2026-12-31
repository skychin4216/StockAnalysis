# -*- coding: utf-8 -*-
"""通用做T「趋势闸 + 条件两档」引擎（2026-12-30 用户口径：iser 通用算法，条件满足即执行）。

来源：bt/t_588170_combo_grid.py 54 组 IS/OOS 回测中双正的最优两档组合（手册 §308）：
  C1  vwap_dip + not_down + two + stop=0      n=46 net +15620 / PF 4.91（IS/OOS 双正）
  C2  mid_win  + up       + two + stop=-0.5%  n=23 net +4349 / PF 2.54（IS/OOS 双正）
原回测样本为 588170，但规则只依赖当日 1m 因果 VWAP / 20 根斜率 / 3m 振幅，
故对任意有当日 1m bar 的股票/ETF 通用；不满足条件一律不动作。

严格无未来函数：VWAP、20 根斜率、量能均只用当前 bar 及之前。
执行前置：逐档过 t_order_gate.check（含人工+策略统一限额池、人工接管抑制、板块闸等），
再经 qmt_bridge_order 统一 request_id 投递；不绕过任何生产闸。
"""
from __future__ import annotations

import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MID_FROM, MID_TO = "1110", "1130"
DIP_TICKS = 4          # 相对累计 VWAP 下探 >=4 tick 才算低吸
T1_ADD, T2_ADD = 0.005, 0.010
SLOPE_NOT_DOWN = -0.001
SLOPE_UP = 0.002
TAG_PREFIX = "COMBO_T"


def _tick(px):
    return 0.001 if float(px or 0) < 10 else 0.01


def _slope20(bars, i):
    ref = float(bars[max(0, i - 20)].get("c") or 0)
    cur = float(bars[i].get("c") or 0)
    return (cur / ref - 1.0) if ref > 0 else 0.0


def _vwap(bars, i):
    cv = sum(float(b.get("v") or 0) for b in bars[:i + 1])
    cpv = sum(float(b.get("c") or 0) * float(b.get("v") or 0) for b in bars[:i + 1])
    return cpv / cv if cv > 0 else float(bars[i].get("c") or 0)


def _index_day_chg():
    """上证当日相对前收涨跌幅%（只用当前及之前数据，无未来函数）。"""
    try:
        from market.rt_quote import rt_quote
        q = (rt_quote(["sh000001"]) or {}).get("sh000001") or {}
        px, pre = float(q.get("price") or 0), float(q.get("pre_close") or 0)
        if px > 0 and pre > 0:
            return (px / pre - 1.0) * 100
    except Exception:  # noqa: BLE001
        pass
    try:
        from kline import kline_store as KS
        snaps = ((KS.load_store_for(["sh000001"], bars=10) or {}).get("sh000001") or {}).get("snaps") or []
        if len(snaps) >= 2:
            a, b = float(snaps[-2].get("close") or 0), float(snaps[-1].get("close") or 0)
            if a > 0 and b > 0:
                return (b / a - 1.0) * 100
    except Exception:  # noqa: BLE001
        pass
    return None


def evaluate(c6, bars=None, hms=None, idx_chg=None):
    """返回满足的最优方案 dict；不满足返回 {"ok": False, "reason": ...}。"""
    from t import t_auto_params as AP
    c6 = str(c6 or "")[-6:]
    bars = bars if bars is not None else AP._qmt_minute_bars(c6)
    if not bars or len(bars) < 25:
        return {"ok": False, "code": c6, "reason": "当日 1m bar 不足（%d 根）" % len(bars or [])}
    hms = hms or time.strftime("%H%M")
    idx_chg = _index_day_chg() if idx_chg is None else idx_chg
    bear_rush = (idx_chg is not None and idx_chg <= -0.5)
    cv = cpv = 0.0
    for i, b in enumerate(bars):
        cv += float(b.get("v") or 0)
        cpv += float(b.get("c") or 0) * float(b.get("v") or 0)
        if i < 20 or cv <= 0:
            continue
        vwap = cpv / cv
        tick = _tick(vwap)
        sl = _slope20(bars, i)
        bar_hms = str(b.get("t") or "")[8:12]
        if not bar_hms or bar_hms > hms:
            break
        low, close = float(b.get("l") or 0), float(b.get("c") or 0)
        dip = low <= vwap - DIP_TICKS * tick and close > low
        # C1：盘中 VWAP 下探 + 20 根斜率非下行 → 两档高抛，无硬止损
        if dip and sl >= SLOPE_NOT_DOWN:
            p1 = round(vwap + (0.001 if bear_rush else T1_ADD), 3)
            p2 = p1 if bear_rush else round(vwap + T2_ADD, 3)
            return {"ok": True, "code": c6,
                    "scheme": "C3_bear_rush_single" if bear_rush else "C1_vwap_dip_not_down_two",
                    "bar_hms": bar_hms, "buy_ref": round(low + tick, 3),
                    "vwap": round(vwap, 3), "slope20_pct": round(sl * 100, 2),
                    "idx_chg_pct": round(idx_chg, 2) if idx_chg is not None else None,
                    "p1": p1, "p2": p2, "stop_pct": 0,
                    "reason": ("大盘%+.2f%%≤-0.5%% 弱势抢卖 → 单档%.3f全清" % (idx_chg, p1)
                               if bear_rush else
                               "VWAP下探≥%dtick且20根斜率%.2f%%≥%.1f%% → 两档%.3f/%.3f" % (
                                   DIP_TICKS, sl * 100, SLOPE_NOT_DOWN * 100, p1, p2))}
        # C2：午前窗 11:10~11:30 + 20 根斜率上行 → 两档 + -0.5% 止损
        if MID_FROM <= bar_hms <= MID_TO and dip and sl >= SLOPE_UP:
            p1 = round(vwap + (0.001 if bear_rush else T1_ADD), 3)
            p2 = p1 if bear_rush else round(vwap + T2_ADD, 3)
            buy_ref = round(low + tick, 3)
            return {"ok": True, "code": c6,
                    "scheme": "C3_bear_rush_single" if bear_rush else "C2_mid_win_up_two",
                    "bar_hms": bar_hms, "buy_ref": buy_ref,
                    "vwap": round(vwap, 3), "slope20_pct": round(sl * 100, 2),
                    "idx_chg_pct": round(idx_chg, 2) if idx_chg is not None else None,
                    "p1": p1, "p2": p2, "stop_pct": -0.5,
                    "stop_px": round(buy_ref * 0.995, 3),
                    "reason": ("大盘%+.2f%%≤-0.5%% 弱势抢卖 → 单档%.3f全清" % (idx_chg, p1)
                               if bear_rush else
                               "午前窗VWAP下探且20根斜率%.2f%%≥%.1f%% → 两档%.3f/%.3f 止损-0.5%%" % (
                                   sl * 100, SLOPE_UP * 100, p1, p2))}
    return {"ok": False, "code": c6, "reason": "未触发 C1/C2 条件（斜率/VWAP下探/窗口不满足）"}


def plan(c6, qty=None, dry=True, allow_place=False):
    """评估并按条件生成两档卖单（各自过闸）；返回计划与投递结果。"""
    hms = time.strftime("%H%M")
    if not ("0930" <= hms <= "1457"):
        return {"ok": False, "why": "非交易时段(%s)不评估下单" % hms, "orders": [], "gate_log": []}
    ev = evaluate(c6)
    if not ev.get("ok"):
        return {"ok": False, "eval": ev, "orders": [], "gate_log": []}
    # 2026-12-30：统一做T模式闸（当日正T/隔日正T/只观察 不触发本高抛引擎）
    try:
        from t import t_mode as TM
        ok_mode, eff = TM.allows(c6, "sell")
        if not ok_mode:
            return {"ok": False, "eval": ev, "orders": [], "gate_log": [],
                    "why": "做T模式=%s 不允许本轮高抛" % TM.LABEL.get(eff, eff)}
    except Exception:  # noqa: BLE001
        pass
    from t import t_order_gate as G
    from live import qmt_bridge_order as QBO
    # 股数默认取持仓可卖的 1/3，分两档各半（不超单票单笔上限）
    from qmt import qmt_live as QL
    hold, price = 0, 0.0
    for p in (QL.load() or []):
        if str(p.get("code") or "")[-6:] == ev["code"]:
            hold = int(p.get("can_use") or p.get("qty") or 0)
            price = float(p.get("price") or p.get("avg") or 0)
            break
    # 2026-12-30：按持仓股数+股价自适应股数（不同价位自动换算）
    from t import t_lot as LOT
    total = int(qty or LOT.decide(c6, hold=hold, price=price)["qty"])
    total = (total // 200) * 100
    half = total // 2
    if half < 100:
        return {"ok": False, "eval": ev, "orders": [], "gate_log": [], "why": "可卖股数不足两档(各≥100)"}
    built, gate_log = [], []
    legs = [(1, ev["p1"], total)] if abs(ev["p1"] - ev["p2"]) < 1e-6 \
        else [(1, ev["p1"], half), (2, ev["p2"], total - half)]
    for tier, px, q in legs:
        reason = "%s|%s|档%d vwap%.3f 斜率%+.2f%%" % (
            TAG_PREFIX, ev["scheme"], tier, ev["vwap"], ev["slope20_pct"])
        o = QBO.build_order(ev["code"], "", "sell", q, px, reason=reason,
                            tag_prefix=TAG_PREFIX, sim=False)
        if not o:
            continue
        allow, why, gate = G.check(dict(o, reason=reason))
        gate_log.append({"tier": tier, "price": px, "qty": q, "allow": allow, "why": why})
        if allow:
            built.append(o)
    res = {"ok": bool(built), "eval": ev, "orders": built, "gate_log": gate_log,
           "dry": dry, "place_result": None}
    if built and allow_place and not dry:
        res["place_result"] = QBO.submit_sell_orders(
            built, reason="趋势两档组合 %s" % ev["scheme"])
    return res


def run_once(dry=False, allow_place=True):
    """守护入口：只对 QMT 实盘持仓逐票评估；满足条件且过闸才投递。"""
    from qmt import qmt_live as QL
    out = []
    for p in (QL.load() or []):
        c6 = str(p.get("code") or "")[-6:]
        if not c6 or len(c6) != 6:
            continue
        r = plan(c6, dry=dry, allow_place=allow_place)
        if r.get("ok") or r.get("gate_log"):
            out.append({"code": c6, "scheme": (r.get("eval") or {}).get("scheme"),
                        "gate_log": r.get("gate_log"), "place_result": r.get("place_result")})
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser(description="通用做T趋势两档组合引擎")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--all", action="store_true", help="评估全部 QMT 持仓")
    ap.add_argument("--place", action="store_true")
    a = ap.parse_args()
    if a.all:
        import json
        print(json.dumps(run_once(dry=not a.place, allow_place=a.place), ensure_ascii=False, indent=1))
    else:
        import json
        print(json.dumps(plan(a.code, dry=not a.place, allow_place=a.place), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
