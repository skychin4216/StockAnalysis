# -*- coding: utf-8 -*-
"""每日「选股/持仓信号」逐笔复盘（2026-12-11 用户需求 #3）。

回答三个问题：
  ① 当时是在哪个时间点、什么价位选的；
  ② 调出当时的 K 线 OHLC + 六维/共振/D型/强势信号；
  ③ D+1/D+3/D+5 结果如何、失误在哪。

数据源：
  - data/selection_records/engine_live/pick_round_ledger.jsonl（每轮真实候选，含 ts/minute/price/source）
  - data/holdings.json（持仓做T模拟的票）
  - data/kline_store.json（消毒后日线，单一事实源）

产出：
  - data/stats_archive/signal_review_<asof>.json（机器读）
  - output/review/signal_review_<asof>.md（人读）
"""
from __future__ import print_function

import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for p in (TOOLS, os.path.join(TOOLS, "wave"), os.path.join(TOOLS, "resonance"),
          os.path.join(TOOLS, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kline import kline_store as K  # noqa: E402
from resonance.resonance_gate import res_maps  # noqa: E402
from wave import wave_point6 as P6  # noqa: E402
from tools.turning_d import turning_d_signal  # noqa: E402
from phase import phase4_indicators as PI  # noqa: E402

ROUND_LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live",
                            "pick_round_ledger.jsonl")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
# 2026-12-17：做T信号台账纳入逐信号复盘（APK→PC 镜像归档）。
T_RECS = os.path.join(ROOT, "data", "apk_picks", "t_recs.jsonl")


def _f(v, default=0.0):
    try:
        return float(v if v not in (None, "", "-") else default)
    except (TypeError, ValueError):
        return default


def _load_jsonl(path, limit=200):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _code_norm(code):
    s = str(code or "").strip().lower()
    d = "".join(x for x in s if x.isdigit())
    if len(d) != 6:
        return s
    return ("sh" if d[0] in "659" else "bj" if d[0] == "8" else "sz") + d


def _signals(snaps, i):
    """锚点 i 当时的信号（只用 <=i 的数据）。"""
    res_buy = 0
    p6_ok = d_ok = strong = False
    try:
        bm, _ = res_maps(snaps[:i + 1], tol=0)
        res_buy = int(bm.get(i, 0) or 0)
    except Exception:
        pass
    try:
        ind = P6.compute_all(snaps[:i + 1])
        p6_ok = bool(ind and P6.buy_point(snaps[:i + 1], i, ind=ind).get("ok"))
    except Exception:
        pass
    try:
        ind2 = PI.compute(snaps[:i + 1])
        d_ok = bool(turning_d_signal(snaps[:i + 1], i, ind=ind2)[0])
    except Exception:
        pass
    try:
        w = [float(x.get("close") or 0) for x in snaps[max(0, i - 19):i + 1]]
        ma5, ma10, ma20 = sum(w[-5:]) / 5, sum(w[-10:]) / 10, sum(w) / 20
        strong = bool(ma5 > ma10 > ma20)
    except Exception:
        pass
    return {"resonance": res_buy, "six_ok": p6_ok, "d_type": d_ok, "strong": strong}


def _fwd(snaps, i, entry):
    out = {}
    for d in (1, 3, 5):
        win = snaps[i + 1:i + 1 + d]
        if len(win) < d or entry <= 0:
            out["d%d" % d] = None
            continue
        close = _f(win[-1].get("close"))
        hi = max(_f(b.get("high")) or _f(b.get("close")) for b in win)
        out["d%d" % d] = {
            "close%": round((close / entry - 1) * 100, 2) if close > 0 else None,
            "maxhi%": round((hi / entry - 1) * 100, 2) if hi > 0 else None,
        }
    return out


def _why(row):
    sig, fwd = row.get("signals") or {}, row.get("fwd") or {}
    d5 = (fwd.get("d5") or {}).get("close%")
    if d5 is None:
        return "数据不足，未结算"
    if d5 > 0:
        parts = []
        if sig.get("d_type"):
            parts.append("D型转折")
        if int(sig.get("resonance") or 0) >= 3:
            parts.append("强共振")
        if sig.get("six_ok"):
            parts.append("六维买点")
        return "有效：" + ("+".join(parts) if parts else "信号弱但趋势延续")
    parts = []
    if int(sig.get("resonance") or 0) < 3:
        parts.append("共振不足")
    if not sig.get("d_type"):
        parts.append("非D型转折")
    if not sig.get("six_ok"):
        parts.append("六维未确认")
    if sig.get("strong") and (row.get("chase_pct") or 0) > 8:
        parts.append("追高（距MA20过远）")
    return "失误：" + ("、".join(parts) if parts else "信号齐全但市场环境变化")


def build(asof=None):
    asof = str(asof or datetime.date.today().isoformat())[:10]
    store = K.load_store()
    picks = []
    for rec in _load_jsonl(ROUND_LEDGER):
        if str(rec.get("asof") or "")[:10] != asof:
            continue
        for p in (rec.get("picks") or []):
            picks.append({
                "code": p.get("code") or p.get("secid") or "",
                "name": p.get("name") or "",
                "source": p.get("source") or rec.get("reason") or "",
                "time": "%s %s" % (str(rec.get("ts") or asof)[:10],
                                   str(rec.get("minute") or "09:30")[:5]),
                "entry": _f(p.get("price")),
            })
    # 持仓做T模拟（同一天也复盘，source=holding_T）
    try:
        holds = json.load(open(HOLDINGS, encoding="utf-8")) or []
    except Exception:
        holds = []
    for h in holds:
        picks.append({"code": str(h.get("code") or ""), "name": h.get("name") or "",
                      "source": "holding_T", "time": asof + " 15:00",
                      "entry": _f(h.get("avg"))})
    # 2026-12-17：纳入**每一次做T信号**（t_recs.jsonl 按 trade_date 归档），
    # 每条独立复盘（含 signal_type 正T/反T 与镜像时刻），不再只复盘持仓模拟。
    for rec in _load_jsonl(T_RECS, limit=400):
        if str(rec.get("trade_date") or "")[:10] != asof:
            continue
        mirror = str(rec.get("_mirror") or "")      # phone_YYYYMMDD_HHMMSS
        hhmm = ""
        m = __import__("re").search(r"(\d{8})_(\d{6})", mirror)
        if m:
            hhmm = "%s-%s-%s %s:%s" % (m.group(1)[:4], m.group(1)[4:6], m.group(1)[6:],
                                        m.group(2)[:2], m.group(2)[2:4])
        picks.append({
            "code": str(rec.get("stock_code") or ""),
            "name": rec.get("stock_name") or "",
            "source": "T:" + str(rec.get("signal_type") or "T"),
            "time": hhmm or (asof + " 09:30"),
            "entry": _f(rec.get("suggested_price")),
        })
    if not picks:
        print("signal_review: %s 无候选/持仓，跳过" % asof)
        return None

    # 2026-12-17：**逐信号复盘** —— 去重键从裸码改为 (bare, source, time)，
    # 同一只票的不同来源/不同时刻信号各自独立复盘（原来同票多条只留一条）。
    seen, rows = set(), []
    for p in picks:
        code = _code_norm(p["code"])
        bare = code[-6:]
        key = (bare, p["source"], p["time"])
        if not bare.isdigit() or key in seen:
            continue
        seen.add(key)
        snaps = (store.get(code) or {}).get("snaps") or []
        if not snaps:
            for k, v in store.items():
                if str(k)[-6:] == bare:
                    snaps = (v or {}).get("snaps") or []
                    break
        idx = next((i for i, b in enumerate(snaps)
                    if str(b.get("date") or "")[:10] >= asof), None)
        # 2026-12-17：当日信号（idx=最后一根）也要复盘 —— 用当日收盘结算 0 日，
        # 标 pending=True 表示前瞻尚未展开（原来直接 continue → 当日信号全部漏复盘）。
        if idx is None:
            continue
        bar = snaps[idx]
        entry = p["entry"] if p["entry"] > 0 else _f(bar.get("close"))
        if entry <= 0:
            continue
        ma20 = 0.0
        try:
            w = [_f(x.get("close")) for x in snaps[max(0, idx - 19):idx + 1]]
            ma20 = sum(w) / len(w)
        except Exception:
            pass
        row = {
            "code": code, "name": p["name"], "source": p["source"], "time": p["time"],
            "entry": round(entry, 3),
            "bar": {k: bar.get(k) for k in ("date", "open", "high", "low", "close")},
            "signals": _signals(snaps, idx),
            "fwd": _fwd(snaps, idx, entry),
            "chase_pct": round((entry / ma20 - 1) * 100, 2) if ma20 else 0,
            # 2026-12-17：当日信号前瞻未展开（idx 无后续 K 线）→ 标 pending
            "pending": idx >= len(snaps) - 1,
        }
        row["judge"] = _why(row)
        rows.append(row)

    summary = {
        "n": len(rows),
        "win5": round(100.0 * sum(1 for r in rows
                                   if ((r["fwd"].get("d5") or {}).get("close%") or 0) > 0)
                      / max(1, len(rows)), 2),
        "avg5": round(sum((r["fwd"].get("d5") or {}).get("close%") or 0 for r in rows)
                      / max(1, len(rows)), 3),
    }
    doc = {"asof": asof, "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "summary": summary, "rows": rows}
    os.makedirs(os.path.join(ROOT, "data", "stats_archive"), exist_ok=True)
    jp = os.path.join(ROOT, "data", "stats_archive", "signal_review_%s.json" % asof)
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    md = ["# 选股/持仓信号逐笔复盘 %s" % asof, "",
          "样本 %d ｜ D+5 胜率 %.1f%% ｜ D+5 均收益 %+.2f%%" %
          (summary["n"], summary["win5"], summary["avg5"]), "",
          "| 时间 | 代码 | 名称 | 来源 | 入选价 | 当日OHLC | 共振 | 六维 | D型 | 强势 | D+5收盘 | D+5最高 | 判断 |",
          "|---|---|---|---|---:|---|---:|:-:|:-:|:-:|---:|---:|---|"]
    for r in rows:
        s, fw = r["signals"], (r["fwd"].get("d5") or {})
        b = r["bar"]
        md.append("| %s | %s | %s | %s | %.2f | %.2f/%.2f/%.2f/%.2f | %d | %s | %s | %s | %s | %s | %s |" % (
            r["time"], r["code"], r["name"], r["source"], r["entry"],
            _f(b.get("open")), _f(b.get("high")), _f(b.get("low")), _f(b.get("close")),
            int(s.get("resonance") or 0), "✅" if s.get("six_ok") else "—",
            "✅" if s.get("d_type") else "—", "✅" if s.get("strong") else "—",
            ("%+.2f%%" % fw["close%"]) if fw.get("close%") is not None else "—",
            ("%+.2f%%" % fw["maxhi%"]) if fw.get("maxhi%") is not None else "—",
            r["judge"]))
    md += ["", "口径：入选价=pick_round_ledger.price（持仓用成本价），信号只用入选日及之前数据，D+5 为之后 5 根日线。",
           "复现：`python smalltools/review/signal_review.py --asof %s`" % asof]
    od = os.path.join(ROOT, "output", "review")
    os.makedirs(od, exist_ok=True)
    mp = os.path.join(od, "signal_review_%s.md" % asof)
    with open(mp, "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("signal_review %s: %d 笔 -> %s / %s" % (asof, summary["n"], jp, mp))
    return doc


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="选股/持仓信号逐笔复盘")
    ap.add_argument("--asof", default=None)
    build(ap.parse_args().asof)
