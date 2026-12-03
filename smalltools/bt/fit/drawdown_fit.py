"""## 兖矿能源 sh600188 回撤拟合（2020 起）

回答的问题：「从当前价位起，历史上兖矿一般回调多深、多久？」
→ 用于判断"大幅回调洗盘"的空间有多大。

### ⚠️ 必须先处理前复权陷阱
market_data.db 的 kline 是**前复权**。兖矿累计分红巨大，会把早年价格减成负数：
    2020-07-07 → -1.232   2018-06-08 → -0.16
而 `回撤 = 价/峰 - 1` 一旦碰到负/极小的分母，算出的百分比就失效
（这正是之前统计里出现「股息率 -54%、涨幅 +1811%」的原因）。
本脚本因此**先按 src 挑选全为正的干净序列**，再算回撤；若所有 src 都脏，
则退化为只取价格 > MIN_PX 的区间，并在报告里显式声明该区间起点。

用法：  python smalltools/drawdown_fit.py [--since 2020-01-01] [--code sh600188]
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import os
import sqlite3
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = _ROOT
DB = os.path.join(ROOT, "data", "market_data.db")
MIN_PX = 1.0          # 低于此值认为前复权已失真，不参与统计


def load(code, since):
    """→ ([(date, close)], src标签)。挑 src：2020后全为正、且样本最多。"""
    c = sqlite3.connect(DB)
    srcs = [r[0] for r in c.execute(
        "SELECT DISTINCT src FROM kline WHERE secid=?", (code,))]
    best = None
    for s in srcs:
        rows = c.execute(
            "SELECT date, close FROM kline WHERE secid=? AND src=? "
            "AND date>=? AND close IS NOT NULL ORDER BY date",
            (code, s, since)).fetchall()
        if not rows:
            continue
        neg = [d for d, cl in rows if cl is not None and cl <= 0]
        ok = [(d, cl) for d, cl in rows if cl is not None and cl > MIN_PX]
        # ⚠ 不能把「全为正」排在「样本多」前面：那样会选中只覆盖最近几天的短序列
        # （曾因此选到只有 16 条的 tencent0）。应优先取**可用样本最多**的序列，
        # 再在下游剔除失真段。
        score = len(ok)
        if best is None or score > best[0]:
            best = (score, s, rows, len(neg))
    c.close()
    return best


def episodes(series):
    """series=[(date,close)] → 回撤事件 [(起点日,最低日,终点/峰价,谷价,深度%,历时天)]。
    定义：从阶段高点回落，直到价格重新超过该高点为止，算一个完整回调事件。"""
    out = []
    peak_d, peak = series[0]
    trough_d, trough = series[0], series[0][1]
    started = False
    for d, cl in series[1:]:
        if cl >= peak:
            if started:
                # 创新高 → 上一轮回调结束（以不低于峰价计）
                dd = (trough / peak - 1) * 100
                span = _days(peak_d, trough_d)
                out.append((peak_d, trough_d, span, peak, trough, dd))
                started = False
            peak_d, peak = d, cl
            trough_d, trough = d, cl
        else:
            if cl < trough:
                trough_d, trough = d, cl
            started = True
    if started:                      # 尚未收复的、正在进行中的回调
        dd = (trough / peak - 1) * 100
        out.append((peak_d, trough_d, _days(peak_d, trough_d),
                    peak, trough, dd))
        out[-1] = out[-1] + ("(进行中)",)
    return out


def _days(a, b):
    from datetime import date
    ya, ma, da = map(int, a.split("-"))
    yb, mb, db = map(int, b.split("-"))
    return abs((date(yb, mb, db) - date(ya, ma, da)).days)


def q(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    i = min(int(len(s) * p), len(s) - 1)
    return round(s[i], 2)


def main():
    since = "2020-01-01"
    code = "sh600188"
    for i, a in enumerate(sys.argv):
        if a == "--since":
            since = sys.argv[i + 1]
        if a == "--code":
            code = sys.argv[i + 1]

    r = load(code, since)
    if not r:
        print("无数据"); return 1
    _, src, rows, neg = r
    rows = [(d, cl) for d, cl in rows if cl is not None]
    print("标的 %s   src=%s   原始样本 %d 条（起 %s）  其中<=0: %d 条"
          % (code, src, len(rows), rows[0][0], neg))

    clean = [(d, cl) for d, cl in rows if cl > MIN_PX]
    if len(clean) < len(rows):
        print("⚠ 前复权失真：剔除 %d 条价格<=%s 的记录，"
              "统计起点顺延至 %s" % (len(rows) - len(clean), MIN_PX, clean[0][0]))
    if not clean:
        print("干净样本为空，退出"); return 1

    eps = episodes(clean)
    eps = [e for e in eps if e[5] < -1.0]        # 只看有意义的下跌（>1%）
    depths = [-e[5] for e in eps]
    spans = [e[2] for e in eps]

    print("\n共识别回调事件 %d 次（自 %s 起，跌幅 >1%%）" % (len(eps), clean[0][0]))
    print("\n── 回调深度分布（%）──")
    print("   最小 %.2f   25分位 %s   中位 %s   75分位 %s   最大 %.2f   均值 %.2f"
          % (min(depths), q(depths, .25), q(depths, .5), q(depths, .75),
             max(depths), sum(depths) / len(depths)))
    print("\n── 回调到'谷底'耗时（天）──")
    print("   中位 %s   75分位 %s   最长 %s" % (q(spans, .5), q(spans, .75), max(spans)))

    for thr in (5, 10, 15, 20, 30):
        n = sum(1 for d in depths if d >= thr)
        print("   跌≥%2d%% 的次数: %2d   (占 %.0f%%)"
              % (thr, n, n / len(depths) * 100))

    print("\n── 各年度最大回撤 ──")
    byyear = {}
    for e in eps:
        y = e[0][:4]
        byyear[y] = max(byyear.get(y, 0), -e[5])
    for y in sorted(byyear):
        yr = [(d, cl) for d, cl in clean if d.startswith(y)]
        hi = max(cl for _, cl in yr); lo = min(cl for _, cl in yr)
        print("   %s  年内最大回撤 %6.2f%%   区间价 %.2f→%.2f"
              % (y, byyear[y], hi, lo))

    cur_d, cur = clean[-1]
    print("\n── 按历史分布推算「从当前价再回调」的空间 ──")
    print("   当前：%s 收盘 %.2f" % (cur_d, cur))
    for p, tag in ((.25, "25分位(浅)"), (.5, "中位(常见)"), (.75, "75分位(深)"),
                   (1.0, "历史最深")):
        dd = max(depths) if p == 1.0 else q(depths, p)
        if dd is None:
            continue
        print("   %-12s 回调 %5.2f%%  →  %.2f" % (tag, dd, cur * (1 - dd / 100)))

    print("\n── 最近 6 次回调明细 ──")
    for e in eps[-6:]:
        tail = e[6] if len(e) > 6 else ""
        print("   %s→%s  历时%3d天  %.2f→%.2f  深%6.2f%% %s"
              % (e[0], e[1], e[2], e[3], e[4], e[5], tail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
