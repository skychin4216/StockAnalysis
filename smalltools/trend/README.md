# `smalltools/trend` — 趋势与 wave 组合

入场模式、网格、成交率、组合回测

- 脚本数：**19**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `cycle_match.py` | 个股口诀：高位热门->短线(5d idx0)；低位冷门->长线(60d idx2)；否则中线(20d idx1) | `python smalltools/trend/cycle_match.py` |
| `trend_combo_bt.py` | 均线+MACD / 均线+ADX 组合验证（2026-11-23）—— 回答"这两个组合有没有用"。 | `python smalltools/trend/trend_combo_bt.py` |
| `trend_pattern_signal_bt.py` | 匹配趋势图（TrendPatternEngine.match）作为买/卖共振信号的有效性回测（2026-11-20）。 | `python smalltools/trend/trend_pattern_signal_bt.py` |
| `wave_allow_ab.py` | wave_allow 阈值 A/B 回测（2026-11-20）。 | `python smalltools/trend/wave_allow_ab.py` |
| `wave_closed_loop_bt.py` | Wave买卖闭环回测（2026-11-22）—— 用户正确口径：卖价>买价即成功。 | `python smalltools/trend/wave_closed_loop_bt.py` |
| `wave_combo_bt.py` | 六维 × 共振 × 波浪 三者结合回测（2026-11-25 用户口径）。 | `python smalltools/trend/wave_combo_bt.py` |
| `wave_diag_buy.py` | 诊断：回测里 B2(波谷抬高+六维) 到底买在波谷还是追高。 | `python smalltools/trend/wave_diag_buy.py` |
| `wave_e2e_bt.py` | Wave端到端回测（2026-11-22）—— 入场+ATR出场+成本+成交率 全链路。 | `python smalltools/trend/wave_e2e_bt.py` |
| `wave_entry_mode_bt.py` | Wave买入方式对比（2026-11-22）—— 解决低吸"逆向选择"。 | `python smalltools/trend/wave_entry_mode_bt.py` |
| `wave_fill_rate_bt.py` | Wave低吸挂单成交率回测（2026-11-22）—— 回测到实盘的最后一公里。 | `python smalltools/trend/wave_fill_rate_bt.py` |
| `wave_filter_multidim.py` | Wave多维度过滤器实验（2026-11-22）—— 用户要求：不止ATR/折价/共振，要用趋势/量能/板块位置。 | `python smalltools/trend/wave_filter_multidim.py` |
| `wave_grid_opt.py` | Wave闭环参数网格搜索（2026-11-22 v2 向量化）—— 目标：最大化闭环胜率。 | `python smalltools/trend/wave_grid_opt.py` |
| `wave_history_stats.py` | Wave特性历史统计（2026-11-22 任务5）—— 找"同一主力反复操作"的票。 | `python smalltools/trend/wave_history_stats.py` |
| `wave_peak_trough_core.py` | 用户定稿主战场回测：不分波谷方向，只用 | `python smalltools/trend/wave_peak_trough_core.py` |
| `wave_plan_fast.py` | 三方案快速回测（优化版）：只跑有意义的20组，六维预计算。 | `python smalltools/trend/wave_plan_fast.py` |
| `wave_point6_bt.py` | 六维波谷买点回测（2026-11-23）—— 对比旧逻辑(共振数)与新规则(六维波谷)。 | `python smalltools/trend/wave_point6_bt.py` |
| `wave_priority_bt.py` | wave_allow 特征票「主动优先」验证（2026-11-20）。 | `python smalltools/trend/wave_priority_bt.py` |
| `wave_raise_verify.py` | 无偏验证：用户口径「波谷抬高后买入是否赚钱」。 | `python smalltools/trend/wave_raise_verify.py` |
| `wave_trough_entry_bt.py` | 验证用户质疑：确定买在波谷是否一定赚钱。 | `python smalltools/trend/wave_trough_entry_bt.py` |
