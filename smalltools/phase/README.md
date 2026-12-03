# `smalltools/phase` — 四相五层链

A/B/C/D/E 五相核心、相位因子、轮次闸门与归因（PC 单一事实源）

- 脚本数：**14**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `phase4_bt.py` | 四阶段识别器回测（2026-11-22）—— 验证按阶段操作的收益。 | `python smalltools/phase/phase4_bt.py` |
| `phase4_detector.py` | 主力四阶段识别器（2026-11-22）—— 按《主力四阶段研判手册》多维度共振判定。 | `python smalltools/phase/phase4_detector.py` |
| `phase4_indicators.py` | 主力四阶段专用指标（2026-11-22）—— 按《主力四阶段研判手册》统一口径。 | —（库模块） |
| `phase_c_tune.py` | 四相 C 相旋钮寻优（2026-11-04）。 | `python smalltools/phase/phase_c_tune.py` |
| `phase_chain_bt.py` | 四相链 vs 三态链 前向收益对比（2026-11-01）。 | `python smalltools/phase/phase_chain_bt.py` |
| `phase_coef_bt.py` | 四相（regime + 板块扩散）排序有效性回测（2026-11-01）。 | `python smalltools/phase/phase_coef_bt.py` |
| `phase_core.py` | 四相选股核心（Phase A/B/C/D）—— P0~P5 的算法侧单一事实源（2026-11-01）。 | —（库模块） |
| `phase_early_attr.py` | 早期候选池差异诊断（四相 B 相 vs 三态最开始的入选名单）。 | `python smalltools/phase/phase_early_attr.py` |
| `phase_factor_bt.py` | 四相 C 相「经验因子 + 龙头启动」增益对照回测（2026-11-01）。 | `python smalltools/phase/phase_factor_bt.py` |
| `phase_factors.py` | 四相链 C 相的「经验因子适配层」—— 把三态 链积累的经验变成可乘的分数（2026-11-01）。 | —（库模块） |
| `phase_gate_bt.py` | 四相「轮次闸门」回测：大盘 + 科创50 → 板块 → 个股（2026-11-01）。 | `python smalltools/phase/phase_gate_bt.py` |
| `phase_loser_mine.py` | 四相链「选错/亏钱票」专属特点挖掘（2026-11-02）。 | `python smalltools/phase/phase_loser_mine.py` |
| `phase_registry.py` | 四相五层：节点归相表（2026-11-01）。 | `python smalltools/phase/phase_registry.py` |
| `phase_tp_sl_bt.py` | 四相 vs 三态「弹了就跑」退出纪律回测（2026-11-03）。 | `python smalltools/phase/phase_tp_sl_bt.py` |
