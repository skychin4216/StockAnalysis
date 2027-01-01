# -*- coding: utf-8 -*-
"""选股指标硬闸与优先排序（2026-12-31 用户口径，纯计算无 IO/无未来函数）。

用户口径：
  1. KDJ 不只看 J，必须显示 K 与 D 的上下穿；**禁止选入 K 从上向下穿 D 的股票**；
  2. **禁止选入 MACD 刚刚变绿的股票**（红柱转绿柱 / DIF 刚下穿 DEA）；
  3. 优先考虑 **OBV 在 MAOBV 上方 且 BOLL(close) 在中轨(MA20)上方**；
     最好是从下向上刚穿过均线（上穿 ≤ RECENT_CROSS_BARS 根内额外加分）。

用法：
  from signals.indicator_gate import evaluate, priority_order
  g = evaluate(snaps)      # {hard_veto, veto_reasons, priority, macd, kdj, obv_bb, ...}
"""
from __future__ import annotations

KDJ_DEAD_LOOKBACK = 3       # K 下穿 D 的容忍天数（近 3 根内死叉即否决）
MACD_GREEN_LOOKBACK = 2     # MACD 刚变绿容忍天数（红→绿 ≤2 根即否决）
RECENT_CROSS_BARS = 3       # 「刚从下向上穿过均线」窗口
OBV_MA_N = 30               # MAOBV
BB_N = 20                   # BOLL 中轨 = MA20
PRIORITY_HEADS = ("MACD", "KDJ", "OBV", "BOLL", "VOL")


def _ser(v, n):
    out = [None] * len(v)
    if len(v) < n:
        return out
    s = sum(v[:n]) / float(n)
    out[n - 1] = s
    for i in range(n, len(v)):
        s += (v[i] - v[i - n]) / float(n)
        out[i] = s
    return out


def _ema(v, n):
    out = [None] * len(v)
    if not v:
        return out
    k = 2.0 / (n + 1)
    e = v[0]
    out[0] = e
    for i in range(1, len(v)):
        e = v[i] * k + e * (1 - k)
        out[i] = e
    return out


def _closes(snaps):
    return [float(s.get("close") or 0) for s in (snaps or [])]


def kdj_state(snaps, n=9, m1=3, m2=3, lookback=KDJ_DEAD_LOOKBACK):
    """标准 KDJ(9,3,3)：K/D/J 全序列 + 最近金叉/死叉状态。"""
    snaps = snaps or []
    if len(snaps) < n + 2:
        return {"ok": False, "label": "", "dead_cross": False, "dead_ago": None}
    K, D, J = [], [], []
    k = d = 50.0
    for i in range(len(snaps)):
        hh = max(float(snaps[j].get("high") or 0) for j in range(max(0, i - n + 1), i + 1))
        ll = min(float(snaps[j].get("low") or 1e12) for j in range(max(0, i - n + 1), i + 1))
        c = float(snaps[i].get("close") or 0)
        rsv = (c - ll) / (hh - ll) * 100.0 if hh > ll else 50.0
        k = (k * (m1 - 1) + rsv) / m1
        d = (d * (m2 - 1) + k) / m2
        K.append(k); D.append(d); J.append(3 * k - 2 * d)
    last = len(snaps) - 1
    cross = ""
    ago = None
    for back in range(0, min(lookback, last)):
        i = last - back
        if K[i - 1] <= D[i - 1] and K[i] > D[i]:
            cross, ago = "gold", back + 1
            break
        if K[i - 1] >= D[i - 1] and K[i] < D[i]:
            cross, ago = "dead", back + 1
            break
    k_above = K[last] > D[last]
    if cross == "gold":
        label = "K上D金叉%s日·J%.0f" % (ago, J[last])
    elif cross == "dead":
        label = "K下D死叉%s日·J%.0f" % (ago, J[last])
    else:
        label = "K%sD·J%.0f" % (">" if k_above else "<", J[last])
    return {"ok": True, "k": round(K[last], 1), "d": round(D[last], 1),
            "j": round(J[last], 1), "k_above_d": k_above,
            "cross": cross, "cross_ago": ago,
            "dead_cross": cross == "dead" and ago is not None and ago <= lookback,
            "label": label}


def macd_state(snaps, fast=12, slow=26, signal=9, lookback=MACD_GREEN_LOOKBACK):
    """MACD(12,26,9)：红柱/绿柱 + 刚变绿（红→绿或死叉 ≤lookback 根）判定。"""
    cl = _closes(snaps)
    if len(cl) < slow + signal + 2:
        return {"ok": False, "label": "", "just_green": False}
    dif = _ema(cl, fast)
    dea = _ema(dif, signal)
    hist = [2.0 * (dif[i] - dea[i]) for i in range(len(cl))]
    last = len(cl) - 1
    green_ago = None
    for back in range(0, min(lookback, last)):
        i = last - back
        if hist[i] < 0 and hist[i - 1] >= 0:
            green_ago = back + 1
            break
        if dif[i] < dea[i] and dif[i - 1] >= dea[i - 1] and green_ago is None:
            green_ago = back + 1
    h, prev = hist[last], hist[last - 1]
    if green_ago is not None:
        label = "刚变绿%d日" % green_ago
    elif h > 0:
        label = "红柱扩大" if h > prev else "红柱收窄"
    elif h < 0:
        label = "绿柱收窄" if h > prev else "绿柱扩大"
    else:
        label = "零轴"
    return {"ok": True, "dif": round(dif[last], 4), "dea": round(dea[last], 4),
            "hist": round(h, 4), "green_ago": green_ago,
            "just_green": green_ago is not None and green_ago <= lookback,
            "label": label}


def obv_bb_state(snaps, obv_n=OBV_MA_N, bb_n=BB_N, recent=RECENT_CROSS_BARS):
    """OBV/MAOBV(30) + BOLL中轨(MA20)：均线上方与从下向上穿过均线。"""
    snaps = snaps or []
    cl = _closes(snaps)
    if len(cl) < max(obv_n, bb_n) + recent + 1:
        return {"ok": False, "label": "", "both_above": False, "cross_up_count": 0}
    obv = [0.0] * len(snaps)
    for i in range(1, len(snaps)):
        c, pc = cl[i], cl[i - 1]
        v = float(snaps[i].get("volume") or 0)
        if c > pc:
            obv[i] = obv[i - 1] + v
        elif c < pc:
            obv[i] = obv[i - 1] - v
        else:
            obv[i] = obv[i - 1]
    maobv = _ser(obv, obv_n)
    bb_mid = _ser(cl, bb_n)
    last = len(snaps) - 1
    # 从下向上穿过均线（≤recent 根内）
    obv_cross_ago = next((b + 1 for b in range(recent)
                          if obv[last - b - 1] <= maobv[last - b - 1]
                          and obv[last - b] > maobv[last - b]), None)
    bb_cross_ago = next((b + 1 for b in range(recent)
                         if cl[last - b - 1] <= bb_mid[last - b - 1]
                         and cl[last - b] > bb_mid[last - b]), None)
    # 2026-12-31：OBV/BB 从上向下穿均线（卖点/走弱信号）
    obv_down_ago = next((b + 1 for b in range(recent)
                         if obv[last - b - 1] >= maobv[last - b - 1]
                         and obv[last - b] < maobv[last - b]), None)
    bb_down_ago = next((b + 1 for b in range(recent)
                        if cl[last - b - 1] >= bb_mid[last - b - 1]
                        and cl[last - b] < bb_mid[last - b]), None)
    obv_above = obv[last] > maobv[last]
    bb_above = cl[last] > bb_mid[last]
    cross_cnt = int(obv_cross_ago is not None) + int(bb_cross_ago is not None)
    parts = []
    if obv_down_ago:
        parts.append("OBV下穿均%d日" % obv_down_ago)
    elif obv_cross_ago:
        parts.append("OBV上穿均%d日" % obv_cross_ago)
    else:
        parts.append("OBV>均" if obv_above else "OBV<均")
    if bb_down_ago:
        parts.append("BB下穿中轨%d日" % bb_down_ago)
    elif bb_cross_ago:
        parts.append("BB上穿中轨%d日" % bb_cross_ago)
    else:
        parts.append("BB>中轨" if bb_above else "BB<中轨")
    return {"ok": True, "obv_above": obv_above, "bb_above": bb_above,
            "both_above": obv_above and bb_above,
            "obv_cross_up_ago": obv_cross_ago, "bb_cross_up_ago": bb_cross_ago,
            "obv_cross_down_ago": obv_down_ago, "bb_cross_down_ago": bb_down_ago,
            "obv_bb_cross_down": bool(obv_down_ago or bb_down_ago),
            "cross_up_count": cross_cnt, "label": "·".join(parts)}


def evaluate(snaps):
    """汇总：硬闸 + 优先级得分（供选股过滤/重排与推送标注共用）。"""
    kd = kdj_state(snaps)
    mc = macd_state(snaps)
    ob = obv_bb_state(snaps)
    veto = []
    if kd.get("dead_cross"):
        veto.append("KDJ K下穿D(%s)" % kd["label"])
    if mc.get("just_green"):
        veto.append("MACD刚变绿(%s)" % mc["label"])
    priority = (2 if ob.get("both_above") else 0) + int(ob.get("cross_up_count") or 0)
    if kd.get("cross") == "gold":
        priority += 1
    return {"ok": bool(kd.get("ok") and mc.get("ok") and ob.get("ok")),
            "hard_veto": bool(veto), "veto_reasons": veto, "priority": priority,
            "kdj": kd, "macd": mc, "obv_bb": ob,
            "kdj_label": kd.get("label") or "",
            "macd_label": mc.get("label") or "",
            "obv_bb_label": ob.get("label") or ""}


def priority_order(head, cells, heads=PRIORITY_HEADS):
    """把推送文本中的核心信号列提前（MACD/KDJ/OBV/BOLL/VOL），其它保持原序。"""
    pairs = list(zip(head, cells))
    front, rest = [], []
    for h, c in pairs:
        key = str(h or "").split("(")[0].strip()
        if key in heads and str(c or "").strip() and str(c) not in ("—", "-", "nan"):
            front.append((heads.index(key), h, c))
        else:
            rest.append((h, c))
    front.sort(key=lambda x: x[0])
    return [(h, c) for _, h, c in front] + rest


if __name__ == "__main__":
    import json
    import sys
    sys.path.insert(0, "smalltools")
    from kline import kline_store as KS
    code = sys.argv[1] if len(sys.argv) > 1 else "sh600536"
    st = KS.load_store_for([code], bars=150) or {}
    snaps = next(iter(st.values())).get("snaps") or []
    print(json.dumps(evaluate(snaps), ensure_ascii=False, indent=1))
