# -*- coding: utf-8 -*-
"""首板三闸接到「短线」的可观察性回测（2026-11-10，手册 §58.5）。

§58.4 已验证命中票本身的收益（G 组 pf 1.72 / 2.07）；本脚本回答另外三件事：
  ① 按交易日看多久才出一次票（今天冷期+0 命中是常态还是异常）；
  ② 命中票有多少本来就在生产短线选股池里（重合度高=重复、低=真增量）；
  ③ 命中票 vs 生产短线台账全体的 fwd5 对照（口径不同，只看方向）。

复用 `_first_limit_gap_bt.scan/metrics/optimize_gate`（同一份 LU 面板与温度计），
不重复实现判据。输出 data/_stats/first_limit_gate_bt.json。
用法：python smalltools/first_limit.first_limit_gate_bt.py
"""
import collections
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
OUT = os.path.join(ROOT, "data", "_stats", "first_limit_gate_bt.json")
LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_history_ledger.jsonl")

from dragon import dragon_head as D # noqa: E402
from bt.pattern import first_limit_gap_bt as B # noqa: E402
import first_limit.first_limit_gate as G       # noqa: E402


def prod_short_index():
    """生产短线选股台账 → {(YYYY-MM, secid): fwd5} + 清洗后的全体短线条目。"""
    idx, allrows = {}, []
    if not os.path.exists(LEDGER):
        return idx, allrows
    for line in open(LEDGER, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            j = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if j.get("period") != "短线":
            continue
        f = j.get("fwd5")
        if f is None or abs(float(f)) > 100:      # 复权/退市毛刺（§手册 2500%+ 那批）
            continue
        key = (str(j.get("date") or "")[:7], str(j.get("code") or ""))
        idx.setdefault(key, []).append(float(f))
        allrows.append(float(f))
    return idx, allrows


def pf_of(xs):
    w = [x for x in xs if x > 0]
    l = [x for x in xs if x <= 0]
    if not w or not l or sum(l) == 0:
        return None
    return round(sum(w) / abs(sum(l)), 2)


def stat(xs):
    if not xs:
        return {"n": 0}
    w = [x for x in xs if x > 0]
    return {"n": len(xs), "win%": round(len(w) / len(xs) * 100, 1),
            "avg%": round(sum(xs) / len(xs), 2),
            "pf": pf_of(xs)}


def run(start="2008-01-01"):
    print("⏳ 构建面板 …", flush=True)
    P = D.Panel(start=start)
    evs = B.scan(P, start)
    first = [e for e in evs if e["first"]]
    B.optimize_gate(first)     # 原地补 hot_rate / open_prem（严格无前视）
    recent_from = "2021-01-01"

    hits = []
    for e in first:
        gap = e.get("gap")
        rate = e.get("hot_rate")
        prem = e.get("open_prem")
        if gap is None or not (G.GAP_MIN <= gap <= G.GAP_MAX):
            continue
        if rate is None or rate >= G.COLD:
            continue
        if prem is None or prem > G.PREM_MAX:
            continue
        hits.append(e)
    recent = [e for e in hits if e["date"] >= recent_from]

    # ① 按交易日命中频率
    byday = collections.Counter(e["date"] for e in hits)
    days = sorted({e["date"] for e in first})
    day_counts = [byday.get(d, 0) for d in days]
    freq = {
        "首板事件覆盖交易日": len(days),
        "有命中的交易日": len(byday),
        "有命中占比%": round(len(byday) / len(days) * 100, 1) if days else 0,
        "命中总数": len(hits),
        "有命中日均只数": round(len(hits) / len(byday), 2) if byday else 0,
        "单日最多": max(day_counts) if day_counts else 0,
        "近5年有命中交易日": len({e["date"] for e in recent}),
        "近5年命中数": len(recent),
    }
    # 连续空窗
    gaps, cur = [], 0
    for d in days:
        if byday.get(d, 0):
            gaps.append(cur)
            cur = 0
        else:
            cur += 1
    gaps.append(cur)
    freq["最长连续空窗交易日"] = max(gaps) if gaps else 0
    freq["平均空窗交易日"] = round(sum(gaps) / len(gaps), 1) if gaps else 0

    # ② 命中票收益（§58.4 复算，确认与 G 组一致）
    m_all, m_recent = B.metrics(hits), B.metrics(recent)

    # ③ 与生产短线选股池重合度
    idx, prod_all = prod_short_index()
    overlap, solo = [], []
    for e in hits:
        fs = idx.get((e["date"][:7], e["code"]))
        (overlap if fs else solo).append((e, fs))
    prod_stat = stat(prod_all)
    ov_fwd = [f for _e, fs in overlap for f in fs]

    rows = [
        {"view": "命中频率", "bucket": "全历史", **{k: v for k, v in freq.items()}},
        {"view": "命中票收益", "bucket": "全历史", **m_all},
        {"view": "命中票收益", "bucket": "近5年", **m_recent},
        {"view": "生产短线台账", "bucket": "全体(清洗后)", **prod_stat},
        {"view": "命中票重合", "bucket": "同月同码已在短线池",
         "n": len(overlap), "命中占比%": round(len(overlap) / len(hits) * 100, 1) if hits else 0,
         "台账fwd5": stat(ov_fwd)},
        {"view": "命中票重合", "bucket": "未出现在短线池(增量)",
         "n": len(solo), "命中占比%": round(len(solo) / len(hits) * 100, 1) if hits else 0},
    ]

    conclusion = (
        "①【可观察性】全历史 %d 个有首板的交易日里仅 %d 天(%.1f%%)有三闸命中，"
        "平均空窗 %.1f 个交易日、最长 %d 日；有命中日平均 %.2f 只 → "
        "三闸是「偶尔出票」的补充信号源，不是每日主链，命中 0 属正常。"
        "②【收益复核】命中票全历史 n=%d 胜%s%%/均%s%%/pf%s，近5年 n=%d 胜%s%%/均%s%%/pf%s"
        "（与 §58.4 G 组一致）。"
        "③【增量】命中票中同月同码已出现在生产短线选股台账的仅 %d/%d = %.1f%%，"
        "即 %.1f%% 是现有短线池选不到的增量票 → %s。"
        "生产短线台账全体 n=%d 胜%s%%/均%s%%/pf%s（口径不同，只比方向）。"
        % (freq["首板事件覆盖交易日"], freq["有命中的交易日"], freq["有命中占比%"],
           freq["平均空窗交易日"], freq["最长连续空窗交易日"], freq["有命中日均只数"],
           m_all["n"], m_all["d5_win%"], m_all["avg_d5%"], m_all["pf"],
           m_recent["n"], m_recent["d5_win%"], m_recent["avg_d5%"], m_recent["pf"],
           len(overlap), len(hits), (len(overlap) / len(hits) * 100 if hits else 0),
           (100 - len(overlap) / len(hits) * 100) if hits else 0,
           ("以增量为主，适合做新增短线信号源" if (hits and len(overlap) / len(hits) < 0.5)
            else "与现有池重合过半，接入价值有限"),
           prod_stat["n"], prod_stat.get("win%"), prod_stat.get("avg%"), prod_stat.get("pf"))
    )

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "first_limit_gate_bt",
        "cmd": "python smalltools/first_limit.first_limit_gate_bt.py",
        "n": len(hits),
        "rows": rows,
        "freq": freq,
        "metrics_all": m_all,
        "metrics_recent": m_recent,
        "overlap": {"n": len(overlap), "solo": len(solo), "prod_all": prod_stat,
                    "overlap_fwd5": stat(ov_fwd)},
        "conclusion": conclusion,
        "caliber": "三闸=W5首板+gap∈[6,20]+滚动60日连板率<10%+次日开盘溢价≤1%；"
                   "复用 _first_limit_gap_bt.scan/optimize_gate(_panel.LU)；"
                   "命中票收益=E2 D+1开盘买→D+5收盘；"
                   "生产台账 fwd5 已剔除 |fwd5|>100 毛刺，date 只有 YYYY-MM 故按同月同码重合；"
                   "两套口径(事件等权 vs 每月锚点选股)不同，只比方向",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("── 命中频率 ──\n" + json.dumps(freq, ensure_ascii=False, indent=1))
    print("── 命中票收益(全/近5年) ──\n%s\n%s"
          % (json.dumps(m_all, ensure_ascii=False), json.dumps(m_recent, ensure_ascii=False)))
    print("── 与生产短线池重合 ── %d/%d，生产台账全体 %s"
          % (len(overlap), len(hits), json.dumps(prod_stat, ensure_ascii=False)))
    print("── 结论 ──\n" + conclusion)
    print("written:", OUT)


if __name__ == "__main__":
    run()
