# -*- coding: utf-8 -*-
"""持仓解套回测（2026-10-14 新增）。

针对 data/_holdings.json 的实仓（成本/数量），用 kline_store 历史日K 回放解套策略，
量化「下跌中禁止补仓、等止跌再补」纪律对成本与解套速度的真实影响。

策略（复用 _unwind.analyze_snaps 的止跌判定，无未来函数）：
  · C 不操作：avg 始终 = 持仓成本（基准）。
  · A 下跌中补仓(接飞刀)：每再跌 10% 加一笔（与 _unwind_bt 同源）。
  · B 等止跌再补仓：仅当 _unwind 判 bottoming 且价格<avg 时金字塔补(≤3笔)，每次约补 30% 原仓位；
    两次补仓间隔>=5日，避免连续接刀。补仓直接拉低 avg。

输出：每只票 起始成本 / 各策略终成本 / 解套天数(价>=avg首达) / 加仓资金占用 / 是否解套。

用法：
  python _unwind_sim_bt.py
  python _unwind_sim_bt.py --code 600460
  python _unwind_sim_bt.py --days 250
"""
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _kline_store import load_store


def _snaps_of(code, n=999999):
    st = load_store()
    prefix = "sh" if code.startswith(("6", "9", "5")) else "sz"
    full = prefix + code
    ent = st.get(full) or st.get(code) or {}
    bars = (ent.get("snaps") if isinstance(ent, dict) else ent) or []
    return bars[-n:]


def _simulate(snaps, avg0, qty0, cap_adds=3, add_frac=0.3, hold_days=250):
    sel = snaps[-hold_days:] if len(snaps) >= hold_days else snaps
    if len(sel) < 30:
        return None
    n = len(sel)
    import _unwind as uw

    res = {"C": dict(avg=avg0, adds=0, capital=0.0, be_day=None, tot=qty0),
           "A": dict(avg=avg0, adds=0, capital=0.0, be_day=None, tot=qty0, last_px=avg0),
           "B": dict(avg=avg0, adds=0, capital=0.0, be_day=None, tot=qty0,
                     bottom_adds=0, last_add=-99)}
    adds_log = []   # (tag, add_price, day) 用于算加仓正确率(加后20日内价格是否回到加仓价之上)

    def be_track(tag, price, day):
        r = res[tag]
        if r["be_day"] is None and price >= r["avg"]:
            r["be_day"] = day

    for i in range(n):
        price = float(sel[i]["close"])
        win = sel[max(0, i - 119):i + 1]
        # 基准 C
        be_track("C", price, i)

        # A 接飞刀：每较上次加仓价再跌10%加一笔
        ra = res["A"]
        if price <= ra["last_px"] * 0.9 and ra["adds"] < cap_adds and price < ra["avg"]:
            add_qty = max(100, int(ra["tot"] * add_frac / 100.0) * 100)
            ra["avg"] = (ra["avg"] * ra["tot"] + price * add_qty) / (ra["tot"] + add_qty)
            ra["tot"] += add_qty
            ra["capital"] += price * add_qty
            ra["adds"] += 1
            ra["last_px"] = price
            adds_log.append(("A", price, i))
        be_track("A", price, i)

        # B 等止跌再补：仅 bottoming 且价<avg 且间隔>=5日
        rb = res["B"]
        try:
            plan = uw.analyze_snaps(win, price, rb["avg"], rb["tot"], vol=None)
        except Exception:
            plan = None
        if (plan and plan.get("bottoming") and rb["bottoming_adds" if "bottoming_adds" in rb else "bottom_adds"] < cap_adds
                and price < rb["avg"] and (i - rb["last_add"]) >= 5):
            add_qty = max(100, int(rb["tot"] * add_frac / 100.0) * 100)
            rb["avg"] = (rb["avg"] * rb["tot"] + price * add_qty) / (rb["tot"] + add_qty)
            rb["tot"] += add_qty
            rb["capital"] += price * add_qty
            rb["adds"] += 1
            rb["bottom_adds"] += 1
            rb["last_add"] = i
            adds_log.append(("B", price, i))
        be_track("B", price, i)

    for tag in ("C", "A", "B"):
        r = res[tag]
        r["unwound"] = r["be_day"] is not None
        # 正确率=加仓后20日内价格回到加仓价之上(未接飞刀被套更深)的占比
        my = [p for (t, p, d) in adds_log if t == tag]
        myd = [(p, d) for (t, p, d) in adds_log if t == tag]
        ok = 0
        for (p, d) in myd:
            nxt = sel[d + 1: d + 21]
            if any(float(x.get("close") or 0) >= p for x in nxt):
                ok += 1
        r["correct_rate"] = round(ok / len(myd) * 100.0, 1) if myd else 0.0
    return res


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default=None)
    ap.add_argument("--days", type=int, default=250)
    ap.add_argument("--cap-adds", type=int, default=3)
    ap.add_argument("--add-frac", type=float, default=0.3)
    a = ap.parse_args()

    holdings = json.load(open(os.path.join(ROOT, "data", "_holdings.json"), encoding="utf-8"))
    rows = [h for h in holdings if isinstance(h, dict) and h.get("code")]
    if a.code:
        rows = [h for h in rows if h.get("code") == a.code]
    print("持仓解套回测  days=%d cap_adds=%d add_frac=%.0f%%" % (a.days, a.cap_adds, a.add_frac * 100))
    print("")
    print("成功率=解套只数占比(价>=成本)  正确率=加仓后20日内价回到加仓价之上(未越补越套)的占比")
    print("")
    hdr = "%-8s %-8s %9s | %9s %4s %8s %8s %8s | %9s %4s %8s %8s %8s | %9s"
    print(hdr % ("代码", "名称", "起始成",
                 "A终成", "A加", "A成功率", "A正确率", "A占用",
                 "B终成", "B加", "B成功率", "B正确率", "B占用",
                 "C基准成"))
    print("-" * 116)
    agg = {t: dict(unw=0, adds=0, ok=0) for t in ("A", "B")}
    for h in rows:
        snaps = _snaps_of(h["code"])
        r = _simulate(snaps, float(h["avg"]), float(h["qty"]), a.cap_adds, a.add_frac, a.days)
        if not r:
            print("%-8s %s 样本不足" % (h["code"], h.get("name", "")))
            continue
        c, A, B = r["C"], r["A"], r["B"]
        if A["unwound"]:
            agg["A"]["unw"] += 1
        if B["unwound"]:
            agg["B"]["unw"] += 1
        agg["A"]["adds"] += A["adds"]; agg["B"]["adds"] += B["adds"]
        # 正确率聚合：从 correct_rate 反推 ok 数 = round(correct_rate/100*adds)
        agg["A"]["ok"] += round(A["correct_rate"] / 100.0 * A["adds"])
        agg["B"]["ok"] += round(B["correct_rate"] / 100.0 * B["adds"])
        print(hdr % (h["code"], h.get("name", ""), "%.2f" % c["avg"],
                     "%.2f" % A["avg"], A["adds"],
                     "%.0f%%" % (100.0 if A["unwound"] else 0.0), "%.1f%%" % A["correct_rate"], "%.0f" % A["capital"],
                     "%.2f" % B["avg"], B["adds"],
                     "%.0f%%" % (100.0 if B["unwound"] else 0.0), "%.1f%%" % B["correct_rate"], "%.0f" % B["capital"],
                     "%.2f" % c["avg"]))
    print("-" * 116)
    m = len(rows)
    print("合计  成功率A=%.0f%%  正确率A=%.1f%%  |  成功率B=%.0f%%  正确率B=%.1f%%  (样本%d只)"
          % (agg["A"]["unw"] / m * 100 if m else 0,
             agg["A"]["ok"] / agg["A"]["adds"] * 100 if agg["A"]["adds"] else 0,
             agg["B"]["unw"] / m * 100 if m else 0,
             agg["B"]["ok"] / agg["B"]["adds"] * 100 if agg["B"]["adds"] else 0,
             m))


if __name__ == "__main__":
    main()
