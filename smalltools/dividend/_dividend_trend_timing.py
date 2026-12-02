# -*- coding: utf-8 -*-
"""「下跌趋势确认后切红利/银行」到底对不对？—— 趋势级实证（2026-10-30）。

用户判断（2026-10-30）：今年这波科技杀跌，早点切银行/高股息才对——银行当时在低位，
科技太热钱都在科技里，「老登有性价比」。§23 只测了「按当日涨跌分桶 + 5 日」，
那是**情绪级**口径；本脚本补**趋势级**口径：下跌趋势确认后，往后 20/60 日谁更强。

三段检验（全部无未来函数，切换日按当日收盘确认、次日持有）：

  A. 下跌趋势确认（两套口径）后，银行组合 / 红利组合 / 创业板 / 上证 的 20、60 日累计收益，
     以及持有期内的最大回撤 → 回答「切红利是抗跌还是错过反弹」。
     口径①价格：上证收盘 < MA20 且 MA20 下行（MA20[i] < MA20[i-5]）
     口径②幅度：上证近 20 日累计 ≤ -5%
     只在「首次进入」时计数（前一天不满足），避免同一段趋势重复统计。

  B. 分年度（含 2026 单列）→ 看今年切银行是不是真的对。

  C. 券商「同日温度计」怎么用：证券组合当日 ≥+3% 时，
     ① 当日收盘买入 ② 次日开盘买入，各自的 5 日收益与胜率；
     对比「任意日次日开盘买入」基线 → 判断「情绪热的时候追高是否被吃掉」。

输出：data/_stats/dividend_trend_timing.json
用法： python smalltools/dividend/_dividend_trend_timing.py
"""
import os
import sys
import json
from datetime import date

import numpy as np

# 2026-12-02：搬到 dividend/ 后产物仍落仓库根 data/_stats。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
OUT = os.path.join(ROOT, "data", "_stats", "dividend_trend_timing.json")
TODAY = date.today().strftime("%Y%m%d")

BANK = ["sh601398", "sh601288", "sh600036", "sh601166", "sh601328"]
DIV = ["sh601088", "sh600900", "sh601857", "sh600028"]
SEC = ["sh600030", "sh601688", "sh601211", "sh512880"]
BENCH = "sh000001"
GROWTH = "sz399006"


def load():
    sys.path.insert(0, HERE)
    from _kline_store import load_store
    store = load_store()
    out = {}
    for code in [BENCH, GROWTH] + BANK + DIV + SEC:
        rec = store.get(code) or {}
        snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
        d = {s["date"]: s for s in snaps if s.get("close")}
        if len(d) > 200:
            out[code] = d
    return out


def single_ret(m, cal):
    out = {}
    for i in range(1, len(cal)):
        a, b = m.get(cal[i - 1]), m.get(cal[i])
        if a and b:
            r = b["close"] / a["close"] - 1
            if -0.3 < r < 0.3:      # 剔除未复权/脏数据跳变
                out[cal[i]] = r * 100
    return out


def combo_ret(s, codes, cal):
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


def fwd_stats(rets, cal, i, h):
    """从 cal[i] 收盘持有到 cal[i+h]：累计收益% + 期间最大回撤%（按日累计净值峰谷）。"""
    nav, peak, mdd, n = 1.0, 1.0, 0.0, 0
    for j in range(i + 1, min(i + 1 + h, len(cal))):
        r = rets.get(cal[j])
        if r is None:
            continue
        nav *= (1 + r / 100.0)
        n += 1
        peak = max(peak, nav)
        mdd = min(mdd, nav / peak - 1)
    if not n:
        return None, None
    return (nav - 1) * 100, mdd * 100


def stats(vals):
    v = [x for x in (vals or []) if x is not None]
    if not v:
        return dict(n=0, mean=None, win=None)
    a = np.asarray(v, float)
    return dict(n=int(len(a)), mean=round(float(a.mean()), 2),
                win=round(float(100.0 * (a > 0).mean()), 1))


def ma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def main():
    s = load()
    if BENCH not in s or GROWTH not in s:
        print("缺基准")
        return 1
    cal = sorted(s[BENCH])
    close = [s[BENCH][d]["close"] for d in cal]
    bank = combo_ret(s, BANK, cal)
    div = combo_ret(s, DIV, cal)
    sec = combo_ret(s, SEC, cal)
    bench = single_ret(s[BENCH], cal)
    growth = single_ret(s[GROWTH], cal)
    m20 = ma(close, 20)
    print("上证 %d 日；银行 %d/%d；红利 %d/%d；证券 %d/%d"
          % (len(cal), sum(1 for c in BANK if c in s), len(BANK),
             sum(1 for c in DIV if c in s), len(DIV),
             sum(1 for c in SEC if c in s), len(SEC)))

    out = dict(ts=TODAY, cmd="python smalltools/dividend/_dividend_trend_timing.py",
               sample=dict(days=len(cal), bench=BENCH, bank=BANK, div=DIV, growth=GROWTH),
               regimes={}, by_year={}, broker_temperature={}, conclusion=[])

    # ── 切换日：下跌趋势首次确认 ──
    def first_days(cond):
        idx = []
        prev = False
        for i in range(30, len(cal) - 1):
            c = cond(i)
            if c and not prev:
                idx.append(i)
            prev = bool(c)
        return idx

    def cond_ma(i):
        return m20[i] is not None and close[i] < m20[i] and (m20[i - 5] is not None and m20[i] < m20[i - 5])

    def cond_drop(i):
        if i < 20 or not close[i - 20]:
            return False
        return (close[i] / close[i - 20] - 1) * 100 <= -5.0

    def cond_style(i):
        """口径③：趋势确认 且 红利/银行自身相对强度已转正（风格已在防御侧）。

        「切红利」在 2026 对、在 2014 亏 45%，差别就在风格方向：
        只有银行相对创业板的 60 日强度 > 0 时切过去才是顺势，否则是逆势抄防守。
        """
        if not cond_ma(i) or i < 60:
            return False
        rb = np.prod([1 + bank.get(cal[j], 0) / 100.0 for j in range(i - 59, i + 1)]) - 1
        rg = np.prod([1 + growth.get(cal[j], 0) / 100.0 for j in range(i - 59, i + 1)]) - 1
        return rb > rg

    for nm, cond in (("趋势确认①价<MA20且MA20下行", cond_ma),
                     ("趋势确认②近20日≤-5%", cond_drop),
                     ("趋势确认③+红利60日强度转正", cond_style)):
        idxs = first_days(cond)
        rec = dict(n=len(idxs))
        print("\n=== %s：切换日 %d 个" % (nm, len(idxs)))
        for h in (20, 60):
            row = {}
            for label, rets in (("上证", bench), ("创业板", growth), ("银行", bank), ("红利", div)):
                rs, ds = [], []
                for i in idxs:
                    r, mdd = fwd_stats(rets, cal, i, h)
                    if r is not None:
                        rs.append(r)
                        ds.append(mdd)
                row[label] = dict(ret=stats(rs), mdd=round(float(np.mean(ds)), 2) if ds else None)
            rec["h%d" % h] = row
            print("  h=%-2d 上证 %+.2f%%(胜%.0f%%,MDD%.1f%%) | 创业板 %+.2f%%(胜%.0f%%,MDD%.1f%%) | "
                  "银行 %+.2f%%(胜%.0f%%,MDD%.1f%%) | 红利 %+.2f%%(胜%.0f%%,MDD%.1f%%)"
                  % (h, row["上证"]["ret"]["mean"], row["上证"]["ret"]["win"], row["上证"]["mdd"],
                     row["创业板"]["ret"]["mean"], row["创业板"]["ret"]["win"], row["创业板"]["mdd"],
                     row["银行"]["ret"]["mean"], row["银行"]["ret"]["win"], row["银行"]["mdd"],
                     row["红利"]["ret"]["mean"], row["红利"]["ret"]["win"], row["红利"]["mdd"]))
        out["regimes"][nm] = rec

    # ── 分年度（用口径①）──
    print("\n=== 分年度（口径①，h=60）")
    idxs = first_days(cond_ma)
    years = {}
    for i in idxs:
        years.setdefault(cal[i][:4], []).append(i)
    for y in sorted(years):
        ii = years[y]
        row = {}
        for label, rets in (("上证", bench), ("创业板", growth), ("银行", bank), ("红利", div)):
            row[label] = stats([fwd_stats(rets, cal, i, 60)[0] for i in ii])
        out["by_year"][y] = row
        print("  %s n=%-2d 上证%+7.2f%% 创业板%+8.2f%% 银行%+7.2f%% 红利%+7.2f%%"
              % (y, len(ii), row["上证"]["mean"] or 0, row["创业板"]["mean"] or 0,
                 row["银行"]["mean"] or 0, row["红利"]["mean"] or 0))

    # ── C. 券商温度计：情绪热时追高 vs 收盘买 ──
    print("\n=== C. 券商 ≥+3%% 当日：收盘买 vs 次日开盘买（持有 5 日）")
    hot = [i for i in range(25, len(cal) - 8) if cal[i] in sec and sec[cal[i]] >= 3.0]
    base = [i for i in range(25, len(cal) - 8)]

    def hold_from_close(rets, i, h=5):
        return fwd_stats(rets, cal, i, h)[0]

    def hold_from_next_open(code, i, h=5):
        m = s.get(code) or {}
        d1 = cal[i + 1] if i + 1 < len(cal) else None
        d2 = cal[i + h + 1] if i + h + 1 < len(cal) else None
        if not (d1 and d2):
            return None
        a, b = m.get(d1), m.get(d2)
        if not (a and b):
            return None
        return (b["close"] / a["open"] - 1) * 100

    rec = dict(n_hot=len(hot))
    for label, code, rets in (("上证", BENCH, bench), ("创业板", GROWTH, growth), ("银行", None, bank)):
        if code:
            hot_open = stats([hold_from_next_open(code, i) for i in hot])
            hot_close = stats([hold_from_close(rets, i) for i in hot])
            for b in (20, 40):
                pass
            base_open = stats([hold_from_next_open(code, i) for i in base])
        else:
            hot_open = None
            hot_close = stats([hold_from_close(rets, i) for i in hot])
            base_open = None
        rec[label] = dict(hot_close=hot_close, hot_next_open=hot_open, base_next_open=base_open)
    out["broker_temperature"] = rec
    for label in ("上证", "创业板", "银行"):
        v = rec[label]
        print("  %-4s 券商热当日收盘买 %+.2f%%(胜%.0f%%,n=%d) | 次日开盘买 %s | 基线次日开盘买 %s"
              % (label, v["hot_close"]["mean"], v["hot_close"]["win"], v["hot_close"]["n"],
                 (("%+.2f%%(胜%.0f%%)" % (v["hot_next_open"]["mean"], v["hot_next_open"]["win"]))
                  if v["hot_next_open"] else "—"),
                 (("%+.2f%%(胜%.0f%%)" % (v["base_next_open"]["mean"], v["base_next_open"]["win"]))
                  if v["base_next_open"] else "—")))

    # ── 结论 ──
    r_ma = out["regimes"]["趋势确认①价<MA20且MA20下行"]
    cl = []
    for h in (20, 60):
        row = r_ma["h%d" % h]
        d_bank = row["银行"]["ret"]["mean"] - row["创业板"]["ret"]["mean"]
        cl.append("趋势确认(MA20口径)后 h=%d：银行 %+.2f%% vs 创业板 %+.2f%% → 差 %+.2fpp；"
                  "回撤 银行%.1f%% vs 创业板%.1f%%"
                  % (h, row["银行"]["ret"]["mean"], row["创业板"]["ret"]["mean"], d_bank,
                     row["银行"]["mdd"], row["创业板"]["mdd"]))
    y26 = (out["by_year"].get("2026") or {})
    if y26:
        cl.append("2026 切换日 n=%d：银行 %+.2f%% vs 创业板 %+.2f%%（60 日）→ 今年切银行%s"
                  % (y26["上证"]["n"], y26["银行"]["mean"], y26["创业板"]["mean"],
                     "是对的" if (y26["银行"]["mean"] or 0) > (y26["创业板"]["mean"] or 0) else "并不占优（注意样本少）"))
    cl.append("结论口径：红利/银行的正确用法 = 「趋势确认后的底仓缓冲」；"
              "趋势未确认（只是单日跌）就切换，等于用科技低点换防守高点（§23：下跌当天抗跌但 5 日无超额）。")
    out["conclusion"] = cl
    print("\n" + "\n".join("· " + c for c in cl))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n结论落盘: %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
