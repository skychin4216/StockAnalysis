package com.chin.stockanalysis.strategy.topology.xml

import android.content.Context
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.StrategyEngineHolder
import com.chin.stockanalysis.strategy.backtest.PeriodDeepAnalysisRunner
import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.topology.core.MergedSignalPool
import com.chin.stockanalysis.strategy.topology.pipelines.OrderGenerationResult
import com.chin.stockanalysis.ui.TradingDayPickerView
import java.time.format.DateTimeFormatter

/**
 * UseCase 统一执行入口（选股系统 / 策略Tab·平台策略 共用）。
 *
 * 保证所有选股/交易方案都通过 [UseCaseLoader] → pipeline(DAG) 构造并执行，
 * 供 一键建仓 / 实仓 / AI 对话框 / 平台策略 等入口复用同一套初始化与结果汇总逻辑。
 */
object UseCaseExecution {

    private val dateFmt = DateTimeFormatter.ofPattern("yyyy-MM-dd")

    /** 周期专属/实仓专属 usecase：不进入「平台策略」分组 */
    private val PERIOD_AND_HOLDING_IDS = setOf(
        "real_holding", "short_term", "mid_term", "long_term"
    )

    /** 初始化 UseCaseLoader：注入全周期启用策略（与一键建仓保持一致） */
    fun initLoader(ctx: Context) {
        val strategies: List<Strategy> = HoldingPeriod.entries.flatMap { p ->
            try { StrategyEngineHolder.get().getEnabledStrategiesByPeriod(p) } catch (e: Exception) { emptyList() }
        }.distinctBy { it.id }
        UseCaseLoader.init(ctx, strategies)
    }

    /**
     * 平台策略分组（2026-11-26 精简版）：按用途分类，隐藏无效益的旧方案。
     * 用户要求：基金/做T 分开；43个旧策略精简；短线只保留 WBO。
     */
    private val HIDDEN_PLATFORM_IDS = setOf(
        // 旧短线三态/三态衍生（WBO 已替代，实测胜率30.6%/盈亏比1.31、raw负期望）
        "screening", "signal_selection", "green_strong", "tech_signal", "nine_turn",
        "direction", "quant_pick", "board_pos_gate", "main_force_focus",
        "crash_recovery", "pre_launch", "tt_gap",
        // 四相短/中线（WBO 替代短线；中线三态仍工作但不在平台策略重复展示）
        "phase_select", "phase_short_bullish", "phase_short_oscillation", "phase_short_bearish",
        "phase_mid_bullish", "phase_mid_oscillation", "phase_mid_bearish",
        // 已并入其它模块的孤儿/诊断链
        "control_identify", "holdings_management", "stock_deep_analysis",
        "sector_ambush_hot", "sector_ambush_cyclical", "swing_bottom",
    )

    /** 分类顺序：WBO主战场 → 基金/ETF → 做T/解套 → 四相长线 → 其它保留 */
    private fun platformOrder(id: String): Int = when {
        id.startsWith("wbo") -> 0
        id.startsWith("etf") || id.startsWith("fund") || id == "national_etf_share" -> 1
        id.startsWith("t_trade") || id.startsWith("signal_") || id == "signal_unwind" -> 2
        id.startsWith("phase_long") -> 3
        id == "dividend_watch" || id.startsWith("dip_buy") -> 4
        else -> 5
    }

    /** 平台策略分类（供 UI 分组显示）。顺序：WBO → 基金/ETF → 做T/解套 → 四相长线 → 高息抄底 → 其它 */
    val PLATFORM_GROUPS: List<Pair<String, String>> = listOf(
        "wbo" to "🌊 WBO主战场（Wave+BB+OBV）",
        "fund" to "💰 基金 / ETF",
        "t_trade" to "🔄 做T / 解套",
        "phase_long" to "🏔 四相长线",
        "dividend" to "💎 高息 / 抄底",
        "other" to "🛡 其它平台策略",
    )

    fun platformGroupOf(id: String): String = when {
        id.startsWith("wbo") -> "wbo"
        id.startsWith("etf") || id.startsWith("fund") || id == "national_etf_share" -> "fund"
        id.startsWith("t_trade") || id.startsWith("signal_") || id == "signal_unwind" -> "t_trade"
        id.startsWith("phase_long") -> "phase_long"
        id == "dividend_watch" || id.startsWith("dip_buy") -> "dividend"
        else -> "other"
    }

    fun listPlatformUseCases(): List<UseCaseLoader.UseCaseInfo> =
        UseCaseLoader.listUseCases()
            .filter {
                it.id != "common" && !it.id.endsWith("_period") &&
                    it.id !in PERIOD_AND_HOLDING_IDS && it.id !in HIDDEN_PLATFORM_IDS
            }
            .sortedBy { platformOrder(it.id) }

    /**
 * 个股深度分析（详情页「深度分析」/ AI 对话框 个股分析统一入口）。
     * 运行 stock_deep_analysis useCase（市场研判 + 三周期深度打分），
     * 通过 seedStageOutputs 注入当前个股，须在 IO 协程中调用。
     */
    suspend fun runStockQuickAnalysis(ctx: Context, stockCode: String): PeriodDeepAnalysisRunner.Result {
        return try {
            initLoader(ctx)
            val tradeDate = TradingDayPickerView.recentTradingDay().format(dateFmt)
            val result = UseCaseLoader.run(
                useCaseId = "stock_deep_analysis",
                tradeDate = tradeDate,
                seedStageOutputs = mapOf("n_target" to stockCode)
            )
            val pr = result.pipelineResults.values
                .flatMap { it.stageResults.values }
                .mapNotNull { it.output as? PeriodDeepAnalysisRunner.Result }
                .firstOrNull()
            pr ?: PeriodDeepAnalysisRunner.Result(
                items = emptyList(), bestPeriod = null, overallScore = 0, recommendation = "HOLD",
                report = "❌ 深度分析未产出结果" + if (result.errors.isNotEmpty()) "：${result.errors.values.joinToString("; ")}" else "",
                elapsedMs = result.totalElapsedMs
            )
        } catch (e: Exception) {
            PeriodDeepAnalysisRunner.Result(
                items = emptyList(), bestPeriod = null, overallScore = 0, recommendation = "HOLD",
                report = "❌ 深度分析失败：${e.message}", elapsedMs = 0
            )
        }
    }

    /**
     * 执行指定 UseCase 并汇总结果文本（须在 IO 协程中调用）。
     *
     * @param useCaseId UseCase 唯一 ID
     * @param onNodeProgress 节点进度回调 (pipelineName, nodeName)
     * @return 可展示的汇总文本；未找到/异常时返回 ❌ 前缀文本
     */
    suspend fun runAndSummarize(
        ctx: Context,
        useCaseId: String,
        onNodeProgress: (pipelineName: String, nodeName: String) -> Unit = { _, _ -> }
    ): String {
        val info = UseCaseLoader.listUseCases().firstOrNull { it.id == useCaseId }
            ?: return "❌ 未找到选股方案: $useCaseId"
        return try {
            initLoader(ctx)
            val tradeDate = TradingDayPickerView.recentTradingDay().format(dateFmt)
            val result = UseCaseLoader.run(
                useCaseId = useCaseId,
                tradeDate = tradeDate,
                onNodeProgress = onNodeProgress
            )
            val sb = StringBuilder()
            sb.appendLine(if (result.success) "✅ ${info.name} 执行完成" else "⚠️ ${info.name} 部分步骤未成功")
            sb.appendLine("")

            // 跳过步骤检测（if 条件未命中的 pipeline，如方向路由）
            val skippedSteps = try {
                PipelineXmlParser.loadUseCaseFromAssets(ctx, "usecases/${useCaseId}_usecase.xml")
                    ?.steps?.filter { st ->
                        when (st) {
                            is PipelineXmlParser.StepRef.pipeline -> {
                                val key = st.name.ifBlank { st.ref.substringAfterLast("/") }
                                result.pipelineResults.keys.none { it == key || it.contains(key) || key.contains(it) }
                            }
                            is PipelineXmlParser.StepRef.node -> false
                        }
                    } ?: emptyList()
            } catch (e: Exception) { emptyList() }
            if (skippedSteps.isNotEmpty()) {
                sb.appendLine("⏭ 跳过 ${skippedSteps.size} 个步骤（条件未满足）：${skippedSteps.joinToString("、") {
                    when (it) {
                        is PipelineXmlParser.StepRef.pipeline -> it.name.ifBlank { it.ref.substringAfterLast("/") }
                        is PipelineXmlParser.StepRef.node -> it.id
                    }
                }}")
                sb.appendLine("")
            }

            var orderTotal = 0
            val orderSb = StringBuilder()
            val intermediateSb = StringBuilder()
            result.pipelineResults.values.forEach { pr ->
                if (pr.stageResults["n_orders"]?.output is OrderGenerationResult) {
                    val og = pr.stageResults["n_orders"]!!.output as OrderGenerationResult
                    if (og.orders.isNotEmpty()) {
                        orderTotal += og.orders.size
                        og.orders.forEach { o ->
                            orderSb.appendLine("• ${o.stockCode} ${o.stockName}（评分 ${o.scoreAtBuy}）")
                        }
                    }
                }
                // 中间选股结果（无订单时用于定位：是没选出股票，还是选出了但未下单）
                pr.stageResults["n_merge"]?.output?.let { out ->
                    if (out is MergedSignalPool && out.boostedSignals.isNotEmpty()) {
                        intermediateSb.appendLine("📊 ${pr.pipelineName}·信号合并: ${out.boostedSignals.size} 只（${out.boostedSignals.take(8).joinToString("、") { it.stockName }}）")
                    }
                }
                pr.stageResults["n_pool"]?.output?.let { out ->
                    if (out is List<*> && out.isNotEmpty() && out.first() is StrategySignal) {
                        intermediateSb.appendLine("📊 ${pr.pipelineName}·候选池: ${out.size} 只")
                    }
                }
                if (pr.errors.isNotEmpty()) {
                    pr.errors.forEach { (k, v) -> sb.appendLine("⚠️ ${pr.pipelineName} $k: $v") }
                }
            }
            if (orderTotal > 0) {
                sb.appendLine("🛒 共 ${orderTotal} 个买入信号：")
                sb.append(orderSb)
            } else if (result.success) {
                if (intermediateSb.isNotEmpty()) {
                    sb.appendLine("🔍 本次无买入信号，各步骤中间结果：")
                    sb.append(intermediateSb)
                } else {
                    val finalOut = result.finalOutput?.toString().orEmpty().take(800)
                    sb.appendLine("📋 最终输出：${if (finalOut.isBlank()) "无（未选出股票，请检查数据日期与候选池）" else finalOut}")
                }
            }
            if (result.errors.isNotEmpty()) {
                sb.appendLine("")
                result.errors.forEach { (k, v) -> sb.appendLine("❌ $k: $v") }
            }
            sb.appendLine("")
            sb.appendLine("⏱ 总耗时 ${result.totalElapsedMs / 1000.0}s")
            // 慢步骤耗时（帮助定位卡顿点）
            result.pipelineResults.values.filter { it.totalElapsedMs > 5000 }
                .sortedByDescending { it.totalElapsedMs }
                .forEach { sb.appendLine("  ⏳ ${it.pipelineName}: ${it.totalElapsedMs / 1000.0}s") }
            sb.toString()
        } catch (e: Exception) {
            "❌ 执行异常：${e.message?.take(200)}"
        }
    }
}
