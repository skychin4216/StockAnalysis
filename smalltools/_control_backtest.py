# -*- coding: utf-8 -*-
"""
控盘情形前向收益回溯（2026-10-01）
验证「控盘标签 x 主力阶段 x 价位」（源自 如何识别高控盘.txt）是否有真实前向超额。
无未来函数：每票每交易日 t 只用 snaps[t-119..t] 复刻 _control_identify.classify 与
_main_force.detect，再取前向 5/10/20/60 日收益 + 前向20日平均振幅（做T赚振幅不赚方向）。
用法：python _control_backtest.py --start 2021-01-01 --step 5
输出：控制台矩阵 + data/_control_backtest.json
"""
import argparse
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import _control_identify as ci   # noqa: E402
import _main_force as MF         # noqa: E402

MIN_LOOK = 120
FWD = (5, 10, 20, 60)
AMP = 20
STAGE_CN = {"BUILD": "吃货", "PULL": "拉升", "WASH": "洗盘", "DUMP": "出货", "NONE": "无信号"}


def _pos_zone(pos60):
    if pos60 <= -20:
        return "低位"
    if pos60 <= -5:
        return "中位"
    return "高位"


def _stat(vals):
    n = len(vals)
    if not n:
        return {}
    wins = sum(1 for v in vals if v > 0)
    pos = sum(v for v in vals if v > 0)
    neg = sum(v for v in vals if v <= 0)
    pf = (pos / abs(neg)) if neg < 0 else 99.0
    sv = sorted(vals)
    return {"n": n, "win": round(wins / n * 100, 1), "mean": round(sum(vals) / n, 2),
            "med": round(sv[n // 2], 2), "pf": round(pf, 2)}


def run(step, start, only, limit):
    store = json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))
    snap = {}
    p = os.path.join(ROOT, "data", "_market_snapshot.json")
    if os.path.exists(p):
        try:
            snap = json.load(open(p, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            snap = {}
    codes = [c for c in store if not c.startswith(("sh000", "sz399"))]
    if only:
        codes = [ci._norm(c) for c in only]
    if limit:
        codes = codes[:limit]
    recs = []   # (label, stage, zone, f5, f10, f20, f60, amp20, year)
    n_eval = 0
    for idx, code in enumerate(codes):
        ent = store.get(code) or {}
        snaps = ent.get("snaps") or []
        if len(snaps) < MIN_LOOK + max(FWD) + 1:
            continue
        name = ent.get("name") or ""
        closes = [float(b["close"]) for b in snaps]
        highs = [float(b["high"]) for b in snaps]
        lows = [float(b["low"]) for b in snaps]
        dates = [b["date"] for b in snaps]
        mvn = (snap.get(code) or {}).get("mv_total_yi")
        cnow = closes[-1] or 1.0
        for t in range(MIN_LOOK - 1, len(snaps) - max(FWD), step):
            if start and dates[t][:10] < start:
                continue
            win = snaps[t - MIN_LOOK + 1:t + 1]
            mv_t = (mvn * closes[t] / cnow) if mvn else None
            fstore = {code: {"snaps": win, "name": name}}
            fsnap = {code: {"mv_total_yi": mv_t}} if mv_t else {}
            try:
                r = ci.classify(code, fstore, fsnap, {})
            except Exception:  # noqa: BLE001
                continue
            if not r:
                continue
            st = MF.detect(win).get("stage", "NONE")
            hi60 = max(float(b["high"]) for b in win[-60:])
            pos60 = (closes[t] / hi60 - 1) * 100 if hi60 else 0.0
            c0 = closes[t]
            f = [(closes[t + k] / c0 - 1) * 100 for k in FWD]
            amps = [0.0]
            for k in range(1, AMP + 1):
                amps.append((highs[t + k] - lows[t + k]) / (closes[t + k - 1] or 1) * 100)
            amp20 = sum(amps) / AMP
            recs.append((r["label"], st, _pos_zone(pos60), f[0], f[1], f[2], f[3], amp20, dates[t][:4]))
            n_eval += 1
        if (idx + 1) % 100 == 0:
            print("  ...%d/%d 票 | %d 采样" % (idx + 1, len(codes), n_eval))
            sys.stdout.flush()
    return recs, n_eval


def _view(recs, keyf):
    g = defaultdict(list)
    for rec in recs:
        k = keyf(*rec[:3])
        if k is not None:
            g[k].append(rec)
    return g


def _print_view(title, g, minn=20):
    rows = [(k, v) for k, v in g.items() if len(v) >= minn]
    rows.sort(key=lambda kv: -len(kv[1]))
    print("\n=== %s（N>=%d） ===" % (title, minn))
    print("%-30s %7s %6s %6s %6s %6s %7s %7s" %
          ("分组", "N", "胜5%", "均5%", "均10%", "均20%", "均60%", "振幅20"))
    for k, v in rows:
        s5 = _stat([r[3] for r in v])
        m10 = sum(r[4] for r in v) / len(v)
        m20 = sum(r[5] for r in v) / len(v)
        m60 = sum(r[6] for r in v) / len(v)
        amp = sum(r[7] for r in v) / len(v)
        lab = " | ".join(k) if isinstance(k, tuple) else str(k)
        print("%-30s %7d %6.1f %6.2f %6.2f %6.2f %7.2f %7.2f" %
              (lab[:30], s5["n"], s5["win"], s5["mean"], m10, m20, m60, amp))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--start", default=None)
    ap.add_argument("--codes", nargs="*")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--minn", type=int, default=20)
    a = ap.parse_args()
    print("== 控盘情形前向收益回溯 ==  step=%d start=%s" % (a.step, a.start or "全历史"))
    recs, n_eval = run(a.step, a.start, a.codes, a.limit)
    print("采样点 %d" % n_eval)
    if not recs:
        print("无样本")
        return
    b5 = _stat([r[3] for r in recs])
    b10 = sum(r[4] for r in recs) / len(recs)
    b20 = sum(r[5] for r in recs) / len(recs)
    b60 = sum(r[6] for r in recs) / len(recs)
    bamp = sum(r[7] for r in recs) / len(recs)
    print("\n=== 基线（全样本） ===")
    print("N=%d 胜5=%.1f%% 均5=%.2f%% 中5=%.2f%% 盈亏比5=%.2f | 均10=%.2f%% 均20=%.2f%% 均60=%.2f%% | 振幅20=%.2f%%"
          % (b5["n"], b5["win"], b5["mean"], b5["med"], b5["pf"], b10, b20, b60, bamp))

    v1 = _view(recs, lambda lb, st, zn: (lb, STAGE_CN.get(st, st)))
    _print_view("控盘标签 x 主力阶段", v1, a.minn)
    v2 = _view(recs, lambda lb, st, zn: (zn, STAGE_CN.get(st, st)) if lb == "高控盘(单主力)" else None)
    _print_view("高控盘(单主力)：价位 x 阶段", v2, a.minn)
    v3 = _view(recs, lambda lb, st, zn: (lb, zn))
    _print_view("控盘标签 x 价位", v3, a.minn)
    g4 = defaultdict(list)
    for rec in recs:
        if rec[0] in ("游资主导", "高控盘(单主力)", "机构票(多资金分散)", "无控盘(分散)"):
            g4[(rec[0], rec[8])].append(rec)
    _print_view("关键标签 x 年度", g4, a.minn)

    def dump(g):
        return [{"k": list(k), "n": len(v),
                 "f5": _stat([r[3] for r in v]),
                 "m10": round(sum(r[4] for r in v) / len(v), 2),
                 "m20": round(sum(r[5] for r in v) / len(v), 2),
                 "m60": round(sum(r[6] for r in v) / len(v), 2),
                 "amp20": round(sum(r[7] for r in v) / len(v), 2)} for k, v in g.items()]

    out = {"n_eval": n_eval, "step": a.step, "start": a.start,
           "baseline": {"f5": b5, "m10": round(b10, 2), "m20": round(b20, 2),
                        "m60": round(b60, 2), "amp20": round(bamp, 2)},
           "view_label_stage": dump(v1), "view_hc_zone_stage": dump(v2),
           "view_label_zone": dump(v3)}
    op = os.path.join(ROOT, "data", "_control_backtest.json")
    json.dump(out, open(op, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n→ 已写 %s" % op)


if __name__ == "__main__":
    main()
