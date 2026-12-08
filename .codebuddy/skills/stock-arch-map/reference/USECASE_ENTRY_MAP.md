# usecase → 入口 映射（自动生成，勿手改）

重跑：`python smalltools/tools/arch/arch_map.py`

> 口径：只统计**代码里的真实字符串引用**（跳过注释/编译产物/dist）。
> `phase_*` 家族由运行时按「周期 × 三态」拼 id（PC `usecase_screen` / APK `UseCaseLoader.resolvePhaseId`），
> 查不到字面量属正常，不算孤儿。判孤儿前先看本表「状态」列。

| usecase | 文件 | PC·smalltools | PC·AutoQuant | APK | DAG | 状态 | 首个调用点 |
|---|---|---|---|---|---|---|---|
| `board_pos_gate` | board_pos_gate_usecase.xml | 0 | 0 | 2 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/BoardPosGateNode.kt:29（APK） |
| `common` | common_usecase.xml | 6 | 0 | 6 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/agent/chat/DeepPipelineTail.kt:145（APK） |
| `complete_closed_loop` | complete_closed_loop_usecase.xml | 0 | 0 | 5 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/agent/chat/DeepPipelineTail.kt:103（APK） |
| `control_identify` | control_identify_usecase.xml | 1 | 0 | 3 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/ControlIdentifyNode.kt:17（APK） |
| `dip_buy` | dip_buy_usecase.xml | 4 | 1 | 2 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:59（APK） |
| `dividend_watch` | dividend_watch_usecase.xml | 3 | 0 | 8 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/DividendWatchNodes.kt:33（APK） |
| `etf_dip` | etf_dip_usecase.xml | 8 | 0 | 3 | 2 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/EtfDipNodes.kt:388（APK） |
| `etf_five_condition` | etf_five_condition_usecase.xml | 3 | 2 | 6 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/stock/database/AutoPickScheduler.kt:60（APK） |
| `etf_holdings_top5` | etf_holdings_top5_usecase.xml | 2 | 0 | 0 | 0 | 已接线 | smalltools/report/nodes_exec_report.py:73（PC） |
| `etf_industry_scan` | etf_industry_scan_usecase.xml | 3 | 0 | 2 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/EtfScreenNodes.kt:587（APK） |
| `etf_pure_screen` | etf_pure_screen_usecase.xml | 3 | 0 | 2 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/EtfScreenNodes.kt:748（APK） |
| `fund_flow` | fund_flow_usecase.xml | 1 | 1 | 0 | 0 | 已接线 | smalltools/push/push_bundle.py:123（PC） |
| `holdings_management` | holdings_management_usecase.xml | 1 | 0 | 2 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/stock/database/AppBackgroundRunner.kt:968（APK） |
| `inst_holding` | inst_holding_usecase.xml | 1 | 0 | 0 | 0 | 已接线 | smalltools/tools/arch/arch_map.py:136（PC） |
| `mid_term_period` | mid_term_period_usecase.xml | 3 | 1 | 10 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/agent/chat/DeepPipelineTail.kt:158（APK） |
| `mid_term` | mid_term_usecase.xml | 8 | 3 | 19 | 2 | 已接线 | app/src/main/java/com/chin/stockanalysis/agent/router/TradeRouter.kt:41（APK） |
| `national_etf_share` | national_etf_share_usecase.xml | 1 | 1 | 4 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/NationalEtfShareNodes.kt:111（APK） |
| `phase_long_bearish` | phase_long_bearish_usecase.xml | 1 | 0 | 0 | 0 | 已接线 | smalltools/bt/usecase_bt_accuracy.py:81（PC） |
| `phase_long_bullish` | phase_long_bullish_usecase.xml | 3 | 0 | 0 | 0 | 已接线 | smalltools/bt/usecase_bt_accuracy.py:79（PC） |
| `phase_long_oscillation` | phase_long_oscillation_usecase.xml | 4 | 1 | 0 | 2 | 已接线 | smalltools/bt/usecase_bt_accuracy.py:68（PC） |
| `phase_mid_bearish` | phase_mid_bearish_usecase.xml | 0 | 0 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:47（APK） |
| `phase_mid_bullish` | phase_mid_bullish_usecase.xml | 0 | 0 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:47（APK） |
| `phase_mid_oscillation` | phase_mid_oscillation_usecase.xml | 0 | 0 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:47（APK） |
| `phase_select` | phase_select_usecase.xml | 1 | 0 | 1 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:46（APK） |
| `phase_short_bearish` | phase_short_bearish_usecase.xml | 0 | 0 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:46（APK） |
| `phase_short_bullish` | phase_short_bullish_usecase.xml | 0 | 0 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:46（APK） |
| `phase_short_oscillation` | phase_short_oscillation_usecase.xml | 0 | 0 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:46（APK） |
| `real_holding` | real_holding_usecase.xml | 1 | 0 | 7 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/ui/TopologyEditorActivity.kt:641（APK） |
| `sector_ambush_cyclical` | sector_ambush_cyclical_usecase.xml | 1 | 0 | 1 | 2 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:50（APK） |
| `sector_ambush_hot` | sector_ambush_hot_usecase.xml | 1 | 0 | 1 | 2 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:50（APK） |
| `short_term_period` | short_term_period_usecase.xml | 3 | 1 | 10 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/agent/chat/DeepPipelineTail.kt:157（APK） |
| `short_term` | short_term_usecase.xml | 7 | 5 | 15 | 3 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/core/OrderTypeUtils.kt:12（APK） |
| `signal_ttrade` | signal_ttrade_usecase.xml | 1 | 0 | 11 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/notification/TradeNotifier.kt:288（APK） |
| `signal_unwind` | signal_unwind_usecase.xml | 1 | 0 | 8 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt:57（APK） |
| `stock_deep_analysis` | stock_deep_analysis_usecase.xml | 1 | 0 | 3 | 1 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/NodeRegistry.kt:887（APK） |
| `swing_bottom` | swing_bottom_usecase.xml | 1 | 0 | 3 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/SwingBottomNodes.kt:159（APK） |
| `t_trade` | t_trade_usecase.xml | 20 | 4 | 8 | 2 | 已接线 | app/src/main/java/com/chin/stockanalysis/notification/NotificationEntities.kt:38（APK） |
| `wbo_short` | wbo_short_usecase.xml | 1 | 1 | 1 | 0 | 已接线 | app/src/main/java/com/chin/stockanalysis/stock/database/AutoPickScheduler.kt:286（APK） |

## 端差异（一侧有引用、另一侧为 0；先看是不是『可视化/回测专用』）

| usecase | PC 合计 | APK | 说明 |
|---|---|---|---|
| `board_pos_gate` | 0 | 2 | APK 直调（PC 由周期路由/节点复用间接覆盖） |
| `complete_closed_loop` | 0 | 5 | APK 直调（PC 由周期路由/节点复用间接覆盖） |
| `etf_holdings_top5` | 2 | 0 | 回测/工作台专用（PC 跑，APK 无对应页） |
| `fund_flow` | 2 | 0 | 回测/工作台专用（PC 跑，APK 无对应页） |
| `inst_holding` | 1 | 0 | 回测/工作台专用（PC 跑，APK 无对应页） |

## 孤儿候选（有代码引用=0；删除前先人工确认是否『预留未接线』）

- （无）

## 已知『看似孤儿但不是』的类型（历史踩坑）

| 类型 | 例子 | 为什么不是孤儿 |
|---|---|---|
| 代码直接 import 算法模块，不经 DAG | `wbo_short` 曾走 `scan_short()`（2026-12-08 已改走 UseCaseRunner） | 入口在 `.py` 里而不在 XML |
| 别的 usecase 的 `<pipeline ref>` 被复用 | `phase_*` 共用 `phase_c_score_pipeline.xml` | 被引用方是 pipeline 不是 usecase |
| APK 用一次性 `UseCaseLoader.run("id")` | `signal_ttrade` / `signal_unwind`（`HoldingsMergedFragment`） | 字符串在 Kotlin 里，不在 assets |
| 只在 exe 工作台跑 | `etf_pure_screen` / `sector_ambush_*` | 入口在 `AutoQuant/ui/**` |

