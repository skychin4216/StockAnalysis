"""开盘跳空缺口做T信号算法(tt_gap)（2026-10-21 整合）。



回测结论（4 只实仓票 / 约600交易日 / 统一 t_pnl 口径，无未来函数）：

- C(_t_decision 缺口规则): hit 78.5pct / mean +0.193pct / total +79.74pct

- C 加 A(技术面快照)反向否决 ENS_CA: hit 78.7pct / mean +0.204pct / total +81.50pct  (最优)

- B(多维DAG)作过滤反而更差，不纳入信号生成（仅作通知优先级标签可选）。



开盘跳空缺口做T算法 = C 为核心 + A 轻量反向否决。

对外只暴露 tt_gap_signal(snaps, prev_close, open_, code=None) -> dict(action, buy_zone, sell_zone, conf, source)。

"""

import os

import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _t_decision import decide

from _t_range import predict_range

from _signal_lib import _sma, _boll, _macd, _kdj, _atr



COST_PCT = 0.3





def _snap_tech_action(snaps):

    """A 算法：纯技术面快照，输出 正T/反T/震荡（PC 复刻 APK SignalTtComputeNode）。"""

    close = [s["close"] for s in snaps]; high = [s["high"] for s in snaps]

    low = [s["low"] for s in snaps]; vol = [s["volume"] for s in snaps]

    vwap = (high[-1] + low[-1] + close[-1]) / 3.0

    vr = vol[-1] / (_sma(vol, 5) or 1)

    _, bmid, bup = _boll(close, 20, 2)

    _, _, hist = _macd(close, 6, 13, 5)

    _, _, j = _kdj(high, low, close, 5, 3, 3)

    _atr(high, low, close, 14)

    p = close[-1]

    pos_t = p >= vwap and vr > 1.0 and (j is not None and j < 70)

    neg_t = (bup is not None and p >= bup) and vr > 1.5 and (j is not None and j > 70)

    return "正T" if pos_t else ("反T" if neg_t else "震荡")





def tt_gap_signal(snaps, prev_close, open_, code=None, market_state="OSCILLATION"):

    """统一做T信号：C(缺口规则)为主，A(技术面)反向否决。



    snaps: 截至前一交易日的日K窗口（无未来函数）；prev_close/open_: 执行日的前收与今开。

    返回 action(正T/反T/震荡) + buy_zone/sell_zone(挂单价) + conf(C的置信) + source。

    """

    pr = predict_range(snaps)

    d = decide(prev_close=prev_close, open_=open_, state=market_state, slot="",
               amplitude_ok=True, snaps=snaps)

    a = {"T_BUY": "正T", "RT_SELL": "反T", "HOLD": "震荡"}.get(d["action"], "震荡")

    bz = d.get("buy_zone") or pr.get("pred_low")

    sz = d.get("sell_zone") or pr.get("pred_high")

    # A 反向否决：技术面明确反向时，否决 C 信号（回测显示可小幅提升）

    if a != "震荡" and len(snaps) >= 20:

        at = _snap_tech_action(snaps)

        if at != "震荡" and at != a:

            a = "震荡"

    conf = d.get("confidence", 0.0)

    if not isinstance(conf, (int, float)):

        conf = 0.0

    return dict(action=a, buy_zone=bz, sell_zone=sz, conf=float(conf), source="C+A-veto")





def t_pnl(act, bz, sz, o, h, l, c):

    """统一 T 收益：正T=先买后卖(回踩买区成交,冲高卖区或收盘卖)；反T=先卖后买。"""

    if act == "震荡" or not (bz or sz):

        return 0.0

    if act == "正T" and bz:

        if l <= bz:

            ex = sz if (sz and h >= sz) else c

            return (ex - bz) / bz * 100 - COST_PCT

    if act == "反T" and sz:

        if h >= sz:

            ex = bz if (bz and l <= bz) else c

            return (sz - ex) / sz * 100 - COST_PCT

    return 0.0





if __name__ == "__main__":

    import _kline_store

    st = _kline_store.load_store()

    UNI = [c for c in ["sh600141", "sh600188", "sh601118", "sz000998", "sh601001"] if c in st]

    pnls = []

    for code in UNI:

        bars = st[code]["snaps"]; n = len(bars); start = max(60, n - 600)

        for i in range(start + 1, n):

            sw = bars[max(0, i - 1 - 250):i]

            if len(sw) < 60:

                continue

            ex = bars[i]; o = ex["open"]; h = ex["high"]; l = ex["low"]; c = ex["close"]

            r = tt_gap_signal(sw, sw[-1]["close"], ex["open"])

            pnls.append(t_pnl(r["action"], r["buy_zone"], r["sell_zone"], o, h, l, c))

    t = [x for x in pnls if x != 0.0]

    tot = sum(t); mean = tot / len(t) if t else 0.0

    hit = 100.0 * sum(1 for x in t if x > 0) / len(t) if t else 0.0

    print("tt_gap_signal self-test: universe=%s n=%d hit=%.1f%% mean=%.3f%% total=%.2f%%" % (UNI, len(t), hit, mean, tot))





ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _full_code(c):
    c = (c or "").strip()
    if c.startswith(("sh","sz","bj")): return c
    if c.startswith("6"): return "sh"+c
    if c.startswith(("0","3")): return "sz"+c
    if c.startswith(("8","4")): return "bj"+c
    return c





def _n_tt_gap_load(ctx, node, inputs):

    try:

        import _t_trade_usecase as TT

        holds = TT._tt_load_holdings()

    except Exception:

        holds = []

    hs = []

    for h in holds:

        hs.append({"code": _full_code(h.get("code", "")), "name": h.get("name", ""), "qty": h.get("qty", 0)})

    ctx.stage("signal_holdings", hs)

    ctx.stage("tt_gap_holdings", hs)

    return {"count": len(hs)}





def _n_tt_gap_compute(ctx, node, inputs):

    from _kline_store import load_store

    st = load_store()

    hs = (ctx.stage_outputs.get("signal_holdings") or [])

    rows = []

    for h in hs:

        code = h.get("code", "")

        bars = st.get(code, {}).get("snaps", [])

        if len(bars) < 5:

            continue

        snaps = bars[-60:]

        prev_close = snaps[-2]["close"]

        open_ = snaps[-1]["open"]

        try:

            r = tt_gap_signal(snaps, prev_close, open_, code=code)

        except Exception:

            continue

        rows.append({

            "code": code,

            "name": h.get("name", ""),

            "action": r.get("action"),

            "buy_zone": r.get("buy_zone"),

            "sell_zone": r.get("sell_zone"),

            "conf": r.get("conf"),

            "source": r.get("source"),

        })

    ctx.stage("tt_gap_rows", rows)

    return {"rows": len(rows)}





def _n_tt_gap_output(ctx, node, inputs):

    rows = (ctx.stage_outputs.get("tt_gap_rows") or [])

    lines = []

    for r in rows:

        act = r.get("action", "震荡")

        bz = r.get("buy_zone")

        sz = r.get("sell_zone")

        lines.append("{0}({1}) {2} 买{3} 卖{4} 置信{5}".format(

            r.get("name"), r.get("code"), act,

            round(bz, 2) if bz else 0, round(sz, 2) if sz else 0,

            round(r.get("conf", 0), 2)))

    ctx.stage("tt_gap_lines", lines)

    try:

        import json

        data = {"date": getattr(ctx, "asof", None) or "", "signals": rows}

        with open(os.path.join(ROOT, "data", "tt_gap_signals.json"), "w", encoding="utf-8") as f:

            json.dump(data, f, ensure_ascii=False, indent=2)

    except Exception as e:

        sys.stderr.write("tt_gap_output save failed: " + str(e) + "\n")

    return {"lines": len(lines)}





def register_tt_gap_modules(target=None):

    import usecase_pipeline as up

    reg = target if target is not None else (getattr(up, "NODE_IMPLS", None) or {})

    reg["tt_gap_load"] = _n_tt_gap_load

    reg["tt_gap_compute"] = _n_tt_gap_compute

    reg["tt_gap_output"] = _n_tt_gap_output

    up.NODE_IMPLS = reg

    return reg





def run_tt_gap(asof=None):

    udir = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")

    if udir not in sys.path:

        sys.path.insert(0, udir)

    sp = os.path.dirname(os.path.abspath(__file__))

    if sp not in sys.path:

        sys.path.insert(0, sp)

    import usecase_pipeline as up

    register_tt_gap_modules(getattr(up, "NODE_IMPLS", None))

    return up.UseCaseRunner("tt_gap").run()





try:

    register_tt_gap_modules()

except Exception:

    pass

