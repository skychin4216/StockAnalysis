# -*- coding: utf-8 -*-
"""板块早盘承接豁免「选股侧 + 做T侧」因果 A/B 回测（2026-12-30）。

样本：588170 248 日 QMT 真实 1m + 当日/前日上证日线；全因果无未来函数。
对照三组：
  old_ban            旧口径：板块/趋势 down → 选股 DAG 排除、做T全天禁正T低吸（0 笔）
  new_early_confirm  新口径：09:30~10:00 early_absorb A/B 确认 → 选股保留、做T确认后下一根1m收盘入场
  baseline_1000      参照组：板块非 down 日 10:00 后常规入场（原规则在非下行板块的表现）
做T退出统一 +0.5% 止盈 / -0.5% 止损 / 14:45 收盘；另统计 D+1 日线收盘（选股侧持有1日）。
归档 data/stats_archive/early_absorb_selection_t_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "early_absorb_selection_t_bt.json")
CODE = "588170.SH"


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _stat(vals):
    if not vals:
        return {"n": 0}
    pos = sum(x for x in vals if x > 0)
    neg = -sum(x for x in vals if x < 0)
    return {"n": len(vals),
            "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg%": round(sum(vals) / len(vals), 3),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def _exec(bars):
    """+0.5% / -0.5% / 14:45 保守执行收益%。"""
    if not bars:
        return 0.0
    e = float(bars[0].get("c") or 0)
    if e <= 0:
        return 0.0
    for b in bars:
        h, l = float(b.get("h") or 0), float(b.get("l") or 0)
        if h >= e * 1.005:
            return 0.5
        if l <= e * 0.995:
            return -0.5
    tail = [b for b in bars if str(b.get("t") or "")[8:12] >= "1445"]
    c = float((tail or bars)[-1].get("c") or e)
    return round((c / e - 1.0) * 100, 3)


def run():
    from kline import kline_store as KS
    snaps = ((KS.load_store_for(["sh588170"], bars=400) or {}).get("sh588170") or {}).get("snaps") or []
    idx = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
    idx_chg = {}
    for i in range(1, len(idx)):
        c0, c1 = float(idx[i - 1].get("close") or 0), float(idx[i].get("close") or 0)
        if c0 > 0:
            idx_chg[str(idx[i].get("date") or "")[:10].replace("-", "")] = (c1 / c0 - 1.0) * 100
    daily = {}
    for i, s in enumerate(snaps):
        d8 = str(s.get("date") or "")[:10].replace("-", "")
        cl = [float(x.get("close") or 0) for x in snaps[:i + 1] if float(x.get("close") or 0) > 0]
        if i >= 25:
            ma20 = sum(cl[-20:]) / 20
            ma20_prev = sum(cl[-25:-5]) / 20
            ma = sum(cl[-20:]) / 20
            sd = statistics.pstdev(cl[-20:])
            boll_lo, boll_w = ma - 2 * sd, 4 * sd
        else:
            ma20 = ma20_prev = boll_lo = boll_w = 0.0
        daily[d8] = {"prev_close": float(snaps[i - 1].get("close") or 0) if i > 0 else 0,
                     "close": float(s.get("close") or 0),
                     "down": bool(ma20_prev > 0 and ma20 < ma20_prev),
                     "boll_lo": boll_lo, "boll_w": boll_w}
    files = sorted(glob.glob(os.path.join(MIN_DIR, "20??????.json")))
    rows = []
    for k, p in enumerate(files):
        d8 = os.path.basename(p)[:8]
        doc = _load(p, {}) or {}
        bars = (doc.get("bars") or {}).get(CODE) or []
        if len(bars) < 200 or d8 not in daily:
            continue
        meta = daily[d8]
        early = [b for b in bars if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
        if len(early) < 15:
            continue
        lows = [(i, float(b.get("l") or 0)) for i, b in enumerate(early) if float(b.get("l") or 0) > 0]
        if not lows:
            continue
        li, low = min(lows, key=lambda x: x[1])
        pre = [float(b.get("v") or 0) for b in early[max(0, li - 20):li]]
        med = (statistics.median(pre) if pre else 0) or 1
        post = early[li + 1: li + 4]
        vr = (sum(float(b.get("v") or 0) for b in post) / len(post) / med) if post else 0
        hi = max((float(b.get("h") or 0) for b in early[li + 1: li + 11]), default=low)
        rally = (hi / low - 1.0) if low > 0 else 0
        op = float(early[0].get("o") or early[0].get("c") or 0)
        gap = (op / meta["prev_close"] - 1.0) if meta["prev_close"] > 0 else 0
        cond_a = rally >= 0.004 and vr >= 1.5 and li + 1 < len(early)
        cond_b = bool(meta["boll_lo"] > 0 and meta["boll_w"] > 0
                      and gap <= -0.003 and low <= meta["boll_lo"] + 0.2 * meta["boll_w"]
                      and li + 1 < len(early))
        ic = idx_chg.get(d8)
        # 10:00 后常规入场（对照）
        late = [b for b in bars if "1000" <= str(b.get("t") or "")[8:12]]
        ent1000 = float(late[0].get("c") or 0) if late else 0
        ret1000 = _exec(late[1:]) if ent1000 > 0 else 0.0
        ret_early = 0.0
        if (cond_a or cond_b) and li + 1 < len(early):
            ret_early = _exec(bars[li + 2:])   # 确认后下一根1m收盘入场
        nxt = daily.get(files[k + 1][:8]) if k + 1 < len(files) else None
        d1_close = round((nxt["close"] / daily[d8]["close"] - 1.0) * 100, 2) if (nxt and daily[d8]["close"] > 0) else None
        rows.append({"date": d8, "down": meta["down"], "idx_chg%": round(ic, 2) if ic is not None else None,
                     "cond": ("A" if cond_a else "") + ("B" if cond_b else ""),
                     "confirmed": bool(cond_a or cond_b),
                     "rally%": round(rally * 100, 2), "vr": round(vr, 2), "gap%": round(gap * 100, 2),
                     "ret_early_exec%": ret_early, "ret_1000_exec%": round(ret1000, 3),
                     "d1_close%": d1_close})
    down = [r for r in rows if r["down"]]
    upd = [r for r in rows if not r["down"]]
    conf = [r for r in down if r["confirmed"]]
    conf_soft = [r for r in conf if r["idx_chg%"] is None or r["idx_chg%"] > -0.5]
    grid = {
        "old_ban_down_selection_and_t": {"n_days": len(down), "picks": 0, "t_trades": 0,
                                         "exec": _stat([]), "note": "板块down一律排除/禁正T"},
        "new_early_confirm_down": {"n_days": len(down), "picks": len(conf), "t_trades": len(conf),
                                   "exec": _stat([r["ret_early_exec%"] for r in conf]),
                                   "exec_with_idx_guard": _stat([r["ret_early_exec%"] for r in conf_soft]),
                                   "d1_close": _stat([r["d1_close%"] for r in conf if r["d1_close%"] is not None]),
                                   "by_cond": {"A": _stat([r["ret_early_exec%"] for r in conf if "A" in r["cond"]]),
                                               "B": _stat([r["ret_early_exec%"] for r in conf if "B" in r["cond"]])},
                                   "note": "09:30~10:00 A/B确认→选股保留+做T确认后下一根1m入场"},
        "baseline_1000_not_down": {"n_days": len(upd), "t_trades": len(upd),
                                   "exec": _stat([r["ret_1000_exec%"] for r in upd]),
                                   "d1_close": _stat([r["d1_close%"] for r in upd if r["d1_close%"] is not None]),
                                   "note": "非down板块10:00后常规入场对照"},
        "down_1000_same_rule": {"n_days": len(down), "t_trades": len(down),
                                "exec": _stat([r["ret_1000_exec%"] for r in down]),
                                "note": "板块down日若10:00后入场（仅作对照，不作为生产开闸）"},
    }
    doc = {"method": "588170 248日1m；down=前一日MA20斜率<0；全因果确认后下一根1m收盘入场；"
                     "+0.5%/-0.5%/14:45退出；选股侧=down板块是否保留入候选",
           "summary": grid, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(grid, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
