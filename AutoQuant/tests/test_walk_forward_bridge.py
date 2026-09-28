# -*- coding: utf-8 -*-
"""AutoQuant 桥接层(walk_forward) vs codebuddy 原版 smalltools/_records 一致性回归
（由 _verify_bridge.py 转正）。

设计目标：「AutoQuant exe 回溯拟合」与「codebuddy 里 python smalltools/_walk_forward.py」
结果完全一致。本模块把 bridge(month) 的逐窗口交易结果与原版 _records/selected_*.json 对齐。

两个测试：
- test_saved_full_ref_matches_records：快速护栏。复用 data/_wf_full_ref.json（桥接全量结果快照）
  与当前 _records 对比，逐窗口逐周期交易集合必须一致；数据缺失自动跳过。
- test_regen_bridge_matches_records：全量重跑护栏。默认跳过（全量 36 窗口滚动拟合耗时较长）；
  设环境变量 AQ_BRIDGE_REGEN=1 时执行完整 walk_forward 并与 _records 严格对比，
  同时把结果重写回 data/_wf_full_ref.json（等价原 _verify_bridge.py 无参运行），
  让快速护栏覆盖到最新窗口。
"""
import glob
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(os.path.abspath(os.path.dirname(__file__)))
AQ = HERE.parent
REC_DIR = AQ.parent / "smalltools" / "_records"
FULL_REF = AQ / "data" / "_wf_full_ref.json"

# AutoQuant 周期键 <-> smalltools 中文周期
PERIODS = [("ultra_short", "超短"), ("short", "短线"), ("mid", "中线"), ("long", "长线")]


def _load_refs():
    """读原版 _records 全部窗口记录 → {window_start: {period: 交易集合}}"""
    refs = {}
    for f in sorted(glob.glob(str(REC_DIR / "selected_*.json"))):
        with open(f, encoding="utf-8") as fp:
            r = json.load(fp)
        refs[r["window"][0]] = {
            p: {(t["code"], t["buy"], t["sell"], round(t["ret"], 4))
                for t in r.get("trades", {}).get(p, [])}
            for p in r.get("signals", {})
        }
    return refs


def _diff(res, refs):
    """逐窗口逐周期对比 bridge(拟合后 after) 与 原版记录。
    返回 (总组数, 一致组数, 失败明细[≤10], 未覆盖的新窗口数)。"""
    fails, n_total, n_match, uncovered = [], 0, 0, 0
    for rec in res["windows"]:
        ws = rec["window"][0]
        ref = refs.get(ws)
        if ref is None:
            fails.append("%s: 原版无记录" % ws)
            continue
        for key, period in PERIODS:
            a = {(t["code"], t["buy"], t["sell"], round(t["ret"], 4))
                 for t in rec["after"]["by_period"][key]}
            r = ref.get(period, set())
            n_total += 1
            n_match += 1 if a == r else 0
            if a != r:
                fails.append("%s %s: bridge %d vs 原版 %d" % (ws, period, len(a), len(r)))
    # _records 里比桥接结果更新的窗口（如正在进行的当月窗口）→ 提示刷新而非硬失败
    covered = {rec["window"][0] for rec in res["windows"]}
    uncovered = sum(1 for ws in refs if ws not in covered and ws > max(covered, default=""))
    return n_total, n_match, fails[:10], uncovered


@pytest.fixture(scope="module")
def refs():
    files = sorted(glob.glob(str(REC_DIR / "selected_*.json")))
    if not files:
        pytest.skip("smalltools/_records/selected_*.json 不存在")
    return _load_refs()


def test_saved_full_ref_matches_records(refs):
    """快速护栏：已保存的全量桥接快照 vs 当前 _records，必须逐窗口逐周期一致。"""
    if not FULL_REF.exists():
        pytest.skip("data/_wf_full_ref.json 缺失——运行 AQ_BRIDGE_REGEN=1 重新生成")
    with open(FULL_REF, encoding="utf-8") as f:
        res = json.load(f)
    assert res.get("meta", {}).get("step") == "month"
    n_total, n_match, fails, uncovered = _diff(res, refs)
    assert n_total > 0, "桥接快照没有任何可比窗口"
    assert not fails, (
        "桥接结果与原版不一致 %d/%d；明细(前10):\n%s\n"
        "若 _records 已被 codebuddy 重新拟合刷新，请运行 AQ_BRIDGE_REGEN=1 重生成快照。"
        % (n_match, n_total, "\n".join(fails))
    )
    if uncovered:
        # 记录里有比快照更新的窗口但快照本身一致 → 信息性提示（不失败）
        print("  提示: _records 存在 %d 个超出快照覆盖的新窗口，可运行 AQ_BRIDGE_REGEN=1 刷新快照" % uncovered)


def test_regen_bridge_matches_records(refs):
    """全量重跑桥接并严格对比（慢）；AQ_BRIDGE_REGEN=1 时执行，并把快照刷新到最新。"""
    if os.environ.get("AQ_BRIDGE_REGEN") != "1":
        pytest.skip("全量滚动拟合耗时较长；设置 AQ_BRIDGE_REGEN=1 才执行")
    if str(AQ) not in sys.path:
        sys.path.insert(0, str(AQ))
    import walk_forward as wf

    res = wf.run_walk_forward(step="month")
    assert "error" not in res, "walk_forward 返回错误: %s" % res.get("error")
    n_total, n_match, fails, _uncovered = _diff(res, refs)
    assert n_total > 0
    assert not fails, "重新生成的桥接结果与原版不一致 %d/%d:\n%s" % (
        n_match, n_total, "\n".join(fails))

    # 与 _verify_bridge.py 无参运行一致：结果落盘供 test_saved_full_ref 复用
    FULL_REF.parent.mkdir(parents=True, exist_ok=True)
    with open(FULL_REF, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
