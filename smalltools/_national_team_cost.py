# -*- coding: utf-8 -*-
"""国家队（汇金）宽基 ETF 成本 · cohort 拆分计算链。

问题（用户 2026-10-21）：国家队不是一次建仓，是「多批次、不同价位」的 cohorts：
  · 主仓 cohort = 6/7 月拉升前那波（价位高、量大，是底仓）
  · 近期 cohort = 最近几次通过宽基 ETF 抄底（价位低、量也大）
单一 all-time VWAP 会把两者混在一起 → 近期低价抄底把整体成本拉低，
误导成「国家队还在赚」，但主仓其实已套。这正是误导来源。

正确算法（本模块）：
  1. 拆 intervention windows（季度末粒度匹配；默认三组，可改 data/_national_team_windows.json 覆盖）；
  2. 对每个 cohort，用「净申赎(net_sub)加权 VWAP」算成本 ——
     汇金 2015 后主要买宽基 ETF，净申赎是资金进出直接计量，
     护盘窗口内净申购≈汇金主导买入，故净申赎加权 VWAP ≈ 国家队成本代理；
  3. 逐 ETF 报成本（不同 ETF 净值量级不同，禁止跨 ETF 混合加权）；
     整体只用「指数化」（各 ETF 各自归一后加权）做可比口径；
  4. 输出 主仓成本 / 近期成本 / 当前净值 / 浮亏%，而非单一误导数。

价格来源：_etf_share_hist.json 的 d_nav_pct（季度净值变动）反推历史净值，
          最新季净值锚定实时净值（腾讯 qt.gtimg，缓存 data/_national_team_nav_anchor.json）。
          反推：nav_{k-1} = nav_k / (1 + d_nav_pct_k/100)。

用法：
  python _national_team_cost.py                 # 默认三组窗口 + 实时锚点
  python _national_team_cost.py --no-fetch     # 只用缓存锚点（离线）
  python _national_team_cost.py --windows my_windows.json
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

DATA_DIR = os.path.join(ROOT, "data")
HIST_FILE = os.path.join(DATA_DIR, "_etf_share_hist.json")
ANCHOR_FILE = os.path.join(DATA_DIR, "_national_team_nav_anchor.json")
WINDOWS_FILE = os.path.join(DATA_DIR, "_national_team_windows.json")

# 季度末粒度（period.end 形如 2024-09-30）。窗口两端取季度末。
DEFAULT_WINDOWS = [
    ("主仓底仓(924行情前)", "2023-09-30", "2024-09-30"),
    ("关税坑抄底",         "2025-03-31", "2025-06-30"),
    ("最近宽基抄底",       "2026-03-31", "2026-06-30"),
]


def full_code(code):
    if code.startswith(("sh", "sz", "bj")):
        return code
    return ("sh" if code[0] in "56" else "sz") + code


def fetch_anchor(codes, force=False):
    """腾讯 qt.gtimg 实时净值锚点（ETF 价格≈净值）。结果缓存。"""
    cached = {}
    if os.path.exists(ANCHOR_FILE):
        try:
            cached = json.load(open(ANCHOR_FILE, encoding="utf-8"))
        except (OSError, ValueError):
            cached = {}
    if not force and all(c in cached for c in codes):
        return cached
    wanted = [full_code(c) for c in codes if c not in cached] or [full_code(c) for c in codes]
    try:
        url = "https://qt.gtimg.cn/q=" + ",".join(wanted)
        raw = urllib.request.urlopen(url, timeout=10).read().decode("gbk", "ignore")
        for line in raw.split(";"):
            if "v_" not in line:
                continue
            parts = line.split("=", 1)
            if len(parts) < 2:
                continue
            key = parts[0].replace("v_", "").strip()
            val = parts[1].strip().strip('"')
            f = val.split("~")
            if len(f) > 3:
                try:
                    cached[key[2:]] = float(f[3])
                except ValueError:
                    pass
    except Exception as e:  # noqa: BLE001
        print("  [warn] 腾讯净值锚点获取失败，使用缓存/回退:", e)
    try:
        json.dump(cached, open(ANCHOR_FILE, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
    except OSError:
        pass
    return cached


def build_nav_series(periods, anchor_nav):
    """periods 旧→新；d_nav_pct = 进入本季的变动%。反推各季净值。"""
    n = len(periods)
    navs = [0.0] * n
    navs[-1] = anchor_nav
    for k in range(n - 1, 0, -1):
        d = periods[k].get("d_nav_pct") or 0.0
        navs[k - 1] = navs[k] / (1.0 + d / 100.0)
    return navs


def detect_windows(agg, min_net=100.0):
    """从 agg 净申赎自动发现买入 cohort：连续净申购季度归并为一个 cohort。
    这样不依赖硬编码月份，且能直接暴露「哪段真有汇金主导买入」。
    标注：净申购最大的定为「主仓底仓」；2025 段标「关税坑抄底」；其余按序。"""
    qs = sorted((k, float(v.get("net_sub") or 0)) for k, v in (agg or {}).items())
    runs = []
    cur = None
    for k, ns in qs:
        if ns > min_net:
            if cur is None:
                cur = [k, k]
            else:
                cur[1] = k
        else:
            if cur is not None:
                runs.append(cur)
                cur = None
    if cur is not None:
        runs.append(cur)
    totals = [sum(ns for k, ns in qs if s <= k <= e and ns > min_net) for (s, e) in runs]
    dom = totals.index(max(totals)) if totals else -1
    wins = []
    for i, (s, e) in enumerate(runs):
        if len(runs) == 1 or i == dom:
            label = "主仓底仓"
        elif "2025" in s:
            label = "关税坑抄底"
        else:
            label = "买入cohort%d" % i
        wins.append((label, s, e))
    return wins


def compute(width, windows, anchors):
    """逐 ETF 算各 cohort 的净申赎加权 VWAP 成本 + 指数化成本。"""
    out = {}
    for code, a in width.items():
        periods = a.get("periods") or []
        anc = anchors.get(code)
        if not periods or not (anc and anc > 0):
            continue
        navs = build_nav_series(periods, anc)
        base = navs[0] or 1.0
        wins = {}
        for (label, s, e) in windows:
            wq = cq = iq = 0.0
            for idx, p in enumerate(periods):
                end = p.get("end") or ""
                if not (s <= end <= e):
                    continue
                ns = p.get("net_sub") or 0.0
                if ns <= 0:        # 只算净申购（买入）季度，赎回季不进成本
                    continue
                wq += ns
                cq += ns * navs[idx]
                iq += ns * (navs[idx] / base)
            if wq > 0:
                wins[label] = {"cost": cq / wq, "idx": iq / wq, "net_sub": wq}
        if wins:
            out[code] = {"name": a.get("name") or code, "cur": anc,
                         "base": base, "wins": wins}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true", help="只用缓存锚点（离线）")
    ap.add_argument("--windows", default="", help="自定义窗口 JSON（[[label,start,end],...]）")
    ap.add_argument("--json", action="store_true", help="导出 data/_national_team_cost.json（并同步到 APK assets）")
    args = ap.parse_args()

    hist = json.load(open(HIST_FILE, encoding="utf-8"))
    width = hist.get("width") or {}

    if args.windows:
        windows = json.load(open(args.windows, encoding="utf-8"))
    elif os.path.exists(WINDOWS_FILE):
        windows = json.load(open(WINDOWS_FILE, encoding="utf-8"))
    else:
        windows = detect_windows(hist.get("agg") or {})

    anchors = {} if args.no_fetch else fetch_anchor(list(width.keys()))
    out = compute(width, windows, anchors)
    labels = [w[0] for w in windows]

    print("\n===== 国家队（汇金）宽基 ETF 成本 · cohort 拆分 =====")
    for (label, s, e) in windows:
        nsum = sum(d["wins"][label]["net_sub"] for d in out.values() if label in d["wins"])
        print("  · %s  %s~%s  净申购 %.1f 亿" % (label, s, e, nsum))

    # 各 ETF 明细（成本=净申赎加权 VWAP；rel=成本/当前-1）
    end_map = {w[0]: w[2] for w in windows}
    main_label = "主仓底仓" if any(w[0] == "主仓底仓" for w in windows) else labels[0]
    recent_label = max(labels, key=lambda L: end_map[L])

    print("\n%-8s %-20s %12s %12s %12s %10s" %
          ("code", "name", "主仓成本", "近期成本", "当前净值", "主仓盈亏%"))
    for code, d in sorted(out.items()):
        main_w = d["wins"].get(main_label)
        recent_w = d["wins"].get(recent_label)
        main_c = main_w["cost"] if main_w else float("nan")
        recent_c = recent_w["cost"] if recent_w else float("nan")
        rel = (d["cur"] / main_c - 1) * 100 if main_c == main_c else float("nan")
        print("%-8s %-20s %12.3f %12.3f %12.3f %9.1f%%" %
              (code, d["name"][:20], main_c, recent_c, d["cur"], rel))

    # 结论（指数化，宽基整体可比）
    print("\n--- 结论（指数化·宽基整体，各自归一后加权）---")
    for label in labels:
        etfs = [d for d in out.values() if label in d["wins"]]
        if not etfs:
            print("%s : 该窗口无净申购（汇金未主导买入）→ 跳过" % label)
            continue
        bw = sum(d["wins"][label]["net_sub"] for d in etfs)
        idx_cost = sum(d["wins"][label]["idx"] * d["wins"][label]["net_sub"] for d in etfs) / bw
        idx_cur = sum((d["cur"] / d["base"]) * d["wins"][label]["net_sub"] for d in etfs) / bw
        verdict = "国家队该仓套牢/在守" if idx_cost > idx_cur else "该仓仍盈利"
        print("  %s : 指数化成本 %.3f  当前 %.3f  → %s" %
              (label, idx_cost, idx_cur, verdict))

    # 备注：2026 是否还有买入 cohort（季度粒度）
    y2026 = [(k, float(v.get("net_sub") or 0)) for k, v in (hist.get("agg") or {}).items()
             if k >= "2026-01-01"]
    if y2026 and all(ns <= 0 for _, ns in y2026):
        tot = sum(ns for _, ns in y2026)
        print("\n[备注] 2026 各季度宽基净申赎均为负（合计 %.0f 亿净赎回），季度粒度未见到你提到的"
              % tot)
        print("  「最近宽基抄底」；若发生在季内（先买后赎抵消），需改用日频 _etf_share_daily.json 做更细窗口。")

    print("\n⚠ 单一 all-time VWAP 会系统性低估主仓成本（被近期低价抄底稀释），")
    print("  判断「守不守」必须看 主仓成本（指数化），而非综合。")

    if args.json:
        etfs = []
        for code, d in sorted(out.items()):
            mc = d["wins"].get(main_label, {}).get("cost")
            rc = d["wins"].get(recent_label, {}).get("cost")
            rel = (d["cur"] / mc - 1) * 100 if (mc and mc == mc) else None
            etfs.append({
                "code": code, "name": d["name"], "main_cost": mc,
                "recent_cost": rc, "cur": d["cur"],
                "main_pnl_pct": round(rel, 1) if rel is not None else None,
            })
        idx = []
        for label in labels:
            etfs_i = [dd for dd in out.values() if label in dd["wins"]]
            if not etfs_i:
                continue
            bw = sum(dd["wins"][label]["net_sub"] for dd in etfs_i)
            idx_cost = sum(dd["wins"][label]["idx"] * dd["wins"][label]["net_sub"] for dd in etfs_i) / bw
            idx_cur = sum((dd["cur"] / dd["base"]) * dd["wins"][label]["net_sub"] for dd in etfs_i) / bw
            idx.append({
                "label": label, "idx_cost": round(idx_cost, 3), "idx_cur": round(idx_cur, 3),
                "verdict": "套牢/在守" if idx_cost > idx_cur else "盈利",
            })
        payload = {"generated": datetime.date.today().isoformat(), "etfs": etfs, "index_summary": idx}
        jpath = os.path.join(DATA_DIR, "_national_team_cost.json")
        json.dump(payload, open(jpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        assets = os.path.join(ROOT, "app", "src", "main", "assets", "_national_team_cost.json")
        try:
            json.dump(payload, open(assets, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("\n[ok] 写 %s + assets/_national_team_cost.json" % jpath)
        except OSError:
            print("\n[warn] 资产目录不可写，仅写 %s" % jpath)


if __name__ == "__main__":
    main()
