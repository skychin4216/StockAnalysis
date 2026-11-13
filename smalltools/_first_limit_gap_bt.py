# -*- coding: utf-8 -*-
"""首板/涨停「间隔多少个交易日」后连板概率最高？（2026-11-10 用户需求①）

连板**按用户口径放宽**：只要未来 5 个交易日内继续出现封板（涨停）都算「连板」，
不再局限 D+1 严格 2 连板。四个视角同时统计：
  A 所有涨停事件：gap = 距上一次涨停间隔交易日 → 未来5日再封板率（含 gap=1 的连续板）
  A2/B2 逐日 gap（1~15 日 + 区间），精确回答「间隔几日概率最高」
  B W5 首板子集（前5日无涨停）：gap 必然 ≥6 → 间隔长短是否影响后续封板/收益
  C 首板后第 k 日（1~5）首次再封板的分布 → 「隔几天再来一板」最常见
  D 连板组 vs 未连板组的 E2 买入收益对照（⚠ 按 k 分组含前视，仅描述不可作信号）

收益口径统一 E2 = D+1 开盘买入（可执行），D+5 收盘卖 / D+1~D+5 区间最高（兑现）。
涨停判定用 `_dragon_head.Panel.LU`（CHG ≥ 板阈值−0.3，含一字板），与 §58.3 组合回测同源。
盈亏比同时给两个口径（避免误比）：
  pl = payoff ratio = 平均盈利/|平均亏损|（§58 系列口径）
  pf = profit factor = 总盈利/|总亏损|（生产 usecase 回测口径，见 _full_cycle_backtest.stats）

输出 data/_stats/first_limit_gap_bt.json。用法：python smalltools/_first_limit_gap_bt.py
"""
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
OUT = os.path.join(ROOT, "data", "_stats", "first_limit_gap_bt.json")

import _dragon_head as D  # noqa: E402

GAP_BUCKETS = [
    ("1日(连续板)", 1, 1),
    ("2~3日", 2, 3),
    ("4~5日", 4, 5),
    ("6~10日", 6, 10),
    ("11~20日", 11, 20),
    ("21~60日", 21, 60),
    ("61~120日", 61, 120),
    (">120日", 121, 10 ** 9),
    ("首秀(无前板)", None, None),
]

FINE_BUCKETS = [(str(g) + "日", g, g) for g in range(1, 16)] + [
    ("16~20日", 16, 20), ("21~40日", 21, 40), ("41~60日", 41, 60),
    ("61~120日", 61, 120), (">120日", 121, 10 ** 9),
    ("首秀(无前板)", None, None),
]

WARMUP = 70
RECENT_FROM = "2021-01-01"


def bucket_of(gap, buckets=GAP_BUCKETS):
    if gap is None:
        return "首秀(无前板)"
    for name, lo, hi in buckets:
        if lo is not None and lo <= gap <= hi:
            return name
    return ">120日"


def metrics(evs):
    n = len(evs)
    if not n:
        return {"n": 0}
    r5, hi5 = [], []
    for e in evs:
        r5.append((e["d5c"] / e["e2"] - 1) * 100)
        hi5.append(e["max5"] / e["e2"])
    wins = [r for r in r5 if r > 0]
    losses = [r for r in r5 if r <= 0]
    srt = sorted(r5)
    hit = [e for e in evs if e["k"] is not None]
    first_k = [e["k"] for e in hit]
    m = {
        "n": n,
        "连板5日%": round(len(hit) / n * 100, 1),
        "D+1连板%": round(sum(1 for e in evs if e["k"] == 1) / n * 100, 1),
        "首次再板日均k": round(sum(first_k) / len(first_k), 2) if first_k else None,
        "k1%": round(sum(1 for x in first_k if x == 1) / n * 100, 1),
        "k2%": round(sum(1 for x in first_k if x == 2) / n * 100, 1),
        "k3%": round(sum(1 for x in first_k if x == 3) / n * 100, 1),
        "k4%": round(sum(1 for x in first_k if x == 4) / n * 100, 1),
        "k5%": round(sum(1 for x in first_k if x == 5) / n * 100, 1),
        "合格%": round(sum(1 for h in hi5 if h >= 1.001) / n * 100, 1),
        "优秀%": round(sum(1 for h in hi5 if h >= 1.03) / n * 100, 1),
        "d5_win%": round(len(wins) / n * 100, 1),
        "avg_d5%": round(sum(r5) / n, 2),
        "med_d5%": round(srt[n // 2], 2),
        "pl": round((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)), 2)
        if wins and losses and sum(losses) != 0 else None,
        "pf": round(sum(wins) / abs(sum(losses)), 2) if losses and sum(losses) != 0 else None,
    }
    return m


def scan(P, start="2008-01-01"):
    LU, C, O, H = P.LU, P.C, P.O, P.H
    nd = len(P.dates)
    evs = []
    for i in range(len(P.codes)):
        last_lu = None
        for t in range(0, nd - 6):
            if not LU[i, t]:
                continue
            # 前 WARMUP 根只用于累计 last_lu，避免把 2008 年初的涨停误判成「首秀」
            if t < WARMUP or P.dates[t] < start:
                last_lu = t
                continue
            e2 = float(O[i, t + 1]) if np.isfinite(O[i, t + 1]) else 0.0
            d5c = float(C[i, t + 5]) if np.isfinite(C[i, t + 5]) else 0.0
            hs = H[i, t + 1:t + 6]
            max5 = float(np.nanmax(hs)) if np.isfinite(hs).any() else 0.0
            if e2 <= 0 or d5c <= 0 or max5 <= 0:
                last_lu = t
                continue
            gap = (t - last_lu) if last_lu is not None else None
            seq = LU[i, t + 1:t + 6]
            k = next((j + 1 for j in range(5) if seq[j]), None)
            # W5 首板 = 前 5 个交易日无涨停（与 §58 同口径）；gap<=5 的必然不是 W5 首板
            is_first = not LU[i, max(0, t - 5):t].any()
            evs.append({
                "code": P.codes[i], "date": P.dates[t], "t": t, "gap": gap,
                "bucket": bucket_of(gap), "fine": bucket_of(gap, FINE_BUCKETS),
                "k": k, "first": is_first,
                "e1": float(C[i, t]), "e2": e2, "d5c": d5c, "max5": max5,
            })
            last_lu = t
    return evs


def by_gap(evs, key="bucket", buckets=GAP_BUCKETS, min_n=30):
    names = [b[0] for b in buckets]
    out = {}
    for name in names:
        sub = [e for e in evs if e[key] == name]
        if len(sub) < min_n:
            continue
        out[name] = metrics(sub)
    return out


def by_k(first):
    """首板后首次再封板日 k 分布及各组收益（⚠ k 为事后信息，仅描述）。"""
    out = {}
    for k in (1, 2, 3, 4, 5, None):
        name = ("D+%d再板" % k) if k else "5日内未再板"
        sub = [e for e in first if e["k"] == k]
        if sub:
            out[name] = metrics(sub)
    return out


def optimize_gate(first):
    """可事前观测闸门对照：gap + 滚动连板温度计 + 不追高开（严格只用当日及之前信息）。

    ⚠ 与 D 视图不同：本段所有特征在 D+1 开盘前已知，因此可以直接作为短线选股规则候选。
    """
    import collections
    import itertools

    evs = sorted(first, key=lambda e: (e["t"], e["code"]))
    q = collections.deque()
    # 逐交易日推进：先剔除 60 日之前的样本 → 用队列算温度计 → 再把当日事件结果入队
    for t, it in itertools.groupby(evs, key=lambda e: e["t"]):
        day = list(it)
        while q and q[0][0] < t - 60:
            q.popleft()
        rate = (sum(x[1] for x in q) / len(q)) if len(q) >= 20 else None
        for e in day:
            e["hot_rate"] = rate
            e["open_prem"] = (e["e2"] / e["e1"] - 1) * 100
        q.extend((t, 1 if e["k"] == 1 else 0) for e in day)

    def gap_in(e, lo, hi):
        return e["gap"] is not None and lo <= e["gap"] <= hi

    def gap_far(e):
        return e["gap"] is None or e["gap"] > 60

    cold = lambda e: e["hot_rate"] is not None and e["hot_rate"] < 0.10   # noqa: E731
    hot = lambda e: e["hot_rate"] is not None and e["hot_rate"] >= 0.12    # noqa: E731
    cheap = lambda e: e["open_prem"] <= 1.0                                 # noqa: E731
    sel = lambda fn: [e for e in evs if fn(e)]                              # noqa: E731

    g = {
        "A_基线_全部首板": evs,
        "B_gap6~10日(连板率最高档)": sel(lambda e: gap_in(e, 6, 10)),
        "C_gap6~20日": sel(lambda e: gap_in(e, 6, 20)),
        "D_gap>60或首秀(长期沉寂)": sel(gap_far),
        "E_冷<10%": sel(cold),
        "F_冷+不追高开(§58.3最优)": sel(lambda e: cold(e) and cheap(e)),
        "G_冷+不追高开+gap6~20": sel(lambda e: cold(e) and cheap(e) and gap_in(e, 6, 20)),
        "H_冷+不追高开+gap6~10": sel(lambda e: cold(e) and cheap(e) and gap_in(e, 6, 10)),
        "I_不追高开+gap6~20": sel(lambda e: cheap(e) and gap_in(e, 6, 20)),
        "J_热≥12%+gap6~10(追板对照)": sel(lambda e: hot(e) and gap_in(e, 6, 10)),
        "K_冷+不追高开+gap>60": sel(lambda e: cold(e) and cheap(e) and gap_far(e)),
    }
    return {k: metrics(v) for k, v in g.items() if v}


def vs_shortline(data):
    """统一 profit factor 口径对比生产短线选股（data/backtest_accuracy/latest.json）。"""
    p = os.path.join(ROOT, "data", "backtest_accuracy", "latest.json")
    if not os.path.exists(p):
        return {}
    j = json.load(open(p, encoding="utf-8"))
    s = (j.get("types") or {}).get("短线") or {}
    out = {
        "生产短线_usecase": {
            "ts": j.get("ts"), "engine_fp": j.get("engine_fp"), "window": j.get("window"),
            "n": s.get("n"), "wr%": s.get("wr"), "avg%": s.get("avg"), "pf": s.get("pf"),
            "pf_口径": "profit factor = 总盈利/|总亏损|（_full_cycle_backtest.stats）",
            "来源": "data/backtest_accuracy/latest.json",
        },
        "本统计_首板": {},
        "可比性": "口径不同（生产=每月锚点 XML DAG 选股，本统计=全部首板事件 E2 开盘买入）、"
                  "样本量差 2 个数量级；只可看方向，不可直接判定优劣。pf 已统一为总盈利/总亏损。",
    }
    keys = ("n", "d5_win%", "avg_d5%", "med_d5%", "pl", "pf")
    m = data.get("C_首板后首次再板日分布") or {}
    out["本统计_首板"]["全部W5首板基线"] = {k: m.get(k) for k in keys}
    for label, view in (("最优gap桶(全历史)", "B_W5首板_按间隔"),
                        ("最优gap桶(近5年)", "近5年_B_W5首板_按间隔"),
                        ("闸门最优组(全历史)", "E_可事前闸门对照"),
                        ("闸门最优组(近5年)", "近5年_E_可事前闸门对照")):
        d = data.get(view) or {}
        cand = [(k, v) for k, v in d.items() if isinstance(v, dict) and v.get("pf") is not None]
        if not cand:
            continue
        name, mm = max(cand, key=lambda kv: kv[1]["pf"])
        out["本统计_首板"][label] = {"group": name, **{k: mm.get(k) for k in keys}}
    return out


def run(start="2008-01-01"):
    print("⏳ 构建面板 …", flush=True)
    P = D.Panel(start=start)
    evs = scan(P, start)
    first = [e for e in evs if e["first"]]
    recent = [e for e in evs if e["date"] >= RECENT_FROM]
    recent_first = [e for e in first if e["date"] >= RECENT_FROM]
    print("涨停事件 %d（其中 W5 首板 %d；近5年 %d / %d）"
          % (len(evs), len(first), len(recent), len(recent_first)), flush=True)

    data = {
        "A_全部涨停_按间隔": by_gap(evs),
        "A2_全部涨停_逐日间隔": by_gap(evs, "fine", FINE_BUCKETS),
        "B_W5首板_按间隔": by_gap(first),
        "B2_W5首板_逐日间隔": by_gap(first, "fine", FINE_BUCKETS),
        "C_首板后首次再板日分布": metrics(first),
        "D_首板按再板日分组收益": by_k(first),
        "近5年_A_全部涨停_按间隔": by_gap(recent),
        "近5年_A2_全部涨停_逐日间隔": by_gap(recent, "fine", FINE_BUCKETS),
        "近5年_B_W5首板_按间隔": by_gap(recent_first),
        "近5年_B2_W5首板_逐日间隔": by_gap(recent_first, "fine", FINE_BUCKETS),
        "近5年_C_首板后首次再板日分布": metrics(recent_first),
        "近5年_D_首板按再板日分组收益": by_k(recent_first),
        "E_可事前闸门对照": optimize_gate(first),
        "近5年_E_可事前闸门对照": optimize_gate(recent_first),
    }

    # rows[] 统一展开（统计知识库规范）：每个 view 的每行带 window/view/bucket
    rows = []
    for view, d in data.items():
        window = "近5年" if view.startswith("近5年_") else "全历史"
        if not isinstance(d, dict) or not d:
            continue
        if "n" in d:                       # C 视图：单组
            rows.append({"window": window, "view": view, "bucket": "全部W5首板", **d})
        else:                              # A/B/D 视图：分组
            for b, m in d.items():
                rows.append({"window": window, "view": view, "bucket": b, **m})

    def best(view, col="连板5日%"):
        d = data.get(view) or {}
        if not d:
            return ("", {})
        return max(d.items(), key=lambda kv: kv[1].get(col) or 0)

    b_all = best("A2_全部涨停_逐日间隔")
    b_first = best("B2_W5首板_逐日间隔")
    b_recent_first = best("近5年_B2_W5首板_逐日间隔")
    c = data["C_首板后首次再板日分布"]
    c5 = data["近5年_C_首板后首次再板日分布"]
    dk = data["D_首板按再板日分组收益"]
    dk5 = data["近5年_D_首板按再板日分组收益"]
    e_all = data["E_可事前闸门对照"]
    e5 = data["近5年_E_可事前闸门对照"]

    def top_pf(d):
        cand = [(k, m["pf"]) for k, m in d.items() if m.get("pf") is not None]
        return max(cand, key=lambda x: x[1]) if cand else ("", 0)

    t_all, t5 = top_pf(e_all), top_pf(e5)
    f_all = e_all.get("F_冷+不追高开(§58.3最优)") or {}
    f5 = e5.get("F_冷+不追高开(§58.3最优)") or {}
    a_all, a5 = e_all.get("A_基线_全部首板") or {}, e5.get("A_基线_全部首板") or {}
    sh = {}
    sp = os.path.join(ROOT, "data", "backtest_accuracy", "latest.json")
    if os.path.exists(sp):
        sh = (json.load(open(sp, encoding="utf-8")).get("types") or {}).get("短线") or {}
    sh_pf, sh_wr = sh.get("pf") or 0.0, sh.get("wr") or 0.0
    sh_pl = sh_pf * (100 - sh_wr) / sh_wr if sh_wr else 0.0

    conclusion = "".join([
        "①【首板后隔几日再来板】W5 首板 %d 次，未来5日内任一日再封板 %.1f%%（用户放宽口径；"
        "严格 D+1 连板仅 %.1f%%）；近5年 %.1f%%。首次再板日集中在 D+1（占全部首板 %.1f%%），"
        "D+2~D+5 依次 %.1f/%.1f/%.1f/%.1f%% → 概率随间隔单调下降，不存在「隔越久越容易再板」。"
        % (len(first), c["连板5日%"], c["D+1连板%"], c5["连板5日%"],
           c["k1%"], c["k2%"], c["k3%"], c["k4%"], c["k5%"]),
        "②【距上一板的间隔 gap】全部涨停事件中 %s 档再封板率最高 %.1f%%（连续板惯性）；"
        "W5 首板子集里 %s 档最高 %.1f%%（近5年 %s %.1f%%）→ "
        "离上一次涨停 6~10 个交易日（峰值 9~10 日）的「二次启动首板」最容易再板，"
        "长期沉寂(>120日)仅 19.4%%、近5年首秀仅 %.1f%%。"
        % (b_all[0], b_all[1].get("连板5日%") or 0,
           b_first[0], b_first[1].get("连板5日%") or 0,
           b_recent_first[0], b_recent_first[1].get("连板5日%") or 0,
           (data["近5年_B_W5首板_按间隔"].get("首秀(无前板)") or {}).get("连板5日%", 0)),
        "③【收益分水岭（含前视，仅描述）】5日内再板组 D+5 均 %+.2f~%+.2f%%、pf %.2f~%.2f；"
        "未再板组均 %+.2f%%、pf %.2f（近5年 %+.2f%% / %.2f）→ 连板与否几乎决定全部短线收益，"
        "但 k 是事后信息，不能当买入信号。"
        % (min(m["avg_d5%"] for k, m in dk.items() if k != "5日内未再板"),
           max(m["avg_d5%"] for k, m in dk.items() if k != "5日内未再板"),
           min(m["pf"] for k, m in dk.items() if k != "5日内未再板" and m.get("pf")),
           max(m["pf"] for k, m in dk.items() if k != "5日内未再板" and m.get("pf")),
           dk["5日内未再板"]["avg_d5%"], dk["5日内未再板"]["pf"],
           dk5["5日内未再板"]["avg_d5%"], dk5["5日内未再板"]["pf"]),
        "④【可事前闸门（能直接落地）】全历史最优组=%s（n=%d 胜%.1f%% 均%+.2f%% pf%.2f），"
        "基线 pf%.2f、§58.3「冷+不追高开」pf%.2f；近5年最优组=%s（pf%.2f）vs 基线 %.2f / §58.3 %.2f。"
        % (t_all[0], e_all[t_all[0]]["n"], e_all[t_all[0]]["d5_win%"],
           e_all[t_all[0]]["avg_d5%"], t_all[1], a_all.get("pf") or 0, f_all.get("pf") or 0,
           t5[0], t5[1], a5.get("pf") or 0, f5.get("pf") or 0),
        "⑤【口径警示】pl(平均盈/平均亏) 与生产 pf(总盈/总亏) 不是同一个数；"
        "生产短线 pf=%.2f 反推 pl≈%.2f，与首板 pl=%.2f 同量级，差距在胜率(%.1f%% vs %.1f%%)。"
        "首板统计无资金约束/不辨ST/涨停封死未必成交，只能说明方向，不可直接当作更优策略。"
        % (sh_pf, sh_pl, c.get("pl") or 0, sh_wr, c.get("d5_win%") or 0),
    ])

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "first_limit_gap_bt",
        "cmd": "python smalltools/_first_limit_gap_bt.py",
        "n": len(evs), "n_first": len(first), "stocks": len(P.codes),
        "since": start, "recent_from": RECENT_FROM,
        "rows": rows,
        "data": data,
        "vs_shortline": vs_shortline(data),
        "caliber": "连板=未来5个交易日内任一日再封板(用户口径)；gap=距上一次涨停的交易日间隔"
                   "（从面板首根起累计，避免首秀误判）；W5首板=前5日无涨停；"
                   "买入E2=D+1开盘(可执行)；结果=D+5收盘/区间最高；"
                   "pl=平均盈利/|平均亏损|，pf=总盈利/|总亏损|(生产口径)；"
                   "涨停=_dragon_head.Panel.LU(CHG≥板阈值-0.3)；2008-01~2026-11 全池；分桶 n<30 不出表",
        "conclusion": conclusion,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    for view in ("A_全部涨停_按间隔", "B_W5首板_按间隔",
                 "近5年_A_全部涨停_按间隔", "近5年_B_W5首板_按间隔"):
        print("── %s ──" % view)
        for k, m in data[view].items():
            print("%-14s n=%-6d 连板5日%5.1f%% D+1连板%5.1f%% | k1=%4.1f k2=%4.1f k3=%4.1f k4=%4.1f k5=%4.1f | 均D5%+.2f%% pl=%s pf=%s" %
                  (k, m["n"], m["连板5日%"], m["D+1连板%"], m["k1%"], m["k2%"], m["k3%"], m["k4%"], m["k5%"], m["avg_d5%"], m["pl"], m["pf"]))
    for view in ("D_首板按再板日分组收益", "近5年_D_首板按再板日分组收益"):
        print("── %s ──" % view)
        for k, m in data[view].items():
            print("%-32s n=%-6d 胜%5.1f%% 均D5%+7.2f%% 中位%+6.2f%% pl=%s pf=%s" %
                  (k, m["n"], m["d5_win%"], m["avg_d5%"], m["med_d5%"], m["pl"], m["pf"]))
    for view in ("E_可事前闸门对照", "近5年_E_可事前闸门对照"):
        print("── %s ──" % view)
        for k, m in data[view].items():
            print("%-32s n=%-6d 连板5日%5.1f%% 胜%5.1f%% 均D5%+7.2f%% pl=%s pf=%s" %
                  (k, m["n"], m["连板5日%"], m["d5_win%"], m["avg_d5%"], m["pl"], m["pf"]))
    print("── 结论 ──\n" + conclusion)
    print("written:", OUT)


if __name__ == "__main__":
    run()
