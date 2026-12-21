# -*- coding: utf-8 -*-
"""回撤控制观察层 + 中线 CRASH 降仓/同锚点限制（2026-12-22）。

依据 `data/stats_archive/mid_drawdown_guard_2024.json`（手册 §17）：
  · 中线 2024 起回测 mdd -65% 主要是 CRASH 锚点同日 4 笔全止损（-46%）；
  · 高位滞涨+指数转弱 / 8% 移动止盈 / 破 MA10 在 44 笔样本有正增量但仅触发 5~10 次，
    → 先做「观察态 report」只记录信号，不自动清仓；
  · CRASH 状态半仓/同锚点限只对中线启用（中线 skip_CRASH 回撤 -65→-28.8%），
    长线 skip_CRASH 反而变差（反例）→ 按周期分档配置，默认只开 mid。

config: data/drawdown_guard_config.json
{
  "exit_mode": "report",
  "crash_half": {"short": false, "mid": true, "long": false, "fund": false},
  "crash_anchor_max": {"short": 0, "mid": 2, "long": 0, "fund": 0},
  "observe_exits": {"stall_index": true, "trail8": true, "ma10": true, "big_bear": false}
}
"""
from __future__ import print_function
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
SMALL = os.path.join(ROOT, "smalltools")
if SMALL not in sys.path:
    sys.path.insert(0, SMALL)

CFG_PATH = os.path.join(ROOT, "data", "drawdown_guard_config.json")
REC_LOG = os.path.join(ROOT, "data", "records", "drawdown_guard.jsonl")
STATE_PATH = os.path.join(ROOT, "data", "drawdown_guard_state.json")
POS_EXPORT = os.path.join(ROOT, "data", "qmt_bridge", "positions_export.json")
DEFAULT_CFG = {
    "exit_mode": "report",
    "crash_half": {"short": False, "mid": True, "long": False, "fund": False},
    "crash_anchor_max": {"short": 0, "mid": 2, "long": 0, "fund": 0},
    "observe_exits": {"stall_index": True, "trail8": True, "ma10": True, "big_bear": False},
}
INDEXES = ("sh000001", "sz399001", "sz399006", "sh000688")


def load_cfg():
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    try:
        raw = json.load(io.open(CFG_PATH, encoding="utf-8"))
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
    except Exception:  # noqa: BLE001
        pass
    return cfg


def _ensure_cfg_file():
    if os.path.isfile(CFG_PATH):
        return
    try:
        os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)
        with io.open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CFG, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def _append_log(rec):
    try:
        os.makedirs(os.path.dirname(REC_LOG), exist_ok=True)
        rec["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with io.open(REC_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _shard_store(codes, bars=120):
    try:
        from kline import kline_store as K
        return K.load_store_for(list(codes), bars=bars, allow_full=False) or {}
    except Exception:  # noqa: BLE001
        return {}


def market_state_now(asof=None):
    """轻量市场状态（四指数）：近5日平均跌幅≤-4% → CRASH；MA20 上方数量分档。"""
    store = _shard_store(INDEXES, bars=120)
    if not store:
        return "UNKNOWN"
    drops, above = [], [0, 0]
    for code in INDEXES:
        snaps = [s for s in ((store.get(code) or {}).get("snaps") or [])
                 if float(s.get("close") or 0) > 0]
        if len(snaps) < 21:
            continue
        if asof:
            snaps = [s for s in snaps if str(s.get("date") or "") <= str(asof)]
            if len(snaps) < 21:
                continue
        cl = [float(s["close"]) for s in snaps]
        if len(cl) >= 6 and cl[-6] > 0:
            drops.append((cl[-1] / cl[-6] - 1.0) * 100.0)
        ma20 = sum(cl[-20:]) / 20.0
        above[1] += 1
        if cl[-1] > ma20:
            above[0] += 1
    if drops and (sum(drops) / len(drops)) <= -4.0:
        return "CRASH"
    if above[1] == 0:
        return "UNKNOWN"
    if above[0] >= 3:
        return "BULLISH"
    if above[0] <= 1:
        return "BEARISH"
    return "OSCILLATION"


def apply_open_policy(orders, state=None, cfg=None):
    """四周期新开仓买单的 CRASH 降仓/同锚点限制。返回 (orders, actions)。

    只对 state==CRASH 生效，且按周期开关（crash_half / crash_anchor_max）分档；
    中线默认半仓 + 同锚点最多2只；短线/长线/基金默认不动。
    """
    cfg = cfg or load_cfg()
    state = state if state is not None else market_state_now()
    if state != "CRASH" or not orders:
        return orders, []
    actions = []
    out = []
    per_count = {}
    half = cfg.get("crash_half") or {}
    cap = cfg.get("crash_anchor_max") or {}
    for o in orders:
        p = str(o.get("period") or "")
        if cap.get(p):
            n = per_count.get(p, 0)
            if n >= int(cap[p]):
                actions.append({"event": "drop", "code": o.get("code"), "period": p,
                                "reason": "CRASH同锚点上限%d只" % int(cap[p])})
                continue
            per_count[p] = n + 1
        if half.get(p):
            q0 = int(o.get("qty") or 0)
            q1 = max(100, (int(q0 // 2) // 100) * 100)
            if q1 < q0:
                o = dict(o, qty=q1, reason=(str(o.get("reason") or "") + "·CRASH半仓")[:80])
                actions.append({"event": "half", "code": o.get("code"), "period": p,
                                "qty_before": q0, "qty_after": q1})
        out.append(o)
    if actions:
        _append_log({"source": "auto_orders_crash_policy", "state": state,
                     "actions": actions})
    return out, actions


def evaluate_exit(snaps, index_snaps=None, entry=None, cfg=None):
    """观察态退出信号（不执行）：stall_index / trail8 / ma10 / big_bear。"""
    cfg = cfg or load_cfg()
    rules = cfg.get("observe_exits") or {}
    rows = [s for s in (snaps or []) if float(s.get("close") or 0) > 0]
    if len(rows) < 12:
        return []
    entry = float(entry or 0) or float(rows[0]["close"])
    if entry <= 0:
        return []
    cl = [float(s["close"]) for s in rows]
    c = cl[-1]
    peak = max(cl)
    peakg = (peak / entry - 1.0) * 100.0
    dayret = (cl[-1] / cl[-2] - 1.0) * 100.0 if len(cl) >= 2 and cl[-2] > 0 else 0.0
    stk5 = (cl[-1] / cl[-6] - 1.0) * 100.0 if len(cl) >= 6 and cl[-6] > 0 else 0.0
    flags = []
    if rules.get("stall_index"):
        idx5 = 0.0
        idx_rows = [s for s in (index_snaps or []) if float(s.get("close") or 0) > 0]
        if len(idx_rows) >= 6:
            ic = [float(s["close"]) for s in idx_rows]
            idx5 = (ic[-1] / ic[-6] - 1.0) * 100.0 if ic[-6] > 0 else 0.0
        if peakg >= 15.0 and stk5 <= 2.0 and idx5 <= -2.0:
            flags.append("stall_index")
    if rules.get("trail8") and peakg >= 20.0 and c <= peak * 0.92:
        flags.append("trail8")
    if rules.get("ma10") and peakg >= 15.0 and len(cl) >= 10:
        ma10 = sum(cl[-10:]) / 10.0
        if c < ma10:
            flags.append("ma10")
    if rules.get("big_bear") and peakg >= 15.0 and dayret <= -5.0:
        flags.append("big_bear")
    return flags


def observe_qmt_positions(entry_cost=True):
    """扫描 QMT 真实持仓（positions_export.json）→ 观察态退出提示写日志。

    只记录，不下单（exit_mode=report）。返回告警列表。
    """
    _ensure_cfg_file()
    cfg = load_cfg()
    try:
        doc = json.load(io.open(POS_EXPORT, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    positions = doc.get("positions") or []
    if not positions:
        return []
    codes = []
    for p in positions:
        c = str(p.get("code") or "")
        if c:
            codes.append(c)
    store = _shard_store(set(codes) | {"sh000001"}, bars=120)
    idx_rows = ((store.get("sh000001") or {}).get("snaps") or [])
    out = []
    for p in positions:
        code = str(p.get("code") or "")
        snaps = (store.get(code) or {}).get("snaps") or []
        entry = float(p.get("avg") or p.get("avg_price") or 0) if entry_cost else 0
        flags = evaluate_exit(snaps, idx_rows, entry=entry, cfg=cfg)
        if not flags:
            continue
        rec = {"code": code, "qty": p.get("qty"), "avg": entry,
               "mode": cfg.get("exit_mode") or "report",
               "flags": flags, "action": "observe_only"}
        out.append(rec)
        _append_log({"source": "observe_qmt_positions", **rec})
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="回撤控制观察层 / CRASH 降仓")
    ap.add_argument("--check", action="store_true", help="打印市场状态与持仓观察信号")
    ap.add_argument("--init", action="store_true", help="写入默认配置")
    a = ap.parse_args()
    if a.init:
        _ensure_cfg_file()
        print("cfg:", CFG_PATH)
    st = market_state_now()
    print("market_state:", st)
    _ensure_cfg_file()
    print(json.dumps(load_cfg(), ensure_ascii=False, indent=1))
    for r in observe_qmt_positions():
        print(json.dumps(r, ensure_ascii=False))
