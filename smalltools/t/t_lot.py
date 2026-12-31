# -*- coding: utf-8 -*-
"""按持仓股数 + 股价自适应的做T股数策略（2026-12-30 用户口径修正）。

不是全市场固定 20000 股：不同标的价格/持仓差异巨大，必须按**持仓市值比例**
换算成股数，再用「单次毛利（股数 × 分时统计价差）」与「100 股整手 / 可卖量」
约束。以 588170 为例（212600 股 × ~0.70 ≈ 14.9 万）：
  · 稳妥档 13.5% 市值 → ≈ 28000 股（20000~30000 区间）
  · 趋势转强+放量档 25% 市值 → 受单笔市值封顶，≈ 40000 股（与 §312 网格一致）
而 50 元 / 1000 股（市值 5 万）的票：13.5% → 135 股 → 100 股，不会强塞 20000。

判据（全因果）：
  ratio = STRONG_RATIO if (20根斜率≥+0.3% + 尾盘量比≥1.5 + 上证≥−0.5% + 板块非down)
          else BASE_RATIO
  qty   = floor(min(hold×ratio, 单笔市值上限/价, hold×30%) / 100) × 100
用户仍可按票锁定 `user_lot`（0=恢复自适应）；每一档实际下单仍过 t_order_gate。
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PATH = os.path.join(ROOT, "data", "records", "t_lot.json")
LOT_STEP = 100
BASE_RATIO = 0.135      # 稳妥档：约 13.5% 持仓（588170 ≈ 28000 股）
STRONG_RATIO = 0.25     # 强势档：约 25% 持仓（再受单笔封顶）
MAX_HOLD_RATIO = 0.30   # 单笔绝不超过持仓 30%（§312 单次 20%~30% 纪律）
MAX_SINGLE_VALUE = 28000.0   # 单笔市值参考上限（@0.70 ≈ 40000 股；高价票自动缩股）
UPGRADE_VOL_RATIO = 1.5
UPGRADE_SLOPE_PCT = 0.3


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(doc):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def _rt_price(c6, fallback=0.0):
    """优先 QMT 实时快照/腾讯现价，避免把成本价当现价算市值。"""
    full = ("sh" if c6[0] in "569" else "sz") + c6
    try:
        from t import paper_data_source as PDS
        q, _src = PDS.preferred_quotes([full])
        px = float((q.get(full) or {}).get("price") or 0)
        if px > 0:
            return px
    except Exception:  # noqa: BLE001
        pass
    try:
        from market import rt_quote
        q = rt_quote([full]) or {}
        px = float(next(iter(q.values()), {}).get("price") or 0)
        if px > 0:
            return px
    except Exception:  # noqa: BLE001
        pass
    return fallback


def holding_of(c6):
    """统一 QMT 实盘 + paper 持仓，返回 {hold, price, avg, source}。"""
    c6 = _c6(c6)
    try:
        from qmt import qmt_live as QL
        for p in (QL.load() or []):
            if _c6(p.get("code")) == c6:
                qty = int(p.get("can_use") or p.get("qty") or 0)
                avg = float(p.get("avg") or 0)
                px = _rt_price(c6, fallback=float(p.get("price") or 0) or avg)
                if qty > 0 and px > 0:
                    return {"hold": qty, "price": px, "avg": avg, "source": "qmt_live"}
    except Exception:  # noqa: BLE001
        pass
    try:
        from push.push_bundle import paper_holdings_section as PH
        for r in (PH().get("rows") or []):
            if _c6(r[0]) == c6:
                qty, avg = int(r[2] or 0), float(r[3] or 0)
                if qty > 0 and avg > 0:
                    return {"hold": qty, "price": avg, "avg": avg, "source": "paper"}
    except Exception:  # noqa: BLE001
        pass
    return {"hold": 0, "price": 0.0, "avg": 0.0, "source": ""}


def _strong_context(c6, bars=None):
    """趋势转强 + 放量 + 大盘/板块非下行的三重条件（全因果）。"""
    from t import t_auto_params as AP
    from t import t_sector_gate as SG
    from t import combo_t_engine as CE
    bars = bars if bars is not None else AP._qmt_minute_bars(c6)
    if not bars or len(bars) < 25:
        return False, "当日1m不足，保守稳妥档"
    import statistics
    cv = [float(b.get("v") or 0) for b in bars]
    tail = cv[-5:]
    base = statistics.median(cv[-25:-5]) or 1
    vr = (sum(tail) / len(tail)) / base
    cur = float(bars[-1].get("c") or 0)
    ref = float(bars[max(0, len(bars) - 21)].get("c") or 0)
    slope = (cur / ref - 1.0) * 100 if ref > 0 else 0.0
    idx = CE._index_day_chg()
    sg = SG.gate(c6)
    ok = (slope >= UPGRADE_SLOPE_PCT and vr >= UPGRADE_VOL_RATIO
          and (idx is None or idx > -0.5) and sg.get("trend") != "down")
    why = ("趋势%+.2f%%/量比%.2f/大盘%s%%/板块%s → %s" % (
        slope, vr, ("%+.2f" % idx) if idx is not None else "—",
        sg.get("trend") or "—", "强势档" if ok else "稳妥档"))
    return ok, why


def _est_spread(c6):
    """从当日 3m 分时统计取一次做T参考价差（无则用 2tick），用于毛利核算。"""
    try:
        from t import t_auto_params as AP
        st = AP.intraday_stats(c6) or {}
        sp = float(st.get("spread") or 0)
        if sp > 0:
            return sp
    except Exception:  # noqa: BLE001
        pass
    return 0.002


def decide(c6, hold=None, price=None, bars=None, allow_upgrade=True):
    """按持仓股数+股价自适应返回 {qty, ratio_pct, mkt_value, gross_yuan, ...}。"""
    c6 = _c6(c6)
    h = holding_of(c6)
    hold = int(hold if hold is not None else h["hold"])
    price = float(price if price is not None else h["price"])
    doc = _load()
    rec = (doc.get("positions") or {}).get(c6) or {}
    locked = int(rec.get("user_lot") or 0)
    mkt = hold * price
    if locked > 0:
        qty = (locked // LOT_STEP) * LOT_STEP
        sp = _est_spread(c6)
        return {"code": c6, "qty": qty, "hold": hold, "price": price,
                "ratio_pct": round(qty * 100.0 / hold, 1) if hold > 0 else None,
                "mkt_value": round(qty * price, 2), "gross_yuan": round(qty * sp, 2),
                "source": "user_lock", "upgraded": None,
                "reason": "用户按票锁定 %d 股" % qty}
    if hold <= 0 or price <= 0:
        return {"code": c6, "qty": 0, "hold": 0, "price": 0, "source": "no_holding",
                "upgraded": False, "reason": "无持仓/现价，不给股数"}
    ok, why = _strong_context(c6, bars=bars) if allow_upgrade and rec.get("allow_upgrade", True) \
        else (False, "强势升级已关闭")
    ratio = STRONG_RATIO if ok else BASE_RATIO
    cap_qty = int(MAX_SINGLE_VALUE / price // LOT_STEP) * LOT_STEP if price > 0 else hold
    qty = min(int(hold * ratio // LOT_STEP) * LOT_STEP, cap_qty,
              int(hold * MAX_HOLD_RATIO // LOT_STEP) * LOT_STEP, hold)
    qty = (qty // LOT_STEP) * LOT_STEP
    sp = _est_spread(c6)
    suitable = qty >= LOT_STEP and (qty / float(hold) <= MAX_HOLD_RATIO)
    return {"code": c6, "qty": qty, "hold": hold, "price": price,
            "ratio_pct": round(qty * 100.0 / hold, 1),
            "mkt_value": round(qty * price, 2), "gross_yuan": round(qty * sp, 2),
            "spread": sp, "source": "adaptive", "upgraded": ok,
            "suitable": suitable,
            "reason": "%s；持仓%d股@%.3f(市值%.0f) × %.1f%% → %d股(约%.0f元，单次价差毛利≈%.0f元)" % (
                why, hold, price, mkt, ratio * 100, qty, qty * price, qty * sp)}


def set_user_lot(c6, qty=0, allow_upgrade=True):
    """0=恢复按持仓/股价自适应；>0=按票锁定股数。"""
    c6 = _c6(c6)
    doc = _load()
    pos = doc.setdefault("positions", {})
    rec = dict(pos.get(c6) or {})
    rec["user_lot"] = int(qty or 0)
    rec["allow_upgrade"] = bool(allow_upgrade)
    rec["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    pos[c6] = rec
    doc["updated"] = rec["updated"]
    _save(doc)
    return decide(c6)


def status_line(c6, hold=None, price=None):
    r = decide(c6, hold=hold, price=price)
    if r["qty"] <= 0:
        return "做T股数：—（%s）" % r["reason"]
    return "做T股数：%d（%.1f%%持仓 / 约%.0f元 / 毛利≈%.0f元）· %s" % (
        r["qty"], r.get("ratio_pct") or 0, r["mkt_value"], r["gross_yuan"], r["reason"])


def main():
    import argparse
    ap = argparse.ArgumentParser(description="按持仓股数与股价自适应的做T股数")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--hold", type=int, default=0)
    ap.add_argument("--price", type=float, default=0.0)
    ap.add_argument("--set", type=int, default=None, help="锁定股数，0=恢复自适应")
    ap.add_argument("--no-upgrade", action="store_true")
    a = ap.parse_args()
    r = set_user_lot(a.code, a.set, allow_upgrade=not a.no_upgrade) if a.set is not None \
        else decide(a.code, hold=a.hold or None, price=a.price or None,
                    allow_upgrade=not a.no_upgrade)
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
