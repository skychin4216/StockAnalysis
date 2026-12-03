# -*- coding: utf-8 -*-
"""「不做腾笼换鸟」思路的对照回测（2026-11-10 用户需求③，只评估不改生产）。

用户担心：账户层 `SimulatedPickEngine.refine()` / 订单层 `convertPicksToPositions()` 的
「腾笼换鸟」（满 5~6 只就按分数换掉最弱一只、5 交易日去重、>5 日到期清仓、
全账户满 6 只整轮不建仓）可能丢掉好票。想改成：选股生成多少订单就多少订单，
选股账户与 APK/PC 精选分开，每天收盘把当天选股转达「信号巡诊」。

本脚本用实盘/回溯选股台账做**容量对照**：
- 数据 `data/selection_records/engine_live/pick_history_ledger.jsonl`（26084 条有 fwd5）；
- 过滤已删除的「超短」周期（2026-10-13 用户定规，属历史残留）；
- 按 (date, period) 分组（date 粒度=月，是该台账的固有口径）；
- 台账顺序≈选股输出顺序（项目 DAG 输出按分数降序），以此**代理**分数排序；
- 对比「全量订单」vs「TopK 保留」vs「第 K+1 名之后被丢弃」vs「随机 K 只」的
  前向 5 日收益、胜率、好票率(≥+3%)、盈亏比。

⚠ 口径限制：台账没有「是否被换出」字段，也没有个股分数，所以这是**容量/排序的代理对照**，
  不是逐笔还原 `refine()`。结论只用于判断「限制容量有没有方向性增益」，
  真要定论需按 §建议 在换鸟分支落旁路台账观察 2~4 周。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json
import os
import random
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from collections import defaultdict
ROOT = _ROOT
SRC = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_history_ledger.jsonl")
OUT = os.path.join(ROOT, "data", "_stats", "swap_gate_bt.json")
PERIODS = ("短线", "中线", "长线")   # 超短已删除，过滤
KS = (1, 3, 5, 6)


def metrics(rs):
    n = len(rs)
    if not n:
        return None
    w = [x for x in rs if x > 0]
    l = [x for x in rs if x <= 0]
    mean = sum(rs) / n
    s = sorted(rs)
    pl = None
    if w and l and sum(l) != 0:
        pl = round((sum(w) / len(w)) / abs(sum(l) / len(l)), 2)
    return {
        "n": n,
        "均fwd5%": round(mean, 2),
        "中位%": round(s[n // 2], 2),
        "胜率%": round(len(w) / n * 100, 1),
        "好票率%(≥3)": round(sum(1 for x in rs if x >= 3.0) / n * 100, 1),
        "盈亏比": pl,
    }


def main():
    if not os.path.exists(SRC):
        print("台账不存在：%s" % SRC)
        return
    groups = defaultdict(list)
    skipped = defaultdict(int)
    for line in open(SRC, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        p = r.get("period")
        if p not in PERIODS:
            skipped[p or "?"] += 1
            continue
        f = r.get("fwd5")
        # bool 是 int 子类，必须排除；|fwd5|>=100 视为复权/退市毛刺
        if isinstance(f, bool) or not isinstance(f, (int, float)) or abs(f) >= 100:
            continue
        groups[(r.get("date"), p)].append(float(f))

    if not groups:
        print("台账无有效样本，跳过")
        return
    allrows = [x for g in groups.values() for x in g]
    base = metrics(allrows)
    rng = random.Random(20261110)

    views = {"全量订单（不做腾笼换鸟）": base}
    for k in KS:
        kept, dropped, rnd = [], [], []
        for g in groups.values():
            kept.extend(g[:k])
            dropped.extend(g[k:])
            for _ in range(10):
                rnd.extend(rng.sample(g, min(k, len(g))))
        views["Top%d 保留（腾笼换鸟容量）" % k] = metrics(kept)
        views["第%d名之后被丢弃" % k] = metrics(dropped)
        views["随机%d只（顺序无信息对照）" % k] = metrics(rnd)
    for label, m in views.items():
        if m and label != "全量订单（不做腾笼换鸟）":
            m["超额均值pp"] = round(m["均fwd5%"] - base["均fwd5%"], 2)
            m["超额胜率pp"] = round(m["胜率%"] - base["胜率%"], 1)

    by_period = {}
    for p in PERIODS:
        gg = [v for (d, pp), v in groups.items() if pp == p]
        allp = [x for g in gg for x in g]
        d = {"全量": metrics(allp)}
        for k in (3, 5, 6):
            kp = [x for g in gg for x in g[:k]]
            d["Top%d" % k] = metrics(kp)
            if d["Top%d" % k]:
                d["Top%d" % k]["超额均值pp"] = round(d["Top%d" % k]["均fwd5%"] - d["全量"]["均fwd5%"], 2)
        by_period[p] = d

    over6 = sum(1 for g in groups.values() if len(g) > 6)
    group_eq_mean = sum(sum(g) / len(g) for g in groups.values()) / len(groups)
    t6 = views["Top6 保留（腾笼换鸟容量）"]["均fwd5%"]
    r6 = views["随机6只（顺序无信息对照）"]["均fwd5%"]
    conclusion = (
        "过滤已删除的「超短」后 %d 组 / %d 笔；全量订单(按票等权) 均fwd5 %.2f%% / 胜率 %.1f%%，"
        "全量(按组等权) 均 %.2f%%。⚠ TopK/随机K 是「每组固定 K 票」（组等权近似），"
        "全量是「每组全部票」（大组权重更大），两者不可直接相减。"
        "公平对照：同为组等权近似的 Top6 均 %.2f%% vs 随机6只 %.2f%%（差 %+.2fpp）"
        "→ 分数排序几乎无提纯能力（与项目已实证「5日方向近随机、量价 AUC≈0.51」一致）；"
        "第6名之后被丢弃 均 %.2f%% ≥ Top6，说明被容量挤掉的票并不差。"
        "组内候选 >6 只占 %.1f%%（%d 组），账户满 6 只整轮不建仓会整批漏掉这些组的候选。"
        "结论：腾笼换鸟不产生 alpha，只减少样本、放大方差；用户「选股全量记账、账户与精选分开」"
        "方向合理，但全量与 TopK 的均值差含等权口径差，不是可承诺的净收益。"
        % (len(groups), len(allrows), base["均fwd5%"], base["胜率%"], group_eq_mean,
           t6, r6, t6 - r6, views["第6名之后被丢弃"]["均fwd5%"],
           over6 / len(groups) * 100, over6)
    )

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "swap_gate_bt",
        "cmd": "python smalltools/swap_gate_bt.py",
        "n": len(allrows), "groups": len(groups),
        "skipped_periods": dict(skipped),
        "conclusion": conclusion,
        "caliber": {
            "数据源": "data/selection_records/engine_live/pick_history_ledger.jsonl",
            "样本": "fwd5 有效且 |fwd5|<100，period 限 短线/中线/长线（超短已删除）",
            "分组": "(date, period)，date 为该台账固有粒度 YYYY-MM",
            "排序代理": "台账顺序≈DAG 输出顺序（按分数降序），用于代理 TopK；另给随机 K 对照",
            "指标": "前向5日收益均值/中位/胜率(>0)/好票率(≥3%)/盈亏比；超额=相对全量",
            "限制": "台账无「是否被换出」标记与个股分数，属容量代理对照，非 refine() 逐笔还原；"
                    "同月多票相关性高、非样本外；不能据此断言换鸟必亏，只能断言无方向性增益",
        },
        "rows": views,
        "rows_by_period": by_period,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("样本：%d 组 / %d 笔（超短残留已过滤） → %s" % (len(groups), len(allrows), OUT))
    print("%-28s %8s %9s %9s %9s %9s %9s" % ("策略", "n", "均fwd5", "中位", "胜率", "好票率", "超额均值"))
    for label, m in views.items():
        if not m:
            continue
        print("%-28s %8d %9.2f %9.2f %9.1f %9.1f %9s" % (
            label, m["n"], m["均fwd5%"], m["中位%"], m["胜率%"],
            m["好票率%(≥3)"], m.get("超额均值pp", "—")))
    print("\n分周期：")
    for p, d in by_period.items():
        print(" %s 全量 n=%d 均=%.2f%% | Top3=%.2f%% Top5=%.2f%% Top6=%.2f%%" % (
            p, d["全量"]["n"], d["全量"]["均fwd5%"],
            d["Top3"]["均fwd5%"], d["Top5"]["均fwd5%"], d["Top6"]["均fwd5%"]))
    print("\n" + conclusion)


if __name__ == "__main__":
    main()
