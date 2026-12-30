---
name: pre-position-analysis
description: StockAnalysis 通用建仓前分析与参数预置 skill。当用户准备对某只股票/ETF 真正建仓、要求「先分析未来趋势和可能价格」「提前定好做T参数/持仓参数」「按 588170 那套流程分析别的票」时使用。按 --code 自动产出趋势/预计价格区间/时段胜率/系统自算做T参数/持仓参数的结构化报告，不写生产账户。
---

# 通用建仓前分析与参数预置

## 0. 目的与触发
把 588170 已验证的「趋势判断 + 可能价格 + 时段胜率 + 做T参数 + 持仓参数」流程泛化到任意 6 位代码。用于**真正建仓之前**形成可复核的书面结论，不在分析阶段下单或改账户持仓。

触发词：「建仓前分析 588170 / 002123」「预测未来趋势和可能价格」「提前定做T参数、持仓参数」「按 588170 方法分析这只票」。

## 1. 执行步骤
1. 运行唯一入口脚本（只读，不写生产持仓）：
   ```bash
   python .codebuddy/skills/pre-position-analysis/scripts/pre_position_analysis.py --code <6位代码> [--out data/records/pre_position_<code>.json]
   ```
2. 按输出依次核对并给出结论：
   - **趋势**：`ma5/10/20/60`、`chg5/chg20`、距 60 日高回撤、`stock_t_profile.derive(code)` 的 `trend`；
   - **可能价格**：`t_range.predict_range` 的 `pred_low/pred_high/amp_pct/amp_regime`、`tiers` 买/卖分档、`predict_next_open` 次日高开概率；
   - **环境与板块**：`market_env.state3(sh000001)`（跌透/中线/强势）、`data/etf_sector_trend.json` 板块 trend（down 禁正T低吸）；
   - **时段胜率**：`bt/t_window_patrol_bt.run(full, save=False)` 给出各买入窗下午触及 +0.3/+0.5/+0.8/+1.0% 的概率与「先不破 -0.5%」保守达标率；
   - **做T参数**：`t_auto_params.compute(code)`（系统自算）+ `stock_t_profile.profile(code)`（用户覆写）+ `t_common` 双入场窗（09:31~09:40 低开窗 / 11:10~11:30 午前高胜率窗，午前窗止盈 买价+0.004、止损 -0.5%）；
   - **持仓参数**：`holding_plan_params.effective_plan(code)`（底仓比例、做T股数、加仓档、防守闸、14:45 截止）。
3. 统计类结论必须按 `stats-knowledge-base` skill 落盘 `data/stats_archive/*.json` + `docs/量化统计与算法手册.md`，不能只留在对话。

## 2. 关键口径与防坑
- **只读事实源**：仅 `kline_store` 按票分片（`load_store_for`），禁止 `load_store()` 全量加载 400MB；缺日线先按 `kline-coverage` skill 补数。
- **参数来源不混用**：`t_auto_params.compute()` 是系统自算，`t_stock_profiles.json` 是用户覆写；exe「系统自算」视图点保存会 `clear_user_set()` 抹掉用户覆写值（如 588170 的 0.720/0.750），改参数须在「用户设置」视图。
- **不照搬 588170 数值**：框架全票通用，数值按当时股价 / tick / 双边费 / 振幅 / 持仓量自适应；588170 的 A 单档固定来自 `data/records/t_588170_scheme.json`，其它票走 `t_auto_params.compute()` 通用分支。
- **时段统计不含未来函数**：买入窗内每 5 分钟 1m 收盘入场，只统计之后下午 13:00~14:55 的最高价；13:00 后买入窗「最高价含买入自身」达 ~99%，不可与上午窗直接比较。
- **震荡备选池埋伏短线**：若建仓来源于 `resonance_short_track.short_candidates()`（大盘中线 + 备选池埋伏命中），持仓后必须 `register(code, avg, qty)` 登记追踪；退出阶梯为 +2% 减半 / +5% 清余 / -3% 止损 / 卖共振≥3 / D+5 到期（手册 §302/§303）。

## 3. 参考文件
- `references/analysis_checklist.md`：建仓前逐项核对清单与常见误判。
- 建仓后的持仓管理 / 做T参数与方案 / 人工自动订单协作契约见通用 skill `stock-holding-t-playbook`。
