# -*- coding: utf-8 -*-
"""可转债 T+0 信号（WBO_CB）效果统计（2026-12-19）。

数据源：
  · `data/qmt_bridge/cb_signals.json`  —— WBO_CB 每轮低吸信号（买入，含观察态 live=false）
  · `data/qmt_bridge/cb_export.json`   —— 合约中文名 + 昨收 PreClose（建仓价代理）
  · `data/qmt_bridge/minute_export.json` —— 分钟 K（有则算当日 T+0 路径，无则只记信号）

口径（T+0 当日回转，参数与 WBO_CB.py 一致：TAKE_PROFIT=+2% / STOP_LOSS=-3%）：
  · 建仓价 = 信号 price（tick 现价）；无信号价时回落 cb_export 的 PreClose
  · 当日路径：从信号时刻之后到收盘的分钟 K，逐个比较：
      先到 +2% → 止盈成功(T+0_win)；先到 -3% → 止损(T+0_loss)；都没到 → 平(看收盘)
  · T+0 成功率 = 止盈数 / (止盈数+止损数)；盈亏比 = 平均有利幅度 / |平均不利幅度|
  · D+1/D+5：若有 CB 日线分片(data/kline_shards/<code>.pkl)则算收盘涨跌胜率/均值/盈亏比，
    否则标 `pending`（当前 CB 无日线分片，等 QMT 日线同步后自动生效）。

用法：
  python smalltools/qmt/cb_signal_eval.py            # 写 data/stats/cb_signal_eval.json
  python smalltools/qmt/cb_signal_eval.py --json     # 只打印 JSON
"""
import argparse
import glob
import json
import os
import pickle
import sys
import time
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)


def _find_root():
    cands = [os.environ.get("STOCKANALYSIS_ROOT", ""),
             os.path.abspath(os.path.join(HERE, "..", ".."))]
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands += [os.path.abspath(os.path.join(exe_dir, "..", "..")),
                  os.path.abspath(os.path.join(exe_dir, ".."))]
    except Exception:
        pass
    cands += [os.getcwd(), r"E:\Android\StockAnalysis", r"D:\StockAnalysis"]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "data", "qmt_bridge")):
            return c
    return os.path.abspath(os.path.join(HERE, "..", ".."))


ROOT = _find_root()
BR = os.path.join(ROOT, "data", "qmt_bridge")
OUT = os.path.join(ROOT, "data", "stats", "cb_signal_eval.json")
TAKE_PROFIT = 2.0
STOP_LOSS = -3.0
NEUTRAL = 0.3   # |收益|<0.3% 记平


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _norm(code):
    c = str(code or "").strip().upper()
    if "." in c:
        return c
    if len(c) == 6:
        return c + (".SH" if c[0] in "569" else ".SZ")
    return c


def _minute_bars():
    d = _load(os.path.join(BR, "minute_export.json"), {})
    return d.get("bars") or {}


def _cb_names():
    d = _load(os.path.join(BR, "cb_export.json"), {})
    out = {}
    for code, v in (d.get("codes") or {}).items():
        det = v.get("get_instrument_detail") or {}
        out[_norm(code)] = {"name": det.get("InstrumentName") or code,
                            "prev_close": float(v.get("get_last_close") or det.get("PreClose") or 0)}
    return out


def _t0_path(bars, entry_price, signal_minute):
    """从信号时刻之后找先到 +2% 还是 -3%。bars=[{t,h,l,c}...], t=YYYYMMDDHHMMSS。"""
    if not bars or entry_price <= 0:
        return None
    seq = []
    for b in bars:
        t = str(b.get("t") or "")
        hhmm = t[8:12] if len(t) >= 12 else ""
        if signal_minute and hhmm and hhmm < signal_minute:
            continue
        seq.append(b)
    if not seq:
        return None
    for b in seq:
        hi = float(b.get("h") or 0)
        lo = float(b.get("l") or 0)
        if hi > 0 and (hi / entry_price - 1) * 100 >= TAKE_PROFIT:
            return {"result": "win", "fav": round(TAKE_PROFIT, 2), "adv": 0.0}
        if lo > 0 and (lo / entry_price - 1) * 100 <= STOP_LOSS:
            return {"result": "loss", "fav": 0.0, "adv": round(abs(STOP_LOSS), 2)}
    last = float(seq[-1].get("c") or 0)
    r = (last / entry_price - 1) * 100 if last > 0 else 0.0
    return {"result": "win" if r >= NEUTRAL else ("loss" if r <= -NEUTRAL else "flat"),
            "fav": round(max(0.0, r), 2), "adv": round(max(0.0, -r), 2)}


def _agg(rows):
    """统计胜率/均值/盈亏比。rows=[{fav,adv,result}...]。"""
    if not rows:
        return {"n": 0, "win": None, "mean": None, "pl": None}
    wins = [r for r in rows if r.get("result") == "win"]
    losses = [r for r in rows if r.get("result") == "loss"]
    favs = [r["fav"] for r in rows if r.get("fav") is not None]
    advs = [r["adv"] for r in rows if r.get("adv") is not None]
    denom = len(wins) + len(losses)
    return {
        "n": len(rows),
        "win": round(len(wins) / denom * 100, 1) if denom else None,
        "mean": round(mean(favs) - mean(advs), 2) if favs and advs else None,
        "pl": round(mean(favs) / mean(advs), 2) if advs and mean(advs) > 0 else None,
    }


def evaluate():
    sig_doc = _load(os.path.join(BR, "cb_signals.json"), {})
    names = _cb_names()
    minutes = _minute_bars()
    signals = sig_doc.get("signals") or []
    detail = []
    for s in signals:
        code = _norm(s.get("qmt_code") or s.get("code"))
        entry = float(s.get("price") or 0)
        meta = names.get(code, {})
        if entry <= 0:
            entry = meta.get("prev_close", 0)
        asof = str(s.get("asof") or "")
        # 信号时刻：从 id 尾部时间戳取，回落空（当日全段）
        sig_min = ""
        ts = str(s.get("id") or "").rsplit("|", 1)[-1]
        if ts.isdigit() and len(ts) >= 10:
            sig_min = time.strftime("%H%M", time.localtime(int(ts)))
        bars = minutes.get(code) or []
        path = _t0_path(bars, entry, sig_min)
        # D+1/D+5 日线（CB 暂无分片，标 pending）
        dly = _daily_forward(code, asof, entry)
        detail.append({
            "id": s.get("id"), "code": code, "name": meta.get("name") or s.get("name") or code,
            "asof": asof, "side": s.get("side"), "entry": round(entry, 3),
            "qty": s.get("qty"), "live": sig_doc.get("live", False),
            "t0": path, "d_forward": dly,
        })

    t0s = [d["t0"] for d in detail if d["t0"]]
    by_code = {}
    for d in detail:
        by_code.setdefault(d["code"], []).append(d["t0"] or {"result": "flat", "fav": 0, "adv": 0})
    code_rows = {}
    for code, rs in sorted(by_code.items()):
        name = next((d["name"] for d in detail if d["code"] == code), code)
        code_rows[code] = {"name": name, "n": len(rs), "t0": _agg(rs)}

    res = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "asof": sig_doc.get("asof"), "live": sig_doc.get("live", False),
        "caliber": ("T+0 当日回转：止盈+2%/止损-3%（WBO_CB.py 同参数）；建仓价=信号tick价；"
                    "分钟K从信号时刻后算先到止盈还是止损；无分钟K记待定。"
                    "有效胜率=止盈/(止盈+止损)；盈亏比=平均有利/平均不利。"),
        "sample_n": len(signals), "minute_codes": len([c for c in minutes if _norm(c) in names]),
        "t0_summary": _agg(t0s),
        "by_code": code_rows,
        "daily_status": ("pending: CB 无日线分片，D+1/D+5 待 QMT 日线同步后自动生效"
                         if not any(d["d_forward"] for d in detail) else "available"),
        "detail": detail,
    }
    return res


def _daily_forward(code, day, entry):
    """若 CB 有日线分片则算 D+1/D+5 收盘涨跌；否则 None。"""
    bare = code.split(".")[0]
    p = os.path.join(ROOT, "data", "kline_shards", code + ".pkl")
    if not os.path.exists(p):
        p = os.path.join(ROOT, "data", "kline_shards", bare + ".pkl")
    if not os.path.exists(p) or entry <= 0:
        return None
    try:
        d = pickle.load(open(p, "rb"))
        snaps = d.get("snaps") or []
        idx = next((i for i, s in enumerate(snaps) if str(s.get("date") or "") >= day), None)
        if idx is None:
            return None
        out = {}
        for h in (1, 5):
            if idx + h < len(snaps):
                c = float(snaps[idx + h].get("close") or 0)
                out["D+%d" % h] = round((c / entry - 1) * 100, 2) if c > 0 else None
        return out or None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = evaluate()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        t0 = res["t0_summary"]
        print("可转债T+0信号 %d 条 | 止盈+%.0f%%/止损%.0f%% | 分钟K覆盖 %d 只 | %s" %
              (res["sample_n"], TAKE_PROFIT, STOP_LOSS, res["minute_codes"], res["daily_status"]))
        print("T+0 汇总: n=%s 成功率=%s%% 均值=%s%% 盈亏比=%s" %
              (t0["n"], t0["win"], t0["mean"], t0["pl"]))
        for code, row in res["by_code"].items():
            x = row["t0"]
            print("  %-12s %-10s n=%-3s 成功率=%-6s 盈亏比=%s" %
                  (code, row["name"], x["n"], x["win"], x["pl"]))
        print("report ->", OUT)


if __name__ == "__main__":
    main()
