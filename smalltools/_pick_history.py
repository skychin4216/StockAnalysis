# -*- coding: utf-8 -*-
"""好/差票历史台账（用户 2026-09-24 ③）
把历史上选到的「好票 / 差票」连同 入选日 + 股票 + 大盘参数 + usecase + 卖出参数 + T+5 实际收益
沉淀到 data/pick_history/ledger.jsonl，供复盘与未来选股思路积累。

用法：
  python _pick_history.py auto [--since 2026-01-01] [--good 2.0] [--bad -2.0]
       # 遍历 selected_*.json，按 T+5 收益打 good/bad 标签，去重写入台账
  python _pick_history.py record --date 2026-09-23 --code 002568 --name 百润股份 \
       --period 短线 --verdict good --usecase short_pipeline --params "tp=3 sl=-3 hold=5" \
       --note "大盘下跌逆势涨"
  python _pick_history.py review [--period 短线] [--verdict good] [--top 20]
"""
import bisect
import json
import os
import sys
import argparse
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _full_cycle_backtest import load_cache  # noqa: E402

RECORD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_records")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # StockAnalysis/
LEDGER_DIR = os.path.join(ROOT, "data", "selection_records", "engine_live")
LEDGER = os.path.join(LEDGER_DIR, "pick_history_ledger.jsonl")
HORIZON = 5


def ensure_dir():
    os.makedirs(LEDGER_DIR, exist_ok=True)


def sh_snapshot(cache, asof):
    for key in ("sh000001", "000001"):
        snaps = cache.get(key, {}).get("snaps") or []
        if snaps:
            dates = [s["date"] for s in snaps]
            i = bisect.bisect_right(dates, asof) - 1
            if i >= 0:
                s = snaps[i]
                return {"date": s["date"], "close": s.get("close"), "chg": s.get("changePct")}
    return None


def compute_fwd5(cache, code, asof):
    """返回 (fwd5 收盘收益, 5日内是否触及保本)。保本规则见 _pick_eval（2026-10-12）。"""
    from _pick_eval import reached_breakeven, PICK_FEE_RATE
    snaps = cache.get(code, {}).get("snaps") or []
    if len(snaps) < HORIZON + 1:
        return None, None
    dates = [s["date"] for s in snaps]
    i = bisect.bisect_right(dates, asof) - 1
    if i < 0 or i + HORIZON >= len(snaps):
        return None, None
    entry = snaps[i]["close"]
    if not entry:
        return None, None
    nx = snaps[i + 1: i + HORIZON + 1]
    fwd = nx[-1]["close"] / entry - 1.0
    reached = reached_breakeven(snaps, i, entry=entry, n=HORIZON, fee=PICK_FEE_RATE)
    return fwd, reached


def is_full_date(d):
    """账本 date 是否为完整交易日 `YYYY-MM-DD`。

    ⚠ 本账本绝大多数记录来自 `selected_YYYY-MM.json`（_walk_forward.py 的
    月度窗口标签），date 是 `YYYY-MM` **不是交易日**。任何按日K对齐/逐日连板
    判定的脚本必须先过这道校验，否则 "2008-08" 会在 ISO 日序列里落到 7 月
    最后一根 K 线 → 特征全错位，或整批被过滤成「零命中」假象（§37.7）。
    """
    import re
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d or "")))


def resolve_month_anchor(d):
    """月度锚点 `YYYY-MM` → 该月最后一天（bisect 会落到该月最后交易日）。

    给月度特征统计用：它们本来就想要「月末」，不能简单跳过，也不能让
    `YYYY-MM` 直接进 bisect（会落到上月）。完整日期原样返回。
    """
    import datetime
    import re
    s = str(d or "")
    if is_full_date(s) or not re.fullmatch(r"\d{4}-\d{2}", s):
        return s
    y, m = int(s[:4]), int(s[5:7])
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return (datetime.date(ny, nm, 1) - datetime.timedelta(days=1)).isoformat()


def load_ledger(daily_only=False, resolve_month=False):
    """账本加载器（2026-11-05 修接线陷阱）。

    daily_only=True    只保留完整日期记录 —— 连板覆盖率 / 日级回测必须用这个。
    resolve_month=True 把 `YYYY-MM` 改写成该月最后一天并保留 `_raw_date`
                       —— 月度特征统计用，避免 bisect 落到上月。
    两个都不传 = 原样返回（向后兼容 cmd_review / 去重键）。
    """
    if not os.path.exists(LEDGER):
        return []
    out = []
    for line in open(LEDGER, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        d = str(r.get("date") or "")
        if daily_only and not is_full_date(d):
            continue
        if resolve_month and not is_full_date(d):
            r["_raw_date"] = d
            r["date"] = resolve_month_anchor(d)
        out.append(r)
    return out


def seen_keys(ledger):
    return {(r["date"], r["code"], r["period"]) for r in ledger}


def cmd_auto(args):
    ensure_dir()
    cache = load_cache()
    ledger = load_ledger()
    seen = seen_keys(ledger)
    good_t = args.good / 100.0
    bad_t = args.bad / 100.0
    added = 0
    for f in sorted(os.listdir(RECORD_DIR)):
        if not (f.startswith("selected_") and f.endswith(".json")):
            continue
        date = f[len("selected_"):-len(".json")]
        if args.since and date < args.since:
            continue
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        pu = rec.get("params_used") or {}
        mkt = rec.get("market_state") or rec.get("n_market_direction") or {}
        mkt_dir = mkt.get("direction") if isinstance(mkt, dict) else None
        for period, sigs in (rec.get("signals") or {}).items():
            for sig in sigs:
                code, name, asof = sig[0], sig[1], sig[2]
                key = (date, code, period)
                if key in seen:
                    continue
                fwd, reached = compute_fwd5(cache, code, asof)
                if fwd is None:
                    continue
                # 新规则（2026-10-12）：入选后 5 交易日内最高价未触及买入价×(1+0.1%费) → 选股失败
                verdict = "good" if reached else ("unknown" if reached is None else "bad")
                sh = sh_snapshot(cache, asof)
                entry = {
                    "date": date, "code": code, "name": name, "period": period,
                    "usecase": pu.get("usecase", ""),
                    "params": json.dumps(pu.get("sell", pu), ensure_ascii=False),
                    "market": {"direction": mkt_dir,
                               "sh_close": sh["close"] if sh else None,
                               "sh_chg": sh["chg"] if sh else None},
                    "fwd5": round(fwd * 100, 2),
                    "reached": reached,
                    "verdict": verdict, "src": "auto", "note": "",
                }
                with open(LEDGER, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                seen.add(key)
                added += 1
    print("auto 补录 %d 条 → %s" % (added, LEDGER))
    cmd_review(None)


def cmd_record(args):
    ensure_dir()
    entry = {"date": args.date, "code": args.code, "name": args.name,
             "period": args.period, "usecase": args.usecase, "params": args.params,
             "market": {}, "fwd5": args.fwd5, "verdict": args.verdict,
             "src": "manual", "note": args.note}
    with open(LEDGER, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print("已记录:", entry["date"], entry["code"], entry["name"], entry["verdict"])


def cmd_review(args):
    ledger = load_ledger()
    if not ledger:
        print("台账为空（先跑 auto 或 record）")
        return
    sub = ledger
    if args and args.period:
        sub = [r for r in sub if r["period"] == args.period]
    if args and args.verdict:
        sub = [r for r in sub if r["verdict"] == args.verdict]
    good = [r for r in sub if r["verdict"] == "good"]
    bad = [r for r in sub if r["verdict"] == "bad"]
    unk = [r for r in sub if r["verdict"] == "unknown"]
    fg = [r["fwd5"] for r in good if r.get("fwd5") is not None]
    fb = [r["fwd5"] for r in bad if r.get("fwd5") is not None]
    print("总 %d | 好 %d(均fwd5 %.2f%%) | 差 %d(均fwd5 %.2f%%) | 未知 %d"
          % (len(sub), len(good), np.mean(fg) if fg else 0,
             len(bad), np.mean(fb) if fb else 0, len(unk)))
    fail = [r for r in sub if r.get("reached") is False]
    print("5日未保本(选股失败) %d 只 (%.1f%%)" % (len(fail), (len(fail) / len(sub) * 100) if sub else 0))
    print("按周期:", dict(Counter(r["period"] for r in sub)))
    if args and args.top:
        rows = sorted(sub, key=lambda r: (r["verdict"] != "good", -(r.get("fwd5") or 0)))
        for r in rows[:args.top]:
            print("  %s %s %s %s fwd5=%s%% %s"
                  % (r["date"], r["code"], r["name"], r["period"],
                     r.get("fwd5"), r.get("note", "")))


def main():
    ap = argparse.ArgumentParser(description="好/差票历史台账")
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("auto")
    a.add_argument("--since", default="")
    a.add_argument("--good", type=float, default=2.0)
    a.add_argument("--bad", type=float, default=-2.0)
    r = sub.add_parser("record")
    r.add_argument("--date", required=True)
    r.add_argument("--code", required=True)
    r.add_argument("--name", default="")
    r.add_argument("--period", default="")
    r.add_argument("--verdict", default="good")
    r.add_argument("--usecase", default="")
    r.add_argument("--params", default="")
    r.add_argument("--fwd5", type=float, default=None)
    r.add_argument("--note", default="")
    v = sub.add_parser("review")
    v.add_argument("--period", default="")
    v.add_argument("--verdict", default="")
    v.add_argument("--top", type=int, default=0)
    args = ap.parse_args()
    if args.cmd == "auto":
        cmd_auto(args)
    elif args.cmd == "record":
        cmd_record(args)
    elif args.cmd == "review":
        cmd_review(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
