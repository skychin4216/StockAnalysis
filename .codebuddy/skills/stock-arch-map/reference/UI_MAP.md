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
| DeepPipelineTail.kt | 98 | val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node -> |
| DeepPipelineTail.kt | 114 | val r = UseCaseLoader.run( |
| DipPageFragment.kt | 508 | private suspend fun markSources( |
| HoldingsMergedFragment.kt | 164 | val res = UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString()) |
| QuantFragmentBase.kt | 620 | val r = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run( |
| QuantWorkbenchFragment.kt | 865 | val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString() |
| QuantWorkbenchFragment.kt | 1806 | val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString() |
| QuickBuildExpertRunner.kt | 124 | val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node -> |
| QuickBuildExpertRunner.kt | 142 | val r = UseCaseLoader.run( |
| SignalWorkbenchFragment.kt | 513 | val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString()) |
| TopologyEditorActivity.kt | 858 | UseCaseLoader.run(useCaseId, tradeDate) |
| UnwindWorkbenchFragment.kt | 1381 | val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString()) |
| UseCaseExecution.kt | 98 | val result = UseCaseLoader.run( |
| UseCaseExecution.kt | 137 | val result = UseCaseLoader.run( |

## exe / AutoQuant（复用的 smalltools 模块）

| 文件 | 引入的 _模块 |
|---|---|
| archive\legacy_scripts_20261209\_fit_tier_matrix.py | _ab_validation, _fit_tier_proto |
| archive\legacy_scripts_20261209\_fit_tier_proto.py | _ab_validation |
| archive\legacy_scripts_20261209\_tier_wf_shrink.py | _fit_tier_matrix, _fit_tier_proto |
| archive\legacy_scripts_20261209\fit_tier_matrix.py | _ab_validation, _fit_tier_proto |
| archive\legacy_scripts_20261209\fit_tier_proto.py | _ab_validation |
| archive\legacy_scripts_20261209\tier_wf_shrink.py | _fit_tier_matrix, _fit_tier_proto |
