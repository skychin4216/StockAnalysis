# -*- coding: utf-8 -*-
"""大涨前四特征（用户 2026-12-20 口径）—— 选股加分/可选硬门槛。

四特征（相对信号日 i 的最近窗口内出现即可，不要求同一天）：
  a. 涨停：近 lu_win(60) 日至少出现一次涨停（主板 9.6% / 双创 19.5% / 北交 29.5% / ST 4.8%）
  b. 连阳：近 yang_win(10) 日内出现 yang_n(2) 根连续阳线（close>open）
  c. 放量：近 vol_win(20) 日至少一天成交量 ≥ vol_mult(2.0) × 20 日均量
  d. 向上跳空缺口：近 gap_win(20) 日至少一天 low > 前一日 high（向上缺口）

实证（2026-12-20，same-window 2015-01~2026-12 step3）：
  · WBO+中线规则 122 笔：全量 胜73.0%/均+8.84%；四特征全中 16 笔 胜75.0%/均+12.21%
  · 中线三态 35 笔：全量 胜65.7%/均+6.87%；四特征全中仅 2 笔（硬门槛会饿死选股）
  · 全池事件研究（2015+，20日）：全中 n=6152 胜43.2%/均+0.60%，低于单特征 b/c/d
    （b 胜49.0%/均+1.36%；c 胜46.8%/均+1.45%；d 胜48.7%/均+1.59%）
  → 结论：**适合做加分/优先，不宜默认硬门槛**（硬门槛会大幅减少样本）。
  默认 mode=bonus（+5/特征，全中再 +10）；环境变量 RALLY4_MODE=on 可切硬门槛（仅全中保留），
  off 关闭。PC/APK 同阈值（APK `Rally4.kt` 镜像）。
"""
from __future__ import annotations

LU_WIN = 60
YANG_WIN = 10
YANG_N = 2
VOL_WIN = 20
VOL_MULT = 2.0
GAP_WIN = 20
BONUS_PER = 5.0
BONUS_ALL = 10.0


def limit_up_thr(code, name=""):
    """涨停阈值（%）：ST 4.8 / 双创 19.5 / 北交 29.5 / 主板 9.6。"""
    c = str(code or "").strip().lower()
    bare = c[2:] if c[:2] in ("sh", "sz", "bj") else c
    bare = bare[-6:]
    nm = str(name or "").upper().replace("*", "")
    if nm.startswith("ST") or "退" in str(name or ""):
        return 4.8
    if bare.startswith(("30", "68")):
        return 19.5
    if bare.startswith(("8", "4")):
        return 29.5
    return 9.6


def _f(x, k):
    try:
        return float(x.get(k) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def evaluate(snaps, i=None, code="", name="", lu_win=LU_WIN, yang_win=YANG_WIN,
             yang_n=YANG_N, vol_win=VOL_WIN, vol_mult=VOL_MULT, gap_win=GAP_WIN):
    """评估信号日 i（默认最后一根）的四特征，返回 dict。"""
    if not snaps:
        return {"a": False, "b": False, "c": False, "d": False, "passed": False, "score": 0.0}
    n = len(snaps)
    if i is None:
        i = n - 1
    if i < 25 or i >= n:
        return {"a": False, "b": False, "c": False, "d": False, "passed": False, "score": 0.0}
    # a. 近 lu_win 日出现涨停
    thr = limit_up_thr(code, name)
    a = False
    for j in range(max(1, i - lu_win + 1), i + 1):
        pc = _f(snaps[j - 1], "close")
        c = _f(snaps[j], "close")
        if pc > 0 and (c / pc - 1.0) * 100.0 >= thr:
            a = True
            break
    # b. 近 yang_win 日内出现 yang_n 根连续阳线（close>open）
    b = False
    for end in range(max(1, i - yang_win + 1), i + 1):
        ok = True
        for j in range(end - yang_n + 1, end + 1):
            c = _f(snaps[j], "close")
            o = _f(snaps[j], "open") or c
            if not (c > o):
                ok = False
                break
        if ok:
            b = True
            break
    # c. 近 vol_win 日至少一天成交量 ≥ vol_mult × 20 日均量
    vols = [_f(x, "volume") for x in snaps[max(0, i - 20):i + 1]]
    avg = (sum(vols) / len(vols)) if vols else 0.0
    c = False
    if avg > 0:
        for j in range(max(0, i - vol_win + 1), i + 1):
            if _f(snaps[j], "volume") >= vol_mult * avg:
                c = True
                break
    # d. 近 gap_win 日出现向上跳空缺口（low > 前高）
    d = False
    for j in range(max(1, i - gap_win + 1), i + 1):
        lo = _f(snaps[j], "low")
        ph = _f(snaps[j - 1], "high")
        if lo > 0 and ph > 0 and lo > ph * 1.001:
            d = True
            break
    cnt = int(a) + int(b) + int(c) + int(d)
    passed = cnt == 4
    score = cnt * BONUS_PER + (BONUS_ALL if passed else 0.0)
    return {"a": bool(a), "b": bool(b), "c": bool(c), "d": bool(d),
            "passed": passed, "count": cnt, "score": score}


def mode():
    import os
    return str(os.environ.get("RALLY4_MODE", "bonus")).strip().lower()


def gate_items(items, snaps_map, mode_=None):
    """对候选 items（需有 code/score/extra/reason）加四特征分；on 模式仅保留全中。"""
    m = (mode_ or mode())
    if m == "off" or not items:
        return items
    out = []
    for it in items:
        code = it.get("code") or ""
        snaps = snaps_map.get(code) or snaps_map.get(str(code)[-6:]) or []
        f = evaluate(snaps, code=code, name=it.get("name") or "")
        ex = it.setdefault("extra", {})
        ex["rally4"] = {k: f[k] for k in ("a", "b", "c", "d", "passed", "count")}
        if f["count"]:
            it["score"] = float(it.get("score") or 0) + f["score"]
            tag = "".join(k for k in "abcd" if f[k])
            it["reason"] = ("%s ｜大涨前4特征(%s%s)" % (
                it.get("reason") or "", tag, "·全中" if f["passed"] else "")).strip()
        if m == "on" and not f["passed"]:
            continue
        out.append(it)
    return out
