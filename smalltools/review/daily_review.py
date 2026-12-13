# -*- coding: utf-8 -*-
"""综合复盘 v1（2026-12-11 用户需求）。

把六类对象放进同一份收盘复盘：
  ① 大盘阶段 + 六指标（MACD/BB/WR/KDJ/OBV/ATR/VOL）→ 仓位上限
  ② 股池埋伏（共振+六维+D型+强势）
  ③ 当日选股（来源/入选价/信号组合/D+1~D+5）
  ④ 持仓管理（建仓/正T/反T/减仓/清仓 + QMT 执行回执）
  ⑤ 竞价龙头（auction_leaders + 前向）
  ⑥ 行业/概念（20日上涨天数 / 20日涨幅 / 规律）

口径来自：
  - E:\\Android\\refer_docs\\大盘与个股六指标量价共振分析与持仓管理框架.md
  - docs/量化统计与算法手册.md §164.9（四信号组合）
  - 已有 smalltools/review/signal_review.py / qmt_monitor 巡诊

产出：
  output/review/daily_review_<asof>.md
  data/stats_archive/daily_review_<asof>.json
"""
from __future__ import print_function

import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for p in (TOOLS, os.path.join(TOOLS, "wave"), os.path.join(TOOLS, "resonance"),
          os.path.join(TOOLS, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kline import kline_store as K  # noqa: E402
from resonance.resonance_gate import res_maps  # noqa: E402
from wave import wave_point6 as P6  # noqa: E402
from tools.turning_d import turning_d_signal  # noqa: E402
from phase import phase4_indicators as PI  # noqa: E402

PUSH = os.path.join(ROOT, "data", "push_latest.json")
AMBUSH = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
ORDERS = os.path.join(ROOT, "data", "qmt_bridge", "orders.json")
FILLS = os.path.join(ROOT, "data", "qmt_bridge", "fills.json")
AUCTION = os.path.join(ROOT, "data", "qmt_bridge", "auction_leaders.json")
SECTOR_HIST = os.path.join(ROOT, "data", "sector_flow_hist.json")
OUT_MD = os.path.join(ROOT, "output", "review")
OUT_JSON = os.path.join(ROOT, "data", "stats_archive")


def _f(v, d=0.0):
    try:
        return float(v if v not in (None, "", "-") else d)
    except (TypeError, ValueError):
        return d


def _norm(code):
    s = str(code or "").strip().lower()
    d = "".join(x for x in s if x.isdigit())
    if len(d) != 6:
        return s
    return ("sh" if d[0] in "659" else "bj" if d[0] == "8" else "sz") + d


def _find_i(snaps, day):
    """信号日索引：优先当日，其次最近一个 <= 信号日的交易日。"""
    day = str(day or "")[:10]
    for i, b in enumerate(snaps):
        if str(b.get("date") or "")[:10] >= day:
            return i
    for i in range(len(snaps) - 1, -1, -1):
        if str(snaps[i].get("date") or "")[:10] <= day:
            return i
    return None


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _ema(v, n):
    a = 2.0 / (n + 1)
    out = [v[0]] if v else []
    for x in v[1:]:
        out.append(x * a + out[-1] * (1 - a))
    return out


def _sma(v, n, i):
    if i + 1 < n:
        return None
    w = v[i - n + 1:i + 1]
    return sum(w) / n


def _wr(h, l, c, n, i):
    if i + 1 < n:
        return None
    hh = max(h[i - n + 1:i + 1]); ll = min(l[i - n + 1:i + 1])
    return (hh - c[i]) / (hh - ll) * 100 if hh > ll else 50.0


def _rsi(c, n, i):
    if i < n:
        return None
    g = l = 0.0
    for k in range(i - n + 1, i + 1):
        d = c[k] - c[k - 1]
        g += d if d > 0 else 0
        l += -d if d < 0 else 0
    return 100 * g / (g + l) if g + l > 0 else 50.0


def _indicators(snaps, i=None):
    """六指标 + VOL，返回 dict；只用 <=i 数据。"""
    i = len(snaps) - 1 if i is None else i
    if i < 35:
        return {}
    c = [_f(x.get("close")) for x in snaps[:i + 1]]
    h = [_f(x.get("high")) or _f(x.get("close")) for x in snaps[:i + 1]]
    l = [_f(x.get("low")) or _f(x.get("close")) for x in snaps[:i + 1]]
    v = [_f(x.get("volume")) for x in snaps[:i + 1]]
    out = {"close": c[-1], "ma5": _sma(c, 5, i), "ma10": _sma(c, 10, i),
           "ma20": _sma(c, 20, i), "ma60": _sma(c, 60, i)}
    # MACD
    e12, e26 = _ema(c, 12), _ema(c, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    out["dif"], out["dea"] = dif[-1], dea[-1]
    out["macd_hist"] = 2 * (dif[-1] - dea[-1])
    out["dif_prev"] = dif[-2] if len(dif) > 1 else dif[-1]
    # BB
    if i >= 19:
        w = c[-20:]; ma = sum(w) / 20
        sd = (sum((x - ma) ** 2 for x in w) / 20) ** 0.5
        up, dn = ma + 2 * sd, ma - 2 * sd
        out["pct_b"] = (c[-1] - dn) / (up - dn) * 100 if up > dn else 50
        out["bbw"] = (up - dn) / ma * 100 if ma else 0
        out["bbw_prev"] = None
        if i >= 24:
            w2 = c[-25:-5]; m2 = sum(w2) / 20
            s2 = (sum((x - m2) ** 2 for x in w2) / 20) ** 0.5
            out["bbw_prev"] = (4 * s2) / m2 * 100 if m2 else 0
    # WR / RSI
    out["wr10"] = _wr(h, l, c, 10, i)
    out["wr6"] = _wr(h, l, c, 6, i)
    out["rsi6"] = _rsi(c, 6, i)
    out["rsi12"] = _rsi(c, 12, i)
    # KDJ
    if i >= 8:
        k, d = 50.0, 50.0
        for j in range(i - 8, i + 1):
            hh, ll = max(h[j - 8:j + 1]), min(l[j - 8:j + 1])
            rsv = (c[j] - ll) / (hh - ll) * 100 if hh > ll else 50
            k = 2 / 3 * k + 1 / 3 * rsv
            d = 2 / 3 * d + 1 / 3 * k
        out["kdj_j"] = 3 * k - 2 * d
        out["kdj_k"], out["kdj_d"] = k, d
    # OBV
    obv = [0.0]
    for j in range(1, len(c)):
        obv.append(obv[-1] + (v[j] if c[j] > c[j - 1] else -v[j] if c[j] < c[j - 1] else 0))
    out["obv"] = obv[-1]
    out["obv_chg5"] = (obv[-1] / obv[-6] - 1) * 100 if len(obv) > 6 and obv[-6] else 0
    # ATR14
    tr = []
    for j in range(max(1, i - 13), i + 1):
        tr.append(max(h[j] - l[j], abs(h[j] - c[j - 1]), abs(l[j] - c[j - 1])))
    out["atr14"] = sum(tr) / len(tr) if tr else 0
    out["atr_pct"] = out["atr14"] / c[-1] * 100 if c[-1] else 0
    # VOL ratio
    out["vol_ratio"] = v[-1] / (sum(v[-6:-1]) / 5) if len(v) >= 6 and sum(v[-6:-1]) else 0
    out["bias20"] = (c[-1] / out["ma20"] - 1) * 100 if out["ma20"] else 0
    out["stage"] = _stage(out)
    return out


def _stage(x):
    c = x.get("close") or 0
    ma20, ma60 = x.get("ma20") or 0, x.get("ma60") or 0
    bias = x.get("bias20") or 0
    if ma60 and c < ma60 and (x.get("vol_ratio") or 0) > 1.5:
        return "破位走坏"
    if ma20 and c < ma20:
        return "急涨回踩/分歧"
    if bias > 10:
        return "极端乖离高点"
    if (x.get("macd_hist") or 0) > 0 and c > ma20:
        return "趋势向上"
    return "震荡/待确认"


def _signals(snaps, i):
    res, p6, d, strong = 0, False, False, False
    try:
        bm, _ = res_maps(snaps[:i + 1], tol=0)
        res = int(bm.get(i, 0) or 0)
    except Exception:
        pass
    try:
        ind = P6.compute_all(snaps[:i + 1])
        p6 = bool(ind and P6.buy_point(snaps[:i + 1], i, ind=ind).get("ok"))
    except Exception:
        pass
    try:
        d = bool(turning_d_signal(snaps[:i + 1], i, ind=PI.compute(snaps[:i + 1]))[0])
    except Exception:
        pass
    try:
        c = [_f(x.get("close")) for x in snaps[:i + 1]]
        strong = sum(c[-5:]) / 5 > sum(c[-10:]) / 10 > sum(c[-20:]) / 20
    except Exception:
        pass
    return {"resonance": res, "six": p6, "d": d, "strong": strong}


def _fwd(snaps, i, entry):
    out = {}
    for n in (1, 3, 5):
        win = snaps[i + 1:i + 1 + n]
        if len(win) < n or entry <= 0:
            out["d%d" % n] = None
            continue
        cl = _f(win[-1].get("close"))
        hi = max(_f(b.get("high")) or _f(b.get("close")) for b in win)
        out["d%d" % n] = {"close%": round((cl / entry - 1) * 100, 2),
                          "high%": round((hi / entry - 1) * 100, 2)}
    return out


def _index_block(store):
    snaps = (store.get("sh000001") or {}).get("snaps") or (store.get("sh000001") or {}).get("bars") or []
    if not snaps:
        return {"text": "上证指数无数据"}
    ind = _indicators(snaps)
    ma20, ma60 = ind.get("ma20") or 0, ind.get("ma60") or 0
    c = ind.get("close") or 0
    if ma60 and c < ma60 and ma20 and c < ma20:
        cap, st = "≤10% 或空仓", "破位"
    elif ma20 and c < ma20:
        cap, st = "≤30%", "弱势"
    elif ma60 and c < ma60:
        # 短期站上 MA20、但仍在 MA60 下方：修复中，不是破位。
        cap, st = "30%~40%", "修复中"
    elif ind.get("bias20", 0) > 8:
        cap, st = "70%~90%（不过热追）", "强势偏热"
    else:
        cap, st = "40%~60%", "震荡/强势"
    return {"state": st, "cap": cap, "ind": ind,
            "text": "上证 %.2f ｜ 阶段=%s ｜ MA5/10/20/60=%.2f/%.2f/%.2f/%.2f ｜ BIAS20=%+.2f%% ｜ "
                    "MACD柱 %.2f ｜ %%B=%.0f ｜ BBW=%.1f%% ｜ WR10=%.0f ｜ J=%.0f ｜ "
                    "OBV5日 %+.1f%% ｜ 量比 %.2f ｜ ATR%%=%.2f ｜ 仓位上限 %s" % (
                        c, ind.get("stage"), ind.get("ma5") or 0, ind.get("ma10") or 0,
                        ma20, ma60, ind.get("bias20") or 0, ind.get("macd_hist") or 0,
                        ind.get("pct_b") or 0, ind.get("bbw") or 0, ind.get("wr10") or 0,
                        ind.get("kdj_j") or 0, ind.get("obv_chg5") or 0,
                        ind.get("vol_ratio") or 0, ind.get("atr_pct") or 0, cap)}


def _holdings_block(store):
    hs = _load(HOLDINGS, [])
    rows = []
    for h in hs:
        code = _norm(h.get("code"))
        snaps = (store.get(code) or {}).get("snaps") or []
        if not snaps:
            continue
        i = len(snaps) - 1
        ind = _indicators(snaps, i)
        avg = _f(h.get("avg") or h.get("avg_buy_price"))
        c = ind.get("close") or 0
        pnl = (c / avg - 1) * 100 if avg else 0
        sig = _signals(snaps, i)
        action, why = _hold_action(ind, pnl, sig)
        # 2026-12-13：统一补名（原 `or code` 让无 name 的持仓显示代码）
        from util.code_name import resolve_name
        rows.append({"code": code, "name": resolve_name(code, fallback=h.get("name")), "qty": h.get("qty"),
                     "cost": round(avg, 3), "price": round(c, 3), "pnl": round(pnl, 2),
                     "stage": ind.get("stage"), "signals": sig, "action": action,
                     "why": why, "ind": {k: ind.get(k) for k in (
                         "ma5", "ma10", "ma20", "ma60", "bias20", "pct_b", "bbw",
                         "wr10", "kdj_j", "obv_chg5", "vol_ratio", "atr_pct", "macd_hist")}})
    # 2026-12-11：QMT 实盘持仓也纳入持仓复盘（PC _holdings.json 只是手工/量化台账）。
    try:
        _qp = _load(os.path.join(ROOT, "data", "qmt_bridge", "positions_export.json"), {})
        _names = _load(os.path.join(ROOT, "data", "code_names.json"), {})
        _seen = {r["code"] for r in rows}
        for p in _qp.get("positions") or []:
            code = _norm(p.get("code"))
            if not code or code in _seen:
                continue
            snaps = (store.get(code) or {}).get("snaps") or []
            if not snaps:
                continue
            i = len(snaps) - 1
            ind = _indicators(snaps, i)
            avg = _f(p.get("avg"))
            c = ind.get("close") or 0
            pnl = (c / avg - 1) * 100 if avg else 0
            sig = _signals(snaps, i)
            action, why = _hold_action(ind, pnl, sig)
            # 2026-12-13：原按裸码查 _names 会命中 000001→上证指数 等 11 处冲突；
            # 统一走 resolve_name（按完整 secid 优先、校验 name 非代码）
            from util.code_name import resolve_name
            rows.append({"code": code, "name": resolve_name(code, fallback=p.get("name")),
                         "qty": p.get("qty"), "cost": round(avg, 3),
                         "price": round(c, 3), "pnl": round(pnl, 2),
                         "stage": ind.get("stage"), "signals": sig,
                         "action": action, "why": why,
                         "ind": {k: ind.get(k) for k in (
                             "ma5", "ma10", "ma20", "ma60", "bias20", "pct_b", "bbw",
                             "wr10", "kdj_j", "obv_chg5", "vol_ratio", "atr_pct", "macd_hist")}})
            _seen.add(code)
    except Exception:
        pass
    return rows


def _hold_action(ind, pnl, sig):
    c = ind.get("close") or 0
    ma20, ma60 = ind.get("ma20") or 0, ind.get("ma60") or 0
    if ma60 and c < ma60 and ((ind.get("vol_ratio") or 0) > 1.5 or pnl < -10):
        return "🔴 清仓", "跌破MA60且放量/硬止损，按文档禁止逆势补"
    if ma20 and c < ma20:
        return "🟠 减仓", "收盘在MA20下方，反弹站不回先降仓"
    if pnl < -5 and not sig.get("d"):
        return "🟠 减仓", "浮亏>5%且无D型转折，先控制风险"
    if sig.get("d") and sig.get("resonance", 0) >= 3:
        return "🔵 正T/低吸", "D型+共振≥3，日线条件满足；分时缩量二次杀跌再做"
    if ind.get("pct_b", 50) > 90 and (ind.get("wr10") or 50) < 20:
        return "🟡 反T/高抛", "%B>90且WR超买，冲高不追，等分时顶背离"
    if ind.get("pct_b", 50) < 15 and (ind.get("wr10") or 50) > 80 and (ind.get("vol_ratio") or 0) < 0.7:
        return "🔵 正T/低吸", "BB低位+WR超卖+缩量，日线具备低吸条件"
    return "⚪ 持有观察", "未触发四类动作，按明日预案执行"


def _picks_block(store):
    push = _load(PUSH, {})
    asof = str(push.get("asof") or "")[:10]
    picks = ((push.get("items") or {}).get("picks") or {})
    hdr = picks.get("header") or []
    rows = picks.get("rows") or []

    def ci(names, d):
        for n in names:
            if n in hdr:
                return hdr.index(n)
        return d
    i_n, i_c, i_src, i_p, i_pr = (ci(["名称"], 0), ci(["代码", "股票代码"], 1),
                                  ci(["来源", "信号"], 2), ci(["周期"], 4),
                                  ci(["入选价", "现价", "收盘"], 10))
    out = []
    for r in rows:
        code = str(r[i_c] if i_c < len(r) else "")[-6:]
        if not code.isdigit():
            continue
        snaps = (store.get(_norm(code)) or {}).get("snaps") or []
        if not snaps:
            continue
        day = asof
        i = _find_i(snaps, day)
        if i is None:
            continue
        entry = _f(r[i_pr] if i_pr < len(r) else 0) or _f(snaps[i].get("close"))
        sig = _signals(snaps, i)
        out.append({"code": code, "name": r[i_n] if i_n < len(r) else code,
                    "source": r[i_src] if i_src < len(r) else "",
                    "period": r[i_p] if i_p < len(r) else "", "entry": round(entry, 3),
                    "signals": sig, "fwd": _fwd(snaps, i, entry)})
    return asof, out


def _ambush_block(store):
    d = _load(AMBUSH, {})
    groups = d.get("groups") or []
    rows = []
    for g in groups[:3]:
        for h in (g.get("hits") or [])[:8]:
            code = _norm(h.get("code"))
            snaps = (store.get(code) or {}).get("snaps") or []
            if not snaps:
                continue
            day = str(h.get("signal_date") or "")[:10]
            i = _find_i(snaps, day)
            if i is None:
                continue
            entry = _f(h.get("price")) or _f(snaps[i].get("close"))
            sig = _signals(snaps, i)
            rows.append({"date": day, "code": code, "name": resolve_name(code, fallback=h.get("name")),
                         "entry": round(entry, 3), "signals": sig,
                         "fwd": _fwd(snaps, i, entry), "buy_count": h.get("buy_count")})
    return rows


def _auction_block(store):
    d = _load(AUCTION, {})
    rows = []
    for x in (d.get("leaders") or [])[:10]:
        code = _norm(x.get("code"))
        snaps = (store.get(code) or {}).get("snaps") or []
        if not snaps:
            continue
        day = str(d.get("asof") or "")[:10]
        i = _find_i(snaps, day)
        if i is None:
            continue
        entry = _f(x.get("auction_price")) or _f(snaps[i].get("close"))
        rows.append({"code": code, "name": resolve_name(code, fallback=x.get("name")),
                     "gap": x.get("gap_pct"), "entry": round(entry, 3),
                     "signals": _signals(snaps, i), "fwd": _fwd(snaps, i, entry)})
    return rows


def _sector_block(store):
    """行业/概念 20 日统计：优先用板块成分 + kline_store 现算（避免 sector_flow_hist 停在 11-06）。

    每个板块取最多 30 只成分，等权：20 日涨幅=成分 20 日涨幅均值；上涨天数=成分红 K 天数均值。
    """
    members = _load(os.path.join(ROOT, "data", "board_members.json"), {})
    rows = []
    if members:
        for name, codes in members.items():
            rs, ups = [], []
            for code in (codes or [])[:30]:
                snaps = (store.get(_norm(code)) or {}).get("snaps") or []
                if len(snaps) < 21:
                    continue
                win = snaps[-21:]
                base, last = _f(win[0].get("close")), _f(win[-1].get("close"))
                if base <= 0 or last <= 0:
                    continue
                rs.append((last / base - 1) * 100)
                ups.append(sum(1 for a, b in zip(win[1:], win[:-1])
                               if _f(a.get("close")) > _f(b.get("close"))))
            if len(rs) >= 3:
                rows.append({"name": name, "chg20": round(sum(rs) / len(rs), 2),
                             "up20": int(round(sum(ups) / len(ups))),
                             "n": len(rs)})
    if not rows:
        hist = _load(SECTOR_HIST, {})
        for name, ent in hist.items():
            rr = (ent or {}).get("rows") or []
            if len(rr) < 2:
                continue
            win = rr[-21:]
            base, last = _f(win[0].get("close")), _f(win[-1].get("close"))
            chg20 = (last / base - 1) * 100 if base > 0 and last > 0 else 0
            up = sum(1 for x in win[1:] if _f(x.get("chg")) > 0)
            rows.append({"name": name, "chg20": round(chg20, 2), "up20": up})
    rows.sort(key=lambda x: (x["chg20"], x["up20"]), reverse=True)
    return {"top": rows[:8], "bottom": rows[-8:], "n": len(rows),
            "rule": "20日涨幅前8且上涨天数≥12 = 主线候选；涨幅后8且上涨天数≤8 = 退潮/回避"}


def _qmt_block():
    o = _load(ORDERS, {})
    f = _load(FILLS, {})
    today = datetime.date.today().isoformat()
    fr = f.get("fills") or []
    sent = sum(1 for x in fr if x.get("status") == "SENT" and str(x.get("ts") or "")[:10] == today)
    deal = sum(1 for x in fr if str(x.get("status") or "").startswith("DEAL")
               and str(x.get("ts") or "")[:10] == today)
    block = sum(1 for x in fr if x.get("status") == "BLOCKED"
                and str(x.get("ts") or "")[:10] == today)
    return {"orders": len(o.get("orders") or []), "sent": sent, "deal": deal, "blocked": block}


def build(asof=None):
    asof = str(asof or datetime.date.today().isoformat())[:10]
    store = K.load_store()
    idx = _index_block(store)
    holds = _holdings_block(store)
    pick_asof, picks = _picks_block(store)
    amb = _ambush_block(store)
    auc = _auction_block(store)
    sec = _sector_block(store)
    qmt = _qmt_block()
    doc = {"asof": asof, "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "index": idx, "holdings": holds, "picks": picks, "ambush": amb,
           "auction": auc, "sector": sec, "qmt": qmt,
           "attribution": {
               "signal_ok": sum(1 for r in picks if (r["fwd"].get("d5") or {}).get("close%", 0) > 0),
               "signal_n": sum(1 for r in picks if r["fwd"].get("d5") is not None),
               "exec_ok": qmt["deal"], "exec_sent": qmt["sent"]}}
    os.makedirs(OUT_JSON, exist_ok=True); os.makedirs(OUT_MD, exist_ok=True)
    jp = os.path.join(OUT_JSON, "daily_review_%s.json" % asof)
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    L = ["# 综合复盘 %s" % asof, "",
         "> 依据：六指标量价共振/持仓管理框架 + 四信号组合统计 + QMT 执行回执。", "",
         "## 一、大盘与仓位", "", "- " + idx["text"], "",
         "## 二、持仓管理（六指标逐票）", "",
         "| 代码 | 名称 | 成本 | 现价 | 盈亏 | 阶段 | 六维 | 共振 | D型 | 强势 | 动作 | 依据 |",
         "|---|---|---:|---:|---:|---|---:|:-:|:-:|:-:|---|---|"]
    for r in holds:
        s = r["signals"]
        L.append("| %s | %s | %.2f | %.2f | %+.2f%% | %s | %s | %d | %s | %s | %s | %s |" % (
            r["code"], r["name"], r["cost"], r["price"], r["pnl"], r["stage"],
            "✅" if s["six"] else "—", s["resonance"],
            "✅" if s["d"] else "—", "✅" if s["strong"] else "—", r["action"], r["why"]))
    L += ["", "## 三、当日选股（D+1~D+5）", "",
          "| 代码 | 名称 | 周期 | 入选价 | 共振 | 六维 | D型 | D+1 | D+3 | D+5 | 归因 |",
          "|---|---|---|---:|---:|:-:|:-:|---:|---:|---:|---|"]
    for r in picks:
        s, fw = r["signals"], r["fwd"]
        def pct(k):
            x = fw.get(k) or {}
            return ("%+.2f%%" % x["close%"]) if x.get("close%") is not None else "—"
        d5 = (fw.get("d5") or {}).get("close%")
        judge = "待结算" if d5 is None else ("信号对" if d5 > 0 else "信号错")
        L.append("| %s | %s | %s | %.2f | %d | %s | %s | %s | %s | %s | %s |" % (
            r["code"], r["name"], r["period"], r["entry"], s["resonance"],
            "✅" if s["six"] else "—", "✅" if s["d"] else "—",
            pct("d1"), pct("d3"), pct("d5"), judge))
    L += ["", "## 四、股池埋伏（近 3 日）", "",
          "| 信号日 | 代码 | 名称 | 入选价 | 共振 | 六维 | D型 | D+5 | 归因 |",
          "|---|---|---|---:|---:|:-:|:-:|---:|---|"]
    for r in amb:
        s, d5 = r["signals"], (r["fwd"].get("d5") or {}).get("close%")
        L.append("| %s | %s | %s | %.2f | %d | %s | %s | %s | %s |" % (
            r["date"], r["code"], r["name"], r["entry"], s["resonance"],
            "✅" if s["six"] else "—", "✅" if s["d"] else "—",
            ("%+.2f%%" % d5) if d5 is not None else "—",
            "待结算" if d5 is None else ("信号对" if d5 > 0 else "信号错")))
    L += ["", "## 五、竞价龙头", "",
          "| 代码 | 名称 | 竞价gap | 入选价 | 共振 | D型 | D+5 | 归因 |",
          "|---|---|---:|---:|---:|:-:|---:|---|"]
    for r in auc:
        s, d5 = r["signals"], (r["fwd"].get("d5") or {}).get("close%")
        L.append("| %s | %s | %s | %.2f | %d | %s | %s | %s |" % (
            r["code"], r["name"], r["gap"] if r["gap"] is not None else "—", r["entry"],
            s["resonance"], "✅" if s["d"] else "—",
            ("%+.2f%%" % d5) if d5 is not None else "—",
            "待结算" if d5 is None else ("信号对" if d5 > 0 else "信号错")))
    L += ["", "## 六、行业/概念 20 日统计", "",
          "- 规则：" + sec["rule"], "",
          "| 板块 | 20日涨% | 上涨天数 |", "|---|---:|---:|"]
    for r in sec["top"]:
        L.append("| %s | %+.2f%% | %d/20 |" % (r["name"], r["chg20"], r["up20"]))
    L += ["", "弱势/退潮：", "",
          "| 板块 | 20日涨% | 上涨天数 |", "|---|---:|---:|"]
    for r in sec["bottom"]:
        L.append("| %s | %+.2f%% | %d/20 |" % (r["name"], r["chg20"], r["up20"]))
    L += ["", "## 七、执行与归因", "",
          "- QMT：今日委托 %d 笔，SENT %d，DEAL %d，BLOCKED %d" % (
              qmt["orders"], qmt["sent"], qmt["deal"], qmt["blocked"]),
          "- 选股信号：%d/%d 笔 D+5 为正" % (doc["attribution"]["signal_ok"],
                                            doc["attribution"]["signal_n"]),
          "- 执行归因：SENT 未成交 ≠ 没发信号；成交看 DEAL，拦截看 BLOCKED。", "",
          "### 明日预案（写死，盘中不改）", "",
          "- 大盘 %s → 总仓位上限 **%s**" % (idx.get("state"), idx.get("cap")),
          "- 持仓：跌破 MA20 的先减仓；跌破 MA60 且放量/硬止损的清仓；D型+共振≥3 才做正T。",
          "- 选股：优先 `D型+共振≥3`，其次 `D型`/`六维+D`；不因四信号凑齐额外加权。",
          "- 竞价：只做 9:25 有 gap 且板块不弱的龙头；高开过多不追。", "",
          "> 详细数据：`%s`" % jp]
    mp = os.path.join(OUT_MD, "daily_review_%s.md" % asof)
    with open(mp, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("daily_review %s -> %s / %s" % (asof, jp, mp))
    return doc


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="综合复盘（六指标+五类对象）")
    ap.add_argument("--asof", default=None)
    build(ap.parse_args().asof)
