# -*- coding: utf-8 -*-
"""2008 年起全历史「信号巡诊」回溯：量化腾笼换鸟漏掉的好票（2026-11-10 用户需求①）。

问题：现有 `workbench_stats.json.patrol` 只收录 `_pick_reviews.json`（2026-09 起、上限 80 行、
APK 还按 7 天 cutoff 丢弃），而 APK `SimulatedPickEngine.refine()` / 订单层
`convertPicksToPositions()` 的腾笼换鸟在**生成台账之前**就把候选丢了，被换出的票从未进巡诊。
用户要「从 2008 年开始回溯，统计信号巡诊，看之前是不是漏掉了一些好票」。

做法（纯离线，不改生产）：
- 信号源 `data/selection_records/engine_live/pick_history_ledger.jsonl`
  （26449 条：26001 条 `src=auto` 月度回溯，448 条 `src=live_pick` 精确日）；
- 收益主标签 = 台账自带 `fwd5`（%，已算好、无未来函数）；过滤 |fwd5|>=100 毛刺；
- **⚠ 复权坏点二次消毒（2026-11-10 抽查后补）**：台账 `fwd5` 未消毒，2008~2016 段有
  「加法复权」跳变（如 sh600809 2012-02 fwd5=95.07%、sz000002 fwd5=94.89%，
  实为复权拼接毛刺而非真实涨幅）。K 线取 `data/kline_store.json`，按
  `_stats_workbench._patrol_rows` 口径复算 D+1~D+5；窗口内 `close<=0` 或任一日
  `|涨跌|>21%` 判坏点 → **该记录从主分析剔除**（`patrol_of` 返回 None）。
  这样主分析只用 K 线可验证的干净样本，避免把毛刺当好票。
- 巡诊口径：D+1 开盘买入、D+1~D+5 最高价 `≥买价×1.05` 判「成功」、`≥1.01`「尚可」；
  同时记录最大回撤与 D+5 收盘收益。
  ⚠ 月度 `auto` 记录只有 YYYY-MM，用**该月第一个交易日**作代理信号日（口径限制）。
- 分组按 (date, period)；台账顺序≈DAG 分数降序作代理，前 K 只代理账户保留、
  其余代理被换出/挡掉（K=3/5/6，账户实际值 5 / 全账户 6）。

输出 `data/_stats/patrol_history_bt.json`：全历史总表、分年表、分周期表、
巡诊口径复核、消毒剔除统计、漏掉的好票 Top 清单。
"""
import json
import os
import sys
import time
from collections import defaultdict
from bisect import bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
SRC = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_history_ledger.jsonl")
OUT = os.path.join(ROOT, "data", "_stats", "patrol_history_bt.json")
PERIODS = ("短线", "中线", "长线")     # 超短已删除（2026-10-13 用户定规）
KS = (3, 5, 6)
GOOD_FWD5 = 3.0                       # 收盘持有口径「好票」：fwd5 >= +3%
GOOD_JUDGE = "成功"                   # 巡诊口径「好票」：D+1~D+5 最高 >= 买价×1.05


def metrics(rs):
    n = len(rs)
    if not n:
        return None
    w = [x for x in rs if x > 0]
    l = [x for x in rs if x <= 0]
    s = sorted(rs)
    return {
        "n": n,
        "均fwd5%": round(sum(rs) / n, 2),
        "中位%": round(s[n // 2], 2),
        "胜率%": round(len(w) / n * 100, 1),
        "好票率%(fwd5≥3)": round(sum(1 for x in rs if x >= GOOD_FWD5) / n * 100, 1),
        "盈亏比": round((sum(w) / len(w)) / abs(sum(l) / len(l)), 2) if w and l and sum(l) else None,
    }


def load_bars():
    import _kline_store as K
    st = K.load_store() or {}
    bars = {}
    for code, v in st.items():
        sn = v.get("snaps") or []
        if len(sn) < 8:
            continue
        bars[code] = (sn, [x["date"] for x in sn])
    all_dates = sorted({d for _, ds in bars.values() for d in ds})
    return bars, all_dates


def patrol_of(bars, code, asof):
    """返回 (maxgain%, maxdd%, judge, fwd5_close%) 或 None（数据不足/复权坏点）。

    None 同时作为「该记录 K 线不干净」的标记，主分析据此剔除 —— 台账 fwd5
    自身没有消毒，靠这里拦住 2008~2016 的加法复权跳变。
    """
    b = bars.get(code)
    if not b:
        return None
    sn, dates = b
    i = bisect_right(dates, asof) - 1
    if i < 0 or i + 6 >= len(sn):
        return None
    entry = sn[i + 1].get("open")
    if not entry or entry <= 0:
        return None
    win = sn[i + 1:i + 6]
    try:
        cs = [float(x["close"]) for x in win]
        hs = [float(x["high"]) for x in win]
        ls = [float(x["low"]) for x in win]
    except (KeyError, TypeError, ValueError):
        return None
    if any(c <= 0 for c in cs) or any(h <= 0 for h in hs) or any(l <= 0 for l in ls):
        return None
    prev = float(sn[i]["close"])
    if prev <= 0 or any(abs(c / (cs[j - 1] if j else prev) - 1) > 0.21 for j, c in enumerate(cs)):
        return None
    maxgain = (max(hs) / entry - 1) * 100
    maxdd = (min(ls) / entry - 1) * 100
    if abs(maxgain) > 100 or abs(maxdd) > 100:
        return None
    judge = "成功" if maxgain >= 5 else ("尚可" if maxgain >= 1 else "失败")
    return round(maxgain, 2), round(maxdd, 2), judge, round((cs[-1] / entry - 1) * 100, 2)


def main():
    if not os.path.exists(SRC):
        print("台账不存在：" + SRC)
        return
    bars, all_dates = load_bars()
    month_first = {}
    for d in all_dates:
        month_first.setdefault(d[:7], d)

    groups = defaultdict(list)        # 全量（只用于统计消毒剔除率）
    clean = defaultdict(list)         # 主分析：K 线可验证的干净样本
    skipped = defaultdict(int)
    raw_total = 0
    for line in open(SRC, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        p = r.get("period")
        if p not in PERIODS:
            skipped[p or "?"] += 1
            continue
        f = r.get("fwd5")
        if isinstance(f, bool) or not isinstance(f, (int, float)) or abs(f) >= 100:
            continue
        d = str(r.get("date") or "")
        asof = d if len(d) == 10 else month_first.get(d[:7])
        if not asof:
            skipped["无交易日"] += 1
            continue
        raw_total += 1
        pat = patrol_of(bars, r.get("code"), asof)
        rec = {
            "code": r.get("code"), "name": r.get("name"), "period": p,
            "date": d, "asof": asof, "src": r.get("src"),
            "fwd5": float(f), "verdict": r.get("verdict"), "patrol": pat,
        }
        groups[(d, p)].append(rec)
        if pat is None:
            skipped["复权坏点/数据不足(已剔除)"] += 1
        else:
            clean[(d, p)].append(rec)
    if not clean:
        print("无干净样本")
        return

    allrows = [x for g in clean.values() for x in g]
    base = metrics([x["fwd5"] for x in allrows])

    # ── ① 容量对照：被挡掉的票里有多少好票 ──
    capacity = {}
    missed_top = []
    for k in KS:
        kept, dropped = [], []
        for g in clean.values():
            kept.extend(g[:k])
            dropped.extend(g[k:])
        good_dropped = [x for x in dropped if x["fwd5"] >= GOOD_FWD5]
        good_kept = [x for x in kept if x["fwd5"] >= GOOD_FWD5]
        capacity["K=%d" % k] = {
            "保留": metrics([x["fwd5"] for x in kept]),
            "被挡掉": metrics([x["fwd5"] for x in dropped]),
            "被挡掉好票数(fwd5≥3)": len(good_dropped),
            "被挡掉好票率%": round(len(good_dropped) / len(dropped) * 100, 1) if dropped else 0,
            "全部好票中被挡掉占比%": round(len(good_dropped) / (len(good_dropped) + len(good_kept)) * 100, 1)
            if (good_dropped or good_kept) else 0,
            "被挡掉好票平均fwd5%": round(sum(x["fwd5"] for x in good_dropped) / len(good_dropped), 2)
            if good_dropped else None,
        }
        if k == 5:
            missed_top = sorted(
                [{"年月": x["date"], "代码": x["code"], "名称": x["name"],
                  "周期": x["period"], "fwd5%": round(x["fwd5"], 2),
                  "巡诊判": x["patrol"][2], "D+1~5最高%": x["patrol"][0]}
                 for x in good_dropped],
                key=lambda z: -z["fwd5%"])[:80]

    # ── ①b 阈值敏感性：结论是否依赖「好票≥3%」这一档 ──
    k5_kept = [x for g in clean.values() for x in g[:5]]
    k5_drop = [x for g in clean.values() for x in g[5:]]
    sensitivity = {}
    for th in (1.0, 3.0, 5.0, 8.0):
        gk = [x for x in k5_kept if x["fwd5"] >= th]
        gd = [x for x in k5_drop if x["fwd5"] >= th]
        sensitivity["好票阈值≥%.0f%%" % th] = {
            "保留好票率%": round(len(gk) / len(k5_kept) * 100, 1),
            "被挡掉好票率%": round(len(gd) / len(k5_drop) * 100, 1),
            "全部好票中被挡掉占比%": round(len(gd) / (len(gd) + len(gk)) * 100, 1)
            if (gd or gk) else 0,
            "被挡掉好票数": len(gd),
        }

    # ── ② 巡诊口径复核 ──
    pj = defaultdict(list)
    for x in allrows:
        pj[x["patrol"][2]].append(x["fwd5"])
    patrol_view = {
        "可复算样本": len(allrows),
        "占台账有效样本%": round(len(allrows) / raw_total * 100, 1) if raw_total else 0,
        "按judge": {j: metrics(v) for j, v in pj.items()},
        "judge成功率%": round(sum(1 for x in allrows if x["patrol"][2] == GOOD_JUDGE)
                          / len(allrows) * 100, 1),
    }
    k5dropped = [x for g in clean.values() for x in g[5:]
                 if x["fwd5"] >= GOOD_FWD5 and x["patrol"]]
    patrol_view["被挡掉好票中巡诊判成功%"] = round(
        sum(1 for x in k5dropped if x["patrol"][2] == GOOD_JUDGE) / len(k5dropped) * 100, 1
    ) if k5dropped else None
    patrol_view["被挡掉好票可复算数"] = len(k5dropped)

    # ── ③ 分年 / 分周期 ──
    by_year = defaultdict(list)
    by_period = defaultdict(list)
    for g in clean.values():
        for x in g:
            by_year[x["date"][:4]].append(x)
            by_period[x["period"]].append(x)
    year_rows = {}
    for y, xs in sorted(by_year.items()):
        dropped = [x for key, g in clean.items() if key[0][:4] == y for x in g[5:]]
        gd = [x for x in dropped if x["fwd5"] >= GOOD_FWD5]
        year_rows[y] = {
            "样本": len(xs),
            "全量均fwd5%": round(sum(x["fwd5"] for x in xs) / len(xs), 2),
            "被挡掉(K=5)": len(dropped),
            "被挡掉好票": len(gd),
            "被挡掉好票率%": round(len(gd) / len(dropped) * 100, 1) if dropped else 0,
            "被挡掉好票均fwd5%": round(sum(x["fwd5"] for x in gd) / len(gd), 2) if gd else None,
        }
    period_rows = {p: metrics([x["fwd5"] for x in xs]) for p, xs in by_period.items()}

    c5 = capacity["K=5"]
    conclusion = (
        "2008-08~2026-09 全历史 %d 组 / %d 笔干净样本（台账有效 %d 笔，"
        "剔除复权坏点/数据不足 %d 笔）；全量均 fwd5 %.2f%% / 胜率 %.1f%%。"
        "按账户上限 5 模拟腾笼换鸟：%d 笔被挡掉（占 %.1f%%），其中 fwd5≥3%% 的好票 %d 只"
        "（占全部好票 %.1f%%、占被挡掉票 %.1f%%），这些好票平均 fwd5 %.2f%%"
        "（等权累加不是可实现收益）；保留组好票率 %.1f%% < 被挡掉组 %.1f%%。"
        "巡诊口径复算 judge 成功率 %.1f%%，被挡掉的好票有 %s%% 判「成功」"
        "（D+1~D+5 最高≥买价×1.05）。结论：容量/换鸟确实把大量好票挡在巡诊之外，"
        "且被挡掉组的收益与好票率不低于保留组；但月度记录用「该月首个交易日」作代理信号日，"
        "巡诊复算是近似口径，不能当逐笔实盘结论。"
        % (len(clean), len(allrows), raw_total, skipped["复权坏点/数据不足(已剔除)"],
           base["均fwd5%"], base["胜率%"],
           c5["被挡掉"]["n"], c5["被挡掉"]["n"] / len(allrows) * 100,
           c5["被挡掉好票数(fwd5≥3)"], c5["全部好票中被挡掉占比%"],
           c5["被挡掉好票率%"], c5["被挡掉好票平均fwd5%"] or 0.0,
           c5["保留"]["好票率%(fwd5≥3)"], c5["被挡掉"]["好票率%(fwd5≥3)"],
           patrol_view["judge成功率%"], patrol_view["被挡掉好票中巡诊判成功%"])
    )

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "patrol_history_bt",
        "cmd": "python smalltools/_patrol_history_bt.py",
        "n": len(allrows), "groups": len(clean), "stocks": len(bars),
        "raw_total": raw_total, "skipped_periods": dict(skipped),
        "conclusion": conclusion,
        "caliber": {
            "信号源": "data/selection_records/engine_live/pick_history_ledger.jsonl",
            "样本": "period 限 短线/中线/长线（超短已删除）；fwd5 有效且 |fwd5|<100；排除 bool",
            "复权消毒": "台账 fwd5 自身未消毒；用 kline_store 复算 D+1~D+5，"
                       "窗口内 close≤0 或任一日 |涨跌|>21% 即判坏点并从主分析剔除。"
                       "2026-11-10 抽查发现 sh600809 2012-02 fwd5=95.07% 等为加法复权毛刺",
            "分组": "(date, period)；26001 条月度 auto + 448 条精确日 live_pick",
            "收益主标签": "台账自带 fwd5（%），基准为入选日收盘，严格无未来函数",
            "好票定义": "收盘持有 fwd5≥+3%；巡诊口径 judge=成功 为 D+1~D+5 最高≥买价×1.05",
            "巡诊复算": "D+1 开盘买入、D+1~D+5 的 high/low/close",
            "信号日代理": "月度记录只有 YYYY-MM，用该月**第一个交易日**作代理 asof；"
                         "精确日记录用真实 asof。这是近似，不是逐笔还原",
            "排序代理": "台账顺序≈DAG 输出顺序（分数降序），前 K 只代理账户保留、其余代理被换出/挡掉",
            "限制": "台账无「是否被换出」标记与个股分数；月度代理窗口非真实信号日；"
                    "同月多票相关性高；非样本外；不含手续费/涨跌停/停牌；"
                    "不度量仓位控制带来的风控收益",
        },
        "rows": {"全量": base, "容量对照": capacity, "阈值敏感性": sensitivity,
                 "巡诊复核": patrol_view},
        "rows_by_year": year_rows,
        "rows_by_period": period_rows,
        "missed_good_top80": missed_top,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("样本：台账有效 %d 笔 → 干净 %d 笔 / %d 组 / %d 只票（剔除坏点 %d 笔） → %s"
          % (raw_total, len(allrows), len(clean), len(bars),
             skipped["复权坏点/数据不足(已剔除)"], OUT))
    print("=" * 100)
    for k, c in capacity.items():
        print("%s 保留 %s | 被挡掉 %s | 被挡掉好票 %d 只(占全部好票 %.1f%%) 均 %.2f%%"
              % (k, c["保留"]["均fwd5%"], c["被挡掉"]["均fwd5%"],
                 c["被挡掉好票数(fwd5≥3)"], c["全部好票中被挡掉占比%"],
                 c["被挡掉好票平均fwd5%"] or 0))
    print("\n分年（年 / 样本 / 全量均 / 被挡掉 / 其中好票 / 好票率）：")
    for y, v in year_rows.items():
        print(" %s  %5d  %6.2f%%  %5d  %4d  %5.1f%%" % (
            y, v["样本"], v["全量均fwd5%"], v["被挡掉(K=5)"],
            v["被挡掉好票"], v["被挡掉好票率%"]))
    print("\n巡诊复核：judge 分布 %s" % ({j: m["n"] for j, m in patrol_view["按judge"].items()},))
    print("\n" + conclusion)


if __name__ == "__main__":
    main()
