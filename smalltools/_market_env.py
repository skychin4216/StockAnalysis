# -*- coding: utf-8 -*-
"""大盘/环境层（2026-09-19 新增）——只做「环境判定」，不改原有选股规则。

依据用户选股思路文档：
  · 《主力資金動向判斷》：业界标准四因子 MFI(14) / CMF(20) / A-D 背离 / 主力净流入趋势；
    **A/D 背离**是识别主力吸筹最可靠信号之一（价跌 A/D 升 = 底背离/吸筹；价涨 A/D 降
    = 顶背离/出货=诱多）。
  · 《三层分级筛选系统》：环境差时（出货警告）应「短期不再新开仓、已持仓减仓」，
    底部启动第一根放量阳线则属吸筹例外。
  · 用户口径：不同环境（战争 / 加息 / 经贸 / 季节周期 春耕—夏—秋收—冬藏）用不同闸值。

本模块输出环境标签，供 generate_orders 做**闸门松紧自适应**（尽量不动原选股链路）：
    env = {
      "regime": "BULL"|"BEAR"|"CHOP",      # 大盘 MA20/MA60 状态
      "divergence": "BOTTOM"|"TOP"|"NONE", # A/D 背离（底背离=吸筹 / 顶背离=诱多）
      "mfi": float, "cmf": float, "ad_slope": float,
      "season": "春耕"|"夏长"|"秋收"|"冬藏",
      "tags": [...],                        # 环境标签（加息/战争/经贸 等外部事件由调用方注入）
    }
"""
import datetime


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def mfi(snaps, n=14):
    """Money Flow Index（成交量加权的 RSI）。>80 超买 / <20 超卖。"""
    if len(snaps) < n + 1:
        return None
    pos = neg = 0.0
    for i in range(len(snaps) - n, len(snaps)):
        tp = (_f(snaps[i].get("high")) + _f(snaps[i].get("low")) + _f(snaps[i].get("close"))) / 3
        tp0 = (_f(snaps[i - 1].get("high")) + _f(snaps[i - 1].get("low"))
               + _f(snaps[i - 1].get("close"))) / 3
        mf = tp * _f(snaps[i].get("volume"))
        if tp > tp0:
            pos += mf
        elif tp < tp0:
            neg += mf
    if neg <= 0:
        return 100.0 if pos > 0 else 50.0
    return 100 - 100 / (1 + pos / neg)


def cmf(snaps, n=20):
    """Chaikin Money Flow：>0.25 强势流入 / <-0.25 强势出货。"""
    if len(snaps) < n:
        return None
    num = den = 0.0
    for s in snaps[-n:]:
        h, l, c = _f(s.get("high")), _f(s.get("low")), _f(s.get("close"))
        v = _f(s.get("volume"))
        rng = h - l
        if rng <= 0:
            continue
        num += ((c - l) - (h - c)) / rng * v
        den += v
    return (num / den * 100) if den else None


def ad_series(snaps, n=60):
    """A/D 累积线（资金流量累积）。"""
    out, acc = [], 0.0
    for s in snaps[-n:]:
        h, l, c = _f(s.get("high")), _f(s.get("low")), _f(s.get("close"))
        v = _f(s.get("volume"))
        rng = h - l
        mfm = ((2 * c - h - l) / rng) if rng > 0 else 0.0
        acc += mfm * v
        out.append(acc)
    return out


def divergence(snaps, win=20):
    """A/D 背离：价跌 A/D 升 = BOTTOM(吸筹)；价涨 A/D 降 = TOP(诱多)。"""
    if len(snaps) < win + 5:
        return "NONE"
    seg = snaps[-win:]
    ad = ad_series(seg, win)
    if len(ad) < 10:
        return "NONE"
    px_chg = _f(seg[-1].get("close")) - _f(seg[0].get("close"))
    ad_chg = ad[-1] - ad[0]
    if px_chg < 0 and ad_chg > 0:
        return "BOTTOM"
    if px_chg > 0 and ad_chg < 0:
        return "TOP"
    return "NONE"


def regime(snaps):
    """大盘状态：MA20/MA60 多头= BULL / 空头= BEAR / 其余= CHOP。"""
    if len(snaps) < 60:
        return "CHOP"
    closes = [_f(s.get("close")) for s in snaps[-60:]]
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes) / 60
    last = closes[-1]
    if last > ma20 > ma60:
        return "BULL"
    if last < ma20 < ma60:
        return "BEAR"
    return "CHOP"


def season(d=None):
    """季节周期（用户口径：春耕/夏长/秋收/冬藏）。"""
    m = (d or datetime.date.today()).month
    if 2 <= m <= 4:
        return "春耕"
    if 5 <= m <= 7:
        return "夏长"
    if 8 <= m <= 10:
        return "秋收"
    return "冬藏"


def env_of(snaps, tags=None):
    """综合环境标签（snaps = 大盘指数日K，如 sh000001）。"""
    if not snaps:
        return {"regime": "CHOP", "divergence": "NONE", "season": season(),
                "tags": list(tags or [])}
    m, c = mfi(snaps), cmf(snaps)
    return {
        "regime": regime(snaps),
        "divergence": divergence(snaps),
        "mfi": round(m, 1) if m is not None else None,
        "cmf": round(c, 3) if c is not None else None,
        "season": season(),
        "tags": list(tags or []),
    }


def gate_adjust(env, max_pos60=None, bypass=None):
    """环境 → 闸门松紧（只在环境层做加减，不动原选股规则）。

    规则（保守优先，避免推翻历史高胜率配置）：
      · 顶背离/诱多（TOP）→ 收紧：距60日高更严（-12 或更严），且不放开口诀拦截；
      · 底背离（BOTTOM）+ 非熊市 → 放宽：距60日高放宽到 -3（允许跟启动）；
      · 熊市（BEAR）→ 收紧一档（更严 3 个点），且不放开口诀；
      · 其余维持原配置。
    返回 (max_pos60, bypass_set)。
    """
    bp = set(bypass or ())
    mp = max_pos60
    d = (env or {}).get("divergence")
    rg = (env or {}).get("regime")
    if d == "TOP":
        mp = min(mp, -12.0) if mp is not None else -12.0
        bp.discard("idiom")
    elif rg == "BEAR":
        mp = (mp - 3.0) if mp is not None else -8.0
        bp.discard("idiom")
    elif d == "BOTTOM":
        mp = max(mp, -3.0) if mp is not None else None
    return mp, bp


# ──────────────────────────────────────────────────────────────────────────
# 三态周期：跌透 / 中线 / 强势（2026-10-31 用户需求）
#
# 用户口径：推送里要直接看出「现在是大盘跌透、走到中线、还是强势」——
# 这三个词对应三种截然不同的操作（跌透=左侧分批/只做T不追；中线=正常做；
# 强势=可加仓但忌追高）。判定只用指数自身位置与动量，不看个股，避免与选股口径耦合。
#
# 阈值依据（与 docs/大盘环境与节日统计手册.md 一致）：
#   · 跌透：指数近5日 ≤ -4%（统计上「跌透」窗口 5 日胜率 65.4%、中位 +4.86%），
#     或 收盘在 MA60 下方且 60 日位置 ≤ 20 且近20日 ≤ -5%。
#   · 强势：收盘 > MA20 > MA60 且近20日 ≥ +3%。
#   · 其余 = 中线（含「反弹中但未成趋势」「高位滞涨」）。
# ──────────────────────────────────────────────────────────────────────────
def _ma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def state3(snaps):
    """大盘三态判定（snaps=指数日K，建议上证 sh000001）。

    返回 {"label": "跌透"/"中线"/"强势", "pos60": 0~100, "chg5", "chg20",
          "ma20", "ma60", "note": 一句话操作口径}
    """
    if not snaps or len(snaps) < 25:
        return {"label": "中线", "pos60": None, "chg5": 0.0, "chg20": 0.0,
                "ma20": None, "ma60": None, "note": "指数数据不足，按中线处理"}
    closes = [_f(s.get("close")) for s in snaps]
    c = closes[-1]
    if c <= 0:
        return {"label": "中线", "pos60": None, "chg5": 0.0, "chg20": 0.0,
                "ma20": None, "ma60": None, "note": "收盘价缺失，按中线处理"}

    def _chg(n):
        if len(closes) <= n or closes[-1 - n] <= 0:
            return 0.0
        return (c / closes[-1 - n] - 1) * 100

    chg5, chg20 = _chg(5), _chg(20)
    ma20, ma60 = _ma(closes, 20), _ma(closes, 60)
    win = closes[-60:] if len(closes) >= 60 else closes
    lo, hi = min(win), max(win)
    pos60 = ((c - lo) / (hi - lo) * 100) if hi > lo else 50.0

    if chg5 <= -4.0 or (ma60 is not None and c < ma60 and pos60 <= 20 and chg20 <= -5.0):
        label = "跌透"
        note = "跌透：左侧分批、只做T不追高；等放量承接再加大仓位"
    elif ma20 is not None and ma60 is not None and c > ma20 > ma60 and chg20 >= 3.0:
        label = "强势"
        note = "强势：可持股/加仓，但忌追高，回踩 MA20 再接"
    else:
        label = "中线"
        note = "中线：正常做，涨了减、跌了低吸，不重仓单边"
    return {"label": label, "pos60": round(pos60, 1), "chg5": round(chg5, 2),
            "chg20": round(chg20, 2),
            "ma20": round(ma20, 2) if ma20 else None,
            "ma60": round(ma60, 2) if ma60 else None,
            "note": note}


def trend3(snaps, fast=20, slow=60):
    """趋势三档（用于科创50 等**指数趋势**，比 state3 的绝对涨跌阈值稳）。

    state3 的「跌透」用「近 5 日 ≤ −4%」，对科创50 这种 ±3% 日常波动太敏感、
    会频繁误判；趋势层改用均线排列，与 `_phase_gate_bt` 回测口径一致：

      上 = close > MA20 > MA60（多头排列）
      下 = close < MA20 < MA60（空头排列）
      平 = 其余（纠缠）

    返回 {"label","chg20","pos60","ma20","ma60","note"}
    """
    if not snaps or len(snaps) < slow:
        return {"label": "平", "chg20": 0.0, "pos60": 50.0,
                "ma20": None, "ma60": None, "note": "指数数据不足，按平处理"}
    closes = [_f(s.get("close")) for s in snaps]
    c = closes[-1]
    if c <= 0:
        return {"label": "平", "chg20": 0.0, "pos60": 50.0,
                "ma20": None, "ma60": None, "note": "收盘缺失，按平处理"}
    m20 = sum(closes[-fast:]) / float(fast)
    m60 = sum(closes[-slow:]) / float(slow)
    chg20 = (c / closes[-21] - 1) * 100 if len(closes) > 21 and closes[-21] > 0 else 0.0
    win = closes[-60:] if len(closes) >= 60 else closes
    lo, hi = min(win), max(win)
    pos60 = ((c - lo) / (hi - lo) * 100) if hi > lo else 50.0
    if c > m20 > m60:
        label, note = "上", "趋势↑：可进攻，回踩不破 MA20 有效"
    elif c < m20 < m60:
        label, note = "下", "趋势↓：不新开仓（题材追高最容易在这里亏）"
    else:
        label, note = "平", "趋势纠缠：只做强势板块内的低吸，不追高"
    return {"label": label, "chg20": round(chg20, 2), "pos60": round(pos60, 1),
            "ma20": round(m20, 2), "ma60": round(m60, 2), "note": note}


def state3_line(snaps, prefix="🧭 大盘周期"):
    """一行话术（供推送正文/通知复用）。"""
    st = state3(snaps)
    return "%s: %s（5日%+.1f%% / 20日%+.1f%% / 60日位置%s）｜%s" % (
        prefix, st["label"], st["chg5"], st["chg20"],
        ("%.0f%%" % st["pos60"]) if st["pos60"] is not None else "—", st["note"])


def index_resonance(cache=None):
    """三指数(上证/深成/创业) 位置共振 —— proxy 参考文档《股票筛选和买卖思路》的「三底/三顶共振」。

    返回 {"resonance": "三顶共振"/"三底共振"/"非共振"/"UNKNOWN",
          "labels": [...], "pos": [...]}。
    - 三底共振 = 三指数 state3 标签全为「跌透」（低估共振，可建仓）；
    - 三顶共振 = 三指数全「强势」且 60 日位置均 >= 75（高估共振，只卖不买）；
    其余 = 非共振（控仓）。
    接入见 `_phase_core.gate_of`（三顶共振 → 个股闸门强制只卖不买）。
    """
    codes = ["sh000001", "sz399001", "sz399006"]
    if cache is None:
        try:
            from _kline_store import load_store
            cache = load_store()
        except Exception:  # noqa: BLE001
            return {"resonance": "UNKNOWN", "labels": [], "pos": []}
    labels, pos = [], []
    for c in codes:
        ent = {}
        try:
            ent = cache.get(c) or {}
        except Exception:  # noqa: BLE001
            ent = {}
        snaps = ent.get("snaps") if isinstance(ent, dict) else None
        if not snaps:
            continue
        st = state3(snaps)
        labels.append(st.get("label"))
        if st.get("pos60") is not None:
            pos.append(st["pos60"])
    if not labels:
        return {"resonance": "UNKNOWN", "labels": labels, "pos": pos}
    if all(l == "跌透" for l in labels):
        return {"resonance": "三底共振", "labels": labels, "pos": pos}
    if (all(l == "强势" for l in labels)
            and len(pos) == 3 and all(p >= 75 for p in pos)):
        return {"resonance": "三顶共振", "labels": labels, "pos": pos}
    return {"resonance": "非共振", "labels": labels, "pos": pos}
