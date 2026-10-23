package com.chin.stockanalysis.agent.chat

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.AiSelectedStockEntity
import com.chin.stockanalysis.stock.database.AppBackgroundRunner
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.StrategyEngineHolder
import com.chin.stockanalysis.strategy.topology.pipelines.OrderGenerationResult
import com.chin.stockanalysis.strategy.topology.xml.UseCaseExecution
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * 「深度分析尾段」：多 Agent 深度分析完成后的 usecase 落地（DEEP 模式）。
 *
 * 流程（复用一键建仓的公共研判 + 周期 usecase pipeline，只做评估与保存，不下单）：
 * ① 解析用户输入中的关注板块/个股
 * ② 市场公共研判一次（common usecase）→ 判断大盘风格适合短线还是中线
 * ③ 短线 + 中线专属 usecase 并行（seed 播种），取通过选股的订单
 * ④ 把选中股票保存到 股票Tab→精选股票→AI 精选（交易时间可再一键建仓执行）
 */
object DeepPipelineTail {

    private const val TAG = "DeepPipelineTail"
    private val DATE_FMT: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd")

    /**
     * 执行深度尾段。无可用输入(无板块/无个股)或公共研判失败时返回空串（不打扰主流程）。
     * @return 追加到深度分析结果后的建仓建议文本
     */
    suspend fun run(
        ctx: Context,
        userText: String,
        useClosedLoop: Boolean = false,
        focusStocks: List<String> = emptyList(),
        saveToAi: Boolean = true,
        onProgress: (String) -> Unit = {}
    ): String {
        val t0 = System.currentTimeMillis()
        return try {
            val (sectors, codes) = if (focusStocks.isNotEmpty()) {
                // 个股聚焦：直接用已解析 code，并尝试反查其所属板块（闭环可借此聚焦）
                val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                val secs = focusStocks.mapNotNull { code ->
                    runCatching { db.sectorStockDao().getSectorNamesByStockCode(code).firstOrNull() }.getOrNull()
                }.filterNotNull().distinct()
                secs to focusStocks
            } else QuickBuildExpertRunner.parseFocus(ctx, userText)
            if (sectors.isEmpty() && codes.isEmpty()) {
                Log.i(TAG, "无可用板块/个股输入，跳过深度尾段")
                return ""
            }

            // 单只个股聚焦（无板块）：直接跑个股多周期深度分析，不进全市场闭环
            // （闭环是全市场选股，不会锁定单只个股，必然空返——这里改为针对该个股给出深度评估）
            if (codes.isNotEmpty() && sectors.isEmpty()) {
                onProgress("个股多周期深度分析（${codes.size} 只）...")
                val sb = StringBuilder()
                sb.appendLine("⤵ 深度分析 · 个股多周期深度评估")
                for (c in codes.take(5)) {
                    runCatching {
                        val res = UseCaseExecution.runStockQuickAnalysis(ctx, c)
                        sb.appendLine(res.report)
                    }.onFailure { sb.appendLine("   ⚠️ ${c} 深度分析失败：${it.message?.take(50)}") }
                }
                return sb.toString()
            }

            // ① 注入关注板块（user_focus_sectors 表 active=1，候选池/公共研判优先匹配）
            if (sectors.isNotEmpty()) {
                val dao = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx).userFocusSectorDao()
                sectors.forEach { name ->
                    try {
                        dao.insert(com.chin.stockanalysis.strategy.sector.UserFocusSectorEntity(sectorName = name, isActive = true))
                        dao.setActive(name, true)
                    } catch (e: Exception) {
                        Log.w(TAG, "注入关注板块 $name 失败: ${e.message}")
                    }
                }
            }

            // ② 引擎初始化（注册全部周期 enabled 策略）
            val engine = StrategyEngineHolder.get()
            val strategies: List<Strategy> = HoldingPeriod.entries.flatMap { p ->
                try { engine.getEnabledStrategiesByPeriod(p) } catch (e: Exception) { emptyList() }
            }.distinctBy { it.id }
            UseCaseLoader.init(ctx, strategies)
            val tradeDate = LocalDate.now().format(DATE_FMT)

            // ③-闭环 完整闭环交易系统（体系）：一次跑完 大盘研判 → 公共准备 →
            //    多策略严选 → AI 精选 → 周期×环境矩阵。
            //    2026-10-07：深度模式改跑此闭环（纯 DAG、零 LLM、可复现、三端同源），
            //    与「专家 = LLM 多子 Agent」彻底分工，解决二者原先只差 SHORT/MID 的困惑。
            if (useClosedLoop) {
                onProgress("完整闭环交易系统（豆包体系）执行中...")
                val r = UseCaseLoader.run(
                    "complete_closed_loop", tradeDate,
                    onNodeProgress = { _, node -> onProgress("闭环 · $node") }
                )
                if (!r.success) {
                    Log.w(TAG, "闭环执行失败: ${r.errors.values.firstOrNull()}")
                    return ""
                }
                val allOrders = r.stageOutputs.values
                    .mapNotNull { it as? OrderGenerationResult }
                    .flatMap { it.orders }
                    .distinctBy { it.stockCode }
                if (allOrders.isEmpty()) {
                    onProgress("闭环未产出通过选股的标的")
                    return ""
                }
                val today = LocalDate.now().format(DATE_FMT)
                val entities = allOrders.map { o ->
                    AiSelectedStockEntity(
                        stockCode = o.stockCode,
                        stockName = o.stockName,
                        source = "deep_closed_loop",
                        selectedDate = today,
                        score = 80,
                        reason = o.reason.take(60)
                    )
                }
                if (saveToAi) AppBackgroundRunner.saveAiSelectedStocks(ctx, entities)
                val elapsed = (System.currentTimeMillis() - t0) / 1000.0
                return buildString {
                    appendLine("⤵ 深度分析 · 完整闭环交易系统（豆包体系）")
                    if (sectors.isNotEmpty()) appendLine("关注板块：${sectors.joinToString("、")}")
                    appendLine("已保存 ${allOrders.size} 只到 AI 精选")
                    allOrders.take(10).forEach { o ->
                        appendLine("   ${o.stockName}(${o.stockCode}) ${o.buyPrice}  ${o.reason.take(26)}")
                    }
                    appendLine("耗时 ${elapsed}s；交易时间可在 工作台→一键建仓 下单执行")
                    appendLine("以上不构成投资建议")
                }
            }

            // ③ 市场公共研判（判断适合短线还是中线）
            onProgress("① 市场公共研判（大盘→风格→板块）执行中...")
            val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node ->
                onProgress("公共研判 · $node")
            })
            if (!common.success) {
                Log.w(TAG, "公共研判失败，跳过深度尾段: ${common.errors.values.firstOrNull()}")
                return ""
            }
            onProgress("② 公共研判完成，短线/中线选股中...")

            // ④ 短线 + 中线 usecase 并行（seed 播种）
            val picks = coroutineScope {
                listOf(
                    "short_term_period" to "短线",
                    "mid_term_period" to "中线"
                ).map { (id, name) ->
                    async {
                        val r = UseCaseLoader.run(
                            id, tradeDate,
                            onNodeProgress = { _, node -> onProgress("$name · $node") },
                            seedStageOutputs = common.stageOutputs
                        )
                        val orderGen = r.stageOutputs["n_orders"] as? OrderGenerationResult
                        val orders = orderGen?.orders ?: emptyList()
                        name to orders
                    }
                }.awaitAll()
            }

            // ⑤ 保存到 AI 精选
            val allOrders = picks.flatMap { it.second }.distinctBy { it.stockCode }
            if (allOrders.isEmpty()) {
                onProgress("短线/中线均无通过选股的标的")
                return ""
            }
            val today = LocalDate.now().format(DATE_FMT)
            val entities = allOrders.map { o ->
                AiSelectedStockEntity(
                    stockCode = o.stockCode,
                    stockName = o.stockName,
                    source = "deep_pipeline",
                    selectedDate = today,
                    score = 80,
                    reason = o.reason.take(60)
                )
            }
            if (saveToAi) AppBackgroundRunner.saveAiSelectedStocks(ctx, entities)

            // ⑥ 汇总文本
            val elapsed = (System.currentTimeMillis() - t0) / 1000.0
            buildString {
                appendLine("📈 深度建仓建议 · 已保存 ${allOrders.size} 只到 AI 精选")
                picks.forEach { (name, orders) ->
                    appendLine("• $name：${orders.size} 只")
                    orders.take(6).forEach { o ->
                        appendLine("   ${o.stockName}(${o.stockCode}) ${"%.2f".format(o.buyPrice)}  ${o.reason.take(26)}")
                    }
                }
                appendLine("⏱ 尾段耗时 ${elapsed}s；交易时间可在 工作台→一键建仓 下单执行")
                appendLine("以上不构成投资建议")
            }
        } catch (e: Exception) {
            Log.e(TAG, "深度尾段异常", e)
            ""
        }
    }
}
