# -*- coding: utf-8 -*-
"""把 WBO 短线主战场链 2008 起完整回测结果落盘到手册 §143 + SCRIPTS.md。

用法：python smalltools/report/short_bt2008_report.py

⚠ 幂等：§143 章节用 `_docsec.replace_section` 整体替换（重跑不会追加重复章节）。
"""
import io
import json
import os
import statistics
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from workbench import docsec as DS 

WBO = os.path.join(ROOT, "data", "_wbo_short_bt2008.json")
OLD = os.path.join(ROOT, "data", "_stats", "dag_vs_phase_bt.json")
DOC = os.path.join(ROOT, "docs", "量化统计与算法手册.md")
SCRIPTS = os.path.join(ROOT, "smalltools", "SCRIPTS.md")
OUT = os.path.join(ROOT, "data", "_stats", "short_bt2008_summary.json")

SEC_HEAD = "## §143 当前生产短线链（WBO）2008 起完整回测（2026-11-29）"


def load(p):
    return json.load(io.open(p, encoding="utf-8"))


def main():
    wbo = load(WBO)
    m = wbo["meta"]
    s = wbo["summary"]
    rows = wbo["rows"]

    # 汇总表
    sum_lines = []
    for k in ["fwd1", "fwd5", "fwd10", "fwd20"]:
        v = s[k]
        sum_lines.append("| %s | %d | %.1f%% | %+.2f%% | %+.2f%% | %s | %.2f (%d轮) |" % (
            k, v["n"], v.get("win", 0) * 100, v.get("avg", 0), v.get("med", 0),
            v.get("pf"), v["nav"][-1] if v["nav"] else 1, v.get("nav_anchors", 0)))

    # 分年 fwd20
    year_lines = []
    for y, v in sorted(wbo["by_year"].items()):
        year_lines.append("| %s | %d | %d | %.1f%% | %+.2f%% | %s |" % (
            y, v.get("n_anchors", 0), v.get("n", 0), v.get("win", 0) * 100,
            v.get("avg", 0), v.get("pf")))

    # 收益集中度（前10%贡献）
    conc_lines = []
    conc = {}
    for k in ["fwd1", "fwd5", "fwd10", "fwd20"]:
        vals = sorted([r[k] for r in rows if r.get(k) is not None], reverse=True)
        if not vals:
            continue
        top = vals[:max(1, len(vals) // 10)]
        pos = sum(x for x in vals if x > 0)
        share = (sum(top) / pos * 100) if pos else 0
        conc[k] = {"avg": statistics.mean(vals), "med": statistics.median(vals),
                   "top_mean": statistics.mean(top), "share": share}
        conc_lines.append("| %s | %+.2f%% | %+.2f%% | %+.2f%% | %.0f%% |" % (
            k, statistics.mean(vals), statistics.median(vals),
            statistics.mean(top), share))

    c20 = conc.get("fwd20", {})
    f20 = s["fwd20"]

    # 分年 fwd20 极值（好年/差年）
    yrs = sorted(wbo["by_year"].items())
    good_years = sorted(yrs, key=lambda kv: -kv[1].get("avg", 0))[:3]
    bad_years = sorted(yrs, key=lambda kv: kv[1].get("avg", 0))[:3]
    gtxt = "、".join("%s %+.1f%%" % (y, v.get("avg", 0)) for y, v in good_years)
    btxt = "、".join("%s %+.1f%%" % (y, v.get("avg", 0)) for y, v in bad_years)

    # 历史对照（2008起三态 vs 四相，fwd5，见手册 §32）
    old_lines = []
    if os.path.exists(OLD):
        old = load(OLD)
        sh = old.get("periods", {}).get("short", {})
        for chain in ["state3", "phase"]:
            v = sh.get(chain, {})
            if v:
                # 注意：dag_vs_phase_bt.json 的 open_rate / win_rate 已经是百分数，不要再乘 100
                old_lines.append("| %s | %.1f%% | %d | %.1f%% | %+.2f%% | %s | %s |" % (
                    v.get("chain", chain), v.get("open_rate", 0), v.get("n", 0),
                    v.get("win_rate", 0), v.get("mean", 0),
                    v.get("pl_ratio"), v.get("nav", "—")))

    # 机器可读
    summary = {
        "name": "短线链2008起完整回测汇总",
        "cmd": wbo["cmd"],
        "n_anchors": m["n_anchors"], "n_orders": m["n_orders"],
        "cost_side_pct": m["cost_side_pct"], "buy": m["buy"], "sell": m["sell"],
        "source": m["source"], "sanitize": m.get("sanitize"),
        "wbo_summary": {k: {kk: vv for kk, vv in v.items() if kk != "nav"} for k, v in s.items()},
        "wbo_nav_final": {k: v["nav"][-1] if v["nav"] else None for k, v in s.items()},
        "wbo_by_year": wbo["by_year"],
        "concentration": conc,
        "conclusion": "见 docs/量化统计与算法手册.md §143",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    md = """
{SEC_HEAD}

### 143.1 测的是什么（别跑错链）
2026-11-26 起短线生产链已删除三态，改为 **WBO 主战场**（`AutoQuant/usecase_screen.py:304-308`
→ `_wbo_short.scan_short()`：波谷 + BB/OBV 谷拐上买，波峰 + 峰拐下卖；APK 镜像 `WaveMainBattleNode.kt`）。
本轮回测的是**当前生产 WBO 链**，不是历史三态链（三态对照见 §32 与本节 143.4）。

### 143.2 口径
- 锚点：每月最后交易日，2008-01 起共 **{na} 个**；逐锚点调 `scan_short(asof=锚点)`（最多 5 只/轮）。
- 无未来函数：只喂锚点及之前 snaps；性能优化裁剪到最近 140 根（已验证与全量结果一致）。
- **数据源已根治（2026-11-30，见 §146）**：store 里的历史脏段来自「腾讯 qfq 接口自带假跳变」
  + 「分段拼接」，已用**不复权 raw + 东财送转记录**重建全池（src=tencent_raw_qcf）→
  极端跳变 19→1（唯一一处是真实重组复牌）、负收盘 0、high<low 0。
  本节数字为**重建后重跑**的结果（旧数据下的 820 笔/胜 51.4%/均 +3.05%/PF 1.587 已作废）。
  ⚠ 消费端清洗降级为兜底：`load_store()` 默认清洗（`_kline_clean`），`KLINE_CLEAN=0` 可关。
- 买入 = 锚点**次日开盘**；卖出 = 持有 N 日收盘；成本单边 0.2%（往返 0.4%）。
- 净值 = 按锚点等权组合复利（每轮资金均分给当轮 picks），**不是逐笔全仓滚** → 净值会显著高于
  事件驱动口径（§145 的逐日 mark-to-market），两者**不可直接比大小**，只比方向。

### 143.3 全量结果（{no} 笔订单）
| 持有 | n | 胜率 | 均收益 | 中位 | PF | 组合净值 |
|---|---|---|---|---|---|---|
{sum_lines}

收益集中度（关键：**收益靠少数大赢家**）：

| 持有 | 全样本均 | 中位 | 前10%均 | 前10%占正收益 |
|---|---|---|---|---|
{conc_lines}

→ fwd20 前 10% 的交易均 **{top_mean}**，贡献了 **{share}** 的正收益；中位仅 **{med}**。典型右侧动量：
"大多数票小赚小亏，少数大牛撑起净值"。**胜率 {win}% 不代表一半赚钱**，靠的是盈亏比（PF {pf}）。

分年（fwd20）：
| 年 | 锚点 | 笔数 | 胜率 | 均收益 | PF |
|---|---|---|---|---|---|
{year_lines}

→ 大年（{gtxt}）撑起净值；熊市年（{btxt}）亏钱。
**没有年度择时闸**是本链最大暴露（与项目"科创50 空头不开仓"口径冲突，见手册 §31）。

### 143.4 与历史三态/四相对照（手册 §32 底座）
`data/_stats/dag_vs_phase_bt.json`（2008-01~2026-10，226 锚点，fwd5，无成本口径）：

| 链 | 开仓率 | 笔数 | 胜率 | 均收益 | 盈亏比 | 净值 |
|---|---|---|---|---|---|---|
{old_lines}

注意：`phase_chain_bt.py --only state3` 当前内部节点已改走 `wbo_scan`（38s/锚点，未裁剪 snaps），
**不再是纯三态链**，重跑 2008 全量需 2.4 小时且与本链同源，故不重复跑；用 §32 消毒后的历史底座对照。
口径差异：历史三态是 t 收盘→t+N 收盘（无成本、无次开），WBO 是次开买+往返成本，
**不可直接横减**；只看方向。

### 143.5 数据口径与限制
- 2008 起 kline_store 仅 162 只覆盖（清洗后），2008~2009 锚点池子小，代表性有限。
- 每月最后交易日锚点，样本非独立（同票多轮、市场普涨期集中开仓），胜率偏乐观。
- 未做 walk-forward 参数滚动；WBO 参数（BB/OBV/振幅闸）是 2026-11-26 定稿值，回测含参数选择偏差。
- **本节是"死拿 N 日"口径**，不反映实盘持仓管理；实盘对照见 §145（每日盯盘卖出 + 大盘闸）。

### 143.6 复现命令
```bash
python smalltools/wbo/wbo_short_bt2008.py --anchor month --start 2008-01-01
python smalltools/report/short_bt2008_report.py
# 历史三态/四相对照见 data/_stats/dag_vs_phase_bt.json（§32 底座，勿用 _phase_chain_bt --only state3 重跑，现已同源 WBO）
```
机器可读：`data/_wbo_short_bt2008.json`（汇总+逐笔）、`data/_wbo_short_bt2008.jsonl`（逐笔明细）、
`data/_stats/short_bt2008_summary.json`（汇总）。
""".format(
        SEC_HEAD=SEC_HEAD,
        na=m["n_anchors"], no=m["n_orders"],
        sum_lines="\n".join(sum_lines), year_lines="\n".join(year_lines),
        conc_lines="\n".join(conc_lines),
        old_lines="\n".join(old_lines) if old_lines else "| （三态对照未生成） | - | - | - | - | - | - |",
        top_mean="%+.2f%%" % c20.get("top_mean", 0),
        share="%.0f%%" % c20.get("share", 0),
        med="%+.2f%%" % c20.get("med", 0),
        win="%.1f" % (f20.get("win", 0) * 100),
        pf=f20.get("pf"),
        gtxt=gtxt, btxt=btxt,
    )
    act = DS.replace_section(DOC, SEC_HEAD, md)

    scr = """
## wbo_short_bt2008.py（生产短线链 2008 起完整回测，2026-11-29）

- 测当前生产 WBO 链（`_wbo_short.scan_short`），非历史三态链；月锚点 2008 起，逐锚点 asof 扫描。
- 无未来函数 + `sanitize_snaps` 消毒 + **`_kline_clean.clean_snaps` 剔复权脏段** + 次开买/持有N日收盘 + 单边0.2%成本。
- 净值按锚点等权组合（非逐笔全仓滚），故净值高于事件驱动口径（§145），两者只比方向。
- 报告脚本 `short_bt2008_report.py` 幂等写 §143（重跑替换不追加）。
"""
    DS.replace_block(SCRIPTS, "## wbo_short_bt2008.py（生产短线链 2008 起完整回测，2026-11-29）", scr)

    DS.set_doc_head(DOC,
                    "> 最近更新：2026-11-29（§143",
                    "> 最近更新：2026-11-29（§145 短线事件驱动回测：每日盯盘卖出+大盘闸；§143")
    print("§143 %s；锚点=%d 订单=%d" % (act, m["n_anchors"], m["n_orders"]))
    for k in ["fwd5", "fwd20"]:
        v = s[k]
        print("  %s n=%d 胜%.1f%% 均%+.2f%% PF=%s 净值%.2f" % (
            k, v["n"], v.get("win", 0) * 100, v.get("avg", 0), v.get("pf"),
            v["nav"][-1] if v["nav"] else 1))


if __name__ == "__main__":
    main()
