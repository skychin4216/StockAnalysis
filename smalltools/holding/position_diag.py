"""持仓诊断 + 解套方案（2026-11-04）

用户口径
--------
「做T 和解套内容太少，只有低吸高抛，没有深入分析」——
所以这里不再只给区间，而是先回答三个**该不该做**的问题：

  ① 这只票现在还适合做T吗？（下跌趋势里做T = 越做成本越高）
  ② 解套要涨多少、压力位在哪、要多久？
  ③ 该止损、该反抽减仓、还是该低吸回补？

判据（全部来自本机离线数据，不联网）
----------------------------------
- 均线排列：close / MA5 / MA10 / MA20 / MA60 / MA250 的相对位置
- 位置：pos60（60 日区间位置）、距 60/250 日高
- 动量：5 / 20 / 60 日涨跌、连跌天数
- 量能：量比、5 日均量 / 20 日均量
- 主力阶段：`_main_force.detect`（BUILD/PULL/WASH/DUMP）
- 大盘三态：`_market_env.state3`（跌透/中线/强势）
- 宏观阶段：加息周期（`_fed_cycle_bt` 的 current，加息初期 = 杀估值窗口）

输出（dict）
-----------
trend / position / momentum / volume / main_force / market / macro / verdict
`verdict` 是结论：STOP_LOSS / SELL_RALLY / HOLD / BUY_BACK / T_OK / NO_T
solutions 里给出具体价位（止损位、减仓档、回本所需涨幅与压力位）。

用法
----
    python smalltools/_position_diag.py sh603986 --cost 268
    python smalltools/_position_diag.py sz002281 --cost 104 --qty 500
    python smalltools/_position_diag.py --holdings          # 读 data/_holdings.json 全量
"""

import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
DATA = os.path.join(ROOT, "data")


# ── 基础工具 ──────────────────────────────────────────────────────────────
def _snaps(code):
    from kline.kline_store import load_store
    store = load_store()
    v = store.get(code) or store.get(_with_prefix(code)) or {}
    return (v.get("snaps") or []), (v.get("name") or "")


def _with_prefix(code):
    c = str(code)
    if c[:2] in ("sh", "sz", "bj") or len(c) != 6:
        return c
    if c[0] == "6":
        return "sh" + c
    if c[:2] in ("43", "83", "87", "92"):
        return "bj" + c
    return "sz" + c


def _ma(cl, n):
    return sum(cl[-n:]) / n if len(cl) >= n else None


def _pct(a, b):
    return None if not b else (a / b - 1) * 100


# ── 主诊断 ────────────────────────────────────────────────────────────────
def diag(code, cost=None, qty=None, asof=None):
    snaps, name = _snaps(code)
    if not snaps:
        return {"code": code, "error": "无 K 线数据（不在 kline_store）"}
    if asof:
        snaps = [s for s in snaps if s["date"] <= asof]
        if not snaps:
            return {"code": code, "error": "asof 之前无数据"}
    cl = [float(s["close"]) for s in snaps if s.get("close")]
    vol = [float(s.get("volume") or 0) for s in snaps]
    last = snaps[-1]
    price = cl[-1]
    ma5, ma10, ma20, ma60, ma250 = (_ma(cl, 5), _ma(cl, 10), _ma(cl, 20),
                                    _ma(cl, 60), _ma(cl, 250))
    hi60 = max(cl[-60:]) if len(cl) >= 60 else max(cl)
    lo60 = min(cl[-60:]) if len(cl) >= 60 else min(cl)
    hi250 = max(cl[-250:]) if len(cl) >= 250 else max(cl)
    pos60 = (price - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5

    # ① 均线排列
    if ma5 and ma20 and price < ma5 < ma10 < ma20:
        trend = "空头排列（价<MA5<MA10<MA20）"
    elif ma5 and ma20 and price > ma5 > ma10 > ma20:
        trend = "多头排列"
    elif ma20 and ma60 and price < ma60 and ma20 < ma60:
        trend = "中期走弱（价<MA60 且 MA20<MA60）"
    elif ma60 and abs(price / ma60 - 1) < 0.03:
        trend = "均线粘合（箱体）"
    else:
        trend = "纠缠/无明确趋势"

    ma20_5ago = _ma(cl[:-5], 20) if len(cl) > 25 else None
    ma20_up = bool(ma20 and ma20_5ago and ma20 > ma20_5ago)
    ma60_10ago = _ma(cl[:-10], 60) if len(cl) > 70 else None
    ma60_up = bool(ma60 and ma60_10ago and ma60 > ma60_10ago)

    # ② 动量
    chg5 = _pct(cl[-1], cl[-6]) if len(cl) > 6 else None
    chg20 = _pct(cl[-1], cl[-21]) if len(cl) > 21 else None
    chg60 = _pct(cl[-1], cl[-61]) if len(cl) > 61 else None
    down_streak = 0
    for i in range(len(cl) - 1, 0, -1):
        if cl[i] < cl[i - 1]:
            down_streak += 1
        else:
            break

    # ③ 量能
    vr = (vol[-1] / (sum(vol[-6:-1]) / 5)) if len(vol) > 6 and sum(vol[-6:-1]) else None
    v5, v20 = (sum(vol[-5:]) / 5), (sum(vol[-20:]) / 20) if len(vol) >= 20 else None
    vr5 = (v5 / v20) if v20 else None

    # ④ 主力阶段
    mf = {}
    try:
        from signals import main_force as _main_force 
        r = _main_force.detect(snaps) or {}
        if isinstance(r, dict):
            mf = {k: r.get(k) for k in ("phase", "conf", "sd", "chg20", "volr", "hint")
                  if k in r}
    except Exception as e:
        mf = {"error": str(e)}

    # ⑤ 大盘三态
    market = None
    try:
        from market import market_env as _market_env 
        idx = _snaps("sh000001")[0]
        market = _market_env.state3(idx)
    except Exception:
        market = None

    # ⑥ 宏观：加息阶段
    macro = None
    try:
        p = os.path.join(DATA, "stats", "fed_cycle_bt.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                cur = (json.load(f) or {}).get("current") or {}
            macro = {"rate": cur.get("rate"), "stage": cur.get("stage"),
                     "since": cur.get("since"), "days": cur.get("days_since_move")}
    except Exception:
        macro = None

    # ⑦ 结论
    deep_drop = chg20 is not None and chg20 <= -20
    accel = chg5 is not None and chg5 <= -10
    broke_ma60 = bool(ma60 and price < ma60 * 0.97)
    at_low = pos60 <= 0.10
    verdict, why = "HOLD", []
    if accel and broke_ma60:
        verdict = "STOP_LOSS"
        why.append("5 日跌 %.1f%% 且破 MA60 %.1f%% → 加速下跌，先保命" % (chg5, (price / ma60 - 1) * 100))
    elif deep_drop and broke_ma60:
        verdict = "SELL_RALLY"
        why.append("20 日跌 %.1f%% 且中期破位 → 反抽减仓，不做低吸" % chg20)
    elif at_low and not ma20_up:
        verdict = "HOLD"
        why.append("已在 60 日最低附近（pos60 %.0f%%）但 MA20 仍未上行 → 只观察，不补仓" % (pos60 * 100))
    elif trend.startswith("多头") and ma20_up:
        verdict = "T_OK"
        why.append("多头排列 + MA20 上行 → 可做T（低吸高抛降成本）")
    elif trend.startswith("均线粘合"):
        verdict = "T_OK"
        why.append("箱体/均线粘合 → 下沿低吸上沿高抛，是最适合做T的形态")
    else:
        why.append("无明确趋势 → 轻仓做T或等信号")

    if macro and macro.get("stage") == "加息初期":
        why.append("宏观：加息初期（%s 起 %s 天）→ 高 PE 成长处于杀估值窗口"
                   % (macro.get("since"), macro.get("days")))

    # 2026-11-29 §135：动态风控（BB/OBV/WR/KDJ/量能提前减仓，不等-12%）
    risk = None
    try:
        from holding.position_risk import risk_action
        risk = risk_action(snaps, cost=cost)
        # 若动态风控判定 R1/R2 减仓，升级 verdict（避免等 -12% 硬止损）
        if risk and risk.get("level") in ("R1", "R2") and risk.get("ratio") is not None and risk["ratio"] < 1.0:
            if verdict in ("HOLD", "T_OK"):
                verdict = "SELL_RALLY"
                why.append("动态风控%s：%s（%s）" % (
                    risk["level"], risk["action"], "；".join(risk.get("why") or [])))
        if risk and risk.get("level") == "R0":
            verdict = "STOP_LOSS"
            why.append("硬止损-12%最后防线")
    except Exception:
        pass

    d = {
        "code": code, "name": name, "date": last.get("date"), "price": round(price, 2),
        "cost": cost, "qty": qty,
        "pnl_pct": round((price / cost - 1) * 100, 2) if cost else None,
        "ma": {"5": _r(ma5), "10": _r(ma10), "20": _r(ma20), "60": _r(ma60), "250": _r(ma250)},
        "ma20_up": ma20_up, "ma60_up": ma60_up,
        "trend": trend, "pos60": round(pos60 * 100, 1),
        "hi60": round(hi60, 2), "lo60": round(lo60, 2),
        "dist_hi60": round((price / hi60 - 1) * 100, 1),
        "dist_hi250": round((price / hi250 - 1) * 100, 1),
        "chg": {"5": _r(chg5), "20": _r(chg20), "60": _r(chg60)},
        "down_streak": down_streak, "vr": _r(vr), "vr5": _r(vr5),
        "main_force": mf, "market": market, "macro": macro,
        "verdict": verdict, "why": why, "risk": risk,
    }
    d["solutions"] = _solutions(d)
    return d


def _r(v, n=2):
    return None if v is None else round(v, n)


def _solutions(d):
    """具体价位：止损 / 减仓档 / 回本路径 / 做T档位。"""
    price, cost = d["price"], d.get("cost")
    ma = d["ma"]
    out = {"stop": None, "sell_tiers": [], "be_needed_pct": None,
           "pressure": [], "t_zone": None, "note": ""}
    # 止损：优先前低 -1%，其次 -8% 硬线
    lo = max(0.0, d["lo60"] * 0.99)
    stop_hard = round(price * 0.92, 2)
    out["stop"] = round(min(lo, stop_hard) if lo else stop_hard, 2)
    if cost:
        out["stop"] = round(max(min(lo, price * 0.92), cost * 0.85), 2)
    # 压力位（反抽减仓档）
    for k in ("5", "10", "20", "60"):
        v = ma.get(k)
        if v and v > price:
            out["pressure"].append({"name": "MA" + k, "price": v,
                                    "pct": round((v / price - 1) * 100, 1)})
    if cost and cost > price:
        out["pressure"].append({"name": "成本", "price": round(cost, 2),
                                "pct": round((cost / price - 1) * 100, 1)})
    out["sell_tiers"] = [{"price": p["price"], "pct": min(50, 20 + i * 15),
                          "at": p["name"]} for i, p in enumerate(out["pressure"][:3])]
    if cost and cost > price:
        out["be_needed_pct"] = round((cost / price - 1) * 100, 1)
    if d["verdict"] == "T_OK":
        amp = (d["hi60"] / d["lo60"] - 1) * 100 if d["lo60"] else 0
        low = round(price * 0.98, 2)
        high = round(price * 1.02, 2)
        out["t_zone"] = {"low": low, "high": high, "amp60": round(amp, 1)}
    else:
        out["note"] = "当前形态不建议做T（下跌趋势里做T会把成本越做越高）"
    return out


def text(d, with_solution=True):
    """给推送/日志用的一行~多行文本。"""
    if d.get("error"):
        return "%s 诊断失败：%s" % (d.get("code"), d["error"])
    lines = []
    head = "🔎 %s(%s) %.2f" % (d["name"], d["code"][-6:], d["price"])
    if d.get("cost"):
        head += "｜成本 %.2f 浮亏 %+.1f%%" % (d["cost"], d["pnl_pct"])
    else:
        # 2026-12-07：成本缺失不能静默——旧版这里直接跳过，推送里看不出盈亏是
        # 「没算」还是「真的是 0」，用户会误判。
        head += "｜⚠ 成本缺失（QMT 未导出成本，盈亏不可用）"
    lines.append(head)
    lines.append("   形态：%s｜pos60 %.0f%%（60日 %.2f~%.2f，距高 %+.1f%%）"
                 % (d["trend"], d["pos60"], d["lo60"], d["hi60"], d["dist_hi60"]))
    lines.append("   动量：5日 %s%%｜20日 %s%%｜60日 %s%%｜连跌 %d 天｜量比 %s"
                 % (d["chg"]["5"], d["chg"]["20"], d["chg"]["60"], d["down_streak"], d["vr"]))
    mf = d.get("main_force") or {}
    if mf.get("phase"):
        lines.append("   主力：%s（conf %s）" % (mf.get("phase"), mf.get("conf")))
    mk = d.get("market")
    if mk:
        if isinstance(mk, dict):
            lines.append("   大盘：%s（pos60 %s%% / 5日 %s%% / 20日 %s%%）"
                         % (mk.get("label"), mk.get("pos60"), mk.get("chg5"), mk.get("chg20")))
        else:
            lines.append("   大盘：%s" % mk)
    lines.append("   结论：**%s** ← %s" % (d["verdict"], "；".join(d.get("why") or [])))
    if with_solution:
        s = d.get("solutions") or {}
        if s.get("stop"):
            lines.append("   止损位 %.2f（-%.1f%%）" % (s["stop"], (1 - s["stop"] / d["price"]) * 100))
        if s.get("sell_tiers"):
            lines.append("   反抽减仓：" + " / ".join(
                "%.2f(%+.1f%%，减%d%%)" % (t["price"], (t["price"] / d["price"] - 1) * 100, t["pct"])
                for t in s["sell_tiers"]))
        if s.get("t_zone"):
            lines.append("   做T区间 %.2f~%.2f（60日振幅 %.1f%%）"
                         % (s["t_zone"]["low"], s["t_zone"]["high"], s["t_zone"]["amp60"]))
        if s.get("note"):
            lines.append("   " + s["note"])
    return "\n".join(lines)


_VERDICT_CN = {
    "STOP_LOSS": "止损", "SELL_RALLY": "反抽减仓", "HOLD": "持有观察",
    "BUY_BACK": "低吸回补", "T_OK": "可做T", "NO_T": "禁做T",
}


def brief(code, cost=None, asof=None):
    """一行摘要（给做T/解套推送用，不刷屏）。失败返回 ""。"""
    try:
        d = diag(code, cost=cost, asof=asof)
        if d.get("error"):
            return ""
        v = d["verdict"]
        tail = ""
        if v in ("STOP_LOSS", "SELL_RALLY"):
            s = d.get("solutions") or {}
            t = (s.get("sell_tiers") or [{}])[0]
            tail = "｜止损 %.2f%s" % (
                s.get("stop") or 0,
                ("｜反抽 %.2f 减%d%%" % (t.get("price"), t.get("pct"))
                 if t.get("price") else ""))
        elif v == "T_OK":
            z = (d.get("solutions") or {}).get("t_zone") or {}
            tail = "｜做T %.2f~%.2f" % (z.get("low") or 0, z.get("high") or 0)
        return "🔎 %s｜pos60 %.0f%%｜5日 %s%%/20日 %s%%%s" % (
            _VERDICT_CN.get(v, v), d["pos60"], d["chg"]["5"], d["chg"]["20"], tail)
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("code", nargs="?")
    ap.add_argument("--cost", type=float)
    ap.add_argument("--qty", type=float)
    ap.add_argument("--asof")
    ap.add_argument("--holdings", action="store_true", help="读 data/_holdings.json 全量诊断")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.holdings:
        p = os.path.join(DATA, "_holdings.json")
        with open(p, encoding="utf-8") as f:
            hs = json.load(f)
        items = hs if isinstance(hs, list) else (hs.get("holdings") or [])
        for h in items:
            code = _with_prefix(str(h.get("code") or h.get("stock_code") or ""))
            if not code:
                continue
            d = diag(code, cost=float(h.get("cost") or h.get("avg_buy_price") or 0) or None,
                     qty=float(h.get("qty") or h.get("quantity") or 0) or None)
            print(text(d))
            print()
        return
    if not args.code:
        ap.error("需要 code 或 --holdings")
    d = diag(_with_prefix(args.code), cost=args.cost, qty=args.qty, asof=args.asof)
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        print(text(d))


if __name__ == "__main__":
    main()
