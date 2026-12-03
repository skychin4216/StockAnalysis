# -*- coding: utf-8 -*-
"""实验：主板科技跟科技变盘（行业/名称路由 vs 代码前缀路由）效果对比（2026-10-03）。

不改变线上 `regime_exit_monitor.py` 的路由；纯离线对比，看「把主板科技改跟科创50」
在 19 万样本回测里到底更优还是只会多误砍，并给出当前持仓在拟改路由下的即时判定。

科技判定（双口径，互为补充）：
  · industry 含 半导体/消费电子/元件/光学光电子/电子/计算机/通信/软件/集成电路/LED/面板/PCB/MLCC/功率…
  · name 含 半导体/微电/芯片/集成/光模块/存储/封测/算力/IDC/信息…
路由：
  · 代码前缀：688/689→kc(科创50)，300/301→cyb(创业板)，其余→main(上证)
  · 拟改(行业)：在代码前缀基础上，主板且科技 → kc(跟科创50 偏离斜率)
"""
import argparse
import bisect
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

# 2026-12-02：搬到 regime/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from kline.kline_store import load_store  # noqa: E402
from market import market_env as ME # noqa: E402

TECH_IND_KW = ["半导体", "消费电子", "元件", "光学光电子", "其他电子", "电子",
               "计算机", "通信", "软件", "集成电路", "芯片", "LED", "面板",
               "PCB", "MLCC", "功率", "电子化学品"]
TECH_NAME_KW = ["半导体", "微电", "芯片", "集成", "光模块", "存储", "封测",
                "算力", "IDC", "信息", "兆易", "士兰", "英维克"]


def is_tech(industry, name):
    ind = industry or ""
    nm = name or ""
    if any(k in ind for k in TECH_IND_KW):
        return True
    if any(k in nm for k in TECH_NAME_KW):
        return True
    return False


def board_code(code):
    c = (code or "").replace(".", "")
    if c.startswith("688") or c.startswith("689"):
        return "kc"
    if c.startswith("300") or c.startswith("301"):
        return "cyb"
    return "main"


def board_prop(code, industry, name):
    b = board_code(code)
    if b != "main":
        return b
    return "kc" if is_tech(industry, name) else "main"


def build_series(store, start, slope_days=20):
    sh = sorted(store.get("sh000001", {}).get("snaps", []), key=lambda s: s["date"])
    lo = bisect.bisect_left([s["date"] for s in sh], start)
    series, prev_d = {}, None
    t0 = time.time()
    for t in range(lo, len(sh)):
        d = sh[t]["date"]
        sub = sh[:t + 1]
        div = ME.divergence(sub, 20)
        rgm = ME.regime(sub)
        series[d] = {
            "div": div, "rgm": rgm,
            "prev_div": series[prev_d]["div"] if prev_d else None,
            "prev_rgm": series[prev_d]["rgm"] if prev_d else None,
            "dev_slope": 0.0, "dev_slope_cyb": 0.0, "limit": "normal",
        }
        prev_d = d
    # 指数偏离斜率（科创50 / 创业板 vs 上证，起点归一化）
    dm = {}
    for cid in ("sh000001", "sh000688", "sz399006"):
        sn = store.get(cid, {}).get("snaps") or []
        if sn:
            dm[cid] = {s["date"]: s["close"] for s in sn if s.get("close")}
    if all(c in dm for c in ("sh000001", "sh000688", "sz399006")):
        common = sorted(set(dm["sh000001"]) & set(dm["sh000688"]) & set(dm["sz399006"]))
        common = [d for d in common if d >= start]
        if common:
            b0, k0, y0 = (dm["sh000001"][common[0]], dm["sh000688"][common[0]],
                          dm["sz399006"][common[0]])
            for i, d in enumerate(common):
                nsh = dm["sh000001"][d] / b0 * 100.0
                dev_kc = dm["sh000688"][d] / k0 * 100.0 - nsh
                dev_cyb = dm["sz399006"][d] / y0 * 100.0 - nsh
                sl_kc = 0.0
                sl_cyb = 0.0
                if i >= slope_days:
                    pd = common[i - slope_days]
                    sl_kc = dev_kc - (dm["sh000688"][pd] / k0 * 100.0
                                      - dm["sh000001"][pd] / b0 * 100.0)
                    sl_cyb = dev_cyb - (dm["sz399006"][pd] / y0 * 100.0
                                        - dm["sh000001"][pd] / b0 * 100.0)
                r = series.get(d)
                if r:
                    r["dev_slope"] = round(sl_kc, 2)
                    r["dev_slope_cyb"] = round(sl_cyb, 2)
    # 涨跌停密度（恐慌）
    try:
        from stats.limit_stats import limit_of
        up_c, dn_c, tot_c = {}, {}, {}
        for cid, ent in store.items():
            if cid in ("sh000001", "sz399001", "sz399006", "sh000300"):
                continue
            lim = limit_of(cid)
            for s in ent.get("snaps", []):
                if s["date"] < start:
                    continue
                chg = s.get("changePct")
                if chg is None:
                    continue
                dt = s["date"]
                tot_c[dt] = tot_c.get(dt, 0) + 1
                if chg >= lim * 98.0:
                    up_c[dt] = up_c.get(dt, 0) + 1
                elif chg <= -lim * 98.0:
                    dn_c[dt] = dn_c.get(dt, 0) + 1
        for dt, n in tot_c.items():
            if not n:
                continue
            up = up_c.get(dt, 0) * 100.0 / n
            dn = dn_c.get(dt, 0) * 100.0 / n
            rg = ("panic" if dn >= 4.0 else "euphoria" if up >= 4.0
                  else "caution" if (dn >= 2.0 or up >= 2.0) else "normal")
            r = series.get(dt)
            if r:
                r["limit"] = rg
    except Exception as e:  # noqa: BLE001
        print("  (涨跌停密度不可用，跳过：%s)" % e)
    print("大盘环境序列: %d 日（%.1fs）" % (len(series), time.time() - t0))
    return series


def stats(rets):
    if not rets:
        return dict(n=0, win=0.0, exp=0.0, pf=0.0)
    n = len(rets)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    win = len(wins) / n * 100
    exp = sum(rets) / n * 100
    aw = sum(wins) / len(wins) if wins else 0.0
    al = sum(losses) / len(losses) if losses else 0.0
    pf = (aw / -al) if al < 0 else (float("inf") if aw > 0 else 0.0)
    return dict(n=n, win=round(win, 1), exp=round(exp, 2), pf=round(pf, 2))


def simulate(store, series, boardfn, meta, a):
    """采用变体（转折点+仅亏损+恐慌不砍）。boardfn(code,ind,name)->board。"""
    rets, early = [], 0
    sh = sorted(store.get("sh000001", {}).get("snaps", []), key=lambda s: s["date"])
    all_dates = [s["date"] for s in sh if a.start <= s["date"] <= a.end]
    asofs = all_dates[::a.step]
    for asof in asofs:
        for cid, (snaps, ds, ind, nm) in meta.items():
            i = bisect.bisect_right(ds, asof) - 1
            if i < a.min_bars - 1:
                continue
            ei = i + 1
            if ei >= len(snaps):
                continue
            entry = snaps[ei].get("open") or snaps[ei].get("close")
            if not entry or entry <= 0:
                continue
            sl_p = entry * (1 + a.sl / 100.0) if a.sl < 0 else None
            tp_p = entry * (1 + a.tp / 100.0) if a.tp > 0 else None
            end = min(ei + a.hold, len(snaps))
            board = boardfn(cid, ind, nm)
            for j in range(ei, end):
                snap = snaps[j]
                d = snap["date"]
                o = snap.get("open") or entry
                lo_ = snap.get("low") or o
                hi_ = snap.get("high") or o
                cl = snap.get("close") or o
                last = (j == end - 1)
                if sl_p is not None:
                    if o <= sl_p:
                        r = o / entry - 1.0
                        break
                    if lo_ <= sl_p:
                        r = sl_p / entry - 1.0
                        break
                if tp_p is not None and hi_ >= tp_p:
                    r = tp_p / entry - 1.0
                    break
                sig = series.get(d) or {}
                trig = False
                if sig.get("limit") == "panic":
                    trig = False
                elif board == "kc":
                    if sig.get("dev_slope", 0.0) <= -a.dev_thr:
                        trig = True
                elif board == "cyb":
                    if sig.get("dev_slope_cyb", 0.0) <= -a.dev_thr:
                        trig = True
                else:  # 主板：上证顶背离/转空（转折点）
                    if sig.get("div") == "TOP" and sig.get("prev_div") != "TOP":
                        trig = True
                    elif sig.get("rgm") == "BEAR" and sig.get("prev_rgm") != "BEAR":
                        trig = True
                if (not last) and trig:
                    if cl >= entry:
                        pass  # 赢家不砍
                    else:
                        r = cl / entry - 1.0
                        early += 1
                        break
                if last:
                    r = cl / entry - 1.0
                    break
            if r is not None:
                rets.append(r)
    return rets, early


def main():
    ap = argparse.ArgumentParser(description="主板科技跟科技变盘·效果对比实验")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default="2026-09-27")
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--sl", type=float, default=-12.0)
    ap.add_argument("--tp", type=float, default=20.0)
    ap.add_argument("--min-bars", type=int, default=60)
    ap.add_argument("--dev-thr", type=float, default=6.0)
    ap.add_argument("--slope-days", type=int, default=20)
    a = ap.parse_args()

    store = load_store()
    series = build_series(store, a.start, a.slope_days)

    pool = {}
    for cid, ent in store.items():
        if cid.startswith(("sh000", "sz399")):
            continue
        nm = ent.get("name") or ""
        if any(w in nm for w in ("ST", "退", "PT")):
            continue
        snaps = sorted(ent.get("snaps", []), key=lambda s: s["date"])
        if len(snaps) < a.min_bars:
            continue
        if float(snaps[-1].get("close") or 0) < 3.0:
            continue
        ind = ent.get("industry") or ""
        pool[cid] = (snaps, [s["date"] for s in snaps], ind, nm)
    print("合格候选池: %d 只" % len(pool))
    tech = set(c for c, v in pool.items() if is_tech(v[2], v[3]))
    print("其中科技(行业/名称双口径): %d 只" % len(tech))

    def run(boardfn, subset=None):
        meta = {c: v for c, v in pool.items() if (subset is None or c in subset)}
        return simulate(store, series, boardfn, meta, a)

    def line(label, rets, early):
        s = stats(rets)
        return ("  %-22s n=%d 胜率%s 期望%s 盈亏比%s 提前了结%s%%"
                % (label, s["n"], s["win"], s["exp"], s["pf"],
                   round(early * 100.0 / max(1, s["n"]), 1)))

    print("\n===== 全样本（19万级）=====")
    rc, ec = run(lambda c, i, n: board_code(c))
    rp, ep = run(lambda c, i, n: board_prop(c, i, n))
    print(line("路由=代码前缀(当前)", rc, ec))
    print(line("路由=行业/名称(拟改)", rp, ep))

    print("\n===== 科技行业子集（%d 只）=====" % len(tech))
    rc2, ec2 = run(lambda c, i, n: board_code(c), tech)
    rp2, ep2 = run(lambda c, i, n: board_prop(c, i, n), tech)
    print(line("路由=代码前缀(当前)", rc2, ec2))
    print(line("路由=行业/名称(拟改)", rp2, ep2))

    # ── 当前持仓·拟改路由即时判定 ──
    try:
        from market import regime_exit_monitor as RM 
        from daemon import holdings_flow_daemon as hfd 
        st = RM.regime_state()
        if st:
            p = os.path.join(_ROOT, "data", "_holdings.json")
            hh = json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else []
            quotes = {}
            for h in hh:
                c = h.get("code") or ""
                if c:
                    q = hfd._tencent_one(c)
                    if q:
                        quotes[c] = q
            print("\n=== 当前持仓·拟改路由(行业)即时判定 ===")
            print("  大盘: 背离%s 大盘%s 科创50斜率%s 创业板斜率%s 恐慌%s"
                  % (st["div"], st["rgm"], st["dev_slope"],
                     st["dev_slope_cyb"], st["panic"]))
            hits = 0
            for h in hh:
                c = h.get("code") or ""
                nm = h.get("name") or ""
                ind = (store.get(("sh" if c[:1] in "69" else "sz") + c, {}) or {}).get("industry") or ""
                board = board_prop(c, ind, nm)
                cost = None
                for k in ("avg", "avg_buy_price", "avg_cost", "cost", "buy_price", "price"):
                    if h.get(k):
                        try:
                            cost = float(h[k])
                            break
                        except (TypeError, ValueError):
                            continue
                q = quotes.get(c) or {}
                price = q.get("price")
                pnl = (price / cost - 1) * 100 if cost and price else None
                ex, reason = RM.should_exit(pnl, st, board=board, dev_slope_thr=a.dev_thr)
                flag = "🔴提前止损" if ex else "持有"
                print("  %s %-8s 板块=%s 盈亏%s%%  %s  %s"
                      % (c, nm, board, round(pnl, 2) if pnl is not None else None, flag, reason))
                if ex:
                    hits += 1
            print("拟改路由下触发提前止损: %d 只" % hits)
    except Exception as e:  # noqa: BLE001
        print("持仓预览跳过: %s" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
