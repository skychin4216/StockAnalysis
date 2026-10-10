package com.chin.stockanalysis.strategy.backtest

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.StockRealtime
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.StrategyEngine
import com.chin.stockanalysis.strategy.data.StockScreener
import com.chin.stockanalysis.strategy.models.ScreeningResult
import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.models.SignalAction
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * ## 历史交易日回测引擎
 *
 * 当用户选择"前N个交易日"时：
 * 1. 从 daily_snapshot 表读取各日期的历史数据
 * 2. 逐日转换为 StockRealtime → 执行策略筛选
 * 3. 自动对比下一个交易日的实际涨跌
 * 4. 生成准确率 + 平均收益报告
 *
 * ### 使用方式
 * ```kotlin
 * val engine = HistoricalBacktestEngine(context)
 * val report = engine.runHistoricalBacktest(
 *     strategies = strategies,
 *     tradingDays = 10  // 前10个交易日
 * )
 * // report.summary() → 显示每个策略的准确率/平均收益
 * ```
 */
class HistoricalBacktestEngine(private val context: Context) {

    /**
     * A 股交易成本常量
     * 买入成本：佣金万2.5（最低5元）+ 过户费（沪市万0.2，深市无）≈ 0.03%
     * 卖出成本：佣金万2.5 + 印花税万5 + 过户费 ≈ 0.08%
     * 滑点：小盘股约 0.1%-0.3%，大盘股 0.05%，取平均 0.15%
     * 单向总成本约 0.15%，双向约 0.3%
     */
    companion object {
        private const val TAG = "HistoricalBacktest"
        private val DATE_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd")
        /** 买入成本率（含滑点） */
        const val BUY_COST_RATE = 0.0015
        /** 卖出成本率（含印花税+滑点） */
        const val SELL_COST_RATE = 0.0015
    }

    private val db = StockDatabase.getInstance(context)

    /**
     * 执行历史回测
     * @param strategies 启用的策略列表
     * @param tradingDays 回测的天数（1/3/5/10/30/50/100）
     * @return 回测报告
     */
    suspend fun runHistoricalBacktest(
        strategies: List<Strategy>,
        tradingDays: Int,
        targetDate: String? = null
    ): HistoricalBacktestReport = withContext(Dispatchers.IO) {
        Log.i(TAG, "━━━ 开始历史回测: ${tradingDays}个交易日, ${strategies.size}个策略 ━━━")

        // 获取可用日期（targetDate 非空时锚定回溯终点，只取该日及之前的交易日）
        val fetched = db.dailySnapshotDao().getAvailableDates(tradingDays + 1)
        val allDates = if (targetDate != null) fetched.filter { it <= targetDate } else fetched
        if (allDates.size < 2) {
            Log.w(TAG, "历史数据不足: 至少需要2个交易日")
            return@withContext HistoricalBacktestReport.EMPTY
        }
        val dates = allDates.take(minOf(tradingDays + 1, allDates.size)).reversed()
        Log.i(TAG, "可用日期: ${dates.size}个 (${dates.first()} → ${dates.last()})")

        val strategyReports = mutableListOf<StrategyBacktestReport>()

        for (strategy in strategies) {
            val report = backtestOneStrategy(strategy, dates)
            if (report.totalDays > 0) strategyReports.add(report)
        }

        HistoricalBacktestReport(
            dateRange = "${dates.first()} ~ ${dates.last()}",
            totalDays = dates.size - 1,
            strategyReports = strategyReports.sortedByDescending { it.buyAccuracy }
        )
    }

    private suspend fun backtestOneStrategy(
        strategy: Strategy,
        dates: List<String>
    ): StrategyBacktestReport {
        var totalBuys = 0
        var correctBuys = 0
        var totalSignals = 0        // 所有信号（BUY+WATCH+HOLD）
        var totalCorrect = 0        // 所有信号中次日正确的
        var totalReturn = 0.0
        var maxGain = 0.0
        var maxLoss = 0.0
        var totalScanHits = 0

        val dayDetails = mutableListOf<DayBacktestDetail>()

        for (i in 0 until dates.size - 1) {
            val today = dates[i]
            val tomorrow = dates[i + 1]

            try {
                // 1. 从数据库读取当日历史数据
                val todaySnapshots = db.dailySnapshotDao().getByDate(today)
                if (todaySnapshots.isEmpty()) continue

                // 预加载前一天收盘价 Map，避免 N+1 查询
                val prevDayMap = if (i > 0) {
                    try {
                        db.dailySnapshotDao().getByDate(dates[i - 1])
                            .associate { it.code to it.close }
                    } catch (_: Exception) { emptyMap() }
                } else emptyMap()

                // 2. 转换为 StockRealtime
                val stockList = todaySnapshots.map { snap ->
                    StockRealtime(
                        code = snap.code, name = snap.name,
                        price = snap.close, open = snap.open,
                        yestClose = prevDayMap[snap.code]
                            ?: (snap.close / (1.0 + snap.changePct / 100.0)),
                        high = snap.high, low = snap.low,
                        volume = snap.volume, amount = snap.amount,
                        changePercent = snap.changePct,
                        changeAmount = snap.close * snap.changePct / 100,
                        timestamp = System.currentTimeMillis()
                    )
                }

                // 3. 执行策略筛选（直接调用打分逻辑）
                val signals = executeStrategyOnHistoricalData(strategy, stockList)
                Log.d(TAG, "  ${strategy.name} @ $today: ${stockList.size}只 → ${signals.size}信号")
                if (signals.isEmpty()) continue
                totalScanHits += signals.size

                // 4. 读取次日数据对比
                val tomorrowSnapshots = db.dailySnapshotDao().getByDate(tomorrow)
                if (tomorrowSnapshots.isEmpty()) continue

                var dayBuys = 0; var dayCorrect = 0
                var daySignals = 0; var daySignalCorrect = 0
                // 批量收集预测记录，最后一次性写入 DB，避免逐条 insert
                val predictionEntities = mutableListOf<StrategyPredictionEntity>()
                for (signal in signals.take(5)) {
                    val tomorrowSnap = tomorrowSnapshots.find { it.code == signal.stockCode } ?: continue
                    // 使用次日开盘价作为模拟成交价（修正未来函数：T日信号 → T+1日开盘价成交）
                    val actualPct = tomorrowSnap.changePct
                    // 扣除交易成本后的净收益（双向 0.3%）
                    val netPct = actualPct - (BUY_COST_RATE + SELL_COST_RATE) * 100
                    // WATCH/HOLD: 期望次日收涨（至少不跌）才视为"正确"
                    val isCorrect = when (signal.action) {
                        SignalAction.BUY -> netPct > 0
                        SignalAction.WATCH -> actualPct >= 0
                        SignalAction.HOLD -> actualPct >= -1.0
                        SignalAction.SELL -> actualPct < 0
                        else -> null
                    }

                    // 收集预测记录到列表
                    predictionEntities.add(
                        StrategyPredictionEntity(
                            strategyId = strategy.id, strategyName = strategy.name,
                            date = today, stockCode = signal.stockCode,
                            stockName = signal.stockName,
                            predictedScore = signal.signalStrength,
                            predictedAction = signal.action.name,
                            actualNextDayPct = actualPct,
                            wasCorrect = isCorrect,
                            deviation = actualPct - 5.0
                        )
                    )

                    // 统计所有信号（不仅仅是BUY）
                    daySignals++
                    totalSignals++
                    if (isCorrect == true) {
                        daySignalCorrect++
                        totalCorrect++
                    }

                    if (signal.action == SignalAction.BUY) {
                        dayBuys++
                        if (isCorrect == true) dayCorrect++
                        totalReturn += netPct
                        if (netPct > maxGain) maxGain = netPct
                        if (netPct < maxLoss) maxLoss = netPct
                    }
                }
                // 批量写入预测记录到 DB
                if (predictionEntities.isNotEmpty()) {
                    try { db.strategyPredictionDao().insertAll(predictionEntities) }
                    catch (e: Exception) { Log.w(TAG, "批量写入预测记录失败: ${e.message}") }
                }

                totalBuys += dayBuys
                correctBuys += dayCorrect

                if (daySignals > 0) {
                    dayDetails.add(DayBacktestDetail(
                        date = today, buys = daySignals, correct = daySignalCorrect,
                        avgReturn = if (totalBuys > 0) totalReturn / totalBuys else actualReturnForDay(dayBuys, dayCorrect, signals, tomorrowSnapshots),
                        stocks = signals.map { "${it.stockCode} ${it.stockName}" }
                    ))
                }
            } catch (e: Exception) {
                Log.w(TAG, "回测异常 $today: ${e.message}")
            }
        }

        return StrategyBacktestReport(
            strategyId = strategy.id,
            strategyName = strategy.name,
            totalDays = dates.size - 1,
            totalBuys = totalSignals,         // 改用总信号数
            correctBuys = totalCorrect,        // 总正确数
            buyAccuracy = if (totalSignals > 0) totalCorrect.toFloat() / totalSignals else 0f,
            avgReturn = if (totalBuys > 0) totalReturn / totalBuys else 0.0,
            maxGain = maxGain,
            maxLoss = maxLoss,
            totalHits = totalScanHits,
            dayDetails = dayDetails
        )
    }

    /** 计算当天信号的平均实际涨幅 */
    private fun actualReturnForDay(
        dayBuys: Int, dayCorrect: Int,
        signals: List<com.chin.stockanalysis.strategy.models.StrategySignal>,
        tomorrowSnapshots: List<DailySnapshotEntity>
    ): Double {
        if (signals.isEmpty()) return 0.0
        val returns = mutableListOf<Double>()
        for (sig in signals) {
            val snap = tomorrowSnapshots.find { it.code == sig.stockCode } ?: continue
            returns.add(snap.changePct)
        }
        return if (returns.isNotEmpty()) returns.average() else 0.0
    }

    /**
     * 在历史数据上执行策略筛选
     * 直接调用策略的算分逻辑，不依赖 StockScreener API
     */
    private suspend fun executeStrategyOnHistoricalData(
        strategy: Strategy,
        stockList: List<StockRealtime>
    ): List<StrategySignal> {
        return try {
            // 调用 screenWithData 使用历史预加载数据，避免实时 API
            val result = strategy.screenWithData(stockList)
            result.getOrNull()?.signals ?: emptyList()
        } catch (e: Exception) {
            Log.w(TAG, "策略执行异常 ${strategy.id}: ${e.message}")
            emptyList()
        }
    }
}

// ══════════════════════════════════════
// 回测结果模型
// ══════════════════════════════════════

data class HistoricalBacktestReport(
    val dateRange: String,
    val totalDays: Int,
    val strategyReports: List<StrategyBacktestReport>
) {
    companion object { val EMPTY = HistoricalBacktestReport("", 0, emptyList()) }

    fun summary(): String = buildString {
        appendLine("━━━ 📊 策略历史回测报告 ━━━")
        appendLine("期间: $dateRange ($totalDays 个交易日)")
        appendLine()
        for ((i, report) in strategyReports.withIndex()) {
            appendLine("${i + 1}. ${report.strategyName}")
            appendLine("   准确率: ${"%.1f".format(report.buyAccuracy * 100)}% (${report.correctBuys}/${report.totalBuys})")
            appendLine("   平均收益: ${"%.2f".format(report.avgReturn)}%")
            appendLine("   最大收益: ${"%.2f".format(report.maxGain)}% | 最大亏损: ${"%.2f".format(report.maxLoss)}%")
            appendLine("   评级: ${report.grade}")
        }
    }
}

data class StrategyBacktestReport(
    val strategyId: String,
    val strategyName: String,
    val totalDays: Int,
    val totalBuys: Int,
    val correctBuys: Int,
    val buyAccuracy: Float,
    val avgReturn: Double,
    val maxGain: Double,
    val maxLoss: Double,
    val totalHits: Int,
    val dayDetails: List<DayBacktestDetail> = emptyList()
) {
    val grade: String get() = when {
        buyAccuracy >= 0.7f && avgReturn > 2.0 -> "A (优秀)"
        buyAccuracy >= 0.55f && avgReturn > 0 -> "B (良好)"
        buyAccuracy >= 0.4f -> "C (一般)"
        else -> "D (待优化)"
    }
}

data class DayBacktestDetail(
    val date: String,
    val buys: Int,
    val correct: Int,
    val avgReturn: Double,
    val stocks: List<String> = emptyList()
)
