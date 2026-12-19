# -*- coding: utf-8 -*-
"""不割肉解套方案（2026-12-18 用户口径）。

原则：
  1) 先做T降成本，不一次性割肉；
  2) 只在「跌不动」信号出现后才小批加仓，单次加仓 ≤ 当前持仓的 10%（用户可设上限）；
  3) 总加仓量 ≤ 当前持仓的 add_cap_pct（10/20/30/50%）；
  4) 同时进入加仓的股票数 ≤ 当前持仓股票数 × max_codes_ratio（默认 30%，至少 1 只）；
  5) 仍在下跌趋势只给做T计划，不给加仓计划。

输入：data/holdings.json（no_cut=true / add_cap_pct / t_ratio）
输出：data/stats/no_cut_plans.json（exe 解套页「不割肉方案」按钮调用）

用法：python smalltools/unwind/no_cut_plan.py [--json] [--max-codes-ratio 0.3]
"""
import argparse
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)


def _find_root():
    """源码=smalltools/unwind/../..；冻结 exe 内 __file__ 在 _MEI，改从 sys.executable 上推。"""
    cands = [os.environ.get("STOCKANALYSIS_ROOT", ""),
             os.path.abspath(os.path.join(HERE, "..", ".."))]
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands += [os.path.abspath(os.path.join(exe_dir, "..", "..")),
                  os.path.abspath(os.path.join(exe_dir, ".."))]
    except Exception:
        pass
    cands += [os.getcwd(), r"E://Android//StockAnalysis", r"D://StockAnalysis"]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "data", "holdings.json")):
            return c
    return os.path.abspath(os.path.join(HERE, "..", ".."))


ROOT = _find_root()
for _p in (SMALL, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
OUT = os.path.join(ROOT, "data", "stats", "no_cut_plans.json")


def _full(code):
    s = str(code or "").strip().lower()
    d = "".join(ch for ch in s if ch.isdigit())[-6:]
    if len(d) < 6:
        return s
    if s.startswith("sh") or s.endswith(".sh"):
        return "sh" + d
    if s.startswith("bj") or s.endswith(".bj"):
        return "bj" + d
    return ("sh" if d[0] in "659" else "sz") + d


def _load_store(codes):
    try:
        from kline.kline_store import load_store_for
        return load_store_for([_full(c) for c in codes], bars=400)
    except Exception:
        return {}


def _bottoming(snaps, price):
    """跌不动：MA20 不下行 + 收盘站回 MA5 + 距 20 日低点不过分追高。"""
    closes = [float(b.get("close") or 0) for b in snaps if b.get("close")]
    if len(closes) < 25:
        return False, "日线不足"
    ma20 = sum(closes[-20:]) / 20.0
    ma20_prev = sum(closes[-25:-5]) / 20.0
    ma5 = sum(closes[-5:]) / 5.0
    low20 = min(float(b.get("low") or 0) for b in snaps[-20:] if b.get("low"))
    if ma20 < ma20_prev:
        return False, "MA20仍下行"
    if price <= ma5:
        return False, "未站回MA5"
    if low20 > 0 and price > low20 * 1.12:
        return False, "离20日低点已远"
    return True, "MA20走平+站回MA5"


def _round100(x):
    return max(100, int(x / 100) * 100)


def build(holdings_path=None, max_codes_ratio=0.3, out=None):
    path = holdings_path or HOLDINGS
    try:
        with open(path, encoding="utf-8") as f:
            holdings = json.load(f) or []
    except Exception as e:
        return {"ok": False, "error": "读持仓失败: %s" % e}
    codes = [h.get("code") for h in holdings if str(h.get("code") or "")]
    store = _load_store(codes)
    n_all = max(1, len(holdings))
    cap_codes = max(1, int(math.ceil(n_all * float(max_codes_ratio))))
    elig = []
    for h in holdings:
        if not h.get("no_cut"):
            continue
        qty = int(h.get("qty") or 0)
        cost = float(h.get("avg") or 0)
        if qty <= 0 or cost <= 0:
            continue
        full = _full(h.get("code"))
        snaps = (store.get(full) or {}).get("snaps") or []
        price = float(snaps[-1].get("close") or 0) if snaps else 0.0
        if price <= 0:
            continue
        loss = (cost - price) / cost * 100.0
        if loss <= 0:
            continue
        elig.append((loss, h, snaps, price, qty, cost, full))
    elig.sort(key=lambda x: -x[0])
    selected = elig[:cap_codes]

    plans = []
    for loss, h, snaps, price, qty, cost, full in selected:
        ok, why = _bottoming(snaps, price)
        cap_pct = min(0.5, max(0.1, float(h.get("add_cap_pct") or 0.2)))
        add_cap_qty = _round100(qty * cap_pct)
        tranche = _round100(qty * 0.10)
        tranches = []
        if ok and add_cap_qty >= 100:
            remain = add_cap_qty
            lvl = price
            while remain >= 100 and len(tranches) < 3:
                q = min(tranche, remain)
                tranches.append({"price": round(lvl, 3), "qty": q,
                                 "pct_of_holding": round(q / qty * 100, 1)})
                remain -= q
                lvl *= 0.97
        t_ratio = float(h.get("t_ratio") or 0.3)
        t_qty = _round100(qty * t_ratio)
        plan = {
            "code": full,
            "name": h.get("name") or "",
            "qty": qty,
            "cost": round(cost, 3),
            "price": round(price, 3),
            "loss_pct": round(loss, 2),
            "bottoming": ok,
            "bottoming_reason": why,
            "t_ratio": t_ratio,
            "t_qty": t_qty,
            "add_cap_pct": round(cap_pct * 100),
            "add_cap_qty": add_cap_qty,
            "add_tranches": tranches,
            "line": ("%s %s 亏%.1f%%｜先做T %d股(%s)；%s；%s"
                     % (full[-6:], h.get("name") or "", loss, t_qty,
                        ("%.0f%%" % (t_ratio * 100)),
                        ("跌稳：分%d批加仓共%d股(≤%.0f%%持仓)"
                         % (len(tranches), add_cap_qty, cap_pct * 100)) if tranches
                        else "仍在下跌：只做T不加仓",
                        why)),
        }
        plans.append(plan)

    result = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "holdings_total": len(holdings),
        "no_cut_codes": len(elig),
        "max_add_codes": cap_codes,
        "max_codes_ratio": max_codes_ratio,
        "plans": plans,
        "caliber": "先做T；跌不动才分批小加；单票累计加仓≤上限；加仓票数≤持仓数×比例",
    }
    dest = out or OUT
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        result["out"] = dest
    except Exception as e:  # noqa: BLE001
        result["error"] = "写盘失败: %s" % e
    return result


def main():
    ap = argparse.ArgumentParser(description="不割肉解套方案（先做T、小批加仓）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-codes-ratio", type=float, default=0.3)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    r = build(max_codes_ratio=a.max_codes_ratio, out=a.out)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    if not r.get("ok", True):
        print(r.get("error"))
        return 1
    print("持仓%d只，不割肉%d只，本轮最多加仓%d只（比例%.0f%%）"
          % (r["holdings_total"], r["no_cut_codes"], r["max_add_codes"],
             r["max_codes_ratio"] * 100))
    for p in r["plans"]:
        print("  " + p["line"])
    print("写出", r.get("out") or a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
