# -*- coding: utf-8 -*-
"""集合竞价「严格口径」A/B（2026-12-06）。

`screen/auction_leader.strict_mode()` 修正了 4 处口径 bug，但默认 off，
因为改动打分/榜单必须先证明没有把已校准的生产层打坏。

本脚本跑**两次**同一个回测（同一份面板、同一窗口，只切 `AUCTION_STRICT`），
对比生产口径关键分桶的 T+1 / T+5，并落 `data/stats_archive/auction_strict_ab.json`。

用法：
    python smalltools/bt/pattern/auction_strict_ab.py
    python smalltools/bt/pattern/auction_strict_ab.py --start 2024-01-01   # 近端样本外
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
BT = os.path.join(HERE, "auction_leader_bt.py")
OUT = os.path.join(ROOT, "data", "stats_archive", "auction_strict_ab.json")

KEYS = [
    "全候选(gap≥2%)", "打分6-7", "打分≥8",
    "🐉真龙头", "★直达订单候选", "★稳定层直达(全量,不限只数)",
    "★全量直达(生产口径)", "★Top3按粘合",
    "DIAG 粘合≤4% 但 gap≥7(被砍)",
    "DIAG gap≥7 且当日封板(9:25难成交)",
    "DIAG gap≥7 且未封板(可成交)",
]


def run(strict: bool, start: str) -> dict:
    env = dict(os.environ)
    env["AUCTION_STRICT"] = "1" if strict else "0"
    env["DATA_SOURCE"] = "OFFLINE"
    cmd = [sys.executable, BT, "--start", start, "--no-save", "--json"]
    r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True, timeout=2400)
    for line in reversed((r.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and '"rows"' in line:
            try:
                return json.loads(line)
            except ValueError:
                continue
    raise RuntimeError("未取到回测 JSON，rc=%s；输出尾部：%s"
                       % (r.returncode, (r.stdout or "")[-1000:]))


def pick(payload: dict, key: str) -> dict:
    for row in payload.get("rows") or []:
        if row.get("bucket") == key:
            return row
    return {}


def cell(row: dict, metric: str, field: str = "mean"):
    return (row.get(metric) or {}).get(field)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    a = ap.parse_args()

    print("⏳ A/B 第 1/2 次：默认口径（AUCTION_STRICT=0）…", flush=True)
    base = run(False, a.start)
    print("⏳ A/B 第 2/2 次：严格口径（AUCTION_STRICT=1）…", flush=True)
    strict = run(True, a.start)

    rows = []
    for k in KEYS:
        b, s = pick(base, k), pick(strict, k)
        rows.append({
            "bucket": k,
            "base_n": (b.get("r5") or {}).get("n", 0),
            "base_t1": cell(b, "r1"), "base_t5": cell(b, "r5"),
            "base_win5": cell(b, "r5", "win"),
            "strict_n": (s.get("r5") or {}).get("n", 0),
            "strict_t1": cell(s, "r1"), "strict_t5": cell(s, "r5"),
            "strict_win5": cell(s, "r5", "win"),
            "delta_t5": (round(cell(s, "r5") - cell(b, "r5"), 2)
                         if cell(s, "r5") is not None and cell(b, "r5") is not None else None),
        })

    prod = next((x for x in rows if x["bucket"] == "★全量直达(生产口径)"), {})
    d = prod.get("delta_t5")
    if d is None:
        conclusion = "生产口径无样本，无法判定"
    elif d >= 0.2:
        conclusion = ("严格口径生产直达层 T+5 %+.2fpp，方向为正；"
                      "仍需近端样本外复验后才可考虑切 AUCTION_STRICT=1" % d)
    elif d <= -0.2:
        conclusion = ("严格口径生产直达层 T+5 %+.2fpp，方向为负；"
                      "保持 AUCTION_STRICT=0，改权重前先做单变量消融" % d)
    else:
        conclusion = ("严格口径生产直达层 T+5 %+.2fpp，差异在噪声内；"
                      "保持已校准的 AUCTION_STRICT=0" % d)

    out = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "集合竞价严格口径 A/B（v3.0 口径 bug 修复前后）",
        "cmd": "python smalltools/bt/pattern/auction_strict_ab.py --start %s" % a.start,
        "n": base.get("events", 0),
        "window": {"start": base.get("start"), "end": base.get("end"),
                   "universe": base.get("universe")},
        "rows": rows,
        "conclusion": conclusion,
        "limits": "买=当日 open（9:25 撮合价），T+1 收盘起卖；封板票 9:25 实际排不到成交，"
                  "故 DIAG 封板组收益不可执行，不可据此放宽 gap 闸。",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("\n" + "=" * 100)
    print("%-38s %8s %9s %9s %9s" % ("分组", "n(旧/新)", "T+5旧", "T+5新", "Δ"))
    for r in rows:
        print("%-38s %4d/%-4d %+8s %+8s %+8s" % (
            r["bucket"], r["base_n"], r["strict_n"],
            r["base_t5"] if r["base_t5"] is not None else "-",
            r["strict_t5"] if r["strict_t5"] is not None else "-",
            r["delta_t5"] if r["delta_t5"] is not None else "-"))
    print("=" * 100)
    print("结论：" + conclusion)
    print("落盘 → " + OUT)


if __name__ == "__main__":
    main()
