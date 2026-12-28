# -*- coding: utf-8 -*-
"""做T「个股量能相对大盘」特征（2026-12-28 §277）。

来源：11.27 中阳线双形态筛选（tmp/screen_1127.py）中验证有效的两个量能特征：
  · rel_vol = 个股近5日中位量相对前20日的变化% − 上证同口径变化%
    （条件1 用 ≥+10% 判定「量能强于大盘」，条件2 用 <+10% 判定「量能未明显放大」）；
  · spike   = 近5日最大量 / 前20日中位量（≥1.3x 表示「11月底有过大幅放量」）。

落地纪律：
  · 仅作**软信号/展示/振幅倾斜**，不做硬买卖闸（沿用 §272「放量硬闸伤收益」结论）；
  · 按票分片 load_store_for([code, bench], bars=45)，绝不静默回退 400MB 全量库。
"""
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

BENCH = "sh000001"
REL_LEAD = 10.0     # 条件1：量能相对大盘≥+10%
SPIKE_MIN = 1.30    # 11 月底大幅放量门槛


def _med(xs):
    xs = sorted(x for x in xs if x and x > 0)
    if not xs:
        return 0.0
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def _full(code):
    c = str(code or "").strip().lower()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "569" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def _vol_change(snaps):
    """返回 (近5日中位量较前20日变化%, 近5日最大量/前20日中位量)。"""
    if len(snaps) < 26:
        return None
    v20 = _med([float(x.get("volume") or 0) for x in snaps[-25:-5]])
    if v20 <= 0:
        return None
    v5 = _med([float(x.get("volume") or 0) for x in snaps[-5:]])
    spike = max(float(x.get("volume") or 0) for x in snaps[-5:]) / v20
    return ((v5 / v20 - 1) * 100, spike)


def relative_volume(code, bench=BENCH):
    """返回 {vol_exp, bench_vol_exp, rel_vol, spike, vol_signal, label}；数据不足返回 None。"""
    c, b = _full(code), _full(bench or BENCH)
    codes = [c] if c == b else [c, b]
    try:
        from kline import kline_store as KS
        st = KS.load_store_for(codes, bars=45) or {}
    except Exception:  # noqa: BLE001
        return None
    a = _vol_change((st.get(c) or {}).get("snaps") or [])
    d = _vol_change((st.get(b) or {}).get("snaps") or [])
    if a is None or d is None:
        return None
    vol_exp, spike = a
    b_exp, _ = d
    rel = vol_exp - b_exp
    if rel >= REL_LEAD and vol_exp >= 0 and spike >= SPIKE_MIN:
        signal, label = "VOL_LEAD", "强量(相对大盘)"
    elif rel < REL_LEAD and vol_exp <= 0 and spike >= SPIKE_MIN:
        signal, label = "VOL_WAIT", "浅调缩量·待放量"
    elif rel >= REL_LEAD:
        signal, label = "VOL_REL_STRONG", "相对强量"
    else:
        signal, label = "VOL_NEUTRAL", "量能常态/偏弱"
    return {"code": c[-6:], "bench": b, "vol_exp": round(vol_exp, 1),
            "bench_vol_exp": round(b_exp, 1), "rel_vol": round(rel, 1),
            "spike": round(spike, 2), "vol_signal": signal, "label": label,
            "thresholds": {"rel_lead": REL_LEAD, "spike_min": SPIKE_MIN}}


def line(code="588170"):
    r = relative_volume(code)
    if not r:
        return "[相对量能] %s 数据不足" % str(code)[-6:]
    return ("[相对量能] %s %s｜个股%+.1f%% 大盘%+.1f%% → 相对%+.1f%%｜5日最大/20日中位 %.2fx"
            % (r["code"], r["label"], r["vol_exp"], r["bench_vol_exp"], r["rel_vol"], r["spike"]))


if __name__ == "__main__":
    for _c in (sys.argv[1:] or ["588170"]):
        print(line(_c))
