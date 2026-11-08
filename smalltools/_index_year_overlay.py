# -*- coding: utf-8 -*-
"""上证指数 2008→今「年度走势叠加」图 + 年内剩余时间下跌统计 + 相似年份匹配（2026-10-30 增强版）。

2026-10-30 用户需求：
  ① 每条年的线要看得清、并且标出是哪一年；
  ② 判断今年走势「最像」历史上哪一年，用那一年之后怎么走做参照；
  ③ 保留原来的「10月末锚点 → 11~12月最深回撤」分位统计。

做法：
  ① 每年一条线：x = 该年第 N 个交易日，y = 相对上年末收盘的涨跌幅%；
     每年一个独立颜色 + 线尾直接标注年份（白描边保证压在别的线上也读得出）；
     当前年份（2026）粗红线 + 今天位置竖虚线 + 历史中位数路径（黑虚线）。
  ② 相似年份：以「日收益率序列」做皮尔逊相关（对齐到同一「年内第 N 个交易日」），
     同时算路径 RMS（相对上年末的 % 偏差），按相关降序取前 5；
     前 3 名把「今天之后到年末」的路径画成彩色虚线（幽灵线），直接对照今年往后大概率怎么走。
  ③ 量化锚点统计（原逻辑保留）：10 月最后一个交易日 → 11~12 月最深回撤 / 年末收益。

输出：
  data/reports/index_year_overlay_YYYYMMDD.png
  data/reports/index_year_overlay_YYYYMMDD.md
用法： python smalltools/_index_year_overlay.py
"""
import os
import json
from datetime import date

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib import font_manager

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT_DIR = os.path.join(ROOT, "data", "reports")
STATS_DIR = os.path.join(ROOT, "data", "_stats")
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
    for dt, c in series:
        y = int(dt[:4])
        out.setdefault(y, []).append((len(out.get(y, [])), dt, c))
    return out


def similarity(closes, base_of, all_years, cur_year):
    """今年 vs 各历史年：日收益相关 + 路径 RMS + 今年位置之后的剩余走势。"""
    cur_c = np.array(closes[cur_year], dtype=float)
    L = len(cur_c)
    if L < 30:
        return []
    cur_r = np.diff(cur_c) / cur_c[:-1]
    cur_path = (cur_c / base_of[cur_year] - 1) * 100
    out = []
    for y in all_years:
        if y == cur_year:
            continue
        hc = np.array(closes[y], dtype=float)
        if len(hc) < L + 1:          # 需要至少覆盖今年走过的同样天数
            continue
        hr = np.diff(hc[:L + 1]) / hc[:L]
        m = min(len(cur_r), len(hr))
        a, b = cur_r[:m], hr[:m]
        if a.std() < 1e-9 or b.std() < 1e-9:
            continue
        corr = float(np.corrcoef(a, b)[0, 1])          # 日收益相关（节奏，常年≈0，仅作参考）
        hpath = (hc[:L] / base_of[y] - 1) * 100
        rms = float(np.sqrt(np.mean((cur_path - hpath) ** 2)))
        # 主判据：累计路径相关（形状相似度）。日收益相关常年≈0 无区分力，形状相关才对得上"走势像不像"。
        corr_path = (float(np.corrcoef(cur_path, hpath)[0, 1])
                     if cur_path.std() > 1e-9 and hpath.std() > 1e-9 else 0.0)
        # 近 60 个交易日形状相关（看"当下节奏"是否也一致）
        k = min(60, L)
        corr_60 = (float(np.corrcoef(cur_path[-k:], hpath[-k:])[0, 1])
                   if k > 10 and cur_path[-k:].std() > 1e-9 and hpath[-k:].std() > 1e-9 else 0.0)
        rest = hc[L:]
        if len(rest):
            anchor = hc[L - 1]
            fwd_end = (rest[-1] / anchor - 1) * 100
            fwd_min = (rest.min() / anchor - 1) * 100
            fwd_max = (rest.max() / anchor - 1) * 100
        else:
            fwd_end = fwd_min = fwd_max = float("nan")
        # 综合分：形状相关 - 0.01×路径RMS（10pp 偏差≈扣 0.10 相关）。
        # 只按相关排会把 2008 这种"一路向下所以形状像"但差 40pp 的年份排进前三，必须加 RMS 惩罚。
        score = corr_path - 0.01 * rms
        out.append(dict(year=y, corr=corr, corr_path=corr_path, corr_60=corr_60,
                        rms=rms, score=score, rest_n=len(rest),
                        fwd_end=fwd_end, fwd_min=fwd_min, fwd_max=fwd_max,
                        full_ytd=(hc[-1] / base_of[y] - 1) * 100))
    out.sort(key=lambda r: -r["score"])
    return out


def main():
    series = load_sh()
    years = by_year(series)
    all_years = sorted(years.keys())
    cur_year = all_years[-1]
    base_of, closes = {}, {}
    for y in all_years:
        prev = years.get(y - 1)
        base_of[y] = prev[-1][2] if prev else years[y][0][2]
        closes[y] = [p[2] for p in years[y]]

    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(STATS_DIR, exist_ok=True)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16.2, 7.6))

    # ── 左图：年度叠加（每年独立颜色 + 线尾年份标注）──
    pal = list(plt.get_cmap("tab20").colors) + list(plt.get_cmap("tab20b").colors)
    color_of = {y: pal[i % len(pal)] for i, y in enumerate(all_years)}
    ytd = {y: [(p[2] / base_of[y] - 1) * 100 for p in years[y]] for y in all_years}
    cur_i = len(ytd[cur_year]) - 1

    # 历史中位数路径（先把各年对齐到同一「第 N 个交易日」）
    min_len = min(len(ytd[y]) for y in all_years if y != cur_year)
    med = np.median(np.array([ytd[y][:min_len] for y in all_years if y != cur_year]), axis=0)
    ax1.plot(range(min_len), med, color="#212121", lw=1.3, ls="--", alpha=0.85,
             zorder=3, label="历史中位数路径")

    sims = similarity(closes, base_of, all_years, cur_year)
    top3 = [r for r in sims if r["rest_n"] > 0][:3]

    for y in all_years:
        if y == cur_year:
            continue
        ax1.plot(range(len(ytd[y])), ytd[y], color=color_of[y], lw=1.25, alpha=0.9, zorder=2)

    # 相似年份的「今天之后」路径（幽灵线，画在最上层但仍半透明）
    for r in top3:
        y = r["year"]
        seq = ytd[y]
        ax1.plot(range(cur_i, len(seq)), seq[cur_i:], color=color_of[y], lw=1.8, ls=(0, (4, 2)),
                 alpha=0.95, zorder=6,
                 label="%d 之后（→年末 %+.0f%%）" % (y, r["fwd_end"]))
        ax1.scatter([len(seq) - 1], [seq[-1]], color=color_of[y], s=22, zorder=7)
        ax1.annotate("%d" % y, (len(seq) - 1, seq[-1]), textcoords="offset points",
                     xytext=(5, 0), fontsize=8, color=color_of[y], va="center", fontweight="bold",
                     path_effects=[pe.withStroke(linewidth=2.4, foreground="white")])

    # 今年
    ax1.plot(range(len(ytd[cur_year])), ytd[cur_year], color="#D32F2F", lw=3.0, zorder=8,
             label="%d（当前）" % cur_year)
    ax1.scatter([cur_i], [ytd[cur_year][cur_i]], color="#D32F2F", s=34, zorder=9)
    ax1.annotate("%d  %+.1f%%" % (cur_year, ytd[cur_year][cur_i]), (cur_i, ytd[cur_year][cur_i]),
                 textcoords="offset points", xytext=(-8, 10), color="#D32F2F", fontsize=10,
                 ha="right", fontweight="bold")
    ax1.axvline(cur_i, color="#D32F2F", lw=0.9, ls=":", zorder=1)
    ax1.text(cur_i + 1, ax1.get_ylim()[0], " 今天(第%d个交易日)" % (cur_i + 1),
             fontsize=7.5, color="#D32F2F", va="bottom")

    # 每年线尾的年份标注（按 y 排序后做最小间距去重叠，白描边保证可读）
    labs = sorted([(y, len(ytd[y]) - 1, ytd[y][-1]) for y in all_years if y != cur_year], key=lambda t: t[2])
    span = max(ytd[y][-1] for y in all_years) - min(ytd[y][-1] for y in all_years)
    gap = max(span * 0.032, 1.2)
    placed = []
    for y, xi, yv in labs:
        yy = yv
        for pv in placed:
            if abs(yy - pv) < gap:
                yy = pv + gap
        placed.append(yy)
        ax1.annotate(str(y), (xi, yv), xytext=(xi + 2.5, yy), textcoords="data",
                     fontsize=8, color=color_of[y], va="center", fontweight="bold",
                     path_effects=[pe.withStroke(linewidth=2.4, foreground="white")],
                     arrowprops=dict(arrowstyle="-", color=color_of[y], lw=0.5, alpha=0.6,
                                     shrinkA=0, shrinkB=2))

    ax1.axhline(0, color="#616161", lw=0.9, ls="--")
    ax1.set_title("上证指数 %d~%d 年度走势叠加（相对上年末收盘）· 每年一条线+年份标注" % (all_years[0], cur_year),
                  fontsize=12)
    ax1.set_xlabel("年内第 N 个交易日")
    ax1.set_ylabel("相对上年末涨跌幅 %")
    ax1.grid(alpha=0.22)
    ax1.legend(loc="upper left", fontsize=8, ncol=2, framealpha=0.9)

    # ── 右图锚点统计（原逻辑）──
    rows = []
    for y in all_years:
        pts = years[y]
        base = base_of[y]
        oct_pts = [p for p in pts if p[1][:7].startswith("%d-10" % y)]
        anchor_i = oct_pts[-1][0] if oct_pts else pts[-1][0]
        anchor_close = pts[anchor_i][2]
        ytd_v = (anchor_close / base - 1) * 100
        hi = max(p[2] for p in pts[:anchor_i + 1])
        dd = (anchor_close / hi - 1) * 100
        rest = pts[anchor_i + 1:]
        if rest:
            rest_min = (min(p[2] for p in rest) / anchor_close - 1) * 100
            rest_end = (rest[-1][2] / anchor_close - 1) * 100
        else:
            rest_min = rest_end = float("nan")
        rows.append(dict(year=y, ytd=ytd_v, dd=dd, rest_min=rest_min, rest_end=rest_end,
                         is_partial=not rest))

    done = [r for r in rows if not r["is_partial"]]
    cur = next((r for r in rows if r["is_partial"]), None)

    if done:
        ax2.scatter([r["dd"] for r in done], [r["rest_min"] for r in done], s=42,
                    color="#1565C0", label="历史年份（10月末锚点）")
        for r in done:
            ax2.annotate(str(r["year"]), (r["dd"], r["rest_min"]), fontsize=7,
                         textcoords="offset points", xytext=(3, 3), color="#555")
        if cur:
            ax2.scatter([cur["dd"]], [0], s=130, marker="*", color="#D32F2F",
                        label="%d 当前位置（当年未走完）" % cur["year"], zorder=6)
            ax2.axvline(cur["dd"], color="#D32F2F", lw=0.8, ls=":")
        ax2.axhline(0, color="#616161", lw=0.9, ls="--")
        ax2.set_title("10 月末「距年内高点回撤」→ 11~12 月最深回撤（%）", fontsize=12)
        ax2.set_xlabel("10 月末距年内高点回撤 %（越左=回撤越深）")
        ax2.set_ylabel("锚点之后最深回撤 %")
        ax2.grid(alpha=0.25)
        ax2.legend(fontsize=9)

    png = os.path.join(OUT_DIR, "index_year_overlay_%s.png" % TODAY)
    fig.tight_layout()
    fig.savefig(png, dpi=130)
    plt.close(fig)
    print("图:", png)

    # ── 文本结论 ──
    lines = []
    lines.append("# 上证指数 %d~%d 年度叠加 + 相似年份 + 年内剩余时间统计（%s）\n"
                 % (all_years[0], cur_year, TODAY))
    lines.append("## 一、历史锚点表（10月末位置 → 年末表现）\n")
    lines.append("| 年份 | 10月末YTD% | 距年内高回撤% | 之后最深回撤% | 年末收益% |")
    lines.append("|---|---|---|---|---|")
    for r in rows:
        tag = "（未走完）" if r["is_partial"] else ""
        lines.append("| %d%s | %+.1f | %.1f | %s | %s |" % (
            r["year"], tag, r["ytd"], r["dd"],
            "—" if r["is_partial"] else "%+.1f" % r["rest_min"],
            "—" if r["is_partial"] else "%+.1f" % r["rest_end"]))

    if sims:
        lines.append("\n## 二、今年（%d）最像哪一年（前 5）\n" % cur_year)
        lines.append("口径：把「年内第 N 个交易日的日收益率」对齐后算皮尔逊相关；"
                     "RMS = 两条累计路径（相对上年末 %%）的均方根偏差；"
                     "「之后」= 从今天位置（第 %d 个交易日）到该年年末。" % (cur_i + 1))
        lines.append("\n| 年份 | 综合分 | 形状相关 | 近60日相关 | 日收益相关 | 路径RMS(pp) | 之后到年末 | 之后最深 | 之后最高 | 该年全年 |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in sims[:5]:
            lines.append("| %d | %.3f | %.3f | %.3f | %+.2f | %.1f | %s | %s | %s | %+.1f%% |" % (
                r["year"], r["score"], r["corr_path"], r["corr_60"], r["corr"], r["rms"],
                "—" if r["rest_n"] == 0 else "%+.1f%%" % r["fwd_end"],
                "—" if r["rest_n"] == 0 else "%+.1f%%" % r["fwd_min"],
                "—" if r["rest_n"] == 0 else "%+.1f%%" % r["fwd_max"],
                r["full_ytd"]))
        best = sims[0]
        if best["rest_n"]:
            lines.append("\n**结论**：%d 与 %d 最像（综合分 %.3f＝形状相关 %.3f − 0.01×RMS %.1fpp；近60日相关 %.3f）；"
                         "该年从「今天这个位置」到年末 **%+.1f%%**（期间最深 %.1f%%、最高 %+.1f%%）。"
                         % (cur_year, best["year"], best["score"], best["corr_path"], best["rms"],
                            best["corr_60"], best["fwd_end"], best["fwd_min"], best["fwd_max"]))
            lines.append("\n> 日收益相关那一列常年 ≈0（隔日方向近随机，本项目已多次验证），"
                         "所以判「像不像」用**累计路径相关**（形状），日收益相关只当节奏参考。")
        lines.append("\n> 注意：相关只衡量「节奏形状」，不代表同幅同向；样本仅 %d 个年份，"
                     "相似年份是**参照分布**，不是预测。" % len(sims))

    if cur and done:
        lines.append("\n## 三、年内剩余时间（11~12 月）下跌概率\n")
        lines.append("- %d 截至最新：YTD **%+.1f%%**，距年内高点 **%.1f%%**"
                     % (cur["year"], cur["ytd"], cur["dd"]))
        near = sorted(done, key=lambda r: abs(r["dd"] - cur["dd"]))[:5]
        lines.append("- 回撤幅度最接近的 5 个历史年份（10月末锚点）：")
        for r in near:
            lines.append("  - %d：锚点回撤 %.1f%% → 之后最深 %+.1f%%，年末 %+.1f%%（YTD %+.1f%%）"
                         % (r["year"], r["dd"], r["rest_min"], r["rest_end"], r["ytd"]))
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

    md = os.path.join(OUT_DIR, "index_year_overlay_%s.md" % TODAY)
    open(md, "w", encoding="utf-8").write("\n".join(lines))
    print("报告:", md)
    print("\n".join(lines[-16:]))

    # ── 机器可读副本（stats-knowledge-base 规范）──
    try:
        payload = dict(ts=TODAY, name="index_year_overlay",
                       cmd="python smalltools/_index_year_overlay.py",
                       n=len(done), cur=cur, rows=rows, similar=sims[:5],
                       conclusion=(summary_text(cur, done, sims)))
        open(os.path.join(STATS_DIR, "index_year_overlay.json"), "w", encoding="utf-8").write(
            json.dumps(payload, ensure_ascii=False, indent=1, default=float))
    except Exception as e:  # noqa: BLE001
        print("stats json 写入失败:", e)

    return {"png": png, "md": md, "text": summary_text(cur, done, sims),
            "cur": cur, "done": done, "rows": rows, "similar": sims}


def summary_text(cur, done, sims=None):
    """推送用短摘要（图片正文；微信/QQ/邮件同源，不塞长表格）。"""
    out = []
    if cur:
        out.append("当前 %d：YTD %+.1f%%，距年内高点 %.1f%%" % (cur["year"], cur["ytd"], cur["dd"]))
    if sims:
        best = sims[0]
        if best.get("rest_n"):
            out.append("最像 %d（形状相关 %.2f，近60日 %.2f）：该年从这里到年末 %+.1f%%，期间最深 %.1f%%"
                       % (best["year"], best["corr_path"], best["corr_60"],
                          best["fwd_end"], best["fwd_min"]))
        else:
            out.append("最像 %d（形状相关 %.2f）" % (best["year"], best["corr_path"]))
        nxt = [r for r in sims[1:4] if r.get("rest_n")]
        if nxt:
            out.append("次相似：%s（之后到年末 %s）"
                       % ("/".join(str(r["year"]) for r in nxt),
                          " ".join("%+.0f%%" % r["fwd_end"] for r in nxt)))
    if done:
        down = sum(1 for r in done if r["rest_min"] < -3)
        mids = sorted(r["rest_min"] for r in done)
        out.append("全样本 %d 年：%d 年（%.0f%%）在 11~12 月出现过 >3%% 的下跌，最深回撤中位 %.1f%%"
                   % (len(done), down, 100.0 * down / len(done), mids[len(mids) // 2]))
    out.append("→ 年末两个月「再挖一次坑」是常态；完整表见 data/reports/index_year_overlay_%s.md" % TODAY)
    return "\n".join(out)


if __name__ == "__main__":
    main()
