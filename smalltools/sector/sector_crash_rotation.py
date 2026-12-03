# -*- coding: utf-8 -*-
"""板块「暴跌之后谁接力」统计 + 板块 20 日收益横截面预测（2026-10-29）。

用户问题：
  ① 回溯拟合，预测未来哪些板块可能起来；
  ② 统计「一个板块暴跌之后，哪一个板块会起来」（例：白酒、房地产）——
     A 股本质是化债/政策市，历史上每次拉的板块都有其道理，所以要看轮动的**条件**而非拍脑袋。

方法：
  · 板块等权指数：data/board_index.json 的行业/细分/概念成分 → kline_store 个股日K 等权平均（复用
    _sector_momentum_backtest 的口径），日期轴统一到上证交易日。
  · 暴跌事件：板块 20 日收益 <= -12%，同一板块 10 个交易日内只取一次。
  · 接力统计：事件后 20 日，各板块相对事件日的收益 → 「接力榜」（谁最常在暴跌后 20 日跑赢）。
  · 条件轮动矩阵：「暴跌板块 × 接力板块」平均超额，回答"白酒/银行崩了该买谁"。
  · 横截面预测：特征 = 20/60 日动量、距 250 日高、250 日位置分位、20 日波动、量能比；
    2016-2023 训练、2024-2026 样本外（报告 IC），再用最新截面打分 → 未来 20 日可能起来的板块。

输出：data/reports/sector_rotation_YYYYMMDD.{md,png}
用法： python smalltools/sector/sector_crash_rotation.py [--start 2016-01-01] [--thr -0.12]
"""
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import argparse
from datetime import date

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
from kline.kline_store import load_store  # noqa: E402

for _f in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
    if os.path.isfile(_f):
        try:
            font_manager.fontManager.addfont(_f)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=_f).get_name()
            break
        except Exception:
            pass
plt.rcParams["axes.unicode_minus"] = False

FOCUS = ["消费-白酒", "地产-开发", "金融-银行", "金融-证券", "周期-煤炭",
         "半导体-设计", "半导体-设备", "医药-CXO", "新能源-光伏", "新能源-电池",
         "消费-家电", "通信-光模块", "军工-航空"]

# board_index.json 的行业分类里没有「房地产开发」（只有房地产服务），而用户明确关心地产，
# 故用 kline_store 里确有全历史的地产龙头自建一个等权组。
CUSTOM = {
    "地产-开发": ["sz000002", "sh600048", "sz001979", "sh600383", "sz000069", "sz000656"],
    "白酒-龙头": ["sh600519", "sz000858", "sh600809", "sz000568", "sh603369"],
}


def build_boards(store, start):
    bi = json.load(open(os.path.join(ROOT, "data", "board_index.json"), encoding="utf-8"))
    boards = {}
    for bucket in ("subindustry", "industry", "concept"):
        for name, codes in (bi.get(bucket) or {}).items():
            key = name if bucket != "industry" else f"行业:{name}"
            if key in boards:
                continue
            series = {}
            n_used = 0
            for sid in codes:
                ent = store.get(sid)
                if not ent:
                    continue
                snaps = ent.get("snaps") or []
                if len(snaps) < 300:
                    continue
                d = {s["date"]: float(s.get("close") or 0) for s in snaps
                     if s.get("close") and s["date"] >= start}
                if len(d) >= 200:
                    series[sid] = d
                    n_used += 1
            if n_used < 2:
                continue
            boards[key] = (series, n_used)
    # 自建组（board_index 缺、但用户明确关心：地产开发 / 白酒龙头）
    for key, codes in CUSTOM.items():
        series = {}
        for sid in codes:
            ent = store.get(sid)
            if not ent:
                continue
            snaps = ent.get("snaps") or []
            if len(snaps) < 300:
                continue
            d = {s["date"]: float(s.get("close") or 0) for s in snaps
                 if s.get("close") and s["date"] >= start}
            if len(d) >= 200:
                series[sid] = d
        if len(series) >= 2:
            boards[key] = (series, len(series))
    return boards


def to_index(series_map, axis):
    """多只成分 → 等权合成指数。

    ⚠️ 必须用「收益合成法」而不是「价格平均法」：板块成分是滚动变化的（新股陆续上市、
    老股退市），直接平均价格会在成分变动那天产生跳变（实测会把半导体合出 20 日 -75% 的假暴跌）。
    故：每股先算自身日收益（异常 >±31% 视为除权/脏数据丢弃）→ 当日成分收益中位数 = 板块日收益
    → cumprod 成指数。
    """
    rets = []
    for m in series_map.values():
        arr = np.full(len(axis), np.nan)
        for i, dt in enumerate(axis):
            v = m.get(dt)
            if v and v > 0:
                arr[i] = v
        last = np.nan
        for i in range(len(arr)):          # 停牌/缺失前向填充
            if np.isnan(arr[i]):
                arr[i] = last
            else:
                last = arr[i]
        r = np.full(len(arr), np.nan)
        for i in range(1, len(arr)):
            if not np.isnan(arr[i]) and not np.isnan(arr[i - 1]) and arr[i - 1] > 0:
                x = arr[i] / arr[i - 1] - 1
                if abs(x) <= 0.31:
                    r[i] = x
        rets.append(r)
    if not rets:
        return np.full(len(axis), np.nan)
    M = np.vstack(rets)
    need = max(2, int(np.ceil(0.5 * M.shape[0])))
    idx = np.full(len(axis), np.nan)
    lvl = 100.0
    started = False
    for i in range(len(axis)):
        col = M[:, i]
        col = col[~np.isnan(col)]
        if len(col) < need:
            if started:
                idx[i] = lvl
            continue
        lvl *= (1.0 + float(np.median(col)))
        started = True
        idx[i] = lvl
    return idx


def feats(idx, i):
    """i 日截面的特征向量。"""
    if i < 260 or np.isnan(idx[i]) or np.isnan(idx[i - 250]):
        return None
    c = idx[i]
    m20 = c / idx[i - 20] - 1
    m60 = c / idx[i - 60] - 1
    win = idx[i - 249:i + 1]
    win = win[~np.isnan(win)]
    if len(win) < 200:
        return None
    hi = win.max()
    lo = win.min()
    pos = (c - lo) / (hi - lo) if hi > lo else 0.5
    rets = idx[i - 20:i + 1]
    vol = float(np.nanstd(np.diff(rets) / rets[:-1])) if len(rets) > 2 else 0.0
    # ⚠️ 不再放「距250日高」：它与「250日位置」是同一个量的单调变换（完全共线），
    # 同放会导致系数互相抵消、符号乱跳（首版就出现过「距高」和「位置」方向相反）。
    return np.array([m20, m60, pos, vol])


FN = ["动量20", "动量60", "250日位置", "20日波动"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--thr", type=float, default=-0.12)
    ap.add_argument("--market-thr", type=float, default=-0.06, help="全市场急跌阈值（上证20日跌幅）")
    ap.add_argument("--fwd", type=int, default=20)
    args = ap.parse_args()

    store = load_store()
    sh = store["sh000001"]["snaps"]
    axis = [s["date"] for s in sorted(sh, key=lambda x: x["date"]) if s["date"] >= args.start]
    print("交易日轴:", len(axis), axis[0], "→", axis[-1])

    boards_raw = build_boards(store, args.start)
    print("板块数:", len(boards_raw))

    idx_map = {}
    for name, (sm, n) in boards_raw.items():
        a = to_index(sm, axis)
        if np.count_nonzero(~np.isnan(a)) < 300:
            continue
        idx_map[name] = a
    names = sorted(idx_map.keys())
    print("可用板块:", len(names))

    fwd = args.fwd
    # 每日各板块 fwd 日收益矩阵
    R = np.full((len(axis), len(names)), np.nan)
    for j, nm in enumerate(names):
        a = idx_map[nm]
        for i in range(len(axis) - fwd):
            if not np.isnan(a[i]) and not np.isnan(a[i + fwd]) and a[i] > 0:
                R[i, j] = a[i + fwd] / a[i] - 1

    # 20 日动量
    M20 = np.full((len(axis), len(names)), np.nan)
    for j, nm in enumerate(names):
        a = idx_map[nm]
        for i in range(20, len(axis)):
            if not np.isnan(a[i]) and not np.isnan(a[i - 20]) and a[i - 20] > 0:
                M20[i, j] = a[i] / a[i - 20] - 1

    # ── 暴跌事件 ──
    events = []          # (i, board_idx)
    last_ev = {}
    for i in range(260, len(axis) - fwd):
        for j in range(len(names)):
            m = M20[i, j]
            if np.isnan(m) or m > args.thr:
                continue
            if i - last_ev.get(j, -999) < 10:
                continue
            last_ev[j] = i
            events.append((i, j))
    print("暴跌事件:", len(events), "（20日跌幅 ≤ %.0f%%）" % (args.thr * 100))

    # 事件后各板块收益（相对事件日）与横截面超额
    relay = {nm: [] for nm in names}     # 事件后收益（绝对）
    relay_rank = {nm: [] for nm in names}  # 在当日截面中的排名分位（0=最差，1=最好）
    pair = {}
    for (i, j) in events:
        row = R[i, :]
        if np.all(np.isnan(row)):
            continue
        med = np.nanmedian(row)
        order = np.argsort(np.where(np.isnan(row), -9, row))
        rank = {order[k]: k / max(1, len(order) - 1) for k in range(len(order))}
        for k, nm in enumerate(names):
            if np.isnan(row[k]):
                continue
            relay[nm].append(row[k])
            relay_rank[nm].append(rank[k])
            pair.setdefault((names[j], nm), []).append((axis[i], row[k] - med))

    # ── 横截面预测（2016-2023 训练 / 2024-2026 样本外）──
    X, Y, D = [], [], []
    for i in range(260, len(axis) - fwd, 5):     # 每 5 日一个截面，降相关
        row_r = R[i, :]
        if np.sum(~np.isnan(row_r)) < 10:
            continue
        fr, yr = [], []
        for j in range(len(names)):
            fv = feats(idx_map[names[j]], i)
            if fv is None or np.isnan(row_r[j]):
                continue
            fr.append(fv)
            yr.append(row_r[j])
        if len(fr) < 10:
            continue
        X.append(np.array(fr))
        Y.append(np.array(yr))
        D.append(axis[i])

    coef = None
    ic_oos = []
    oos_buckets = []
    if X:
        def fit(Xs, Ys):
            A = np.vstack([np.column_stack([x, np.ones(len(x))]) for x in Xs])
            b = np.concatenate(Ys)
            return np.linalg.lstsq(A, b, rcond=None)[0]

        tr = [k for k, d in enumerate(D) if d < "2024-01-01"]
        te = [k for k, d in enumerate(D) if d >= "2024-01-01"]
        if len(tr) >= 30:
            c = fit([X[k] for k in tr], [Y[k] for k in tr])
            coef = c
            buckets = [[] for _ in range(5)]     # 样本外 5 分层：实际收益
            for k in te:
                pred = X[k] @ c[:-1] + c[-1]
                act = Y[k]
                if len(pred) < 10:
                    continue
                pr = np.argsort(np.argsort(pred))
                ar = np.argsort(np.argsort(act))
                ic = np.corrcoef(pr, ar)[0, 1]
                if not np.isnan(ic):
                    ic_oos.append((D[k], ic))
                q = np.argsort(np.argsort(pred)) * 5 // len(pred)
                for p, a, qq in zip(pred, act, q):
                    buckets[int(qq)].append(float(a))
            oos_buckets = [float(np.mean(b)) * 100 if b else float("nan") for b in buckets]
            # 全样本重拟合（用于当前预测）
            coef = fit(X, Y)
        else:
            oos_buckets = []

    # ── 当前截面 ──
    i_now = len(axis) - 1
    cur = []
    for j, nm in enumerate(names):
        fv = feats(idx_map[nm], i_now)
        if fv is None:
            continue
        m20 = M20[i_now, j]
        a = idx_map[nm]
        win = a[i_now - 249:i_now + 1]
        win = win[~np.isnan(win)]
        hi, lo = win.max(), win.min()
        pos = (a[i_now] - lo) / (hi - lo) if hi > lo else 0.5
        score = float(fv @ coef[:-1] + coef[-1]) if coef is not None else float("nan")
        cur.append(dict(name=nm, m20=float(m20) if not np.isnan(m20) else 0.0,
                        score=score, pos=pos, dist_hi=a[i_now] / hi - 1))
    cur.sort(key=lambda r: -(r["score"] if r["score"] == r["score"] else -9))

    # ── 输出 ──
    lines = []
    lines.append(f"# 板块暴跌 → 谁接力 & 未来 20 日板块前瞻（{date.today()}）\n")
    lines.append(f"样本：{axis[0]} ~ {axis[-1]}，{len(names)} 个板块（等权合成），"
                 f"暴跌事件 {len(events)} 个（20日跌幅 ≤ {args.thr*100:.0f}%）\n")
    lines.append("> ⚠️ 等权小样本合成指数（多数板块成分 2~10 只）波动被放大，**看排序/方向，不要看绝对幅度**。\n")

    lines.append("## 一、接力榜：暴跌后 20 日，谁最常跑赢（全事件平均）\n")
    lines.append("| 板块 | 平均收益% | 胜率(>0)% | 平均截面分位 | 事件数 |")
    lines.append("|---|---|---|---|---|")
    rank_rows = []
    for nm in names:
        v = relay[nm]
        if len(v) < 80:
            continue
        rank_rows.append((nm, float(np.mean(v)) * 100, 100.0 * float(np.mean(np.array(v) > 0)),
                          float(np.mean(relay_rank[nm])), len(v)))
    rank_rows.sort(key=lambda r: -r[3])
    for nm, mr, wr, mrk, n in rank_rows[:18]:
        lines.append("| %s | %+.2f | %.0f | %.2f | %d |" % (nm, mr, wr, mrk, n))

    lines.append("\n## 二、条件轮动：某板块暴跌后，谁接力最猛（平均超额%）\n")
    for src in FOCUS:
        if src not in names:
            lines.append(f"\n### {src}\n- ⚠️ 该板块无足够成分历史，跳过")
            continue
        j_src = names.index(src)
        rows = []
        for k, nm in enumerate(names):
            v = pair.get((src, nm))
            if not v or len(v) < 15:
                continue
            vals = np.array([x[1] for x in v])
            a = [x[1] for x in v if x[0] < "2021-01-01"]
            b = [x[1] for x in v if x[0] >= "2021-01-01"]
            same = "✅" if (a and b and (np.mean(a) > 0) == (np.mean(b) > 0)) else "⚠️"
            rows.append((nm, float(np.mean(vals)) * 100, float(np.median(vals)) * 100,
                         len(v), same, (float(np.mean(a)) * 100 if a else float("nan")),
                         (float(np.mean(b)) * 100 if b else float("nan"))))
        if not rows:
            lines.append(f"\n### {src}\n- 无足够事件")
            continue
        rows.sort(key=lambda r: -r[1])
        ev_n = sum(1 for (i, j) in events if j == j_src)
        lines.append(f"\n### {src}（暴跌事件 {ev_n} 次）")
        lines.append("- 接力最强：" + "、".join(
            f"{nm}(均值{mr:+.1f}%/中位{md:+.1f}%{same})" for nm, mr, md, _, same, _, _ in rows[:5]))
        lines.append("- 接力最弱：" + "、".join(
            f"{nm}({mr:+.1f}%)" for nm, mr, md, _, same, _, _ in rows[-3:]))
        best = rows[0]
        lines.append(f"- 拐点提示：{src} 自己暴跌后 20 日 均值 {best[1]:+.1f}%；"
                     f"分段 2016-2020 {best[5]:+.1f}% / 2021-2026 {best[6]:+.1f}%（{best[4]}）")

    # ── 二·B 全市场急跌（上证 20 日跌幅 ≤ market_thr）后的板块接力 ──
    sh_close = {}
    for s in store["sh000001"]["snaps"]:
        if s.get("close") and s["date"] >= args.start:
            sh_close[s["date"]] = float(s["close"])
    shc = np.array([sh_close.get(d, np.nan) for d in axis])
    sh_m20 = np.full(len(axis), np.nan)
    for i in range(20, len(axis)):
        if not np.isnan(shc[i]) and not np.isnan(shc[i - 20]) and shc[i - 20] > 0:
            sh_m20[i] = shc[i] / shc[i - 20] - 1
    mkt_ev = []
    lastm = -999
    for i in range(260, len(axis) - fwd):
        if np.isnan(sh_m20[i]) or sh_m20[i] > args.market_thr:
            continue
        if i - lastm < 20:
            continue
        lastm = i
        mkt_ev.append(i)
    mkt_relay = {nm: [] for nm in names}
    for i in mkt_ev:
        row = R[i, :]
        med = np.nanmedian(row)
        for k, nm in enumerate(names):
            if not np.isnan(row[k]):
                mkt_relay[nm].append(row[k] - med)
    lines.append(f"\n## 二·B 全市场急跌（上证 20 日跌幅 ≤ {args.market_thr*100:.0f}%）后的板块接力\n")
    lines.append(f"事件 {len(mkt_ev)} 次；当前上证 20 日跌幅 "
                 f"{(sh_m20[-1]*100 if not np.isnan(sh_m20[-1]) else float('nan')):+.1f}%"
                 f"{'（已触发）' if (not np.isnan(sh_m20[-1]) and sh_m20[-1] <= args.market_thr) else ''}\n")
    mrows = []
    for nm in names:
        v = mkt_relay[nm]
        if len(v) < 10:
            continue
        mrows.append((nm, float(np.mean(v)) * 100, float(np.median(v)) * 100, len(v)))
    mrows.sort(key=lambda r: -r[1])
    lines.append("| 板块 | 急跌后20日超额均值% | 中位% | 事件数 |")
    lines.append("|---|---|---|---|")
    for nm, mr, md, n in mrows[:15]:
        lines.append("| %s | %+.2f | %+.2f | %d |" % (nm, mr, md, n))
    lines.append("\n最弱 5 个：" + "、".join(f"{nm}({mr:+.1f}%)" for nm, mr, md, n in mrows[-5:]))

    lines.append("\n## 三、横截面预测：未来 20 日可能起来的板块\n")
    if coef is not None:
        lines.append("模型：OLS 横截面回归（特征 " + " / ".join(FN) + "）；"
                     "2016-2023 训练、2024-2026 样本外。")
        if ic_oos:
            ics = [x[1] for x in ic_oos]
            lines.append(f"- 样本外 IC：均值 {np.mean(ics):+.3f}，IC>0 占比 {100.0*np.mean(np.array(ics)>0):.0f}%，"
                         f"截面数 {len(ics)}")
        if oos_buckets and oos_buckets[0] == oos_buckets[0]:
            lines.append("- 样本外 5 分层（按预测分 Q1=最低 → Q5=最高）实际 20 日收益%："
                         + " | ".join(f"Q{k+1} {v:+.2f}" for k, v in enumerate(oos_buckets))
                         + f"，Q5-Q1 = {oos_buckets[-1] - oos_buckets[0]:+.2f}pp")
        lines.append("- 回归系数：" + "、".join(f"{FN[k]}={coef[k]:+.4f}" for k in range(len(FN))))
    lines.append("\n| 排名 | 板块 | 预测20日收益% | 20日动量% | 250日位置 | 距250日高% |")
    lines.append("|---|---|---|---|---|---|")
    for k, r in enumerate(cur[:15], 1):
        lines.append("| %d | %s | %+.2f | %+.1f | %.2f | %.1f |" % (
            k, r["name"], r["score"] * 100, r["m20"] * 100, r["pos"], r["dist_hi"] * 100))
    lines.append("\n**已深跌但位置低（超跌候选，等企稳）**：" + "、".join(
        f"{r['name']}(20日{r['m20']*100:+.0f}%,位置{r['pos']:.2f})"
        for r in sorted(cur, key=lambda x: x["m20"])[:8]))
    lines.append("\n**已深跌且位置也低但预测分居前（左侧优先观察）**：" + "、".join(
        f"{r['name']}(位置{r['pos']:.2f},预测{r['score']*100:+.1f}%)"
        for r in cur[:12] if r["pos"] < 0.5) or "无")

    # ── 四、往年「拉谁」：每年最强/最弱板块 ──
    lines.append("\n## 四、往年「拉谁」：每年最强/最弱板块（等权合成指数年内涨幅）\n")
    ymap = {}
    for i, d in enumerate(axis):
        ymap.setdefault(d[:4], []).append(i)
    for y in sorted(ymap):
        idxs = ymap[y]
        if len(idxs) < 60:
            continue
        i0, i1 = idxs[0], idxs[-1]
        perf = []
        for nm in names:
            a = idx_map[nm]
            if np.isnan(a[i0]) or np.isnan(a[i1]) or a[i0] <= 0:
                continue
            perf.append((nm, (a[i1] / a[i0] - 1) * 100))
        if len(perf) < 10:
            continue
        perf.sort(key=lambda r: -r[1])
        tag = "（至今）" if y == axis[-1][:4] else ""
        lines.append(f"- **{y}**{tag} 最强：" + "、".join(f"{nm}{v:+.0f}%" for nm, v in perf[:4])
                     + " ｜ 最弱：" + "、".join(f"{nm}{v:+.0f}%" for nm, v in perf[-3:]))

    os.makedirs(os.path.join(ROOT, "data", "reports"), exist_ok=True)
    md = os.path.join(ROOT, "data", "reports", f"sector_rotation_{date.today().strftime('%Y%m%d')}.md")
    open(md, "w", encoding="utf-8").write("\n".join(lines))

    # ── 图 ──
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5, 7.0))
    top = cur[:20]
    ax1.barh([r["name"] for r in top][::-1], [r["score"] * 100 for r in top][::-1],
             color=["#C62828" if r["score"] > 0 else "#1B7A3D" for r in top][::-1])
    ax1.axvline(0, color="#444", lw=0.9)
    ax1.set_title("横截面模型预测未来 20 日板块收益 %（Top20）", fontsize=12)
    ax1.grid(axis="x", alpha=0.25)

    show = [r[0] for r in rank_rows[:15]]
    mat = np.zeros((len(show), len(show)))
    for a, s1 in enumerate(show):
        for b, s2 in enumerate(show):
            v = pair.get((s1, s2))
            mat[a, b] = (float(np.mean([x[1] for x in v])) * 100
                         if v and len(v) >= 15 else np.nan)
    im = ax2.imshow(mat, cmap="RdYlGn", vmin=-3, vmax=3)
    ax2.set_xticks(range(len(show)))
    ax2.set_xticklabels(show, rotation=90, fontsize=7)
    ax2.set_yticks(range(len(show)))
    ax2.set_yticklabels(show, fontsize=7)
    ax2.set_title("暴跌板块(行) → 接力板块(列) 平均超额 %", fontsize=12)
    fig.colorbar(im, ax=ax2, fraction=0.045)
    fig.tight_layout()
    png = os.path.join(ROOT, "data", "reports", f"sector_rotation_{date.today().strftime('%Y%m%d')}.png")
    fig.savefig(png, dpi=130)
    print("报告:", md)
    print("图:", png)
    print("\n".join(lines[:8]))
    print("...\n" + "\n".join(lines[-22:]))


if __name__ == "__main__":
    main()
