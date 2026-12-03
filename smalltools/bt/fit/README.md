# `smalltools/fit` — 拟合与寻优

参数拟合、网格搜索、系数校准（结论落手册）

- 脚本数：**11**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `apply_fit_results.py` | 将 2026-08-26 四周期回溯的「按大盘状态拟合」结果写回 backtest_params.json sell_rules。 | —（库模块） |
| `drawdown_fit.py` | 兖矿能源 sh600188 回撤拟合（2020 起） | `python smalltools/fit/drawdown_fit.py` |
| `fit_driver.py` | 全量回溯拟合驱动（后台 detached 运行，小时级）： | —（库模块） |
| `fit_select_v2.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `merge_fit_export.py` | 自动合并 APK「📤 导出拟合」JSON 与现有 backtest_params.json → 合并版参数文件 | `python smalltools/fit/merge_fit_export.py` |
| `national_flow_fit.py` | 国家队/大基金持有进出 —— 回溯拟合（回答「按这个思路选到的股票，后期起飞的概率是多少」）。 | `python smalltools/fit/national_flow_fit.py` |
| `phase_gate_grid.py` | 四相闸门参数网格搜索（2026-11-01）。 | `python smalltools/fit/phase_gate_grid.py` |
| `recent3_fit.py` | 最近 3 个月选股回测 + 拟合（2026-11-07）。 | `python smalltools/fit/recent3_fit.py` |
| `response_fit.py` | 盘面应对 & 放量企稳二次确认 —— 1年/3年回溯拟合（2026-09-06）。 | `python smalltools/fit/response_fit.py` |
| `tech_signal_weight_fit.py` | tech_signal_weight_fit.py —— 「指标」页 7 信号权重拟合（2026-11-06） | `python smalltools/fit/tech_signal_weight_fit.py` |
| `wave_group_fit.py` | Wave分组参数拟合（2026-11-22）—— 每个走势组/板块组拟合专属最佳参数。 | `python smalltools/fit/wave_group_fit.py` |
