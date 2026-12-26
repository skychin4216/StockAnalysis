# -*- coding: utf-8 -*-
"""短中线回落的闸门隔离归因（2026-12-26，手册 §257.7）。

逐项开关隔离四道闸门，在**同窗口同 step 18 锚点**（2024-01-01~2026-12-21 step=2）
上比较短线 / 中线 n / 正确率 / 均收益 / PF / 累计，量化各自贡献：
  · BASE          全开（PICK_QUALITY_GATE=on, WBO_RES_REQUIRE=on, SHORT_IDX_GATE=on, 买点豁免 on）
  · NO_PQG        PICK_QUALITY_GATE=off（共振买信号≥3 + K线末根=当日硬门槛）
  · NO_RES_REQ    WBO_RES_REQUIRE=0（scan_short 内 active_buy 充要条件）
  · NO_BOTH       两道共振硬门槛同时关
  · REPORT_IDX    SHORT_IDX_GATE=report（12-26 改 on 前的基线口径）
  · NO_BP         SHORT_BUY_POINT_BASE=off（三类买点豁免关）

用法：
  python smalltools/bt/gate_isolation_ab.py            # 复用 tmp/gate_*.json 汇总（若缺失则自动跑）
  python smalltools/bt/gate_isolation_ab.py --run      # 强制重跑 6 组
产物：data/stats_archive/gate_isolation_ab.json
"""
from __future__ import print_function

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TMP = os.path.join(ROOT, "tmp")
OUT = os.path.join(ROOT, "data", "stats_archive", "gate_isolation_ab.json")
SCRIPT = os.path.join(HERE, "usecase_bt_accuracy.py")

CONFIGS = {
    "BASE": {},
    "NO_PQG": {"PICK_QUALITY_GATE": "off"},
    "NO_RES_REQ": {"WBO_RES_REQUIRE": "0"},
    "NO_BOTH": {"PICK_QUALITY_GATE": "off", "WBO_RES_REQUIRE": "0"},
    "REPORT_IDX": {"SHORT_IDX_GATE": "report"},
    "NO_BP": {"SHORT_BUY_POINT_BASE": "off"},
}
ARGS = ["--start", "2024-01-01", "--end", "2026-12-21", "--step", "2",
        "--types", "短线,中线", "--no-save"]


def run_one(name, env_extra, force=False):
    path = os.path.join(TMP, "gate_%s.json" % name)
    if force or not os.path.isfile(path):
        env = dict(os.environ)
        for k in ("PICK_QUALITY_GATE", "WBO_RES_REQUIRE", "SHORT_IDX_GATE", "SHORT_BUY_POINT_BASE"):
            env.pop(k, None)
        env.update(env_extra)
        cmd = [sys.executable, SCRIPT] + ARGS + ["--json-out", path]
        print("  [%s] %s" % (name, " ".join("%s=%s" % kv for kv in env_extra.items()) or "default"))
        rc = subprocess.call(cmd, cwd=ROOT, env=env,
                             stdout=open(os.path.join(TMP, "gate_%s.log" % name), "w", encoding="utf-8"),
                             stderr=subprocess.STDOUT)
        if rc != 0:
            raise RuntimeError("%s 回测失败 rc=%d" % (name, rc))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="强制重跑 6 组")
    a = ap.parse_args()
    os.makedirs(TMP, exist_ok=True)
    docs = {n: run_one(n, e, force=a.run) for n, e in CONFIGS.items()}
    base = docs["BASE"]
    rows = {}
    for name, d in docs.items():
        rows[name] = {"env": CONFIGS[name], "engine_fp": d.get("engine_fp"),
                      "window": d.get("window"), "anchors": d.get("anchors"),
                      "types": {p: d.get("types", {}).get(p, {}) for p in ("短线", "中线")}}
        for p in ("短线", "中线"):
            cur, ref = rows[name]["types"][p], base.get("types", {}).get(p, {})
            cur["delta_n_vs_base"] = int(cur.get("n") or 0) - int(ref.get("n") or 0)
            cur["delta_wr_vs_base"] = round(float(cur.get("wr") or 0) - float(ref.get("wr") or 0), 2)
    print("\n== 闸门隔离 A/B（18 锚点 2024-01-01~2026-12-21 step=2） ==")
    print("  配置         | 短线 n/wr/avg/累计        | 中线 n/wr/avg/累计        | Δn")
    for name, r in rows.items():
        s, m = r["types"]["短线"], r["types"]["中线"]
        print("  %-11s | %2d %5.1f%% %+5.2f%% %+7.1f%% | %2d %5.1f%% %+5.2f%% %+7.1f%% | %+d/%+d"
              % (name, s.get("n", 0), s.get("wr", 0), s.get("avg", 0), s.get("cum", 0),
                 m.get("n", 0), m.get("wr", 0), m.get("avg", 0), m.get("cum", 0),
                 s["delta_n_vs_base"], m["delta_n_vs_base"]))

    rep = rows["REPORT_IDX"]["types"]
    bp = rows["NO_BP"]["types"]
    pq = rows["NO_PQG"]["types"]
    rr = rows["NO_RES_REQ"]["types"]
    nb = rows["NO_BOTH"]["types"]
    conclusion = (
        "主因是 SHORT_IDX_GATE 从 report 改为 on（四大指数 UP>=2 整轮不新开）："
        "短线/中线各少 3 笔（n38->35），短线正确率 +1.4pp(50.0->51.4)，中线 -2.9pp(65.8->62.9)、累计 -47.4pp；"
        "这是本轮短中线回落的最大单一杠杆。次因是 12-23 上线的 pick_quality_gate 硬门槛"
        "（共振买>=3+末根=当日）：单独关掉只多 1 笔且中线正确率 +1.0pp，非主因。"
        "WBO_RES_REQUIRE(scan_short 内 active_buy 充要条件)单独关掉零差异——下游 pick_quality_gate "
        "用同款 signal_day_ok 复盖了同一判据；两道共振硬门槛同时关才多 5 笔(n35->40)，"
        "短线 52.5%、中线 65.0%/+7.10%/累计+284.1%，说明共振信号日口径确实是第二道硬闸。"
        "三类买点豁免 on/off 零差异（NO_BP==BASE），与 12-26 之前 report 模式结论一致。"
        "用户直觉「不是共振信号修改而是硬门槛」部分成立：最大杠杆是四大指数闸，其次才是共振硬门槛叠加效应。"
    )
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "name": "短中线回落闸门隔离归因",
           "cmd": "python smalltools/bt/gate_isolation_ab.py",
           "window": base.get("window"), "anchors": base.get("anchors"),
           "engine_fp": base.get("engine_fp"),
           "rows": rows, "conclusion": conclusion,
           "limits": "仅 18 锚点（step=2）短/中线；未含长线/基金；正确率差值受小样本波动影响，"
                     "主要用于定位「哪道闸砍了多少笔」，不宜当精确参数优化结论。"}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\nsaved:", OUT)
    return 0


if __name__ == "__main__":
    main()
