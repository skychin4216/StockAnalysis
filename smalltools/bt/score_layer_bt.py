# -*- coding: utf-8 -*-
"""
题材/产业链打分校准（③ 上线前定论）+ 权重敏感性扫描。

方法：
- 复用 _agent_score_layer 的离线打分（启发式镜像，无 LLM、无未来函数）；
  对每个历史交易日 t，用「截至 t 的 K 线」给全市场每只票算各维度分(bd, 0-10)，
  对齐 Agent 2 的 totalScore/100 量纲（bd 加权求和/10*100）与 ≥40 准入阈值。
- 权重敏感性：bd 只算一次，再用多套权重重算 norm，比较 passed(≥40) vs not(<40)
  的前向 20 日收益差。回答「隐形 BOM 冠军(hidden_champion)加分会不会更好」。
- 注：本离线镜像是【主题盲目】的——它给所有上游材料/化工/矿名高分，不论是否有
  真实下游涨价题材。这正是此前 passed-not=-5.17% 的根因（主题盲导致噪音）。
  Agent 2(LLM) 是主题感知的({today_hot_sectors})，属不同物种，需线上累积验证。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from bisect import bisect_left

sys.path.insert(0, os.path.dirname(__file__))
from bt.regime.full_cycle_backtest import load_cache          # 复用缓存加载
from ai import agent_score_layer as sl # 复用离线打分原语

STEP = 8                            # 信号采样步长（交易日）
IDX0 = 250                          # 预热
FWD = 20                            # 前向收益窗口（交易日）
THRESH = 40                         # 对齐 Agent 2 准入阈值（归一 0-100）

# 多套权重配置：回答「隐形 BOM 冠军加分会不会更好」
WEIGHT_CONFIGS = {
    "current":        {"shovel": .30, "hidden_champion": .25, "moat": .15, "earnings": .15, "mainforce": .15},
    "boost_hidden":   {"shovel": .20, "hidden_champion": .40, "moat": .10, "earnings": .20, "mainforce": .10},
    "boost_earn_hid": {"shovel": .15, "hidden_champion": .35, "moat": .10, "earnings": .25, "mainforce": .15},
}


def bd_asof(cache, code, date):
    """用截至 date 的 K 线算各维度分(0-10)，返回 dict；防未来函数。"""
    snaps_all = cache.get(code, {}).get("snaps")
    if not snaps_all:
        return None
    dates = [s["date"] for s in snaps_all]
    j = bisect_left(dates, date)
    if j < 120:
        return None
    snaps = snaps_all[:j]                            # 仅用截至 date 的数据
    name = cache[code].get("name", code)
    ind = cache[code].get("industry", "") or ""
    feat = sl._feat_summary(snaps)
    stage = sl._mainforce_stage(snaps)
    info = dict(name=name, industry=ind, feat=feat, _stage=stage)
    bd = {}
    for dim in sl.DIMENSIONS:
        sc, _ = sl._heuristic("", info, dim)         # 启发式镜像（theme 无关）
        bd[dim] = sc
    return bd


def norm_of(bd, w):
    return sum(bd[d] * w[d] for d in w) / 10.0 * 100.0


def main():
    cache = load_cache()
    all_codes = list(cache.keys())
    code_dates = {c: [s["date"] for s in cache[c]["snaps"]] for c in all_codes}
    all_dates = sorted({d for c in all_codes for d in code_dates[c]})
    sample_dates = all_dates[IDX0::STEP]

    rows = []   # (bd, fwd)
    for di, date in enumerate(sample_dates):
        for code in all_codes:
            ds = code_dates[code]
            j = bisect_left(ds, date)
            if j < 120:
                continue
            bd = bd_asof(cache, code, date)
            if bd is None:
                continue
            fwd = sl._fwd_return(cache[code]["snaps"], date, FWD)
            if fwd is None:
                continue
            rows.append((bd, fwd))
        if di % 40 == 0:
            print(f"  .. {date} 样本 {len(rows)}", flush=True)

    if not rows:
        print("无样本")
        return
    print(f"\n===== 权重敏感性（前向 {FWD} 日，样本 {len(rows)}，阈值 {THRESH}）=====")
    for cname, w in WEIGHT_CONFIGS.items():
        passed = [fwd for bd, fwd in rows if norm_of(bd, w) >= THRESH]
        notp = [fwd for bd, fwd in rows if norm_of(bd, w) < THRESH]
        mp = sum(passed) / len(passed) if passed else 0.0
        mn = sum(notp) / len(notp) if notp else 0.0
        # 五分位
        norms = sorted(norm_of(bd, w) for bd, _ in rows)
        q = [norms[int(len(norms) * p)] for p in (0.2, 0.4, 0.6, 0.8)]
        q5 = [fwd for bd, fwd in rows if norm_of(bd, w) > q[3]]
        win = [fwd for bd, fwd in rows if norm_of(bd, w) <= q[0]]
        mq5 = sum(q5) / len(q5) if q5 else 0.0
        mw = sum(win) / len(win) if win else 0.0
        print(f"\n[{cname}]")
        print(f"  passed(≥{THRESH}) n={len(passed):>6} 均值={mp:+.2f}%   not n={len(notp):>6} 均值={mn:+.2f}%   差={mp - mn:+.2f}%")
        print(f"  Q1(最低) 均值={mw:+.2f}%   Q5(最高) 均值={mq5:+.2f}%   差={mq5 - mw:+.2f}%")


if __name__ == "__main__":
    main()
