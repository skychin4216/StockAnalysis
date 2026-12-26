package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.StockRealtime
import com.chin.stockanalysis.stock.data.StockDataSourceFactory
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.trading.PositionSync
import com.chin.stockanalysis.config.DataModes
import kotlin.math.abs
import java.time.LocalDate
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine

/** 做T板块闸：板块当日跌幅≤此值(%)时禁止正T低吸（避免接飞刀） */
private const val TT_SECTOR_WEAK_PCT = -2.0

/** 做T强共振阈值：末根 ±2 日内 ≥3 个指标同向 = 强共振（回测胜率 55~59%、盈亏比 1.5~1.6，强于单信号） */
private const val RESONANCE_MIN_SIGNALS = 3

/**
 * 开盘跳空缺口做T决策（2026-09-25 新增）
 *
 * 规则表与 Python `smalltools/_t_decision.py` **完全一致**（同一份实证依据：
 * `smalltools/_gap_t_study.py`，2020-01-01 起 688 只全池，无未来函数）。
 *
 * 实证要点（详见 docs/选股思路/03_技术形态与量价/做T与自动买卖完整方案.md）：
 *  - 低开 -1~-5%：收阳率 53.5~54.3% → **正T 方向对**；但下影 1.08~1.58%
 *    ⇒ 开盘后还要再探约 1%，**必须等回踩企稳再买，不是开盘无脑接**。
 *  - 高开 +0.5~3%：open→close 仍为正(+0.06~0.16%) ⇒ 开盘直接卖会卖飞，
 *    **等早盘冲高（上影 1.1~1.7%）再卖**。
 *  - 高开 ≥+5%：收阳率仅 35.9%、下影(2.42) > 上影(2.04) ⇒ **高开即最高，开盘就卖**。
 *  - 大盘 CRASH：收阳率掉到 30.5~41.7% ⇒ **暴跌日一律只做反T，不接低开**。
 *
 * @param action  T_BUY(正T) / RT_SELL(反T) / HOLD(观察不做)
 * @param confDelta 对既有信号的置信度增减（同向 +10、反向 -20、HOLD -25）
 * @param note    依据文案（直接进推送/UI）
 * @param waitFor 执行提示：等回踩买 / 等冲高卖 / 开盘直接成交
 */
data class GapTDecision(
    val action: String,
    val confDelta: Int,
    val note: String,
    val waitFor: String
)

/** 开盘缺口 %（负=低开） */
fun gapPctOf(prevClose: Double, openPrice: Double): Double =
    if (prevClose > 0 && openPrice > 0) (openPrice / prevClose - 1.0) * 100 else 0.0

/**
 * 缺口 × 大盘状态 → 做T方向决策（与 _t_decision.decide() 同表，自上而下首个命中）。
 *
 * @param marketCrash 大盘是否暴跌（CRASH）。APP 侧代理：上证实时跌幅 ≤ -3%；
 *                    Python 侧用三指数近 6 日跌幅 ≤ -4%（_full_cycle_backtest.market_state）。
 */
fun gapTDecision(gap: Double, marketCrash: Boolean, launchCoef: Double = 1.0): GapTDecision {
    val d = when {
        marketCrash -> GapTDecision(
            "RT_SELL", 0,
            "大盘暴跌：收阳率仅30~42%、open→close全负，一律先卖后买，不接低开", "开盘附近直接卖")
        gap >= 5.0 -> GapTDecision(
            "RT_SELL", 0,
            "≥+5%大幅高开：收阳率仅35.9%、下影>上影，高开即最高，开盘就卖", "开盘附近直接卖")
        gap >= 3.0 -> GapTDecision(
            "RT_SELL", 0,
            "+3~5%高开：open→close仍+0.24%，开盘卖会卖飞，等冲高(上影2.0%)卖", "等冲高再卖")
        gap >= 0.5 -> GapTDecision(
            "RT_SELL", 0,
            "+0.5~3%高开：收阳率46%、open→close仍为正，等早盘冲高(上影1.1~1.7%)卖", "等早盘冲高再卖")
        gap >= -0.5 -> GapTDecision(
            "HOLD", 0, "平开：收阳率48.4%，正反T都无边际，按支撑/阻力与时段决定", "观察")
        gap >= -1.0 -> GapTDecision(
            "HOLD", 0, "-0.5~-1%微低开：open→close仅+0.25%，扣成本0.3%后不划算", "观察")
        gap >= -5.0 -> GapTDecision(
            "T_BUY", 0,
            "-1~-5%低开：收阳率53.5~54.3%方向对；下影1.08~1.58%说明开盘后还要再探约1%", "等回踩企稳再买")
        else -> GapTDecision(
            "T_BUY", 0,
            "≤-5%深低开：正T空间最大(6.39%)但收阳率仅48.7%，快进快出，冲高必走", "等回踩买+冲高必走")
    }
    // 龙头启动软提示（2026-11-13 落地）：仅标注，绝不翻转 action。
    // launchCoef<1 → 板块已启动/已透支，谨慎；=1 中性。
    return if (launchCoef == 1.0) d
    else d.copy(note = d.note + " · 龙头启动软提示(×%.2f)".format(launchCoef))
}

/**
 * 缺口决策对某条做T分支的置信度增减：
 *   HOLD(该缺口档不划算) → -25（重罚，基本不触发）
 *   与缺口档同向         → +10
 *   与缺口档反向         → -20（如 CRASH 日低吸、深低开高抛）
 */
fun gapConfDelta(decisionAction: String, branchAction: String): Int = when (decisionAction) {
    "HOLD" -> -25
    branchAction -> 10
    else -> -20
}

/**
 * 做T信号
 */
data class TTradeSignal(
    val stockCode: String,
    val stockName: String,
    val signalType: TTradeType,
    val suggestedPrice: Double,
    val targetPrice: Double,      // 目标配对价格
    val quantity: Int,            // 建议数量（底仓的30%-50%）
    val reason: String,
    val expectedProfitPct: Double, // 预期收益率
    val periodType: String = "",   // 所属周期
    // ── v2 增强：趋势分析 ──
    val trendDirection: String = "",  // "准备上升" / "准备下跌" / "上升中" / "下跌中" / "盘整"
    val rsi: Double = 50.0,
    val volumeRatio: Double = 1.0,   // 量比（今日/5日均量）
    val patternName: String = "",     // 匹配到的K线形态名称
    val patternDirection: String = "", // "BULLISH" / "BEARISH"
    val confidence: Int = 50,         // 信号置信度 0-100
    // ── v5 增强：5-7日高低点区间（指导高弹性股票做T的低吸/高抛区间）──
    val lowZoneLow: Double = 0.0,     // 近5-7日低吸区间下沿（近N日最低价）
    val lowZoneHigh: Double = 0.0,    // 近5-7日低吸区间上沿（近N日低点均值）
    val highZoneLow: Double = 0.0,    // 近5-7日高抛区间下沿（近N日高点均值）
    val highZoneHigh: Double = 0.0,   // 近5-7日高抛区间上沿（近N日最高价）
    val inLowZone: Boolean = false,   // 当前价是否位于低吸区间（可大胆买入）
    val inHighZone: Boolean = false,  // 当前价是否位于高抛区间（可大胆卖出）
    val zoneDays: Int = 0             // 统计区间天数（5-7）
)

/**
 * 做T交易类型
 *
 * - T_BUY  ：做T买入（开仓腿），日内低买，等待高卖配对
 * - T_SELL ：做T卖出（配对腿），卖出之前做T买入的仓位，锁定利润
 * - RT_SELL：反T卖出（开仓腿），日内高卖底仓，等待低买回配对
 * - RT_BUY ：反T买回（配对腿），买回之前反T卖出的仓位，锁定利润
 */
enum class TTradeType(val label: String, val desc: String) {
    T_BUY("做T买入", "低买后当日高卖"),
    T_SELL("做T卖出", "卖出之前做T买入的仓位"),
    RT_SELL("反T卖出", "高卖后当日低买回"),
    RT_BUY("反T买回", "买回之前反T卖出的仓位")
}

/**
 * 做T统计
 */
data class TTradeStats(
    val openCount: Int,
    val totalProfit: Double,
    val winRate: Double,
    val totalTrades: Int,
    // 2026-11-12：做T/反T 分拆
    val tCount: Int = 0,          // 正T 完成笔数（开仓腿 T_BUY）
    val tWin: Int = 0,            // 正T 盈利笔数
    val tProfit: Double = 0.0,    // 正T 累计盈亏
    val rtCount: Int = 0,         // 反T 完成笔数（开仓腿 RT_SELL）
    val rtWin: Int = 0,           // 反T 盈利笔数
    val rtProfit: Double = 0.0    // 反T 累计盈亏
)

/**
 * 做T/反T 引擎
 *
 * 在持有底仓的前提下，利用日内波动进行高抛低吸：
 * - 做T：价格接近支撑位时买入，反弹至阻力位卖出
 * - 反T：价格接近阻力位时卖出，回落至支撑位买回
 *
 * 每次做T不改变底仓总量，仅赚取日内差价。
 */
class TTradeEngine(private val context: Context) {

    /**
     * 生成做T信号（v2 - 增强版：RSI + 量能 + K线形态 + 趋势方向）
     * @param stockCode 股票代码
     * @param basePositionQty 底仓数量
     * @param periodType 周期类型
     * @return 做T信号列表
     */
    /**
     * 板块闸：取该票所属板块当日涨跌幅最差者（实时板块涨跌，非日K）。
     * 板块弱势时做T 禁止正T低吸（避免接飞刀）。
     */
    private suspend fun getSectorChangePctFor(code: String): Double? = try {
        val db = StockDatabase.getInstance(context)
        val date = LocalDate.now().toString()
        val nameToChg = db.sectorDailyRecordDao().getByDate(date)
            .associate { it.sectorName to it.changePct }
        if (nameToChg.isEmpty()) null
        else {
            val chgs = db.sectorStockDao().getSectorNamesByStockCode(code).mapNotNull { nameToChg[it] }
            if (chgs.isEmpty()) null else chgs.minOrNull()
        }
    } catch (_: Exception) { null }

    /**
     * 2026-12-16 用户口径：**持仓需满 T+1 才有做T信号**。
     *
     * 今天刚买入的票（如德龙汇能）当天就出做T信号 → 违反 A 股 T+1（当日买入不可当日卖出）。
     * 判定：real_positions.buyDate == 今天即视为 T+0 新仓 → 不产出任何做T信号
     * （正T买入腿同样不做，避免当日买入再当日卖出）。
     */
    private suspend fun isBoughtToday(stockCode: String): Boolean {
        return try {
            val db = StockDatabase.getInstance(context)
            val today = LocalDate.now().toString()
            val bare = stockCode.takeLast(6)
            db.realPositionDao().activePositions()
                .firstOrNull { it.stockCode.takeLast(6) == bare }
                ?.buyDate?.take(10) == today
        } catch (_: Exception) {
            false
        }
    }

    /**
     * T+1 可卖底仓数量（2026-11-19 修「刚买入就被提示反T卖出」）。
     *
     * A股 T+1：当日买入的股份当日不可卖出。传入的 basePositionQty 是 total（含当日新建仓/加仓），
     * 反T卖出(RT_SELL)只能基于昨日及以前的可卖持仓。这里汇总两类「当日买入且尚未卖出」的数量并扣除：
     *  ① strategy_trade_orders 当日 trade_date 且 status ∈ {BUYING,PENDING,HOLDING}（当日建仓单）；
     *  ② t_trade_records 当日 trade_date 且 tradeType ∈ {T_BUY,RT_BUY}（当日做T买入配对腿）。
     * 余量不足一手返回 0（不产生任何卖出信号）。查询异常时保守返回 total（不影响正常老仓做T）。
     */
    private suspend fun sellableBaseQty(stockCode: String, totalQty: Int): Int {
        if (totalQty <= 0) return 0
        return try {
            val db = StockDatabase.getInstance(context)
            val today = LocalDate.now().toString()
            val bare = stockCode.takeLast(6)
            var todayBuy = 0
            // ① 当日建仓单（未卖出）
            try {
                todayBuy += db.strategyTradeOrderDao().getByDate(today)
                    .filter { it.stockCode.takeLast(6) == bare && it.status in setOf("BUYING", "PENDING", "HOLDING") }
                    .sumOf { it.quantity }
            } catch (_: Exception) {}
            // ② 当日做T买入配对腿（T+1：当日买入不可当日卖出）
            try {
                todayBuy += db.tTradeRecordDao().getByCode(stockCode, 30)
                    .filter { it.tradeDate == today && it.tradeType in setOf("T_BUY", "RT_BUY") && it.status == "OPEN" }
                    .sumOf { it.quantity }
            } catch (_: Exception) {}
            // ③ 2026-12-16：真实持仓的 buyDate == 今天（手工录入 / 券商同步的真实持仓
            //    没有对应的 strategy_trade_orders / t_trade_records → 上面两项查不到
            //    → 当日买入量被当成 0 → 仍出反T卖出信号）。这里补上。
            try {
                val pos = db.realPositionDao().activePositions()
                    .firstOrNull { it.stockCode.takeLast(6) == bare }
                if (pos != null && pos.buyDate.take(10) == today) {
                    todayBuy += pos.quantity
                }
            } catch (_: Exception) {}
            (totalQty - todayBuy).coerceAtLeast(0)
        } catch (_: Exception) {
            totalQty
        }
    }

    suspend fun generateSignals(
        stockCode: String,
        basePositionQty: Int,
        periodType: String,
        realtime: StockRealtime? = null
    ): List<TTradeSignal> {
        // 做T阈值参数（PC 端 walk-forward 拟合，见 backtest_params.json t_trade 区块）
        val p = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader
            .tTradeParams(context)
        val db = StockDatabase.getInstance(context)
        // 2026-11-20：统一消毒（脏 high 会让振幅/做T区间/模拟结算失真）
        val snaps = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
            db.dailySnapshotDao().getByCode(stockCode, 60).sortedBy { it.date })
        if (snaps.size < 10) return emptyList()

        // 2026-12-16 用户口径：持仓需满 T+1 才有做T信号（今日买入 → 不出任何做T信号）
        if (isBoughtToday(stockCode)) {
            Log.i("TTradeEngine", "跳过做T $stockCode: 今日买入，持仓未满 T+1")
            return emptyList()
        }

        // ── v3 弹性识别：低波动股票（如银行/中字头）波动太小无做T差价，直接跳过 ──
        val avgAmplitudePct = avgDailyAmplitudePct(snaps)
        if (avgAmplitudePct < p.minDailyAmplitudePct) {
            Log.i("TTradeEngine", "跳过做T ${stockCode}: 20日平均振幅 ${"%.2f".format(avgAmplitudePct)}% < ${p.minDailyAmplitudePct}%（低弹性不适合做T）")
            return emptyList()
        }
        val isHighElasticity = avgAmplitudePct >= p.highElasticityAmplitudePct

        val signals = mutableListOf<TTradeSignal>()
        val latest = snaps.last()
        val stockName = latest.name

        // ── v6 模式驱动实时价（2026-10-09）：realtime 由调用方传入(日内流水线已持有)时优先；
        //    否则按全局模式自取——LIVE→券商api(禁止回退)，BACKTEST→离线快照（模拟回溯接离线接口）──
        val rt = realtime ?: DataModes.resolveRealtime(stockCode, latest.close, latest.volume)
        val curPrice = rt.price
        val curVol = rt.volume
        val sectorChg = getSectorChangePctFor(stockCode)
        val sectorWeak = sectorChg != null && sectorChg <= TT_SECTOR_WEAK_PCT
        if (DataModes.isLive()) Log.i("TTradeEngine", "做T实时价(券商) ${stockCode}: price=${"%.2f".format(curPrice)} 板块闸=${"%.2f".format(sectorChg ?: 999.0)}%")
        else Log.i("TTradeEngine", "做T实时价(离线快照) ${stockCode}: price=${"%.2f".format(curPrice)}")

        // ── 基础均线和价位 ──
        val ma5 = snaps.takeLast(5).map { it.close }.average()
        val ma10 = snaps.takeLast(10).map { it.close }.average()
        val ma20 = snaps.takeLast(minOf(20, snaps.size)).map { it.close }.average()
        val window20 = snaps.takeLast(minOf(20, snaps.size))
        val recentLow = window20.map { it.low }.minOrNull() ?: latest.close
        val recentHigh = window20.map { it.high }.maxOrNull() ?: latest.close
        val avgBody = snaps.takeLast(10).map { abs(it.close - it.open) }.average()

        // ── v5: 5-7 日高低点区间（低吸/高抛参考）──
        // 取最近 5-7 个交易日：低位区间 = [近N日最低价, 近N日低点均值]，高位区间 = [近N日高点均值, 近N日最高价]
        val zoneDays = minOf(7, maxOf(5, snaps.size - 1)).coerceIn(5, 7)
        val windowZone = snaps.takeLast(zoneDays)
        val zoneLowMin = windowZone.map { it.low }.minOrNull() ?: recentLow
        val zoneLowAvg = windowZone.map { it.low }.average()
        val zoneHighAvg = windowZone.map { it.high }.average()
        val zoneHighMax = windowZone.map { it.high }.maxOrNull() ?: recentHigh
        val lowZoneLow = zoneLowMin
        val lowZoneHigh = zoneLowAvg
        val highZoneLow = zoneHighAvg
        val highZoneHigh = zoneHighMax
        // 当前价是否落入区间（含约 0.5% 缓冲）
        val inLowZone = curPrice in lowZoneLow..(lowZoneHigh * 1.01)
        val inHighZone = curPrice in (highZoneLow * 0.99)..highZoneHigh

        // 支撑位和阻力位（系数来自 PC 拟合参数）
        val supportPrice = listOf(recentLow, ma5 * p.supportMa5Factor, ma10 * p.supportMa10Factor).maxOrNull() ?: latest.close
        val resistancePrice = listOf(recentHigh, ma5 * p.resistanceMa5Factor, ma10 * p.resistanceMa10Factor).minOrNull() ?: latest.close

        // ── v2 增强分析 ──
        val closes = snaps.map { it.close }
        val rsi = com.chin.stockanalysis.strategy.analysis.RsiCalculator.compute(closes)
        val vol5 = snaps.takeLast(5).map { it.volume }.average()
        val volumeRatio = if (vol5 > 0) curVol / vol5 else 1.0

        // K线形态检测
        val patterns = com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.detect(snaps)
        val topPattern = patterns.maxByOrNull { it.kStrength }
        val patternName = topPattern?.patternName ?: ""
        val patternDir = topPattern?.direction?.name ?: ""

        // 趋势方向判断
        val trendDir = analyzeTrendDirection(snaps, ma5, ma10, ma20, rsi, topPattern)
        // 2026-12-26 回测（smalltools/bt/t_patrol_bt.py，t_recs 85 条）：
        //   T_BUY 支撑低吸 3日 -2.10%/方向胜43%；其中趋势「下跌中」n=17 均 -6.37%（胜17.6%），
        //   剔除后其余 T_BUY n=36 均 -0.08%（胜55.6%）→ 只在止跌企稳区做正T低吸，不接下跌中飞刀。
        val tBuyTrendOk = trendDir != "下跌中"

        // 做T数量：底仓的 tQtyRatio（默认 40%），四舍五入到整手；不足一手或底仓不足一手时不触发
        val tQty = if (basePositionQty >= 100) {
            minOf((basePositionQty * p.tQtyRatio).toInt() / 100 * 100, basePositionQty / 100 * 100)
        } else 0

        // ── T+1 风控（2026-11-19 修「刚买入就反T卖出」）：反T卖出只能用【可卖底仓】 ──
        // 当日买入的股份 T+1 不可卖。basePositionQty 是总持仓（含当日买入），直接拿来算 RT_SELL
        // 会对当日新建仓/当日加仓部分发出卖出信号（海尔智家当天买入即被提示反T卖出）。
        // sellableBaseQty 扣除当日买入量；T_BUY（买入）不受 T+1 限制，仍用总仓背景。
        val sellableQty = sellableBaseQty(stockCode, basePositionQty)
        val rtSellQty = if (sellableQty >= 100) {
            minOf((sellableQty * p.tQtyRatio).toInt() / 100 * 100, sellableQty / 100 * 100)
        } else 0

        // ── 做T买入信号 ──
        if (supportPrice > 0) {
            val priceToSupport = (latest.close - supportPrice) / supportPrice
            if (priceToSupport < p.nearSupportThreshold && tQty > 0 && tBuyTrendOk) {
                val targetPrice = ma5
                val expectedPct = (targetPrice - latest.close) / latest.close * 100
                if (expectedPct > p.minExpectedProfitPct) {
                    // 置信度评分
                    var conf = p.baseConfidence
                    val reasons = mutableListOf<String>()
                    reasons.add("接近支撑位 ${"%.2f".format(supportPrice)}")
                    if (isHighElasticity) {
                        conf += p.elasticityConfBonus
                        reasons.add("高弹性(振幅${"%.1f".format(avgAmplitudePct)}%)适合做T")
                    }

                    if (rsi < p.rsiOversold) { conf += p.confRsiOversold; reasons.add("RSI超卖${"%.0f".format(rsi)}") }
                    else if (rsi < p.rsiLow) { conf += p.confRsiLow; reasons.add("RSI偏低${"%.0f".format(rsi)}") }
                    else if (rsi > p.rsiOverbought) { conf += p.confRsiOverbought; reasons.add("⚠️RSI超买${"%.0f".format(rsi)}") }

                    // 位置拐点闸（2026-12-01，镜像 PC _t_position_gate；默认 report 软提示，不硬拦截）
                    val posReadings = PositionGate.evaluate(snaps)
                    if (posReadings != null) {
                        val posTag = buildString {
                            if (posReadings.percentB != null) append("%%b%.2f".format(posReadings.percentB))
                            if (posReadings.j != null) append(if (isNotEmpty()) "/" else "").append("J%.0f".format(posReadings.j))
                            if (posReadings.rsi6 != null) append(if (isNotEmpty()) "/" else "").append("RSI6%.0f".format(posReadings.rsi6))
                        }
                        if (posReadings.overbought) {
                            conf -= 10
                            reasons.add("⚠️位置超买($posTag)不宜低吸")
                        } else if (posReadings.valley) {
                            conf += 8
                            reasons.add("✔波谷低吸区($posTag)")
                        }
                    }

                    if (volumeRatio < p.volumeShrink) { conf += p.confVolumeShrink; reasons.add("缩量回调") }
                    if (volumeRatio > p.volumeSurge) { conf += p.confVolumeSurge; reasons.add("⚠️放量异常") }

                    if (topPattern?.direction == com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.Direction.BULLISH) {
                        conf += p.confPatternBullish; reasons.add("K线形态:$patternName(看多)")
                    } else if (topPattern?.direction == com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.Direction.BEARISH) {
                        conf += p.confPatternBearish; reasons.add("⚠️K线形态:$patternName(看空)")
                    }

                    if (trendDir.contains("上升")) { conf += p.confTrendUp; reasons.add("趋势:$trendDir") }
                    if (trendDir.contains("下跌")) { conf += p.confTrendDown; reasons.add("⚠️趋势:$trendDir") }

                    conf = conf.coerceIn(0, 100)

                    // v5: 低吸区间提示 — 当前价位于近N日低位区时大胆买入
                    if (inLowZone) {
                        conf = (conf + p.elasticityConfBonus).coerceIn(0, 100)
                        reasons.add("✔近${zoneDays}日低吸区(${"%.2f".format(lowZoneLow)}~${"%.2f".format(lowZoneHigh)})可大胆买")
                    } else if (inHighZone) {
                        reasons.add("⚠️近${zoneDays}日高抛区(${"%.2f".format(highZoneLow)}~${"%.2f".format(highZoneHigh)})不宜追高")
                    }

                    conf = conf.coerceIn(0, 100)

                    signals.add(
                        TTradeSignal(
                            stockCode = stockCode, stockName = stockName,
                            signalType = TTradeType.T_BUY,
                            suggestedPrice = latest.close, targetPrice = targetPrice,
                            quantity = tQty,
                            reason = reasons.joinToString("；"),
                            expectedProfitPct = expectedPct, periodType = periodType,
                            trendDirection = trendDir, rsi = rsi,
                            volumeRatio = volumeRatio, patternName = patternName,
                            patternDirection = patternDir, confidence = conf,
                            lowZoneLow = lowZoneLow, lowZoneHigh = lowZoneHigh,
                            highZoneLow = highZoneLow, highZoneHigh = highZoneHigh,
                            inLowZone = inLowZone, inHighZone = inHighZone, zoneDays = zoneDays
                        )
                    )
                }
            }
        }

        // ── 反T卖出信号 ──
        if (resistancePrice > 0) {
            val priceToResistance = (resistancePrice - latest.close) / resistancePrice
            if (priceToResistance < p.nearResistanceThreshold && rtSellQty > 0) {
                val targetPrice = ma5
                val expectedPct = (latest.close - targetPrice) / latest.close * 100
                if (expectedPct > p.minExpectedProfitPct) {
                    var conf = p.baseConfidence
                    val reasons = mutableListOf<String>()
                    reasons.add("接近阻力位 ${"%.2f".format(resistancePrice)}")
                    if (isHighElasticity) {
                        conf += p.elasticityConfBonus
                        reasons.add("高弹性(振幅${"%.1f".format(avgAmplitudePct)}%)适合做T")
                    }

                    if (rsi > p.rtRsiOverbought) { conf += p.rtConfRsiOverbought; reasons.add("RSI超买${"%.0f".format(rsi)}") }
                    else if (rsi > p.rtRsiHigh) { conf += p.rtConfRsiHigh; reasons.add("RSI偏高${"%.0f".format(rsi)}") }
                    else if (rsi < p.rtRsiOversold) { conf += p.rtConfRsiOversold; reasons.add("⚠️RSI超卖${"%.0f".format(rsi)}") }

                    if (volumeRatio > p.rtVolumeRise) { conf += p.rtConfVolumeRise; reasons.add("放量冲高") }
                    if (volumeRatio < p.rtVolumeDry) { conf += p.rtConfVolumeDry; reasons.add("⚠️缩量无力") }

                    if (topPattern?.direction == com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.Direction.BEARISH) {
                        conf += p.rtConfPatternBearish; reasons.add("K线形态:$patternName(看空)")
                    } else if (topPattern?.direction == com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.Direction.BULLISH) {
                        conf += p.rtConfPatternBullish; reasons.add("⚠️K线形态:$patternName(看多)")
                    }

                    if (trendDir.contains("下跌")) { conf += p.rtConfTrendDown; reasons.add("趋势:$trendDir") }
                    if (trendDir.contains("上升")) { conf += p.rtConfTrendUp; reasons.add("⚠️趋势:$trendDir") }

                    // v5: 高抛区间提示 — 当前价位于近N日高位区时大胆卖出
                    if (inHighZone) {
                        conf = (conf + p.elasticityConfBonus).coerceIn(0, 100)
                        reasons.add("✔近${zoneDays}日高抛区(${"%.2f".format(highZoneLow)}~${"%.2f".format(highZoneHigh)})可大胆卖")
                    } else if (inLowZone) {
                        reasons.add("⚠️近${zoneDays}日低吸区(${"%.2f".format(lowZoneLow)}~${"%.2f".format(lowZoneHigh)})不宜杀跌")
                    }

                    conf = conf.coerceIn(0, 100)

                    signals.add(
                        TTradeSignal(
                            stockCode = stockCode, stockName = stockName,
                            signalType = TTradeType.RT_SELL,
                            suggestedPrice = latest.close, targetPrice = targetPrice,
                            quantity = rtSellQty,
                            reason = reasons.joinToString("；"),
                            expectedProfitPct = expectedPct, periodType = periodType,
                            trendDirection = trendDir, rsi = rsi,
                            volumeRatio = volumeRatio, patternName = patternName,
                            patternDirection = patternDir, confidence = conf,
                            lowZoneLow = lowZoneLow, lowZoneHigh = lowZoneHigh,
                            highZoneLow = highZoneLow, highZoneHigh = highZoneHigh,
                            inLowZone = inLowZone, inHighZone = inHighZone, zoneDays = zoneDays
                        )
                    )
                }
            }
        }

        // ── 配对腿信号 ──
        val today = java.time.LocalDate.now().toString()
        val openTrades = db.tTradeRecordDao().getOpenTrades(periodType)
            .filter { it.stockCode == stockCode }
            // B1: A股T+1 — 当日做T买入(T_BUY)不可当日卖出配对，须隔日方可卖出
            .filter { !(it.tradeType == "T_BUY" && it.tradeDate == today) }
        for (openTrade in openTrades) {
            val pairUp = 1 + p.pairProfitPct / 100    // 做T卖出目标（默认 +0.5%）
            val pairDown = 1 - p.pairProfitPct / 100  // 反T买回目标（默认 -0.5%）
            when (openTrade.tradeType) {
                "T_BUY" -> {
                    if (latest.close >= openTrade.price * pairUp) {
                        signals.add(
                            TTradeSignal(
                                stockCode = stockCode, stockName = stockName,
                                signalType = TTradeType.T_SELL,
                                suggestedPrice = latest.close, targetPrice = openTrade.price * pairUp,
                                quantity = openTrade.quantity,
                                reason = "做T买入(${openTrade.price})已到目标，卖出配对锁定利润；趋势:$trendDir",
                                expectedProfitPct = (latest.close - openTrade.price) / openTrade.price * 100,
                                periodType = periodType,
                                trendDirection = trendDir, rsi = rsi,
                                volumeRatio = volumeRatio, confidence = 80
                            )
                        )
                    }
                }
                "RT_SELL" -> {
                    if (latest.close <= openTrade.price * pairDown) {
                        signals.add(
                            TTradeSignal(
                                stockCode = stockCode, stockName = stockName,
                                signalType = TTradeType.RT_BUY,
                                suggestedPrice = latest.close, targetPrice = openTrade.price * pairDown,
                                quantity = openTrade.quantity,
                                reason = "反T卖出(${openTrade.price})已到目标，买回配对锁定利润；趋势:$trendDir",
                                expectedProfitPct = (openTrade.price - latest.close) / openTrade.price * 100,
                                periodType = periodType,
                                trendDirection = trendDir, rsi = rsi,
                                volumeRatio = volumeRatio, confidence = 80
                            )
                        )
                    }
                }
            }
        }

        // ── ≥3 强共振做T触发（2026-11-15）：末根 ±2 日内 ≥3 指标同向给买/卖点 = 强共振（胜率55~59%、盈亏比1.5~1.6，强于单信号）──
        // 作独立做T触发：即使不在严格支撑/阻力位，强共振也触发正T低吸(T_BUY)/反T高抛(RT_SELL)。复用 TechSignalEngine 7 信号（与共振卡/PC 同口径）。
        val (resBuyN, resSellN) = resonanceAtLast(snaps)
        // 2026-12-26 信号日细化口径：买腿 当天买>=3 且当天卖=0（同日卖点→买点失效）；卖腿对称
        val resBuyOk = resSellN == 0 && resBuyN >= RESONANCE_MIN_SIGNALS
        val resSellOk = resBuyN == 0 && resSellN >= RESONANCE_MIN_SIGNALS
        if (tQty > 0) {
            val alreadyTBuy = signals.any { it.signalType == TTradeType.T_BUY }
            val alreadyRTSell = signals.any { it.signalType == TTradeType.RT_SELL }
            if (resBuyOk && !alreadyTBuy && tBuyTrendOk) {
                val conf = (60 + (resBuyN - RESONANCE_MIN_SIGNALS) * 8).coerceIn(0, 95)
                val ePct = if (ma5 > 0) (ma5 - latest.close) / latest.close * 100 else p.minExpectedProfitPct
                if (ePct > p.minExpectedProfitPct) {
                    signals.add(TTradeSignal(
                        stockCode = stockCode, stockName = stockName,
                        signalType = TTradeType.T_BUY, suggestedPrice = latest.close, targetPrice = ma5,
                        quantity = tQty,
                        reason = "≥${resBuyN} 指标共振买点(强共振)→正T低吸；趋势:$trendDir",
                        expectedProfitPct = ePct, periodType = periodType,
                        trendDirection = trendDir, rsi = rsi, volumeRatio = volumeRatio,
                        confidence = conf, inLowZone = inLowZone, inHighZone = inHighZone, zoneDays = zoneDays
                    ))
                }
            }
            if (resSellOk && !alreadyRTSell) {
                val conf = (60 + (resSellN - RESONANCE_MIN_SIGNALS) * 8).coerceIn(0, 95)
                val ePct = if (ma5 > 0) (latest.close - ma5) / latest.close * 100 else p.minExpectedProfitPct
                // 2026-12-16：原来这里用 tQty（总仓 40%）→ **绕过 T+1 可卖底仓限制**。
                // 卖出腿必须用 rtSellQty（已扣除当日买入量）；无可卖底仓则不出信号。
                if (ePct > p.minExpectedProfitPct && rtSellQty > 0) {
                    signals.add(TTradeSignal(
                        stockCode = stockCode, stockName = stockName,
                        signalType = TTradeType.RT_SELL, suggestedPrice = latest.close, targetPrice = ma5,
                        quantity = rtSellQty,
                        reason = "≥${resSellN} 指标共振卖点(强共振)→反T高抛；趋势:$trendDir",
                        expectedProfitPct = ePct, periodType = periodType,
                        trendDirection = trendDir, rsi = rsi, volumeRatio = volumeRatio,
                        confidence = conf, inLowZone = inLowZone, inHighZone = inHighZone, zoneDays = zoneDays
                    ))
                }
            }
        }

        // 板块弱势时禁止正T（低吸接刀），反T/高抛不受影响
        if (sectorWeak) {
            val removed = signals.filter { it.signalType == TTradeType.T_BUY }
            signals.removeAll(removed)
            if (removed.isNotEmpty())
                Log.i("TTradeEngine", "板块弱势(${"%.2f".format(sectorChg)}%)→抑制 ${removed.size} 个正T信号 ${stockCode}")
        }

        return signals
    }

    /**
     * 末根（信号日当天）有多少不同指标给买/卖点（= 强共振强度，原始同日计数不扩散）。
     * 复用 TechSignalEngine 7 信号（与 APK 指标共振卡 / PC smalltools/_resonance_gate 同口径），
     * 2026-12-26 细化：只看信号日当天（当天买>=3且卖=0 → 强共振买；卖侧对称），
     * 不做「近3日」窗口聚合，也不做信号日之后的后视过滤。
     */
    private fun resonanceAtLast(snaps: List<DailySnapshotEntity>): Pair<Int, Int> {
        if (snaps.size < 35) return 0 to 0
        val bars = snaps.map {
            TechSignalEngine.TechBar(date = it.date, open = it.open, high = it.high,
                low = it.low, close = it.close, volume = it.volume.toDouble())
        }
        val outcome = TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet(), null) ?: return 0 to 0
        val hi = bars.size - 1
        val buy = HashSet<TechSignalEngine.Sig>()
        val sell = HashSet<TechSignalEngine.Sig>()
        outcome.plots.forEach { (sig, pl) ->
            if (pl.buys.any { idx -> idx == hi }) buy.add(sig)
            if (pl.sells.any { idx -> idx == hi }) sell.add(sig)
        }
        return buy.size to sell.size
    }

    /**
     * 做T vs 全卖 统一裁决（2026-10-09）：AutoSellEngine 卖出前应先用此方法判断。
     * 原则：安全优先——破位/硬止损强制 FullSell；否则高位反T(RT_SELL)走 DoTSell（部分高抛回落买回，非清仓），
     * 低位正T(T_BUY)走 DoTBuy（部分低吸反弹卖回）；都不是则 Hold。
     */
    sealed interface TradeDecision {
        object DoTSell : TradeDecision   // 反T：部分高抛，待回落买回（不是清仓）
        object DoTBuy : TradeDecision    // 正T：部分低吸，待反弹卖回
        object FullSell : TradeDecision  // 破位/硬止损 → 全卖退出
        object Hold : TradeDecision      // 不做T也不卖
    }

    suspend fun decide(
        stockCode: String,
        basePositionQty: Int,
        periodType: String,
        realtime: StockRealtime?,
        hardStop: Boolean = false
    ): TradeDecision {
        if (realtime == null) return TradeDecision.Hold
        if (hardStop) return TradeDecision.FullSell
        val sigs = generateSignals(stockCode, basePositionQty, periodType, realtime)
        val hasTSell = sigs.any { it.signalType == TTradeType.RT_SELL }
        val hasTBuy = sigs.any { it.signalType == TTradeType.T_BUY }
        return when {
            hasTSell -> TradeDecision.DoTSell
            hasTBuy -> TradeDecision.DoTBuy
            else -> TradeDecision.Hold
        }
    }

    /**
     * 盘中做T增强信号（v4）
     *
     * 基于实时行情 + 大盘环境预判，在盘中生成做T信号：
     * - 震荡市判断：近20日上证指数 |累计涨跌幅| <= indexOscillationTrendPct 且
     *   平均日振幅 <= indexOscillationAmpBandPct → 震荡市，适合高抛低吸
     * - 关键时段：9:40 与 13:10 前后 intradayWindowMinutes 分钟内为日内高抛低吸窗口
     * - 拉升卖出：实时涨幅 >= intradayRallySellPct → 反T卖出（高抛）
     * - 急跌买入：实时跌幅 <= -intradayPlungeBuyPct → 做T买入（低吸）
     *
     * @param stockCode 股票代码
     * @param basePositionQty 底仓数量（须 ≥100 才可做T）
     * @param periodType 周期类型
     * @param realtime 个股实时行情（可为空，为空则无法生成盘中信号）
     * @param indexChgPct 上证指数实时涨跌幅（%），用于大盘环境预判
     * @param indexSnaps 上证指数近30日日K（用于震荡市判断），可为空
     * @return 做T信号列表（仅包含开仓腿 T_BUY / RT_SELL）
     */
    suspend fun generateIntradaySignals(
        stockCode: String,
        basePositionQty: Int,
        periodType: String,
        realtime: StockRealtime?,
        indexChgPct: Double = 0.0,
        indexSnaps: List<DailySnapshotEntity> = emptyList()
    ): List<TTradeSignal> {
        if (basePositionQty < 100) return emptyList()
        if (realtime == null || realtime.price <= 0) return emptyList()
        val p = BacktestParamsLoader.tTradeParams(context)
        val db = StockDatabase.getInstance(context)
        val snaps = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
            db.dailySnapshotDao().getByCode(stockCode, 30).sortedBy { it.date })
        if (snaps.size < 10) return emptyList()

        // 2026-12-16 用户口径：持仓需满 T+1 才有做T信号（今日买入 → 不出任何做T信号）
        if (isBoughtToday(stockCode)) {
            Log.i("TTradeEngine", "跳过盘中做T $stockCode: 今日买入，持仓未满 T+1")
            return emptyList()
        }

        // 弹性识别：低波动股票无做T差价
        val avgAmplitudePct = avgDailyAmplitudePct(snaps)
        if (avgAmplitudePct < p.minDailyAmplitudePct) return emptyList()
        val isHighElasticity = avgAmplitudePct >= p.highElasticityAmplitudePct

        val latest = snaps.last()
        val stockName = latest.name

        // 做T数量：底仓的 tQtyRatio（默认40%），不足一手不触发
        val tQty = if (basePositionQty >= 100) {
            minOf((basePositionQty * p.tQtyRatio).toInt() / 100 * 100, basePositionQty / 100 * 100)
        } else 0
        if (tQty <= 0) return emptyList()
        // T+1（2026-11-19）：盘中反T卖出只能用可卖底仓，禁止对当日新建仓/加仓发卖出信号。
        val sellableQty = sellableBaseQty(stockCode, basePositionQty)
        val rtSellQty = if (sellableQty >= 100) {
            minOf((sellableQty * p.tQtyRatio).toInt() / 100 * 100, sellableQty / 100 * 100)
        } else 0

        // ── 大盘震荡市判断 ──
        var isOscillation = abs(indexChgPct) <= p.indexOscillationTrendPct
        if (indexSnaps.size >= 5) {
            val idx = indexSnaps.sortedBy { it.date }
            val first = idx.first(); val last = idx.last()
            val trend = if (first.close > 0) abs((last.close - first.close) / first.close * 100) else 999.0
            val amp = avgDailyAmplitudePct(idx)
            isOscillation = trend <= p.indexOscillationTrendPct && amp <= p.indexOscillationAmpBandPct
        }

        // ── 盘中关键时段判断（9:40 / 13:10）──
        val now = java.time.LocalTime.now()
        fun inWindow(hour: Int, minute: Int): Boolean {
            val target = java.time.LocalTime.of(hour, minute)
            val diffMin = abs(now.toSecondOfDay() - target.toSecondOfDay()) / 60.0
            return diffMin <= p.intradayWindowMinutes
        }
        val inKeyWindow = inWindow(9, 40) || inWindow(13, 10)

        // 实时涨跌幅
        val chgPct = if (realtime.yestClose > 0)
            (realtime.price - realtime.yestClose) / realtime.yestClose * 100 else realtime.changePercent

        // ── 2026-09-25 开盘缺口决策（与 smalltools/_t_decision.py 同一张规则表）──
        // 大盘暴跌代理：上证实时跌幅 ≤ -3%（Python 侧用三指数近6日跌幅 ≤ -4%）
        val gap = if (realtime.yestClose > 0 && realtime.open > 0)
            gapPctOf(realtime.yestClose, realtime.open) else 0.0
        val gapDec = gapTDecision(gap, indexChgPct <= -3.0)

        val signals = mutableListOf<TTradeSignal>()

        // ── 拉升 ≥3% → 反T卖出（高抛）── T+1：rtSellQty<=0（当日买入无可卖底仓）则跳过
        if (chgPct >= p.intradayRallySellPct && rtSellQty > 0) {
            var conf = p.baseConfidence
            val reasons = mutableListOf<String>()
            reasons.add("盘中拉升${"%.1f".format(chgPct)}%≥${p.intradayRallySellPct}%，高抛反T卖出")
            if (inKeyWindow) { conf += p.intradayWindowConfBonus; reasons.add("关键时段(9:40/13:10)") }
            if (isOscillation) { conf += p.intradayOscillationConfBonus; reasons.add("大盘震荡市适合高抛") }
            if (isHighElasticity) { conf += p.elasticityConfBonus; reasons.add("高弹性(振幅${"%.1f".format(avgAmplitudePct)}%)") }
            // 开盘缺口：同向加分、反向减分、HOLD 档重罚（不做T）
            val gDelta = gapConfDelta(gapDec.action, "RT_SELL")
            if (gDelta != 0) {
                conf += gDelta
                reasons.add("缺口${"%.1f".format(gap)}%：${gapDec.note}（${gapDec.waitFor}）")
            }
            conf = conf.coerceIn(0, 100)
            // 反T卖出目标：回落 pairProfitPct 后买回
            val targetPrice = realtime.price * (1 - p.pairProfitPct / 100)
            signals.add(
                TTradeSignal(
                    stockCode = stockCode, stockName = stockName,
                    signalType = TTradeType.RT_SELL,
                    suggestedPrice = realtime.price, targetPrice = targetPrice,
                    quantity = rtSellQty,
                    reason = reasons.joinToString("；"),
                    expectedProfitPct = p.pairProfitPct, periodType = periodType,
                    trendDirection = "盘中拉升", rsi = 50.0, volumeRatio = 1.0,
                    confidence = conf
                )
            )
        }

        // ── 急跌 ≤-3% → 做T买入（低吸）──
        if (chgPct <= -p.intradayPlungeBuyPct) {
            var conf = p.baseConfidence
            val reasons = mutableListOf<String>()
            reasons.add("盘中急跌${"%.1f".format(chgPct)}%≤-${p.intradayPlungeBuyPct}%，低吸做T买入")
            if (inKeyWindow) { conf += p.intradayWindowConfBonus; reasons.add("关键时段(9:40/13:10)") }
            if (isOscillation) { conf += p.intradayOscillationConfBonus; reasons.add("大盘震荡市适合低吸") }
            if (isHighElasticity) { conf += p.elasticityConfBonus; reasons.add("高弹性(振幅${"%.1f".format(avgAmplitudePct)}%)") }
            // 开盘缺口：同向加分、反向减分、HOLD 档重罚（不做T）
            val gDelta = gapConfDelta(gapDec.action, "T_BUY")
            if (gDelta != 0) {
                conf += gDelta
                reasons.add("缺口${"%.1f".format(gap)}%：${gapDec.note}（${gapDec.waitFor}）")
            }
            conf = conf.coerceIn(0, 100)
            // 做T买入目标：反弹 pairProfitPct 后卖出
            val targetPrice = realtime.price * (1 + p.pairProfitPct / 100)
            signals.add(
                TTradeSignal(
                    stockCode = stockCode, stockName = stockName,
                    signalType = TTradeType.T_BUY,
                    suggestedPrice = realtime.price, targetPrice = targetPrice,
                    quantity = tQty,
                    reason = reasons.joinToString("；"),
                    expectedProfitPct = p.pairProfitPct, periodType = periodType,
                    trendDirection = "盘中急跌", rsi = 50.0, volumeRatio = 1.0,
                    confidence = conf
                )
            )
        }

        // 板块闸：板块弱势时禁止正T低吸（避免接飞刀），反T/高抛不受影响
        val sChg = getSectorChangePctFor(stockCode)
        if (sChg != null && sChg <= TT_SECTOR_WEAK_PCT) {
            val removed = signals.filter { it.signalType == TTradeType.T_BUY }
            signals.removeAll(removed)
            if (removed.isNotEmpty())
                Log.i("TTradeEngine", "盘中板块弱势(${"%.2f".format(sChg)}%)→抑制 ${removed.size} 个正T信号 ${stockCode}")
        }

        return signals
    }

    /**
     * 趋势方向判断：综合均线排列、RSI、K线形态
     */
    private fun analyzeTrendDirection(
        snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>,
        ma5: Double, ma10: Double, ma20: Double,
        rsi: Double,
        pattern: com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.PatternMatch?
    ): String {
        val latest = snaps.last()
        val price = latest.close

        // 均线排列评分
        var maScore = 0
        if (ma5 > ma10 && ma10 > ma20) maScore = 2        // 多头排列
        else if (ma5 < ma10 && ma10 < ma20) maScore = -2   // 空头排列
        else if (price > ma5 && ma5 > ma10) maScore = 1    // 偏多
        else if (price < ma5 && ma5 < ma10) maScore = -1   // 偏空

        // 近3日涨跌
        val last3 = snaps.takeLast(3)
        val change3 = if (last3.size >= 2 && last3.first().close > 0)
            (last3.last().close - last3.first().close) / last3.first().close * 100
        else 0.0

        // 综合评分
        val totalScore = maScore + when {
            rsi > 70 -> 1
            rsi < 30 -> -1
            else -> 0
        } + when {
            change3 > 3 -> 1
            change3 < -3 -> -1
            else -> 0
        } + when {
            pattern?.direction == com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.Direction.BULLISH -> 1
            pattern?.direction == com.chin.stockanalysis.strategy.analysis.CandlePatternDetector.Direction.BEARISH -> -1
            else -> 0
        }

        // 判断趋势方向 + 是否准备转折
        return when {
            totalScore >= 3 -> "上升中"
            totalScore == 2 -> if (change3 > 0) "准备上升" else "盘整偏多"
            totalScore == 1 -> "盘整偏多"
            totalScore == 0 -> "盘整"
            totalScore == -1 -> "盘整偏空"
            totalScore == -2 -> if (change3 < 0) "准备下跌" else "盘整偏空"
            else -> "下跌中"
        }
    }

    /**
     * 计算 20 日平均日振幅（%）= mean((high - low) / preClose * 100)
     * 用于弹性识别：东山精密/兆易创新这类高弹性股票振幅通常在 4%+，
     * 低弹性股票（银行/中字头）多在 2% 以下，做T差价不足。
     */
    private fun avgDailyAmplitudePct(
        snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>
    ): Double {
        if (snaps.size < 2) return 0.0
        val window = snaps.takeLast(20)
        var sum = 0.0
        var n = 0
        for (i in window.indices) {
            val s = window[i]
            val preClose = if (i > 0) window[i - 1].close else s.open
            if (preClose > 0 && s.high >= s.low) {
                sum += (s.high - s.low) / preClose * 100
                n++
            }
        }
        return if (n > 0) sum / n else 0.0
    }

    /**
     * 执行做T交易
     *
     * - 开仓腿（T_BUY / RT_SELL）：插入新的 OPEN 记录
     * - 配对腿（T_SELL / RT_BUY）：找到对应的 OPEN 开仓腿并关闭，计算盈亏
     *
     * @return 开仓腿返回新记录 id；配对腿返回被关闭的开仓腿 id（找不到时插入新记录并返回其 id）
     */
    suspend fun executeTTrade(signal: TTradeSignal, periodType: String): Long {
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()

        val tradeType = when (signal.signalType) {
            TTradeType.T_BUY -> "T_BUY"
            TTradeType.T_SELL -> "T_SELL"
            TTradeType.RT_SELL -> "RT_SELL"
            TTradeType.RT_BUY -> "RT_BUY"
        }

        // 配对腿：T_SELL 配对 T_BUY，RT_BUY 配对 RT_SELL
        if (signal.signalType == TTradeType.T_SELL || signal.signalType == TTradeType.RT_BUY) {
            val targetType = if (signal.signalType == TTradeType.T_SELL) "T_BUY" else "RT_SELL"
            val openTrade = db.tTradeRecordDao()
                .getOpenTrades(periodType)
                .firstOrNull {
                    it.stockCode == signal.stockCode && it.tradeType == targetType &&
                    // B1: A股T+1 — 当日做T买入(T_BUY)不可当日卖出配对，须隔日
                    !(targetType == "T_BUY" && it.tradeDate == today)
                }

            if (openTrade != null && openTrade.price > 0) {
                val pairedPrice = signal.suggestedPrice
                val profit = if (targetType == "T_BUY") {
                    (pairedPrice - openTrade.price) * openTrade.quantity
                } else {
                    (openTrade.price - pairedPrice) * openTrade.quantity
                }
                val profitPct = if (targetType == "T_BUY") {
                    (pairedPrice - openTrade.price) / openTrade.price * 100
                } else {
                    (openTrade.price - pairedPrice) / openTrade.price * 100
                }
                db.tTradeRecordDao().closeTrade(openTrade.id, pairedPrice, profit, profitPct)
                // 2026-10-31 用户口径：做T成交即回写 real_positions（无开关，全自动）
                // T_SELL 平掉 T_BUY 低吸份额 → 持仓减少；RT_BUY 买回 RT_SELL 高抛份额 → 持仓增加
                if (targetType == "T_BUY") {
                    PositionSync.applySell(context, signal.stockCode, openTrade.quantity, pairedPrice)
                } else {
                    PositionSync.applyBuy(context, signal.stockCode, signal.stockName,
                        openTrade.quantity, pairedPrice)
                }
                return openTrade.id
            }
            // 找不到对应开仓腿（或受T+1限制当日不可配对）：配对腿不能作为开仓腿落库
            // （generateSignals 只会为 T_BUY/RT_SELL 生成配对，落库成 OPEN 将形成永久未平仓的孤儿记录），直接忽略
            android.util.Log.w("TTradeEngine",
                "⚠️ 配对腿 ${signal.signalType} 未找到可配对开仓腿($targetType)，已忽略: ${signal.stockCode}")
            return 0L
        }

        // B2: 开仓腿去重 — 已有同股票同类型未平仓记录时跳过，避免重复开仓产生孤儿记录
        val existsOpen = db.tTradeRecordDao()
            .getOpenTrades(periodType)
            .any { it.stockCode == signal.stockCode && it.tradeType == tradeType }
        if (existsOpen) {
            android.util.Log.w("TTradeEngine",
                "⚠️ 开仓腿 ${signal.signalType}($tradeType) 已有未平仓记录，去重跳过: ${signal.stockCode}")
            return 0L
        }

        // 2026-12-22 T纪律闸：单票每日2次 / 预期差价<1.5%不触发 / 单日亏损后停手
        val tBlock = TTradeDiscipline.checkOpen(context, signal.stockCode, tradeType,
            signal.suggestedPrice, signal.targetPrice, today)
        if (tBlock != null) {
            android.util.Log.w("TTradeEngine", "T纪律闸跳过 ${signal.signalType} ${signal.stockCode}: $tBlock")
            return 0L
        }

        // 开仓腿：插入新的 OPEN 记录
        val record = TTradeRecordEntity(
            stockCode = signal.stockCode,
            stockName = signal.stockName,
            tradeDate = today,
            tradeType = tradeType,
            quantity = signal.quantity,
            price = signal.suggestedPrice,
            periodType = periodType,
            basePositionQty = 0
        )
        val newId = db.tTradeRecordDao().insert(record)
        // 2026-10-31：开仓腿同样回写真实持仓（T_BUY=低吸买入，RT_SELL=先卖后买的高抛腿）
        if (newId > 0) {
            if (tradeType == "T_BUY") {
                PositionSync.applyBuy(context, signal.stockCode, signal.stockName,
                    signal.quantity, signal.suggestedPrice)
            } else {
                PositionSync.applySell(context, signal.stockCode, signal.quantity,
                    signal.suggestedPrice)
            }
        }
        return newId
    }

    /**
     * 自动执行：当「自动执行」开关打开且信号置信度 ≥ 阈值时，自动落库到本地做T台账并推送通知。
     * 项目无券商下单接口，故为「自动化记账」（非真实委托）。
     *
     * @return 是否实际写入台账（true=已执行；false=开关关/未达阈值/去重跳过）
     */
    /**
     * 2026-10-11 模拟跟随：不改变真实持仓，按做T信号记录一条 SIM 开仓腿（source=SIM）。
     * 仅记账，不委托，不影响真实底仓。返回记录 id（>0=已记录）。
     */
    suspend fun simulateFollowTTrade(signal: TTradeSignal, simBaseQty: Int = 100): Long {
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()
        // 模拟跟随只记录开仓腿：正T低吸(T_BUY) / 反T高抛(RT_SELL)；配对腿信号归为正T开仓
        val tradeType = when (signal.signalType) {
            TTradeType.T_BUY -> "T_BUY"
            TTradeType.RT_SELL -> "RT_SELL"
            else -> "T_BUY"
        }
        val record = TTradeRecordEntity(
            stockCode = signal.stockCode,
            stockName = signal.stockName,
            tradeDate = today,
            tradeType = tradeType,
            quantity = signal.quantity.coerceAtLeast(simBaseQty),
            price = signal.suggestedPrice,
            pairedPrice = signal.targetPrice,
            status = "OPEN",
            periodType = signal.periodType.ifEmpty { "ShortTermQuant" },
            basePositionQty = simBaseQty,
            source = "SIM"
        )
        return db.tTradeRecordDao().insert(record)
    }

    /**
     * 2026-10-11 结算模拟跟随：对 OPEN 的 SIM 腿，用「次日」收盘（触及目标价则按目标价）计算盈亏并 CLOSED。
     * 日T 也等次日（即下一根有数据的交易日）统计。返回 (结算笔数, 总虚拟盈亏%)。
     */
    suspend fun settleSimFollows(): Pair<Int, Double> {
        val db = StockDatabase.getInstance(context)
        val opens = db.tTradeRecordDao().getOpenSimTrades()
        var settled = 0
        var totalProfitPct = 0.0
        for (rec in opens) {
            // 2026-11-20：消毒——脏 high 会误触发止盈，污染模拟收益入账
            val snaps = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                db.dailySnapshotDao().getByCode(rec.stockCode, 120).sortedBy { it.date })
            val next = snaps.firstOrNull { it.date > rec.tradeDate } ?: snaps.lastOrNull() ?: continue
            val high = next.high
            val close = next.close
            val hit = rec.pairedPrice > 0 && high >= rec.pairedPrice
            val exit = if (hit) rec.pairedPrice else close
            val profitPct = if (rec.tradeType == "RT_SELL") {
                (rec.price - exit) / rec.price * 100
            } else {
                (exit - rec.price) / rec.price * 100
            }
            // 2026-11-15 修复：此前 profit 硬编码 0.0 → SIM 胜率永远算成 0/亏损；改为存真实盈亏额
            val profit = profitPct / 100.0 * rec.price * rec.quantity
            db.tTradeRecordDao().closeTrade(rec.id, exit, profit, profitPct)
            settled++
            totalProfitPct += profitPct
        }
        return settled to totalProfitPct
    }

    /** 2026-10-11 模拟跟随统计摘要（用于做T tab 展示） */
    suspend fun getSimSummary(): String {
        val db = StockDatabase.getInstance(context)
        val total = db.tTradeRecordDao().getSimClosedCount()
        val win = db.tTradeRecordDao().getSimWinCount()
        val profit = db.tTradeRecordDao().getSimTotalProfit() ?: 0.0
        val open = db.tTradeRecordDao().getOpenSimTrades().size
        val wr = if (total > 0) win * 100.0 / total else 0.0
        return "模拟跟随：已结算 $total 笔（胜率 ${"%.1f".format(wr)}%，累计 ${"%.2f".format(profit)}%）｜待结算 $open 笔"
    }

    suspend fun autoExecuteIfEnabled(
        ctx: Context,
        signal: TTradeSignal,
        periodType: String
    ): Boolean {
        if (!TradeNotifier.isAutoExecuteEnabled(ctx)) return false
        val threshold = TradeNotifier.getAutoExecuteThreshold(ctx)
        if (signal.confidence < (threshold * 100).toInt()) return false
        val id = executeTTrade(signal, periodType)
        if (id > 0) {
            val periodLabel = when (periodType) {
                "ShortTermQuant" -> "短线"
                "MidTermQuant" -> "中线"
                "LongTermQuant" -> "长线"
                "RealPosition" -> "真实持仓"
                else -> periodType
            }
            val body = TTradeNotifyCard.build(ctx, signal, periodLabel)
            TradeNotifier.send(
                ctx,
                "✅ 自动执行做T: ${signal.stockName}(${signal.stockCode.takeLast(6)})",
                body,
                "AUTOEXEC_${signal.stockCode}_${System.currentTimeMillis()}",
                TradeNotifier.KIND_T_TRADE
            )
        }
        return id > 0
    }

    /**
     * 手动配对完成一笔未平仓的T交易
     * @param tradeId 开仓腿记录 id（T_BUY 或 RT_SELL）
     * @param pairedPrice 配对价格（做T的卖出价 / 反T的买回价）
     */
    suspend fun closeTTrade(tradeId: Long, pairedPrice: Double) {
        val db = StockDatabase.getInstance(context)
        val trade = db.tTradeRecordDao().getById(tradeId) ?: return

        // B1: A股T+1 — 当日做T买入(T_BUY)不可当日手动配对卖出
        if (trade.tradeType == "T_BUY" && trade.tradeDate == java.time.LocalDate.now().toString()) {
            android.util.Log.w("TTradeEngine",
                "⚠️ T+1 限制：当日买入的做T仓位不可当日配对卖出（${trade.stockCode}），请隔日再配对")
            return
        }

        val profit = when (trade.tradeType) {
            "T_BUY" -> (pairedPrice - trade.price) * trade.quantity
            "RT_SELL" -> (trade.price - pairedPrice) * trade.quantity
            else -> 0.0
        }
        val profitPct = if (trade.price != 0.0) {
            when (trade.tradeType) {
                "T_BUY" -> (pairedPrice - trade.price) / trade.price * 100
                "RT_SELL" -> (trade.price - pairedPrice) / trade.price * 100
                else -> 0.0
            }
        } else 0.0

        db.tTradeRecordDao().closeTrade(tradeId, pairedPrice, profit, profitPct)
    }

    /**
     * 获取做T统计
     */
    suspend fun getTTradeStats(periodType: String): TTradeStats {
        val db = StockDatabase.getInstance(context)
        val openCount = db.tTradeRecordDao().getOpenCount(periodType)
        val totalProfit = db.tTradeRecordDao().getTotalProfit(periodType) ?: 0.0
        val winCount = db.tTradeRecordDao().getWinCount(periodType)
        val totalClosed = db.tTradeRecordDao().getTotalClosedCount(periodType)
        val winRate = if (totalClosed > 0) winCount.toDouble() / totalClosed * 100 else 0.0
        // 2026-11-12：做T/反T 分拆（开仓腿 T_BUY=正T、RT_SELL=反T）
        val tClose = db.tTradeRecordDao().getTCloseCount(periodType)
        val tWin = db.tTradeRecordDao().getTWinCount(periodType)
        val tProfit = db.tTradeRecordDao().getTTotalProfit(periodType) ?: 0.0
        val rtClose = db.tTradeRecordDao().getRtCloseCount(periodType)
        val rtWin = db.tTradeRecordDao().getRtWinCount(periodType)
        val rtProfit = db.tTradeRecordDao().getRtTotalProfit(periodType) ?: 0.0

        return TTradeStats(
            openCount = openCount,
            totalProfit = totalProfit,
            winRate = winRate,
            totalTrades = totalClosed,
            tCount = tClose, tWin = tWin, tProfit = tProfit,
            rtCount = rtClose, rtWin = rtWin, rtProfit = rtProfit
        )
    }

    // ═══════════════════════════════════════════════════
    // 做T推荐记录管理
    // ═══════════════════════════════════════════════════

    /**
     * 将生成的做T信号保存为推荐记录（自动去重）
     *
     * 同一股票、同一天、同一信号类型只保存一条。
     * 使用 IGNORE 策略，重复插入会被忽略。
     *
     * @param signals 做T信号列表
     * @param source 来源："REAL"=真实持仓 / "SIMULATED"=模拟持仓
     * @return 新保存的推荐数量
     */
    suspend fun saveRecommendations(
        signals: List<TTradeSignal>,
        source: String = "REAL",
        periodType: String = ""
    ): Int {
        if (signals.isEmpty()) return 0
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()
        var saved = 0

        for (signal in signals) {
            val signalTypeStr = when (signal.signalType) {
                TTradeType.T_BUY -> "T_BUY"
                TTradeType.T_SELL -> "T_SELL"
                TTradeType.RT_SELL -> "RT_SELL"
                TTradeType.RT_BUY -> "RT_BUY"
            }

            // 检查是否已存在相同的待处理推荐
            val exists = db.tTradeRecommendationDao().existsPending(today, signal.stockCode, signalTypeStr)
            if (exists > 0) continue

            // 区间位置 + 做T时机（复刻 PC range_context，本地 10 日 K + 实时价 现算）
            val snaps10 = runCatching { db.dailySnapshotDao().getByCode(signal.stockCode, 10) }
                .getOrDefault(emptyList()).sortedBy { it.date }
            val latestSnap = snaps10.lastOrNull()
            // 2026-10-10 统一走 DataModes.resolveRealtime（LIVE=券商实时价, BACKTEST=最新K收盘）
            val rtPrice = DataModes.resolveRealtime(
                signal.stockCode, latestSnap?.close ?: 0.0, latestSnap?.volume ?: 0L
            ).price
            val (rangePos, rangeTiming) = rangeContext(snaps10, rtPrice)

            val recommendation = TTradeRecommendationEntity(
                stockCode = signal.stockCode,
                stockName = signal.stockName,
                tradeDate = today,
                signalType = signalTypeStr,
                suggestedPrice = signal.suggestedPrice,
                targetPrice = signal.targetPrice,
                quantity = signal.quantity,
                expectedProfitPct = signal.expectedProfitPct,
                rangePos = rangePos,
                rangeTiming = rangeTiming,
                reason = signal.reason,
                status = "PENDING",
                source = source,
                periodType = signal.periodType.ifEmpty { periodType }
            )
            val id = db.tTradeRecommendationDao().insert(recommendation)
            if (id > 0) saved++
        }

        if (saved > 0) {
            android.util.Log.i("TTradeEngine", "保存 $saved 条做T推荐 (source=$source, period=$periodType)")
        }
        return saved
    }

    /**
     * 区间位置 + 做T时机（复刻 PC `_t_trade_usecase.range_context`）：
     * 近10日真实高低区间位置 pos=(close-lo)/(hi-lo)*100；
     * 时机按上/下影主导：上影>1.3×下影→早盘冲高回落(反T宜早卖)；反之探底回升(正T宜尾盘买)；均衡→按缺口/意图。
     * 数据不足(<10根)或高低异常时返回 (null, null)，调用方按缺省处理。
     */
    private fun rangeContext(
        snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>,
        realtimePrice: Double? = null
    ): Pair<Double?, String?> {
        if (snaps.size < 10) return null to null
        val w = snaps.takeLast(10)
        val hi = w.maxOfOrNull { it.high } ?: return null to null
        val lo = w.minOfOrNull { it.low } ?: return null to null
        // 实时价优先（复刻 PC range_context current=实时价，避免昨收滞后导致破位误判）
        val last = realtimePrice ?: w.last().close
        if (hi <= 0 || lo <= 0 || hi <= lo) return null to null
        val pos = (last - lo) / (hi - lo) * 100.0
        var upW = 0.0; var loW = 0.0
        for (b in w) {
            val mid = maxOf(b.open, b.close)
            upW += (b.high - mid).coerceAtLeast(0.0)
            loW += (mid - b.low).coerceAtLeast(0.0)
        }
        val timing = when {
            upW > loW * 1.3 -> "早盘冲高回落→反T宜9:30-10:00卖"
            loW > upW * 1.3 -> "探底回升→正T宜14:30后买"
            else -> "上下影均衡→按缺口/意图决策"
        }
        return pos to timing
    }

    /**
     * 获取今日待处理的做T推荐
     */
    suspend fun getTodayPendingRecommendations(): List<TTradeRecommendationEntity> {
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()
        return db.tTradeRecommendationDao().getPendingByDate(today)
    }

    /**
     * 获取今日所有做T推荐（含已处理）
     */
    suspend fun getTodayRecommendations(): List<TTradeRecommendationEntity> {
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()
        return db.tTradeRecommendationDao().getByDate(today)
    }

    /**
     * 获取最近N天的做T推荐历史
     */
    suspend fun getRecommendationHistory(days: Int = 7): List<TTradeRecommendationEntity> {
        val db = StockDatabase.getInstance(context)
        val startDate = java.time.LocalDate.now().minusDays(days.toLong()).toString()
        return db.tTradeRecommendationDao().getRecent(startDate, 200)
    }

    /**
     * 标记推荐为已执行
     */
    suspend fun markRecommendationExecuted(recommendationId: Long, executedPrice: Double) {
        val db = StockDatabase.getInstance(context)
        db.tTradeRecommendationDao().markExecuted(recommendationId, executedPrice)
        android.util.Log.i("TTradeEngine", "✅ 推荐 #$recommendationId 已标记为执行 @ $executedPrice")
    }

    /**
     * 标记推荐为已忽略
     */
    suspend fun markRecommendationIgnored(recommendationId: Long) {
        val db = StockDatabase.getInstance(context)
        db.tTradeRecommendationDao().markIgnored(recommendationId)
    }

    /**
     * 过期处理：将前一天仍为 PENDING 的推荐标记为 EXPIRED
     */
    suspend fun expireOldRecommendations(): Int {
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now()
        val todayStr = today.toString()
        // 只过期“真实过去交易日”的推荐；假期/未来日期不失效，避免国庆等长假日均被判已过期。
        // （假期单会保持 PENDING，由 recommendationVerdict 显示“⏳ 假期未开盘(待评估)”）
        val pending = db.tTradeRecommendationDao().getPendingBefore(todayStr)
        var expired = 0
        for (rec in pending) {
            val td = runCatching { java.time.LocalDate.parse(rec.tradeDate) }.getOrNull() ?: continue
            // 过去日期（含长假休市日）一律过期 → 由 recommendationVerdict 显示“⏳假期未开盘(待评估)”，
            // 不再因“非交易日”而长期滞留 PENDING（修复 10.07 与 10.06 表现不一致）。
            if (td.isBefore(today)) {
                db.tTradeRecommendationDao().markExpired(rec.id)
                expired++
            }
        }
        if (expired > 0) {
            android.util.Log.i("TTradeEngine", "⏰ $expired 条做T推荐已过期")
        }
        return expired
    }

    /**
     * 获取今日推荐统计
     */
    suspend fun getRecommendationStats(): RecommendationStats {
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()
        val weekAgo = java.time.LocalDate.now().minusDays(7).toString()

        val todayPending = db.tTradeRecommendationDao().getPendingCount(today)
        val weekExecuted = db.tTradeRecommendationDao().getExecutedCount(weekAgo)

        return RecommendationStats(
            todayPending = todayPending,
            weekExecuted = weekExecuted
        )
    }

    // ═══════════════════════════════════════════════════
    // 做T推荐结果跟踪（收盘统计）
    // ═══════════════════════════════════════════════════

    /**
     * 跟踪推荐结果：更新价格轨迹并检查目标是否触及
     *
     * 每次后台监控时调用，对所有 PENDING/TARGET_HIT 的推荐：
     * - 更新 peak/trough 价格
     * - 检查目标价是否触及
     *
     * @param currentPrices 当前价格 Map(stockCode -> price)
     */
    suspend fun trackOutcomeForRecommendations(currentPrices: Map<String, Double>) {
        if (currentPrices.isEmpty()) return
        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()
        val recs = db.tTradeRecommendationDao().getPendingByDate(today)
        var hitCount = 0

        for (rec in recs) {
            val price = currentPrices[rec.stockCode] ?: continue
            // 更新价格轨迹
            db.tTradeRecommendationDao().updatePriceTracking(rec.id, price)

            // 检查目标是否触及（含配对腿 T_SELL / RT_BUY）
            if (!rec.targetHit) {
                val hit = when (rec.signalType) {
                    "T_BUY" -> price >= rec.targetPrice  // 低买后价格涨到目标
                    "RT_SELL" -> price <= rec.targetPrice // 高卖后价格跌到目标
                    "T_SELL" -> price >= rec.targetPrice  // 做T卖出：价格涨到目标卖出配对
                    "RT_BUY" -> price <= rec.targetPrice  // 反T买回：价格跌到目标买回配对
                    else -> false
                }
                if (hit) {
                    val profitPct = when (rec.signalType) {
                        "T_BUY", "T_SELL" -> (rec.targetPrice - rec.suggestedPrice) / rec.suggestedPrice * 100
                        "RT_SELL", "RT_BUY" -> (rec.suggestedPrice - rec.targetPrice) / rec.suggestedPrice * 100
                        else -> 0.0
                    }
                    db.tTradeRecommendationDao().markTargetHit(rec.id, profitPct)
                    hitCount++
                }
            }
        }

        if (hitCount > 0) {
            android.util.Log.i("TTradeEngine", "做T跟踪: $hitCount 条推荐目标价已触及")
        }
    }

    /**
     * 收盘时标记当日所有未处理的推荐为 TARGET_MISSED
     * 并计算虚拟盈亏（基于收盘价 vs 推荐价）
     */
    suspend fun markDayEnd(date: String) {
        // ★ 2026-10-07 修复：假期（如国庆 10.01-10.07 休市）市场未开，当日推荐不应判“目标未达”，
        // 须等真正开盘的交易日（10.08）收盘后再评估，否则会出现“10.07 目标未达”这类误判。
        runCatching {
            val d = java.time.LocalDate.parse(date)
            if (!com.chin.stockanalysis.ui.TradingDayPickerView.isTradingDay(d)) return
        }
        val db = StockDatabase.getInstance(context)
        // 先计算所有 PENDING 推荐的虚拟盈亏
        val pending = db.tTradeRecommendationDao().getPendingByDate(date)
        for (rec in pending) {
            val profitPct = when (rec.signalType) {
                "T_BUY" -> {
                    // 假设在推荐价买入，收盘时卖出
                    val peakOrClose = if (rec.peakPriceAfter > 0) rec.peakPriceAfter else rec.suggestedPrice
                    (peakOrClose - rec.suggestedPrice) / rec.suggestedPrice * 100
                }
                "RT_SELL" -> {
                    // 假设在推荐价卖出，收盘时买回
                    val troughOrClose = if (rec.troughPriceAfter > 0) rec.troughPriceAfter else rec.suggestedPrice
                    (rec.suggestedPrice - troughOrClose) / rec.suggestedPrice * 100
                }
                "T_SELL" -> {
                    // 做T卖出配对：推荐卖出，收盘价若能高于建议价即为虚拟盈利
                    val peakOrClose = if (rec.peakPriceAfter > 0) rec.peakPriceAfter else rec.suggestedPrice
                    (peakOrClose - rec.suggestedPrice) / rec.suggestedPrice * 100
                }
                "RT_BUY" -> {
                    // 反T买回配对：推荐买回，收盘价若能低于建议价即为虚拟盈利
                    val troughOrClose = if (rec.troughPriceAfter > 0) rec.troughPriceAfter else rec.suggestedPrice
                    (rec.suggestedPrice - troughOrClose) / rec.suggestedPrice * 100
                }
                else -> 0.0
            }
            // 逐条更新虚拟盈亏（修复：避免批量覆盖）
            db.tTradeRecommendationDao().markDayEndById(rec.id, profitPct)
        }
        android.util.Log.i("TTradeEngine", "收盘统计: $date 共 ${pending.size} 条推荐已结算")
    }

    /**
     * 获取某日某周期的做T统计摘要
     */
    suspend fun getDailySummary(date: String, periodType: String): DailyTSummary {
        val db = StockDatabase.getInstance(context)
        val stats = db.tTradeRecommendationDao().getDayOutcomeStats(date, periodType)
        val details = db.tTradeRecommendationDao().getByPeriodAndDate(periodType, date)

        val total = stats?.total ?: 0
        val hitCount = stats?.hitCount ?: 0
        val executedCount = stats?.executedCount ?: 0
        val virtualSuccessRate = if (total > 0) hitCount.toDouble() / total * 100 else 0.0

        // 实际成功率：已执行中真正盈利的比例（按建议价 vs 执行价方向计算）
        val executedList = details.filter { it.status == "EXECUTED" }
        val executedProfitable = executedList.count { isExecutedProfitable(it) }
        val actualSuccessRate = if (executedList.isNotEmpty()) executedProfitable.toDouble() / executedList.size * 100 else 0.0

        return DailyTSummary(
            date = date,
            periodType = periodType,
            totalRecommendations = total,
            targetHitCount = hitCount,
            executedCount = executedCount,
            virtualSuccessRate = virtualSuccessRate,
            actualSuccessRate = actualSuccessRate,
            avgVirtualProfitPct = stats?.avgVirtualProfit ?: 0.0,
            details = details
        )
    }

    /**
     * 获取某日所有周期的做T统计摘要
     */
    suspend fun getDailyAllPeriodSummary(date: String): DailyTSummary {
        val db = StockDatabase.getInstance(context)
        val stats = db.tTradeRecommendationDao().getDayAllPeriodStats(date)
        val details = db.tTradeRecommendationDao().getByDate(date)

        val total = stats?.total ?: 0
        val hitCount = stats?.hitCount ?: 0
        val executedCount = stats?.executedCount ?: 0
        val virtualSuccessRate = if (total > 0) hitCount.toDouble() / total * 100 else 0.0

        val executedList = details.filter { it.status == "EXECUTED" }
        val executedProfitable = executedList.count { isExecutedProfitable(it) }
        val actualSuccessRate = if (executedList.isNotEmpty()) executedProfitable.toDouble() / executedList.size * 100 else 0.0

        return DailyTSummary(
            date = date,
            periodType = "ALL",
            totalRecommendations = total,
            targetHitCount = hitCount,
            executedCount = executedCount,
            virtualSuccessRate = virtualSuccessRate,
            actualSuccessRate = actualSuccessRate,
            avgVirtualProfitPct = stats?.avgVirtualProfit ?: 0.0,
            details = details
        )
    }

    /**
     * 判断一条已执行的推荐是否真正盈利（按信号方向用建议价 vs 执行价计算）。
     *
     * - T_BUY   ：低买做T，执行价应高于建议价 → 盈利（执行价 > 建议价）
     * - RT_SELL ：高卖反T，执行价应低于建议价 → 盈利（执行价 < 建议价）
     * - T_SELL / RT_BUY：配对腿，需结合建议价方向判断（做T卖出价高于买入价、反T买回价低于卖出价）
     */
    private fun isExecutedProfitable(rec: TTradeRecommendationEntity): Boolean {
        if (rec.executedPrice <= 0 || rec.suggestedPrice <= 0) return false
        return when (rec.signalType) {
            "T_BUY", "T_SELL" -> rec.executedPrice > rec.suggestedPrice
            "RT_SELL", "RT_BUY" -> rec.executedPrice < rec.suggestedPrice
            else -> false
        }
    }

    /**
     * 获取做T成功率（跨天汇总）
     *
     * @param days 统计天数（默认7天）
     * @return TTradeSuccessRate 包含总成功率、做T/反T分别成功率、平均盈亏
     */
    suspend fun getSuccessRate(days: Int = 7): TTradeSuccessRate {
        val db = StockDatabase.getInstance(context)
        val startDate = java.time.LocalDate.now().minusDays(days.toLong()).toString()
        val stats = db.tTradeRecommendationDao().getSuccessRateStats(startDate)
            ?: return TTradeSuccessRate(days, 0, 0, 0, 0.0, 0.0, 0, 0, 0.0, 0.0, 0.0)

        val total = stats.total
        val hitCount = stats.hitCount
        val profitableCount = stats.profitableCount
        val settledCount = stats.tCount + stats.rtCount  // 已结算的记录

        val overallRate = if (settledCount > 0) hitCount.toDouble() / settledCount * 100 else 0.0
        val profitRate = if (settledCount > 0) profitableCount.toDouble() / settledCount * 100 else 0.0
        val tRate = if (stats.tCount > 0) stats.tHit.toDouble() / stats.tCount * 100 else 0.0
        val rtRate = if (stats.rtCount > 0) stats.rtHit.toDouble() / stats.rtCount * 100 else 0.0

        return TTradeSuccessRate(
            days = days,
            total = total,
            hitCount = hitCount,
            profitableCount = profitableCount,
            overallSuccessRate = overallRate,
            profitRate = profitRate,
            tCount = stats.tCount,
            rtCount = stats.rtCount,
            tSuccessRate = tRate,
            rtSuccessRate = rtRate,
            avgVirtualProfitPct = stats.avgVirtualProfit ?: 0.0
        )
    }
}

/**
 * 做T推荐统计
 */
data class RecommendationStats(
    val todayPending: Int,     // 今日待处理推荐数
    val weekExecuted: Int      // 近7天已执行推荐数
)

/** 做T成功率统计（跨天汇总） */
data class TTradeSuccessRate(
    val days: Int,
    val total: Int,
    val hitCount: Int,
    val profitableCount: Int,
    val overallSuccessRate: Double,   // 目标触及率 %
    val profitRate: Double,           // 盈利比例 %
    val tCount: Int,                  // 做T次数
    val rtCount: Int,                 // 反T次数
    val tSuccessRate: Double,         // 做T成功率 %
    val rtSuccessRate: Double,        // 反T成功率 %
    val avgVirtualProfitPct: Double   // 平均虚拟盈亏 %
)
