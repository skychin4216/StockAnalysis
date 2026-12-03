"""短线多因子评分（core.algorithms.short_term_factors）。

用户诉求：短线偏弱不是"严格不严格"的问题，是没选到会涨的票——要综合
「环境 + 资金流向 + 资金轮动 + 季节炒作预期」提前布局，而不是只看 K 线。

本模块把四路因子合成为 short_term_score(0~100)：
  1) 环境 market_state（BULLISH/OSCILLATION/BEARISH/CRASH）权重
  2) 动量 momentum（本地，从 snaps 算 5/20 日收益）——资金轮动在个股层面的映射
  3) 资金流 _stock_fundflow.score（需网络；不可达降级为中性）
  4) 季节/事件催化 _event_kb.eff_map（本地读 event_library.json，无网络）

所有网络依赖均 try/except 降级，保证离线也能跑（评分退化为 环境+动量+事件）。
板块轮动已在候选池（candidates_quant.json 的「板块轮动」组）呈现，auto_trader 直接消费。
"""
from __future__ import annotations

import os
import sys

_SMALL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

_ENV_W = {"BULLISH": 1.0, "OSCILLATION": 0.6, "BEARISH": 0.3, "CRASH": 0.0}


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _momentum(snaps):
    if not snaps or len(snaps) < 21:
        return 0.0
    c = [float(s["close"]) for s in snaps]
    r5 = (c[-1] / c[-6] - 1) * 100 if len(c) > 6 else 0.0
    r20 = (c[-1] / c[-21] - 1) * 100 if len(c) > 21 else 0.0
    return 0.6 * r5 + 0.4 * r20


def short_term_score(secid, snaps, asof=None, market_state="OSCILLATION",
                     ev_map=None, name=""):
    """返回 {score, reasons[], flow_signal, momentum, event_bonus, env}。"""
    reasons = []
    score = 0.0

    env_w = _ENV_W.get(market_state, 0.6)
    score += 30 * env_w
    reasons.append("环境(%s)+%.0f" % (market_state, 30 * env_w))

    mom = _momentum(snaps)
    score += _clamp(mom * 2.5, -15, 20)
    reasons.append("动量%.1f%%%+d" % (mom, _clamp(mom * 2.5, -15, 20)))

    # 资金流（需网络）
    flow_signal = "WATCH"
    try:
        from stock.stock_fundflow import score as fscore
        code6 = secid[-6:] if secid[:2] in ("sh", "sz") else secid
        f = fscore(code6, snaps=snaps)
        sig = f.get("signal")
        flow_signal = sig or "WATCH"
        fmap = {"STRONG_BUY": 35, "BUY": 22, "WATCH": 8, "SKIP": -10}
        add = fmap.get(flow_signal, 8)
        score += add
        reasons.append("资金流(%s)%+d" % (flow_signal, add))
    except Exception:  # noqa: BLE001
        reasons.append("资金流(离线降级)+0")

    # 季节/事件催化（本地）
    event_bonus = 0.0
    if ev_map:
        hay = ((name or "") + " " + (secid or ""))
        for k, v in ev_map.items():
            if k and k in hay:
                event_bonus += v
        if event_bonus:
            add = _clamp(event_bonus * 0.5, -10, 20)
            score += add
            reasons.append("事件催化%+d" % add)
    else:
        reasons.append("事件(无活跃)+0")

    score = max(0, min(100, score))
    return {"score": round(score, 1), "reasons": reasons, "flow_signal": flow_signal,
            "momentum": round(mom, 1), "event_bonus": round(event_bonus, 1),
            "env": market_state}


def event_map(asof=None):
    """读 event_library 的 eff_map（活跃事件→delta）。离线可用。"""
    try:
        from news.event_kb import eff_map
        return eff_map(asof or "")
    except Exception:  # noqa: BLE001
        return {}
