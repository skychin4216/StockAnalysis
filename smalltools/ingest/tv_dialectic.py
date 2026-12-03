import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
# -*- coding: utf-8 -*-
"""趋势量价辩证交易体系 · Python 灵魂（来源 E:\\Android\\思路\\趋势量价辩证交易体系.md V2.0）。

供 DAG 节点 tv_dialectic / 回测(_bt_2020 过滤) / 三端镜像共用。纯函数、无未来函数。
四形态：加速赶顶 / 加速赶底(分位置) / 缩量滞涨 / 缩量止跌；
核心口诀：高位阴后阳无量则卖、低位阳后阴绝不急买；底部反转三重确认。
"""
import math


def _ma(xs, n):
    return sum(xs[-n:]) / min(n, len(xs)) if xs else 0.0


def judge_trend(closes):
    """MA5/20/60 排列 → 上升/下跌/震荡趋势。"""
    if len(closes) < 60:
        return "震荡趋势"
    ma5, ma20, ma60 = _ma(closes, 5), _ma(closes, 20), _ma(closes, 60)
    if ma5 > ma20 > ma60:
        return "上升趋势"
    if ma5 < ma20 < ma60:
        return "下跌趋势"
    return "震荡趋势"


def judge_position(snaps, n=60, chg_thr=30.0, dd_thr=25.0):
    """N 日价格分位 + 涨幅/回撤 → 阶段高/低/中位。"""
    sub = snaps[-n:]
    closes = [b["close"] for b in sub]
    highs = [b.get("high") or b["close"] for b in sub]
    lows = [b.get("low") or b["close"] for b in sub]
    if not closes:
        return "阶段中位"
    cur = closes[-1]
    hi, lo = max(highs), min(lows)
    chg = (cur / min(closes) - 1) * 100 if min(closes) > 0 else 0
    dd = (1 - cur / hi) * 100 if hi > 0 else 0
    pos = (cur - lo) / (hi - lo) if hi > lo else 0.5
    if pos > 0.8 and chg > chg_thr:
        return "阶段高位"
    if pos < 0.2 and dd > dd_thr:
        return "阶段低位"
    return "阶段中位"


def judge_accel(closes, win=5):
    """K 线斜率突然变陡（近期斜率 > 前期斜率×2）。"""
    if len(closes) < win * 2 + 1:
        return False
    recent = (closes[-1] - closes[-1 - win]) / win
    prev = (closes[-1 - win] - closes[-1 - 2 * win]) / win
    return abs(recent) > abs(prev) * 2


def judge_volume(snaps, win=20):
    """当日量 vs 20 日均量 → 异常爆量/缩量/正常。"""
    vols = [b.get("volume") or 0 for b in snaps[-win:]]
    if not vols:
        return "正常量能"
    today = vols[-1]
    avg = sum(vols) / len(vols)
    if today > avg * 2:
        return "异常爆量"
    if today < avg * 0.7:
        return "缩量"
    return "正常量能"


def _down_len(closes):
    n = 0
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] < closes[i - 1]:
            n += 1
        else:
            break
    return n


def dialectic_signal(snaps):
    """核心：先定趋势位置→判情绪加速→量价验证→输出操作信号。

    返回 dict: trend/position/accel/volume/signal/position_pct/reason。
    signal ∈ {见顶减仓,缩量滞涨减仓,高位阴后阳卖,破位禁买,赶底观察,缩量止跌观察,阳后阴等待,观望,持有观察}
    """
    if not snaps or len(snaps) < 62:
        return {"error": "数据不足"}
    closes = [b["close"] for b in snaps]
    opens = [b.get("open") or b["close"] for b in snaps]
    trend = judge_trend(closes)
    pos = judge_position(snaps)
    accel = judge_accel(closes)
    vol = judge_volume(snaps)
    up_today = closes[-1] > opens[-1]
    dn_today = closes[-1] < opens[-1]
    up_yest = closes[-2] > opens[-2]
    dn_yest = closes[-2] < opens[-2]

    sig, pct, reason = "观望", 0.0, "趋势不明，等方向"
    if trend == "上升趋势" and pos == "阶段高位":
        if accel and up_today and vol == "异常爆量":
            sig, pct, reason = "见顶减仓", 0.0, "加速赶顶·动能衰竭，逢高减仓禁追"
        elif up_today and vol == "缩量" and closes[-1] >= max(closes[-20:]):
            sig, pct, reason = "缩量滞涨减仓", 0.0, "量价背离·多头衰减，停止加仓进减仓观察"
        elif dn_yest and up_today and vol == "缩量":
            sig, pct, reason = "高位阴后阳卖", 0.0, "无量弱反弹诱多，反弹离场"
        else:
            sig, pct, reason = "持有观察", 10.0, "高位无衰竭信号"
    elif trend == "下跌趋势" and pos == "阶段低位":
        dl = _down_len(closes)
        if dl < 20 and accel and dn_today:
            sig, pct, reason = "破位禁买", 0.0, "下跌初期加速赶底=破位，禁止抄底"
        elif dl > 60 and accel and dn_today and vol == "异常爆量":
            sig, pct, reason = "赶底观察", 0.0, "末端加速赶底=投降盘，观察等企稳"
        elif (not accel) and vol == "缩量":
            sig, pct, reason = "缩量止跌观察", 0.0, "卖压自然衰减，观察等放量阳线确认"
        elif up_yest and dn_today:
            sig, pct, reason = "阳后阴等待", 0.0, "试盘失败，禁止开仓等三重确认"
        else:
            sig, pct, reason = "观望", 0.0, "低位信号不明确"
    elif trend == "上升趋势":
        sig, pct, reason = "持有观察", 8.0, "上升趋势·未到高位衰竭，持有观察"
    elif trend == "下跌趋势":
        sig, pct, reason = "观望", 0.0, "下跌趋势·未到低位出清，观望"
    return {"trend": trend, "position": pos, "accel": accel, "volume": vol,
            "signal": sig, "position_pct": pct, "reason": reason}


# DAG 打分用的 penalty/bonus（建仓视角：卖/禁买类重罚，观察类轻罚）
_SIG_ADJ = {
    "见顶减仓": -14, "缩量滞涨减仓": -12, "高位阴后阳卖": -15, "破位禁买": -15,
    "赶底观察": -6, "缩量止跌观察": -3, "阳后阴等待": -6, "观望": 0, "持有观察": 2,
}


def score_adjust(sig):
    return _SIG_ADJ.get(sig, 0)


if __name__ == "__main__":
    import json
    import os
    import sys
    HERE = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, HERE)
    from kline.kline_store import load_store
    store = load_store()
    codes = sys.argv[1:] or ["sh000001", "sz399006", "sh000688"]
    for code in codes:
        ent = store.get(code) or {}
        snaps = ent.get("snaps") or []
        r = dialectic_signal(snaps)
        print(code, ent.get("name", ""), "->", json.dumps(r, ensure_ascii=False))
