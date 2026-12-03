# -*- coding: utf-8 -*-
"""阶段4：中军归因报告落盘（追加到 docs/量化统计与算法手册.md §141 + SCRIPTS.md）。

用法：python smalltools/midcore_report.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import io
import json
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import Counter

ROOT = _ROOT
STATS = os.path.join(ROOT, "data", "stats", "midcore_attribution.json")
FEATS = os.path.join(ROOT, "data", "_midcore_features.jsonl")
DOC = os.path.join(ROOT, "docs", "量化统计与算法手册.md")
SCRIPTS = os.path.join(ROOT, "smalltools", "SCRIPTS.md")


def load_json(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def cmp_med(rows, field, which="leader_med"):
    for r in rows:
        if r["field"] == field:
            return r[which]
    return None


def main():
    st = load_json(STATS)
    feats = [json.loads(l) for l in io.open(FEATS, encoding="utf-8")]
    leaders = [r for r in feats if r["is_leader"] and r.get("fwd20") is not None]

    # 样例板块命中情况
    samples = ["贵金属", "黄金", "机器人", "印制电路板", "传媒", "视频媒体", "农产品加工", "小金属", "元件"]
    sample_lines = []
    for b in samples:
        rs = [r for r in leaders if r["board"] == b]
        if not rs:
            continue
        by_name = Counter(r["name"] for r in rs)
        top = ", ".join("%s×%d" % (n, c) for n, c in by_name.most_common(4))
        sample_lines.append("| %s | %d | %s |" % (b, len(rs), top))

    cmp_lines = []
    for r in st["compare"]:
        if r["field"] in ("seg_ret", "fwd20"):
            continue
        cmp_lines.append("| %s | %s | %s |" % (r["field"], r["leader_med"], r["other_med"]))

    bucket_lines = []
    for r in st["buckets"]:
        if r["field"] not in ("pre20", "roe", "pos60"):
            continue
        bucket_lines.append("| %s | %s | %d | %+.2f%% | %.1f%% |" % (
            r["field"], r["bucket"], r["n"], r["fwd20_med"] * 100, r["fwd20_win"] * 100))

    seg_ret_l = cmp_med(st["compare"], "seg_ret", "leader_med")
    seg_ret_o = cmp_med(st["compare"], "seg_ret", "other_med")
    fwd_l = cmp_med(st["compare"], "fwd20", "leader_med")
    fwd_o = cmp_med(st["compare"], "fwd20", "other_med")
    n_all = st["n"]
    n_l = st["n_leaders"]

    md = """
## §141 中军识别与机构共识特征归因（2024 起板块启动段，2026-11-29）

### 141.1 任务与口径
用户问题：板块启动时**一直领头拉动**的那只票是谁？跨题材/价值，2024 起，先找连涨票再看信号特征。
`smalltools/midcore_index.py` → `midcore_detect.py` → `midcore_profile.py` → `midcore_report.py`：
1. 板块宇宙 = `_board_members.json` 的 496 个题材+行业板块；**板块指数用成分股等权合成**（`_sector_flow_hist.json` 只有 2026-05 起 120 日，覆盖不到 2024）。
2. 启动段 = 合成 nav 的 20 日涨幅 ≥25% 且创 60 日新高，40 日去重 → **830 个启动段**。
3. 中军判据（用户口径，**不设市值/机构/游资门槛，游资连板一视同仁**）：段内收益前 3 + 上涨天数 ≥55% + 最大单日涨幅 ≤ 段内总涨幅 50%（剔一日游）+ 段内最大回撤 <15%（剔脉冲后崩塌）。
   · 早期用"每日收益居前1/3≥60%"，普涨板块里领涨票也轮动休整 → 贵金属/机器人 0 中军；改用"上涨占比+脉冲贡献"后原197只里93%通过，已修正。
4. 段后 1/5/20 日收益**只作验证标签**，不进判据（无未来函数）。

### 141.2 样本与样例板块命中
全市场 **{n_all} 个评估候选 / {n_l} 个中军样本**（2024-01 ~ 2026-11，702 交易日）。用户举例板块命中：

| 板块 | 中军段数 | 高频领涨票 |
|---|---|---|
{sample_lines}

代表：贵金属 **赤峰黄金 2024-03-07 段**当选（同期晓程/招金弹性大但脉冲特征被剔）；PCB 2024-08 段生益电子(+56.8%/持续0.45/回撤13.1%)、2025-05 段胜宏科技(+54.9%)；传媒 2024-08 值得买(+75.3%)、2025-12 蓝色光标(+136.1%)；机器人 2024-08 绿的谐波(+48.2%)、埃斯顿；小金属 2024-08 浩通科技/盛和资源/中国稀土；农产品 2026-07 金健米业(+112.1%/fwd20+26.1%)。
→ **印象里的赤峰黄金确实是贵金属段中军，但 2024 两段弹性第一是招金/晓程**，判据按"一直向上"选中赤峰而非一日游脉冲票，符合用户"如果其他票趋势更好就用其他票"的口径。

### 141.3 核心发现：启动前信号特征几乎无区分度
leader vs 非 leader（同板块同段对照）的**启动前**特征中位数：

| 特征 | 中军 | 对照 |
|---|---|---|
{cmp_lines}

**结论（反直觉）**：中军在启动前的涨幅/波动/量比/均线粘合/ROE/营收与前 20/60/120 日**几乎无差异**（差距 <2pp），而段内收益差异巨大（{seg_ret_l} vs {seg_ret_o}）。→ **"机构统一选中它"不是启动前可观测的选股信号，只能在启动段中被确认**。这与 §127（指数反弹段领涨率仅31.4%、领涨中军涨幅适中+位置略低）互为印证：中军不是事前挑出来的，是事后识别的。

### 141.4 中军确认后：启动前位置决定段后收益（可操作）
leader 组内按启动前特征三分位的**前向 20 日**收益：

| 特征 | 档 | n | fwd20 中位 | 胜率 |
|---|---|---|---|---|
{bucket_lines}

- **启动前 20 日涨幅越低，段后越好**：低档 +0.29%/胜 51.1% → 高档 −3.96%/胜 41.1%（单调）。**追已经涨过的中军 = 亏**。
- **ROE 高档 fwd20 −3.41%/胜 38.6%**，低档 +0.03%/胜 50.2%：高 ROE 白马在启动段后反而最弱（或已充分定价）。
- pos60 高档（启动前已近 60 日高）−2.55%/胜 43.2%，低档 −1.63%：同样支持"不追高"。
- 全体中军 fwd20 中位 {fwd_l} vs 对照 {fwd_o}：中军确认后整体也仅略优于对照，**确认后追买的期望仍偏负 → 中军名单的价值在"识别主线/板块地位"，不在"买了就赚"**。

### 141.5 数据口径与限制
- 板块成分映射 `_board_members.json` 是当前快照，2024 成分按 2026 名单回测 → 有幸存者偏差（已退市/改名的票不在内）。
- 机构持仓历史 `_holder_hist.json` 仅 88 只（举例的芒果/金健/中京/赤峰全不在内），`_inst_holdings.json` 仅近 3 期 → **"机构共识"用行为特征代理，无法直接验证持仓**。
- 基本面 `_em_perf_hist.json` 39 期 2017 起，每期 363~711 只，非全池；金健米业/机器人 K 线仅 2025-04 起（扩池晚），覆盖不到 2024。
- 板块合成为**等权**（非市值加权），小盘票权重被放大；换市值加权需另跑 A/B。
- 830 启动段中很多是同一板块的连续行情（40 日去重后仍可能重叠），样本非独立，胜率区间偏乐观。

### 141.6 复现命令
```bash
python smalltools/midcore_index.py
python smalltools/midcore_detect.py
python smalltools/midcore_profile.py
python smalltools/midcore_report.py
```
机器可读：`data/stats/midcore_attribution.json`；逐样本：`data/_midcore_board_index.json`、`data/_midcore_leaders.jsonl`、`data/_midcore_features.jsonl`。
""".format(
        n_all=n_all, n_l=n_l,
        sample_lines="\n".join(sample_lines),
        cmp_lines="\n".join(cmp_lines),
        bucket_lines="\n".join(bucket_lines),
        seg_ret_l=seg_ret_l, seg_ret_o=seg_ret_o, fwd_l=fwd_l, fwd_o=fwd_o,
    )

    with io.open(DOC, "a", encoding="utf-8") as f:
        f.write(md)

    scripts_md = """
## _midcore_{{index,detect,profile,report}}.py（中军识别与归因，2026-11-29）

- 四阶段流水线：`midcore_index.py`（496板块从 kline_store 等权合成指数，2024起702日）→ `midcore_detect.py`（830启动段 + 段内持续领涨票，剔一日游/脉冲崩塌）→ `midcore_profile.py`（启动前行为+财务特征归因）→ `midcore_report.py`（落手册 §141）。
- 判据：段内收益前3 + 上涨天数≥55% + 最大单日涨幅≤总涨幅50% + 段内最大回撤<15%；**不设市值/机构门槛**，段后收益只做验证标签。
- 产出：`data/_midcore_board_index.json` / `data/_midcore_leaders.jsonl` / `data/_midcore_features.jsonl` / `data/stats/midcore_attribution.json`。
- 实测：{n_all} 候选 / {n_l} 中军；核心结论=启动前特征无区分度（机构共识事后确认），启动前20日涨幅低档段后+0.29%/胜51% vs 高档−3.96%/胜41% → 不追高。
""".format(n_all=n_all, n_l=n_l)
    with io.open(SCRIPTS, "a", encoding="utf-8") as f:
        f.write(scripts_md)

    # 更新顶部"最近更新"
    with io.open(DOC, encoding="utf-8") as f:
        content = f.read()
    old = "> 最近更新：2026-11-29（§140"
    new = "> 最近更新：2026-11-29（§141 中军识别与机构共识归因：2024起830启动段/1505中军，启动前特征无区分度、启动前20日涨幅低档段后更优；§140"
    if old in content and "§141 中军识别与机构共识归因" not in content.split("\n")[6]:
        content = content.replace(old, new, 1)
        with io.open(DOC, "w", encoding="utf-8", newline="") as f:
            f.write(content)
    print("报告已追加 §141 至", DOC)
    print("样本 n=%d 中军=%d 代表板块=%d" % (n_all, n_l, len(sample_lines)))


if __name__ == "__main__":
    main()
