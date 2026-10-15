# -*- coding: utf-8 -*-
"""做T定性引擎（_t_trade_usecase）历史回测（2026-10-07 新增）。

测的是**本次改过的部分**：机构意图四态（对齐 APK）+ K线形态（改用 _near_pattern_tail
同口径）+ 八项合成（基准 50）。商品链 / 港股两个因子**没有历史时序**，不参与本次回测
（已建 smalltools/_factor_snap_log.py 逐日落库攒样本）。

执行口径：**限价单**（与 _t_decision.py --validate 完全一致，挂单未触发即不成交、不送收益）
  正T：低吸挂 open*(1-entry)，当日最低触及才买入；
       再挂 买入价*(1+tgt) 高抛，触及则获利了结，否则收盘平掉
  反T：高抛挂 open*(1+entry)，当日最高触及才卖出；
       再挂 卖出价*(1-tgt) 低接，触及则获利了结，否则收盘买回
  cost 为成本（卖出印花税 + 双边佣金），单位：个百分点

⚠️ 早期版本曾用「(high-open)/open」当正T空间，那是**理论上限**、恒为正，
   会得出 90%+ 的虚高胜率，不能当正确率看 —— 已废弃。

用法：
  python _t_trade_backtest.py --sample 30 --start 2024-01-01
  python _t_trade_backtest.py --sample 30 --start 2024-01-01 --by-pattern
"""
import os
import sys
import argparse
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)  # 让 `import smalltools._signal_lib` 等绝对导入可解析
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

import _t_trade_usecase as ttu  # noqa: E402


def _load():
    try:
        from _kline_store import load_store
        return load_store()
    except Exception:
        import json
        return json.load(open(os.path.join(ROOT, "data", "kline_store.json"),
                             encoding="utf-8"))


def _stats(rets):
    if not rets:
        return {"n": 0, "win": 0.0, "mean": 0.0, "pf": 0.0}
    n = float(len(rets))
    wins = [x for x in rets if x > 0]
    loss = [x for x in rets if x <= 0]
    mw = sum(wins) / len(wins) if wins else 0.0
    ml = sum(loss) / len(loss) if loss else 0.0
    return {"n": int(n),
            "win": round(len(wins) / n * 100.0, 1),
            "mean": round(sum(rets) / n, 4),
            "pf": round(mw / abs(ml), 2) if ml else 0.0}


def _leg(o, h, l, c, entry, tgt, cost, is_buy):
    """限价单一条腿。未成交返回 None（不计入样本）。"""
    if not o or not c or o <= 0:
        return None
    if is_buy:
        px = o * (1.0 - entry)
        if l > px:
            return None
        tp = px * (1.0 + tgt)
        if h >= tp:
            return tgt * 100.0 - cost
        return (c - px) / px * 100.0 - cost
    px = o * (1.0 + entry)
    if h < px:
        return None
    tp = px * (1.0 - tgt)
    if l <= tp:
        return tgt * 100.0 - cost
    return (px - c) / px * 100.0 - cost


def run(start="2024-01-01", end=None, sample=30, cost=0.15,
        entry=0.01, tgt=0.015, by_pattern=False):
    end = end or datetime.date.today().strftime("%Y-%m-%d")
    store = _load()
    keys = sorted(store.keys())[::max(1, sample)]
    acc = {"正T": [], "反T": []}
    pat = {}
    base = {"正T": [], "反T": []}
    n_sig = 0
    for k in keys:
        snaps = (store.get(k) or {}).get("snaps") or []
        if len(snaps) < 130:
            continue
        for i in range(120, len(snaps) - 1):
            d = str(snaps[i].get("date") or "")[:10]
            if d < start or d > end:
                continue
            nx = snaps[i + 1]
            o, h, l, c = nx.get("open"), nx.get("high"), nx.get("low"), nx.get("close")
            if not o or not c:
                continue
            rb = _leg(o, h, l, c, entry, tgt, cost, True)
            rs = _leg(o, h, l, c, entry, tgt, cost, False)
            if rb is not None:
                base["正T"].append(rb)
            if rs is not None:
                base["反T"].append(rs)
            win = snaps[max(0, i - 119):i + 1]
            basics = ttu._tt_basics(win, 20)
            if not basics:
                continue
            intent = ttu._tt_inst_intent(win, basics)[0]
            if intent in (ttu.ACC, ttu.SHK):
                sig, r = "正T", rb
            elif intent in (ttu.DIS, ttu.PUL):
                sig, r = "反T", rs
            else:
                continue
            n_sig += 1
            if r is None:
                continue
            acc[sig].append(r)
            if by_pattern:
                try:
                    ps = ttu._tt_detect_patterns(win, 12)
                    pn = ps[0]["patternName"] if ps else "无形态"
                except Exception:
                    pn = "无形态"
                pat.setdefault((sig, pn), []).append(r)
    return acc, pat, base, n_sig


def _ln(*parts):
    print(" ".join(str(p) for p in parts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2024-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--sample", type=int, default=30)
    ap.add_argument("--cost", type=float, default=0.15)
    ap.add_argument("--entry", type=float, default=0.01)
    ap.add_argument("--tgt", type=float, default=0.015)
    ap.add_argument("--by-pattern", action="store_true")
    a = ap.parse_args()
    acc, pat, base, n_sig = run(a.start, a.end, a.sample, a.cost,
                                a.entry, a.tgt, a.by_pattern)
    _ln("做T定性引擎回测（限价单口径）", a.start, "~", a.end or "今")
    _ln("样本步长", a.sample, " 低吸/高抛偏移", a.entry, " 目标", a.tgt,
        " 成本", str(a.cost) + "个百分点")
    print("")
    _ln("{:<6}".format("建议"), "{:>10}".format("成交数"), "{:>8}".format("胜率"),
        "{:>12}".format("单笔均值"), "{:>8}".format("盈亏比"))
    for sig in ("正T", "反T"):
        st = _stats(acc.get(sig) or [])
        _ln("{:<6}".format(sig), "{:>10}".format(st["n"]),
            "{:>8}".format(str(st["win"])), "{:>12}".format(str(st["mean"])),
            "{:>8}".format(str(st["pf"])))
    print("")
    print("基线对照（不挑信号、每天都做，同样限价单口径）")
    for nm in ("正T", "反T"):
        st = _stats(base.get(nm) or [])
        _ln("  无脑" + "{:<6}".format(nm), "成交" + str(st["n"]),
            "胜率" + str(st["win"]), "单笔" + str(st["mean"]),
            "盈亏比" + str(st["pf"]))
    _ln("")
    _ln("发出信号总数（含未成交）", n_sig)
    if a.by_pattern:
        print("")
        print("按 K线形态分层（样本前 15）")
        for kk, arr in sorted(pat.items(), key=lambda kv: -len(kv[1]))[:15]:
            sig, pn = kk
            st = _stats(arr)
            _ln("  " + "{:<4}".format(sig), "{:<14}".format(pn),
                "成交" + "{:<8}".format(str(st["n"])),
                "胜率" + str(st["win"]), "单笔" + str(st["mean"]),
                "盈亏比" + str(st["pf"]))


if __name__ == "__main__":
    main()
