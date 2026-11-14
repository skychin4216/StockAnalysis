# 「我的工作台」APK → PC 统一计划

> 目标：把 Android APK 端 `QuantWorkbenchFragment`（我的工作台）的 UI 设计与交互范式应用到 PC 端（AutoQuant / PyQt5），
> 并从「UI 到算法」统一两端，避免 PC 端各功能页各自为政、与 APK 口径漂移。
> 用户原话：*“这个任务非常大，需要你设计一个计划，然后今晚一项项地实现。从 UI 到算法，我们需要统一起来，尤其是我的工作台，非常重要。”*

---

## 一、两端现状（来自代码勘察）

**APK 端 `QuantWorkbenchFragment.kt`**
- 顶部一排 **32dp 圆形钮**（手写 `TextView`+`GradientDrawable.OVAL`）：选股(#E65100)/持仓(#EF6C00)/抄底(#C62828)/回测(#2E7D32)/统计(#00897B)/ETF(#00695C)/通知(#5E35B1，带未读角标)。
- 选股视图内嵌 **周期页**（短/中/长/基金）用 `FragmentStateAdapter`：`ShortTermQuantFragment / MidTermQuantFragment / LongTermQuantFragment / FundQuantFragment`。
- 其它动作（回测/统计/持仓/ETF/通知/抄底）用 `FrameLayout`+`childFragmentManager` 切换容器；`setViewMode` 装配。
- 刷新 `⟳`→`onRefresh()`→`runSelectionRefresh()`：**静默**并行跑 短/中/长/基金 四套选股并各自建仓（无 toast，仅 Log）。

**PC 端 `AutoQuant/`（PyQt5，朴素手写 QSS，无统一工作台着陆页）**
- `MainWindow` 用单一 `QTabWidget`：🤖AI助手 / 🎯选股建仓(多周期子页) / 💼合并持仓(账户/做T/解套/账户管理 四合一，镜像 APK) / 🧲ETF / 🎯抄底 / 📝复盘 / 🛡守护 / 🧰工作台回测 / 📊股票 / 🔥板块热度 等。
- 已有 `workbench_tab.py`(工作台回测)、`holdings_merged_tab.py`(合并持仓)、`trade_tab.py`(做T/解套)——功能页**已存在**，缺的是「统一着陆 + 圆形动作栏 + 周期 Tab」的整合外壳与一致的算法调用。

**结论**：PC 端功能模块基本齐备，统一工作的重点是 **(a) 一个 APK 式的工作台外壳** 与 **(b) 两端调用同一套选股/账户算法**。

---

## 二、统一原则

1. **算法单一事实源**：选股 = `app/src/main/assets/usecases/*.xml` + `usecase_pipeline.py`（PC/exe）+ `NodeRegistry.kt`（APK）。PC 与 APK 必须调用同一组 usecase（`short_term_period`/`mid_term_period`/`long_term_period`/`etf_five_condition`），用 `_xml_sync_audit.py` 校验两端 module 覆盖一致。
2. **动作语义一致**：「选股/持仓/做T/解套/回测/同步/刷新」两端含义、触发逻辑、落库路径完全一致。
3. **视觉范式移植**：APK 的圆形动作钮 + 周期 Tab 移植到 PC（PyQt 用 QSS 圆角/圆形 + 统一配色 #E65100 等），不是像素复制，而是「同一交互骨架」。
4. **静默执行对齐**：PC 刷新走与 APK `runSelectionRefresh` 同构的四套静默建仓，失败仅记日志。

---

## 三、今晚逐项执行清单（有序）

- [ ] **T1 统一工作台动作/周期模型**
  - 新增 `AutoQuant/autoquant/workbench_model.py`：定义 `Action(选股/持仓/做T/解套/回测/同步/刷新)`、`Period(短/中/长/基金)`、工作台参数状态（交易日/仅主板/仓位上限）。
  - 与 APK `QuantWorkbenchState` 字段一一对照，作为两端共享语义基线。
- [ ] **T2 PC「我的工作台」着陆页**
  - 新增 `AutoQuant/autoquant/gui/workbench_home_tab.py`：顶部圆形动作钮（QSS 圆角/圆形，配色对齐 APK），点击切换下方子视图；选股子视图内嵌 短/中/长/基金 `QTabWidget`（复用现有选股建仓子页）。
  - `MainWindow` 把该页设为默认着陆（替代散落的多个 Tab，或作为首页聚合）。
- [ ] **T3 选股动作对齐**
  - PC 选股建仓 tab 与 APK `PeriodTabAdapter` 都调用同一组 usecase；跑 `_xml_sync_audit.py` 确认两端 module 齐备；补齐 PC 侧缺失的 `@register`（若有）。
- [ ] **T4 持仓/做T/解套对齐**
  - `holdings_merged_tab.py` 已镜像 APK `HoldingsMergedFragment`；核对子 Tab（账户/做T/解套/账户管理）与 APK 深链（持仓页内联做T）一致；差异处对齐。
- [ ] **T5 刷新/同步对齐**
  - PC 增加「⟳刷新」：触发与 APK `runSelectionRefresh` 同构的流程（短/中/长/基金 四套静默建仓），复用 `usecase_pipeline.py`+`DagTradeExecutor`+`SimulatedPickEngine`。
  - 「☁同步」复用已有 apk↔pc 持仓同步（`cloud_download.sync_holdings_if_changed` 等价物）。
- [ ] **T6 统一样式规范**
  - 在 `AutoQuant` 落地一份共享 QSS（`workbench.qss`）：圆形/圆角钮、配色、卡片间距，对齐 APK 的 `GradientDrawable` 观感，避免两套视觉。
- [ ] **T7 验证与回归**
  - `python smalltools/_bt_all.py` 跑通；APK `gradlew :app:compileDebugKotlin` BUILD SUCCESSFUL；核对两端选股账户/参数一致；手工走一遍「选股→刷新→持仓」闭环。

---

## 四、风险与边界

- PyQt QSS 还原 APK 圆形钮观感需调参，不求像素级，只求「同一交互骨架」。
- 算法统一以 `_xml_sync_audit.py` 为客观校验，避免「PC 改了 APK 没改」的漂移。
- 范围聚焦「我的工作台」聚合层 + 选股/持仓/刷新对齐；ETF/抄底/复盘等子页已存在，本计划只做**接入与对齐**，不重写其算法。
