# -*- coding: utf-8 -*-
"""做T 1m 方向分流（2026-12-31，修复 588170 10:40 上冲误发正T低吸）。

问题根因：`rolling_t.plan_forward_t()` 只看「现价 < 静态 fwd_buy_below」与
「近 2min 斜率不再下行」，因此 10:40 588170 快速上冲 0.694→0.697（3根1m斜率
+0.43%、放量 3x、站上 VWAP +0.29%）时仍发 `ETF_FWD 低吸挂 0.690 / 目标卖 0.704`。
持仓状态下，上冲段应**反T高抛**（高抛后回落再低吸），而不是拿目标卖价反推低吸单。

判据（因果、无未来函数，只用当前及之前的 1m bar）：
  · 快速上冲 → ETF_REV：3根1m斜率 ≥ rally_slope_min_pct 且 现价高于当日 VWAP
    ≥ rally_vwap_min_pct（放量可确认，但不强制以免漏掉温和上冲）；
  · 持续下行 → HOLD：3根1m斜率 ≤ fall_slope_max_pct，不接飞刀；
  · 低位承接 → ETF_FWD：现价低于 VWAP（≤ dip_vwap_max_pct）且斜率不再下行；
  · 其余 → HOLD。

参数归位 `t_mode_config`（可在「操作参数」面板显示/编辑，按票可覆盖）。
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MINUTE_FILE = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")
HISTORY_DIR = os.path.join(ROOT, "data", "minute_history")


def _c6(raw):
    return "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]


def _full(c6):
    c6 = _c6(c6)
    if len(c6) != 6:
        return ""
    return ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6


def load_bars(c6, max_bars=None):
    """读当日 1m bar（旧→新）；优先 minute_export.json，回落 minute_history/YYYYMMDD.json。"""
    full = _full(c6)
    if not full:
        return []
    out = []
    try:
        d = json.load(open(MINUTE_FILE, encoding="utf-8"))
        bars = (d.get("bars") or {}).get(full + ".SH") or (d.get("bars") or {}).get(c6 + ".SH") \
            or (d.get("bars") or {}).get(full) or []
        out = [b for b in bars if isinstance(b, dict) and float(b.get("c") or 0) > 0]
    except Exception:  # noqa: BLE001
        pass
    if len(out) < 3:
        try:
            day = time.strftime("%Y%m%d")
            d = json.load(open(os.path.join(HISTORY_DIR, day + ".json"), encoding="utf-8"))
            bars = (d.get("bars") or {}).get(full + ".SH") or (d.get("bars") or {}).get(c6 + ".SH") or []
            out = [b for b in bars if isinstance(b, dict) and float(b.get("c") or 0) > 0]
        except Exception:  # noqa: BLE001
            pass
    return out[-max_bars:] if max_bars else out


def vwap_of(bars):
    """当日成交量加权均价（典型价=(h+l+c)/3）；无量时回落收盘均值。"""
    if not bars:
        return 0.0
    num = den = 0.0
    for b in bars:
        c = float(b.get("c") or 0)
        h = float(b.get("h") or c)
        l = float(b.get("l") or c)
        v = float(b.get("v") or 0)
        if v > 0:
            num += (h + l + c) / 3.0 * v
            den += v
    if den > 0:
        return num / den
    cl = [float(b.get("c") or 0) for b in bars if float(b.get("c") or 0) > 0]
    return sum(cl) / len(cl) if cl else 0.0


def volume_ratio(bars, n=3, base=10):
    """最近 n 根均量 / 之前 base 根均量（不足则保守 1.0）。"""
    if not bars or len(bars) < n + 3:
        return 1.0
    recent = [float(b.get("v") or 0) for b in bars[-n:]]
    prior = [float(b.get("v") or 0) for b in bars[-(n + base):-n]]
    if not prior:
        return 1.0
    p = statistics.median(prior)
    r = sum(recent) / len(recent)
    return r / p if p > 0 else 1.0


def features(c6, bars=None, price=None):
    """计算 3根1m斜率 / VWAP偏离 / 量比。"""
    bars = bars if bars is not None else load_bars(c6)
    if len(bars) < 3:
        return None
    cl = [float(b.get("c") or 0) for b in bars]
    if min(cl[-3:]) <= 0:
        return None
    px = float(price or 0) or cl[-1]
    slope = (cl[-1] / cl[-3] - 1.0) * 100.0
    slope5 = (cl[-1] / cl[-6] - 1.0) * 100.0 if len(cl) >= 6 else slope
    vw = vwap_of(bars)
    dev = (px / vw - 1.0) * 100.0 if vw > 0 else 0.0
    return {"price": px, "slope_3m_pct": round(slope, 3),
            "slope_5m_pct": round(slope5, 3), "vwap": round(vw, 4),
            "vwap_dev_pct": round(dev, 3), "vr": round(volume_ratio(bars), 2),
            "bars": len(bars), "last_t": str(bars[-1].get("t") or "")}


def volume_confirm(bars, cfg=None):
    """低吸高抛的量能/主动买盘确认（2026-12-31，修复 11:12 无量低吸）。

    口径（全因果，仅用当前及之前 1m）：
      · 近10根阳线均量 / 阴线均量 ≥ fwd_up_down_vr_min(1.0)：上涨放量、下跌缩量；
      · 或 近3根均量 / 前10根均量 ≥ fwd_r3_p10_min(1.1) 且 3m 斜率为正；
      · 3根量比 ≥ fwd_vr_min(0.90)（排除地量止跌被误读为承接）；
      · 现价相对 VWAP 偏离 ≤ fwd_vwap_dev_max_pct(+0.20%)（不在均价上方追低吸）。
    """
    bars = bars or []
    cfg = cfg or {}
    up_down_min = float(cfg.get("fwd_up_down_vr_min", 1.0))
    r3_p10_min = float(cfg.get("fwd_r3_p10_min", 1.1))
    vr_min = float(cfg.get("fwd_vr_min", 0.90))
    dev_max = float(cfg.get("fwd_vwap_dev_max_pct", 0.20))
    if len(bars) < 13:
        return {"ok": False, "why": "1m样本不足(<13)", "up_down_vr": 1.0, "r3_p10": 1.0}
    up = [float(b.get("v") or 0) for b in bars[-10:] if float(b.get("c") or 0) >= float(b.get("o") or 0)]
    dn = [float(b.get("v") or 0) for b in bars[-10:] if float(b.get("c") or 0) < float(b.get("o") or 0)]
    u = sum(up) / len(up) if up else 0.0
    d = sum(dn) / len(dn) if dn else 0.0
    up_down = u / d if d > 0 else (2.0 if u > 0 else 1.0)
    r3 = [float(b.get("v") or 0) for b in bars[-3:]]
    p10 = [float(b.get("v") or 0) for b in bars[-13:-3]]
    r3_p10 = (sum(r3) / 3) / (sum(p10) / 10) if sum(p10) > 0 else 1.0
    vr3 = volume_ratio(bars)
    cl = [float(b.get("c") or 0) for b in bars]
    slope3 = (cl[-1] / cl[-3] - 1.0) * 100.0 if min(cl[-3:]) > 0 else 0.0
    dev = (cl[-1] / vwap_of(bars) - 1.0) * 100.0 if vwap_of(bars) > 0 else 0.0
    active_buy = (up_down >= up_down_min) or (r3_p10 >= r3_p10_min and slope3 >= 0.15)
    ok = active_buy and vr3 >= vr_min and dev <= dev_max
    why = ("量能确认：阳/阴量比%.2f、近3/前10量比%.2f、3m量比%.2f、VWAP偏离%+.2f%% → %s"
           % (up_down, r3_p10, vr3, dev, "支持低吸" if ok else "不支持低吸"))
    return {"ok": ok, "why": why, "up_down_vr": round(up_down, 2),
            "r3_p10": round(r3_p10, 2), "vr3": round(vr3, 2),
            "vwap_dev_pct": round(dev, 3), "slope3": round(slope3, 3)}


def judge(c6, bars=None, price=None, cfg=None):
    """返回 {'action': ETF_REV/ETF_FWD/HOLD, ...features, 'why': str}。"""
    c6 = _c6(c6)
    bars = bars if bars is not None else load_bars(c6)
    f = features(c6, bars=bars, price=price)
    if not f:
        return {"code": c6, "action": "HOLD", "why": "1m窗口不足，不做方向分流"}
    if cfg is None:
        try:
            from t import t_mode_config as MC
            cfg = MC.effective(c6)
        except Exception:  # noqa: BLE001
            cfg = {}
    rally_slope = float(cfg.get("rally_slope_min_pct", 0.25))
    rally_dev = float(cfg.get("rally_vwap_min_pct", 0.15))
    fall_slope = float(cfg.get("fall_slope_max_pct", -0.30))
    dip_dev = float(cfg.get("dip_vwap_max_pct", -0.05))

    if f["slope_3m_pct"] >= rally_slope and f["vwap_dev_pct"] >= rally_dev:
        act = "ETF_REV"
        why = ("1m快速上冲(3m斜率%+.2f%%/5m%+.2f%%，VWAP%s上方%+.2f%%，量比%.1f)→反T高抛而非低吸"
               % (f["slope_3m_pct"], f["slope_5m_pct"], f["vwap"], f["vwap_dev_pct"], f["vr"]))
    elif f["slope_3m_pct"] <= fall_slope:
        act = "HOLD"
        why = "1m持续下行(3m斜率%+.2f%%)→不接飞刀" % f["slope_3m_pct"]
    elif f["vwap_dev_pct"] <= dip_dev and f["slope_3m_pct"] >= fall_slope:
        vc = volume_confirm(bars, cfg)
        if vc["ok"]:
            act = "ETF_FWD"
            why = ("VWAP%s下方%+.2f%%且3m斜率%+.2f%%企稳；%s→正T低吸"
                   % (f["vwap"], f["vwap_dev_pct"], f["slope_3m_pct"], vc["why"]))
        elif f["vwap_dev_pct"] >= rally_dev and f["slope_3m_pct"] >= 0:
            act = "ETF_REV"
            why = ("VWAP上方%+.2f%%但无量能确认(%s)→不低吸，改反T高抛"
                   % (f["vwap_dev_pct"], vc["why"]))
        else:
            act = "HOLD"
            why = ("低位但无量能确认(%s)→观望不高抛也不低吸" % vc["why"])
    else:
        vc = volume_confirm(bars, cfg)
        act = "HOLD"
        why = ("方向未明(3m斜率%+.2f%%/VWAP偏离%+.2f%%)→观望"
               % (f["slope_3m_pct"], f["vwap_dev_pct"]))
        if not vc["ok"]:
            why += "；" + vc["why"] + "，不低吸也不追高抛"
    return dict(f, code=c6, action=act, why=why,
                volume_confirm=volume_confirm(bars, cfg))


def make_reverse_row(h, f=None, price=None):
    """快速上冲时构造反T高抛行：卖价取 VWAP+0.3% 与动态卖档的较高者，买回=sell-step。"""
    c6 = _c6(h.get("code"))
    full = _full(c6)
    f = f or judge(c6)
    if f.get("action") != "ETF_REV":
        return None
    px = float(price or 0) or float(f["price"] or 0)
    if not px:
        try:
            from market.rt_quote import rt_quote
            q = rt_quote([full]) or {}
            for k, v in q.items():
                if str(k)[-6:] == c6 and float((v or {}).get("price") or 0) > 0:
                    px = float(v["price"])
                    break
        except Exception:  # noqa: BLE001
            pass
    px = px or float(f["price"] or 0)
    try:
        from t import t_mode_config as MC
        cfg = MC.effective(c6)
    except Exception:  # noqa: BLE001
        cfg = {}
    add = float(cfg.get("reverse_sell_vwap_add_pct", 0.3)) / 100.0
    sell = max(px * (1 + 0.004), f["vwap"] * (1 + add))
    tick = 0.001 if px < 1 else 0.01
    nd = 3 if px < 1 else 2
    # 与当日动态卖档对齐：不低于 VWAP+0.3% 的最小卖档
    try:
        from t import rolling_t as RT
        snaps = RT._snaps(full)
        lt = RT._levels(full, px, snaps) or {}
        st = [x for x in (lt.get("sell_tiers") or []) if x >= sell]
        if st:
            sell = min(st)
    except Exception:  # noqa: BLE001
        pass
    sell = round(round(sell, nd) / tick) * tick
    sell = round(sell, nd)
    step = max(2 * tick, round(px * 0.006 / tick) * tick) if px >= 1 else 0.006
    buy = round(round(sell - step, nd) / tick) * tick
    buy = round(buy, nd)
    hold = int(h.get("can_use") or h.get("qty") or 0)
    try:
        from t import t_lot as TL
        qty = int(TL.decide(c6, hold=hold, price=px, allow_upgrade=False)["qty"])
    except Exception:  # noqa: BLE001
        qty = min(20000, (hold // 100) * 100)
    qty = min(qty, (hold // 100) * 100)
    qty = (qty // 100) * 100
    if qty < 100 or sell <= px or buy <= 0:
        return None
    return {"code": c6, "name": h.get("name") or c6, "action": "ETF_REV",
            "price": px, "sell_price": sell, "buy_price": buy, "qty": qty,
            "qty_note": "1m方向分流反T高抛(%d股)" % qty,
            "timing": f, "why": f["why"] + "；高抛%.3f/回落接回%.3f" % (sell, buy),
            "ts": time.strftime("%Y-%m-%d %H:%M:%S")}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="588170")
    a = ap.parse_args()
    print(json.dumps(judge(a.code), ensure_ascii=False, indent=1))
