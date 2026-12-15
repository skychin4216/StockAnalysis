# -*- coding: utf-8 -*-
"""大盘/个股开盘分段回测（2026-12-15 用户口径）。

用户要求：
1. 大盘高开大概率要减仓（祖训），减仓后再考虑低吸；
2. 个股高开太多需谨慎（除龙头）；
3. 优先考虑大盘行情（震荡/上行/下行）；
4. 把以上考虑进去再回测（ABCD 四档）。

口径：
  大盘三态 = market_env.state3(sh000001) → 强势/中线/跌透（逐 asof，只看当日及以前）
  四大指数 = four_index_state → UP 个数（0~4）
  大盘 gap = 上证 open / 前收 − 1（高开>0.5% / 低开<-0.5% / 平开）
  个股 gap = 个股 open / 前收 − 1（≤2% / 2~5% / >5%；>5% 且是龙头豁免）
  龙头豁免 = 该 code 在 data/qmt_bridge/auction_leaders.json 的 limit_up_leaders 名单

输出：各层 n / fwd5 均值 / 胜率 / PF / 兑现≥3% / 均最高，找出「该减仓/该谨慎」组合。
    python smalltools/bt/market_gate_bt.py --limit 400
产物 data/stats/market_gate_bt.json
"""
import argparse
import collections
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from bt.wbo_abcd_bt import _clean, _fwd, _stat      # noqa: E402
from resonance import signal_combo_bt as S          # noqa: E402
from market.market_env import state3                # noqa: E402
from wbo.wbo_short import four_index_state          # noqa: E402

OUT = os.path.join(ROOT, "data", "stats", "market_gate_bt.json")


def _gap(snaps, i):
    if i < 1 or i >= len(snaps):
        return 0.0
    op = float(snaps[i].get("open") or 0)
    pc = float(snaps[i - 1].get("close") or 0)
    return (op / pc - 1.0) * 100.0 if op > 0 and pc > 0 else 0.0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=400)
    ap.add_argument("--bars", type=int, default=3000)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)
    store = S.K.load_store()
    codes = [c for c, e in store.items()
             if not c.startswith(("sh000", "sz399", "bj899"))
             and len(e.get("snaps") or []) >= 150][:a.limit or None]
    # 龙头名单
    leaders = set()
    try:
        lp = os.path.join(ROOT, "data", "qmt_bridge", "auction_leaders.json")
        for r in (json.load(open(lp, encoding="utf-8")).get("limit_up_leaders") or []):
            leaders.add(str(r.get("code") or "")[-6:])
    except Exception:
        pass

    # 指数日线序列（逐 asof 切片）
    idx = store.get("sh000001") or {}
    idx_sn = _clean(idx.get("snaps") or [])
    idx_dates = [s["date"] for s in idx_sn]

    buckets = collections.defaultdict(lambda: ([], []))
    picked = 0
    for code in codes:
        sn = _clean((store[code].get("snaps") or []))
        sn = sn[-a.bars:] if a.bars and len(sn) > a.bars else sn
        if len(sn) < 80:
            continue
        picked += 1
        c = [float(x["close"]) for x in sn]
        # 四档信号（复用 wbo_abcd_bt 口径，但这里只看锚点）
        from bt.wbo_abcd_bt import _abcd_signals
        sigs = _abcd_signals(sn, code, store)
        for name, sig in sigs.items():
            for i in sorted(set(sig)):
                if not (80 <= i < len(c) - 6):
                    continue
                date = sn[i]["date"]
                # 大盘状态（只用 <= date 的指数）
                k = None
                try:
                    k = idx_dates.index(date)
                except ValueError:
                    import bisect
                    k = bisect.bisect_right(idx_dates, date) - 1
                if k is None or k < 30:
                    continue
                st = state3(idx_sn[:k + 1]).get("label")
                mkt_gap = _gap(idx_sn, k)
                mkt_layer = "高开" if mkt_gap > 0.5 else ("低开" if mkt_gap < -0.5 else "平开")
                up, _ = four_index_state(store, date)
                up_n = up if up is not None else -1
                stk_gap = _gap(sn, i)
                bare = "".join(ch for ch in code if ch.isdigit())[-6:]
                is_leader = bare in leaders
                if stk_gap > 5.0 and is_leader:
                    s_layer = "龙头高开豁免"
                elif stk_gap > 5.0:
                    s_layer = "个股高开>5%"
                elif stk_gap > 2.0:
                    s_layer = "个股高开2~5%"
                else:
                    s_layer = "个股平低开"
                r5, hh = _fwd(c, i, 5)
                if r5 is None:
                    continue
                for key in ("档=%s" % name, "大盘=%s" % st, "大盘开盘=%s" % mkt_layer,
                            "指数UP=%d" % up_n, "个股=%s" % s_layer,
                            "档%s|大盘%s|个股%s" % (name, st, s_layer)):
                    buckets[key][0].append(r5)
                    buckets[key][1].append(hh)

    print("=== 大盘/开盘分段回测（%d 票，样本每5根锚点，−5%%止损）===" % picked)
    print("%-30s %7s | %-25s | %7s" % ("分层", "n", "fwd5(收盘)", "兑现≥3%"))
    out_rows = {}
    for key, (cs, hs) in sorted(buckets.items(), key=lambda x: -len(x[1][0])):
        if len(cs) < 20:
            continue
        s = _stat(cs)
        cash = round(100.0 * sum(1 for v in hs if v >= 3) / len(hs), 1)
        out_rows[key] = {"n": len(cs), "fwd5": s, "cash3": cash}
        print("%-30s %7d | n=%d %+6.2f%% 胜%4.1f%% PF%4.2f | %5.1f%%" % (
            key, len(cs), s["n"], s["mean"], s["win"], s["pf"], cash))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "codes": picked, "leaders": len(leaders), "rows": out_rows},
                  f, ensure_ascii=False, indent=1)
    print("\n产物 → %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
