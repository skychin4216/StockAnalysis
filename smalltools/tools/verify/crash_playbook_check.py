# -*- coding: utf-8 -*-
"""
大跌复盘纪录片《2026.10.18 历次大跌复盘与后续展望》结论验证（2026-10-18）

用 kline_store（上证 sh000001 + 全池个股，无未来函数）核对直播稿里的可证伪数字：
  A 本轮最大回撤 21.4% / 13 个交易日
  B 政策底买入 60日 +2.3%  vs  市场底买入 60日 +17%
  C 反弹兑现窗口（10/20/34/60/150 日）；150 日后二次探底
  D 反弹第一波「超跌/成长弹性最大」：个股按事件期跌幅分桶看反弹
  E 「三天不新低」作为参考信号的胜率
  F 干预（放量）后 5 日内出现市场底的概率（稿称 53%）

口径：
  · 事件：上证收盘较历史最高收盘回撤首次 ≤ -15%（同一事件 120 日内只取一次）
  · t0「政策底近似」= 首次触发日
  · t1「市场底」= t0 之后 60 个交易日内最低收盘日
  · 收益一律从 t0 / t1 的收盘价起算（无未来函数：判定 t1 用到了未来 60 日，
    故 B/C 是「事后标注的市场底」，用来验证"晚买更好"，不能当作可交易信号)

用法：python smalltools/verify/crash_playbook_check.py
输出：控制台 + data/_crash_playbook_check.txt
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

import json
import os
from collections import defaultdict

ROOT = _ROOT
IDX_CODE = "sh000001"
DD_TRIG = -15.0       # 触发回撤%
EVENT_GAP = 120       # 同一事件最小间隔（交易日）
LOOK_BOTTOM = 60      # 找市场底的窗口
FWD = (10, 20, 34, 60, 150)


def _ret(cl, i, k):
    if i + k >= len(cl) or cl[i] <= 0:
        return None
    return (cl[i + k] / cl[i] - 1) * 100


def load():
    st = json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))
    return st


def index_series(st):
    sn = (st.get(IDX_CODE) or {}).get("snaps") or []
    return ([b["date"][:10] for b in sn], [float(b["close"]) for b in sn],
            [float(b.get("volume") or 0) for b in sn])


def now_drawdown(dates, cl):
    """A：当前（最新交易日）自阶段高点的最大回撤与用时。"""
    if not cl:
        return {}
    # 近期高点：最近 250 日内最高收盘
    win = min(len(cl), 250)
    seg = cl[-win:]
    hi = max(seg)
    hi_i = len(cl) - win + seg.index(hi)
    cur = cl[-1]
    dd = (cur / hi - 1) * 100
    return {"high_date": dates[hi_i], "high": round(hi, 2), "last_date": dates[-1],
            "last": round(cur, 2), "dd_pct": round(dd, 2),
            "days": len(cl) - 1 - hi_i}


def events(dates, cl, vol):
    """识别历史上的股灾级回撤事件，返回 [(i0, i1)] 索引（i1=窗口内最低收盘）。"""
    peak = cl[0]
    ev = []
    i = 1
    while i < len(cl):
        peak = max(peak, cl[i])
        dd = (cl[i] / peak - 1) * 100 if peak else 0
        if dd <= DD_TRIG:
            # 判定此前 EVENT_GAP 日内是否已有事件
            if not ev or i - ev[-1][0] > EVENT_GAP:
                j = i
                best = i
                end = min(len(cl) - 1, i + LOOK_BOTTOM)
                for k in range(i, end + 1):
                    if cl[k] < cl[best]:
                        best = k
                ev.append((i, best))
            # 跳过本事件窗口
            i += LOOK_BOTTOM
            peak = cl[i - 1] if i - 1 < len(cl) else peak
            continue
        i += 1
    return ev


def main():
    st = load()
    dates, cl, vol = index_series(st)
    out = []
    out.append("数据：上证 %d 根（%s ~ %s）" % (len(cl), dates[0], dates[-1]))

    # ── A 本轮回撤 ──
    dd = now_drawdown(dates, cl)
    out.append("\n[A] 本轮自阶段高点回撤：高点 %s %.2f → 最新 %s %.2f = **%.2f%%**，用 **%d 个交易日**"
               % (dd["high_date"], dd["high"], dd["last_date"], dd["last"], dd["dd_pct"], dd["days"]))
    out.append("    稿称：21.4%% / 13 个交易日 → %s" %
               ("✅一致" if abs(dd["dd_pct"] + 21.4) <= 1.5 else "❌不一致(偏差>1.5pp)"))

    ev = events(dates, cl, vol)
    out.append("\n识别到回撤≥%d%%事件 %d 次：%s" % (
        -DD_TRIG, len(ev), ", ".join("%s→%s" % (dates[i0][:7], dates[i1][:7]) for i0, i1 in ev)))

    # ── B/C 政策底 vs 市场底 买入口径 ──
    out.append("\n[B/C] 买入位置 × 持有期收益（上证，%）")
    out.append("%-10s %6s | %s" % ("事件(政策底)", "样本", "".join(["%8s" % ("+%dd" % k) for k in FWD])))
    rows = []
    for i0, i1 in ev:
        if len(cl) - i1 <= max(FWD):
            continue
        r0 = [_ret(cl, i0, k) for k in FWD]
        r1 = [_ret(cl, i1, k) for k in FWD]
        rows.append((dates[i0][:7], r0, r1))
        out.append("%-10s %6s | %s" % (dates[i0][:7], "政策底",
                   "".join(["%8s" % ("—" if v is None else "%.2f" % v) for v in r0])))
        out.append("%-10s %6s | %s" % (dates[i0][:7], "市场底",
                   "".join(["%8s" % ("—" if v is None else "%.2f" % v) for v in r1])))
    if rows:
        def avg_of(idx, j):
            vs = [r[idx][j] for r in rows if r[idx][j] is not None]
            return (sum(vs) / len(vs)) if vs else None

        for label, idx in (("政策底", 1), ("市场底", 2)):
            cells = []
            for j in range(len(FWD)):
                a = avg_of(idx, j)
                cells.append("%8s" % ("—" if a is None else "%.2f" % a))
            out.append("%-10s %6s | %s" % ("平均", label, "".join(cells)))
    out.append("    稿称：政策底 60日 +2.3% / 市场底 60日 +17%；反弹平均 34 日，150 日后二次探底")

    # ── D 超跌弹性（个股，按事件期跌幅分桶）──
    out.append("\n[D] 反弹第一波：个股按「事件期跌幅」分桶 × 市场底后收益（%%）")
    buckets = defaultdict(lambda: defaultdict(list))
    for i0, i1 in ev:
        if len(cl) - i1 <= 60:
            continue
        for code, e in st.items():
            if code.startswith(("sh000", "sz399")):
                continue
            sn = e.get("snaps") or []
            if len(sn) < i1 + 61:
                continue
            c = [float(b["close"]) for b in sn]
            if c[i1] <= 0 or c[i1 - 60] <= 0:
                continue
            prev = (c[i1] / c[i1 - 60] - 1) * 100         # 事件期跌幅（负=跌得多）
            for k in (10, 20, 60):
                v = _ret(c, i1, k)
                if v is None:
                    continue
                buckets[_bucket(prev)]["f%d" % k].append(v)
    out.append("%-14s %7s %9s %9s %9s" % ("事件期跌幅", "样本", "后10日", "后20日", "后60日"))
    for b in ["跌>40%", "跌25~40%", "跌10~25%", "跌0~10%", "上涨"]:
        d = buckets.get(b)
        if not d:
            continue
        out.append("%-14s %7d %9.2f %9.2f %9.2f" % (
            b, len(d["f10"]),
            sum(d["f10"]) / len(d["f10"]), sum(d["f20"]) / len(d["f20"]), sum(d["f60"]) / len(d["f60"])))

    # ── E 三天不新低 ──
    out.append("\n[E] 「连续3日收盘不创前20日新低」信号（上证，事件下跌途中）")
    sig = []
    for i0, i1 in ev:
        if i1 - i0 < 10:
            continue
        for i in range(max(21, i0), i1 + 1):
            if i >= len(cl):
                break
            low20 = min(cl[i - 20:i])
            # 连续 3 日收盘 > 前20日最低（即未创新低）
            if i + 2 < len(cl) and all(cl[k] > low20 for k in (i, i + 1, i + 2)):
                v20 = _ret(cl, i, 20)
                v60 = _ret(cl, i, 60)
                if v20 is not None:
                    sig.append((dates[i][:7], v20, v60))
                break
    for d, v20, v60 in sig:
        out.append("   %s → 后20日 %s  后60日 %s" %
                   (d, "%.2f%%" % v20, ("—" if v60 is None else "%.2f%%" % v60)))
    if sig:
        vs = [x[1] for x in sig]
        out.append("   均值：后20日 %.2f%%（n=%d，胜率 %.0f%%）" %
                   (sum(vs) / len(vs), len(vs), sum(1 for v in vs if v > 0) / len(vs) * 100))

    # ── F 干预（放量）后 5 日内出现市场底的概率 ──
    out.append("\n[F] 放量干预日 → 后续 5 个交易日内是否出现阶段底（未来20日最低收盘落在前5日）")
    hit = tot = 0
    for i0, i1 in ev:
        for i in range(max(21, i0), min(len(cl) - 21, i1 + 1)):
            v20 = sum(vol[i - 20:i]) / 20.0
            if v20 <= 0 or vol[i] < 1.5 * v20:
                continue
            future = cl[i + 1:i + 21]
            if not future:
                continue
            lo = min(future)
            j = future.index(lo) + 1          # 相对 i 的偏移
            tot += 1
            if j <= 5:
                hit += 1
    out.append("   放量日 %d 个，其中 5 日内见阶段底 %d 个 = **%.1f%%**（稿称 53%%）" %
               (tot, hit, (hit / tot * 100) if tot else 0.0))

    txt = "\n".join(out)
    print(txt)
    open(os.path.join(ROOT, "data", "_crash_playbook_check.txt"), "w", encoding="utf-8").write(txt + "\n")


def _bucket(prev):
    if prev <= -40:
        return "跌>40%"
    if prev <= -25:
        return "跌25~40%"
    if prev <= -10:
        return "跌10~25%"
    if prev <= 0:
        return "跌0~10%"
    return "上涨"


if __name__ == "__main__":
    main()
