# -*- coding: utf-8 -*-
"""回测验证：选股（10只近期入选股）+ 做T（10个股 + 10 ETF，重点 588170）（2026-12-24）。

① 选股：取 pick_ledger 最近有 5 个交易日前向数据的 10 只入选股（12-16 6只 + 12-17 4只），
   以入选日收盘/入选价为基准，量 D+1~D+5 最高涨幅、最低跌幅、D+5 收盘、5日内最高是否≥+1%/+3%/+5%；
② 做T：复用 `bt.t_10x10_val`（10 个股 + 10 ETF，588170 重点）。
输出：data/stats_archive/pick_and_t_10x10_20261224.json
用法：python smalltools/bt/pick_and_t_10x10.py
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, "data", "stats_archive", "pick_and_t_10x10_20261224.json")
LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_ledger.jsonl")
ASOF = "2026-12-23"


def pick_case():
    from kline import kline_store as K
    store = K.load_store_sanitized()[0]
    rows = []
    lines = [ln.strip() for ln in open(LEDGER, encoding="utf-8") if ln.strip()]
    for ln in reversed(lines):
        try:
            d = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        asof = str(d.get("asof") or "")[:10]
        for p in d.get("picks") or []:
            code = str(p.get("secid") or p.get("code") or "")[-6:]
            if len(code) != 6:
                continue
            full = ("sh" if code[0] in "69" else ("bj" if code[0] in "48" else "sz")) + code
            snaps = [s for s in ((store.get(full) or {}).get("snaps") or [])
                     if float(s.get("close") or 0) > 0]
            idx = next((i for i, s in enumerate(snaps) if str(s.get("date"))[:10] == asof), None)
            if idx is None or idx + 5 >= len(snaps):
                continue
            entry = float(snaps[idx].get("close") or p.get("close") or 0)
            if entry <= 0:
                continue
            fut = snaps[idx + 1: idx + 6]
            hi = [(float(x.get("high") or x["close"]) / entry - 1) * 100 for x in fut]
            lo = [(float(x.get("low") or x["close"]) / entry - 1) * 100 for x in fut]
            c5 = (float(fut[-1]["close"]) / entry - 1) * 100
            rows.append({"asof": asof, "code": full, "name": p.get("name") or code,
                         "period": p.get("period") or "", "entry": round(entry, 3),
                         "maxhi": round(max(hi), 2), "minlo": round(min(lo), 2),
                         "close5": round(c5, 2), "win5": c5 > 0,
                         "ge1": max(hi) >= 1.0, "ge3": max(hi) >= 3.0, "ge5": max(hi) >= 5.0,
                         "d_hi": [round(x, 2) for x in hi]})
            if len(rows) >= 10:
                break
        if len(rows) >= 10:
            break
    rows.sort(key=lambda r: (r["asof"], r["code"]))
    n = len(rows)
    if n:
        wins = [r for r in rows if r["win5"]]
        loss = [r for r in rows if not r["win5"]]
        aw = sum(r["close5"] for r in wins) / max(1, len(wins))
        al = abs(sum(r["close5"] for r in loss) / max(1, len(loss)))
        summ = {"n": n, "win5_pct": round(100 * len(wins) / n, 1),
                "avg5_pct": round(sum(r["close5"] for r in rows) / n, 2),
                "pf": round(aw / al, 2) if al > 1e-9 else None,
                "maxhi_avg": round(sum(r["maxhi"] for r in rows) / n, 2),
                "minlo_avg": round(sum(r["minlo"] for r in rows) / n, 2),
                "hit_ge1_pct": round(100 * sum(r["ge1"] for r in rows) / n, 1),
                "hit_ge3_pct": round(100 * sum(r["ge3"] for r in rows) / n, 1),
                "hit_ge5_pct": round(100 * sum(r["ge5"] for r in rows) / n, 1)}
    else:
        summ = {"n": 0}
    return rows, summ


def main():
    from bt import t_10x10_val as TV
    rows, summ = pick_case()
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "asof": ASOF,
           "cmd": "python smalltools/bt/pick_and_t_10x10.py",
           "selection_10": {"rows": rows, "summary": summ},
           "note": "选股=台账近两日 10 只入选股 D+1~D+5 巡诊口径（入选日收盘基准）；"
                   "做T 结果见 data/stats_archive/t_10x10_val_20261224.json（由 t_10x10_val.py 产出）"}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("=== 选股 10 只（%s~%s 入选 → D+1~D+5 to %s）===" % (
        rows[0]["asof"] if rows else "-", rows[-1]["asof"] if rows else "-", ASOF))
    for r in rows:
        print("  %s %-10s %-8s 入%.2f 最高%+6.2f%% 最低%+6.2f%% 收5%+6.2f%% %s" % (
            r["asof"][5:], r["code"], r["name"][:4], r["entry"], r["maxhi"], r["minlo"],
            r["close5"], "胜" if r["win5"] else "负"))
    print("  汇总:", summ)
    print("->", OUT)


if __name__ == "__main__":
    main()
