# -*- coding: utf-8 -*-
"""共振闸位置 x regime A/B 回测（2026-11-17 用户需求2）。

对比两个位置：
  screen = 闸插在 n_d5gate->n_lc_boost（影响 AI 选票，当前生产位置）
  order  = 闸只作用于 n_orders 最终订单（先跑完整链 off，再对订单过滤/加分）
按 regime（牛市/熊市/震荡）分桶，看哪种市场结构下有效。

用法：
  python smalltools/resonance/resonance_pipeline_bt.py --count 40
  python smalltools/resonance/resonance_pipeline_bt.py --count 12 --quick   # 快速预览
输出：data/_stats/resonance_pipeline_bt.json
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
    os.environ.setdefault(_k, "off")
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

from bt.regime.full_cycle_backtest import load_cache  # noqa: E402
from usecase_pipeline import UseCaseRunner  # noqa: E402

_STATES = ("bullish", "oscillation", "bearish")

def build_asof_cache(cache, asof):
    out = {}
    for code, ent in cache.items():
        sub = [s for s in (ent.get("snaps") or []) if s["date"] <= asof]
        if len(sub) >= 20:
            out[code] = {"name": ent.get("name") or code, "snaps": sub}
    return out


def cache_key(cache, code):
    c = str(code or "").strip()
    if not c:
        return None
    if c in cache:
        return c
    bare = c[-6:]
    for pref in ("sh", "sz", "bj"):
        k = pref + bare
        if k in cache:
            return k
    return None


def fwd_ret(cache, code, asof, n):
    k = cache_key(cache, code)
    if not k:
        return None
    snaps = (cache.get(k) or {}).get("snaps") or []
    base = None
    for s in snaps:
        if s["date"] >= asof:
            base = float(s.get("close") or 0)
            break
    if not base or base <= 0:
        return None
    cnt = 0
    last = base
    for s in snaps:
        if s["date"] > asof:
            last = float(s.get("close") or 0)
            cnt += 1
            if cnt >= n:
                break
    if cnt < n or last <= 0:
        return None
    return (last / base - 1.0) * 100.0


def regime_of(cache, asof):
    """用上证 state3 判 regime：跌透=熊市 / 强势=牛市 / 中线=震荡。"""
    try:
        from market.market_env import state3
        snaps = [s for s in (cache.get("sh000001") or {}).get("snaps") or []
                 if s["date"] <= asof]
        st = state3(snaps)
        label = st.get("label") if isinstance(st, dict) else str(st)
        return {"跌透": "熊市", "强势": "牛市", "中线": "震荡"}.get(label, "震荡")
    except Exception:  # noqa: BLE001
        return "震荡"


def st_usecase(state):
    return {
        "id": "stx_" + state,
        "name": "st " + state,
        "steps": [
            ("usecases/stock_picking_common_pipeline.xml", "", "公共L0/L1"),
            ("usecases/short_term_" + state + "_pipeline.xml", "", "短线"),
        ],
        "config": {
            "orderType": "ShortTermQuant",
            "maxHoldings": "5", "maxStocksPerStrategy": "15",
            "holdingPeriod": "short",
        },
    }

def run_chain(cache, asof, mode="off"):
    """跑完整链，返回按 score 降序的候选订单。

    mode 通过 env 传给链内 n_resgate（筛选阶段位置）：
      off    = 基线（订单位后处理的输入）
      boost  = 筛选阶段加分档
      filter = 筛选阶段硬过滤档
    """
    os.environ["RESONANCE_GATE"] = mode
    merged = {}
    for st in _STATES:
        try:
            rid = "st_" + st + "_" + asof
            runner = UseCaseRunner(rid, cache=cache, asof=asof, period="short")
            res = runner.run(usecase=st_usecase(st))
        except Exception:  # noqa: BLE001
            continue
        for o in (res.get("orders") or []):
            sid = o.get("secid") or o.get("code")
            if not sid:
                continue
            k = cache_key(cache, sid)
            if k:
                merged[k] = max(merged.get(k, 0.0), float(o.get("score") or 0.0))
    return sorted(merged.items(), key=lambda x: -x[1])


def apply_order_gate(picks, cache, mode, min_strong=3, fresh=10, bonus=3.0):
    """订单阶段：对最终订单做共振过滤/加分（与 _resonance_gate_run 同口径）。"""
    if mode == "off" or not picks:
        return picks
    from resonance.resonance_gate import state_from_store  # noqa: E402
    out = []
    for code, score in picks:
        try:
            st = state_from_store(cache, code, min_strong=min_strong, fresh=fresh)
        except Exception:  # noqa: BLE001
            st = None
        ok = bool(st and st.get("active_buy"))
        if mode == "filter":
            if ok:
                out.append((code, score + bonus))
        elif mode == "boost":
            out.append((code, score + (bonus if ok else 0.0)))
        elif mode == "priority":
            out.append(((code, score), ok))
        else:
            out.append((code, score))
    if mode == "priority":
        out.sort(key=lambda x: -int(x[1]))
        out = [x[0] for x in out]
    return out


def summarize(picks, cache, asof, ks, fwds):
    out = {}
    for k in ks:
        top = picks[:k]
        out[k] = {}
        for n in fwds:
            vals = [v for v in (fwd_ret(cache, c, asof, n) for c, _ in top) if v is not None]
            out[k][n] = (round(sum(vals) / len(vals), 2),
                         round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1),
                         len(vals)) if vals else (None, None, 0)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=40, help="锚点数（覆盖全历史）")
    ap.add_argument("--k", type=str, default="1,3,5")
    ap.add_argument("--fwd", type=str, default="5,10,20")
    ap.add_argument("--min-strong", type=int, default=3)
    ap.add_argument("--fresh", type=int, default=10)
    args = ap.parse_args()
    ks = [int(x) for x in args.k.split(",")]
    fwds = [int(x) for x in args.fwd.split(",")]

    t0 = time.time()
    print("加载 cache ...", flush=True)
    full = load_cache()
    print("cache", len(full), "只,", round(time.time() - t0, 1), "s", flush=True)

    # 全历史均匀取锚点，距末 >=25 交易日保证前向窗口
    dates = sorted({s["date"] for ent in full.values()
                    for s in (ent.get("snaps") or [])})
    usable = dates[:-25] if len(dates) > 25 else dates
    if args.count >= len(usable):
        anchors = usable
    else:
        step = len(usable) // args.count
        anchors = usable[::step][:args.count]
    regimes = {a: regime_of(full, a) for a in anchors}
    print("锚点", len(anchors), "个:", anchors[0], "~", anchors[-1], flush=True)
    from collections import Counter
    print("regime 分布:", dict(Counter(regimes.values())), flush=True)

    # variants: (key, position, mode)
    variants = [
        ("base", "", "off"),
        ("screen_boost", "screen", "boost"),
        ("screen_filter", "screen", "filter"),
        ("screen_priority", "screen", "priority"),
        ("order_boost", "order", "boost"),
        ("order_filter", "order", "filter"),
        ("order_priority", "order", "priority"),
    ]
    rec = {}
    for key, _, _ in variants:
        rec[key] = []

    for i, a in enumerate(anchors):
        sub = build_asof_cache(full, a)
        base_picks = None
        for key, pos, mode in variants:
            ti = time.time()
            if pos == "order":
                # 订单位：复用基线订单做后处理，不重跑链
                picks = apply_order_gate(base_picks, sub, mode, args.min_strong, args.fresh)
            else:
                picks = run_chain(sub, a, mode)
                if pos == "":
                    base_picks = picks
            rec[key].append((a, picks))
            print("  [" + str(i + 1) + "/" + str(len(anchors)) + "]", a,
                  regimes[a], key, "→", len(picks), "只",
                  round(time.time() - ti, 1), "s", flush=True)

    summ = {}
    for key, _, _ in variants:
        summ[key] = [summarize(p, full, a, ks, fwds) for a, p in rec[key]]

    def agg(key, k, n, regime=None):
        vals = []
        for idx, s in enumerate(summ[key]):
            a = anchors[idx]
            if regime and regimes[a] != regime:
                continue
            v = s[k][n]
            if v[0] is not None:
                vals.append(v)
        if not vals:
            return None
        return (round(sum(v[0] for v in vals) / len(vals), 2),
                round(sum(v[1] for v in vals) / len(vals), 1),
                sum(v[2] for v in vals), len(vals))

    print()
    print("=== 共振闸位置 x regime A/B（锚点", len(anchors), "）===")
    for regime in (None, "牛市", "熊市", "震荡"):
        print("---", regime or "全样本", "---")
        for k in ks:
            for n in fwds:
                row = []
                for key, _, _ in variants:
                    a = agg(key, k, n, regime)
                    row.append(key + " " + str(a[0]) + "/" + str(a[1]) + "%" if a else key + " -")
                print("top" + str(k), "f" + str(n), "|", "  |  ".join(row))

    out = {"anchors": anchors, "regimes": regimes, "k": ks, "fwd": fwds,
           "min_strong": args.min_strong, "fresh": args.fresh, "summary": {}}
    for regime in ("ALL", "牛市", "熊市", "震荡"):
        out["summary"][regime] = {}
        for key, _, _ in variants:
            out["summary"][regime][key] = {}
            for k in ks:
                for n in fwds:
                    out["summary"][regime][key][str(k) + "_" + str(n)] = agg(
                        key, k, n, None if regime == "ALL" else regime)
    os.makedirs(os.path.join(ROOT, "data", "_stats"), exist_ok=True)
    path = os.path.join(ROOT, "data", "_stats", "resonance_pipeline_bt.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("落盘:", path, "耗时", round(time.time() - t0, 1), "s")


if __name__ == "__main__":
    main()
