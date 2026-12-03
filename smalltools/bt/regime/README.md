# `smalltools/regime` — 大盘与周期

牛熊/周期/风格/板块轮动的分档回测

- 脚本数：**14**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `amp_regime_env_bt.py` | 大盘环境分桶：用上证/沪深300/深成指 t..t+20 收益 分 牛(>5%)/震/熊(<-5%) | `python smalltools/regime/amp_regime_env_bt.py` |
| `amp_regime_wf_bt.py` | （无 docstring） | `python smalltools/regime/amp_regime_wf_bt.py` |
| `bear_sector_bt.py` | 熊市超跌反弹「板块 + 形态 + 深度」统计（2026-11-03，用户需求：数据驱动，不拍脑袋）。 | `python smalltools/regime/bear_sector_bt.py` |
| `cycle_regime_bt.py` | 周期性 × 指数 regime 叠加回测（2026-10-31，回答用户两个问题）。 | `python smalltools/regime/cycle_regime_bt.py` |
| `cycle_stats.py` | 周期股实证统计（2026-09-25 新增） | `python smalltools/regime/cycle_stats.py` |
| `fed_cycle_bt.py` | 美元加息周期 → 美股 / A 股 分阶段统计 + 绘图（2026-11-04） | `python smalltools/regime/fed_cycle_bt.py` |
| `fourier_cycle.py` | 傅里叶（谱分析 + 谐波外推）能不能预测趋势？—— 实证检验（2026-10-30）。 | `python smalltools/regime/fourier_cycle.py` |
| `full_cycle_backtest.py` | 多周期完整回溯 + 大盘状态矩阵拟合（无未来函数）。 | `python smalltools/regime/full_cycle_backtest.py` |
| `obv_sector_bt.py` | 真实 OBV 谷拐买/峰拐卖 按板块分类回测（2026-11-28 用户质疑后）。 | `python smalltools/regime/obv_sector_bt.py` |
| `sector_flow_bt.py` | 板块资金流强度 → 未来收益 横截面回测（2026-11-08 新增）。 | `python smalltools/regime/sector_flow_bt.py` |
| `sector_forecast.py` | 主题板块位置回溯 + 未来收益预测（2026-11-04） | `python smalltools/regime/sector_forecast.py` |
| `sector_rotation_bt.py` | 板块轮动分析：周五(11-27)强势板块 + 低位板块（2026-11-28 用户任务2）。 | `python smalltools/regime/sector_rotation_bt.py` |
| `sector_rotation_gate_bt.py` | 板块轮动闸门（2026-11-22）—— 验证用户"大盘>板块>个股"。 | `python smalltools/regime/sector_rotation_gate_bt.py` |
| `ssa_regime_bt.py` | SSA(trend+cycle) 判 regime：趋势段持股 vs 震荡段做T —— 实证（2026-10-30）。 | `python smalltools/regime/ssa_regime_bt.py` |
