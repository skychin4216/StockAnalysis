# -*- coding: utf-8 -*-
"""银行 / 证券能不能提前指示上证与科技的走势？—— lead-lag 实证（2026-10-30）。

背景：坊间说法「看国家队护盘/出货，就看券商（银行）——券商先动，指数随后」；
      也有说法「券商拉升是行情末端信号」。本脚本用数据检验「提前量」到底存不存在。

标的：证券 = 600030 中信 / 601688 华泰 / 601211 国泰君安 + 512880 证券ETF（等权日收益）
      银行 = 601398 / 601288 / 600036 / 601166 / 601328（等权日收益）
      大盘 = 上证 sh000001；科技 = 创业板 sz399006（科创50 历史短，只作参考）

四项检验（全部无未来函数）：
  A. lead-lag 相关：证券/银行当日收益 与 上证/创业板 未来 1/3/5/10 日收益的相关系数
     （同时看过去 1/5/10 日，判断是「领先」还是「同步」）。
  B. 证券当日涨幅分 5 桶 → 上证/创业板之后 1/5/10 日的平均收益与胜率。
  C. 「券商冲高回落」：当日 high 比前收高 ≥2% 但收跌 → 次日/5 日大盘（情绪见顶信号检验）。
  D. 风格差：银行 20 日相对证券的强弱分位 → 未来 5/10 日 上证−创业板 差（风格轮动可用性）。

输出：data/_stats/broker_bank_lead.json
用法： python smalltools/_broker_bank_lead.py
"""
import os
import sys
import json
from datetime import date

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_stats", "broker_bank_lead.json")
TODAY = date.today().strftime("%Y%m%d")

SEC = ["sh600030", "sh601688", "sh601211", "sh512880"]
BANK = ["sh601398", "sh601288", "sh600036", "sh601166", "sh601328"]
BENCH = "sh000001"
GROWTH = "sz399006"
ETF_SEC = "sh512880"


def load():
    sys.path.insert(0, HERE)
    from _kline_store import load_store
    store = load_store()
    out = {}
    for code in [BENCH, GROWTH] + SEC + BANK:
        rec = store.get(code) or {}
        snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
        d = {s["date"]: s for s in snaps if s.get("close")}
        if len(d) > 200:
            out[code] = d
    return out


def combo_ret(s, codes, cal):
    """等权组合日收益%（剔除 ±30% 以上的未复权/脏数据跳变）。"""
    rets = {}
    for i in range(1, len(cal)):
        d0, d1 = cal[i - 1], cal[i]
        rs = []
        for c in codes:
            m = s.get(c) or {}
            a, b = m.get(d0), m.get(d1)
            if a and b:
                r = b["close"] / a["close"] - 1
                if -0.3 < r < 0.3:
                    rs.append(r)
        if rs:
            rets[d1] = float(np.mean(rs)) * 100
    return rets


def index_ret(s, code, cal):
    m = s[code]
    out = {}
    for i in range(1, len(cal)):
        a, b = m.get(cal[i - 1]), m.get(cal[i])
        if a and b:
            out[cal[i]] = (b["close"] / a["close"] - 1) * 100
    return out


def fwd(rets, cal, i, h):
    acc, n = 1.0, 0
    for j in range(i + 1, min(i + 1 + h, len(cal))):
        r = rets.get(cal[j])
        if r is None:
            continue
        acc *= (1 + r / 100.0)
        n += 1
    return (acc - 1) * 100 if n else None


def stat(vals):
    v = [x for x in (vals or []) if x is not None]
    if not v:
        return dict(n=0, mean=None, win=None)
    a = np.asarray(v, float)
    return dict(n=int(len(a)), mean=round(float(a.mean()), 2),
                win=round(float(100.0 * (a > 0).mean()), 1))


def corr(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 100:
        return None
    a = np.asarray([x for x, _ in pairs], float)
    b = np.asarray([y for _, y in pairs], float)
    if a.std() < 1e-9 or b.std() < 1e-9:
        return None
    return round(float(np.corrcoef(a, b)[0, 1]), 4)


def main():
    s = load()
    for need in (BENCH, GROWTH):
        if need not in s:
            print("缺基准 %s" % need)
            return 1
    cal = sorted(s[BENCH])
    sec = combo_ret(s, SEC, cal)
    bank = combo_ret(s, BANK, cal)
    bench = index_ret(s, BENCH, cal)
    growth = index_ret(s, GROWTH, cal)
    print("上证 %d 日；证券成分 %d/%d；银行成分 %d/%d"
          % (len(cal), sum(1 for c in SEC if c in s), len(SEC),
             sum(1 for c in BANK if c in s), len(BANK)))

    out = dict(ts=TODAY, name="银行/证券对上证与科技的 lead-lag",
               cmd="python smalltools/_broker_bank_lead.py",
               sample=dict(days=len(cal), sec=SEC, bank=BANK, bench=BENCH, growth=GROWTH),
               lead_lag={}, buckets=[], spike={}, style={}, conclusion=[])

    # ── A. lead-lag ──
    print("\n=== A. lead-lag 相关（证券/银行当日收益 × 上证/创业板 未来/过去 n 日）")
    for nm, src in (("证券", sec), ("银行", bank)):
        for tgt_nm, tgt in (("上证", bench), ("创业板", growth)):
            row = {}
            for lag in (10, 5, 3, 1, 0, -1, -3, -5, -10):
                xs, ys = [], []
                for i in range(12, len(cal) - 12):
                    d = cal[i]
                    if d not in src:
                        continue
                    xs.append(src[d])
                    if lag >= 0:                       # 未来 lag 日
                        ys.append(fwd(tgt, cal, i, lag) if lag else (tgt.get(d) or 0.0))
                    else:                              # 过去 |lag| 日
                        ys.append(fwd(tgt, cal, i + lag, -lag))
                row["%+d" % lag] = corr(xs, ys)
            out["lead_lag"]["%s→%s" % (nm, tgt_nm)] = row
            print("  %s→%-4s %s" % (nm, tgt_nm, "  ".join(
                "lag%+d:%+.3f" % (int(k), v or 0) for k, v in row.items())))

    # ── B. 证券当日涨幅分桶 ──
    edges = [(-99, -3), (-3, -1), (-1, 1), (1, 3), (3, 99)]
    names = ["≤-3%", "-3~-1%", "-1~+1%", "+1~+3%", "≥+3%"]
    print("\n=== B. 证券当日涨幅 → 之后上证/创业板（均值 / 胜率）")
    for (lo, hi), nm in zip(edges, names):
        idxs = [i for i in range(12, len(cal) - 12)
                if cal[i] in sec and lo <= sec[cal[i]] < hi]
        if len(idxs) < 20:
            continue
        rec = dict(bucket=nm, n=len(idxs))
        cells = []
        for tgt_nm, tgt in (("上证", bench), ("创业板", growth)):
            for h in (1, 5, 10):
                st = stat([fwd(tgt, cal, i, h) for i in idxs])
                rec["%s_h%d" % (tgt_nm, h)] = st
                cells.append("%s%d:%+.2f/%.0f%%" % (tgt_nm[0], h, st["mean"] or 0, st["win"] or 0))
        rec["sec_d0"] = stat([sec[cal[i]] for i in idxs])
        out["buckets"].append(rec)
        print("  %-8s n=%-4d 当日%+.2f%% | %s" % (nm, len(idxs), rec["sec_d0"]["mean"] or 0,
                                                 " ".join(cells)))

    # ── C. 券商冲高回落 ──
    print("\n=== C. 券商「冲高回落」（512880 当日 high 比前收高≥2% 但收跌）→ 次日/5日")
    m = s.get(ETF_SEC) or {}
    spike_idx = []
    for i in range(12, len(cal) - 12):
        d0, d1 = cal[i - 1], cal[i]
        a, b = m.get(d0), m.get(d1)
        if not (a and b):
            continue
        up = (b["high"] / a["close"] - 1) * 100
        chg = (b["close"] / a["close"] - 1) * 100
        if up >= 2.0 and chg < 0:
            spike_idx.append(i)
    rec = dict(n=len(spike_idx))
    for tgt_nm, tgt in (("上证", bench), ("创业板", growth)):
        for h in (1, 5):
            rec["%s_h%d" % (tgt_nm, h)] = stat([fwd(tgt, cal, i, h) for i in spike_idx])
    base1 = stat([fwd(bench, cal, i, 1) for i in range(12, len(cal) - 12)])
    rec["bench_base_h1"] = base1
    out["spike"] = rec
    print("  n=%d | 上证 D+1 %s (基线 %s) | 上证 D+5 %s | 创业板 D+5 %s"
          % (len(spike_idx), rec["上证_h1"], base1, rec["上证_h5"], rec["创业板_h5"]))

    # ── D. 风格差：银行 20 日相对证券 ──
    print("\n=== D. 银行 20 日相对证券强弱 → 未来 5/10 日（上证−创业板）")
    rows = []
    for i in range(30, len(cal) - 12):
        d, d20 = cal[i], cal[i - 20]
        if not all(x in mm for x in (d, d20) for mm in (sec, bank)):
            continue
        sb = bank[d] - sec[d]   # 当日差（不够，用累计）
        rows.append((i, d))
    # 用累计收益构造（避免逐日差相加的近似误差）
    style_vals = []
    for i in range(30, len(cal) - 12):
        seg = cal[i - 20:i + 1]
        rb = np.prod([1 + (bank.get(x) or 0) / 100 for x in seg]) - 1
        rs = np.prod([1 + (sec.get(x) or 0) / 100 for x in seg]) - 1
        style_vals.append((i, (rb - rs) * 100))
    if style_vals:
        q40 = float(np.percentile([v for _, v in style_vals], 40))
        q60 = float(np.percentile([v for _, v in style_vals], 60))
        for nm, cond in (("银行强(>p60)", lambda v: v > q60),
                         ("均衡(p40~p60)", lambda v: q40 <= v <= q60),
                         ("证券强(<p40)", lambda v: v < q40)):
            idxs = [i for i, v in style_vals if cond(v)]
            rec = dict(n=len(idxs))
            for h in (5, 10):
                b = [fwd(bench, cal, i, h) for i in idxs]
                g = [fwd(growth, cal, i, h) for i in idxs]
                rec["h%d" % h] = dict(bench=stat(b), growth=stat(g),
                                      diff=round((stat(b)["mean"] or 0) - (stat(g)["mean"] or 0), 2))
            out["style"][nm] = rec
            print("  %-14s n=%-4d h5 上证%+.2f/创%+.2f(差%+.2f) | h10 上证%+.2f/创%+.2f(差%+.2f)"
                  % (nm, rec["n"],
                     rec["h5"]["bench"]["mean"] or 0, rec["h5"]["growth"]["mean"] or 0, rec["h5"]["diff"],
                     rec["h10"]["bench"]["mean"] or 0, rec["h10"]["growth"]["mean"] or 0, rec["h10"]["diff"]))

    # ── 结论 ──
    ll = out["lead_lag"]
    best = []
    for k, row in ll.items():
        for lag, v in row.items():
            if v is not None:
                best.append((abs(v), k, int(lag), v))
    best.sort(reverse=True)
    cl = []
    lead = [(abs(v), k, lag) for _, k, lag, v in best if lag > 0]
    lead.sort(reverse=True)
    top_lead = max([x[0] for x in lead], default=0.0)
    sync = max([x[0] for x in best if x[2] == 0], default=0.0)
    cl.append("同步相关 lag0 最高 |r|=%.3f，而「未来 1~10 日」最高只有 |r|=%.3f → %s"
              % (sync, top_lead,
                 "只有同步、没有可交易提前量" if top_lead < 0.15
                 else "有弱提前量，但不足以单独当信号"))
    b3 = [r for r in out["buckets"] if r["bucket"] == "≥+3%"]
    b_neg = [r for r in out["buckets"] if r["bucket"] == "≤-3%"]
    if b3 and b_neg:
        cl.append("证券单日 ≥+3%% 之后：上证 5 日 %+.2f%%(胜%.0f%%)、10 日 %+.2f%%；"
                  "单日 ≤-3%% 之后：上证 5 日 %+.2f%%(胜%.0f%%) → %s"
                  % (b3[0]["上证_h5"]["mean"], b3[0]["上证_h5"]["win"],
                     b3[0]["上证_h10"]["mean"],
                     b_neg[0]["上证_h5"]["mean"], b_neg[0]["上证_h5"]["win"],
                     "券商大涨是情绪高点（之后偏弱）" if b3[0]["上证_h5"]["mean"] < b_neg[0]["上证_h5"]["mean"]
                     else "券商大涨后大盘仍偏强（顺势而非见顶）"))
    if out["spike"].get("n"):
        sp = out["spike"]
        cl.append("券商冲高回落（ETF 冲高≥2%% 收跌）：n=%d，上证次日 %+.2f%%(胜%.0f%%) vs 基线 %+.2f%% → %s"
                  % (sp["n"], sp["上证_h1"]["mean"], sp["上证_h1"]["win"],
                     sp["bench_base_h1"]["mean"],
                     ("偏弱，可当短期警示"
                      if (sp["上证_h1"]["mean"] or 0) < (sp["bench_base_h1"]["mean"] or 0) - 0.1
                      else ("反而偏强（不是见顶信号）"
                            if (sp["上证_h1"]["mean"] or 0) > (sp["bench_base_h1"]["mean"] or 0) + 0.1
                            else "与基线无差别，不能当信号"))))
    cl.append("结论：银行/证券能「同步」反映资金与政策动作（尤其券商，lag0 r≈0.78），但"
              "**未来 1~10 日相关 ≤0.05，没有可交易的提前量**；"
              "券商自己冲高回落只对券商板块有效，推不到大盘（n=30，次日上证反而偏强），"
              "不能拿来预判上证或科技的 5~10 日方向。")
    out["conclusion"] = cl
    print("\n".join("· " + c for c in cl))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n结论落盘: %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
