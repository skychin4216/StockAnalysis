# `smalltools/signals` — 技术信号与因子

形态、量价、OBV、背离、session、风格、信号台账

- 脚本数：**26**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `abc_wave.py` | ABC 浪识别（2026-11-20）—— 基于 ZigZag 摆动点的波段划分 + 买卖点。 | `python smalltools/signals/abc_wave.py` |
| `archetype_signal.py` | 分类专属信号引擎（2026-11-21 大任务阶段3）—— 每类用不同指标体系，非只调阈值。 | `python smalltools/signals/archetype_signal.py` |
| `bb_pick_boost.py` | BB家族信号 → 选股加分（2026-11-21）—— bonus 全部来自 data/stats/bb_family_bt.json 统计。 | `python smalltools/signals/bb_pick_boost.py` |
| `chip_dist.py` | 移动筹码分布（2026-09-16 用户需求·Q4） | `python smalltools/signals/chip_dist.py` |
| `div_fin_ratio.py` | 历史「分红融资比 = 累计现金分红 / 累计股权融资」>1 硬门槛（2026-11-29）。 | `python smalltools/signals/div_fin_ratio.py` |
| `divergence.py` | 三维背离（价格↔MACD / 价格↔OBV / 价格↔RSI）—— 顶/底背离检测 + 选股加分 + regime 闸（2026-11-15）。 | `python smalltools/signals/divergence.py` |
| `engulf_bull.py` | 看涨吞没(Engulfing Bullish)形态识别（2026-11-27 用户要求）。 | `python smalltools/signals/engulf_bull.py` |
| `fund_guard.py` | 基本面闸门（用户 2026-09-24 需求）： | —（库模块） |
| `gsp_diffusion.py` | ── 板块状态 ── | `python smalltools/signals/gsp_diffusion.py` |
| `indicators.py` | 统一技术指标层（2026-10-28）—— **口径以 vnpy ArrayManager 为准** | `python smalltools/signals/indicators.py` |
| `lhb.py` | 龙虎榜采集（游资 vs 机构 席位级识别，2026-10-01 新增，ABC 之 C）。 | `python smalltools/signals/lhb.py` |
| `main_force.py` | 主力行为分阶段识别（2026-09-19 新增，用户需求）。 | `python smalltools/signals/main_force.py` |
| `main_force_profile.py` | 主力画像合成（2026-10-01 新增，ABC 之 B）。 | `python smalltools/signals/main_force_profile.py` |
| `oversold_alert.py` | 超跌预警池（2026-09-16 用户需求·Q4 漏选补救） | `python smalltools/signals/oversold_alert.py` |
| `oversold_relax.py` | 超跌反转 + 政策维稳 → **板块闸门放宽**（2026-09-21 用户思路总结） | `python smalltools/signals/oversold_relax.py` |
| `reversal_patterns.py` | 底部反转形态检测器（2026-09-16 用户需求：双锤子抄底 + 类似抄底逻辑）。 | `python smalltools/signals/reversal_patterns.py` |
| `session_factor.py` | 时段因子（盘中实时）：早盘下杀企稳 / 尾盘 14:30 后不追。 | `python smalltools/signals/session_factor.py` |
| `session_profile.py` | 每票日内时段画像（2026-11-27）：从 QMT 分时历史归档统计「哪个时段容易出低点/高点/拉起」。 | `python smalltools/signals/session_profile.py` |
| `signal_ledger.py` | 信号账本（2026-10-31）：把「抄底 / ETF低吸 / 热门埋伏 / 周期埋伏 / 高息 / 因子Top」 | `python smalltools/signals/signal_ledger.py` |
| `signal_lib.py` | 持仓信号三合一 pipeline 节点库（PC / exe 端，2026-10-11）。 | —（库模块） |
| `style_profile.py` | 走势类型参数模板系统（2026-11-21）—— 按走势特征生成可复用参数。 | `python smalltools/signals/style_profile.py` |
| `technicals.py` | 个股主流技术指标综合分析（零第三方依赖，纯 Python）。 | `python smalltools/signals/technicals.py` |
| `volume_confirm.py` | 放量企稳二次确认 —— deepseek ETF 低位思路落地（2026-09-06）。 | `python smalltools/signals/volume_confirm.py` |
| `vp.py` | 量价指标 + 质量闸门（2026-09-22 新增）。 | —（库模块） |
| `vp_pipeline.py` | 统一量价/资金评估 Pipeline（2026-09-22 新增）—— **供所有 usecase 调用**。 | `python smalltools/signals/vp_pipeline.py` |
| `lhb_daily.py` | 龙虎榜日更落库（2026-12-05，B 方案数据前置）。 | `python smalltools/signals/lhb_daily.py` |
