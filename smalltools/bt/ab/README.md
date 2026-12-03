# `smalltools/ab` — A/B 对照回测

开关/参数改动的对照实验（单变量、证伪、回滚）

- 脚本数：**11**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `ab_fit_vs_default.py` | （无 docstring） | —（库模块） |
| `ab_fit_vs_default_select.py` | 选股层面 A/B：select_params 拟合 vs 代码默认 backtest_guangmo.PARAMS | —（库模块） |
| `algo_ab_bt.py` | 算法级 A/B：同一批走势样本，分别跑 持有 / 趋势跟随 / 倒金字塔减仓 / 只做T / 恐慌反弹 / 路由 / 空仓（2026-11-14）。 | `python smalltools/ab/algo_ab_bt.py` |
| `bugfix_ab_bt.py` | Bug 修复收益 A/B 对照回测（2026-11-20）。 | `python smalltools/ab/bugfix_ab_bt.py` |
| `compare_fit_export.py` | 对比「PC 端 K线拟合参数」与「APK 导出合并参数」→ 判定两者是否收敛 | `python smalltools/ab/compare_fit_export.py` |
| `long_node_ablation.py` | 长线四相链 · 节点消融递归回测（2026-11-29 用户口径）。 | `python smalltools/ab/long_node_ablation.py` |
| `loss_vs_quality_bt.py` | 亏损 vs 绩优 超跌反弹差异统计（2026-11-03，问题1 方案②） | `python smalltools/ab/loss_vs_quality_bt.py` |
| `mid_node_ablation.py` | 中线三态链 · 节点消融递归回测（2026-11-29 用户口径）。 | `python smalltools/ab/mid_node_ablation.py` |
| `phase_ablation.py` | 四相链节点消融（2026-11-01）。 | `python smalltools/ab/phase_ablation.py` |
| `resonance_hold_vs_t.py` | 指标共振「做T vs 持有」回测（2026-11-16 用户需求）。 | `python smalltools/ab/resonance_hold_vs_t.py` |
| `wave_turn_compare.py` | wave共振 × BB/OBV拐头 三方对比（2026-11-25 用户要求）。 | —（库模块） |
