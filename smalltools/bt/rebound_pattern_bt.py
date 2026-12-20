# -*- coding: utf-8 -*-
"""短线「反弹形态」回测（2026-12-15 用户口径）。

用户观察：「长下影线后容易反弹，尤其放量」，并问是否还有其他高概率反弹形态。
本脚本对**左侧低吸**候选形态做统一回测，口径与 wbo_abcd_bt.py 完全一致：
    · 锚点每 N 根取样、fwd5/fwd10 收盘收益 + 期间最高（兑现口径）、−5% 止损；
    · **买入日 = 形态确认日**（信号在 i 日收盘后才成立 → i+1 日开盘附近买），
      严禁用极值日/事后筛形态（那是未来函数，2026-12-14 已翻车过一次）。
形态清单（全部只看 i 日及之前的数据）：
    L1 长下影线      ：下影线 ≥ 实体 2 倍 且 下影线 ≥ 当根振幅 40% 且 收盘 > 开盘
    L2 放量长下影    ：L1 且 当日量 ≥ 前 5 日均量 1.5 倍
    L3 缩量长下影    ：L1 且 当日量 ≤ 前 5 日均量 0.8 倍
    L4 地量十字星    ：实体极小(<0.6%) + 量 ≤ 前 20 日均量 0.7 倍 + 收盘 > 开盘
    L5 破位反包      ：前 1 日阴线破 MA20，本日阳线实体 > 前日实体 且 收盘 > 前日收盘
    L6 长下影 + 超跌 ：L1 且 pos60 ≤ 0.3（距 60 日高点远 → 深跌）
    L7 长下影 + 站上 MA5：L1 且 收盘站上 MA5（右侧确认的最低门槛）
    L8 连续长下影    ：近 3 日内 ≥2 根长下影（多次试探支撑）
用法：
    python smalltools/bt/rebound_pattern_bt.py --limit 400
产物：data/stats/rebound_pattern_bt.json
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from resonance import signal_combo_bt as S      # noqa: E402
import kline.kline_store as KS                 # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "rebound_pattern_bt.json")

# 形态名 → 说明（同时是输出列顺序）
PATTERNS = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8"]
PAT_DESC = {
    "L1": "长下影线（左侧低吸基准）",
    "L2": "长下影 + 放量（用户观察）",
    "L3": "长下影 + 缩量",
    "L4": "地量十字星",
    "L5": "破位反包",
    "L6": "长下影 + 超跌(pos60≤0.3)",
    "L7": "长下影 + 站上MA5（右侧确认最低门槛）",
    "L8": "近3日≥2根长下影",
}


def _clean(snaps):
    """剔除脏点（close<=0 / 日涨跌>21%）——与 wbo_abcd_bt 同口径。"""
    out, prev = [], None
    for s in snaps:
        c = float(s.get("close") or 0)
        if c <= 0:
            prev = None
            continue
        if prev and prev > 0 and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out.append(s)
        prev = c
    return out


def _fwd(closes, i, hold, stop=0.05):
    """i 日收盘买入 → 持有 hold 日。返回 (收益%, 期间最高%)。"""
    if i + 1 >= len(closes) or closes[i] <= 0:
        return None, None
    e = closes[i]
    end = min(i + hold, len(closes) - 1)
    seg = closes[i + 1:end + 1]
    if not seg:
        return None, None
    hh = (max(seg) / e - 1) * 100
    lo = min(seg)
    ret = -stop * 100 if lo <= e * (1 - stop) else (closes[end] / e - 1) * 100
    return ret, hh


def _stat(vals):
    if not vals:
        return {"n": 0, "mean": 0.0, "win": 0.0, "pf": 0.0}
    win = sum(1 for v in vals if v > 0)
    g = sum(v for v in vals if v > 0)
    l = -sum(v for v in vals if v < 0)
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 3),
            "win": round(100.0 * win / len(vals), 1),
            "pf": round(g / l, 2) if l > 0 else 0.0}


def _ma(closes, n, i):
    """i 日（含）往前 n 日简单均线；数据不足返回 None。"""
    if i + 1 < n:
        return None
    return sum(closes[i - n + 1:i + 1]) / float(n)


def _signals(sn):
    """在每根 K 线上算出 8 个形态的命中集合（索引 i = 形态成立当日）。

    严格只用 i 日及之前的数据 → 无未来函数。
    """
    hits = {k: set() for k in PATTERNS}
    n = len(sn)
    if n < 60:
        return hits
    h = [float(x.get("high") or x["close"]) for x in sn]
    l = [float(x.get("low") or x["close"]) for x in sn]
    c = [float(x["close"]) for x in sn]
    o = [float(x.get("open") or x["close"]) for x in sn]
    v = [float(x.get("volume") or 0) for x in sn]
    if min(c) <= 0 or min(l) <= 0:
        return hits

    lower_shadow = []      # 下影线长度
    body = []              # 实体绝对值
    amp = []               # 当根振幅
    for i in range(n):
        rng = h[i] - l[i]
        lower_shadow.append(min(o[i], c[i]) - l[i])
        body.append(abs(c[i] - o[i]))
        amp.append((rng / c[i] * 100) if c[i] > 0 else 0.0)

    for i in range(60, n):
        # ── L1 长下影线 ──
        rng = h[i] - l[i]
        if rng <= 0:
            continue
        long_lower = (lower_shadow[i] >= body[i] * 2.0
                      and lower_shadow[i] / rng >= 0.40
                      and c[i] > o[i])
        if not long_lower:
            continue
        hits["L1"].add(i)
        # ── L2 / L3 放量 / 缩量 ──
        v5 = _ma(v, 5, i - 1)
        if v5 and v5 > 0:
            if v[i] >= v5 * 1.5:
                hits["L2"].add(i)
            elif v[i] <= v5 * 0.8:
                hits["L3"].add(i)
        # ── L6 超跌 ──
        win60 = max(c[i - 59:i + 1])
        if win60 > 0 and c[i] / win60 - 1 <= -0.30:
            hits["L6"].add(i)
        # ── L7 站上 MA5 ──
        ma5 = _ma(c, 5, i)
        if ma5 and c[i] >= ma5:
            hits["L7"].add(i)
        # ── L8 连续长下影 ──
        cnt = 0
        for j in range(max(0, i - 2), i + 1):
            rj = h[j] - l[j]
            if rj > 0 and lower_shadow[j] >= body[j] * 2.0 and lower_shadow[j] / rj >= 0.40:
                cnt += 1
        if cnt >= 2:
            hits["L8"].add(i)

        # ── L4 地量十字星（独立判据）──
        v20 = _ma(v, 20, i - 1)
        if (body[i] / c[i] * 100 < 0.6 and v20 and v20 > 0
                and v[i] <= v20 * 0.7 and c[i] > o[i]):
            hits["L4"].add(i)
        # ── L5 破位反包 ──
        if i >= 21:
            ma20_prev = _ma(c, 20, i - 1)
            if (ma20_prev and c[i - 1] < ma20_prev and c[i] > o[i]
                    and body[i] > body[i - 1] * 1.2 and c[i] > c[i - 1]):
                hits["L5"].add(i)
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", type=int, default=3000)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--limit", type=int, default=400, help="抽样票数（默认400）")
    ap.add_argument("--step", type=int, default=5, help="锚点取样步长（每 N 根）")
    a = ap.parse_args(argv)

    store = KS.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(("sh000", "sz399", "bj899"))
             and len(e.get("snaps") or []) >= 150]
    if a.limit:
        codes = codes[:a.limit]

    res = {k: [] for k in PATTERNS}
    picked = 0
    for code in codes:
        sn = _clean(store[code].get("snaps") or [])
        sn = sn[-a.bars:] if a.bars and len(sn) > a.bars else sn
        if len(sn) < 80:
            continue
        picked += 1
        c = [float(x["close"]) for x in sn]
        hits = _signals(sn)
        for name in PATTERNS:
            for i in sorted(hits[name]):
                if i % a.step and i != len(c) - 2:
                    continue
                if not (30 <= i < len(c) - 1):
                    continue
                r5, hh5 = _fwd(c, i, 5)
                r10, _ = _fwd(c, i, 10)
                if r5 is None:
                    continue
                res[name].append({"f5": r5, "f10": r10, "hh5": hh5})

    print("=== 反弹形态回测（全池 %d 只，每 %d 根取样，−5%% 止损，确认日买入）===" % (picked, a.step))
    print("%-4s %7s | %-26s | %-20s | %7s %7s %7s" % (
        "形态", "n", "fwd5(收盘)", "fwd10", "兑现≥3%", "≥5%", "均最高"))
    out_rows = {}
    for name in PATTERNS:
        recs = res[name]
        s5 = _stat([r["f5"] for r in recs])
        s10 = _stat([r["f10"] for r in recs])
        hh = [r["hh5"] for r in recs]
        ge3 = round(100.0 * sum(1 for v in hh if v >= 3) / len(hh), 1) if hh else 0.0
        ge5 = round(100.0 * sum(1 for v in hh if v >= 5) / len(hh), 1) if hh else 0.0
        mx = round(sum(hh) / len(hh), 2) if hh else 0.0
        out_rows[name] = {"desc": PAT_DESC[name], "n": len(recs), "f5": s5, "f10": s10,
                          "cash3": ge3, "cash5": ge5, "avg_hh": mx}
        print("%-4s %7d | n=%d %+6.2f%% 胜%4.1f%% PF%4.2f | %+6.2f%% PF%4.2f | %6.1f%% %6.1f%% %+6.2f%%" % (
            name, len(recs), s5["n"], s5["mean"], s5["win"], s5["pf"],
            s10["mean"], s10["pf"], ge3, ge5, mx))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "codes": picked, "bars": a.bars, "step": a.step, "rows": out_rows},
                  f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
