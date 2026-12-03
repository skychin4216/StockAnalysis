"""quant_pick：自动量化精选（core.algorithms）。

在候选池(candidates_quant.json 已通过基础技术闸)之上叠加六层闸门，精筛 ≤1 只、
5 日内上涨概率高的票（测试阶段每只 100 手，持有 ≤5 日统计盈率）。

设计哲学（用户诉求）：
  · 不是"严格不严格"的问题，是没选到会涨的票 → 多层闸门 + 综合打分 + 强制空仓开关。
  · 涨的概率 = 真金白银流入(量价齐升) + 大盘环境配合 + 主力没在跑 + 有催化剂预期。
  · 拓普教训：缩量十字星/无量反弹/趋势走平 → 坚决淘汰（L1 量能闸门最高优先）。

纯逻辑：所有行情/特征由调用方以 snaps / flow_override 传入，本模块不发起网络请求，
便于离线回测（quant_backtest.py）。实时运行由 auto_trader 注入真实资金流信号。
"""
from __future__ import annotations

import math


# ───────────────────────────── 工具 ─────────────────────────────
def _ma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def _avg(vals, n):
    if not vals:
        return 0.0
    if len(vals) < n:
        return sum(vals) / len(vals)
    return sum(vals[-n:]) / n


def _slope(closes, n=5):
    """简单线性回归斜率（百分比/日）。"""
    if len(closes) < n + 1:
        return 0.0
    y = closes[-(n + 1):]
    x = list(range(len(y)))
    mx = sum(x) / len(x)
    my = sum(y) / len(y)
    num = sum((x[i] - mx) * (y[i] - my) for i in range(len(x)))
    den = sum((x[i] - mx) ** 2 for i in range(len(x)))
    if den == 0 or my <= 0:
        return 0.0
    return (num / den) / my * 100


def _avg_amt(snaps):
    sub = snaps[-20:]
    if not sub:
        return 0.0
    return sum(float(s.get("volume") or 0) * float(s["close"]) * 100 for s in sub) / len(sub)


def regime_of(snaps):
    """局部行情：bull=多头加速 / bear=趋势向下 / osc=震荡。与 quant_backtest 口径一致。"""
    closes = [float(s["close"]) for s in snaps[-30:]]
    ma5 = _ma(closes, 5)
    ma20 = _ma(closes, 20)
    if ma5 is None or ma20 is None:
        return "osc"
    slope = _slope(closes, 20)
    ma_ok = ma5 > ma20
    if ma_ok and slope > 0:
        return "bull"
    if slope < 0:
        return "bear"
    return "osc"


def _amt_bucket(a):
    """市值代理（日均成交额，元）→ 桶。避免小票(<0.3亿)与纯机构大盘(>10亿)。"""
    if a < 3e7:
        return "小票(<0.3亿)"
    if a < 3e8:
        return "中小(0.3-3亿)"
    if a < 1e9:
        return "中大盘(3-10亿)"
    return "机构大盘(>10亿)"


def _build_diagnosis(out):
    """对 pick() 的全量结果(含 killed)做自我诊断：淘汰原因 + 选入行情 + 选入市值桶。"""
    total = len(out)
    kills = {}
    reg = {"bull": 0, "osc": 0, "bear": 0}
    buck = {"小票(<0.3亿)": 0, "中小(0.3-3亿)": 0, "中大盘(3-10亿)": 0, "机构大盘(>10亿)": 0}
    for r in out:
        k = r.get("killed")
        if k:
            head = k.split(":", 1)[0]
            kills[head] = kills.get(head, 0) + 1
        else:
            reg[r.get("regime", "osc")] = reg.get(r.get("regime", "osc"), 0) + 1
            buck[r.get("amt_bucket", "中小(0.3-3亿)")] = buck.get(r.get("amt_bucket", "中小(0.3-3亿)"), 0) + 1
    return {"total": total, "kills": kills, "regime": reg, "buckets": buck}


def print_diagnosis(diag):
    """正式代码自诊断输出：淘汰原因 + 选入行情 + 选入市值桶。"""
    print("[quant_pick 自诊断] 候选 %d" % diag["total"])
    print("  淘汰原因: " + ", ".join("%s=%d" % (k, v) for k, v in sorted(diag["kills"].items(), key=lambda x: -x[1])))
    print("  选入行情: " + ", ".join("%s=%d" % (k, v) for k, v in diag["regime"].items()))
    print("  选入市值桶: " + ", ".join("%s=%d" % (k, v) for k, v in diag["buckets"].items()))


# ───────────────────────── 默认参数（回测调优） ─────────────────────────
DEFAULT_PARAMS = {
    "doji_body": 1.5,        # 十字星实体占比阈值(%)
    "up_dn_vol": 1.4,        # 上涨日量/下跌日量下限（回测调优）
    "min_turnover": 1.5,     # 20日均换手下限(%)（回测调优）
    "min_amount": 8e7,       # 20日均成交额下限(元, 0.8亿)（回测调优）
    "max_amount": 1e9,       # 20日均成交额上限(元, 10亿)：剔除纯机构大盘(弹性差、难超额)
    "pullback_dd": 0.04,     # 回踩反弹闸门：要求近20日曾回撤≥4%（抱团超跌弹性，非追高）
    "w_env": 0.20, "w_flow": 0.30, "w_vol": 0.20,
    "w_herd": 0.15, "w_evt": 0.10, "w_mom": 0.05,
    "bearish_strict": True,  # 熊市仅允许 强资金+非投机
    "force_empty": True,     # 无候选通过则空仓（宁可不动）
}


# ───────────────────────── L1 量能确认闸门（拓普教训） ─────────────────────────
def volume_confirm_gate(snaps, params):
    """返回 (passed, reason, vol_score 0~1)。"""
    if not snaps or len(snaps) < 25:
        return False, "数据不足", 0.0
    sub = snaps[-30:]
    closes = [float(s["close"]) for s in sub]
    vols = [float(s.get("volume") or 0) for s in sub]
    has_turn = any(s.get("turnover") is not None for s in sub)
    turns = [float(s["turnover"]) for s in sub if s.get("turnover") is not None] if has_turn else None

    avg20 = _avg(vols, 20)

    # 缩量十字星：近 2-3 日 doji 且量<0.6*20日均量 → 淘汰
    doji = 0
    for s in sub[-3:]:
        o = float(s["open"]); c = float(s["close"]); h = float(s["high"]); l = float(s["low"])
        mid = (h + l) / 2 if (h + l) > 0 else c
        body = abs(c - o) / mid if mid > 0 else 0
        v = float(s.get("volume") or 0)
        if body < (params["doji_body"] / 100.0) and v < 0.6 * avg20:
            doji += 1
    if doji >= 2:
        return False, "近%d日缩量十字星(无量假反弹)" % doji, 0.0

    # 上涨须放量：近 5 日 上涨日量/下跌日量 >= up_dn_vol
    rec = sub[-6:]
    upv = dnv = 0.0
    for i in range(1, len(rec)):
        if rec[i]["close"] > rec[i - 1]["close"]:
            upv += float(rec[i].get("volume") or 0)
        else:
            dnv += float(rec[i].get("volume") or 0)
    ratio = (upv / dnv) if dnv > 0 else (10.0 if upv > 0 else 0.5)
    if ratio < params["up_dn_vol"]:
        return False, "涨量/跌量=%.2f<%.2f(无量反弹)" % (ratio, params["up_dn_vol"]), 0.0

    # 流动性下限：日均换手>=min_turnover% 且 日均成交额>=min_amount
    at = (sum(turns[-20:]) / min(20, len(turns))) if turns else 0.0
    if turns is not None and at < params["min_turnover"]:
        return False, "换手%.2f%%<%g%%" % (at, params["min_turnover"]), 0.0
    amt = [vols[i] * closes[i] * 100 for i in range(len(vols))]  # 手*100*股*价=元
    avg_amt = _avg(amt, 20)
    if avg_amt < params["min_amount"]:
        return False, "成交额%.2f亿<%.2f亿" % (avg_amt / 1e8, params["min_amount"] / 1e8), 0.0
    mx = params.get("max_amount", 0) or 0
    if mx and avg_amt > mx:
        return False, "成交额%.2f亿>%.2f亿(纯机构大盘,弹性差)" % (avg_amt / 1e8, mx / 1e8), 0.0

    # 趋势非走平：MA5>MA20 且 MA5斜率>0
    ma5 = _ma(closes, 5); ma20 = _ma(closes, 20)
    if ma5 is None or ma20 is None or ma5 <= ma20:
        return False, "MA5<=MA20(趋势走平)", 0.0
    if _slope(closes, 5) <= 0:
        return False, "MA5斜率<=0(无加速度)", 0.0

    # 回踩反弹闸门：上升趋势中近期出现过回撤(>=pullback_dd)才作为放量回拉候选
    # （用户论点：抱团票跌多了又拉起，弹性大；纯追高不入选）
    pdd = params.get("pullback_dd", 0.0)
    if pdd and len(closes) >= 20:
        peak20 = max(closes[-20:])
        rdd = (closes[-1] / peak20 - 1) if peak20 > 0 else 0.0
        if rdd > -pdd:
            return False, "近20日无回撤(非回踩反弹,rdd=%.1f%%)" % (rdd * 100), 0.0

    vol_score = min(1.0, 0.5 + 0.25 * (ratio - 1.2) + 0.25 * min(1.0, at / 2.0 if turns else 0.5))
    return True, "量能通过(涨量比%.2f 换手%.2f%% 额%.1f亿)" % (
        ratio, at if turns else 0.0, avg_amt / 1e8), round(vol_score, 3)


# ───────────────────────── L2 资金流入闸门 ─────────────────────────
def flow_gate(flow_signal, snaps, reasons, params):
    """flow_signal: STRONG_BUY/BUY/WATCH/SKIP。
    例外-水下低吸：阴线 + 上涨趋势(多头) + 价格在水下(close<MA20) → 允许但降权，标记待回溯。"""
    if flow_signal in ("STRONG_BUY", "BUY"):
        return True, 1.0
    sub = snaps[-30:]
    closes = [float(s["close"]) for s in sub]
    ma5 = _ma(closes, 5); ma20 = _ma(closes, 20)
    c = closes[-1]
    today_down = sub[-1]["close"] < sub[-1]["open"]
    up_trend = (ma5 is not None and ma20 is not None and ma5 > ma20 and _slope(closes, 20) > 0)
    if today_down and up_trend and c < ma20:
        reasons.append("水下低吸例外(阴线+多头水下,待回溯)")
        return True, 0.4
    return False, 0.0


def env_gate(market_state, params):
    if market_state == "CRASH":
        return False
    if market_state == "BEARISH" and params.get("bearish_strict", True):
        return "BEARISH_RESTRICT"
    return True


# ───────────────────────── L6 综合打分 + 排名 + 强制空仓 ─────────────────────────
def pick(picks, store, market_state="OSCILLATION", ev_map=None,
         params=None, max_per_round=1, flow_override=None, diagnose=False):
    """picks: 候选(含 secid/name/period/ratio/pass)。
    flow_override: {secid: signal} 离线回测时提供（避免网络）；否则实时调用 short_term_score。
    diagnose=True 时结果额外带 diagnosis(淘汰原因/选入行情/选入市值桶)，供正式代码自诊断。
    返回 {picks: 入围(≤max_per_round, 按 final 降序), all: 全量(含 killed 原因)}。"""
    params = dict(DEFAULT_PARAMS) if params is None else dict(params)
    ev_map = ev_map or {}
    flow_override = flow_override or {}
    from core.algorithms.herding import batch as herding_batch
    secids = [p["secid"] for p in picks]
    herd = herding_batch(secids, store or {})

    out = []
    for p in picks:
        snaps = (store.get(p["secid"], {}).get("snaps") or [])[-120:]
        regime = regime_of(snaps)
        amt_bucket = _amt_bucket(_avg_amt(snaps))
        # L1
        vp, vmsg, vscore = volume_confirm_gate(snaps, params)
        if not vp:
            out.append(dict(p, killed="L1:" + vmsg, regime=regime, amt_bucket=amt_bucket)); continue
        # L2（资金流）
        if p["secid"] in flow_override:
            sig = flow_override[p["secid"]]
            reasons = ["资金流(回溯代理)%s" % sig]
        else:
            from core.algorithms.short_term_factors import short_term_score
            sts = short_term_score(p["secid"], snaps, asof=None,
                                   market_state=market_state, ev_map=ev_map, name=p["name"])
            sig = sts["flow_signal"]; reasons = list(sts["reasons"])
        fp, fscore = flow_gate(sig, snaps, reasons, params)
        if not fp:
            out.append(dict(p, killed="L2:资金%s(净流出/跳过)" % sig, regime=regime, amt_bucket=amt_bucket)); continue
        # L3 环境
        eg = env_gate(market_state, params)
        if eg is False:
            out.append(dict(p, killed="L3:大盘CRASH", regime=regime, amt_bucket=amt_bucket)); continue
        restrict = (eg == "BEARISH_RESTRICT")
        # L4 抱团
        h = herd.get(p["secid"], {})
        label = h.get("label", "混合")
        elasticity = h.get("oversold_elasticity", 0.0) or 0.0
        # L5/L6 打分
        env_w = {"BULLISH": 1.0, "OSCILLATION": 0.6, "BEARISH": 0.3, "CRASH": 0.0}.get(market_state, 0.6)
        mom = 0.0
        if snaps and len(snaps) >= 21:
            cc = [float(s["close"]) for s in snaps]
            mom = (0.6 * (cc[-1] / cc[-6] - 1) * 100) + (0.4 * (cc[-1] / cc[-21] - 1) * 100)
        evt = 0.0
        if ev_map:
            hay = (p.get("name", "") + " " + p.get("secid", ""))
            for k, v in ev_map.items():
                if k and k in hay:
                    evt += v
        score = (params["w_env"] * env_w + params["w_flow"] * fscore + params["w_vol"] * vscore
                 + params["w_herd"] * min(1.0, elasticity * 2.2) + params["w_evt"] * min(1.0, evt / 20.0)
                 + params["w_mom"] * min(1.0, max(0.0, mom) / 10.0))
        if label == "投机":
            score *= 0.5
            reasons.append("投机票降权x0.5")
        if restrict and not (sig in ("STRONG_BUY", "BUY") and label != "投机"):
            out.append(dict(p, killed="L3:熊市仅允许强资金+非投机", regime=regime, amt_bucket=amt_bucket)); continue
        out.append(dict(p, final=round(score, 4), reasons=reasons, flow_signal=sig,
                        herding_label=label, elasticity=round(elasticity, 3), vol_score=vscore,
                        regime=regime, amt_bucket=amt_bucket))
    survived = [r for r in out if "killed" not in r]
    survived.sort(key=lambda x: -x["final"])
    result = {"picks": survived[:max_per_round], "all": out}
    if diagnose:
        result["diagnosis"] = _build_diagnosis(out)
    return result


if __name__ == "__main__":
    # 自测：用当日候选池跑一次（需 candidates_quant.json）
    import json, os
    _ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cf = os.path.join(_ROOT, "AutoQuant", "data", "candidates_quant.json")
    if not os.path.exists(cf):
        print("无 candidates_quant.json，先跑选股")
    else:
        from core.algorithms.auto_trader import load_candidates
        picks, err = load_candidates()
        if err:
            print(err)
        else:
            store = {}
            try:
                from kline.kline_store import load_store
                store = load_store()
            except Exception:
                pass
            ev_map = {}
            try:
                from core.algorithms.short_term_factors import event_map
                ev_map = event_map()
            except Exception:
                pass
            res = pick([x for x in picks if x["ratio"] >= 0.5 and x["pass"] >= 5],
                       store, "OSCILLATION", ev_map, diagnose=True)
            print("入围 %d / 候选 %d" % (len(res["picks"]), len(res["all"])))
            if "diagnosis" in res:
                print_diagnosis(res["diagnosis"])
            for p in res["picks"]:
                print("  %s %s 综合%.3f 资金%s 抱团%s" % (
                    p["secid"], p["name"], p["final"], p["flow_signal"], p["herding_label"]))
            killed = [r for r in res["all"] if "killed" in r]
            print("淘汰 %d（前5）：" % len(killed))
            for r in killed[:5]:
                print("  %s %s -> %s" % (r["secid"], r["name"], r["killed"]))
