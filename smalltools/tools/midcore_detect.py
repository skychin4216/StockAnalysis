# -*- coding: utf-8 -*-
"""阶段2：检测板块启动段 + 段内持续领涨票（中军）。

## 判据（用户 2026-11-29 口径，已简化）
不设市值/换手/机构门槛，游资连板票与小盘情绪龙一视同仁，只要"一直向上"。
一条候选必须同时满足：
  ① 段内累计收益进板块前 3（领涨）—— TOPN
  ② 段内 >=55% 的交易日上涨（UP_MIN）—— 剔除横盘后单日脉冲
  ③ 最大单日涨幅 <= 段内总涨幅的 50%（PULSE_MAX）—— 剔除一日游
  ④ 段内最大回撤 < 15%（MAX_DD）—— 剔除脉冲后崩塌票
段后 1/5/20 日收益**只作验证标签**，不参与判据（无未来函数）。

注：早期版本用"每日收益排名居板块前1/3≥60%"，实测普涨板块里领涨票
也会轮动休整，导致贵金属/机器人/小金属 0 中军。改为"上涨天数占比+脉冲贡献"
后更贴合"一直向上"的口径（原197只里93%同时满足新判据）。

启动段定义：板块合成 nav 的 20 日涨幅 >= 25% 且创 60 日新高，
以段末日 t1 记，段 = [t1-20, t1]；同一板块 40 日内去重。

## 输出
`data/_midcore_leaders.jsonl`  每行 = 一个 (板块,启动段,候选票) 评估；
  is_leader=true 即通过三判据的中军，false 为对照（如弹性大但被剔的票）。
用法：python smalltools/midcore_detect.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import io
import json
import os
from datetime import date

ROOT = _ROOT
STORE = os.path.join(ROOT, "data", "kline_store.json")
BOARD = os.path.join(ROOT, "data", "_board_members.json")
INDEX = os.path.join(ROOT, "data", "_midcore_board_index.json")
OUT = os.path.join(ROOT, "data", "_midcore_leaders.jsonl")

MIN_SEG_RET = 0.25   # 20日板块涨幅阈值
DEDUP_DAYS = 40      # 同板块启动段去重间隔（自然日）
TOPN = 3             # 段内收益排名前 N
UP_MIN = 0.55        # 段内上涨天数占比下限（剔除横盘+单日脉冲）
PULSE_MAX = 0.50     # 最大单日涨幅/段内总涨幅 上限（剔除一日游）
MAX_DD = 0.15        # 段内最大回撤上限（剔除脉冲后崩塌）
CAND_TOP = 6         # 每段保留评估的候选数（含未通过的对照）


def load_json(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def d2o(s):
    y, m, dd = s.split("-")
    return date(int(y), int(m), int(dd))


def seg_idx(nav, dates):
    """返回启动段列表 [(i0, i1, r20)]，i1 为段末。"""
    out = []
    last_end = None
    for i in range(60, len(nav)):
        r20 = nav[i] / nav[i - 20] - 1.0
        if r20 < MIN_SEG_RET:
            continue
        window = nav[max(0, i - 59): i + 1]
        if nav[i] < max(window) - 1e-9:
            continue
        if last_end and (d2o(dates[i]) - d2o(last_end)).days < DEDUP_DAYS:
            continue
        out.append((i - 20, i, r20))
        last_end = dates[i]
    return out


def stock_snaps(store, secid):
    v = store.get(secid)
    if not isinstance(v, dict):
        return {}
    out = {}
    for s in v.get("snaps", []):
        c = s.get("close")
        if c and c > 0:
            out[s["date"]] = c
    return out


def max_dd(series):
    peak = series[0]
    mdd = 0.0
    for x in series:
        if x > peak:
            peak = x
        mdd = max(mdd, (peak - x) / peak if peak > 0 else 0.0)
    return mdd


def fwd_ret(px, d_end, k):
    ds = sorted(px)
    if d_end not in px:
        return None
    i = ds.index(d_end)
    if i + k >= len(ds):
        return None
    return px[ds[i + k]] / px[d_end] - 1.0


def evaluate(store, members, idx, seg):
    i0, i1, r20 = seg
    dates = idx["dates"]
    seg_dates = dates[i0:i1 + 1]
    px = {}
    for secid in members:
        s = stock_snaps(store, secid)
        # 段内至少有 80% 交易日有数据
        if sum(1 for d in seg_dates if d in s) >= 0.8 * len(seg_dates):
            px[secid] = s
    if len(px) < 2:
        return []

    # 段内每日收益（供上涨天数占比 / 脉冲贡献计算）
    day_rets = {c: [] for c in px}
    for j in range(i0 + 1, i1 + 1):
        d_prev, d_cur = dates[j - 1], dates[j]
        for c, s in px.items():
            if d_prev in s and d_cur in s and s[d_prev] > 0:
                day_rets[c].append(s[d_cur] / s[d_prev] - 1.0)

    seg_rets = []
    for c, s in px.items():
        d0, d1 = seg_dates[0], seg_dates[-1]
        if d0 not in s or d1 not in s or s[d0] <= 0:
            continue
        seg_rets.append((s[d1] / s[d0] - 1.0, c))
    seg_rets.sort(reverse=True)
    if not seg_rets:
        return []

    rows = []
    for rank, (ret, c) in enumerate(seg_rets[:CAND_TOP], 1):
        s = px[c]
        series = [s[d] for d in seg_dates if d in s]
        mdd = max_dd(series) if len(series) >= 3 else 0.0
        dr = day_rets[c]
        up_ratio = sum(1 for x in dr if x > 0) / len(dr) if dr else 0.0
        max_up = max(dr) if dr and ret > 0 else 0.0
        pulse = max_up / ret if ret > 0 else 1.0
        ok1 = rank <= TOPN
        ok2 = up_ratio >= UP_MIN
        ok3 = pulse <= PULSE_MAX
        ok4 = mdd < MAX_DD
        name = store.get(c, {}).get("name", "")
        rows.append({
            "board": None,  # 由调用方填
            "start": seg_dates[0],
            "end": seg_dates[-1],
            "board_ret": round(r20, 4),
            "code": c,
            "name": name,
            "rank": rank,
            "seg_ret": round(ret, 4),
            "up_ratio": round(up_ratio, 3),
            "pulse": round(pulse, 3),
            "mdd": round(mdd, 4),
            "fwd5": round(fwd_ret(s, seg_dates[-1], 5), 4) if fwd_ret(s, seg_dates[-1], 5) is not None else None,
            "fwd20": round(fwd_ret(s, seg_dates[-1], 20), 4) if fwd_ret(s, seg_dates[-1], 20) is not None else None,
            "is_leader": bool(ok1 and ok2 and ok3 and ok4),
            "fail": "" if (ok1 and ok2 and ok3 and ok4) else ("|".join(x for x, ok in [("非前3", ok1), ("上涨不足", ok2), ("一日游脉冲", ok3), ("脉冲崩塌", ok4)] if not ok)),
        })
    return rows


def main():
    store = load_json(STORE)
    board = load_json(BOARD)
    data = load_json(INDEX)
    all_rows = []
    n_seg = 0
    for bname, idx in data["boards"].items():
        members = board.get(bname, [])
        segs = seg_idx(idx["nav"], idx["dates"])
        n_seg += len(segs)
        for seg in segs:
            rows = evaluate(store, members, idx, seg)
            for r in rows:
                r["board"] = bname
            all_rows.extend(rows)
    with io.open(OUT, "w", encoding="utf-8") as f:
        for r in all_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    leaders = [r for r in all_rows if r["is_leader"]]
    print("启动段数", n_seg, "评估候选", len(all_rows), "通过中军", len(leaders), "→", OUT)
    # 用户举例板块速览
    for b in ["贵金属", "黄金", "机器人", "印制电路板", "传媒", "视频媒体", "农产品加工", "小金属"]:
        rs = [r for r in leaders if r["board"] == b]
        if rs:
            print("  %-8s 中军段=%d 代表=%s" % (b, len(rs), ", ".join("%s@%s" % (r["name"], r["start"]) for r in rs[:3])))


if __name__ == "__main__":
    main()
