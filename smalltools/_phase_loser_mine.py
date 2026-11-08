# -*- coding: utf-8 -*-
"""四相链「选错/亏钱票」专属特点挖掘（2026-11-02）。

目标：把四相链实际选中的票，按前向 N 日收盘收益分「赢 / 亏」两桶，
     对每个特征分桶看胜率差，找出**亏钱票的专属特点**，供 D 相否决 / C2 硬剔除。

口径与 _phase_chain_bt 完全一致（cache 切成 date<=asof，无未来函数）。
输出：
  data/_phase_loser_{period}.jsonl  逐票一行 {asof, code, score, fwdN, ...features}
  控制台                          赢/亏 特征分桶对照表

用法：
  python smalltools/_phase_loser_mine.py --period short --start 2021-01-01 --k 5 --fwd 20
  python smalltools/_phase_loser_mine.py --period mid  --start 2018-01-01 --k 5 --fwd 20
  python smalltools/_phase_loser_mine.py --period long --start 2018-01-01 --k 3 --fwd 60
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

os.environ["AGENT_ORDER_SCORE"] = "off"
os.environ["SCORE_LAYER"] = "off"
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

from _full_cycle_backtest import load_cache, market_state  # noqa: E402
from usecase_pipeline import UseCaseRunner  # noqa: E402
from _phase_chain_bt import build_asof_cache, cache_key, fwd_ret, run_chain, month_windows  # noqa: E402
from _phase_core import _pos60, _chg, _amp20, _volr, _closes, _industry_ext  # noqa: E402
from _phase_factors import exp_factors  # noqa: E402

_STAKE = {"BULLISH": "bullish", "OSCILLATION": "oscillation",
          "BEARISH": "bearish", "CRASH": "bearish", "CRSH": "bearish"}
_IDX = ("sh000001", "sz399001", "sz399006")


def features(cache, code, asof):
    """单票特征（asof 当刻，无未来函数）。数据不足返回 None。"""
    snaps = (cache.get(code) or {}).get("snaps") or []
    snaps = [s for s in snaps if s["date"] <= asof]
    if len(snaps) < 60:
        return None
    cl = _closes(snaps)
    c = cl[-1]
    if c <= 0:
        return None
    try:
        exp = exp_factors(snaps, code=code)
        parts = exp.get("parts") or {}
        tags = exp.get("tags") or []
    except Exception:  # noqa: BLE001
        exp, parts, tags = {"delta": 0.0}, {}, []
    return {
        "pos60": round(_pos60(cl), 1),
        "chg5": round(_chg(cl, 5), 1),
        "chg20": round(_chg(cl, 20), 1),
        "chg60": round(_chg(cl, 60), 1),
        "amp20": round(_amp20(snaps), 2),
        "volr": round(_volr(snaps), 2),
        "exp": round(exp.get("delta", 0.0), 2),
        "mf": round(parts.get("mf", 0.0), 2),
        "ctl": round(parts.get("ctl", 0.0), 2),
        "trd": round(parts.get("trd", 0.0), 2),
        "bnc": round(parts.get("bnc", 0.0), 2),
        "vp": round(parts.get("vp", 0.0), 2),
        "sec": _industry_ext().get(str(code)[-6:], ""),
        "inst": int(any("机构" in t for t in tags)),
    }


def bucket_pos(v):
    if v is None:
        return "?"
    if v <= 20:
        return "pos<=20"
    if v <= 40:
        return "pos20-40"
    if v <= 60:
        return "pos40-60"
    if v <= 80:
        return "pos60-80"
    return "pos>80"


def bucket_signed(v, name, edges=(-8, -3, 0, 3, 8)):
    if v is None:
        return "?"
    return "%s:%s" % (name, " ".join(str(e) for e in edges))


def _bucket(v):
    if v is None:
        return "?"
    if v < 0:
        return "<0"
    if v == 0:
        return "=0"
    return ">0"


def bucket_chg20(v):
    if v is None:
        return "?"
    if v <= -10:
        return "chg20<=-10"
    if v < 0:
        return "chg20 -10~0"
    if v < 10:
        return "chg20 0~10"
    return "chg20>=10"


def bucket_volr(v):
    if v is None:
        return "?"
    if v < 0.5:
        return "volr<0.5"
    if v < 0.8:
        return "volr0.5-0.8"
    if v < 1.3:
        return "volr0.8-1.3"
    return "volr>=1.3"


def main():
    ap = argparse.ArgumentParser(description="四相选错票专属特点挖掘")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--fwd", default="20")
    ap.add_argument("--board", default="main", choices=["main", "all"])
    args = ap.parse_args()

    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]
    t0 = time.time()
    cache = load_cache()
    all_dates = sorted({s["date"] for e in cache.values() for s in (e.get("snaps") or [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    wins = month_windows(args.start)
    anchors = []
    for ws, we in wins[:: args.step]:
        cands = [d for d in all_dates if ws <= d < we]
        if cands:
            anchors.append(max(cands))
    os.environ["PHASE_BOARD_ONLY"] = "main" if args.board == "main" else "all"
    print("周期=%s 锚点=%d 起始=%s k=%d 板块=%s" % (args.period, len(anchors), args.start, args.k, args.board))

    idx_snaps = {s: (cache.get(s) or {}).get("snaps") or [] for s in _IDX}
    rows = []
    for ai, asof in enumerate(anchors):
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state = str(st if not isinstance(st, dict) else st.get("state") or "OSCILLATION").upper()
        stake = _STAKE.get(state, "oscillation")
        ac = build_asof_cache(cache, asof)
        uid = "phase_%s_%s" % (args.period, stake)
        picks = run_chain(uid, ac, asof, args.period, board=args.board) or []
        for code, sc in picks[: args.k]:
            fe = features(cache, code, asof)
            if fe is None:
                continue
            rec = {"asof": asof, "code": code, "score": round(sc, 2)}
            rec.update(fe)
            for n in fwds:
                r = fwd_ret(cache, code, asof, n)
                if r is not None:
                    rec["fwd%d" % n] = round(r, 2)
            rows.append(rec)
        if (ai + 1) % 20 == 0:
            print("  ... %d/%d 锚点, 已 %d 票 (%.0fs)" % (ai + 1, len(anchors), len(rows), time.time() - t0))

    if not rows:
        print("无样本（周期链空仓或数据不足）")
        return

    dst = os.path.join(ROOT, "data", "_phase_loser_%s.jsonl" % args.period)
    with open(dst, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("落盘 %s（%d 票）\n" % (dst, len(rows)))

    # ── 赢/亏 分桶对照 ──
    n0 = fwds[0]
    fkey = "fwd%d" % n0
    valid = [r for r in rows if fkey in r]
    wins_r = [r for r in valid if r[fkey] > 0]
    loss_r = [r for r in valid if r[fkey] <= 0]
    print("=== 四相选错票挖掘  period=%s  fwd%d  样本=%d（赢%d 亏%d）==="
          % (args.period, n0, len(valid), len(wins_r), len(loss_r)))
    print("整体: 均值 %.2f%%  胜率 %.1f%%" % (
        sum(r[fkey] for r in valid) / len(valid),
        len(wins_r) * 100.0 / len(valid)))

    def show(name, fn):
        buckets = defaultdict(list)
        for r in valid:
            buckets[fn(r)].append(r[fkey])
        print("\n[%s]  （桶: n / 均值%% / 胜率%%）" % name)
        for k in sorted(buckets):
            vs = buckets[k]
            w = sum(1 for v in vs if v > 0)
            print("  %-20s n=%-4d 均值%+7.2f%%  胜率%5.1f%%" % (k, len(vs), sum(vs) / len(vs), w * 100.0 / len(vs)))

    show("60日位置 pos60", lambda r: bucket_pos(r["pos60"]))
    show("20日动量 chg20", lambda r: bucket_chg20(r["chg20"]))
    show("量比 volr", lambda r: bucket_volr(r["volr"]))
    show("右侧动量因子 trd", lambda r: _bucket(r["trd"]))
    show("超跌反弹因子 bnc", lambda r: _bucket(r["bnc"]))
    show("量价因子 vp", lambda r: _bucket(r["vp"]))
    show("主力阶段因子 mf", lambda r: _bucket(r["mf"]))
    show("控盘因子 ctl", lambda r: _bucket(r["ctl"]))
    show("机构票标记 inst", lambda r: "机构票" if r["inst"] else "非机构")


if __name__ == "__main__":
    main()
