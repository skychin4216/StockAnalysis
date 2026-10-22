# -*- coding: utf-8 -*-
"""
振幅体制（Amplitude Regime）前向收益统计（2026-10-16）

要回答两个问题：
  Q1 一只股票长期没有比较大的振幅（沉寂），是不是开始进入下行周期？= 没有主力操盘？
  Q2 振幅开始变大，是不是说明主力进场并开始拉动？

口径（无未来函数：t 日只用 t 及之前的数据判定，收益一律取 t 之后）：
  日振幅 amp_i = (high_i - low_i) / close_{i-1} * 100
  A20(t) = 近20日平均振幅； A20_prev = A20(t-20)
  rel(t) = A20(t) / median(A20 过去 250 日每 20 日抽样一次，13 点中位数)   ← 相对自身常态的倍数
  分组：
    沉寂(低振幅)   rel<=0.75 且 A20<=3.0
    收缩中         A20/A20_prev <= 0.70
    扩张启动       A20/A20_prev >= 1.50 且 A20>=3.0
    高位活跃       rel>=1.50 且 A20>=5.0
    常态           其余
  交叉维度：价位(pos60 高/中/低)、近20日方向(涨/跌)、量能(volr 放大/缩小)
  前向：f5 / f10 / f20 / f60（收盘价收益%），另记前向20日最大回撤 mdd20

用法：python smalltools/_amp_regime_stats.py --start 2020-01-01 --step 5 [--limit N]
输出：控制台 + data/_amp_regime_stats.json + data/_amp_regime_report.txt
"""
import argparse
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

MIN_LOOK = 280          # 需要 250 日振幅历史 + 60 日窗口
FWD = (5, 10, 20, 60)


def _stat(vals):
    n = len(vals)
    if not n:
        return {"n": 0}
    wins = sum(1 for v in vals if v > 0)
    pos = sum(v for v in vals if v > 0)
    neg = sum(v for v in vals if v <= 0)
    pf = (pos / abs(neg)) if neg < 0 else 99.0
    sv = sorted(vals)
    return {"n": n, "win": round(wins / n * 100, 1), "mean": round(sum(vals) / n, 2),
            "med": round(sv[n // 2], 2), "pf": round(pf, 2)}


def _zone(pos60):
    if pos60 <= -20:
        return "低位"
    if pos60 <= -5:
        return "中位"
    return "高位"


def run(start, step, limit):
    store = json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))
    codes = [c for c in store if not c.startswith(("sh000", "sz399"))]
    if limit:
        codes = codes[:limit]
    recs = []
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
        vols = [float(b.get("volume") or 0) for b in snaps]
        dates = [b["date"] for b in snaps]
        n = len(snaps)
        # 日振幅
        amps = [0.0] * n
        for i in range(1, n):
            pc = closes[i - 1] or 1.0
            amps[i] = (highs[i] - lows[i]) / pc * 100.0
        # 前缀和 → O(1) 求 A20 / A60
        pre = [0.0] * (n + 1)
        for i in range(n):
            pre[i + 1] = pre[i] + amps[i]
        for t in range(MIN_LOOK - 1, n - max(FWD), step):
            d = dates[t][:10]
            if start and d < start:
                continue
            a20 = (pre[t + 1] - pre[t + 1 - 20]) / 20.0
            a20p = (pre[t + 1 - 20] - pre[t + 1 - 40]) / 20.0
            # 过去 250 日每 20 日抽样一次的 A20（含当前）
            sample = []
            for k in range(0, 13):
                j = t - k * 20
                if j - 19 < 0:
                    break
                sample.append((pre[j + 1] - pre[j + 1 - 20]) / 20.0)
            if len(sample) < 8:
                continue
            ss = sorted(sample)
            med = ss[len(ss) // 2] or 1e-9
            rel = a20 / med
            # 分组
            if rel <= 0.75 and a20 <= 3.0:
                grp = "沉寂(低振幅)"
            elif a20p > 0 and a20 / a20p <= 0.70:
                grp = "收缩中"
            elif a20p > 0 and a20 / a20p >= 1.50 and a20 >= 3.0:
                grp = "扩张启动"
            elif rel >= 1.50 and a20 >= 5.0:
                grp = "高位活跃"
            else:
                grp = "常态"
            hi60 = max(highs[t - 59:t + 1])
            pos60 = (closes[t] / hi60 - 1) * 100 if hi60 else 0.0
            chg20 = (closes[t] / closes[t - 20] - 1) * 100 if closes[t - 20] else 0.0
            v5 = sum(vols[t - 4:t + 1]) / 5.0
            v20 = sum(vols[t - 24:t - 4]) / 20.0 if t >= 24 else 0.0
            volr = (v5 / v20) if v20 > 0 else 1.0
            c0 = closes[t]
            f = [(closes[t + k] / c0 - 1) * 100 for k in FWD]
            fw = lows[t + 1:t + 21]
            mdd20 = (min(fw) / c0 - 1) * 100 if fw else 0.0
            # 前向20日平均振幅 = 做T可用空间（做T赚振幅不赚方向）
            famp = (pre[t + 21] - pre[t + 1]) / 20.0
            recs.append({
                "code": code, "name": name, "date": d, "grp": grp,
                "a20": round(a20, 2), "rel": round(rel, 2),
                "zone": _zone(pos60), "dir": "涨" if chg20 > 0 else "跌",
                "vol": "放量" if volr >= 1.3 else ("缩量" if volr <= 0.8 else "平量"),
                "f5": f[0], "f10": f[1], "f20": f[2], "f60": f[3], "mdd20": mdd20,
                "famp": famp,
                "year": d[:4],
            })
            n_eval += 1
        if (idx + 1) % 200 == 0:
            print("  ...%d/%d 票 | %d 采样" % (idx + 1, len(codes), n_eval))
            sys.stdout.flush()
    return recs, n_eval


def _agg(rs, keyf, minn=200):
    g = defaultdict(list)
    for r in rs:
        g[keyf(r)].append(r)
    out = []
    for k, v in g.items():
        if len(v) < minn:
            continue
        s5 = _stat([x["f5"] for x in v])
        s20 = _stat([x["f20"] for x in v])
        out.append({
            "key": k,
            "n": len(v),
            "win5": s5["win"], "m5": s5["mean"],
            "m10": round(sum(x["f10"] for x in v) / len(v), 2),
            "win20": s20["win"], "m20": s20["mean"], "med20": s20["med"], "pf20": s20["pf"],
            "m60": round(sum(x["f60"] for x in v) / len(v), 2),
            "mdd20": round(sum(x["mdd20"] for x in v) / len(v), 2),
        })
    out.sort(key=lambda x: -x["n"])
    return out


def _table(title, rows, order=None):
    lines = []
    lines.append("\n=== %s ===" % title)
    lines.append("%-26s %7s %6s %7s %7s %6s %7s %7s %7s %7s" %
                 ("分组", "N", "胜5%", "均5%", "均10%", "胜20%", "均20%", "中位20", "均60%", "回撤20"))
    if order:
        rows = sorted(rows, key=lambda r: order.index(r["key"]) if r["key"] in order else 99)
    for r in rows:
        k = r["key"]
        lab = " | ".join(k) if isinstance(k, tuple) else str(k)
        lines.append("%-26s %7d %6.1f %7.2f %7.2f %6.1f %7.2f %7.2f %7.2f %7.2f" %
                     (lab[:26], r["n"], r["win5"], r["m5"], r["m10"],
                      r["win20"], r["m20"], r["med20"], r["m60"], r["mdd20"]))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    recs, n_eval = run(args.start, args.step, args.limit)
    print("样本窗口: %d  (票 %d 步 %d)" % (n_eval, len(set(r["code"] for r in recs)), args.step))

    out = []
    order = ["沉寂(低振幅)", "收缩中", "常态", "扩张启动", "高位活跃"]
    out.append(_table("① 振幅体制 × 前向收益（全样本）", _agg(recs, lambda r: r["grp"]), order))
    out.append(_table("② 振幅体制 × 价位（高位=距60日高点>-5%）", _agg(recs, lambda r: (r["grp"], r["zone"]))))
    out.append(_table("③ 振幅体制 × 近20日方向", _agg(recs, lambda r: (r["grp"], r["dir"]))))
    out.append(_table("④ 振幅体制 × 量能（volr=近5日/前20日均量）", _agg(recs, lambda r: (r["grp"], r["vol"]))))
    out.append(_table("⑤ 分年（均20%）", _agg(recs, lambda r: (r["grp"], r["year"]))))

    def _a20bucket(v):
        if v < 1.5:
            return "A20<1.5%(极静)"
        if v < 2.5:
            return "A20 1.5~2.5%"
        if v < 3.5:
            return "A20 2.5~3.5%"
        if v < 5:
            return "A20 3.5~5%"
        if v < 7:
            return "A20 5~7%"
        return "A20>=7%(极动)"

    def _relbucket(v):
        if v < 0.6:
            return "rel<0.6(远低于常态)"
        if v < 0.85:
            return "rel 0.6~0.85"
        if v < 1.15:
            return "rel 0.85~1.15(常态)"
        if v < 1.5:
            return "rel 1.15~1.5"
        return "rel>=1.5(远高于常态)"

    out.append(_table("⑦ 振幅绝对水平分桶（A20=近20日均振幅）", _agg(recs, lambda r: _a20bucket(r["a20"]))))
    out.append(_table("⑧ 振幅相对自身常态分桶（rel=A20/过去250日A20中位数）", _agg(recs, lambda r: _relbucket(r["rel"]))))
    out.append(_table("⑨ A20 分桶 × 价位", _agg(recs, lambda r: (_a20bucket(r["a20"]), r["zone"]))))

    # ⑩ 做T空间：前向20日平均振幅（做T赚振幅不赚方向）
    base_famp = sum(r["famp"] for r in recs) / len(recs)
    lines = ["\n=== ⑩ 做T空间：分组 × 前向20日平均振幅（基线 %.2f%%） ===" % base_famp,
             "%-16s %7s %10s %10s %10s" % ("分组", "N", "前向振幅%", "≥3%占比", "vs基线")]
    for grp in order:
        v = [r for r in recs if r["grp"] == grp]
        if len(v) < 200:
            continue
        fa = sum(x["famp"] for x in v) / len(v)
        ok = sum(1 for x in v if x["famp"] >= 3.0) / len(v) * 100
        lines.append("%-16s %7d %10.2f %10.1f %10s" %
                     (grp, len(v), fa, ok, "%+.0f%%" % ((fa / base_famp - 1) * 100)))
    lines.append("\n  分桶（A20 绝对水平）：")
    lines.append("%-16s %7s %10s %10s" % ("桶", "N", "前向振幅%", "≥3%占比"))
    for b in ["A20<1.5%(极静)", "A20 1.5~2.5%", "A20 2.5~3.5%", "A20 3.5~5%", "A20 5~7%", "A20>=7%(极动)"]:
        v = [r for r in recs if _a20bucket(r["a20"]) == b]
        if len(v) < 200:
            continue
        fa = sum(x["famp"] for x in v) / len(v)
        lines.append("%-16s %7d %10.2f %10.1f" %
                     (b, len(v), fa, sum(1 for x in v if x["famp"] >= 3.0) / len(v) * 100))
    out.append("\n".join(lines))

    # 基线
    base = _agg(recs, lambda r: "基线")
    out.append(_table("⑥ 基线（全样本）", base))

    txt = "\n".join(out)
    print(txt)

    json.dump({"n": n_eval, "base": base,
               "byGrp": _agg(recs, lambda r: r["grp"]),
               "byZone": _agg(recs, lambda r: (r["grp"], r["zone"])),
               "byDir": _agg(recs, lambda r: (r["grp"], r["dir"])),
               "byVol": _agg(recs, lambda r: (r["grp"], r["vol"])),
               "byYear": _agg(recs, lambda r: (r["grp"], r["year"]))},
              open(os.path.join(ROOT, "data", "_amp_regime_stats.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    open(os.path.join(ROOT, "data", "_amp_regime_report.txt"), "w", encoding="utf-8").write(
        "样本窗口 %d\n%s\n" % (n_eval, txt))


if __name__ == "__main__":
    main()
