# -*- coding: utf-8 -*-
"""做T「仓位建议」层（2026-11-02 新建，用户需求①②）。

背景（用户原话）：
  「做T的指导也要根据个股走势 + 大盘走势做不同应对。比如兖矿能源涨一段时间就会跌，
   那么在高点的时候就大胆卖多一点；大盘下跌它也跟跌、或者准备到它下跌趋势，
   可以考虑卖出多点，比如 7 成或者 9 成，然后低位买入，高位卖出做日T；
   下跌趋势不长期持有，除非我们确定它是上涨的，则持有多一点，防止踏空。」

所以这一层不预测价格（价格仍由 _t_range.predict_range / live_levels 给），
只回答一个问题：**这只票今天该卖几成 / 该留几成 / 该不该低吸买回**。

判据三件事（都可从日 K 现算，无未来函数）：
  ① 个股趋势：MA5/10/20/60 排列 + MA20 斜率 → 上升 / 震荡 / 下跌
  ② 个股位置：60 日区间位置 pos60、距 60 日高、20 日涨幅 → 高位 / 中位 / 低位
  ③ 大盘状态：跌透 / 中线 / 强势（_market_env.state3）

输出 action ∈ {HOLD(尽量拿住), T(常规做T), SELL(减仓), SELL_MORE(大胆卖), BUY_BACK(低吸回补)}
+ sell_pct（该卖几成，0~0.9）+ keep_pct。

用法：
    from t.t_position import advice
    a = advice(snaps, price=12.34, label="跌透")
    print(a["line"])      # ⚖ 卖9成 ← 下跌趋势+大盘跌透，不长期持有
"""
from __future__ import annotations
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass

# 卖出比例档位（成）
P_HOLD = 0.2        # 确定上涨：只卖 2 成，防踏空
P_T = 0.5           # 常规做T
P_SELL = 0.7        # 减仓
P_SELL_MORE = 0.9   # 大胆卖（高位/下跌趋势跟随大盘）
P_SELL_ALL = 1.0    # 清仓（趋势彻底坏 / 涨太多转弱）

HIGH_POS = 0.80     # 60 日位置 ≥80% 视为高位
LOW_POS = 0.30      # ≤30% 视为低位
STRONG_CHG20 = 12.0  # 20 日涨幅 ≥12% 视为"涨了一波"
HOT_CHG20 = 25.0     # ≥25% 视为涨太多（一旦转弱就允许清）
WEAK_MKT5 = -1.5    # 大盘近 5 日 ≤-1.5% 视为走弱
BREAK_MA60 = 0.98   # 收盘 < MA60*0.98 视为趋势破位

# ── §64 校准（2026-11-14，smalltools/bt/slope_position_bt.py：717 只 × 2018 起 × 每 3 日采样）──
# 实测（5 日前向）：上涨加速 +0.47%/MAE -3.39%；**上涨但斜率衰减(走平前兆) +0.31%/MAE -3.43%/跌5% 31.3%
# = 全样本最差**；走平 +0.27%；破位(收<MA20且MA20下行) +0.55%；破MA60+放量 +1.46%（恐慌盘反弹）。
# → 结论：走平前兆要降仓（7 成）；破位**不要砍光**；真正该只留 1 成的是
#   「仍在 MA60 上方 + 所属板块指数下行 + 放量滞涨」（均值 ~0、MAE -3.76%、跌5% 34%）。
SLOPE_UP = 0.3            # 近 5 日 MA20 斜率(%) > +0.3 → 上行
SLOPE_DOWN = -0.3         # < -0.3 → 下行；破位另需 收盘 < MA20
SLOPE_DECAY_RATIO = 0.5   # 当前斜率 < 前 5 日斜率 × 0.5 → 走平前兆
P_SLOPE_DECAY = 0.7       # 走平前兆 → 卖 7 成
P_DANGER = 0.9            # MA60 上方 + 板块指数下行 + 放量滞涨 → 只留 1 成
P_BREAK_LIGHT = 0.4       # 破位但未放量 → 卖 4 成（不砍光，次日收回 MA20 再回补）
P_BREAK_VOL = 0.3         # 破位 + 放量（恐慌盘）→ 卖 3 成，当日低吸回补
HEAVY_VOL = 1.5           # 放量：当日量 / 前 5 日均量


def _macd_of_snaps(snaps):
    """日线 MACD(12,26,9) 末值/状态（无未来函数，用已收盘日K）。"""
    closes = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            closes.append(c)
    if len(closes) < 35:
        return {}
    def _ema(xs, n):
        k = 2.0 / (n + 1.0)
        e = xs[0]
        out = [e]
        for x in xs[1:]:
            e = x * k + e * (1.0 - k)
            out.append(e)
        return out
    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    hist = [2.0 * (a - b) for a, b in zip(dif, dea)]
    cur, prev = hist[-1], hist[-2]
    state = ("red_to_green" if (prev > 0 >= cur) else
             ("green_to_red" if (prev <= 0 < cur) else
              ("red" if cur > 0 else "green")))
    return {"hist": round(cur, 4), "prev_hist": round(prev, 4), "state": state}


def _kdj_of_snaps(snaps, n=9):
    """日线 KDJ(9,3,3) 末值 → {k,d,j}。"""
    rows = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
            h = float(s.get("high") or 0)
            l = float(s.get("low") or 0)
        except (TypeError, ValueError):
            continue
        if c > 0 and h > 0 and l > 0:
            rows.append((h, l, c))
    if len(rows) < 10:
        return {}
    k = d = 50.0
    for i in range(len(rows)):
        seg = rows[max(0, i - n + 1):i + 1]
        hi = max(x[0] for x in seg)
        lo = min(x[1] for x in seg)
        rsv = 50.0 if hi <= lo else (rows[i][2] - lo) / (hi - lo) * 100.0
        k = 2.0 / 3.0 * k + 1.0 / 3.0 * rsv
        d = 2.0 / 3.0 * d + 1.0 / 3.0 * k
    return {"k": round(k, 1), "d": round(d, 1), "j": round(3.0 * k - 2.0 * d, 1)}


def _kdj_low_bonus(kdj):
    return bool(kdj and (float(kdj.get("j") or 50) <= 15.0 or float(kdj.get("k") or 50) <= 20.0))


def _is_etf_code(code):
    c6 = str(code or "")[-6:]
    try:
        from util.stock_filter import is_etf as _is_etf
        return bool(_is_etf(c6))
    except Exception:  # noqa: BLE001
        return c6[:2] in ("51", "56", "58", "15", "16", "18")


def _holding_period(code):
    """读 holdings.json 的周期（短线/中线/长线；note 含中线/长线也算），缺省短线。"""
    try:
        import json as _json
        p = os.path.join(ROOT, "data", "holdings.json")
        if not os.path.isfile(p):
            return "短线"
        for h in _json.load(open(p, encoding="utf-8")) or []:
            if str(h.get("code") or "")[-6:] == str(code or "")[-6:]:
                pr = str(h.get("period") or "").strip()
                if pr in ("短线", "中线", "长线"):
                    return pr
                note = str(h.get("note") or "")
                if "中线" in note:
                    return "中线"
                if "长线" in note:
                    return "长线"
                return "短线"
    except Exception:  # noqa: BLE001
        pass
    return "短线"


def _ma(xs, n):
    if len(xs) < n or n <= 0:
        return None
    return sum(xs[-n:]) / float(n)


def trend_of(snaps):
    """个股趋势（用收盘价，窗口 ≥70 根才有意义）。"""
    closes = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            closes.append(c)
    if len(closes) < 25:
        return {"trend": "未知", "ma5": None, "ma10": None, "ma20": None, "ma60": None,
                "ma20_slope": None, "chg5": None, "chg20": None, "pos60": None,
                "from_high": None}
    px = closes[-1]
    ma5, ma10, ma20 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20)
    ma60 = _ma(closes, 60) if len(closes) >= 60 else None
    ma20_prev = _ma(closes[:-5], 20)
    slope = ((ma20 / ma20_prev - 1.0) * 100.0) if (ma20 and ma20_prev) else None
    win = closes[-60:] if len(closes) >= 60 else closes
    hi, lo = max(win), min(win)
    pos60 = ((px - lo) / (hi - lo)) if hi > lo else 0.5
    chg5 = (px / closes[-6] - 1.0) * 100.0 if len(closes) > 6 else None
    chg20 = (px / closes[-21] - 1.0) * 100.0 if len(closes) > 21 else None
    from_high = (px / hi - 1.0) * 100.0 if hi else None

    up = ma20 and ma20_prev and px > ma20 and ma20 > ma20_prev
    down = ma20 and ma20_prev and px < ma20 and ma20 < ma20_prev
    if ma60 and up and px > ma60:
        trend = "上升"
    elif down and (ma60 is None or px < ma60):
        trend = "下跌"
    else:
        trend = "震荡"
    return {"trend": trend, "ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60,
            "ma20_slope": slope, "chg5": chg5, "chg20": chg20,
            "pos60": round(pos60, 3), "from_high": from_high, "price": px}


def market_chg5(snaps=None):
    """大盘（或任意指数）近 5 日涨跌幅，用于判断"大盘在跌"。"""
    if not snaps:
        return None
    closes = []
    for s in snaps:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            closes.append(c)
    if len(closes) < 6:
        return None
    return (closes[-1] / closes[-6] - 1.0) * 100.0


def _closes(snaps):
    out = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            out.append(c)
    return out


def board_index(code):
    """所属板块 → 基准指数（§64 ③：创业板下行时个股再强也扛不住板块 β）。"""
    c = "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]
    if c[:3] in ("688", "689"):
        return "sh000688", "科创50"
    if c[:3] in ("300", "301"):
        return "sz399006", "创业板"
    return "sh000001", "上证"


_IDX_STORE_CACHE = {}


def board_state(code, store=None):
    """按个股所属板块取基准指数的三态（跌透/中线/强势）。取不到返回 中线。"""
    idx, name = board_index(code)
    snaps = None
    try:
        if isinstance(store, dict):
            snaps = (store.get(idx) or {}).get("snaps")
    except Exception:  # noqa: BLE001
        snaps = None
    if not snaps:
        try:
            from kline import kline_store as _kline_store # noqa: PLC0415
            if not _IDX_STORE_CACHE:
                _IDX_STORE_CACHE.update(_kline_store.load_store() or {})
            snaps = (_IDX_STORE_CACHE.get(idx) or {}).get("snaps") or []
        except Exception:  # noqa: BLE001
            snaps = []
    label = "中线"
    if snaps:
        try:
            from market import market_env as ME # noqa: PLC0415
            label = (ME.state3(snaps) or {}).get("label") or "中线"
        except Exception:  # noqa: BLE001
            label = "中线"
    return {"idx": idx, "idx_name": name, "idx_label": label}


def slope_stage(snaps, price=None):
    """§64 ①：MA20 近 5 日斜率分档（加速 / 走平前兆 / 走平 / 下行 / 破位）。"""
    closes = _closes(snaps)
    if len(closes) < 35:
        return {"stage": "未知", "slope": None, "slope_prev": None}
    ma20 = _ma(closes, 20)
    ma20p = _ma(closes[:-5], 20)
    ma20pp = _ma(closes[:-10], 20)
    if not (ma20 and ma20p and ma20pp):
        return {"stage": "未知", "slope": None, "slope_prev": None}
    sl = (ma20 / ma20p - 1.0) * 100.0
    prev = (ma20p / ma20pp - 1.0) * 100.0
    try:
        px = float(price) if price else closes[-1]
    except (TypeError, ValueError):
        px = closes[-1]
    if px < ma20 and sl < SLOPE_DOWN:
        stage = "破位"
    elif sl > SLOPE_UP:
        stage = "上涨加速" if (prev <= 0 or sl >= prev * SLOPE_DECAY_RATIO) else "走平前兆"
    elif sl < SLOPE_DOWN:
        stage = "下行"
    else:
        stage = "走平"
    return {"stage": stage, "slope": round(sl, 3), "slope_prev": round(prev, 3)}


def vol_ratio(snaps):
    """当日量 / 前 5 日均量；无量能字段返回 0。"""
    vs = []
    for s in snaps or []:
        try:
            vs.append(float(s.get("volume") or 0))
        except (TypeError, ValueError):
            vs.append(0.0)
    vs = [v for v in vs if v > 0]
    if len(vs) < 6:
        return 0.0
    base = sum(vs[-6:-1]) / 5.0
    return (vs[-1] / base) if base > 0 else 0.0


# ── 三种逐票操作模式（2026-12-19 用户口径 + 网上公开算法整理）──
# tt    做T  ：保持仓位滚动做T（动态分仓）；大盘走弱预期→减底仓（可减到只留一手）；T 完总仓位≈不变
# un    解套  ：滚动T降成本 + 跌稳才正金字塔小批加仓（≤20%，10/6/4 递减，最多3批）→ 回本价清仓离场
# swing 波段  ：趋势未走完一直持有；走平前兆/高位滞涨/大盘弱→先减半，跌破MA20/MA20下行→清仓
# 参考公开做法：网格/ATR 间距 + 最大层数上限、正金字塔（越跌买越少，避免马丁/倒金字塔爆仓）、
#   波段移动止盈（走平/跌破均线/吊灯退出思路），个股/加仓资金均设硬上限；任何模式大盘转弱都减仓。
UN_T_RATIO_CAP = 0.50          # 解套：滚动T总仓位封顶（半仓滚动，尽快降成本）
UN_ADD_CAP_PCT = 0.20          # 解套：正金字塔加仓合计上限（≤持仓20%）
UN_ADD_PLAN = ((0.10, 0.0), (0.06, -5.0), (0.04, -10.0))  # (占持仓比例, 距现价%)
SWING_T_RATIO_CAP = 0.25       # 波段：强势上升才给轻仓T（怕T飞）


def _timing_advice(now_hhmm=None, day_max_gain_pct=None, regime=None):
    """条件概率做T择时（读 data/stats/intraday_timing.json；缺失则 None 不阻塞）。"""
    if not now_hhmm or day_max_gain_pct is None:
        return None
    try:
        from screen import intraday_timing as _IT
        return _IT.should_wait(now_hhmm, day_max_gain_pct, regime or "震荡")
    except Exception:  # noqa: BLE001
        return None


def dynamic_t_plan(mode="tt", trend="震荡", stage="走平", pos=0.5, from_high=None,
                   idx_label="中线", bottoming=False, px=0.0,
                   now_hhmm=None, day_max_gain_pct=None, regime=None):
    """动态 T 仓位 + 分仓批数 + 解套加仓计划（PC/APK 同口径，纯函数）。

    返回 {mode, ratio(本轮滚动T占持仓比例), tranche_n(分几批), tranche_ratio,
          add_cap_pct(解套允许净加仓上限), add_plan([{pct,price}]), exit_on_cost, why, line}
    """
    mode = str(mode or "tt").strip().lower()
    mode = mode if mode in ("manual", "tt", "un", "swing") else "manual"
    trend = str(trend or "震荡")
    stage = str(stage or "走平")
    idx_label = str(idx_label or "中线")
    try:
        pos = float(pos)
        px = float(px or 0)
    except (TypeError, ValueError):
        pos, px = 0.5, 0.0

    # 手动：不参与自动交易/自动做T（ratio=0），只保留人工操作
    if mode == "manual":
        return {"mode": "manual", "ratio": 0.0, "tranche_n": 0,
                "tranche_ratio": 0.0, "add_cap_pct": 0.0, "add_plan": [],
                "exit_on_cost": False, "why": "手动·不自动交易", "line": "手动·不自动交易", "timing": None}

    # 波段：怕 T 飞 → 只在「强势+上升加速/走平」给轻仓 T（≤25%，2批），其余不给 T
    if mode == "swing":
        if trend == "上升" and idx_label == "强势" and stage in ("上涨加速", "走平"):
            ratio, n, why = SWING_T_RATIO_CAP, 2, "波段·强势上升（轻仓T防T飞）"
        else:
            ratio, n, why = 0.0, 0, "波段·不做T（趋势未确认/走弱）"
        tr = ratio / n if n else 0.0
        line = ("%s %s" % (why, ("总%g%% 分%d批滚动（每批%g%%）" % (
            round(ratio * 100), n, round(tr * 100))) if ratio > 0 else "")) if ratio > 0 else why
        _tm = _timing_advice(now_hhmm, day_max_gain_pct, regime)
        if _tm and _tm.get("ok"):
            line += "｜" + _tm.get("reason", "")
        return {"mode": "swing", "ratio": round(ratio, 3), "tranche_n": n,
                "tranche_ratio": round(tr, 3), "add_cap_pct": 0.0, "add_plan": [],
                "exit_on_cost": False, "why": why, "line": line, "timing": _tm}

    if trend == "上升":
        if stage in ("走平前兆", "下行", "破位"):
            base, why = 0.50, "上升但动能衰减（半仓滚动）"
        elif idx_label == "强势":
            base, why = 1.00, "强势+确定上涨（满仓滚动）"
        elif idx_label == "跌透":
            base, why = 0.50, "个股上升但板块指数跌透（半仓滚动）"
        else:
            base, why = 0.75, "上升趋势（3/4仓滚动）"
    elif trend == "下跌":
        base, why = 0.25, "下跌趋势（1/4轻仓滚动/反T为主）"
    elif trend == "未知":
        base, why = 0.30, "K线不足（轻仓滚动）"
    elif stage in ("走平前兆", "下行", "破位"):
        base, why = 0.33, "震荡走弱（1/3轻仓滚动）"
    elif pos >= HIGH_POS or (from_high is not None and from_high > -3.0):
        base, why = 0.75, "震荡高位（高抛为主，3/4仓滚动）"
    elif pos <= LOW_POS:
        base, why = 0.40, "震荡低位（低吸为主，4成滚动）"
    elif idx_label == "强势":
        base, why = 0.67, "板块指数强势（2/3仓滚动）"
    else:
        base, why = 0.50, "震荡常态（半仓滚动）"

    # 分仓批数：满仓拆 4 批、中大仓位 3 批、小仓位 2 批
    if base >= 0.9:
        ratio, n = 1.0, 4
    elif base >= 0.65:
        ratio, n = 0.67, 3
    elif base >= 0.45:
        ratio, n = 0.5, 3
    elif base >= 0.35:
        ratio, n = 0.33, 2
    else:
        ratio, n = 0.25, 2
    add_cap = 0.0
    add_plan = []
    exit_on_cost = False
    if mode == "un":
        # 解套：滚动T封顶半仓；跌稳/未破位才正金字塔小加（10%/6%/4% → 合计≤20%，
        # 越跌买越少；趋势走坏/破位一律暂停加仓只滚动T）→ 回本价清仓
        ratio = min(ratio, UN_T_RATIO_CAP)
        n = 3 if ratio >= 0.40 else 2
        why = "解套·滚动T降成本"
        exit_on_cost = True
        if bottoming and trend not in ("下跌",) and stage not in ("下行", "破位", "未知"):
            add_cap = UN_ADD_CAP_PCT
            if px > 0:
                add_plan = [{"pct": frac, "price": round(px * (1 + off / 100.0), 3)}
                            for frac, off in UN_ADD_PLAN]
    tr = ratio / n
    line = "%s 总%g%% 分%d批滚动（每批%g%%）" % (
        why, round(ratio * 100), n, round(tr * 100))
    if mode == "un":
        if add_plan:
            line += "｜正金字塔加仓≤20%（10%/6%/4% 跌稳才加）"
        else:
            line += "｜趋势未稳不加仓"
        line += "｜回本清仓"
    _tm = _timing_advice(now_hhmm, day_max_gain_pct, regime)
    if _tm and _tm.get("ok"):
        line += "｜" + _tm.get("reason", "")
    return {"mode": mode, "ratio": round(ratio, 3), "tranche_n": n,
            "tranche_ratio": round(tr, 3), "add_cap_pct": add_cap, "add_plan": add_plan,
            "exit_on_cost": exit_on_cost, "why": why, "line": line, "timing": _tm}


def bottoming_ok(snaps, px=None):
    """跌不动信号（解套允许小批净加仓的前提）：MA20 不下行 + 站回 MA5 + 距 20 日低≤12%。"""
    cl = _closes(snaps)
    if len(cl) < 25:
        return False
    try:
        p = float(px) if px else cl[-1]
    except (TypeError, ValueError):
        p = cl[-1]
    ma5 = sum(cl[-5:]) / 5.0
    ma20 = sum(cl[-20:]) / 20.0
    ma20_prev = sum(cl[-25:-5]) / 20.0
    low20 = min(float(s.get("low") or 0) for s in snaps[-20:] if s.get("low")) \
        if any(s.get("low") for s in snaps[-20:]) else min(cl[-20:])
    return bool(ma20 >= ma20_prev and p > ma5 and low20 > 0 and p <= low20 * 1.12)


def limit_strong_snaps(snaps, px=None, code=None, store=None):
    """涨停/强趋势识别（2026-12-21，PC/APK 同口径，接 limit_guard 共享层）：

    近 5~10 交易日出现涨停 + 趋势向上（MA5>MA10>MA20 且 MA20 不下行）+ 未破 MA10
    + 四大指数至少 2 个 UP；命中后按同票豁免次数递减（第1次卖1/3、第2次卖1/2、第3次关闭）。
    """
    try:
        from live import limit_guard as LG
        return LG.evaluate(snaps=snaps, code=code, px=px, store=store)
    except Exception:
        return {"hit": False, "why": "limit_guard 不可用"}


def _advice_impl(snaps, price=None, label="中线", bench=None, mkt5=None, code=None, store=None,
           idx_label=None, t_ratio=None, mode=None, cost=None,
           now_hhmm=None, day_max_gain_pct=None, period=None):
    """给出今天的仓位建议（三种逐票模式，2026-12-19）。

    snaps : 个股日 K（升序，最后一根=最新）
    price : 实时价（None 用最后一根收盘）
    label : 大盘三态 跌透/中线/强势
    bench : 大盘日 K（可选，用来算大盘近 5 日）
    mkt5  : 大盘近 5 日涨跌幅（可选，优先于 bench 现算）
    mode  : "tt"=做T（默认）/ "un"=解套（滚动T+正金字塔小加→回本清仓）/ "swing"=波段（趋势持有·见顶分批清）
    cost  : 持仓成本价（解套算「距回本%」/回本清仓用）
    t_ratio : 旧固定仓位参数（已废弃，仅为兼容旧调用保留，不再覆盖动态仓位）
    """
    t = trend_of(snaps)
    if t["trend"] == "未知":
        return {"ok": False, "reason": "K线不足", "action": "T", "sell_pct": P_T,
                "keep_pct": 1 - P_T, "line": "⚖ 仓位建议：数据不足，按常规 5 成做T", **t}
    try:
        px = float(price) if price else t["price"]
    except (TypeError, ValueError):
        px = t["price"]
    if mkt5 is None and bench:
        mkt5 = market_chg5(bench)
    # §64 ③：基准指数**按个股所属板块**（688→科创50 / 300,301→创业板 / 其余→上证）。
    # 实测：创业板下行 × 个股「上涨加速」5日 -0.61%/胜41%（n=13258）→ 个股 α 扛不住板块 β。
    bs = board_state(code, store) if code else None
    if idx_label:
        label = idx_label
    elif bs and bs.get("idx_label"):
        label = bs["idx_label"]
    sl_info = slope_stage(snaps, price=px)
    sl_stage = sl_info.get("stage") or "未知"
    vr = vol_ratio(snaps)
    weak_mkt = (label == "跌透") or (mkt5 is not None and mkt5 <= WEAK_MKT5)
    strong_mkt = (label == "强势")

    pos = t["pos60"] if t["pos60"] is not None else 0.5
    chg20 = t["chg20"] or 0.0
    chg5 = t["chg5"] or 0.0
    high = pos >= HIGH_POS or (t["from_high"] is not None and t["from_high"] > -3.0)
    low = pos <= LOW_POS

    action, pct, reasons = "T", P_T, []
    # 破位：收盘跌破 MA60 2% 以上（趋势彻底坏，反弹都是逃命）
    ma60 = t.get("ma60")
    broken = bool(ma60 and px < ma60 * BREAK_MA60)

    # 已跌透（位置极低 + 20 日深跌）：不砍在最低点，留底仓等反弹再减
    deep = (pos <= 0.25 and chg20 <= -20.0)
    # ── §64 新增档位（比旧分支更具体，放在链首）──
    idx_weak = weak_mkt
    above60 = bool(ma60 and px >= ma60 * BREAK_MA60)
    idx_name = (bs or {}).get("idx_name", "大盘")
    _md = str(mode or "tt").strip().lower()
    _md = _md if _md in ("manual", "tt", "un", "swing") else "manual"
    _bottom = bottoming_ok(snaps, px)
    _regime = "走强" if label == "强势" else ("走弱" if label == "跌透" else "震荡")
    _plan = dynamic_t_plan(mode=_md, trend=t["trend"], stage=sl_stage, pos=pos,
                           from_high=t.get("from_high"), idx_label=label,
                           bottoming=_bottom, px=px, now_hhmm=now_hhmm,
                           day_max_gain_pct=day_max_gain_pct, regime=_regime)
    _trend = t["trend"]
    _macd = _macd_of_snaps(snaps)
    _kdj = _kdj_of_snaps(snaps)
    _kdj_low = _kdj_low_bonus(_kdj)
    _per = str(period or "").strip() or _holding_period(code)
    _base = {"ok": True, "mode": _md, "t_plan": _plan, "timing": _plan.get("timing"), "label": label,
             "mkt5": round(mkt5, 2) if mkt5 is not None else None,
             "weak_mkt": weak_mkt, "price": px, "slope_stage": sl_stage,
             "slope": sl_info.get("slope"), "slope_prev": sl_info.get("slope_prev"),
             "vol_ratio": round(vr, 2), "idx_code": (bs or {}).get("idx"),
             "idx_name": idx_name, "idx_label": label,
             "macd": _macd, "kdj": _kdj, "kdj_low_bonus": _kdj_low, "period": _per, **t}

    # ── 手动（manual）：不自动交易，不输出自动买卖建议 ──
    if _md == "manual":
        _line = "⚖ 手动：不自动交易（程序不自动做T/解套/波段，仍可人工操作）"
        return dict(_base, action="MANUAL", sell_pct=0.0, keep_pct=1.0,
                    action_cn="手动", reasons=["手动·不自动交易"], line=_line)

    # ── 波段（swing）：趋势没走完一直拿；走平前兆/高位滞涨/大盘弱→先减半；跌破MA20/下行→清仓 ──
    if _md == "swing":
        _rs = []
        _broke20 = bool(t.get("ma20") and px < t["ma20"] and (t.get("ma20_slope") or 0) < 0)
        # 2026-12-19 公开规则回测：吊灯移动止盈（高点回撤 max(6%, 2.5×ATR20%)）优于固定止盈。
        _hi_win = [float(x.get("high") or 0) for x in (snaps or [])[-20:]]
        _hi20 = max(_hi_win) if _hi_win else 0.0
        _atr20 = _atr_pct(snaps, 20)
        _trail_pct = max(6.0, min(15.0, 2.5 * _atr20 if _atr20 > 0 else 6.0))
        _chand = bool(_hi20 > 0 and px > 0 and (_hi20 / px - 1.0) * 100.0 >= _trail_pct
                      and (chg20 > 0 or _trend == "上升"))
        if _trend == "下跌" or sl_stage in ("下行", "破位") or _broke20:
            _act, _pct, _cn = "SELL_ALL", 1.0, "波段清仓"
            _rs.append("波段走完（跌破MA20/MA20下行）→ 一次性清仓落袋")
        elif _chand:
            _act, _pct, _cn = "SELL_ALL", 1.0, "吊灯止盈"
            _rs.append("吊灯移动止盈：距20日高%.2f回撤%.1f%%≥%.1f%%（2.5×ATR20）→ 清仓落袋"
                       % (_hi20, (_hi20 / px - 1.0) * 100.0, _trail_pct))
        elif weak_mkt and _trend != "上升":
            _act, _pct, _cn = "SELL_MORE", 0.7, "大盘转弱减仓"
            _rs.append("大盘有下跌预期＋波段转弱：先减7成，余仓破MA20清")
        elif sl_stage == "走平前兆" or weak_mkt or (high and chg5 <= 0):
            _act, _pct, _cn = "SELL_HALF", 0.5, "见顶先减半"
            _rs.append("趋势走平前兆/高位滞涨/大盘弱 → 先减半，余仓跌破MA20清")
        elif _trend == "上升":
            _act, _pct, _cn = "HOLD_SWING", 0.0, "波段持有"
            _rs.append("波段未走完（上升趋势/MA20上方）→ 继续持有，不轻易T飞")
        else:
            _act, _pct, _cn = "HOLD_SWING", 0.0, "波段持有"
            _rs.append("震荡未破位：持有观察，走平/滞涨再减半")
        _keep = round(1.0 - _pct, 2)
        _leg = "清仓" if _pct >= 0.999 else (
            "卖%d成/留%d成" % (round(_pct * 10), round(_keep * 10)) if _pct > 0 else "持有不动")
        _line = "⚖ 波段：%s %s ← %s" % (_cn, _leg, "；".join(_rs))
        return dict(_base, action=_act, sell_pct=round(_pct, 2), keep_pct=_keep,
                    action_cn=_cn, reasons=_rs, line=_line)

    # ── 解套（un）：回本价→清理清仓；未回本→滚动T降成本 + 跌稳正金字塔小加（≤20%） ──
    if _md == "un":
        _rs = []
        try:
            _cost = float(cost or 0)
        except (TypeError, ValueError):
            _cost = 0.0
        if _cost > 0 and px >= _cost:
            _act, _pct, _cn = "CLEAR", 1.0, "回本清理"
            _rs.append("现价%.2f≥成本%.2f 已回本 → 清仓清理（把本收回来）" % (px, _cost))
            _line = "⚖ 解套：%s 清仓 ← %s" % (_cn, "；".join(_rs))
            _plan = dict(_plan, line="回本≥%.2f → 清仓离场" % _cost)
            return dict(_base, t_plan=_plan, action=_act, sell_pct=1.0, keep_pct=0.0,
                        action_cn=_cn, reasons=_rs, line=_line)
        _pct = float(_plan["ratio"])
        _keep = round(1.0 - _pct, 2)
        _rs.append("大盘%s%s" % (label, "（转弱预期：只滚动T不加仓）" if weak_mkt else ""))
        _back = ("距回本 +%.1f%%（成本%.2f）" % ((_cost / px - 1) * 100, _cost)) if _cost > 0 else ""
        _line = "⚖ 解套：解套滚动T 卖%s/留%s ← %s%s；%s" % (
            _tratio_cn(_pct), _tratio_cn(_keep), _plan["line"],
            ("；" + _back) if _back else "", "；".join(_rs))
        return dict(_base, action="T", sell_pct=round(_pct, 2), keep_pct=_keep,
                    action_cn="解套滚动T", reasons=_rs, line=_line)
    # ── 2026-12-21：中线/长线/ETF 做T 的 MACD 大方向仓位规则（用户口径）──
    # 红转绿 → 卖多留少（留约3成小仓做T）；绿柱 → 留小仓，绿柱+跌破MA20 → 清仓；
    # 绿转红 → 分批加回（优先回到原始仓位，单次≤3成，不重仓猛干）；红区 → 留多T少（怕飞）。
    _macd_scope = bool(_md == "tt" and (str(_per) in ("中线", "长线") or _is_etf_code(code)))
    if _macd_scope and _macd:
        _ms = _macd.get("state")
        _ma20_v = t.get("ma20")
        _below20 = bool(_ma20_v and px < float(_ma20_v))
        _knote = ("；KDJ超卖(J=%.0f/K=%.0f)低吸加成" % (_kdj.get("j", 0), _kdj.get("k", 0))
                  if _kdj_low else "")
        if _ms == "red_to_green":
            _rs = ["MACD红转绿：卖多留少（留约3成小仓做T，不空仓）" + _knote]
            return dict(_base, action="SELL_MORE", sell_pct=0.7, keep_pct=0.3,
                        action_cn="MACD红转绿·卖多留少", reasons=_rs,
                        line="⚖ 仓位建议：MACD红转绿 卖7成/留3成 ← " + "；".join(_rs))
        if _ms == "green":
            if _below20:
                _rs = ["MACD绿柱且收盘<MA20：暴跌/弱势清仓" + _knote]
                return dict(_base, action="SELL_ALL", sell_pct=1.0, keep_pct=0.0,
                            action_cn="MACD绿柱破MA20·清仓", reasons=_rs,
                            line="⚖ 仓位建议：MACD绿柱破MA20 清仓 ← " + "；".join(_rs))
            _rs = ["MACD绿柱：只留约3成小仓做T，等转红再分批加回" + _knote]
            return dict(_base, action="SELL_MORE", sell_pct=0.7, keep_pct=0.3,
                        action_cn="MACD绿柱·留小仓做T", reasons=_rs,
                        line="⚖ 仓位建议：MACD绿柱 卖7成/留3成 ← " + "；".join(_rs))
        if _ms == "green_to_red":
            _rs = ["MACD绿转红：分批加回，优先回到原始仓位，单次≤3成，不重仓猛干" + _knote]
            return dict(_base, action="BUY_BACK", sell_pct=0.0, keep_pct=1.0,
                        add_back_pct=0.3, action_cn="MACD转红·分批加回", reasons=_rs,
                        line="⚖ 仓位建议：MACD转红 分批加回（单次≤3成，优先回原仓） ← " + "；".join(_rs))
    if above60 and idx_weak and vr >= HEAVY_VOL and pos >= 0.6:
        action, pct = "SELL_MORE", P_DANGER
        reasons.append("仍在MA60上方+%s指数走弱+放量滞涨(量比%.1f)：§64 最危险格，只留1成" % (idx_name, vr))
    elif sl_stage == "走平前兆" and pos >= 0.5:
        action, pct = "SELL_MORE", P_SLOPE_DECAY
        reasons.append("MA20 斜率由%+.2f%%衰减到%+.2f%%（走平前兆=§64 最差档 -3.43%% MAE）：卖7成留3成"
                       % (sl_info.get("slope_prev") or 0.0, sl_info.get("slope") or 0.0))
    elif sl_stage == "走平" and idx_weak:
        action, pct = "SELL", P_SELL
        reasons.append("MA20 走平+%s指数走弱：卖7成" % idx_name)
    elif t["trend"] == "下跌" and weak_mkt and broken and not deep:
        # §64 ②：破位**不等于**该砍光（破位档 5日 +0.55%）；放量恐慌盘更是反弹买点（+1.46%）
        action = "SELL"
        if vr >= HEAVY_VOL:
            pct = P_BREAK_VOL
            reasons.append("放量破位(量比%.1f)：恐慌盘后反弹概率大，卖3成、当日低吸回补（§64）" % vr)
        else:
            pct = P_BREAK_LIGHT
            reasons.append("破位但未放量：卖4成，不砍最低点，收回MA20再回补（§64）")
    elif t["trend"] == "下跌" and weak_mkt and broken:
        action, pct = "SELL", P_BREAK_LIGHT
        reasons.append("破位且已跌透(%+.0f%%)：卖4成，反弹到 MA20 再减（§64 不砍光）" % chg20)
    elif t["trend"] == "下跌" and weak_mkt:
        # §64：破位下跌 + 指数走弱时，高位才卖 9 成；已在低位只卖 7 成（破位档不砍最低点）
        if pos >= 0.6:
            action, pct = "SELL_MORE", P_SELL_MORE
            reasons.append("下跌趋势+%s指数走弱+仍在中高位：不长期持有，卖9成" % idx_name)
        else:
            action, pct = "SELL", P_SELL
            reasons.append("下跌趋势+%s指数弱但已在低位(%.0f%%)：卖7成，反弹到MA20再减（§64）" % (idx_name, pos * 100))
    elif high and chg20 >= HOT_CHG20 and chg5 <= 0:
        action, pct = "SELL_ALL", P_SELL_ALL
        reasons.append("涨过头(%+.0f%%)且已转弱，先清再等低吸" % chg20)
    elif t["trend"] == "下跌":
        # 破位档（收<MA20 且 MA20 下行）：5日 +0.55% / MAE -2.86%（与基准持平）→ 卖 4 成，不砍最低点
        action, pct = "SELL", P_BREAK_LIGHT
        reasons.append("跌破 MA20 且 MA20 下行（破位档：卖4成，收回 MA20 再回补）")
    elif high and chg20 >= STRONG_CHG20:
        if weak_mkt or chg5 <= 0:
            action, pct = "SELL_MORE", P_SELL_MORE
            reasons.append("高位滞涨/大盘弱，涨过一波先多卖")
        else:
            action, pct = "SELL_MORE", P_SELL
            reasons.append("高位仍在冲，大胆卖但留底仓防踏空")
    elif high:
        action, pct = "SELL", P_SELL
        reasons.append("接近 60 日高位")
    elif t["trend"] == "上升" and not weak_mkt:
        action, pct = "HOLD", P_HOLD
        reasons.append("确定上涨，持有为主防踏空（只在高抛档卖 2 成）")
    elif low and weak_mkt:
        action, pct = "BUY_BACK", P_T
        reasons.append("低位+%s指数跌透：只做日内低吸回补，**不加底仓**（§64 ③）" % idx_name)
    elif low:
        action, pct = "BUY_BACK", 0.4
        reasons.append("60 日低位，等低吸档买回（%s指数%s：加仓等指数转强）" % (idx_name, label))
    else:
        reasons.append("震荡区，常规做T")
    if _macd_scope and _macd and _macd.get("state") == "red" and action in ("T", "SELL", "SELL_MORE") and pct > 0.3:
        action, pct = "T", 0.3
        reasons.append("MACD红区：留多T少（怕飞），最多卖3成")
    if _kdj_low and action in ("BUY_BACK", "T", "HOLD"):
        reasons.append("KDJ超卖(J=%.0f/K=%.0f)：低吸加成（仅加成，不设主闸）"
                       % (_kdj.get("j", 0), _kdj.get("k", 0)))

    keep = round(1.0 - pct, 2)
    act_cn = {"HOLD": "拿住（卖2成）", "T": "常规做T", "SELL": "减仓",
              "SELL_MORE": "大胆多卖", "SELL_ALL": "清仓（反弹即卖）",
              "BUY_BACK": "低吸回补"}.get(action, action)
    # 做T（tt）：维持仓位滚动做T；大盘转弱/破位时按风控档适当减底仓（可减到只留一手）
    pos_s = "卖满10成（清仓）" if pct >= 0.999 else (
        "卖%d成/留%d成" % (round(pct * 10), round(keep * 10)))
    if weak_mkt and action in ("HOLD", "T", "BUY_BACK"):
        reasons.append("大盘有下跌预期：适当减仓，最多只留一手（底仓可降到1手）")
    line = "⚖ 仓位建议：%s  %s ← %s" % (act_cn, pos_s, "；".join(reasons))
    if action in ("T", "BUY_BACK"):
        pct = float(_plan["ratio"])
        keep = round(1.0 - pct, 2)
        line = ("⚖ 仓位建议：%s 卖%s/留%s ← %s；%s"
                % (act_cn, _tratio_cn(pct), _tratio_cn(keep), _plan["line"],
                   "；".join(reasons)))
    return dict(_base, t_plan=_plan, action=action, sell_pct=round(pct, 2), keep_pct=keep,
                action_cn=act_cn, reasons=reasons, line=line, kdj_low_bonus=_kdj_low)


def advice(snaps, price=None, label="中线", bench=None, mkt5=None, code=None, store=None,
           idx_label=None, t_ratio=None, mode=None, cost=None,
           now_hhmm=None, day_max_gain_pct=None, period=None):
    """仓位建议（2026-12-21 外层包装）：tt 模式命中涨停强趋势时，高抛只减 1/3 留底仓。"""
    res = _advice_impl(snaps, price=price, label=label, bench=bench, mkt5=mkt5,
                       code=code, store=store, idx_label=idx_label, t_ratio=t_ratio,
                       mode=mode, cost=cost, now_hhmm=now_hhmm,
                       day_max_gain_pct=day_max_gain_pct, period=period)
    try:
        if isinstance(res, dict) and res.get("ok") and str(res.get("mode") or "") == "tt":
            ls = limit_strong_snaps(snaps, price or res.get("price"), code, store=store)
            res["limit_guard"] = ls
            _cap = float(ls.get("cap_sell_pct") or 0.33)
            if ls.get("hit") and float(res.get("sell_pct") or 0) > _cap + 0.001:
                _old_cn = str(res.get("action_cn") or "")
                _lvl = str(ls.get("level") or "首次豁免")
                res["sell_pct"] = _cap
                res["keep_pct"] = round(1.0 - _cap, 2)
                res["action_cn"] = "涨停强趋势·%s 只减%.0f%%留%.0f%%" % (
                    _lvl, _cap * 100, (1 - _cap) * 100)
                _rs = list(res.get("reasons") or [])
                _rs.append("涨停强趋势豁免(%s,%s)：%s 封顶为高抛只减%.0f%%留%.0f%%，回踩MA5 %.2f/MA10 %.2f接回"
                           % (_lvl, ls.get("market_note") or "", _old_cn, _cap * 100,
                              (1 - _cap) * 100, ls["ma5"], ls["ma10"]))
                res["reasons"] = _rs
                res["line"] = ("⚖ 仓位建议：涨停强趋势·%s 高抛只减%.0f%%/留%.0f%% ← 原建议「%s」封顶；"
                               "回踩MA5 %.2f/MA10 %.2f接回"
                               % (_lvl, _cap * 100, (1 - _cap) * 100, _old_cn,
                                  ls["ma5"], ls["ma10"]))
                try:
                    from live import limit_guard as _LG
                    _LG.record_use(code, ls.get("lu_date"),
                                   time.strftime("%Y-%m-%d"), "ADVICE_CAP")
                except Exception:
                    pass
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-22：市场宽度（冰点/沸点）做T偏置（A/B：冰点/偏冷日正T超额为正、反T为负）
    try:
        from market import breadth_regime as _BR
        _b = _BR.bias()
        if isinstance(res, dict) and res.get("ok") and _b.get("ok"):
            res["breadth"] = _b
            if str(res.get("mode") or "") == "tt" and _b.get("prefer") == "T_BUY":
                _cap = float(_b.get("sell_cap") or 0.40)
                _act = str(res.get("action") or "")
                # 只封顶正T腿（BUY 后的高抛 T/T_BUY）；SELL/SELL_MORE 属趋势风控离场，不封顶
                if _act == "T" and float(res.get("sell_pct") or 0) > _cap + 0.001:
                    res["sell_pct"] = _cap
                    res["keep_pct"] = round(1.0 - _cap, 2)
                    _rs = list(res.get("reasons") or [])
                    _rs.append("宽度%s→正T优先(A/B)：%s" % (_b.get("regime"), _b.get("ev")))
                    res["reasons"] = _rs
                    _ur = _b.get("up_ratio")
                    _ur_s = ("%.1f%%" % (float(_ur) * 100)) if _ur is not None else "—"
                    res["line"] = (str(res.get("line") or "") +
                                   "｜📊 宽度%s(上涨占比%s)→正T优先：卖%.0f%%封顶（不恐慌低位多卖）"
                                   % (_b.get("regime"), _ur_s, _cap * 100))
    except Exception:  # noqa: BLE001
        pass
    return res


def _atr_pct(snaps, n=14):
    """近 n 日 ATR 占前收%（日内真实波幅均值）。"""
    vals = []
    prev = None
    for s in snaps or []:
        try:
            hi = float(s.get("high") or 0); lo = float(s.get("low") or 0)
            cl = float(s.get("close") or 0)
        except (TypeError, ValueError):
            prev = None
            continue
        if hi <= 0 or lo <= 0 or prev is None or prev <= 0:
            prev = cl if cl > 0 else prev
            continue
        tr = max(hi - lo, abs(hi - prev), abs(lo - prev))
        vals.append(tr / prev * 100.0)
        prev = cl
    if not vals:
        return 0.0
    xs = vals[-n:]
    return sum(xs) / len(xs)


def _est_day_high(snaps):
    """近20日振幅中位 × 上影占比 → 预估次日日高（与 predict_range 同模型；不足返回 (0,0,0)）。"""
    try:
        from t import t_range as _TR
        r = _TR.predict_range(snaps)
        if r and float(r.get("pred_high") or 0) > 0:
            return float(r["pred_high"]), float(r.get("amp_pct") or 0), float(r.get("up_share") or 0.5)
    except Exception:  # noqa: BLE001
        pass
    return 0.0, 0.0, 0.5


def exit_high_plan(snaps, price=None, qty=0, prev_close=None, mkt_snaps=None,
                   mkt_gap_pct=None, mkt_name="大盘", code=None):
    """当日「冲高清仓/最高点卖出」计划（纯函数，PC/APK 同口径 + 大盘预估/开盘缺口动态调整）。

    先说明：任何人都无法提前知道当天精确最高点；公开常用做法是
      ① 用近 20 日振幅模型估「预期日高」pred_high（t_range.predict_range）；
      ② 在预估日高附近**分批限价挂卖**（前压目标价 0.5%，防差一分钱不成交）；
      ③ 冲高回落兜底：从当日最高回撤下清掉剩余（移动止盈/回撤条件单）；
      ④ 时间兜底：14:45 仍未触发则按现价清仓。
    2026-12-19 追加：同时对大盘（所属板块指数）做同模型预估日高；开盘集合竞价按
    mkt_gap_pct（大盘今开/昨收-1，%）动态切换策略：
      · 高开 >+0.3%：日高预估上移 0.45×gap（只计一半，防高开低走）；回落止盈放宽 ×1.15；
        分档 3.5:3.5:3；10:00 前回补缺口跌破昨收 → 转按平开/低开规则；
      · 低开 <-0.3%：日高下移 0.7×gap（上限 -1.8%）；首档加卖 5:3:2；回落止盈收紧 ×0.75；
        开盘 30 分钟不能收回昨收或跌破昨低 → 先按现价卖 5 成，不等冲高；
      · 平开/未开盘：按模型 4:3:3 执行。
    返回 {ok, high_est, band, amp_pct, atr_pct, tiers:[{pct, qty, price}], trailing_pct,
          time_stop, note, line, gap_mode, gap_pct, mkt:{...}, gap_rules:{low,flat,high}}。
    """
    cl = _closes(snaps)
    if len(cl) < 10:
        return {"ok": False, "reason": "K线不足", "line": "冲高清仓：K线不足"}
    base = float(prev_close or 0) or cl[-1]
    try:
        px = float(price or 0)
    except (TypeError, ValueError):
        px = 0.0
    atr = _atr_pct(snaps, 14)
    high_est, amp, up_share = _est_day_high(snaps)
    if not high_est or high_est <= 0:
        high_est = base * (1.0 + max(1.5, atr * 0.6) / 100.0)
    if not amp:
        amp = max(1.0, (high_est / base - 1.0) * 100.0 if base > 0 else 2.0)
        up_share = 0.5
    # ── 大盘预估 + 开盘缺口动态调整 ──
    mkt_high, mkt_amp, mkt_up = 0.0, 0.0, 0.5
    if mkt_snaps is not None and len(mkt_snaps) >= 12:
        mkt_high, mkt_amp, mkt_up = _est_day_high(mkt_snaps)
    try:
        gap = float(mkt_gap_pct) if mkt_gap_pct is not None else 0.0
    except (TypeError, ValueError):
        gap = 0.0
    if gap > 0.3:
        gap_mode = "高开"
        shift = min(1.2, gap * 0.45)          # 只把高开一半计入日高（高开易低走）
        trail_mult = 1.15
        tier_pcts = (0.35, 0.35, 0.30)
        rule_short = "大盘高开%+.2f%%→日高上移%.2f%%(计半)、回落放宽×1.15、分档3.5:3.5:3；10:00前回补缺口破昨收则转平/低开规则" % (gap, shift)
    elif gap < -0.3:
        gap_mode = "低开"
        shift = max(-1.8, gap * 0.7)          # 低开下移更多
        trail_mult = 0.75
        tier_pcts = (0.50, 0.30, 0.20)
        rule_short = "大盘低开%+.2f%%→日高下移%.2f%%、首档加卖5:3:2、回落收紧×0.75；开盘30分钟未收回昨收/破昨低→先按现价卖5成" % (gap, shift)
    else:
        if mkt_gap_pct is not None:
            gap_mode = "平开"
            rule_short = "大盘平开→按模型4:3:3执行"
        else:
            gap_mode = "未开盘"
            rule_short = "未开盘（按平开4:3:3预案，开盘按大盘缺口切换高/低开规则）"
        shift = 0.0
        trail_mult = 1.0
        tier_pcts = (0.40, 0.30, 0.30)
    high_est = high_est * (1.0 + shift / 100.0)
    above = False
    if px > high_est:
        # 现价已超预估日高 → 以现价为锚（冲高延续，分批上移挂），不假设还能涨很多
        above = True
        high_est = px
    anchors = (high_est * 0.995, high_est, high_est * 1.005)
    nd = 2 if high_est >= 1.0 else 3
    q = int(qty or 0)
    lots = q // 100
    qtys = [0, 0, 0]
    if lots >= 3:
        t_lots = [int(lots * tier_pcts[0]), int(lots * tier_pcts[1]), 0]
        t_lots[2] = max(0, lots - t_lots[0] - t_lots[1])
        qtys = [x * 100 for x in t_lots]
    elif lots > 0:
        if lots == 1:
            qtys = [100, 0, 0]
        elif lots == 2:
            qtys = [100, 100, 0]
    # 2026-12-21 涨停强趋势：冲高只减 1/3 留底仓（回踩 MA5/MA10 接回），不清仓
    _ls = limit_strong_snaps(snaps, px, code)
    if _ls.get("hit") and lots > 0:
        _capr = float(_ls.get("cap_sell_pct") or (1.0 / 3.0))
        cap_lots = int(lots * _capr) if lots >= 2 else 0
        if lots == 1:
            cap_lots = 1 if _capr >= 0.5 else 0
        qtys = [cap_lots * 100, 0, 0] if cap_lots > 0 else [0, 0, 0]
    tiers = []
    for i, (p, pr) in enumerate(zip(anchors, tier_pcts)):
        sp = round(p, nd)
        if i > 0 and sp <= tiers[-1]["price"]:
            sp = round(tiers[-1]["price"] + (0.01 if nd == 2 else 0.001), nd)
        t = {"pct": round(pr * 100), "price": sp}
        if q > 0:
            t["qty"] = qtys[i]
        tiers.append(t)
    trail0 = max(0.8, min(3.0, 0.6 * atr if atr > 0 else 0.8))
    trailing = round(max(0.6, min(3.5, trail0 * trail_mult)), 2)
    band = (round(anchors[0], nd), round(anchors[2], nd))
    parts = []
    for t in tiers:
        if q > 0 and t.get("qty"):
            parts.append("%d%%(%d股)@%.*f" % (t["pct"], t["qty"], nd, t["price"]))
        else:
            parts.append("%d%%@%.*f" % (t["pct"], nd, t["price"]))
    note = "现价已超预估日高，按现价上移挂" if above else ""
    if _ls.get("hit"):
        _capr = float(_ls.get("cap_sell_pct") or (1.0 / 3.0))
        note = (note + "｜" if note else "") + (
            "涨停强趋势(%s)：高抛只减%.0f%%留%.0f%%，回踩MA5 %.2f/MA10 %.2f接回"
            % (_ls.get("level") or "首次豁免", _capr * 100, (1 - _capr) * 100,
               _ls.get("ma5") or 0, _ls.get("ma10") or 0))
    mkt_txt = ""
    if mkt_high > 0:
        mkt_txt = "｜%s预估日高%.*f（%s%+.2f%%）" % (
            mkt_name, nd, round(mkt_high * (1.0 + shift / 100.0), nd), gap_mode, gap)
    line = ("冲高清仓：%s预估日高%.*f（区间%.*f~%.*f）%s｜%s｜%s｜冲高回落%.1f%%清余仓｜14:45未触发按现价清"
            % (("%s｜" % note) if note else "", nd, high_est, nd, band[0], nd, band[1],
               mkt_txt, " / ".join(parts), rule_short, trailing))
    gap_rules = {
        "low": "低开<-0.3%：日高下移0.7×gap（≤-1.8%），5:3:2首档加卖，回落×0.75；30分钟未收回昨收/破昨低→先卖5成",
        "flat": "平开±0.3%：按模型 4:3:3，回落止盈按 ATR×0.6（0.8%~3.0%）",
        "high": "高开>+0.3%：日高上移0.45×gap（≤+1.2%），3.5:3.5:3，回落×1.15；10:00前回补缺口破昨收→转平/低开规则",
    }
    return {"ok": True, "high_est": round(high_est, nd), "band": band,
            "amp_pct": round(amp, 2), "atr_pct": round(atr, 2),
            "up_share": round(float(up_share), 3),
            "tiers": tiers, "trailing_pct": trailing, "time_stop": "14:45",
            "above_est": above, "note": note,
            "gap_mode": gap_mode, "gap_pct": round(gap, 2),
            "mkt": {"name": mkt_name, "est_high": round(mkt_high * (1.0 + shift / 100.0), nd) if mkt_high > 0 else 0.0,
                    "amp_pct": round(mkt_amp, 2), "shift_pct": round(shift, 2),
                    "gap_mode": gap_mode, "gap_pct": round(gap, 2), "rule": rule_short},
            "gap_rules": gap_rules, "line": line,
            "limit_guard": _ls}


def _tratio_cn(x):
    try:
        v = round(float(x), 2)
    except (TypeError, ValueError):
        return "—"
    return {0.25: "1/4", 0.33: "1/3", 0.5: "半仓", 0.67: "2/3",
            0.75: "3/4", 1.0: "全仓"}.get(v, "%d成" % round(v * 10))


def _fmt(x):
    try:
        return "%.2f" % float(x)
    except (TypeError, ValueError):
        return "-"


if __name__ == "__main__":
    import argparse
    import os
    import sys

    sys.path.insert(0, HERE)
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--label", default="中线")
    a = ap.parse_args()
    from t import t_range as TR 
    from market import market_env as ME 
    from kline import kline_store as KS 
    codes = a.codes or [h.get("code") for h in
                        (TR.batch.__globals__.get("load_holdings")() if False else [])]
    if not codes:
        from t.t_range import holdings_paths
        import json
        for p in holdings_paths():
            try:
                with open(p, encoding="utf-8") as f:
                    codes += [h.get("code") for h in (json.load(f) or []) if h.get("code")]
            except Exception:
                pass
    store = KS.load_store() or {}
    bench = (store.get("sh000001") or {}).get("snaps") or []
    label = a.label or ME.state3(bench).get("label") or "中线"
    for c in dict.fromkeys(codes):
        snaps = (store.get(TR.full_code(c)) or {}).get("snaps") or []
        if not snaps:
            print("%-8s 无K线" % c)
            continue
        r = advice(snaps, label=label, bench=bench, code=c, store=store)
        print("%-8s %s 趋势%s 位%.0f%% 20日%+.1f%% 斜率档%s %+.2f/%+.2f 基准%s%s 量比%.2f | %s"
              % (c, _fmt(r["price"]), r["trend"], (r["pos60"] or 0) * 100,
                 r["chg20"] or 0, r.get("slope_stage"),
                 r.get("slope_prev") or 0, r.get("slope") or 0,
                 r.get("idx_name") or "-", r.get("idx_label") or "-",
                 r.get("vol_ratio") or 0, r["line"]))
