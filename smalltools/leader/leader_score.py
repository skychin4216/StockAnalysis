# -*- coding: utf-8 -*-
"""通用龙头识别 v2.4 的日线代理实现（PC 单一事实源，APK 同式镜像）。

参考：E:\\Android\\refer_docs\\龙头识别算法_v2.4_完整版.md

⚠ 口径边界：v2.4 原版依赖封单额/龙虎榜/30 分钟转移熵/tick 成交率，
本机 kline_store 没有这些字段。本模块只用截至 asof 的日线做**可复现代理**：
  T  = 均线多头 + 10 日涨幅分位 + 20 日区间位置
  LK = 近 5 日涨停密度 + 低量比代理 + 一字板比例
  FE = 近 5 日涨幅 / 近 5 日累计成交额（%/亿元）
  L  = 带动性代理（涨停日同题材涨停数 + 分歧日抗跌）
  H  = 外部传入的题材健康度（缺省 0.5）
  M  = 相对指数 10/30 日偏离的异动余量
不输出仓位建议，只输出标签/分值/理由；买点仍由现有共振/D 型/六维链决定。

用法：
  from leader.leader_score import evaluate
  tag = evaluate(snaps, peers=[...], index_snaps=[...])["tag"]
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

import math

_LIMIT_MAIN = 9.5
_LIMIT_GEM = 19.5
_TAG_EMOTION = "情绪龙"
_TAG_CYCLE = "周期龙"
_TAG_HOT = "游资龙"
_TAG_MID = "中军"
_TAG_REBOUND = "反包龙"


def _f(x, default=0.0):
    try:
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _clip01(x):
    return max(0.0, min(1.0, x))


def _closes(snaps):
    return [_f(s.get("close")) for s in snaps if _f(s.get("close")) > 0]


def _limit_thr(code=""):
    c = str(code)
    return _LIMIT_GEM if c.startswith(("sz300", "sz301", "sh688", "sh689")) else _LIMIT_MAIN


def _is_limit(bar, prev, code=""):
    if prev <= 0:
        return False
    return (_f(bar.get("close")) / prev - 1.0) * 100.0 >= _limit_thr(code)


def _one_word(bar, prev):
    if prev <= 0:
        return False
    o, h, l, c = (_f(bar.get(k), _f(bar.get("close"))) for k in ("open", "high", "low", "close"))
    return o > 0 and abs(o - h) < 1e-6 and abs(h - l) < 1e-6 and abs(l - c) < 1e-6 and c > prev


def _amount(bar):
    a = _f(bar.get("amount"))
    if a > 0:
        return a
    return _f(bar.get("volume")) * _f(bar.get("close"))


def trend_score(snaps):
    """T：均线多头(0.4) + 10 日涨幅分位自评(0.3) + 20 日区间位置(0.3)。"""
    c = _closes(snaps)
    if len(c) < 21:
        return 0.0
    ma5, ma10, ma20 = sum(c[-5:]) / 5.0, sum(c[-10:]) / 10.0, sum(c[-20:]) / 20.0
    ma5_prev = sum(c[-10:-5]) / 5.0
    bull = 1.0 if ma5 > ma10 > ma20 and ma5 > ma5_prev else 0.0
    r10 = (c[-1] / c[-11] - 1.0) if c[-11] > 0 else 0.0
    r10s = 0.0
    for i in range(10, len(c)):
        if c[i - 10] > 0 and (c[i] / c[i - 10] - 1.0) <= r10:
            r10s += 1.0
    pct = r10s / max(1, len(c) - 10)
    win = c[-20:]
    hi, lo = max(win), min(win)
    pos = (c[-1] - lo) / (hi - lo) if hi > lo else 0.5
    return _clip01(0.4 * bull + 0.3 * pct + 0.3 * pos)


def lock_score(snaps, code=""):
    """LK 代理：涨停密度 + 低量比 + 一字板比例。"""
    if len(snaps) < 21:
        return 0.0
    win = snaps[-20:]
    lu = one = 0
    for i in range(1, len(win)):
        prev = _f(win[i - 1].get("close"))
        if _is_limit(win[i], prev, code):
            lu += 1
            one += 1 if _one_word(win[i], prev) else 0
    v = [_f(s.get("volume")) for s in snaps[-21:]]
    v5 = sum(v[-5:]) / 5.0
    v20 = sum(v[:-1]) / 20.0 if len(v) >= 21 else v5
    vr = v5 / v20 if v20 > 0 else 1.0
    low_turn = _clip01(1.0 - vr / 2.0)
    lu_ratio = _clip01(lu / 3.0)
    one_ratio = one / lu if lu else 0.0
    return _clip01(0.5 * lu_ratio + 0.3 * low_turn + 0.2 * one_ratio)


def efficiency_score(snaps):
    """FE 代理：近 5 日涨幅 / 近 5 日累计成交额（亿元），0~1 归一。"""
    c = _closes(snaps)
    if len(c) < 6:
        return 0.0
    ret5 = (c[-1] / c[-6] - 1.0) * 100.0
    amt = sum(_amount(s) for s in snaps[-5:]) / 1e8
    fe = ret5 / amt if amt > 0 else 0.0
    return _clip01(fe / 3.0)  # v2.4 锚点：常山约 3.0 %/亿


def lead_score(snaps, peers=None, code=""):
    """L 代理：涨停日带动性 + 分歧日抗跌。"""
    if len(snaps) < 6:
        return 0.0
    peer_lists = [p for p in (peers or []) if p]
    agg = 0.0
    n = 0
    for i in range(len(snaps) - 5, len(snaps)):
        prev = _f(snaps[i - 1].get("close"))
        if not _is_limit(snaps[i], prev, code):
            continue
        follow = 0
        for pl in peer_lists:
            if len(pl) <= i:
                continue
            pp = _f(pl[i - 1].get("close"))
            if _is_limit(pl[i], pp, code):
                follow += 1
        agg += _clip01(follow / 3.0)
        n += 1
    lead_days = agg / n if n else 0.0

    down_peer = 0.0
    if peer_lists:
        pr = 0.0
        cnt = 0
        for pl in peer_lists:
            if len(pl) < 2:
                continue
            r = (_f(pl[-1].get("close")) / _f(pl[-2].get("close")) - 1.0) if _f(pl[-2].get("close")) > 0 else 0.0
            if r < 0:
                pr += r
                cnt += 1
        if cnt:
            down_peer = pr / cnt
    own = (_f(snaps[-1].get("close")) / _f(snaps[-2].get("close")) - 1.0) if len(snaps) >= 2 and _f(snaps[-2].get("close")) > 0 else 0.0
    resist = _clip01((own - down_peer) / 0.05 + 0.5) if down_peer < 0 else 0.5
    return _clip01(0.6 * lead_days + 0.4 * resist)


def deviation_margin(snaps, index_snaps=None):
    """M：相对指数 10/30 日偏离余量，缺省 1（无指数数据时不过度惩罚）。"""
    if not index_snaps or len(snaps) < 31 or len(index_snaps) < 31:
        return 1.0
    c = _closes(snaps)
    ic = _closes(index_snaps)
    if len(c) < 31 or len(ic) < 31:
        return 1.0
    r10 = (c[-1] / c[-11] - ic[-1] / ic[-11]) * 100.0
    r30 = (c[-1] / c[-31] - ic[-1] / ic[-31]) * 100.0
    return max(0.0, min(1.0 - r10 / 100.0, 1.0 - r30 / 200.0))


def evaluate(snaps, peers=None, index_snaps=None, code="", name="", health=0.5):
    """返回 v2.4 日线代理评分与紧凑标签，供 PC 推送/APK 合并列显示。"""
    snaps = list(snaps or [])
    t = trend_score(snaps)
    lk = lock_score(snaps, code)
    fe = efficiency_score(snaps)
    lead = lead_score(snaps, peers, code)
    h = _clip01(health)
    m = deviation_margin(snaps, index_snaps)

    ls = 100.0 * (0.20 * t + 0.25 * lk + 0.20 * fe + 0.20 * lead + 0.15 * h)
    ls -= 30.0 * _clip01((0.5 - m) / 0.5)
    ls -= 15.0 * _clip01(0.5 - fe)
    ls = round(max(0.0, min(100.0, ls)), 1)
    # 2026-12-21：近10个月「3次以上封板、回调一次次日再封板」首次涨停前5~10日特征打分
    # （limit_streak3_pattern：ret5/ret10/ma_bull/big_yang5/lu_prev60 等，权重落盘
    #  data/leader/limit_streak3_weights.json；PC/APK 同口径）
    try:
        from leader import limit_streak3_pattern as _LSP
        _s3, _s3_why, _s3_feat = _LSP.score_now(snaps, code=code, name=name)
    except Exception:
        _s3, _s3_why, _s3_feat = 0.0, [], None

    c = _closes(snaps)
    r5 = (c[-1] / c[-6] - 1.0) * 100.0 if len(c) >= 6 and c[-6] > 0 else 0.0
    v = [_f(s.get("volume")) for s in snaps[-21:]]
    v5 = sum(v[-5:]) / 5.0
    v20 = sum(v[:-1]) / 20.0 if len(v) >= 21 else v5
    vr = v5 / v20 if v20 > 0 else 1.0
    lu5 = sum(1 for i in range(len(snaps) - 5, len(snaps)) if i > 0 and _is_limit(snaps[i], _f(snaps[i - 1].get("close")), code))

    if ls < 55 or m < 0.15:
        tag, role = "", ""
    elif lk >= 0.6 and fe >= 0.5 and lead >= 0.4:
        tag, role = _TAG_EMOTION, "emotion"
    elif h >= 0.65 and t >= 0.65:
        tag, role = _TAG_CYCLE, "cycle"
    elif r5 >= 5 and vr >= 1.5 and lu5 == 0:
        tag, role = _TAG_HOT, "hot_money"
    elif fe < 0.2 and v5 >= 2 * v20:
        tag, role = _TAG_MID, "middle_army"
    elif r5 > 0 and vr < 0.8 and len(c) >= 8 and any(c[i] < c[i - 1] for i in range(len(c) - 5, len(c) - 1)):
        tag, role = _TAG_REBOUND, "rebound"
    else:
        tag, role = "", ""

    # 预封板特征强：给原有龙头标签补一个“预封板”加分/标签（不改变原有强标签优先级）
    if _s3 >= 75 and not tag:
        tag, role = "预封板龙", "prelimit"
    elif _s3 >= 75 and tag in (_TAG_REBOUND, _TAG_HOT):
        tag, role = "预封板龙", "prelimit"

    reasons = []
    if _s3 >= 70:
        reasons.append("预封板%.0f" % _s3)
    if t >= 0.65:
        reasons.append("趋势强")
    if lk >= 0.6:
        reasons.append("锁筹高")
    if fe >= 0.5:
        reasons.append("资金效率高")
    if lead >= 0.4:
        reasons.append("带动性强")
    if m < 0.3:
        reasons.append("异动余量低")
    return {
        "code": code, "name": name, "ls": ls,
        "S3": _s3, "prelimit_why": _s3_why,
        "tag": tag, "role": role,
        "T": round(t, 3), "LK": round(lk, 3), "FE": round(fe, 3),
        "L": round(lead, 3), "H": round(h, 3), "M": round(m, 3),
        "reason": "/".join(reasons),
    }


if __name__ == "__main__":
    import json
    import os
    import sys

    sys.path.insert(0, ROOT)
    from kline import kline_store as KS 
    store = KS.load_store()
    code = sys.argv[1] if len(sys.argv) > 1 else "sh600410"
    snaps = (store.get(code) or {}).get("snaps") or []
    print(json.dumps(evaluate(snaps, code=code), ensure_ascii=False, indent=2))
