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


# ── 动态做T仓位 + 分仓滚动（2026-12-19 用户口径）──
# 做T：总仓位按「大盘行情 × 个股走势」动态给（强势+确定上涨可满仓滚动），但拆成多批限价执行
#      （分仓滚动，不一次性全卖/全买）；解套（不割肉）：滚动做T降成本为主，总T仓位封顶 4 成，
#      跌稳前不净加仓，跌稳最多净加 10% 持仓（尽量滚动做T实现）。
UN_T_RATIO_CAP = 0.40
UN_ADD_CAP_PCT = 0.10


def dynamic_t_plan(mode="tt", trend="震荡", stage="走平", pos=0.5, from_high=None,
                   idx_label="中线", bottoming=False):
    """动态 T 仓位 + 分仓批数（PC/APK 同口径，纯函数）。

    返回 {mode, ratio(本轮滚动T占持仓比例), tranche_n(分几批), tranche_ratio,
          add_cap_pct(解套允许净加仓上限), why, line}
    """
    mode = "un" if str(mode or "").strip().lower() == "un" else "tt"
    trend = str(trend or "震荡")
    stage = str(stage or "走平")
    idx_label = str(idx_label or "中线")
    try:
        pos = float(pos)
    except (TypeError, ValueError):
        pos = 0.5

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
    if mode == "un":
        ratio = min(ratio, UN_T_RATIO_CAP)
        n = 2 if ratio <= 0.25 else 3
        add_cap = UN_ADD_CAP_PCT if bottoming else 0.0
        why = "解套·不割肉 滚动做T"
    tr = ratio / n
    line = "%s 总%g%% 分%d批滚动（每批%g%%）" % (
        why, round(ratio * 100), n, round(tr * 100))
    if mode == "un":
        line += ("｜跌稳可小加≤%g%%" % round(add_cap * 100)) if add_cap > 0 else "｜不净加仓"
    return {"mode": mode, "ratio": round(ratio, 3), "tranche_n": n,
            "tranche_ratio": round(tr, 3), "add_cap_pct": add_cap,
            "why": why, "line": line}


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


def advice(snaps, price=None, label="中线", bench=None, mkt5=None, code=None, store=None,
           idx_label=None, t_ratio=None, mode=None):
    """给出今天的仓位建议。

    snaps : 个股日 K（升序，最后一根=最新）
    price : 实时价（None 用最后一根收盘）
    label : 大盘三态 跌透/中线/强势
    bench : 大盘日 K（可选，用来算大盘近 5 日）
    mkt5  : 大盘近 5 日涨跌幅（可选，优先于 bench 现算）
    mode  : "tt"=做T（默认）/ "un"=解套（不割肉，滚动做T≤4成）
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

    keep = round(1.0 - pct, 2)
    act_cn = {"HOLD": "拿住（卖2成）", "T": "常规做T", "SELL": "减仓",
              "SELL_MORE": "大胆多卖", "SELL_ALL": "清仓（反弹即卖）",
              "BUY_BACK": "低吸回补"}.get(action, action)
    _mode = "un" if str(mode or "").strip().lower() == "un" else "tt"
    # 2026-12-19 动态分仓滚动：总T仓位随大盘三态+个股趋势动态给，分多批执行（替代旧固定 t_ratio）
    t_plan = dynamic_t_plan(mode=_mode, trend=t["trend"], stage=sl_stage, pos=pos,
                            from_high=t.get("from_high"), idx_label=label,
                            bottoming=bottoming_ok(snaps, px))
    if _mode == "un":
        # 解套 = 不割肉：不走清仓/大减仓建议，一律滚动做T（总T仓位封顶 4 成）
        if action == "BUY_BACK":
            act_cn = "低吸回补（解套）"
        else:
            action = "T"
            act_cn = "解套滚动T"
        pct = float(t_plan["ratio"])
        keep = round(1.0 - pct, 2)
        line = ("⚖ 仓位建议：%s 卖%s/留%s ← 解套·不割肉；%s；%s"
                % (act_cn, _tratio_cn(pct), _tratio_cn(keep), t_plan["line"],
                   "；".join(reasons)))
    else:
        pos_s = "卖满10成（清仓）" if pct >= 0.999 else (
            "卖%d成/留%d成" % (round(pct * 10), round(keep * 10)))
        line = "⚖ 仓位建议：%s  %s ← %s" % (act_cn, pos_s, "；".join(reasons))
        if action in ("T", "BUY_BACK"):
            pct = float(t_plan["ratio"])
            keep = round(1.0 - pct, 2)
            line = ("⚖ 仓位建议：%s 卖%s/留%s ← %s；%s"
                    % (act_cn, _tratio_cn(pct), _tratio_cn(keep), t_plan["line"],
                       "；".join(reasons)))
    return {"ok": True, "action": action, "sell_pct": round(pct, 2), "keep_pct": keep,
            "mode": _mode, "t_plan": t_plan,
            "action_cn": act_cn, "reasons": reasons, "line": line,
            "label": label, "mkt5": round(mkt5, 2) if mkt5 is not None else None,
            "weak_mkt": weak_mkt, "price": px,
            "slope_stage": sl_stage, "slope": sl_info.get("slope"),
            "slope_prev": sl_info.get("slope_prev"), "vol_ratio": round(vr, 2),
            "idx_code": (bs or {}).get("idx"), "idx_name": idx_name,
            "idx_label": label, **t}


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
