# -*- coding: utf-8 -*-
"""量化持仓（模拟盘）—— 精选池自动买卖（2026-09-23 用户需求 ②）。

## 口径（用户 2026-09-23 确认）

- **池** = 三周期选股（`AutoQuant/data/candidates_quant.json`：短线/中线/长线/板块轮动）
  ∪ ETF 精选（`data/_etf_live_picks.json`：全行业扫描 top5 + 埋伏）。
- **分析窗口** = 09:35~10:30（早盘）+ 14:00（午后）各一次。
- **买入** = 现价 ≤ 昨收 ×(1−回撤阈值)（抓「瞬间拉低」），阈值随大盘环境动态 1.5%~3.0%。
- **大盘环境** = 指数（`smalltools/data/_index_market.json`）+ 宏观哨兵
  （`_macro_sentinel_cache.json`：美国/新闻）+ 板块资金流（`_last_scan.json`）。
  · 指数跌幅 > 1.5% → **暂停买入**（stop）；0.8%~1.5% → caution（阈值加大）。
- **卖出** = 止盈 +5% / 止损 −3% / **未来 5 个交易日内无条件平仓**。
- **数据** = `data/kline_store.json` 日K + 腾讯实时（无分时 API，用日K+实时近似）。
- **边界**：此处**纯模拟**；真实下单接口与更优算法保留在 alpha 项目实现。

## 用法

    python _quant_positions.py --scan        # 窗口内扫描池 → 模拟买入 + 结算
    python _quant_positions.py --settle      # 只结算（止盈/止损/到期）
    python _quant_positions.py --status      # 打印模拟持仓与统计
    python _quant_positions.py --backtest 10 # 近 N 交易日日K回放（验证策略，不写盘）
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

STATE_JSON = os.path.join(ROOT, "data", "_quant_positions.json")
CAND_JSON = os.path.join(ROOT, "AutoQuant", "data", "candidates_quant.json")
ETF_PICKS_JSON = os.path.join(ROOT, "data", "_etf_live_picks.json")

# ── 策略参数 ──────────────────────────────────────────────
RETRACT_BASE = 0.015        # 基础回撤阈值 1.5%（"瞬间拉低"）
RETRACT_CAUTION = 0.025     # caution 环境加大到 2.5%
RETRACT_MAX = 0.030         # 上限 3.0%
TAKE_PROFIT = 0.05          # 止盈 +5%
STOP_LOSS = 0.03            # 止损 -3%
HOLD_DAYS_MAX = 5           # 未来 5 个交易日内完全卖出
PER_POSITION_YUAN = 20000.0  # 每笔模拟买入金额（元）


# ── 数据加载 ──────────────────────────────────────────────
def load_pool():
    """精选池 = 三周期选股 ∪ ETF 精选。返回 [{code,name,src}]（去重）。"""
    out = {}
    try:
        with open(CAND_JSON, encoding="utf-8") as f:
            d = json.load(f)
        for grp, items in (d.get("groups") or {}).items():
            for it in (items or []):
                code = str(it.get("secid") or it.get("code") or "").split(".")[-1][-6:]
                if len(code) == 6 and code.isdigit():
                    out.setdefault(code, {"code": code, "name": it.get("name") or "", "src": grp})
    except (OSError, ValueError) as e:
        print("[warn] 读三周期候选失败: %s" % e)
    try:
        with open(ETF_PICKS_JSON, encoding="utf-8") as f:
            d = json.load(f)
        items = d if isinstance(d, list) else (d.get("picks") or d.get("items") or [])
        for it in items:
            if not isinstance(it, dict):
                continue
            code = str(it.get("code") or it.get("secid") or "").split(".")[-1][-6:]
            if len(code) == 6 and code.isdigit():
                out.setdefault(code, {"code": code, "name": it.get("name") or "",
                                      "src": "ETF精选"})
    except (OSError, ValueError):
        pass
    return list(out.values())


def env_snapshot():
    """大盘环境快照 → (level, detail)：level ∈ ok/caution/stop。"""
    idx_pct = None
    try:
        with open(os.path.join(HERE, "data", "_index_market.json"), encoding="utf-8") as f:
            d = json.load(f)
        # 兼容多种结构：取第一个含 change/pct 的指数
        for k in ("indices", "data", "list"):
            arr = d.get(k) if isinstance(d, dict) else None
            if isinstance(arr, list):
                for it in arr:
                    v = it.get("changePct") or it.get("pct") or it.get("zdf")
                    if isinstance(v, (int, float)):
                        idx_pct = float(v)
                        break
            if idx_pct is not None:
                break
        if idx_pct is None and isinstance(d, dict):
            for v in d.values():
                if isinstance(v, dict):
                    p = v.get("changePct") or v.get("pct") or v.get("zdf")
                    if isinstance(p, (int, float)):
                        idx_pct = float(p)
                        break
    except (OSError, ValueError):
        pass

    macro_note = ""
    try:
        with open(os.path.join(HERE, "_macro_sentinel_cache.json"), encoding="utf-8") as f:
            m = json.load(f)
        macro_note = str(m.get("level") or m.get("state") or "")[:20]
    except (OSError, ValueError):
        pass

    if idx_pct is None:
        return "ok", "指数数据缺失（按 ok 处理）"
    if idx_pct <= -1.5:
        return "stop", "指数 %.2f%% ≤ -1.5%%（暂停买入）%s" % (idx_pct, macro_note)
    if idx_pct <= -0.8:
        return "caution", "指数 %.2f%%（收紧买入阈值）%s" % (idx_pct, macro_note)
    return "ok", "指数 %.2f%%%s" % (idx_pct, macro_note)


def _store():
    import _kline_store as ks
    st = getattr(_store, "_cache", None)
    if st is None:
        st = ks.load_store()
        _store._cache = st
    return st


def _snaps_of(code6, n=30):
    ent = _store().get(("sh" if code6[:1] in ("5", "6", "9") else "sz") + code6)
    bars = (ent.get("snaps") or []) if isinstance(ent, dict) else (ent or [])
    return bars[-n:]


def _realtime(code6):
    """腾讯实时（复用守护里已验证的实现）。失败返回 {}。"""
    try:
        from _holdings_flow_daemon import _tencent_one
        return _tencent_one(code6) or {}
    except Exception:  # noqa: BLE001
        return {}


# ── 模拟盘状态 ────────────────────────────────────────────
def _load_state():
    if not os.path.isfile(STATE_JSON):
        return {"positions": [], "closed": [], "asof": ""}
    try:
        with open(STATE_JSON, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("positions", [])
        d.setdefault("closed", [])
        return d
    except (OSError, ValueError):
        return {"positions": [], "closed": [], "asof": ""}


def _save_state(d):
    os.makedirs(os.path.dirname(STATE_JSON), exist_ok=True)
    tmp = STATE_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_JSON)


def _trading_days_between(d1, d2):
    """a 股交易日近似：工作日计数（与 _publish_candidates 的近似口径一致）。"""
    try:
        a = datetime.date.fromisoformat(d1)
        b = datetime.date.fromisoformat(d2)
    except (ValueError, TypeError):
        return 0
    n, cur = 0, a
    while cur < b:
        cur += datetime.timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n


# ── 核心：扫描买入 + 结算 ─────────────────────────────────
def scan(dry=False, log=print):
    """窗口内扫描池：先结算（止盈/止损/到期），再按环境判断模拟买入。"""
    today = datetime.date.today().strftime("%Y-%m-%d")
    st = _load_state()
    env, env_txt = env_snapshot()
    log("[环境] %s" % env_txt)

    # ① 结算（卖出）
    sold = 0
    keep = []
    for p in st["positions"]:
        q = _realtime(p["code"])
        price = q.get("price") or 0.0
        held = _trading_days_between(p.get("buy_date") or today, today)
        reason = None
        if price and price >= p["tp"]:
            reason = "止盈"
        elif price and price <= p["sl"]:
            reason = "止损"
        elif held >= HOLD_DAYS_MAX:
            reason = "到期平仓(%d个交易日)" % held
        if reason and price:
            pnl = (price / p["buy_price"] - 1) * 100
            p.update({"sell_date": today, "sell_price": round(price, 3),
                      "pnl_pct": round(pnl, 2), "reason": reason})
            st["closed"].append(p)
            sold += 1
            log("  💰 卖出 %s(%s) %s %.2f→%.2f %+.2f%%" % (
                p.get("name"), p["code"], reason, p["buy_price"], price, pnl))
        else:
            keep.append(p)
    st["positions"] = keep

    # ② 买入（环境允许 + 回撤达标）
    bought = 0
    if env == "stop":
        log("  ⛔ 环境 stop，暂停买入")
    else:
        thr = RETRACT_CAUTION if env == "caution" else RETRACT_BASE
        thr = min(thr, RETRACT_MAX)
        held_codes = {p["code"] for p in st["positions"]}
        for cand in load_pool():
            code = cand["code"]
            if code in held_codes:
                continue
            snaps = _snaps_of(code)
            if len(snaps) < 2:
                continue
            prev_close = float(snaps[-1].get("close") or 0)   # 最近交易日收盘
            q = _realtime(code)
            price = q.get("price") or 0.0
            if not price or prev_close <= 0:
                continue
            drop = (price / prev_close - 1)
            if drop <= -thr:                                  # 瞬间拉低达标
                qty = int(PER_POSITION_YUAN / price / 100) * 100
                if qty <= 0:
                    continue
                st["positions"].append({
                    "code": code, "name": cand.get("name") or "",
                    "src": cand.get("src") or "", "buy_date": today,
                    "buy_price": round(price, 3), "qty": qty,
                    "tp": round(price * (1 + TAKE_PROFIT), 3),
                    "sl": round(price * (1 - STOP_LOSS), 3),
                    "prev_close": prev_close,
                })
                bought += 1
                log("  🟢 买入 %s(%s)[%s] %.2f（回撤%.2f%%→阈值%.1f%%）%d股" % (
                    cand.get("name"), code, cand.get("src"), price,
                    drop * 100, thr * 100, qty))
    st["asof"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not dry:
        _save_state(st)
    log("[本轮] 买入 %d · 卖出 %d · 在持 %d" % (bought, sold, len(st["positions"])))
    return bought, sold


def status(log=print):
    st = _load_state()
    log("=== 量化持仓（模拟） 更新于 %s ===" % (st.get("asof") or "-"))
    tot_cost = tot_val = 0.0
    for p in st["positions"]:
        q = _realtime(p["code"])
        price = q.get("price") or p["buy_price"]
        val = price * p["qty"]
        cost = p["buy_price"] * p["qty"]
        tot_cost += cost
        tot_val += val
        held = _trading_days_between(p.get("buy_date") or "", datetime.date.today().strftime("%Y-%m-%d"))
        log("  %-8s %s [%s] 成本%.2f 现价%.2f %+.2f%% 持%d日 止盈%.2f/止损%.2f" % (
            p.get("name"), p["code"], p.get("src"), p["buy_price"], price,
            (price / p["buy_price"] - 1) * 100, held, p["tp"], p["sl"]))
    if tot_cost:
        log("  合计 市值%.0f 成本%.0f 浮盈%+.2f%%" % (tot_val, tot_cost, (tot_val / tot_cost - 1) * 100))
    closed = st.get("closed") or []
    if closed:
        win = sum(1 for c in closed if (c.get("pnl_pct") or 0) > 0)
        avg = sum(c.get("pnl_pct") or 0 for c in closed) / len(closed)
        log("  已平仓 %d 笔 · 胜率 %.0f%% · 均值 %+.2f%%" % (
            len(closed), win / len(closed) * 100, avg))
    return st


def backtest(days=10, log=print):
    """近 N 交易日日K回放：当日最低价 ≤ 昨收×(1−thr) → 以该价成交；
    之后 5 个交易日内最高/最低先触止盈/止损，否则第 5 日收盘平仓。"""
    st = _store()
    pool = load_pool()
    if not pool:
        log("池为空（candidates_quant.json 缺失？）")
        return
    # 交易日轴 = 上证指数标的 sh000001 的末 N+6 根
    idx = st.get("sh000001") or st.get("sh000688")
    bars = (idx.get("snaps") or []) if isinstance(idx, dict) else (idx or [])
    if len(bars) < days + HOLD_DAYS_MAX + 2:
        log("指数K线不足，无法回放")
        return
    dates = [b.get("date") for b in bars]
    thr = RETRACT_BASE
    trades = []
    for i in range(len(bars) - days - HOLD_DAYS_MAX, len(bars) - HOLD_DAYS_MAX):
        d = dates[i]
        for cand in pool:
            code = cand["code"]
            snaps = _snaps_of(code, n=len(bars) + 2)
            if len(snaps) < len(bars):
                snaps = _snaps_of(code, n=300)
            idx_of = {b.get("date"): b for b in snaps}
            bar = idx_of.get(d)
            entry = idx_of.get(dates[i - 1]) if i > 0 else None
            if not bar or not entry:
                continue
            prev_close = float(entry.get("close") or 0)
            if prev_close <= 0:
                continue
            low = float(bar.get("low") or 0)
            if low <= 0 or low > prev_close * (1 - thr):
                continue
            buy = prev_close * (1 - thr)
            tp = buy * (1 + TAKE_PROFIT)
            sl = buy * (1 - STOP_LOSS)
            exit_px, exit_reason, exit_d = None, "", ""
            fut = [dates[j] for j in range(i + 1, i + 1 + HOLD_DAYS_MAX)]
            for fd in fut:
                b2 = idx_of.get(fd)
                if not b2:
                    continue
                hi, lo = float(b2.get("high") or 0), float(b2.get("low") or 0)
                if hi >= tp:
                    exit_px, exit_reason, exit_d = tp, "止盈", fd
                    break
                if lo <= sl:
                    exit_px, exit_reason, exit_d = sl, "止损", fd
                    break
            if exit_px is None:
                last_b = idx_of.get(fut[-1]) if fut else None
                if last_b:
                    exit_px, exit_reason, exit_d = float(last_b.get("close") or buy), "到期", fut[-1]
            if exit_px:
                trades.append({"code": code, "name": cand.get("name"), "src": cand.get("src"),
                               "buy_date": d, "buy": round(buy, 3), "sell_date": exit_d,
                               "sell": round(exit_px, 3), "reason": exit_reason,
                               "pnl_pct": round((exit_px / buy - 1) * 100, 2)})
    if not trades:
        log("近 %d 日回放：无触发（阈值 %.1f%%）" % (days, thr * 100))
        return
    win = sum(1 for t in trades if t["pnl_pct"] > 0)
    avg = sum(t["pnl_pct"] for t in trades) / len(trades)
    log("=== 量化持仓策略回放（近 %d 日 · 池 %d 只 · 成交 %d 笔）===" % (days, len(pool), len(trades)))
    log("  胜率 %.0f%% · 均值 %+.2f%% · 最好 %+.2f%% · 最差 %+.2f%%" % (
        win / len(trades) * 100, avg,
        max(t["pnl_pct"] for t in trades), min(t["pnl_pct"] for t in trades)))
    for t in trades[:15]:
        log("  %-8s %s %s %.2f→%.2f %+.2f%% (%s)" % (
            t["name"], t["code"], t["buy_date"], t["buy"], t["sell"],
            t["pnl_pct"], t["reason"]))
    return trades


def main():
    ap = argparse.ArgumentParser(description="量化持仓（模拟盘）：精选池自动买卖")
    ap.add_argument("--scan", action="store_true", help="扫描池 → 模拟买入 + 结算")
    ap.add_argument("--settle", action="store_true", help="只结算（止盈/止损/到期）")
    ap.add_argument("--status", action="store_true", help="打印模拟持仓与统计")
    ap.add_argument("--backtest", type=int, default=0, help="近 N 交易日日K回放")
    ap.add_argument("--dry", action="store_true", help="不写盘")
    a = ap.parse_args()
    if a.backtest:
        backtest(a.backtest)
    elif a.status:
        status()
    elif a.settle:
        st = _load_state()
        env, env_txt = env_snapshot()
        print("[环境] %s" % env_txt)
        print("在持 %d 只（--settle 与 --scan 共用结算逻辑）" % len(st["positions"]))
        scan(dry=True)
    else:
        scan(dry=a.dry)
    return 0


if __name__ == "__main__":
    sys.exit(main())
