# -*- coding: utf-8 -*-
"""## 账户级仓位额度（Position Quota）—— 下单前统一校验（PC 单一事实源，2026-12-23）

回答「下单前有没有看账户还有多少额度」：以前 auto_orders 只看单笔风险预算/push 候选，
不查账户总仓位/可用现金；trade_gateway 只看固定 50%/35%。本模块把口径统一为：

### 分层仓位上限（总持仓市值 / 总权益）
| 市场宽度 regime | 上限 | 说明 |
|---|---|---|
| 冰点 <=20% | 80% | 超跌，允许提高到 6~8 层 |
| 偏冷 20~35% | 65% | 6~7 层 |
| 中性 35~65% | 50% | 常态半仓（沿用用户「尽量半仓」） |
| 偏热 65~80% | 40% | 减仓 |
| 沸点 >=80% | 30% | 3 层以内，冲高先卖不追高 |

叠加回撤保护（沿用 2026-10-31 口径）：组合浮亏 <= -8% 禁开新仓；<= -3% 总仓位上限收紧到 35%。

### 单票 / 集中度 / 现金
- 单票上限 `SINGLE_CAP`（默认 20%，trade_guard.maxSingleRatio 可改）
- 前 2 大合计 <= 55%
- 新开买单金额 <= 可用现金（account.json `available_cash`），留 0.5% 手续费缓冲
- 最多持仓只数 `maxPositions`（trade_guard，默认 8）

### 账户数据
`data/qmt_bridge/account.json`（QMT 内置策略 WBO `_export_account` 导出）：
`{total_asset, available_cash, cash, market_value, frozen_cash, position_profit, ts}`。
缺文件时回落 `positions_export.json` 估算市值（cash 不可得→带 `cash_known=False` 标记）。
"""
from __future__ import annotations

import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

try:
    from util import bootstrap as _boot
    ROOT = _boot.repo_root()
except Exception:  # noqa: BLE001
    ROOT = os.path.dirname(_TOOLS)

BRIDGE = os.path.join(ROOT, "data", "qmt_bridge")
ACCOUNT_FILE = os.path.join(BRIDGE, "account.json")
POS_FILE = os.path.join(BRIDGE, "positions_export.json")
GUARD_FILE = os.path.join(ROOT, "data", "trade_guard.json")

# ── 分层仓位上限（与 APK PositionQuota.kt 同口径）──
TIER_CAP = {
    "冰点": 0.80,
    "偏冷": 0.65,
    "中性": 0.50,
    "偏热": 0.40,
    "沸点": 0.30,
}
DEFAULT_CAP = 0.50
DD_NO_NEW = -0.08          # 组合浮亏线：禁开新仓
DD_TIGHT = -0.03           # 浮亏收紧线
DD_TIGHT_CAP = 0.35
SINGLE_CAP = 0.20
TOP2_CAP = 0.55
CASH_BUFFER = 0.005        # 手续费/滑点缓冲
ACCOUNT_STALE_SEC = 30 * 60


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def tier_cap(regime: str) -> float:
    return float(TIER_CAP.get(str(regime or ""), DEFAULT_CAP))


def _guard():
    g = _load(GUARD_FILE, {}) or {}
    # 2026-12-24 用户口径：ETF 0~2 / 股票 0~4，0=禁止该类新开仓（不能当成缺省 1）
    def _int_key(key, default):
        return int(g[key]) if key in g and g[key] is not None else default
    return {
        "maxPositions": int(g.get("maxPositions") or 8),
        "maxEtfPositions": _int_key("maxEtfPositions", 1),
        "maxStockPositions": _int_key("maxStockPositions", 1),
        "maxSingleRatio": float(g.get("maxSingleRatio") or (SINGLE_CAP * 100)),
    }


def _is_etf_code(code: str) -> bool:
    try:
        from util.stock_filter import is_etf
        return bool(is_etf(code))
    except Exception:  # noqa: BLE001
        return str(code or "")[-6:][:2] in ("51", "56", "58", "15", "16", "18")


def _norm(code: str) -> str:
    c = str(code or "").strip().lower().replace(".", "")
    if c.startswith(("sh", "sz", "bj")):
        return c[:2] + "".join(ch for ch in c[2:] if ch.isdigit())[-6:]
    digits = "".join(ch for ch in c if ch.isdigit())[-6:]
    if not digits:
        return c
    return ("sh" if digits.startswith(("6", "5", "9")) else "sz") + digits


def _price_of(code: str, fallback: float = 0.0) -> float:
    """最优实时价：qmt 快照 / 分片末根收盘，取不到用成本。"""
    try:
        from qmt import qmt_snapshot as _qs
        p = float(_qs.last_of(_norm(code)) or 0)
        if p > 0:
            return p
    except Exception:  # noqa: BLE001
        pass
    try:
        from kline import kline_store as _ks
        st = _ks.load_store_for([_norm(code)], bars=2)
        snaps = ((st.get(_norm(code)) or {}).get("snaps") or [])
        if snaps:
            p = float(snaps[-1].get("close") or 0)
            if p > 0:
                return p
    except Exception:  # noqa: BLE001
        pass
    return float(fallback or 0)


def positions_now():
    """当前持仓列表（positions_export.json）：[{code, qty, can_use, avg, price, market_value}]。"""
    doc = _load(POS_FILE, {}) or {}
    out = []
    for p in (doc.get("positions") or []):
        code = _norm(p.get("code") or p.get("symbol") or "")
        qty = int(p.get("qty") or p.get("volume") or 0)
        if not code or qty <= 0:
            continue
        avg = float(p.get("avg") or p.get("avg_cost") or 0)
        px = float(p.get("price") or 0) or _price_of(code, avg)
        out.append({
            "code": code, "qty": qty,
            "can_use": int(p.get("can_use") or p.get("available") or qty),
            "avg": avg, "price": px,
            "market_value": px * qty,
        })
    return out


def _breadth():
    try:
        from market import breadth_regime as _BR
        return _BR.bias() or {}
    except Exception:  # noqa: BLE001
        return {}


def snapshot():
    """账户口径快照：优先 account.json（QMT WBO 导出），否则用持仓估算。"""
    acct = _load(ACCOUNT_FILE, {}) or {}
    pos = positions_now()
    mv_pos = sum(p["market_value"] for p in pos)
    ts = float(acct.get("ts") or 0)
    have_acct = bool(acct) and (float(acct.get("total_asset") or 0) > 0)
    if have_acct:
        total = float(acct.get("total_asset") or 0)
        mv = float(acct.get("market_value") or mv_pos or 0)
        if mv <= 0:
            mv = mv_pos
        cash_known = ("available_cash" in acct) or ("cash" in acct)
        cash = float(acct.get("available_cash", acct.get("cash", 0)) or 0)
        frozen = float(acct.get("frozen_cash") or 0)
        profit = float(acct.get("position_profit") or 0)
        src = "qmt_account"
    else:
        # 缺 account.json：沿用 auto_orders 旧的权益口径估算（环境变量 QMT_EQUITY 或 10 万），
        # 但现金不可得 → 不校验现金；来源明确标 estimated 便于排查。
        try:
            _eq = float(os.environ.get("QMT_EQUITY") or 100000.0)
        except ValueError:
            _eq = 100000.0
        total = max(mv_pos, _eq if _eq > 0 else 100000.0)
        mv = mv_pos
        cash_known = False
        cash = 0.0
        frozen = 0.0
        profit = 0.0
        src = "estimated_equity"
    stale = bool(ts and (time.time() - ts) > ACCOUNT_STALE_SEC)
    return {
        "ok": bool(total > 0), "total": total, "cash": cash, "cash_known": cash_known,
        "market_value": mv, "frozen_cash": frozen, "position_profit": profit,
        "positions": pos, "source": src, "ts": ts, "stale": stale,
        "drawdown": float(acct.get("drawdown") or 0) if have_acct else 0.0,
    }


def quota_state(snap=None, breadth=None):
    """计算当前仓位/上限/剩余额度。返回 dict（含 brief 文案）。"""
    snap = snap or snapshot()
    b = breadth if breadth is not None else _breadth()
    regime = str((b or {}).get("regime") or "")
    if not (b or {}).get("ok"):
        regime = ""
        breadth_note = "宽度未知（按常态50%）"
    else:
        breadth_note = "宽度%s" % regime
    cap_ratio = tier_cap(regime)
    dd = float(snap.get("drawdown") or 0)
    dd_note = ""
    if dd <= DD_NO_NEW:
        dd_note = "组合浮亏%.1f%%≤%.0f%%禁开新仓" % (dd * 100, DD_NO_NEW * 100)
    elif dd <= DD_TIGHT:
        if DD_TIGHT_CAP < cap_ratio:
            cap_ratio = DD_TIGHT_CAP
            dd_note = "浮亏%.1f%%收紧至%.0f%%" % (dd * 100, DD_TIGHT_CAP * 100)
    g = _guard()
    total = float(snap.get("total") or 0)
    mv = float(snap.get("market_value") or 0)
    gross_ratio = (mv / total) if total > 0 else 0.0
    cap_value = total * cap_ratio
    headroom = max(0.0, cap_value - mv)
    cash = float(snap.get("cash") or 0)
    cash_budget = max(0.0, cash * (1.0 - CASH_BUFFER)) if snap.get("cash_known") else None
    budget = headroom if cash_budget is None else min(headroom, cash_budget)
    held_codes = [p["code"] for p in (snap.get("positions") or [])]
    held_etf = [c for c in held_codes if _is_etf_code(c)]
    held_stock = [c for c in held_codes if not _is_etf_code(c)]
    no_new = dd_note if dd <= DD_NO_NEW else ""
    trim_target = None
    if total > 0 and gross_ratio > cap_ratio + 0.005:
        trim_target = mv - cap_value      # 需要减仓的金额（提示，不自动卖）
    st = {
        "ok": bool(snap.get("ok")), "regime": regime or "未知",
        "cap_ratio": cap_ratio, "gross_ratio": gross_ratio,
        "total": total, "market_value": mv, "headroom": headroom,
        "cash": cash, "cash_known": bool(snap.get("cash_known")),
        "budget": budget, "max_positions": g["maxPositions"],
        "max_etf_positions": g["maxEtfPositions"],
        "max_stock_positions": g["maxStockPositions"],
        "held_count": len(held_codes), "held_codes": held_codes,
        "held_etf": held_etf, "held_stock": held_stock,
        "single_cap": min(0.30, g["maxSingleRatio"] / 100.0),
        "top2_cap": TOP2_CAP, "drawdown": dd, "no_new_reason": no_new,
        "trim_target": trim_target, "source": snap.get("source"),
        "stale": bool(snap.get("stale")),
        "counts": {},  # 累计已放行买单（code -> amount）
    }
    st["brief"] = brief(st, breadth_note, dd_note)
    return st


def brief(st, breadth_note=None, dd_note=None):
    regime = st.get("regime") or "未知"
    s = ("仓位%.0f%%/上限%.0f%%（%s）剩余额度%.0f元"
         % (st.get("gross_ratio", 0) * 100, st.get("cap_ratio", 0) * 100,
            breadth_note or ("宽度%s" % regime), st.get("headroom", 0)))
    if st.get("cash_known"):
        s += "｜可用现金%.0f元" % st.get("cash", 0)
    if dd_note:
        s += "｜%s" % dd_note
    if st.get("trim_target"):
        s += "｜⚠ 超过上限建议减仓%.0f元" % st.get("trim_target")
    if st.get("held_count") is not None:
        s += "｜持仓%d/%d只" % (st.get("held_count", 0), st.get("max_positions", 0))
    if st.get("max_etf_positions") is not None:
        s += "（ETF %d/%d · 股票 %d/%d）" % (
            len(st.get("held_etf") or []), st.get("max_etf_positions", 0),
            len(st.get("held_stock") or []), st.get("max_stock_positions", 0))
    return s


def check_buy(orders, st=None, snap=None, update=True):
    """买入校验（可批量，累计扣减额度）。orders: [{code/symbol, qty, price, ...} 或 Order]。

    返回 (ok_list, rejected_list, st)；rejected: [(order, reason)]。
    """
    st = st or quota_state(snap)
    pos = (snap or {}).get("positions") if snap else None
    if pos is None:
        pos = positions_now()
    mv = float(st.get("market_value") or 0)
    total = float(st.get("total") or 0)
    add_total = float(sum(st.get("counts", {}).values()))
    ok, rej = [], []
    for o in orders or []:
        d = o.to_dict() if hasattr(o, "to_dict") else dict(o or {})
        code = _norm(d.get("code") or d.get("symbol") or "")
        qty = int(d.get("qty") or 0)
        price = float(d.get("price") or 0)
        amt = qty * price
        sym = "order"
        if qty <= 0 or price <= 0:
            rej.append((o, "股数/价格非法（qty=%s price=%s）" % (qty, price)))
            continue
        if not st.get("ok") or total <= 0:
            rej.append((o, "账户权益口径缺失（等待 QMT account.json 导出）→ 风控拒买"))
            continue
        if st.get("no_new_reason"):
            rej.append((o, st["no_new_reason"]))
            continue
        if code not in st["held_codes"] and st["held_count"] + len(st["counts"]) >= st["max_positions"]:
            rej.append((o, "持仓只数已达上限 %d 只" % st["max_positions"]))
            continue
        # 2026-12-24 分品类持仓只数上限（ETF / 股票分别由 trade_guard 控制）
        is_etf = _is_etf_code(code)
        held_kind = st.setdefault("held_etf" if is_etf else "held_stock", [])
        cap_kind = st.get("max_etf_positions" if is_etf else "max_stock_positions")
        cap_kind = int(cap_kind) if cap_kind is not None else None
        if cap_kind is not None and code not in held_kind and len(held_kind) >= cap_kind:
            rej.append((o, "%s%s" % (
                "ETF" if is_etf else "股票",
                "持仓上限为 0（禁止新开仓）" if cap_kind == 0
                else "持仓已达上限 %d 只" % cap_kind)))
            continue
        # 单票占比（现有持仓 + 本轮已放行）
        cur_code = sum(p["market_value"] for p in pos if p["code"] == code)
        after_code = cur_code + amt + st["counts"].get(code, 0.0)
        if total > 0 and after_code / total > st["single_cap"] + 1e-9:
            rej.append((o, "单票占比将达 %.1f%% > %.0f%%"
                        % (after_code / total * 100, st["single_cap"] * 100)))
            continue
        # 前 2 大合计
        vals = [p["market_value"] for p in pos if p["code"] != code]
        vals += [a for c, a in st["counts"].items() if c != code]
        vals.append(after_code)
        top2 = sorted(vals, reverse=True)[:2]
        if total > 0 and sum(top2) / total > st["top2_cap"] + 1e-9:
            rej.append((o, "前2大合计将达 %.1f%% > %.0f%%"
                        % (sum(top2) / total * 100, st["top2_cap"] * 100)))
            continue
        # 总仓位上限（分层 + 回撤）
        new_mv = mv + add_total + amt
        if total > 0 and new_mv / total > st["cap_ratio"] + 1e-9:
            rej.append((o, "总仓位将达 %.1f%% > 上限 %.0f%%（宽度%s）"
                        % (new_mv / total * 100, st["cap_ratio"] * 100, st["regime"])))
            continue
        # 可用现金
        if st.get("cash_known"):
            cash_left = st["cash"] * (1.0 - CASH_BUFFER) - add_total
            if amt > cash_left + 1e-6:
                rej.append((o, "可用现金不足：需%.0f 剩余额度%.0f"
                            % (amt, max(0.0, cash_left))))
                continue
        ok.append(o)
        if update:
            st["counts"][code] = st["counts"].get(code, 0.0) + amt
            add_total += amt
            if code not in held_kind:
                held_kind.append(code)
            if code in st["held_codes"] and cur_code == 0:
                st["held_count"] += 1
    st["headroom"] = max(0.0, total * st["cap_ratio"] - (mv + add_total)) if total > 0 else 0.0
    st["budget"] = st["headroom"]
    return ok, rej, st


def check_sell(orders, positions=None):
    """卖出校验：数量 <= 可用（can_use）。positions 缺省读 positions_export.json。"""
    pos = positions if positions is not None else positions_now()
    av = {p["code"]: int(p.get("can_use") or p.get("qty") or 0) for p in pos}
    known = bool(pos)
    ok, rej = [], []
    for o in orders or []:
        d = o.to_dict() if hasattr(o, "to_dict") else dict(o or {})
        code = _norm(d.get("code") or d.get("symbol") or "")
        qty = int(d.get("qty") or 0)
        if qty <= 0:
            rej.append((o, "卖出数量非法"))
            continue
        if known and code in av and qty > av[code]:
            rej.append((o, "可卖数量不足：%s 可卖%d 本次%d"
                        % (code, av[code], qty)))
            continue
        ok.append(o)
    return ok, rej


def trim_plan(st=None, positions=None):
    """超过上限时的减仓建议（只给建议，不自动卖）：按市值从大到小给出需减股数（整百）。"""
    st = st or quota_state()
    tgt = st.get("trim_target")
    if not tgt or tgt <= 0:
        return []
    pos = sorted(positions or positions_now(), key=lambda p: p.get("market_value", 0), reverse=True)
    plan, left = [], float(tgt)
    for p in pos:
        if left <= 0:
            break
        px = float(p.get("price") or 0)
        if px <= 0:
            continue
        cut_amt = min(left, float(p.get("market_value") or 0))
        lots = int((cut_amt / px) // 100)
        if lots <= 0:
            continue
        qty = min(lots * 100, int(p.get("can_use") or 0))
        if qty <= 0:
            continue
        plan.append({"code": p["code"], "qty": qty, "price": px,
                     "amount": round(qty * px, 2)})
        left -= qty * px
    return plan


def main():
    ap = __import__("argparse").ArgumentParser(description="账户级仓位额度自检")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--trim", action="store_true", help="打印超限减仓建议")
    a = ap.parse_args()
    st = quota_state()
    if a.json:
        print(json.dumps(st, ensure_ascii=False, indent=1))
    else:
        print("📊 " + st["brief"])
        print("   账户源=%s 权益=%.0f 市值=%.0f 现金=%.0f(known=%s)"
              % (st["source"], st["total"], st["market_value"], st["cash"], st["cash_known"]))
        if a.trim:
            for p in trim_plan(st):
                print("   减仓建议 %s %d股 @%.2f ≈ %.0f元"
                      % (p["code"], p["qty"], p["price"], p["amount"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
