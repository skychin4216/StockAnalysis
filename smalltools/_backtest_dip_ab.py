# -*- coding: utf-8 -*-
"""dip_buy 抄底管线 OLD vs NEW 期望值 A/B 回溯（2026-09-29）。

方法（无未来函数）：
  遍历 2020→今 每个交易日 asof：
    · 大盘门控 _dip_market_gate（仅看 sh000001/sh000688，廉价）→ 恐慌日才继续
    · 恐慌日：把 kline_store 截断到 ≤asof（避免次新股未来泄漏），跑 _dip_stock_signal
    · 对每个候选：以 asof 收盘买入，按 exit 规则（tp/sl/hold）模拟，记录收益
  因为两次运行都用「当前磁盘上的 usecase_pipeline.py」，所以：
    NEW = 当前代码（含 2026-09-29 单日暴跌/近期强势股急跌 增强）
    OLD = git checkout 02cdbef 后的旧代码（门控无 dayPanic、扫描无 sharpDay/peakWin）
  运行：
    python _backtest_dip_ab.py --tag new
    git checkout 02cdbef -- app/src/main/assets/usecases/usecase_pipeline.py
    python _backtest_dip_ab.py --tag old
    git checkout HEAD -- app/src/main/assets/usecases/usecase_pipeline.py
"""
import argparse
import bisect
import json
import os
import sys
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
_UC = os.path.join(os.path.dirname(_HERE), "app", "src", "main", "assets", "usecases")
sys.path.insert(0, _UC)
import _kline_store  # noqa: E402
import usecase_pipeline as up  # noqa: E402

XML_PATH = os.path.join(_UC, "dip_buy_pipeline.xml")
OUT_DIR = os.path.join(os.path.dirname(_HERE), "data")


def load_cfgs(path=None):
    root = ET.parse(path or XML_PATH).getroot()
    cfgs = {}
    for node in root.iter("Node"):
        nid = node.get("id")
        params = {p.get("name"): p.get("value") for p in node.iter("param")}
        cfgs[nid] = params
    return cfgs


def build_ctx(cache, asof):
    ctx = up.Ctx(cache=cache, asof=asof)
    return ctx


def sim_return(snaps, idx, hold, tp, sl):
    """asof 收盘买入，最多持 hold 日，先触 tp 或 sl 即离场，否则 hold 日收盘卖。"""
    if idx < 0 or idx + 1 >= len(snaps):
        return None
    entry = snaps[idx].get("close") or 0
    if entry <= 0:
        return None
    for k in range(1, hold + 1):
        j = idx + k
        if j >= len(snaps):
            break
        c = snaps[j].get("close") or 0
        if c <= 0:
            continue
        if c >= entry * (1 + tp):
            return c / entry - 1.0
        if c <= entry * (1 + sl):
            return c / entry - 1.0
    j = min(idx + hold, len(snaps) - 1)
    c = snaps[j].get("close") or 0
    return (c / entry - 1.0) if c > 0 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="new")
    ap.add_argument("--start", default="2020-01-01")
    # 2026-10-14：支持指定 pipeline（用于回测深跌档 dip_buy_deep_pipeline.xml）
    ap.add_argument("--xml", default=XML_PATH,
                    help="pipeline XML 路径，默认 dip_buy_pipeline.xml")
    args = ap.parse_args()

    xml_path = args.xml
    if not os.path.isabs(xml_path) and not os.path.isfile(xml_path):
        xml_path = os.path.join(_UC, xml_path)
    print("[A/B] pipeline =", xml_path)

    print("[A/B] 载入 kline_store …")
    store = _kline_store.load_store()
    idx_snaps = store["sh000001"]["snaps"]
    all_dates = [s["date"] for s in idx_snaps if s["date"] >= args.start]
    print("  交易日锚点 %d 个（%s ~ %s）" % (len(all_dates), all_dates[0], all_dates[-1]))

    cfgs = load_cfgs(xml_path)
    gate_node = type("N", (), {"id": "n_dip_gate", "config": cfgs["n_dip_gate"]})()
    sig_node = type("N", (), {"id": "n_dip_signal", "config": cfgs["n_dip_signal"]})()
    ex = cfgs.get("n_dip_exit", {})
    hold = int(float(ex.get("hold", 3)))
    tp = float(ex.get("tp", 4.0)) / 100.0
    sl = float(ex.get("sl", -2.5)) / 100.0
    min_snaps = int(float(cfgs["n_dip_signal"].get("minSnapshots", 120)))

    panic_days = 0
    sig_rows = []
    for di, asof in enumerate(all_dates):
        ctx = build_ctx(store, asof)
        gate = up._dip_market_gate(ctx, gate_node, {})
        if not gate.get("ok"):
            continue
        panic_days += 1
        # 截断到 ≤asof，避免次新股未来泄漏
        trunc = {}
        for code, ent in store.items():
            snaps = ent.get("snaps") or []
            cut = bisect.bisect_right([s["date"] for s in snaps], asof)
            if cut >= min_snaps:
                trunc[code] = {"name": ent.get("name"), "snaps": snaps[:cut],
                               "industry": ent.get("industry")}
        ctx.cache = trunc
        ctx.stage_outputs["n_dip_gate"] = gate
        sig = up._dip_stock_signal(ctx, sig_node, {})
        rows = sig.get("rows") or []
        if not rows:
            continue
        panic_tag = "single" if gate.get("panic_single") else "streak"
        for r in rows:
            code = r["code"]
            fs = store.get(code, {}).get("snaps") or []
            # 定位 asof 在全文中的下标
            ki = bisect.bisect_left([s["date"] for s in fs], r["date"])
            if ki >= len(fs) or fs[ki]["date"] != r["date"]:
                continue
            ret = sim_return(fs, ki, hold, tp, sl)
            if ret is None:
                continue
            sig_rows.append({"asof": asof, "panic": panic_tag, "code": code,
                             "name": r.get("name", code), "entry": r["close"],
                             "ret": round(ret * 100, 2), "today_drop": r.get("today_drop"),
                             "mom20": r.get("mom20"), "dd_peak": r.get("dd_peak")})
        if di % 200 == 0:
            print("  …%s 已处理（恐慌日 %d，信号 %d）" % (asof, panic_days, len(sig_rows)))

    # 汇总
    def agg(rows):
        if not rows:
            return None
        rets = [r["ret"] for r in rows]
        pos = [x for x in rets if x > 0]
        neg = [-x for x in rets if x < 0]
        pf = (sum(pos) / sum(neg)) if neg else float("inf")
        return {"n": len(rets), "win": round(len(pos) / len(rets) * 100, 1),
                "mean": round(sum(rets) / len(rets), 2),
                "pf": round(pf, 2) if neg else None}

    summary = {"tag": args.tag, "panic_days": panic_days, "signals": len(sig_rows),
               "hold": hold, "tp": tp, "sl": sl,
               "overall": agg(sig_rows),
               "by_panic": {"single": agg([r for r in sig_rows if r["panic"] == "single"]),
                            "streak": agg([r for r in sig_rows if r["panic"] == "streak"])}}
    out_path = os.path.join(OUT_DIR, "_dip_ab_%s.json" % args.tag)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    # 文本报告
    print("\n══ A/B [%s] 抄底管线期望值 ══" % args.tag)
    print("  恐慌日=%d  信号笔数=%d  (hold=%d tp=+%.0f%% sl=%.1f%%)"
          % (panic_days, len(sig_rows), hold, tp * 100, sl * 100))
    o = summary["overall"]
    print("  整体：笔%d 胜率%5.1f%% 均值%+6.2f%% 盈亏比%s"
          % (o["n"], o["win"], o["mean"], o["pf"]))
    for k in ("single", "streak"):
        b = summary["by_panic"][k]
        if b:
            print("  · %-6s：笔%d 胜率%5.1f%% 均值%+6.2f%% 盈亏比%s"
                  % (k, b["n"], b["win"], b["mean"], b["pf"]))
    print("  落盘：%s" % out_path)


if __name__ == "__main__":
    main()
