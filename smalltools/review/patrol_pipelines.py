# -*- coding: utf-8 -*-
"""巡诊五列信号标签（2026-12-30 统一口径）：按**当前最新快照**独立跑对应 pipeline。

六维 / 共振 / 强势 / MACD / D型 各走各的单一事实源：
  · 六维  wave.wave_point6.buy_point(snaps, i, ind=compute_all(snaps))
  · 共振  resonance.resonance_signals._resonance(snaps) 当前日买/卖共振数
  · 强势  screen.trend_gate.evaluate(snaps) 中「MA20多头」（与 resonance_ambush.py 同口径）
  · MACD  signals.macd_turn.macd_turn(closes, lookback=5) 近5日绿翻红
  · D型   tools.turning_d.turning_d_signal(snaps, i)

用户口径：按当前最新快照算（与 APK 当下埋伏页一致），不按历史信号日回溯。
结果按 (裸码, 最新日线日期) 缓存，四页巡诊共享一次计算。
"""
from __future__ import annotations

import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

TAG_HEAD = ["六维", "共振", "强势", "MACD", "D型"]
_NA = ["—"] * len(TAG_HEAD)
_CACHE = {}


def _full(c6):
    c6 = str(c6 or "")[-6:]
    if len(c6) != 6:
        return ""
    return ("sh" if c6[0] in "569" else "bj" if c6[0] in "48" else "sz") + c6


def _eval_one(snaps):
    """对单票最新一根日线独立跑五条 pipeline。"""
    if not snaps or len(snaps) < 35:
        return _NA  # 日线不足，pipeline 无法计算（非未来数据，确实无解）
    i = len(snaps) - 1
    out = []
    # 六维（命中/未命中都填，不留空）
    try:
        from wave import wave_point6 as P6
        ok = bool(P6.buy_point(snaps, i, ind=P6.compute_all(snaps)).get("ok"))
        out.append("六维✓" if ok else "六维✗")
    except Exception:  # noqa: BLE001
        out.append("—")
    # 共振（与 resonance_ambush / APK 同口径：近80根逐指标买/卖信号数）
    try:
        from collections import defaultdict
        from resonance import resonance_signals as RS
        win = snaps[-80:]
        sig = RS._signal_points(win)
        buy, sell = defaultdict(set), defaultdict(set)
        for name, (bs, ss2) in sig.items():
            for k in bs:
                buy[k].add(name)
            for k in ss2:
                sell[k].add(name)
        j = len(win) - 1
        bn, sn = len(buy[j]), len(sell[j])
        out.append("%d买/%d卖" % (bn, sn))
    except Exception:  # noqa: BLE001
        out.append("—")
    # 强势（MA20多头 / 非多头）
    try:
        from screen import trend_gate as TG
        _ok, label, _, _ = TG.evaluate(snaps)
        out.append("多头" if "MA20多头" in str(label or "") else "非多头")
    except Exception:  # noqa: BLE001
        out.append("—")
    # MACD 翻红 / 红柱 / 绿柱
    try:
        from signals import macd_turn as MT
        closes = [float(b.get("close") or 0) for b in snaps]
        hit, _days, hist = MT.macd_turn(closes, lookback=5)
        out.append("翻红" if hit else ("红柱" if hist > 0 else "绿柱"))
    except Exception:  # noqa: BLE001
        out.append("—")
    # D型转折（是 / 非D）
    try:
        from tools import turning_d as TD
        ok = bool(TD.turning_d_signal(snaps, i)[0])
        out.append("D型✓" if ok else "非D")
    except Exception:  # noqa: BLE001
        out.append("—")
    return out


def snapshot_tags(codes):
    """批量计算 {6位码: [六维, 共振, 强势, MACD, D型]}；按最新日线日期缓存。"""
    want = []
    seen = set()
    for raw in (codes or []):
        c6 = str(raw or "")[-6:]
        if len(c6) == 6 and c6 not in seen:
            seen.add(c6)
            want.append(c6)
    if not want:
        return {}
    try:
        from kline import kline_store as KS
        store = KS.load_store_for([_full(c6) for c6 in want], bars=120) or {}
    except Exception:  # noqa: BLE001
        return {c6: _NA for c6 in want}
    out = {}
    for c6 in want:
        full = _full(c6)
        snaps = (store.get(full) or {}).get("snaps") or []
        last = str(snaps[-1].get("date") or "")[:10] if snaps else ""
        key = (c6, last)
        if key not in _CACHE:
            _CACHE[key] = _eval_one(snaps) if snaps else _NA
            # 防止长期运行缓存膨胀
            if len(_CACHE) > 4000:
                _CACHE.clear()
        out[c6] = _CACHE[key]
    return out


def tags_for(c6, tags_map=None):
    m = tags_map if tags_map is not None else snapshot_tags([c6])
    return list(m.get(str(c6 or "")[-6:]) or _NA)


if __name__ == "__main__":
    import time
    t0 = time.perf_counter()
    r = snapshot_tags(["588170", "301332", "601158", "002048"])
    print("ms", round((time.perf_counter() - t0) * 1000, 1), r)
