# `smalltools/signals` — 技术信号与因子

形态、量价、OBV、背离、session、风格、信号台账

- 脚本数：**35**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `abc_wave.py` | ABC 浪识别（2026-11-20）—— 基于 ZigZag 摆动点的波段划分 + 买卖点。 | `python smalltools/signals/abc_wave.py` |
| `archetype_signal.py` | 分类专属信号引擎（2026-11-21 大任务阶段3）—— 每类用不同指标体系，非只调阈值。 | `python smalltools/signals/archetype_signal.py` |
| `atr_adaptive_tp.py` | ATR自适应止盈/止损 + 交易成本（2026-11-22）—— 解决"0.6%止盈太浅吃不到大波段"。 | `python smalltools/signals/atr_adaptive_tp.py` |
| `bb_pick_boost.py` | BB家族信号 → 选股加分（2026-11-21）—— bonus 全部来自 data/_stats/bb_family_bt.json 统计。 | `python smalltools/signals/bb_pick_boost.py` |
| `chip_dist.py` | 移动筹码分布（2026-09-16 用户需求·Q4） | `python smalltools/signals/chip_dist.py` |
| `cost_ma.py` | 主力成本算法对比：现有筹码分布(_chip_dist) vs 用户提出的「20日线=主力成本」MA 法。 | `python smalltools/signals/cost_ma.py` |
| `div_fin_ratio.py` | 历史「分红融资比 = 累计现金分红 / 累计股权融资」>1 硬门槛（2026-11-29）。 | `python smalltools/signals/div_fin_ratio.py` |
| `divergence.py` | 三维背离（价格↔MACD / 价格↔OBV / 价格↔RSI）—— 顶/底背离检测 + 选股加分 + regime 闸（2026-11-15）。 | `python smalltools/signals/divergence.py` |
| `engulf_bull.py` | 看涨吞没(Engulfing Bullish)形态识别（2026-11-27 用户要求）。 | `python smalltools/signals/engulf_bull.py` |
| `fund_guard.py` | 基本面闸门（用户 2026-09-24 需求）： | —（库模块） |
| `gsp_diffusion.py` | ── 板块状态 ── | `python smalltools/signals/gsp_diffusion.py` |
| `indicators.py` | 统一技术指标层（2026-10-28）—— **口径以 vnpy ArrayManager 为准** | `python smalltools/signals/indicators.py` |
| `lhb.py` | 龙虎榜采集（游资 vs 机构 席位级识别，2026-10-01 新增，ABC 之 C）。 | `python smalltools/signals/lhb.py` |
| `main_force.py` | 主力行为分阶段识别（2026-09-19 新增，用户需求）。 | `python smalltools/signals/main_force.py` |
| `main_force_profile.py` | 主力画像合成（2026-10-01 新增，ABC 之 B）。 | `python smalltools/signals/main_force_profile.py` |
| `nshape_break.py` | 「跌-反弹-跌」二次探底：破前低 vs 不破前低 —— 全池实证（2026-10-30）。 | `python smalltools/signals/nshape_break.py` |
| `oversold_alert.py` | 超跌预警池（2026-09-16 用户需求·Q4 漏选补救） | `python smalltools/signals/oversold_alert.py` |
| `oversold_relax.py` | 超跌反转 + 政策维稳 → **板块闸门放宽**（2026-09-21 用户思路总结） | `python smalltools/signals/oversold_relax.py` |
| `pattern_winrate.py` | 形态 → 未来 3/5/10 日上涨概率（真实回测，替换 APK 端硬编码经验值）。 | `python smalltools/signals/pattern_winrate.py` |
| `reversal_patterns.py` | 底部反转形态检测器（2026-09-16 用户需求：双锤子抄底 + 类似抄底逻辑）。 | `python smalltools/signals/reversal_patterns.py` |
| `ruixinwei_obv.py` | 瑞芯微 OBV 拐头向上 + 均线下方 形态验证（2026-11-23）。 | `python smalltools/signals/ruixinwei_obv.py` |
| `sentiment_factor.py` | 中文财经新闻情绪因子（L5 事件因子增强，技术栈落地项） | `python smalltools/signals/sentiment_factor.py` |
| `session_factor.py` | 时段因子（盘中实时）：早盘下杀企稳 / 尾盘 14:30 后不追。 | `python smalltools/signals/session_factor.py` |
| `session_profile.py` | 每票日内时段画像（2026-11-27）：从 QMT 分时历史归档统计「哪个时段容易出低点/高点/拉起」。 | `python smalltools/signals/session_profile.py` |
| `signal_bonus_bt.py` | 「信号加分系数」排序有效性回测（2026-10-31）。 | `python smalltools/signals/signal_bonus_bt.py` |
| `signal_ledger.py` | 信号账本（2026-10-31）：把「抄底 / ETF低吸 / 热门埋伏 / 周期埋伏 / 高息 / 因子Top」 | `python smalltools/signals/signal_ledger.py` |
| `signal_lib.py` | 持仓信号三合一 pipeline 节点库（PC / exe 端，2026-10-11）。 | —（库模块） |
| `signal_list_bt.py` | 雷达 TOP10 / 指标页入选名单：严格真实名单前向回测（2026-11-12）。 | `python smalltools/signals/signal_list_bt.py` |
| `style_cluster.py` | 股池走势分类 + 参数模板批量生成 + 回测（2026-11-21）。 | `python smalltools/signals/style_cluster.py` |
| `style_profile.py` | 走势类型参数模板系统（2026-11-21）—— 按走势特征生成可复用参数。 | `python smalltools/signals/style_profile.py` |
| `technicals.py` | 个股主流技术指标综合分析（零第三方依赖，纯 Python）。 | `python smalltools/signals/technicals.py` |
| `volume_confirm.py` | 放量企稳二次确认 —— deepseek ETF 低位思路落地（2026-09-06）。 | `python smalltools/signals/volume_confirm.py` |
| `vp.py` | 量价指标 + 质量闸门（2026-09-22 新增）。 | —（库模块） |
| `vp_pipeline.py` | 统一量价/资金评估 Pipeline（2026-09-22 新增）—— **供所有 usecase 调用**。 | `python smalltools/signals/vp_pipeline.py` |
| `yang_bao_yin.py` | 兼容 shim（2026-11-28 重命名）：阳包阴 → 看涨吞没 engulf_bull。 | `python smalltools/signals/yang_bao_yin.py` |
