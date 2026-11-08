#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股质量闸门：真实推送 36 列归档表提特征 → 分桶 → 样本外验证（2026-11-07）。

用户口径「需要提高选股合格率」。不拍脑袋改打分，而是从**已经发出去的票**里
找哪些可观测特征在当时就能区分好坏，并用时间切分做样本外验证。

数据：`smalltools/data/round_tables/*.csv`（36 列归档表，保留为数据源，
展示层统一 19 列不影响它）；前向收益口径与 `_pick_alpha_diag.py` 一致，
主指标用 **横截面 alpha**（个股 D+5 − 同日全池等权 D+5），因为绝对收益在
急跌 regime 里几乎全是市场 β，无法衡量选股能力。

切分：train = 2026-09-01~09-30，valid = 2026-10-01 起（严格时间外）。
输出：
  data/_stats/pick_quality_gate.json   分桶 + 规则增益（机器可读）
  data/_pick_quality_gate.json         候选闸门配置，applied_to_production=false
"""
import argparse
import csv
import datetime as dt
import glob
import json
import os
import re
import sys
from collections import defaultdict
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _pick_alpha_diag as AD  # noqa: E402

ROUND_DIR = os.path.join(HERE, "data", "round_tables")
OUT = os.path.join(ROOT, "data", "_stats", "pick_quality_gate.json")
GATE_OUT = os.path.join(ROOT, "data", "_pick_quality_gate.json")
SELECT_KW = ("当日选股", "抄底", "精选")
EXCLUDE_KW = ("实仓镜像", "持仓", "账户", "做T", "监控", "风险")
RE_DATE8 = re.compile(r"(\d{8})")
RE_CODE6 = re.compile(r"^\d{6}$")
RE_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def num(s):
    m = RE_NUM.search(str(s or ""))
    return float(m.group()) if m else None


def cell(cells, idx, key):
    i = idx.get(key)
    return cells[i].strip() if i is not None and i < len(cells) else ""


def collect():
    out = []
    for p in sorted(glob.glob(os.path.join(ROUND_DIR, "*.csv"))):
        m = RE_DATE8.search(os.path.basename(p))
        if not m:
            continue
        raw = m.group(1)
        date = "%s-%s-%s" % (raw[:4], raw[4:6], raw[6:8])
        header = None
        rank = 0
        with open(p, encoding="utf-8-sig") as f:
            for cells in csv.reader(f):
                if not cells:
                    continue
                first = cells[0].strip()
                if first == "分段":
                    header = [str(c).strip() for c in cells]
                    rank = 0
                    continue
                if not header:
                    continue
                if not any(k in first for k in SELECT_KW) or any(k in first for k in EXCLUDE_KW):
                    continue
                idx = {h: i for i, h in enumerate(header)}
                code = cell(cells, idx, "代码")
                if not RE_CODE6.match(code):
                    continue
                rank += 1
                boll = cell(cells, idx, "BOLL")
                mb = re.search(r"%b\s*(-?\d+)", boll)
                out.append({
                    "date": date, "bare": code, "rank": rank,
                    "src": re.sub(r"（.*", "", first)[:16],
                    "dd60": num(cell(cells, idx, "距60日高")),
                    "pe": num(cell(cells, idx, "PE静")),
                    "pb": num(cell(cells, idx, "PB")),
                    "bb": float(mb.group(1)) if mb else None,
                    "turn": num(cell(cells, idx, "换手")),
                    "volr": num(cell(cells, idx, "量比")),
                    "amp": cell(cells, idx, "振幅体制"),
                    "inst": cell(cells, idx, "机构股"),
                    "board": cell(cells, idx, "所属ETF"),
                    "note": cell(cells, idx, "备注"),
                })
    return out


def bucket_of(r):
    """把一条记录打成若干可解释的分桶键。"""
    b = {}
    d = r["dd60"]
    b["dd60"] = ("≤-20" if d <= -20 else "-20~-10" if d <= -10 else
                 "-10~0" if d < 0 else "≥0") if d is not None else "NA"
    p = r["pe"]
    b["pe"] = ("亏损/NA" if p is None or p <= 0 else "0~20" if p <= 20 else
               "20~50" if p <= 50 else ">50") if p is not None else "亏损/NA"
    v = r["bb"]
    b["bb"] = ("<20超跌" if v < 20 else "20~80" if v <= 80 else ">80超买") if v is not None else "NA"
    t = r["turn"]
    b["turn"] = ("<2%" if t < 2 else "2~5%" if t <= 5 else ">5%") if t is not None else "NA"
    b["amp"] = ("沉寂" if "沉寂" in r["amp"] else "活跃" if "活跃" in r["amp"] else
                "扩张" if "扩张" in r["amp"] else "其它")
    b["inst"] = ("散户票" if "散户" in r["inst"] else "机构/国家队" if
                 ("机构" in r["inst"] or "国家队" in r["inst"]) else "其它")
    b["src"] = r["src"]
    b["rank"] = "rank<=3" if r["rank"] <= 3 else "rank<=5" if r["rank"] <= 5 else "rank>5"
    b["month"] = r["date"][:7]
    return b


def stats(rows):
    vals = [r["alpha5"] for r in rows if r.get("alpha5") is not None]
    if not vals:
        return None
    gains = [v for v in vals if v >= 1.0]
    losses = [v for v in vals if v < 0.1]
    absv = [r["abs5"] for r in rows if r.get("abs5") is not None]
    return {
        "n": len(vals),
        "alpha": round(mean(vals), 2),
        "beat%": round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1),
        "abs_qual%": round(sum(1 for v in absv if v >= 0.1) / len(absv) * 100, 1) if absv else None,
        "pl": round(mean(gains) / abs(mean(losses)), 2)
        if gains and losses and abs(mean(losses)) > 1e-9 else None,
    }


def pass_rule(r, rule):
    if rule == "all":
        return True
    if rule == "drop_bad_src":
        return r["src"] not in ("恐慌日抄底", "ETF top 5 当日选股")
    if rule == "only_etf_scan":
        return r["src"] == "ETF 全行业扫描 当日选股"
    if rule == "drop_top3":
        return r["src"] not in ("恐慌日抄底", "ETF top 5 当日选股") and r["rank"] > 3
    if rule == "deep_dd60":
        return (r["src"] not in ("恐慌日抄底", "ETF top 5 当日选股")
                and r["dd60"] is not None and r["dd60"] <= -10)
    if rule == "bb_oversold":
        return (r["src"] not in ("恐慌日抄底", "ETF top 5 当日选股")
                and r["bb"] is not None and r["bb"] < 80)
    if rule == "low_pe":
        return (r["src"] not in ("恐慌日抄底", "ETF top 5 当日选股")
                and r["pe"] is not None and 0 < r["pe"] <= 50)
    return True


RULES = ["all", "drop_bad_src", "only_etf_scan", "drop_top3",
         "deep_dd60", "bb_oversold", "low_pe"]


def run(start, end, split, out_path):
    px = AD.build_px(__import__("_kline_store").load_store())
    codes = set(px)
    raw = [r for r in collect() if start <= r["date"] <= end]
    # 预计算同日全池等权 D+5
    dates = sorted(set(r["date"] for r in raw))
    mkt = {}
    for d in dates:
        vals = [AD.fwd(e, d, 5) for e in px.values()]
        vals = [v for v in vals if v is not None and -60 <= v <= 60]
        mkt[d] = mean(vals) if vals else 0.0
    rows = []
    for r in raw:
        key = next((k for k in (r["bare"], "sh" + r["bare"], "sz" + r["bare"],
                                "bj" + r["bare"]) if k in codes), None)
        if not key:
            continue
        a = AD.fwd(px[key], r["date"], 5)
        if a is None:
            continue
        r["alpha5"] = a - mkt[r["date"]]
        r["abs5"] = a
        r["buckets"] = bucket_of(r)
        rows.append(r)
    uniq = {}
    for r in rows:
        uniq.setdefault((r["date"], r["bare"]), r)
    rows = list(uniq.values())
    train = [r for r in rows if r["date"] < split]
    valid = [r for r in rows if r["date"] >= split]
    print("样本 train=%d valid=%d 全池=%d" % (len(train), len(valid), len(px)))

    res = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "选股质量闸门：特征分桶 + 样本外验证",
        "cmd": "python smalltools/_pick_quality_gate.py --start %s --end %s --split %s" % (start, end, split),
        "window": {"start": start, "end": end, "split": split},
        "n": len(rows), "n_train": len(train), "n_valid": len(valid),
        "caliber": "D+5 横截面 alpha = 个股-同日全池等权；train/valid 严格时间切分；"
                   "36 列归档表特征，均为推送当时可观测值（无未来函数）",
        "rows": [], "buckets": {}, "rules": {}, "conclusion": "",
    }
    for field in ("src", "rank", "dd60", "pe", "bb", "turn", "amp", "inst", "month"):
        g = defaultdict(list)
        for r in train:
            g[r["buckets"][field]].append(r)
        sub = {}
        for k, v in g.items():
            s = stats(v)
            if s and s["n"] >= 5:
                sub[k] = s
        res["buckets"][field] = dict(sorted(sub.items()))
        gv = defaultdict(list)
        for r in valid:
            gv[r["buckets"][field]].append(r)
        res["buckets"][field + "__valid"] = {
            k: stats(v) for k, v in gv.items() if stats(v) and stats(v)["n"] >= 5}

    for rule in RULES:
        t = [r for r in train if pass_rule(r, rule)]
        v = [r for r in valid if pass_rule(r, rule)]
        res["rules"][rule] = {"train": stats(t), "valid": stats(v)}

    base_t = res["rules"]["all"]["train"]
    base_v = res["rules"]["all"]["valid"]
    ranked = sorted(
        [(k, v) for k, v in res["rules"].items()
         if k != "all" and v["train"] and v["valid"] and v["train"]["n"] >= 20],
        key=lambda kv: -(kv[1]["train"]["alpha"]))
    res["conclusion"] = (
        "基线 train alpha %s%% / 绝对合格 %s%%；valid alpha %s%% / 绝对合格 %s%%。"
        "训练集最优规则 %s（train alpha %s%%，valid alpha %s%%）。"
        % (base_t["alpha"], base_t["abs_qual%"], base_v["alpha"], base_v["abs_qual%"],
           ranked[0][0] if ranked else "无",
           ranked[0][1]["train"]["alpha"] if ranked else "—",
           ranked[0][1]["valid"]["alpha"] if ranked else "—"))

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    with open(GATE_OUT, "w", encoding="utf-8") as f:
        json.dump({
            "generated_at": res["ts"], "status": "candidate",
            "applied_to_production": False,
            "note": "仅为离线候选；valid 样本较小，接入生产前需再攒 2~4 周样本外复验。"
                    "接线点：_publish_candidates.build_candidates / usecase_pipeline.generate_orders 前做软降权，"
                    "默认 report 模式只记录不拦截。",
            "best_rule": ranked[0][0] if ranked else None,
            "train": res["rules"][ranked[0][0]]["train"] if ranked else None,
            "valid": res["rules"][ranked[0][0]]["valid"] if ranked else None,
            "rules": res["rules"],
        }, f, ensure_ascii=False, indent=2)

    print("\n=== 规则增益（train | valid，指标 = D+5 alpha / 绝对合格率 / 赔率）===")
    for k, v in res["rules"].items():
        t, vd = v["train"], v["valid"]
        print("  %-16s train n=%-4d a=%+6.2f%% 合格%5s%% pl=%-5s | valid n=%-4d a=%+6.2f%% 合格%5s%% pl=%-5s"
              % (k, t["n"] if t else 0, t["alpha"] if t else 0,
                 t["abs_qual%"] if t else "—", t["pl"] if t else "—",
                 vd["n"] if vd else 0, vd["alpha"] if vd else 0,
                 vd["abs_qual%"] if vd else "—", vd["pl"] if vd else "—"))
    print("\n=== 特征分桶(train, 按 alpha 降序, n>=5) ===")
    for field in ("src", "rank", "dd60", "pe", "bb", "amp", "inst"):
        top = sorted(res["buckets"][field].items(), key=lambda kv: -kv[1]["alpha"])[:4]
        print("  %-6s %s" % (field, " | ".join(
            "%s n=%d a=%+.2f%%" % (k, s["n"], s["alpha"]) for k, s in top)))
    print("\n结论:", res["conclusion"])
    print("已写出", os.path.relpath(out_path, ROOT), "与", os.path.relpath(GATE_OUT, ROOT))
    return res


def main():
    ap = argparse.ArgumentParser(description="选股质量闸门验证")
    ap.add_argument("--start", default="2026-09-01")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--split", default="2026-10-01")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    run(a.start, a.end, a.split,
        a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
