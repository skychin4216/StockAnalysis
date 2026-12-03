# `smalltools/wave` — Wave 形态体系

洗盘/拉升形态、信号分级、ATR 出场、战况推演

- 脚本数：**14**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `wave_alert_export.py` | 导出 wave 高胜率信号提醒给 APK（2026-11-23 用户要求同步分级到 APK）。 | `python smalltools/wave/wave_alert_export.py` |
| `wave_atr_exit.py` | Wave ATR自适应止盈/止损 + 动态仓位（2026-11-23 用户要求）。 | `python smalltools/wave/wave_atr_exit.py` |
| `wave_boost.py` | Wave历史高分票加权（2026-11-22 任务4）—— 用 wave_history_stats.json 给选股打分。 | `python smalltools/wave/wave_boost.py` |
| `wave_fractal_bt.py` | 波谷形态三方案对照回测（2026-11-25）。 | `python smalltools/wave/wave_fractal_bt.py` |
| `wave_group_profile.py` | Wave分组参数系统（2026-11-22）—— 先定走势/板块，再加载对应参数。 | `python smalltools/wave/wave_group_profile.py` |
| `wave_main_battle.py` | 主战场判定（单一事实源，2026-11-25）：波谷+谷拐上买 / 波峰+峰拐下卖。 | —（库模块） |
| `wave_plan_bt.py` | 最终方案回测（2026-11-25）：性能优化版 + 六维放宽 + C短线/B中长线组合。 | `python smalltools/wave/wave_plan_bt.py` |
| `wave_point6.py` | Wave 六维波谷买点 / 波峰卖点（2026-11-23 重写）—— 严格按《波段高低点识别手册》。 | `python smalltools/wave/wave_point6.py` |
| `wave_regime_gate_bt.py` | 大盘闸门对wave盈亏比的影响（2026-11-22）—— 验证PDF"三天不新低"能否提高盈亏比。 | `python smalltools/wave/wave_regime_gate_bt.py` |
| `wave_sector_atr_fit.py` | 板块参数拟合（ATR版）—— 用户要求：提高盈亏比，用ATR止盈止损重跑。 | `python smalltools/wave/wave_sector_atr_fit.py` |
| `wave_sector_fit.py` | Wave板块级参数拟合（2026-11-22）—— 煤炭/银行/半导体等各自最优参数。 | `python smalltools/wave/wave_sector_fit.py` |
| `wave_signal_grade.py` | Wave 信号质量分级 + 加仓提醒（2026-11-23 用户要求）。 | `python smalltools/wave/wave_signal_grade.py` |
| `wave_system_bt.py` | 波浪系统回测（2026-11-25 用户定稿口径）—— 六维 × 共振 × 波浪 三者叠加。 | `python smalltools/wave/wave_system_bt.py` |
| `wave_trough_bt.py` | 波浪理论回测（2026-11-25 用户新定义）。 | `python smalltools/wave/wave_trough_bt.py` |
