# UI 到功能的映射（自动生成，勿手改）

重跑：python smalltools/arch/arch_map.py

## APK（Kotlin 调用点）

| 文件 | 行 | 调用 |
|---|---|---|
| AppBackgroundRunner.kt | 968 | com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run("holdings_management", today) |
| AppBackgroundRunner.kt | 1048 | com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run("tt_gap", today) |
| AutoPickScheduler.kt | 265 | val common = UseCaseLoader.run("common", tradeDate) |
| DagTradeExecutor.kt | 165 | val result = UseCaseLoader.run( |
| DagTradeExecutor.kt | 896 | val result = UseCaseLoader.run( |
| DeepPipelineTail.kt | 102 | val r = UseCaseLoader.run( |
| DeepPipelineTail.kt | 145 | val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node -> |
| DeepPipelineTail.kt | 161 | val r = UseCaseLoader.run( |
| DipPageFragment.kt | 488 | private suspend fun markSources( |
| HoldingsMergedFragment.kt | 158 | val res = UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString()) |
| QuantFragmentBase.kt | 620 | val r = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run( |
| QuantWorkbenchFragment.kt | 858 | val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString() |
| QuantWorkbenchFragment.kt | 1798 | val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString() |
| QuickBuildExpertRunner.kt | 124 | val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node -> |
| QuickBuildExpertRunner.kt | 142 | val r = UseCaseLoader.run( |
| SignalWorkbenchFragment.kt | 513 | val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString()) |
| TopologyEditorActivity.kt | 859 | UseCaseLoader.run(useCaseId, tradeDate) |
| UnwindWorkbenchFragment.kt | 1381 | val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString()) |
| UseCaseExecution.kt | 99 | val result = UseCaseLoader.run( |
| UseCaseExecution.kt | 138 | val result = UseCaseLoader.run( |

## exe / AutoQuant（复用的 smalltools 模块）

| 文件 | 引入的 _模块 |
|---|---|
| _fit_tier_matrix.py | _ab_validation, _fit_tier_proto |
| _fit_tier_proto.py | _ab_validation |
| _tier_wf_shrink.py | _fit_tier_matrix, _fit_tier_proto |
