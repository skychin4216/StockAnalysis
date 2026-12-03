# -*- coding: utf-8 -*-
"""首板 × 新龙头(技/情/板) × 连板温度计 × 龙头扩散 → 短线效益对照回测（2026-11-10 用户需求②）。

三个思路的离线代理：
  ① 新龙头算法 = `_dragon_head.score_at(confirm=False)`（A技术3/B情绪4/C板块3，不看 T+1 避免未来函数）；
     门槛 adj>=7 且 emo>=3 且 非一字板否决（满分 9，confirm=False 少 1 分）。
  ② 连板温度计 = **滚动 60 交易日**「此前已完成首板事件的 D+1 涨停率」（只用当日已知事件，无未来函数）；
     热 >=12%（全历史中枢 14.4%）、冷 <10%（接力资金离场）。
  ③ 龙头扩散 = 同板块当日「上涨广度 >=0.6 且涨停数 >=2」或「板块 3 日涨幅超指数 2pp」
     （复用 `_dragon_head.sector_series` 的 up_ratio/lu_cnt/ret3，是 GSP 良性扩散的轻量代理）。

买入口径 **E2 = D+1 开盘（可执行）**；结果 = D+5 收盘 / D+1~D+5 区间最高（兑现权）。

输出 `data/_stats/first_limit_combo_bt.json`（窗口 2008~今 + 2021~今 各一组对照）。
用法：python smalltools/first_limit.first_limit_combo_bt.py
"""
import argparse
import collections
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

import numpy as np

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
OUT = os.path.join(os.path.dirname(TOOLS), "data", "_stats", "first_limit_combo_bt.json")

from dragon import dragon_head as D # noqa: E402


def events_of(P, S, smap, idx):
    """全池全历史 W5 首板事件 → list[dict]（含龙头分/板块扩散/滚动连板温度计）。"""
    LU, C, O, H = P.LU, P.C, P.O, P.H
    nd = len(P.dates)
    pos = {c: i for i, c in enumerate(P.codes)}
    raw = []
    for t in range(70, nd - 6):
        prev5 = LU[:, max(0, t - 5):t].sum(axis=1)
        hits = np.where(LU[:, t] & (prev5 == 0) & np.isfinite(C[:, t]))[0]
        for i in hits:
            i = int(i)
            e1 = float(C[i, t])
            e2 = float(O[i, t + 1]) if np.isfinite(O[i, t + 1]) else 0.0
            d5c = float(C[i, t + 5]) if np.isfinite(C[i, t + 5]) else 0.0
            hi = H[i, t + 1:t + 6]
            max5 = float(np.nanmax(hi)) if np.isfinite(hi).any() else 0.0
            if e1 <= 0 or e2 <= 0 or d5c <= 0 or max5 <= 0:
                continue
            code = P.codes[i]
            secs = smap.get(code) or []
            sec = secs[0] if secs else ""
            s = S.get(sec)
            up = float(s["up_ratio"][t]) if s else 0.0
            lu = float(s["lu_cnt"][t]) if s else 0.0
            r3 = float(s["ret3"][t]) if s else 0.0
            i3 = float(idx["C3"][t]) if np.isfinite(idx["C3"][t]) else 0.0
            diffusion_ok = (up >= 0.6 and lu >= 2) or (r3 > i3 + 2.0)
            try:
                sc = D.score_at(P, S, idx, smap, {}, i, t, confirm=False)
            except Exception:  # noqa: BLE001
                sc = None
            dragon_ok = bool(sc and sc["adj"] >= 7 and sc["emo"] >= 3 and not sc["veto"])
            raw.append({
                "code": code, "date": P.dates[t], "t": t,
                "e1": e1, "e2": e2, "d5c": d5c, "max5": max5,
                "d1lu": bool(LU[i, t + 1]),
                "dragon": dragon_ok, "diffusion": diffusion_ok,
                "adj": int(sc["adj"]) if sc else -1,
            })
    # 滚动连板温度计：只用「本事件日之前、且 D+1 结果已发生」的首板事件，无未来函数
    raw.sort(key=lambda x: x["t"])
    q = collections.deque()
    for e in raw:
        t = e["t"]
        while q and q[0][0] < t - 60:
            q.popleft()
        e["hot_rate"] = (sum(x[1] for x in q) / len(q)) if len(q) >= 20 else None
        e["temp_n"] = len(q)
        e["open_prem"] = (e["e2"] / e["e1"] - 1) * 100   # 次日开盘溢价（追高成本）
        q.append((t, 1 if e["d1lu"] else 0))
    return raw


def metrics(evs):
    n = len(evs)
    if n == 0:
        return {"n": 0}
    r5, hi5 = [], []
    for e in evs:
        r5.append((e["d5c"] / e["e2"] - 1) * 100)
        hi5.append(e["max5"] / e["e2"])
    wins = [r for r in r5 if r > 0]
    losses = [r for r in r5 if r <= 0]
    srt = sorted(r5)
    return {
        "n": n,
        "qual%": round(sum(1 for h in hi5 if h >= 1.001) / n * 100, 1),
        "good%": round(sum(1 for h in hi5 if h >= 1.01) / n * 100, 1),
        "exc%": round(sum(1 for h in hi5 if h >= 1.03) / n * 100, 1),
        "d5_win%": round(len(wins) / n * 100, 1),
        "avg_d5%": round(sum(r5) / n, 2),
        "med_d5%": round(srt[n // 2], 2),
        "pl": round((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)), 2)
        if wins and losses and sum(losses) != 0 else None,
    }


def groups_of(evs):
    hot = lambda e: e["hot_rate"] is not None and e["hot_rate"] >= 0.12  # noqa: E731
    cold = lambda e: e["hot_rate"] is not None and e["hot_rate"] < 0.10  # noqa: E731
    cheap = lambda e: e["open_prem"] <= 1.0   # 不打高开（唯一能控的成本，_dragon_head_bt 口径）  # noqa: E731
    g = {
        "A_全部首板(基线)": evs,
        "B_龙头≥7且情绪≥3": [e for e in evs if e["dragon"]],
        "C_龙头+温度计热≥12%": [e for e in evs if e["dragon"] and hot(e)],
        "D_龙头+热+扩散良性": [e for e in evs if e["dragon"] and hot(e) and e["diffusion"]],
        "E_龙头+温度计冷<10%": [e for e in evs if e["dragon"] and cold(e)],
        "F_仅温度计热(无龙头)": [e for e in evs if hot(e)],
        "G_仅扩散良性(无龙头)": [e for e in evs if e["diffusion"]],
        "H_仅不追高开(溢价≤1%)": [e for e in evs if cheap(e)],
        "I_冷+不追高开": [e for e in evs if cold(e) and cheap(e)],
        "J_龙头+冷+不追高开": [e for e in evs if e["dragon"] and cold(e) and cheap(e)],
        "K_热+不追高开": [e for e in evs if hot(e) and cheap(e)],
    }
    return {k: metrics(v) for k, v in g.items()}


def run(start="2008-01-01"):
    print("⏳ 构建面板 / 板块序列 …", flush=True)
    P = D.Panel(start=start)
    smap = D.load_sector_map()
    S = D.sector_series(P, smap)
    idx = P.index()
    print("面板 %d 只 / %d 日（%s ~ %s）" %
          (len(P.codes), len(P.dates), P.dates[0], P.dates[-1]), flush=True)
    evs = events_of(P, S, smap, idx)
    print("首板事件 %d 个；龙头命中 %d；扩散良性 %d" %
          (len(evs), sum(1 for e in evs if e["dragon"]), sum(1 for e in evs if e["diffusion"])), flush=True)
    windows = {
        "2008-今": groups_of(evs),
        "2021-今": groups_of([e for e in evs if e["date"] >= "2021-01-01"]),
    }
    rows_flat = [{"window": w, "group": k, **m} for w, gs in windows.items() for k, m in gs.items()]
    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "first_limit_combo_bt",
        "cmd": "python smalltools/first_limit.first_limit_combo_bt.py",
        "n": len(evs), "n_events": len(evs), "stocks": len(P.codes),
        "rows": rows_flat,
        "conclusion": "三思路叠加在「首板次日开盘买」场景均不提高短线效益：龙头≥7单用略差于基线；"
                      "连板温度计热≥12%（含扩散良性）显著恶化（全历史均-0.59~-1.03%）；"
                      "龙头扩散单因子无效。唯一稳定改善=【温度计冷<10% + 不追高开(开盘溢价≤1%)】："
                      "全历史 n=2166 胜52.2%/均+2.54%/盈亏比1.47（基线 48.1%/+1.40%/1.40），"
                      "近5年 n=823 胜50.3%/均+1.66%/1.46（基线 45.7%/+0.46%/1.31）。"
                      "→ 连板率是【反向择时】信号：冷=低吸窗口，热=高开接盘；新龙头算法应用回踩低吸而非首板追买。",
        "caliber": "首板=W5(前5日无涨停)；买入E2=D+1开盘(可执行)；结果=D+5收盘/区间最高；"
                   "龙头=_dragon_head.score_at(confirm=False) adj>=7&emo>=3&!veto；"
                   "温度计=滚动60日已完成首板的D+1涨停率(热>=12%/冷<10%,样本>=20)；"
                   "扩散=sector_series 上涨广度>=0.6且涨停>=2 或 板块ret3超指数2pp；"
                   "四档评级沿用_pick_grade(0.1/1/3%)按区间最高判定",
        "windows": windows,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for w, gs in windows.items():
        print("── %s ──" % w)
        for k, m in gs.items():
            print("%-24s n=%-5d 合格%.1f%% 良%.1f%% 优%.1f%% | D5胜%.1f%% 均%+.2f%% 中位%+.2f%% 盈亏比%s" % (
                k, m["n"], m.get("qual%", 0), m.get("good%", 0), m.get("exc%", 0),
                m.get("d5_win%", 0), m.get("avg_d5%", 0), m.get("med_d5%", 0), m.get("pl")))
    print("written:", OUT)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-01")
    run(ap.parse_args().start)
