# -*- coding: utf-8 -*-
"""做T 前预检 / 参数决策（2026-12-26 定稿，单一事实源，PC/APK 同口径）。

目标：每次做T前先给该票打一份「能不能做、做正T还是反T、用多大 step、买回策略」的体检表，
所有过滤只用 **T-1 已知日线**（该票 MA5/MA10、板块指数与上证 T-1 涨跌）与 **当日开盘缺口**
（09:30 已知），绝不使用当日收盘/未来数据。

实证依据（588170 60s 243 日，`data/stats_archive/t_micro_588170.json` +
`t_588170_strategy_opt.json`，详见经验笔记第十四节 / 手册 §253）：
  · 反T（先卖后买）只在 **高开（gap>=+0.3%）且 T-1 板块/上证有明显方向（|涨跌|>=0.3%）或该票
    MA5 空头（昨收<MA5 / MA5<MA10）** 时做——n=69 胜 87.0% 净利 +5,113 PF3.02（step0.01）；
    低开日反T 亏 -16,336；平开反T 亏 -9,316；高开但在 T-1 横盘日反T 亏 -3,297。
  · 低开日改做 **正T（开盘买→+step/2 卖/14:40 收盘卖）**：n=120 胜 83.3% 净利 +7,206（step0.01）、
    +13,346（step0.02）；高开日正T 亏 -10,693（不要在高开做正T）；平开正T 也负（观望）。
  · 板块/上证 T-1 组合：K涨S跌/齐涨 → 次日偏强（经验笔记 14.2）；双跌 → 反T 最安全（PF0.98）。
  · 强次日（T-1 板块涨 >+0.3%，含 K涨S跌 / 齐涨）：反T 卖出后若没低位，**必须当天买回**（不延后到次日开盘）：
    卖价上方 +0.5% 提前认错买回（stop_up）可把齐涨日反T 亏损从 -8,788 减到 -4,313（PF0.41→0.55）。
  · step 范围：588170 用 0.01~0.02（0.015/0.02 在过滤后更优；0.005 提频不提胜率）。

用法：
  python smalltools/t/t_preflight.py --code 588170      # 打印做T前体检表
  from t import t_preflight as TPF
  pre = TPF.analyze("588170", snaps=snaps, price=px)
  if pre["allow_reverse_t"]: ...  # 才允许反T高抛
"""
from __future__ import print_function

import argparse
import datetime
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

# ── 阈值（单一事实源 t.t_common，与 APK TPreflight.kt / TCommon.kt 镜像）──
from t import t_common as TC

GAP_HIGH_PCT = TC.GAP_HIGH_PCT        # 高开阈值 %（gap >= +0.3%）
GAP_LOW_PCT = TC.GAP_LOW_PCT          # 低开阈值 %（gap <= -0.3%）
T1_MOVE_PCT = TC.T1_MOVE_PCT          # T-1 板块/上证「有明显方向」阈值 %
STEP_MIN = TC.STEP_MIN                # 588170/低价 ETF 反T step 下限
STEP_MAX = TC.STEP_MAX                # 上限
STOP_UP_PCT = TC.STOP_UP_PCT          # 强次日：卖价上方 +0.5% 提前认错买回
STRONG_NEXT_BENCH_PCT = TC.STRONG_NEXT_BENCH_PCT   # T-1 板块涨 > +0.3% → 次日偏强
STRONG_NEXT_REGIMES = TC.STRONG_NEXT_REGIMES


def _norm(code):
    c = str(code or "").strip()
    c6 = c[-6:]
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c6) == 6 and c6.isdigit():
        if c6[0] in "569":
            return "sh" + c6
        if c6[0] in "48":
            return "bj" + c6
        return "sz" + c6
    return c


def bench_of(code):
    """关联板块指数 + 名称。ETF/科创 588/688 → 科创50；创业 300/301/159 → 创业板；其余上证。"""
    c6 = str(code or "")[-6:]
    if c6.startswith(("588", "589", "688", "689")):
        return "sh000688", "科创50"
    if c6.startswith(("300", "301", "159", "399006")):
        return "sz399006", "创业板"
    return "sh000001", "上证"


def _pct(a, b):
    try:
        a, b = float(a), float(b)
        if a > 0 and b > 0:
            return (a / b - 1.0) * 100.0
    except (TypeError, ValueError):
        pass
    return None


def _last_two_closes(rows, today=None):
    """取 T-1 及前一根（排除 today 及未来），返回 [(date, close)...]。"""
    rs = []
    for s in rows or []:
        try:
            d = str(s.get("date") or "")[:10]
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if c > 0 and d and (not today or d < today):
            rs.append((d, c))
    rs.sort()
    return rs[-2:] if len(rs) >= 2 else []


def _idx_prev_chg(code, snaps, today):
    """T-1 指数涨跌 %（最后两根已完成日线）。"""
    rows = _last_two_closes(snaps, today)
    if len(rows) >= 2:
        return _pct(rows[-1][1], rows[-2][1])
    return None


def _load_idx_snaps(codes, bars=40):
    try:
        from kline import kline_store as KS
        st = KS.load_store_for(codes, bars=bars) or {}
        out = {}
        for c in codes:
            v = st.get(c) or {}
            out[c] = v.get("snaps") or v.get("bars") or []
        return out
    except Exception:  # noqa: BLE001
        return {}


def _t1_regime(kc_chg, sh_chg, move=T1_MOVE_PCT):
    kc = kc_chg if kc_chg is not None else 0.0
    sh = sh_chg if sh_chg is not None else 0.0
    if kc > move and sh < -move:
        return "K涨S跌"
    if kc < -move and sh > move:
        return "K跌S涨"
    if kc > move and sh > move:
        return "KS齐涨"
    if kc < -move and sh < -move:
        return "KS齐跌"
    return "其它"


def clamp_step(code, px, step, px_limit=1.0):
    """低价 ETF（px<1）step 限定在 [STEP_MIN, STEP_MAX]；高价股保持原比例换算值。"""
    try:
        step = float(step or 0)
        px = float(px or 0)
    except (TypeError, ValueError):
        return step
    if px < px_limit and step > 0:
        return max(STEP_MIN, min(STEP_MAX, round(step, 3)))
    return step


def analyze(code, snaps=None, price=0.0, open_px=0.0, prev_close=0.0,
            quotes=None, idx_snaps=None, today=None):
    """做T前分析。返回 dict：mode/allow_reverse_t/strong_next/rebuy_policy/step 范围/reasons。"""
    full = _norm(code)
    c6 = full[-6:]
    today = today or datetime.date.today().strftime("%Y-%m-%d")
    # 是否启用：环境变量 T_PREFLIGHT_GATE=0 可关闭（默认开）
    enabled = str(os.environ.get("T_PREFLIGHT_GATE", "1")).strip().lower() not in (
        "0", "off", "false", "no")

    bench, bench_name = bench_of(c6)
    # profile 可覆盖 bench（如 588170 档案 bench=sh000688）
    try:
        from t import stock_t_profile as STP
        prof = STP.profile(c6) or {}
        if prof.get("bench"):
            bench = prof["bench"]
            bn = {"sh000688": "科创50", "sz399006": "创业板", "sz399001": "深证成指",
                  "sh000001": "上证"}.get(bench, bench_name)
            bench_name = bn
        if prof.get("preflight_gate") is False:
            enabled = False
    except Exception:  # noqa: BLE001
        prof = {}

    if snaps is None:
        try:
            from kline import kline_store as KS
            st = KS.load_store_for([full], bars=80) or {}
            v = st.get(full) or next(iter(st.values()), {}) or {}
            snaps = v.get("snaps") or v.get("bars") or []
        except Exception:  # noqa: BLE001
            snaps = []

    # 当日实时报价（补齐 open / pre_close）
    q = {}
    if quotes is None:
        try:
            from market.rt_quote import rt_quote
            quotes = rt_quote([full]) or {}
        except Exception:  # noqa: BLE001
            quotes = {}
    if isinstance(quotes, dict):
        q = quotes.get(full) or quotes.get(c6) or {}
    price = float(price or q.get("price") or 0)
    open_px = float(open_px or q.get("open") or 0)

    # 该票 T-1 日线特征（排除今日 bar）
    rows = []
    for s in snaps or []:
        try:
            d = str(s.get("date") or "")[:10]
            cl = float(s.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if cl > 0 and d and d < today:
            rows.append((d, cl))
    rows.sort()
    closes = [c for _, c in rows]
    below_ma5 = False
    ma5_lt_ma10 = False
    ma5 = ma10 = None
    if len(closes) >= 5:
        ma5 = sum(closes[-5:]) / 5.0
        below_ma5 = closes[-1] < ma5
    if len(closes) >= 10:
        ma10 = sum(closes[-10:]) / 10.0
        ma5_lt_ma10 = (sum(closes[-5:]) / 5.0) < ma10
    prev_close = float(prev_close or q.get("pre_close") or (closes[-1] if closes else 0) or 0)
    gap_pct = _pct(open_px, prev_close) if (open_px > 0 and prev_close > 0) else None
    gap_kind = "未知"
    if gap_pct is not None:
        gap_kind = "高开" if gap_pct >= GAP_HIGH_PCT else (
            "低开" if gap_pct <= GAP_LOW_PCT else "平开")

    # 指数 T-1（板块 + 上证）
    if idx_snaps is None:
        idx_snaps = _load_idx_snaps([bench, "sh000001"], bars=40)
    kc_chg = _idx_prev_chg(bench, idx_snaps.get(bench) or [], today)
    sh_chg = _idx_prev_chg("sh000001", idx_snaps.get("sh000001") or [], today)
    regime = _t1_regime(kc_chg, sh_chg)
    strong_next = bool(kc_chg is not None and kc_chg > STRONG_NEXT_BENCH_PCT) or (regime in STRONG_NEXT_REGIMES)

    # 规则判定（与 588170 实证一致；T-1 无未来）
    reasons = []
    if gap_kind == "高开":
        allow_rev = (regime != "其它") or below_ma5 or ma5_lt_ma10
        if allow_rev:
            reasons.append("高开%.2f%%且T-1(%s%s/上证%s)→反T允许" % (
                gap_pct, bench_name, "%+.2f%%" % kc_chg if kc_chg is not None else "?",
                "%+.2f%%" % sh_chg if sh_chg is not None else "?"))
        else:
            reasons.append("高开但T-1板块/上证横盘、MA5未走弱→高开反T历史负期望(-3,297)→不做")
        mode = "REVERSE_T" if allow_rev else "NO_T"
    elif gap_kind == "低开":
        allow_rev = False
        mode = "FORWARD_T"
        reasons.append("低开%.2f%%→禁止反T(历史-16,336)，改做正T(历史+7,206@0.01/+13,346@0.02)"
                       % gap_pct)
    elif gap_kind == "平开":
        allow_rev = False
        mode = "NO_T"
        reasons.append("平开→反T(-9,316)与正T(-1,266)历史均负期望→观望")
    else:
        allow_rev = False
        mode = "WAIT"
        reasons.append("缺开盘价/昨收，无法判缺口→等开盘后再评估")

    if not enabled:
        mode = "REVERSE_T" if mode == "REVERSE_T" else mode
        allow_rev = True
        reasons.append("T_PREFLIGHT_GATE=0 关闭预检闸（放行）")
    if strong_next:
        reasons.append("T-1板块涨>+0.3%%(%s 次日偏强)→强次日买回: 卖价上方+%.1f%%提前认错买回；"
                       "超时/截止不再延后到次日，必须当天买回"
                       % ("%.2f%%" % kc_chg if kc_chg is not None else "?", STOP_UP_PCT))
    return {
        "version": "2026-12-26",
        "code": c6, "full_code": full,
        "enabled": enabled,
        "mode": mode,
        "allow_reverse_t": bool(allow_rev),
        "strong_next": bool(strong_next),
        "rebuy_policy": "strong_next_same_day" if strong_next else "normal",
        "stop_up_pct": STOP_UP_PCT if strong_next else 0.0,
        "bench": bench, "bench_name": bench_name,
        "prev": {"close": round(prev_close, 4) if prev_close else 0.0,
                 "ma5": round(ma5, 4) if ma5 else None,
                 "ma10": round(ma10, 4) if ma10 else None,
                 "below_ma5": bool(below_ma5), "ma5_lt_ma10": bool(ma5_lt_ma10)},
        "t1": {"bench_chg": None if kc_chg is None else round(kc_chg, 3),
               "sh_chg": None if sh_chg is None else round(sh_chg, 3),
               "regime": regime},
        "gap": {"pct": None if gap_pct is None else round(gap_pct, 3), "kind": gap_kind},
        "step_range": [STEP_MIN, STEP_MAX],
        "step_hint": 0.015 if (mode == "REVERSE_T" and strong_next) else (
            0.01 if mode == "REVERSE_T" else 0.02),
        "reasons": reasons,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def text_of(pre):
    if not pre:
        return "无预检"
    gp = pre["gap"]["pct"]
    bc = pre["t1"]["bench_chg"]
    sc = pre["t1"]["sh_chg"]
    return ("做T预检 %s：%s｜缺口%s%s｜T-1 %s%s/上证%s(%s)｜MA5%s MA10%s%s｜%s"
            % (pre["code"], pre["mode"], pre["gap"]["kind"],
               ("(%+.2f%%)" % gp) if gp is not None else "(?)",
               pre["bench_name"],
               ("%+.2f%%" % bc) if bc is not None else "?",
               ("%+.2f%%" % sc) if sc is not None else "?",
               pre["t1"]["regime"],
               "✓" if pre["prev"]["below_ma5"] else "✗",
               "✓" if pre["prev"]["ma5_lt_ma10"] else "✗",
               "｜强次日买回" if pre["strong_next"] else "",
               "；".join(pre["reasons"])))


def main():
    ap = argparse.ArgumentParser(description="做T前预检（T-1板块/上证 + MA5/10 + 当日缺口）")
    ap.add_argument("--code", required=True)
    ap.add_argument("--price", type=float, default=0.0)
    ap.add_argument("--open", type=float, default=0.0)
    ap.add_argument("--prev-close", type=float, default=0.0)
    a = ap.parse_args()
    pre = analyze(a.code, price=a.price, open_px=a.open, prev_close=a.prev_close)
    print(text_of(pre))
    print(json.dumps(pre, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
