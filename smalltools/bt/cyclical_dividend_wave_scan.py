# -*- coding: utf-8 -*-
"""20 只高股息周期性股票筛选（优先 wave 买点 + 主力做T 条件，2027-01-01）。

池子：`data/picks/dividend_watch.json::rows_all`（77 只高股息），
取周期性行业（煤炭/石油/有色/化工资源/电力/水务燃气/建材/钢铁/航运/港口/机械/建筑），
排除银行/保险/券商/白酒/消费等纯金融消费；
逐票用 `wave.wave_point6.buy_point` + `signals.indicator_gate.evaluate` +
20日振幅/量比/pos60 评估「wave 特征 + 主力做T」适配度，取 Top20。
输出 `data/picks/cyclical_dividend_wave_top20.json` 与
`data/stats_archive/cyclical_dividend_wave_scan.json`。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as KS  # noqa: E402
from signals import indicator_gate as IG  # noqa: E402
from wave import wave_point6 as WP  # noqa: E402

WATCH = os.path.join(ROOT, "data", "picks", "dividend_watch.json")
DILUTION_FILES = (os.path.join(ROOT, "data", "dilution_history.json"),
                  os.path.join(ROOT, "smalltools", "data", "dilution_history.json"))
OUT = os.path.join(ROOT, "data", "picks", "cyclical_dividend_wave_top20.json")
OUT_STATS = os.path.join(ROOT, "data", "stats_archive", "cyclical_dividend_wave_scan.json")


def _dilution_map():
    """东财 RPT_SEO_DETAIL 定向增发历史（2019 起 ≥2 次），两份副本取并集。"""
    out = {}
    for p in DILUTION_FILES:
        d = _load(p, {}) or {}
        for s in (d.get("stocks") or []):
            c6 = str(s.get("code") or "")
            if c6 and (c6 not in out or int(s.get("count") or 0) > int(out[c6].get("count") or 0)):
                out[c6] = s
    return out

CYCLICAL = {"煤炭", "石油", "有色", "化工资源", "电力", "水务燃气",
            "建材", "钢铁", "航运", "港口", "机械", "建筑", "铁路"}


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _score(r, snaps):
    cl = [float(s.get("close") or 0) for s in snaps]
    hi = [float(s.get("high") or c) for s, c in zip(snaps, cl)]
    lo = [float(s.get("low") or c) for s, c in zip(snaps, cl)]
    vol = [float(s.get("volume") or 0) for s in snaps]
    w20 = cl[-20:]
    amps = [abs(hi[i] - lo[i]) / cl[i - 1] * 100
            for i in range(len(cl) - 20, len(cl)) if cl[i - 1] > 0 and cl[i] > 0]
    amp20 = round(sum(amps) / len(amps), 2) if amps else 0.0
    # 近3日均量 / 前10日均量（避开末日半日/假期量能失真）
    base_v = sum(vol[-13:-3]) / 10.0 if len(vol) > 13 else 0.0
    vr = round((sum(vol[-3:]) / 3.0) / base_v, 2) if base_v > 0 else 1.0
    # kline_shards 的 volume 单位为「手」(100股) → 成交额(亿元) = price × vol × 100 / 1e8
    amt_yi = round(sum(cl[i] * vol[i] for i in range(len(cl) - 5, len(cl))) / 5.0 * 100.0 / 1e8, 2)
    wave = WP.buy_point(snaps)
    ind = IG.evaluate(snaps)
    # 主力做T适配：振幅 2~6% 最佳、量能活跃、wave 谷拐、指标无硬闸
    t_amp = 3.0 if 2.0 <= amp20 <= 6.0 else (1.5 if 1.2 <= amp20 <= 8.0 else 0.0)
    t_vol = 2.0 if vr >= 1.0 else (0.8 if vr >= 0.7 else 0.0)
    t_amt = 1.0 if amt_yi >= 3.0 else (0.5 if amt_yi >= 1.0 else 0.0)   # 主力容量
    t_wave = 4.0 if wave.get("ok") else (1.5 if wave.get("hard_ok") else 0.0)
    t_ind = 2.0 if not ind.get("hard_veto") else -3.0
    t_score = round(t_amp + t_vol + t_amt + t_wave + t_ind + 0.15 * int(ind.get("priority") or 0), 2)
    return {"amt_yi": amt_yi, "wave_ok": bool(wave.get("ok")), "wave_hard_ok": bool(wave.get("hard_ok")),
            "wave_score": wave.get("score", 0), "wave_parts": wave.get("parts") or [],
            "veto": bool(ind.get("hard_veto")), "kdj": ind.get("kdj_label"),
            "macd": ind.get("macd_label"), "obv_bb": ind.get("obv_bb_label"),
            "priority": int(ind.get("priority") or 0),
            "amp20": amp20, "vr": vr, "t_score": t_score,
            "div_yield": float(r.get("div_yield") or 0), "sector": r.get("sector") or "",
            "pos60": float(r.get("pos60") or 0), "score": float(r.get("score") or 0)}


def run():
    pool = (_load(WATCH, {}) or {}).get("rows_all") or []
    cands = [r for r in pool if (r.get("sector") or "") in CYCLICAL]
    dil = _dilution_map()
    store = KS.load_store_for([r["code"] for r in cands], bars=180) or {}
    out, flagged = [], []
    for r in cands:
        code = r["code"]
        c6 = code[-6:]
        hit = dil.get(c6)
        dcount = int((hit or {}).get("count") or 0)
        ddates = (hit or {}).get("dates") or []
        dilute = bool(hit or "定增频繁" in str(r.get("flag") or ""))
        dflag = "❕定增频繁(%d次)" % dcount if dilute else ""
        if dilute:
            flagged.append({"code": code, "name": r.get("name") or code,
                            "flag": dflag, "count": dcount, "dates": ddates})
        it = store.get(code) or {}
        snaps = it.get("snaps") or []
        if len(snaps) < 60:
            continue
        out.append({"code": code, "name": r.get("name") or code,
                    "dilution_flag": dflag, "dilution_count": dcount,
                    "dilution_dates": ddates, **_score(r, snaps)})
    # 排序：wave买点优先，其次主力做T分/股息率；频繁定增不剔除、仅以 dilution_flag 标记
    n_valid_all = len(out)
    out = [x for x in out if not x["veto"]]
    out.sort(key=lambda x: (int(x["wave_ok"]), x["t_score"], x["div_yield"]),
             reverse=True)
    top = out[:20]
    doc = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "as_of": "2026-12-31",
           "n_pool": len(pool), "n_cyclical": len(cands), "n_dilution_flagged": len(flagged),
           "dilution_flagged": flagged, "n_valid": n_valid_all, "n_after_gate": len(out),
           "filter": "wave✓优先；频繁定增(东财 RPT_SEO_DETAIL 2019起≥2次)不剔除、以 dilution_flag 标记；仅剔指标硬闸票",
           "rows": top}
    for p, obj in ((OUT, doc), (OUT_STATS, {"ts": doc["generated_at"],
                                            "name": "cyclical_dividend_wave_scan",
                                            "cmd": "python smalltools/bt/cyclical_dividend_wave_scan.py",
                                            "n": len(out), "rows": top,
                                            "dilution_flagged": flagged,
                                            "conclusion": "周期高股息 %d 只中 %d 只标❕定增频繁（不剔除），剔除指标硬闸票后取 wave✓优先 Top20；其中 wave买点 %d 只、带定增标记 %d 只。" % (
                                                len(cands), len(flagged),
                                                sum(1 for x in top if x["wave_ok"]),
                                                sum(1 for x in top if x["dilution_flag"]))})):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    print("标❕定增频繁(不剔除) %d 只：%s" % (len(flagged), "、".join(
        "%s(%s)" % (x["name"], x["flag"]) for x in flagged)))
    for i, r in enumerate(top, 1):
        print("%2d. %-9s %-8s %-6s 股息%5.2f%% wave%s(%d) T分%4.1f 振幅%4.2f%% 量比%4.2f 额%5.1f亿 %-12s %s" % (
            i, r["code"], r["name"], r["sector"], r["div_yield"],
            "✓" if r["wave_ok"] else ("△" if r["wave_hard_ok"] else "—"),
            r["wave_score"], r["t_score"], r["amp20"], r["vr"], r["amt_yi"],
            r["dilution_flag"] or "—", r["macd"]))
    return doc


if __name__ == "__main__":
    run()
