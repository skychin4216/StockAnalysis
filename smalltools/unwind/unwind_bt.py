# -*- coding: utf-8 -*-
"""解套算法回溯拟合（2026-10-10）。

验证核心纪律「下跌中禁止补仓，等跌不动了(止跌)再补仓」：
  对 kline_store 全票，扫描「当前被套」场景(现价<20日前成本)，分别用两种加仓策略
  向前 40 日模拟，比较：
    · 平均解套后成本（越低越好）
    · 平均解套天数（现价回到成本即解套；越短越好）
    · 平均加仓资金（越少越省风险）
    · 40 日内解套成功率（回到成本的比例）
  策略A 下跌中补仓：每再跌10%加一笔（接飞刀）
  策略B 等跌不动了再补仓：仅 _unwind 止跌信号确认后加（≤3笔金字塔）
结论预期：B 平均成本更低 / 解套更快 / 资金占用更少 → 量化支撑该纪律。
无未来函数：止跌判定只用 t+k 及之前数据。

用法：python unwind_bt.py
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _simulate(bars, t0, cost, qty, H=40):
    """返回 (naive, wait) 两策略终态。bars=全部日K列表。"""
    price0 = float(bars[t0]["close"])
    n = len(bars)
    from unwind.unwind import unwind as uw 

    def run(naive_mode):
        avg = cost
        tot = qty
        adds = 0
        capital = 0.0
        be_day = H + 1
        threshold = price0 * 0.9
        bottom_adds = 0
        for k in range(1, H + 1):
            idx = t0 + k
            if idx >= n:
                break
            price = float(bars[idx]["close"])
            if price >= avg and be_day > k:
                be_day = k
            if naive_mode:
                if price <= threshold:
                    avg = (avg * tot + price * qty) / (tot + qty)
                    tot += qty
                    capital += price * qty
                    adds += 1
                    threshold *= 0.9
            else:
                if bottom_adds < 3 and price < avg:
                    snaps = bars[:idx + 1]
                    vol = bars[idx].get("volume")
                    plan = uw.analyze_snaps(snaps, price, avg, tot, vol=vol)
                    if plan and plan.get("bottoming"):
                        avg = (avg * tot + price * qty) / (tot + qty)
                        tot += qty
                        capital += price * qty
                        adds += 1
                        bottom_adds += 1
        return {"avg": avg, "adds": adds, "capital": capital,
                "be_day": be_day, "tot": tot}

    return run(True), run(False)


def main():
    from kline import kline_store as ks 
    store = ks.load_store()
    codes = [c for c, e in store.items()
             if isinstance(e, dict) and len(e.get("snaps") or []) >= 120]
    print("候选 %d 只（≥120 根日K）" % len(codes))
    agg = {"naive": {"avg": [], "be": [], "cap": [], "be_ok": 0, "n": 0},
           "wait": {"avg": [], "be": [], "cap": [], "be_ok": 0, "n": 0}}
    sc = 0
    for code in codes:
        bars = store[code]["snaps"]
        m = len(bars)
        for t0 in range(20, m - 41, 60):   # 每60日一个场景
            price0 = float(bars[t0]["close"])
            cost = float(bars[t0 - 20]["close"])   # 20日前成本（当前被套）
            if price0 >= cost or cost <= 0:
                continue
            naive, wait = _simulate(bars, t0, cost, 100, H=40)
            for tag, r in (("naive", naive), ("wait", wait)):
                a = agg[tag]
                a["avg"].append(r["avg"])
                a["be"].append(r["be_day"])
                a["cap"].append(r["capital"])
                if r["be_day"] <= 40:
                    a["be_ok"] += 1
                a["n"] += 1
            sc += 1
        if sc and sc % 3000 == 0:
            print("  ...场景 %d" % sc)
    print("场景总数 %d" % sc)
    summary = {}
    for tag, label in (("naive", "A 下跌中补仓"), ("wait", "B 等跌不动了再补仓")):
        a = agg[tag]
        n = max(a["n"], 1)
        summary[tag] = {
            "n": a["n"],
            "avg_cost": sum(a["avg"]) / n,
            "be_days": sum(a["be"]) / n,
            "add_capital": sum(a["cap"]) / n,
            "be_rate": 100.0 * a["be_ok"] / n,
        }
        print("\n=== 策略%s ===" % label)
        print("  样本 %d" % a["n"])
        print("  平均解套后成本 %.3f（越低越好）" % summary[tag]["avg_cost"])
        print("  平均解套天数 %.1f（≤40，越短越好）" % summary[tag]["be_days"])
        print("  平均加仓资金 %.0f（越少越省风险）" % summary[tag]["add_capital"])
        print("  40日内解套成功率 %.1f%%" % summary[tag]["be_rate"])
    out = os.path.join(ROOT, "data", "_unwind_backtest.json")
    try:
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"scenarios": sc, "naive": summary["naive"],
                       "wait": summary["wait"]}, f, ensure_ascii=False, indent=2)
        print("已写 %s" % out)
    except OSError as e:
        print("写结果失败:", e)


if __name__ == "__main__":
    main()
