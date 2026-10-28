# -*- coding: utf-8 -*-
"""集合竞价 L1 因子（2026-10-28）—— 只用 Level-1 就能算的两件事

## 能算的（L1 足够）
1. **gap = 开盘价/昨收 − 1**：开盘集合竞价的结果（09:25 撮合价）。
   历史完全可回算（kline_store 有 open + 前一日 close）→ **可回测**，`--bt` 直接分桶验证。
2. **竞价量比 = 竞价成交量(手) / 近5日日均量(手)**：
   腾讯分时接口（`web.ifzq.gtimg.cn/appstock/app/minute`）首行 `0930` 的**累计量**
   = 集合竞价成交 + 开盘后第 1 分钟成交（累计量从 09:25 起算，实测末行累计量≈快照 volume），
   所以它是**竞价量的上界近似**（多数票竞价量占首分钟大头）。历史日不可回补 —— 每天 `--record` 攒台账。

## 拿不到（需 Level-2，本模块不实现）
- 竞价大单净额、09:20 前撤单率、09:24–09:25 价格跃迁 —— 要券商给 API 级 L2 才有意义，
  多数券商只给终端不给 API，且本项目未接股票柜台网关，故留空不假装实现。

## 用法
    python smalltools/_auction.py --probe 600188,002142      # 原始字段全量 dump（9:15-9:25 跑，验 L1 有无虚拟开盘价）
    python smalltools/_auction.py --live                     # 实时 gap + 竞价量比（默认持仓；--codes 指定）
    python smalltools/_auction.py --bt                       # 全池 gap 分桶前向收益（可回测的那一半）
    python smalltools/_auction.py --record                   # 落当日竞价台账 data/_auction/YYYYMMDD.jsonl
"""
import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from _rt_quote import _norm, rt_quote  # noqa: E402

DATA = os.path.join(ROOT, "data")
LEDGER_DIR = os.path.join(DATA, "_auction")
GAP_BT_JSON = os.path.join(DATA, "_auction_gap_bt.json")
HOLDINGS = os.path.join(DATA, "_holdings.json")

MINUTE_URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=%s"
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}

# gap 分桶（百分点）。除权假跳空用 ±25% 粗滤（kline_store 未复权）
BUCKETS = [(-99, -5), (-5, -3), (-3, -1), (-1, -0.2),
           (-0.2, 0.2), (0.2, 1), (1, 3), (3, 5), (5, 99)]
SPLIT_GUARD = 25.0


def _bare(c):
    c = str(c or "").lower()
    return c[2:] if len(c) > 6 else c


def _load_store():
    from _kline_store import load_store
    return load_store()


def _holdings_codes():
    try:
        with open(HOLDINGS, encoding="utf-8") as f:
            d = json.load(f)
        hs = d.get("holdings") if isinstance(d, dict) else d
        return [_norm(str(h.get("code") or "")) for h in (hs or []) if h.get("code")]
    except Exception:  # noqa: BLE001
        return []


# ────────────────────────── 实时（当日） ──────────────────────────

def minute_first(code):
    """分时首行 → {time, price, cum_vol(手)}；失败返回 None。

    首行是 0930，累计量从集合竞价成交起算（实测末行累计≈快照 volume）。
    """
    import requests
    c = _norm(code)
    try:
        r = requests.get(MINUTE_URL % c, timeout=10, headers=UA)
        node = (r.json().get("data") or {}).get(c) or {}
        rows = ((node.get("data") or {}).get("data")) or []
        if not rows:
            return None
        f = rows[0].split()
        return {"time": f[0], "price": float(f[1]), "cum_vol": float(f[2]),
                "cum_amount": float(f[3]) if len(f) > 3 else 0.0}
    except Exception:  # noqa: BLE001
        return None


def prev5_avg_vol(snaps):
    """近 5 个交易日日均量（手）；不含当日。"""
    vols = [float(s.get("volume") or 0) for s in snaps[-5:]]
    vols = [v for v in vols if v > 0]
    return sum(vols) / len(vols) if vols else 0.0


def live(codes=None):
    """实时竞价因子。返回 [{code,name,pre_close,open,gap_pct,vol_auction,vol5,vol_ratio,phase}]。"""
    codes = codes or _holdings_codes()
    if not codes:
        return []
    q = rt_quote(codes)
    if q.get("_err"):
        return [{"error": q["_err"]}]
    store = _load_store()
    out = []
    for c, d in q.items():
        snaps = (store.get(c) or {}).get("snaps") or []
        pre, op = d.get("pre_close") or 0.0, d.get("open") or 0.0
        mf = minute_first(c)
        vol_a = mf["cum_vol"] if mf else 0.0
        v5 = prev5_avg_vol(snaps)
        # open=0 说明还没到 09:25（竞价未撮合），此时 gap 无意义
        gap = (op / pre - 1) * 100 if (pre and op) else None
        ratio = (vol_a / v5) if (v5 and vol_a) else None
        out.append({
            "code": c, "name": d.get("name") or c,
            "pre_close": pre, "open": op, "price": d.get("price"),
            "gap_pct": None if gap is None else round(gap, 2),
            "vol_auction": round(vol_a, 0), "vol5": round(v5, 0),
            "vol_ratio": None if ratio is None else round(ratio, 4),
            "vol_pct": None if ratio is None else round(ratio * 100, 2),
            "phase": "已撮合" if op else "未撮合(09:25前)",
            "minute_time": (mf or {}).get("time"),
        })
    out.sort(key=lambda x: -(x.get("vol_ratio") or 0))
    return out


# ────────────────────────── 历史（可回测） ──────────────────────────

def _bucket(gap):
    for lo, hi in BUCKETS:
        if lo <= gap < hi:
            return "%+.0f~%+.0f" % (lo, hi) if lo > -99 and hi < 99 else (
                "<=%+.0f" % hi if lo <= -99 else ">=%+.0f" % lo)
    return "?"


def gap_bt(step=5, min_hist=60, verbose=True):
    """全池 gap 分桶 × 以开盘价买入的前向 1/3/5 日收益（无未来函数）。

    基准价 = 当日 open（= 竞价成交价，你在 09:25 能拿到的价）。
    """
    store = _load_store()
    buckets = {}
    total = 0
    for code, ent in store.items():
        snaps = ent.get("snaps") or []
        n = len(snaps)
        if n < min_hist + 6:
            continue
        for i in range(min_hist, n - 5, step):
            pc = float(snaps[i - 1].get("close") or 0)
            op = float(snaps[i].get("open") or 0)
            if pc <= 0 or op <= 0:
                continue
            gap = (op / pc - 1) * 100
            if abs(gap) > SPLIT_GUARD:      # 除权/拆股假跳空，剔除
                continue
            try:
                r1 = (float(snaps[i]["close"]) / op - 1) * 100
                r3 = (float(snaps[i + 2]["close"]) / op - 1) * 100
                r5 = (float(snaps[i + 4]["close"]) / op - 1) * 100
            except (TypeError, ValueError, KeyError):
                continue
            b = buckets.setdefault(_bucket(gap), [])
            b.append((r1, r3, r5, gap))
            total += 1
    rows = []
    for (lo, hi) in BUCKETS:
        k = "%+.0f~%+.0f" % (lo, hi) if lo > -99 and hi < 99 else (
            "<=%+.0f" % hi if lo <= -99 else ">=%+.0f" % lo)
        arr = buckets.get(k) or []
        if not arr:
            continue
        n = len(arr)
        rows.append({
            "bucket": k, "n": n,
            "r1": round(sum(a[0] for a in arr) / n, 2),
            "r3": round(sum(a[1] for a in arr) / n, 2),
            "r5": round(sum(a[2] for a in arr) / n, 2),
            "wr5": round(sum(1 for a in arr if a[2] > 0) / n * 100, 1),
            "wr1": round(sum(1 for a in arr if a[0] > 0) / n * 100, 1),
        })
    doc = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "samples": total, "step": step,
           "note": "基准=当日开盘价（竞价成交价）；kline_store 未复权，|gap|>25% 视为除权剔除",
           "rows": rows}
    if verbose:
        print("\n集合竞价 gap 分桶（n=%d 采样点，基准=开盘价买入）" % total)
        print("-" * 78)
        print("%-12s %8s %8s %8s %8s %8s" % ("gap区间%", "n", "T+1", "T+3", "T+5", "T+5胜率"))
        for r in rows:
            print("%-12s %8d %+8.2f %+8.2f %+8.2f %7.1f%%"
                  % (r["bucket"], r["n"], r["r1"], r["r3"], r["r5"], r["wr5"]))
        print("-" * 78)
        best = max(rows, key=lambda x: x["r5"]) if rows else None
        worst = min(rows, key=lambda x: x["r5"]) if rows else None
        if best and worst:
            print("T+5 最强 gap 区间：%s（%+.2f%%）｜最弱：%s（%+.2f%%）"
                  % (best["bucket"], best["r5"], worst["bucket"], worst["r5"]))
    return doc


# ────────────────────────── 探针 / 台账 ──────────────────────────

def probe(codes):
    """原始字段全量 dump —— 用来回答「09:15–09:25 沪深 L1 到底推什么」。"""
    import requests
    norm = [_norm(c) for c in codes]
    url = "https://qt.gtimg.cn/q=" + ",".join(norm)
    try:
        r = requests.get(url, timeout=10, headers=UA)
        r.encoding = "gbk"
    except Exception as e:  # noqa: BLE001
        print("抓取失败：%s" % e)
        return
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("探针时间 %s（集合竞价 09:15–09:25 / 连续竞价 09:30–15:00）" % stamp)
    for line in r.text.strip().split(";"):
        line = line.strip()
        if "=" not in line:
            continue
        code = line.split("=")[0].replace("v_", "").strip()
        raw = line.split('"')[1] if '"' in line else ""
        f = raw.split("~")
        print("\n=== %s 共 %d 字段 ===" % (code, len(f)))
        for i, v in enumerate(f):
            if i < 60:      # 前 60 个是价量核心字段，后面是杂项
                print("  [%02d] %s" % (i, v))
        print("  关键位判读：price=f3=%s pre_close=f4=%s open=f5=%s "
              "volume=f6=%s time=f30=%s" % (f[3] if len(f) > 4 else "?",
                                             f[4] if len(f) > 5 else "?",
                                             f[5] if len(f) > 6 else "?",
                                             f[6] if len(f) > 6 else "?",
                                             f[30] if len(f) > 30 else "?"))
        mf = minute_first(code)
        print("  分时首行：%s" % (mf,))


def record(rows=None):
    codes = None
    rows = rows if rows is not None else live(codes)
    codes = codes or [r.get("code") for r in rows if r.get("code")]
    os.makedirs(LEDGER_DIR, exist_ok=True)
    p = os.path.join(LEDGER_DIR, datetime.now().strftime("%Y%m%d") + ".jsonl")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    with open(p, "a", encoding="utf-8") as f:
        for r in rows:
            if not r.get("code"):
                continue
            r["ts"] = ts
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    print("台账 +%d 行 → %s" % (n, p))
    return p


# ────────────────────────── 执行层 gap 判定（09:25 撮合后） ──────────────────────────
# 实证见 docs/大盘环境与节日统计手册.md §14（33.4 万采样，基准=开盘价买入）：
#   gap<=-5 → T+5 +4.57%/胜率50.6%；-5~-3 → +1.02%；-1~0 仅 +0.45%
#   gap>=+5 → 当日 T+1 -0.84%（开盘价接货当天就亏）；+3~+5 胜率仅 46.8%
# ⚠ 只对「**买入日**开盘 gap」成立 —— DAG 在 EOD 选股时算的 gap 是扫描日的，不能替代它。
#   所以判定必须发生在 09:25 之后（此时今日开盘价已定），由本函数负责。

def gap_decision(gap_pct):
    """gap% → {action, score_delta, tag}。action: block / cut / add / add_half / keep。"""
    if gap_pct is None:
        return {"action": "keep", "score_delta": 0.0, "tag": ""}
    g = float(gap_pct)
    if g >= 5:
        return {"action": "block", "score_delta": -10.0,
                "tag": "高开%+.1f%%：T+1 均值 -0.84%%，不追" % g}
    if g >= 3:
        return {"action": "cut", "score_delta": -5.0,
                "tag": "高开%+.1f%%：胜率46.8%%，减半/不追" % g}
    if g <= -5:
        return {"action": "add", "score_delta": 6.0,
                "tag": "深低开%+.1f%%：T+5 +4.57%%/胜率50.6%%，优先" % g}
    if g <= -3:
        return {"action": "add_half", "score_delta": 3.0,
                "tag": "低开%+.1f%%：T+5 +1.02%%，可小幅加" % g}
    return {"action": "keep", "score_delta": 0.0, "tag": ""}


def gap_batch(codes):
    """批量取「今日开盘 gap%」（一次快照，不拉分时，快）。返回 {fullcode: gap_pct|None}。"""
    codes = [c for c in (codes or []) if c]
    if not codes:
        return {}
    q = rt_quote(codes)
    if q.get("_err"):
        return {}
    out = {}
    for c, d in q.items():
        pre = d.get("pre_close") or 0.0
        op = d.get("open") or 0.0
        out[c] = round((op / pre - 1) * 100, 2) if (pre and op) else None
    return out


def gate(codes):
    """执行层清单：每只票的 gap 判定（打印/给 _publish_candidates 用）。"""
    gaps = gap_batch(codes)
    rows = []
    for c, g in gaps.items():
        d = gap_decision(g)
        rows.append({"code": c, "gap_pct": g, **d})
    rows.sort(key=lambda r: (r["gap_pct"] if r["gap_pct"] is not None else 0))
    return rows


def render(rows):
    L = ["🎬 集合竞价 L1 因子（%s）" % datetime.now().strftime("%H:%M:%S"),
         "gap = 今开/昨收−1；竞价量% = 首分钟累计量 / 近5日日均量（上界近似）", ""]
    L.append("%-10s %-8s %8s %8s %9s %10s" % ("代码", "名称", "昨收", "今开", "gap%", "竞价量/日量%"))
    for r in rows:
        if r.get("error"):
            L.append("  " + r["error"])
            continue
        L.append("%-10s %-8s %8.3f %8.3f %8s %9s"
                 % (_bare(r["code"]), (r["name"] or "")[:8], r["pre_close"], r["open"],
                    "—" if r["gap_pct"] is None else "%+.2f" % r["gap_pct"],
                    "—" if r.get("vol_pct") is None else "%.2f%%" % r["vol_pct"]))
    if not rows:
        L.append("（无代码：持仓为空且未给 --codes）")
    L.append("")
    L.append("说明：只做提示，不产生订单；L2 项（竞价大单净额/撤单率/尾段跃迁）未实现。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="集合竞价 L1 因子（gap + 竞价量比）")
    ap.add_argument("--codes", default="", help="逗号分隔；默认取 data/_holdings.json")
    ap.add_argument("--live", action="store_true", help="实时算 gap/竞价量比")
    ap.add_argument("--bt", action="store_true", help="全池 gap 分桶前向收益（历史可回测）")
    ap.add_argument("--probe", action="store_true", help="原始字段全量 dump（09:15-09:25 跑）")
    ap.add_argument("--gate", action="store_true", help="执行层 gap 判定（09:25 后跑，追高开剔除/深低开优先）")
    ap.add_argument("--record", action="store_true", help="落当日台账 data/_auction/")
    ap.add_argument("--step", type=int, default=5, help="--bt 采样步长（默认 5 根）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    codes = [c.strip() for c in a.codes.split(",") if c.strip()] or None

    if a.probe:
        probe(codes or ["600188", "002142", "000001", "600000"])
        return
    if a.gate:
        rows = gate(codes or _holdings_codes())
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return
        print("🎬 执行层 gap 判定（09:25 后有效）")
        for r in rows:
            g = "—" if r["gap_pct"] is None else "%+.2f%%" % r["gap_pct"]
            print("  %-10s %8s  %-9s %s" % (_bare(r["code"]), g, r["action"], r["tag"]))
        blocked = [r for r in rows if r["action"] == "block"]
        if blocked:
            print("\n⛔ 建议剔除（高开>=+5%%）：%s" % "、".join(_bare(r["code"]) for r in blocked))
        return
    if a.bt:
        doc = gap_bt(step=a.step, verbose=not a.json)
        with open(GAP_BT_JSON, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print("分桶结果已落 %s" % GAP_BT_JSON)
        if a.json:
            print(json.dumps(doc, ensure_ascii=False, indent=1))
        return
    rows = live(codes)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        print(render(rows))
    if a.record:
        record(rows)


if __name__ == "__main__":
    main()
