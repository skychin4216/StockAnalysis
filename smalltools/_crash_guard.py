# -*- coding: utf-8 -*-
"""突发大跌 / 黑天鹅 自动买卖风控闸（点2 2026-10-08）。
在 alpha 自动买卖上线后，对 auto_trader.run() 的「买入」环节加一道大盘/组合/隔夜级闸门：
- 大盘急跌熔断：上证日内跌>=2% 或 创业板>=3% -> 暂停新开仓（仅允许持仓止损/做T）
- 隔夜美股风险：纳指ETF(sh513100)隔夜跌>=3% -> 次日缩小开仓规模+放宽止损（WATCH，不强制 halt）
- 组合回撤闸：量化持仓自峰值回撤>=8% -> 暂停新开仓+告警
默认关闭（AUTO_CRASH_GUARD=1 才启用），避免影响现有 dry-run 测试。
"""
import os, json, sys
SMALL = os.path.dirname(os.path.abspath(__file__))
if SMALL not in sys.path:
    sys.path.insert(0, SMALL)
ROOT = os.path.dirname(SMALL)

IDX_PANIC_SH = float(os.environ.get("CG_IDX_PANIC_SH", "2.0"))
IDX_PANIC_CY = float(os.environ.get("CG_IDX_PANIC_CY", "3.0"))
OVERSEAS_NASDAQ_DROP = float(os.environ.get("CG_NASDAQ_DROP", "3.0"))
PORT_DD_HALT = float(os.environ.get("CG_PORT_DD", "8.0"))


def _enabled():
    return os.environ.get("AUTO_CRASH_GUARD", "") in ("1", "on", "true")


def _idx_day_chg(secid):
    try:
        from _review_tools import _Bars
        sn = _Bars().snaps(secid)
        if not sn:
            return None
        c = sn[-1].get("changePct")
        return float(c) if c is not None else None
    except Exception:
        return None


def market_panic():
    sh = _idx_day_chg("sh000001")
    cy = _idx_day_chg("sz399006")
    reasons = []
    if sh is not None and sh <= -IDX_PANIC_SH:
        reasons.append("上证日内 %.2f%% <= -%.1f%%" % (sh, IDX_PANIC_SH))
    if cy is not None and cy <= -IDX_PANIC_CY:
        reasons.append("创业板日内 %.2f%% <= -%.1f%%" % (cy, IDX_PANIC_CY))
    return (len(reasons) > 0, reasons)


def _extract_closes(node):
    """从海外缓存节点抽取收盘价序列。支持 {name, snaps:[{close}]} / list-of-dict / list-of-list。"""
    out = []
    try:
        seq = None
        if isinstance(node, dict):
            if isinstance(node.get("snaps"), list) and node["snaps"]:
                seq = node["snaps"]
            else:
                for v in node.values():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        seq = v
                        break
        elif isinstance(node, list):
            seq = node
        if not seq:
            return out
        for x in seq[-60:]:
            c = None
            if isinstance(x, dict):
                c = x.get("close") or x.get("c")
            elif isinstance(x, (list, tuple)) and len(x) >= 5:
                c = x[4]
            if c is not None:
                try:
                    out.append(float(c))
                except (TypeError, ValueError):
                    pass
    except Exception:
        pass
    return out


def overnight_gap():
    try:
        p = os.path.join(ROOT, "data", "_overseas_cache.json")
        if not os.path.isfile(p):
            return (False, [])
        d = json.load(open(p, encoding="utf-8"))
        closes = _extract_closes(d.get("sh513100"))
        if len(closes) >= 2:
            a, b = closes[-2], closes[-1]
            if a and b:
                chg = (b - a) / a * 100.0
                if chg <= -OVERSEAS_NASDAQ_DROP:
                    return (True, ["纳指ETF隔夜 %.2f%% <= -%.1f%%" % (chg, OVERSEAS_NASDAQ_DROP)])
    except Exception:
        pass
    return (False, [])


def portfolio_drawdown():
    try:
        p = os.path.join(ROOT, "data", "_quant_holdings.json")
        if not os.path.isfile(p):
            return (False, [])
        d = json.load(open(p, encoding="utf-8"))
        eq = d.get("equity")
        peak = d.get("peak_equity") or eq
        if eq is None or peak is None or peak <= 0:
            return (False, [])
        dd = (peak - eq) / peak * 100.0
        if dd >= PORT_DD_HALT:
            return (True, ["组合回撤 %.2f%% >= %.1f%%" % (dd, PORT_DD_HALT)])
    except Exception:
        pass
    return (False, [])


def evaluate():
    """返回 (halt_buys, level, reasons[])。halt_buys=True 时 auto_trader 应跳过新开仓。"""
    if not _enabled():
        return (False, "OFF", ["AUTO_CRASH_GUARD 未启用"])
    reasons = []
    halt = False
    mp, mpr = market_panic()
    if mp:
        halt = True
        reasons += mpr
    od, odr = overnight_gap()
    if od:
        reasons += odr
    pd, pdr = portfolio_drawdown()
    if pd:
        halt = True
        reasons += pdr
    level = "HALT" if halt else ("WATCH" if od else "OK")
    return (halt, level, reasons)


if __name__ == "__main__":
    h, lvl, rs = evaluate()
    print("crash_guard:", lvl, h, rs)
