package com.chin.stockanalysis.ui

import com.chin.stockanalysis.strategy.models.ScreeningResult
import com.chin.stockanalysis.strategy.models.StrategySignal
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * ## 跨Tab数据总线
 *
 * 参考业界 MVI 架构（如 Airbnb MvRx / Redux）：
 *   - 各Tab通过 StateFlow 发布数据
 *   - 对话Tab通过 collect 接收，AI上下文自动注入
 *
 * ### 使用方式
 * ```kotlin
 * // 发布端（策略Tab / 自动量化Tab）
 * CrossTabBus.postStrategyResults(listOf(screeningResult))
 * CrossTabBus.postStockContext(mapOf("sh600519" to "贵州茅台"))
 *
 * // 接收端（对话Tab）
 * CrossTabBus.strategyResults.collect { results ->
 *     // 注入到 AI 上下文
 * }
 * ```
 */
object CrossTabBus {

    // 2026-10-12：通知点击跳转的工作台子视图模式（0选股/1做T/2解套/3回测/4SSA/5统计），
    // 由 MainActivity 在跳转前写入，StrategyFragment 创建时消费（SharedFlow 可能错过首条，用此兜底）
    var pendingTradeMode: Int? = null

    // ═══════════════════════════════════════
    // 数据频道
    // ═══════════════════════════════════════

    /** 策略选股结果（量化选股Tab → 对话Tab） */
    private val _strategyResults = MutableStateFlow<List<ScreeningResult>>(emptyList())
    val strategyResults: StateFlow<List<ScreeningResult>> = _strategyResults.asStateFlow()

    /** AI精选Top3（自动量化Tab → 对话Tab） */
    private val _aiTopPicks = MutableStateFlow<List<com.chin.stockanalysis.strategy.predict.AIPredictionEngine.AIPick>>(emptyList())
    val aiTopPicks: StateFlow<List<com.chin.stockanalysis.strategy.predict.AIPredictionEngine.AIPick>> = _aiTopPicks.asStateFlow()

    /** 合并池（自动量化Tab → 对话Tab） */
    private val _mergedPool = MutableStateFlow<Map<String, List<Pair<String, Int>>>>(emptyMap())
    val mergedPool: StateFlow<Map<String, List<Pair<String, Int>>>> = _mergedPool.asStateFlow()

    /** 股票上下文（任意Tab → 对话Tab） */
    private val _stockContext = MutableStateFlow<Map<String, String>>(emptyMap())
    val stockContext: StateFlow<Map<String, String>> = _stockContext.asStateFlow()

    /** 对话指令（对话Tab → 任意Tab） — SharedFlow 广播：每个订阅者都能收到，
     *  避免 StrategyFragment 与 ChatTabFragment 两个 collector 竞争 Channel 导致指令被抢走丢弃 */
    private val _commands = MutableSharedFlow<CrossTabCommand>(
        replay = 0,
        extraBufferCapacity = 64,
        onBufferOverflow = BufferOverflow.DROP_OLDEST
    )
    val commandFlow: SharedFlow<CrossTabCommand> = _commands.asSharedFlow()

    /** 持仓变化（同步/解套闭合后发布，触发 pc精选/实仓 等持仓页刷新） */
    private val _holdingsChanged = MutableSharedFlow<Unit>(
        replay = 0,
        extraBufferCapacity = 8,
        onBufferOverflow = BufferOverflow.DROP_OLDEST
    )
    val holdingsChanged: SharedFlow<Unit> = _holdingsChanged.asSharedFlow()

    /** 智能体建议（智能体Tab → 对话Tab） */
    private val _agentSuggestion = MutableStateFlow<String?>(null)
    val agentSuggestion: StateFlow<String?> = _agentSuggestion.asStateFlow()

    // ═══════════════════════════════════════
    // 发布方法
    // ═══════════════════════════════════════

    fun postStrategyResults(results: List<ScreeningResult>) { _strategyResults.value = results }
    fun postAiTopPicks(picks: List<com.chin.stockanalysis.strategy.predict.AIPredictionEngine.AIPick>) { _aiTopPicks.value = picks }
    fun postMergedPool(pool: Map<String, List<Pair<String, Int>>>) { _mergedPool.value = pool }
    fun postStockContext(ctx: Map<String, String>) { _stockContext.value = ctx }
    suspend fun postCommand(cmd: CrossTabCommand) { _commands.emit(cmd) }
    fun tryPostCommand(cmd: CrossTabCommand): Boolean = _commands.tryEmit(cmd)
    fun postAgentSuggestion(text: String?) { _agentSuggestion.value = text }
    fun postHoldingsChanged() { _holdingsChanged.tryEmit(Unit) }

    // ═══════════════════════════════════════
    // 序列化（AI上下文构建用）
    // ═══════════════════════════════════════

    fun buildAiContext(): String = buildString {
        val results = _strategyResults.value
        if (results.isNotEmpty()) {
            appendLine("=== 策略选股结果 ===")
            for (r in results) {
                appendLine("${r.strategyName}: ${r.hitCount}只命中")
                for (s in r.signals.distinctBy { it.stockCode }.take(5)) {
                    appendLine("  ${s.stockName}(${s.stockCode.takeLast(6)}) 强度:${s.signalStrength}% ¥${"%.2f".format(s.currentPrice)} ${if(s.changePercent>=0)"+" else ""}${"%.2f".format(s.changePercent)}%")
                }
            }
        }
        val picks = _aiTopPicks.value
        if (picks.isNotEmpty()) {
            appendLine(); appendLine("=== AI精选 Top3 ===")
            for (p in picks) appendLine("#${p.rank} ${p.stockName}(${p.stockCode.takeLast(6)}) 评分:${p.compositeScore} ${p.actionSuggestion}")
        }
        val ctx = _stockContext.value
        if (ctx.isNotEmpty()) {
            appendLine(); appendLine("=== 用户上下文 ===")
            ctx.forEach { (k, v) -> appendLine("$k: $v") }
        }
    }
}

data class CrossTabCommand(
    val action: String,           // "BUY", "SELL", "SCREEN", "RUN_PIPELINE"
    val stockCode: String = "",
    val stockName: String = "",
    val extraParams: Map<String, String> = emptyMap()
)
