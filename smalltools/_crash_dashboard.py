# -*- coding: utf-8 -*-
"""大跌后的「市场观点」四联图 + 抄底纪律判定（2026-11-01）。

参考素材：`E:\\Android\\思路\\1101+大跌后的思路.pdf` 的「1.市场观点」前 4 张图
 ① 创业板/科创50：历次大跌路径 vs 本轮（自由落体交易日，相对高点跌幅%）
 ② 下山速度对比（本轮 vs 历史：跌到 -30%/-45% 各用多少交易日）
 ③ 创业板回撤分位（当前回撤在历史回撤分布中的位置）
 ④ 科创50 回撤分位

⚠️ 差异说明（诚实标注）：PDF 的 ③④ 用的是**滚动 PE(TTM) 历史分位**，
本地没有指数 PE 历史（东财指数 PE 接口在本机不可达），所以这里用
「**回撤分位**（drawdown 序列分位）」替代，并在图上明确写出；
另外取一份「全 A 个股 PE 中位数（当前值）」作估值侧参考（来自 data/_em_perf_*.json）。

除图之外还给一段可直接贴进盘前/收盘总结的「市场观点」文字：
内忧（跌幅/速度分位 + 估值） / 抄底纪律（3 天不新低） / 仓位建议 / 企稳后怎么做。

用法：
  python smalltools/_crash_dashboard.py                 # 出图 + 文本
  python smalltools/_crash_dashboard.py --no-chart      # 只出文本
输出：
  data/reports/crash_dashboard_YYYYMMDD.png / .md
"""
import os
import sys
import json
import glob
import argparse

import numpy as np
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
from _kline_store import load_store  # noqa: E402

OUT_DIR = os.path.join(ROOT, "data", "reports")
TODAY = date.today().strftime("%Y%m%d")

# 指数：创业板（2010 起）/ 科创50（2019 起）/ 上证（2008 起）
TARGET = [("sz399006", "创业板"), ("sh000688", "科创50"), ("sh000001", "上证")]

MIN_DROP = 20.0        # 大跌段最小回撤（%）
MIN_DAYS = 12          # 大跌段最小交易日数
MAX_X = 300            # 路径图横轴上限（相对高点交易日）


def _font():
    from matplotlib import font_manager
    for f in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
        if os.path.isfile(f):
            try:
                font_manager.fontManager.addfont(f)
                return os.path.splitext(os.path.basename(f))[0]
            except Exception:  # noqa: BLE001
                pass
    return None


def series_of(cache, code):
    snaps = (cache.get(code) or {}).get("snaps") or []
    return [s["date"] for s in snaps], np.array([s["close"] for s in snaps], float)


def crash_segments(dates, cl, min_drop=MIN_DROP, min_days=8, look=10):
    """识别「大跌段」（峰→谷 zigzag 法，2026-11-01 重写）。

    旧实现按「反弹过半才结束」切段，横盘期永远不结束 → 会把 2015-11 到 2018-10、
    2021-07 到 2024-09 这种跨年横盘的多个下跌合并成一个假段（跌幅能到 -60%、天数 700+）。
    新实现：先找**枢轴点**（前后 look 日内的极值），再交替连峰→谷，跌幅 ≥min_drop 才算一段。

    返回 [{peak_i, trough_i, peak, trough, drop, days, start, end, open_end}]
    """
    n = len(cl)
    piv = []
    for i in range(look, n - look):
        w = cl[i - look:i + look + 1]
        if cl[i] >= w.max() - 1e-9:
            piv.append((i, 1))
        elif cl[i] <= w.min() + 1e-9:
            piv.append((i, -1))
    # 连续同类枢轴只留最极端的那个
    pv = []
    for i, t in piv:
        if pv and pv[-1][1] == t:
            if (t == 1 and cl[i] > cl[pv[-1][0]]) or (t == -1 and cl[i] < cl[pv[-1][0]]):
                pv[-1] = (i, t)
        else:
            pv.append((i, t))
    # 保证从峰开始
    while pv and pv[0][1] == -1:
        pv.pop(0)

    segs = []

    def add(i0, i1, open_end=False):
        drop = (cl[i1] / cl[i0] - 1) * 100
        if drop <= -min_drop and i1 - i0 >= min_days and i0 < i1:
            segs.append({
                "peak_i": int(i0), "trough_i": int(i1),
                "peak": float(cl[i0]), "trough": float(cl[i1]),
                "drop": round(float(drop), 2), "days": int(i1 - i0),
                "start": dates[i0], "end": dates[i1], "open_end": bool(open_end),
            })

    for k in range(len(pv) - 1):
        i0, t0 = pv[k]
        i1, t1 = pv[k + 1]
        if t0 == 1 and t1 == -1:
            add(i0, i1, open_end=False)
    # 末端仍在下跌：最后一个枢轴是峰 → 用其后最低点当进行中的谷
    if pv and pv[-1][1] == 1:
        i0 = pv[-1][0]
        j = int(np.argmin(cl[i0:]))
        tail_low = i0 + j
        if tail_low > i0:
            add(i0, tail_low, open_end=(tail_low >= n - 3))
    segs.sort(key=lambda s: s["peak_i"])
    return segs


def merge_segs(segs, cl, ratio=0.6):
    """相邻两段之间的反弹幅度 < 前段跌幅 × ratio 时，合并为同一次大跌。

    口径参考 PDF 图1：创业板 2015-06→2015-09 记作 **-53.8% 一整轮**（不是 -40.9% + -33.6% 两段）；
    2026-06→07 与 08→10 中间只反弹几个点，也必须并成「6 月底以来」这一轮。

    用**比例**而不是固定百分比：大跌里 10% 的反弹很常见（2015-07→08 就反弹约 20%，
    但相对 41% 的跌幅只是 0.5 倍，仍属同一轮）。
    """
    out = []
    for s in segs:
        if out:
            p = out[-1]
            rebound = (cl[s["peak_i"]] / cl[p["trough_i"]] - 1) if cl[p["trough_i"]] else 0
            if 0 <= rebound < ratio * abs(p["drop"]) / 100.0 and s["peak_i"] > p["trough_i"]:
                out[-1] = dict(p, trough_i=s["trough_i"], trough=s["trough"],
                               drop=round((s["trough"] / p["peak"] - 1) * 100, 2),
                               days=int(s["trough_i"] - p["peak_i"]),
                               end=s["end"], open_end=s["open_end"])
                continue
        out.append(s)
    return out


def cur_segment(dates, cl, win=250):
    """本轮：近 win 个交易日最高点 → 之后最低点（口径对齐 PDF「自 6 月底以来」）。

    不用 zigzag，因为要的是「从顶到底累计跌了多少」，中间反弹不算新的一轮。
    """
    n = len(cl)
    lo = max(0, n - win)
    peak_i = lo + int(np.argmax(cl[lo:]))
    trough_i = peak_i + int(np.argmin(cl[peak_i:]))
    return {
        "peak_i": int(peak_i), "trough_i": int(trough_i),
        "peak": float(cl[peak_i]), "trough": float(cl[trough_i]),
        "drop": round(float((cl[trough_i] / cl[peak_i] - 1) * 100), 2),
        "days": int(trough_i - peak_i), "start": dates[peak_i], "end": dates[trough_i],
        "open_end": bool(trough_i >= n - 3),
    }


def days_to(cl, peak_i, trough_i, pct):
    """从 peak 起跌到 pct%（如 -30）用了多少交易日；没到过返回 None。"""
    target = cl[peak_i] * (1 + pct / 100.0)
    for j in range(peak_i, min(trough_i + 2, len(cl))):
        if cl[j] <= target:
            return j - peak_i
    return None


def pe_median_now(cache=None):
    """全 A 个股 PE(TTM) 中位数：优先读当日缓存，否则抽样拉腾讯实时（180 只 → 中位数）。

    本地 `_em_perf_*.json` 只有营收/净利增速与 ROE，**没有 PE**；
    指数 PE 历史更是没有，所以估值侧只能给「当前 PE 中位数」绝对值，不能给历史分位。
    """
    p = os.path.join(ROOT, "data", "_pe_median_cache.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
        if d.get("date") == TODAY and d.get("pe"):
            return float(d["pe"]), d.get("src") or "cache"
    except Exception:  # noqa: BLE001
        pass
    try:
        from _sector_quote import quotes
        c = cache or load_store()
        codes = [k for k, v in c.items()
                 if not k.startswith(("sh000", "sz399"))
                 and len(v.get("snaps") or []) > 300][:180]
        cands = [(k, (c[k].get("name") or k), "pe") for k in codes]
        q = quotes(cands)
        vals = [float(v["pe_ttm"]) for v in q.values()
                if v.get("pe_ttm") and 0 < float(v["pe_ttm"]) < 300]
        if vals:
            med = round(float(np.median(vals)), 2)
            src = "tencent_sample%d" % len(vals)
            try:
                json.dump({"date": TODAY, "pe": med, "n": len(vals), "src": src},
                          open(p, "w", encoding="utf-8"), ensure_ascii=False)
            except Exception:  # noqa: BLE001
                pass
            return med, src
    except Exception as e:  # noqa: BLE001
        print("PE 中位数获取失败：%s" % e)
    return None, None


def fmt_pct(x):
    return "%+.2f%%" % x


def build(dash_chart=True):
    cache = load_store()
    out = {"date": TODAY, "indices": {}}
    fig_data = {}

    for code, name in TARGET:
        dates, cl = series_of(cache, code)
        if len(cl) < 250:
            continue
        segs = merge_segs(crash_segments(dates, cl), cl)
        n = len(cl)
        run_peak = np.maximum.accumulate(cl)
        dd = (cl / run_peak - 1) * 100                 # 历史回撤序列
        cur_dd = dd[-1]
        cur_seg = cur_segment(dates, cl) or (segs[-1] if segs else None)
        # 本轮 = 最后一个段；若最后段已结束（open_end=False）但当前仍深跌，也用它
        cur_drop = cur_seg["drop"] if cur_seg else round(float(dd.min()), 2)
        # 历史分位（回撤越深分位越小）
        pctile = float((dd < cur_dd).mean() * 100)
        info = {
            "name": name, "days_total": n,
            "range": [dates[0], dates[-1]],
            "cur_dd": round(float(cur_dd), 2),
            "cur_dd_pctile": round(pctile, 1),
            "segments": len(segs),
            "cur_seg": {k: cur_seg[k] for k in ("start", "end", "drop", "days", "open_end")}
            if cur_seg else None,
            "rank": None,
        }
        if cur_seg:
            worse = [s for s in segs if s["drop"] < cur_drop]
            info["rank"] = len(worse) + 1
            info["rank_total"] = len(segs)
            speeds = {}
            for pct in (-20, -30, -40):
                d = days_to(cl, cur_seg["peak_i"], cur_seg["trough_i"], pct)
                speeds["%d" % pct] = d
            info["speed_days"] = speeds
            hist = {}
            for pct in (-20, -30, -40):
                arr = [days_to(cl, s["peak_i"], s["trough_i"], pct) for s in segs]
                arr = [a for a in arr if a is not None]
                hist["%d" % pct] = {
                    "median": float(np.median(arr)) if arr else None,
                    "n": len(arr),
                }
            info["speed_hist"] = hist
            # 「3 天不新低」（用户 PDF 的抄底纪律）
            lo3 = float(np.min(cl[-3:]))
            lo10 = float(np.min(cl[-10:]))
            info["no_new_low3"] = bool(lo3 > lo10)
        out["indices"][name] = info
        fig_data[name] = dict(dates=dates, cl=cl, segs=segs, dd=dd, cur=cur_seg,
                              pctile=pctile, info=info)

    pe, pe_file = pe_median_now(cache)
    out["pe_median"] = pe
    out["pe_file"] = pe_file
    if dash_chart and fig_data:
        draw(fig_data, out, pe)
    text = market_view(out)
    out["view"] = text
    return out, text


def draw(fig_data, out, pe):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fam = _font()
    if fam:
        plt.rcParams["font.sans-serif"] = [fam, "SimHei", "Microsoft YaHei"]
    plt.rcParams["axes.unicode_minus"] = False

    names = [n for n, _ in TARGET if n in fig_data]
    fig, axes = plt.subplots(2, 2, figsize=(15, 9.5), dpi=115)
    ax1, ax2, ax3, ax4 = axes[0][0], axes[0][1], axes[1][0], axes[1][1]

    # ① 历次大跌路径（取跌幅最深的两个指数：创业板 + 科创50）
    main_names = [n for n in ("创业板", "科创50") if n in fig_data][:2] or names[:1]
    colors = plt.cm.tab10(np.linspace(0, 1, 10))
    for k, nm in enumerate(main_names):
        ax = ax1 if k == 0 else ax2
        d = fig_data[nm]
        cl, segs = d["cl"], d["segs"]
        # 只画最深的 8 轮 + 本轮（否则图例糊成一团）
        keep = sorted(segs, key=lambda s: s["drop"])[:8]
        if d["cur"] is not None and all(s is not d["cur"] for s in keep):
            keep.append(d["cur"])
        for idx, s in enumerate(keep):
            seg = cl[s["peak_i"]:s["trough_i"] + 1]
            x = np.arange(len(seg))
            y = (seg / seg[0] - 1) * 100
            is_cur = (s is d["cur"])
            ax.plot(x, y, lw=2.2 if is_cur else 1.0,
                    color="#D32F2F" if is_cur else colors[idx % 10],
                    alpha=1.0 if is_cur else 0.65, zorder=5 if is_cur else 2,
                    label="%s→%s (%.1f%%)%s" % (s["start"][:7], s["end"][:7], s["drop"],
                                                " ←本轮" if is_cur else ""))
        ax.set_xlim(0, MAX_X)
        ax.set_ylim(-70, 5)
        ax.grid(alpha=0.25, ls=":")
        ax.axhline(0, color="#999", lw=0.8)
        ax.set_title("%s：历次大跌路径 vs 本轮（自由落体交易日）" % nm, fontsize=12, weight="bold")
        ax.set_xlabel("相对阶段高点的交易日数", fontsize=9)
        ax.set_ylabel("相对高点跌幅（%）", fontsize=9)
        ax.legend(fontsize=7.2, loc="lower left", ncol=2, framealpha=0.88)

    # ② 下山速度
    nm = main_names[0]
    info = out["indices"][nm]
    sp, hs = info.get("speed_days") or {}, info.get("speed_hist") or {}
    labels, cur_v, med_v = [], [], []
    for pct in ("-20", "-30", "-40"):
        if pct in sp and sp[pct] is not None:
            labels.append(pct + "%")
            cur_v.append(sp[pct])
            med_v.append(hs.get(pct, {}).get("median") or 0)
    if labels:
        xs = np.arange(len(labels))
        ax3.bar(xs - 0.19, cur_v, width=0.38, color="#D32F2F", label="本轮")
        ax3.bar(xs + 0.19, med_v, width=0.38, color="#90A4AE", label="历史中位")
        for i, (a, b) in enumerate(zip(cur_v, med_v)):
            ax3.text(i - 0.19, a + 1, "%d" % a, ha="center", fontsize=8)
            ax3.text(i + 0.19, b + 1, "%d" % b, ha="center", fontsize=8)
            if b > 0:
                ax3.text(i, max(a, b) + 8, "%.1f×" % (b / max(a, 1)), ha="center",
                         fontsize=8.5, color="#D32F2F", weight="bold")
        ax3.set_xticks(xs)
        ax3.set_xticklabels(labels)
        ax3.set_ylabel("交易日", fontsize=9)
        ax3.set_title("%s：下山速度（跌到 -20/-30/-40%% 用多少交易日）" % nm,
                      fontsize=12, weight="bold")
        ax3.legend(fontsize=8)
        ax3.grid(axis="y", alpha=0.25, ls=":")

    # ④ 回撤分位（替代 PE 分位，图上写明）
    nm2 = main_names[-1]
    d2 = fig_data[nm2]
    dd = d2["dd"]
    ax4.fill_between(np.arange(len(dd)), dd, 0, color="#B0BEC5", alpha=0.55, lw=0)
    ax4.plot(np.arange(len(dd)), dd, color="#455A64", lw=0.6)
    ax4.axhline(d2["info"]["cur_dd"], color="#D32F2F", lw=1.4, ls="--",
                label="当前 %s（历史 %.0f%% 分位）"
                      % (fmt_pct(d2["info"]["cur_dd"]), d2["info"]["cur_dd_pctile"]))
    ax4.set_ylim(-75, 3)
    ax4.set_title("%s：历史回撤序列（替代 PE 分位，本地无指数 PE 历史）" % nm2,
                  fontsize=11.5, weight="bold")
    ax4.set_ylabel("相对历史最高点回撤（%）", fontsize=9)
    ax4.legend(fontsize=8, loc="lower left")
    ax4.grid(alpha=0.25, ls=":")
    xt = np.linspace(0, len(dd) - 1, 6).astype(int)
    ax4.set_xticks(xt)
    ax4.set_xticklabels([d2["dates"][i][:7] for i in xt], fontsize=8)

    sub = "PE 中位(全A)" + (" %.1f  [%s]" % (pe, out.get("pe_file") or "") if pe else " 无数据")
    fig.suptitle("大跌后的市场观点 · 四联图  %s    |    %s" % (TODAY, sub),
                 fontsize=14, weight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.965))
    os.makedirs(OUT_DIR, exist_ok=True)
    p = os.path.join(OUT_DIR, "crash_dashboard_%s.png" % TODAY)
    fig.savefig(p, bbox_inches="tight")
    plt.close(fig)
    print("已出图 %s" % p)
    return p


def market_view(out):
    """文字版「市场观点」：内忧/外患/抄底纪律/仓位/企稳后。"""
    L = ["📉 大跌后的市场观点（%s 收盘数据）" % TODAY, ""]
    idx = out["indices"]
    main = None
    for nm in ("创业板", "科创50", "上证"):
        if nm in idx:
            main = nm
            break
    if main:
        i = idx[main]
        seg = i.get("cur_seg") or {}
        L.append("① 本轮属于什么级别")
        L.append("   · %s 自 %s 高点回落至 %s：%.1f%%（%d 交易日，%s）"
                 % (main, seg.get("start", "-"), seg.get("end", "-"),
                    seg.get("drop", 0), seg.get("days", 0),
                    "仍在下跌中" if seg.get("open_end") else "已止跌反弹"))
        if i.get("rank"):
            L.append("   · 历史第 %d 深（本地识别到 %d 轮 ≥20%% 的回撤）"
                     % (i["rank"], i.get("rank_total") or 0))
        L.append("   · 当前回撤 %s，处于历史 %.0f%% 分位（越小越极端）"
                 % (fmt_pct(i["cur_dd"]), i["cur_dd_pctile"]))
        sp = i.get("speed_days") or {}
        hs = i.get("speed_hist") or {}
        if sp.get("-30") is not None and (hs.get("-30") or {}).get("median"):
            r = hs["-30"]["median"] / max(sp["-30"], 1)
            L.append("   · 下山速度：跌到 -30%% 用 %d 日，A 股历史中位 %.0f 日 → %s"
                     % (sp["-30"], hs["-30"]["median"],
                        "比历史更快（闪电崩盘型）" if r > 1.2 else
                        ("比历史明显慢（阴跌型，反弹容易反复，别急着抄）" if r < 0.85
                         else "与历史大致相当")))
            L.append("     （注：PDF 里「下跌速度极快」是相对纳指/海外；A 股历史本身跌得就快）")
        L.append("   · 3 天不新低：%s" % ("✅ 已满足（可试探性抄底）"
                                       if i.get("no_new_low3") else "❌ 未满足（仍在新低）"))
        L.append("")
        for nm in ("科创50", "上证"):
            if nm in idx and nm != main:
                j = idx[nm]
                L.append("   · %s：当前回撤 %s（历史 %.0f%% 分位）"
                         % (nm, fmt_pct(j["cur_dd"]), j["cur_dd_pctile"]))
        L.append("")

    L.append("② 内忧（估值 / 情绪）")
    if out.get("pe_median"):
        L.append("   · 全 A 个股 PE 中位数 %.1f（%s）—— 历史分位需外部数据，仅作绝对值参考"
                 % (out["pe_median"], out.get("pe_file") or ""))
    else:
        L.append("   · 全 A PE 中位数：无数据")
    L.append("   · 指数 PE 历史分位：本地无数据源，用「回撤分位」替代（见四联图 ③④）")
    L.append("")

    L.append("③ 抄底纪律（对应 PDF：不出三天不新低不抄底）")
    ok = any(bool(idx[n].get("no_new_low3")) for n in idx)
    L.append("   · 判定：%s" % ("✅ 主要指数已 3 日不新低 → 可试探性抄底" if ok
                              else "❌ 仍在创新低 → 只做防守，不接飞刀"))
    L.append("   · 仓位建议：%s" % ("3 成以内（无指数企稳信号一律防守）" if not ok
                                else "可试探性提到 5 成，仍不满仓"))
    L.append("   · 大盘配置：未出现企稳信号前只做防守；企稳后第一波做贝塔（宽基/超跌龙头），"
             "第二波再找新叙事主线")
    L.append("")
    L.append("④ 企稳后怎么看")
    L.append("   · 思路一「两头占一头」：大盘均线向下时，选均线趋势向上或向上粘合的个股；")
    L.append("   · 思路二「新叙事」：上游跌价 → 下游成本缓解（消费电子/SOC）；"
             "AI 需要新叙事（AI 应用 / 物理 AI）；")
    L.append("   · 只吃鱼肚：不赌第一根启动 K 线，不恋战末端。")
    L.append("")
    L.append("⑤ 外患（需人工补充/宏观哨兵）")
    L.append("   · 美股利空、AI 资本开支叙事、地缘事件 —— 见当日宏观哨兵推送。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="大跌后的市场观点四联图 + 抄底纪律")
    ap.add_argument("--no-chart", action="store_true")
    ap.add_argument("--print", action="store_true", help="只在控制台打印文本")
    args = ap.parse_args()
    out, text = build(dash_chart=not args.no_chart)
    if not args.print:
        os.makedirs(OUT_DIR, exist_ok=True)
        p = os.path.join(OUT_DIR, "crash_dashboard_%s.md" % TODAY)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已落盘 %s" % p)
    print()
    print(text)


if __name__ == "__main__":
    main()
