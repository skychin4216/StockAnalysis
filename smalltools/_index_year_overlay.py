# -*- coding: utf-8 -*-
"""上证指数 2008→今「年度走势叠加」图 + 年内剩余时间下跌统计（2026-10-29）。

用户需求：把 2008 年至今的上证指数全部叠加拼成一张图，据此判断今年（2026）还有没有下跌可能。

做法：
  ① 每年一条线：x = 该年第 N 个交易日，y = 相对上年末收盘的涨跌幅% → 所有年份叠在一张图，
     当前年份（2026）用粗红线高亮。
  ② 量化代替"看图感觉"：对每个历史年份取「10 月最后一个交易日」这个锚点，
     记录 锚点YTD / 锚点距年内高点回撤 / 锚点之后（11~12月）最大回撤 / 年末收益，
     再看当前 2026 的锚点落在历史哪个分位 → 给出同分位年份的后续分布。

输出：
  data/reports/index_year_overlay_YYYYMMDD.png
  data/reports/index_year_overlay_YYYYMMDD.md
用法： python smalltools/_index_year_overlay.py
"""
import os
import json
from datetime import date

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT_DIR = os.path.join(ROOT, "data", "reports")
TODAY = date.today().strftime("%Y%m%d")

# ── 中文字体 ──
for _f in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc"):
    if os.path.isfile(_f):
        try:
            font_manager.fontManager.addfont(_f)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=_f).get_name()
            break
        except Exception:
            pass
plt.rcParams["axes.unicode_minus"] = False


def load_sh():
    """优先走 _kline_store.load_store()（pickle 二级缓存：热启 ~0.2s），避免每天重解 250MB JSON。"""
    try:
        import sys
        _here = os.path.dirname(os.path.abspath(__file__))
        if _here not in sys.path:
            sys.path.insert(0, _here)
        from _kline_store import load_store
        d = load_store()
    except Exception:  # noqa: BLE001
        d = json.load(open(STORE, encoding="utf-8"))
    snaps = d["sh000001"]["snaps"]
    snaps = sorted(snaps, key=lambda s: s["date"])
    return [(s["date"], float(s["close"])) for s in snaps if s.get("close")]


def by_year(series):
    """{year: [(idx, date, close)]}，idx 为该年第几个交易日。"""
    out = {}
    for i, (dt, c) in enumerate(series):
        y = int(dt[:4])
        out.setdefault(y, []).append((len(out.get(y, [])), dt, c))
    return out


def main():
    series = load_sh()
    years = by_year(series)
    all_years = sorted(years.keys())
    cur_year = all_years[-1]
    # 上年末收盘（当年第一条线以它为基准）
    base_of = {}
    for y in all_years:
        prev = years.get(y - 1)
        base_of[y] = prev[-1][2] if prev else years[y][0][2]

    os.makedirs(OUT_DIR, exist_ok=True)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5, 7.2))

    # ── 左图：年度叠加 ──
    for y in all_years:
        pts = years[y]
        xs = [p[0] for p in pts]
        ys = [(p[2] / base_of[y] - 1) * 100 for p in pts]
        if y == cur_year:
            ax1.plot(xs, ys, color="#D32F2F", lw=2.6, zorder=5, label=f"{y}（当前）")
            ax1.scatter([xs[-1]], [ys[-1]], color="#D32F2F", s=26, zorder=6)
            ax1.annotate(f"{ys[-1]:+.1f}%", (xs[-1], ys[-1]), textcoords="offset points",
                         xytext=(-8, 8), color="#D32F2F", fontsize=9, ha="right")
        else:
            ax1.plot(xs, ys, color="#9E9E9E", lw=0.8, alpha=0.55, zorder=2)
    ax1.axhline(0, color="#616161", lw=0.9, ls="--")
    ax1.set_title(f"上证指数 {all_years[0]}~{cur_year} 年度走势叠加（相对上年末收盘）", fontsize=12)
    ax1.set_xlabel("年内第 N 个交易日")
    ax1.set_ylabel("相对上年末涨跌幅 %")
    ax1.grid(alpha=0.25)
    ax1.legend(loc="upper left", fontsize=9)
    ax1.text(0.99, 0.02, "灰=2008~%d 各年  红=%d" % (cur_year - 1, cur_year),
             transform=ax1.transAxes, ha="right", fontsize=8, color="#757575")

    # ── 右图锚点统计 ──
    rows = []
    for y in all_years:
        pts = years[y]
        base = base_of[y]
        # 锚点 = 10 月最后一个交易日（不足则取最后一个）
        oct_pts = [p for p in pts if p[1][:7].startswith(f"{y}-10")]
        if oct_pts:
            anchor_i = oct_pts[-1][0]
        else:
            # 用最后一条（当年尚未到10月）
            anchor_i = pts[-1][0]
        anchor_close = pts[anchor_i][2]
        ytd = (anchor_close / base - 1) * 100
        hi = max(p[2] for p in pts[:anchor_i + 1])
        dd = (anchor_close / hi - 1) * 100          # 距年内高点回撤（负）
        rest = pts[anchor_i + 1:]
        if rest:
            rest_min = (min(p[2] for p in rest) / anchor_close - 1) * 100
            rest_end = (rest[-1][2] / anchor_close - 1) * 100
        else:
            rest_min = rest_end = float("nan")
        rows.append(dict(year=y, ytd=ytd, dd=dd, rest_min=rest_min, rest_end=rest_end,
                         is_partial=not rest))

    done = [r for r in rows if not r["is_partial"]]
    cur = [r for r in rows if r["is_partial"]]
    cur = cur[0] if cur else None

    if done:
        xs = [r["dd"] for r in done]
        ys = [r["rest_min"] for r in done]
        ax2.scatter(xs, ys, s=42, color="#1565C0", label="历史年份（10月末锚点）")
        for r in done:
            ax2.annotate(str(r["year"]), (r["dd"], r["rest_min"]), fontsize=7,
                         textcoords="offset points", xytext=(3, 3), color="#555")
        if cur:
            ax2.scatter([cur["dd"]], [0], s=110, marker="*", color="#D32F2F",
                        label=f"{cur['year']} 当前位置（当年未走完）", zorder=6)
            ax2.axvline(cur["dd"], color="#D32F2F", lw=0.8, ls=":")
        ax2.axhline(0, color="#616161", lw=0.9, ls="--")
        ax2.set_title("10 月末「距年内高点回撤」→ 11~12 月最深回撤（%）", fontsize=12)
        ax2.set_xlabel("10 月末距年内高点回撤 %（越左=回撤越深）")
        ax2.set_ylabel("锚点之后最深回撤 %")
        ax2.grid(alpha=0.25)
        ax2.legend(fontsize=9)

    png = os.path.join(OUT_DIR, f"index_year_overlay_{TODAY}.png")
    fig.tight_layout()
    fig.savefig(png, dpi=130)
    print("图:", png)

    # ── 文本结论 ──
    lines = []
    lines.append(f"# 上证指数 {all_years[0]}~{cur_year} 年度叠加 + 年内剩余时间统计（{TODAY}）\n")
    lines.append("## 一、历史锚点表（10月末位置 → 年末表现）\n")
    lines.append("| 年份 | 10月末YTD% | 距年内高回撤% | 之后最深回撤% | 年末收益% |")
    lines.append("|---|---|---|---|---|")
    for r in rows:
        tag = "（未走完）" if r["is_partial"] else ""
        lines.append("| %d%s | %+.1f | %.1f | %s | %s |" % (
            r["year"], tag, r["ytd"], r["dd"],
            "—" if r["is_partial"] else "%+.1f" % r["rest_min"],
            "—" if r["is_partial"] else "%+.1f" % r["rest_end"]))

    if cur and done:
        lines.append("\n## 二、2026 当前位置与历史对照\n")
        lines.append(f"- 2026 截至最新：YTD **{cur['ytd']:+.1f}%**，距年内高点 **{cur['dd']:.1f}%**")
        # 按回撤分位找相似年份（回撤幅度 ±5pp）
        near = sorted(done, key=lambda r: abs(r["dd"] - cur["dd"]))[:5]
        lines.append("- 回撤幅度最接近的 5 个历史年份（10月末锚点）：")
        for r in near:
            lines.append("  - %d：锚点回撤 %.1f%% → 之后最深 %+.1f%%，年末 %+.1f%%（YTD %+.1f%%）"
                         % (r["year"], r["dd"], r["rest_min"], r["rest_end"], r["ytd"]))
        # 同 YTD 区间年份
        near_ytd = [r for r in done if abs(r["ytd"] - cur["ytd"]) <= 12]
        if near_ytd:
            down = sum(1 for r in near_ytd if r["rest_min"] < -3)
            lines.append("- YTD 落在 ±12pp 内的年份共 %d 个，其中 %d 个在最后两个月出现过 **>3%%** 的进一步回撤"
                         "（%.0f%%）；这些年份之后最深回撤中位数 %.1f%%，年末收益中位数 %+.1f%%。"
                         % (len(near_ytd), down, 100.0 * down / len(near_ytd),
                            sorted(r["rest_min"] for r in near_ytd)[len(near_ytd) // 2],
                            sorted(r["rest_end"] for r in near_ytd)[len(near_ytd) // 2]))
        all_down = sum(1 for r in done if r["rest_min"] < -3)
        lines.append("- 全样本基线：%d 个完整年份中 %d 个（%.0f%%）在 11~12 月出现过 >3%% 的下跌，"
                     "最深回撤中位数 %.1f%%。→ 年末两个月「再挖一次坑」是常态，不是异常。"
                     % (len(done), all_down, 100.0 * all_down / len(done),
                        sorted(r["rest_min"] for r in done)[len(done) // 2]))

    md = os.path.join(OUT_DIR, f"index_year_overlay_{TODAY}.md")
    open(md, "w", encoding="utf-8").write("\n".join(lines))
    print("报告:", md)
    print("\n".join(lines[-14:]))
    return {"png": png, "md": md, "text": summary_text(cur, done),
            "cur": cur, "done": done, "rows": rows}


def summary_text(cur, done):
    """推送用短摘要（图片正文；微信/QQ/邮件同源，不塞长表格）。"""
    out = []
    if cur:
        out.append("当前 %d：YTD %+.1f%%，距年内高点 %.1f%%" % (cur["year"], cur["ytd"], cur["dd"]))
        near = sorted(done, key=lambda r: abs(r["dd"] - cur["dd"]))[:5]
        if near:
            mins = sorted(r["rest_min"] for r in near)
            ends = sorted(r["rest_end"] for r in near)
            out.append("回撤最接近的 5 年（%s）：之后最深回撤中位 %.1f%%，年末收益中位 %+.1f%%"
                       % ("/".join(str(r["year"]) for r in near),
                          mins[len(mins) // 2], ends[len(ends) // 2]))
    if done:
        down = sum(1 for r in done if r["rest_min"] < -3)
        mids = sorted(r["rest_min"] for r in done)
        out.append("全样本 %d 年：%d 年（%.0f%%）在 11~12 月出现过 >3%% 的下跌，最深回撤中位 %.1f%%"
                   % (len(done), down, 100.0 * down / len(done), mids[len(mids) // 2]))
    out.append("→ 年末两个月「再挖一次坑」是常态，不是异常；完整表见 data/reports/index_year_overlay_%s.md" % TODAY)
    return "\n".join(out)


if __name__ == "__main__":
    main()
