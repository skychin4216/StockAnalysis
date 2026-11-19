package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.DivergenceAlgo
import com.chin.stockanalysis.strategy.ResonanceAlgo
import com.chin.stockanalysis.strategy.data.EtfCacheSync
import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.topology.core.*
import kotlin.math.roundToInt

/**
 * ## 量价因子加权节点 (VolumePriceFactorNode)
 *
 * 与 Python 端 `usecase_pipeline.volume_price_factor`（assets/usecases）逐字段同构，
 * 双端读取同一 pipeline XML 的 config 参数。位置：n_merge → **n_vp** → n_boost
 * （覆盖 short/mid/long 各环境 pipeline）。
 *
 * 对 `signal_merge` 输出的候选信号逐只叠加可正可负的 delta：
 * 1) 相对强度：个股近 relWinDays 日涨幅 − 基准指数(默认沪深300 sh000300)
 *    同窗口涨幅；跑赢 ≥ rsHi% → +rsBonus；跑输 ≤ rsLo% → rsPenalty。
 *    基准优先取本地行情库(Room daily_snapshot 的 sh000300)，缺失时兜底
 *    读 EtfCacheSync 的本地 etf_cache.json（APK 每日自拉，含 sh000300）。
 * 2) 缩量档位：量比 vr = 当日量 / 前5日均量。vr < thinVr(0.5) 无量 → thinPenalty；
 *    vr ∈ [thinVr, shrinkVr) 缩量 → shrinkPenalty。
 * 3) 低价龙头加分：收盘价 ≤ lowPriceMax 且排名 ≤ leaderTopK → +leaderBonus。
 */
class VolumePriceFactorNode(
    /**
     * mode：auto=默认（Python 端按大盘状态：牛市全量/非牛市只惩罚，APK 端 pipeline 由
     * direction 选择运行，auto 只出现于牛市 XML=全量）；full/boost=全量加权
     * （追强加分+惩罚）；penalty=仅惩罚（无量/缩量/rs弱），去掉追强加分——A/B 拟合
     * 收敛结论：追强加分在震荡/熊市 analyze 低吸链上为负贡献，已显式写入非牛市 XML。
     */
    private val mode: String = "auto",
    private val benchmark: String = "sh000300",
    private val relWinDays: Int = 10,
    private val rsHi: Double = 3.0,
    private val rsBonus: Double = 4.0,
    private val rsLo: Double = -2.0,
    private val rsPenalty: Double = -3.0,
    private val thinVr: Double = 0.5,
    private val thinPenalty: Double = -4.0,
    private val shrinkVr: Double = 0.8,
    private val shrinkPenalty: Double = -2.0,
    private val lowPriceMax: Double = 10.0,
    private val leaderTopK: Int = 5,
    private val leaderBonus: Double = 3.0,
    // ── 死猫跳（下跌中继）惩罚：连跌8-9天后弱反弹=选股风险信号（与 Python usecase_pipeline._volume_price_factor 同构）──
    private val deadCatEnabled: Boolean = true,
    private val deadCatPenalty: Double = -8.0,
    private val deadCatWeakMax: Double = 0.015,
    private val deadCatMaxGap: Int = 5,
    // ── 2026-11-15 背离/共振加分（APK 镜像 PC _divergence + _t_resonance）：──
    // ⚠ 口径：背离/共振只当「闸/过滤」用，不进选股正式加分；本处的加分仅回测对比用（PC --div 同口径），
    //   生产选股不应依赖它。三维背离：底背离看涨 +、顶背离看跌 −，再乘大盘 regime 系数；
    // 强共振（可选，幅度小）：强共振买 +bonus、强共振卖 −bonus（做T 同口径的消费端）。
    private val applyResonance: Boolean = true,
    private val resonanceBuyBonus: Double = 3.0,
    private val resonanceSellPenalty: Double = -3.0
) : BaseNode<Any, MergedSignalPool>("volume_price_factor", "量价因子加权", NodeType.ENRICHMENT) {

    private val fullBoost: Boolean
        get() = mode in setOf("full", "boost") || mode == "auto"

    companion object {
        private const val TAG = "VolumePriceFactorNode"
        private const val DETAIL_KEY = "volume_price"
    }

    override suspend fun execute(context: PipelineContext, input: Any): MergedSignalPool {
        val pool: MergedSignalPool = when (input) {
            is MergedSignalPool -> input
            else -> {
                context.log(nodeId, "$nodeName: 输入非 MergedSignalPool，跳过")
                return MergedSignalPool(emptyMap(), emptyMap(), emptyList())
            }
        }
        if (pool.boostedSignals.isEmpty()) return pool

        return try {
            val dao = StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
            val regimeLabel = marketRegimeLabel(dao)
            val nDays = relWinDays.coerceAtLeast(3)
            val need = maxOf(nDays + 2, 8)   // 至少 8 根：前5日均量 + N日窗口
            val benchRet = benchReturnPct(context, dao, nDays)
            if (benchRet == null) {
                context.log(nodeId, "$nodeName: 基准 $benchmark 不可用，相对强度项跳过（缩量/低价照常）")
            }

            var boostedCount = 0
            val boostedSignals = pool.boostedSignals.mapIndexed { idx, signal ->
                val (delta, tags) = factorDelta(dao, signal, nDays, benchRet, idx, fullBoost,
            deadCatEnabled, deadCatPenalty, deadCatWeakMax, deadCatMaxGap, regimeLabel)
                if (delta != 0.0) boostedCount++
                if (delta == 0.0) {
                    signal
                } else {
                    signal.copy(
                        signalStrength = (signal.signalStrength + delta).roundToInt().coerceIn(0, 100),
                        details = signal.details + (DETAIL_KEY to tags.joinToString("；"))
                    )
                }
            }.sortedByDescending { it.signalStrength }

            context.log(nodeId, "✅ $nodeName: ${boostedCount}/${pool.boostedSignals.size} 只获量价因子修正（基准 $benchmark, N=$nDays）")
            context.setStageOutput("vp_active", boostedCount > 0)
            context.recordStockFlow(nodeId, nodeName, pool.boostedSignals.size, boostedSignals.size, 0)

            MergedSignalPool(
                stockHits = pool.stockHits,
                stockNames = pool.stockNames,
                boostedSignals = boostedSignals
            )
        } catch (e: Exception) {
            Log.e(TAG, "量价因子异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})，原样通过")
            pool
        }
    }

    /**
     * 单只股票量价 delta 计算。snaps 由 dao.getByCode 返回（日期降序，最新在前）。
     * @return (delta, tags)
     */
    private suspend fun factorDelta(
        dao: com.chin.stockanalysis.strategy.backtest.DailySnapshotDao,
        signal: StrategySignal,
        nDays: Int,
        benchRet: Double?,
        rank: Int,
        fullBoost: Boolean,
        deadCatEnabled: Boolean,
        deadCatPenalty: Double,
        deadCatWeakMax: Double,
        deadCatMaxGap: Int,
        regimeLabel: String
    ): Pair<Double, List<String>> {
        val snaps = dao.getByCode(signal.stockCode, maxOf(nDays + 2, 8))
        if (snaps.size <= nDays || snaps[nDays].close <= 0) return 0.0 to emptyList()

        val curClose = if (signal.currentPrice > 0) signal.currentPrice else snaps[0].close
        if (curClose <= 0) return 0.0 to emptyList()

        var delta = 0.0
        val tags = mutableListOf<String>()

        // ── 1) 相对基准强度（涨幅差 %）：加分项仅在 fullBoost(牛市/趋势语境)生效 ──
        if (benchRet != null && snaps[0].close > 0) {
            val rel = (snaps[0].close / snaps[nDays].close - 1.0) * 100.0 - benchRet
            if (rel >= rsHi) {
                if (fullBoost) {
                    delta += rsBonus
                    tags.add("rs强${"%.1f".format(rel)}%%+${fmt(rsBonus)}")
                }
            } else if (rel <= rsLo) {
                delta += rsPenalty
                tags.add("rs弱${"%.1f".format(rel)}%%${fmt(rsPenalty)}")
            }
        }

        // ── 2) 缩量/无量档位：vr = 当日量 / 前5日均量 ──
        if (snaps.size >= 6) {
            val volToday = snaps[0].volume
            val prev5 = (1..5).map { snaps[it].volume }
            val avg5 = if (prev5.isNotEmpty()) prev5.average() else 0.0
            if (volToday > 0 && avg5 > 0) {
                val vr = volToday / avg5
                if (vr < thinVr) {
                    delta += thinPenalty
                    tags.add("无量vr=${"%.2f".format(vr)}${fmt(thinPenalty)}")
                } else if (vr < shrinkVr) {
                    delta += shrinkPenalty
                    tags.add("缩量vr=${"%.2f".format(vr)}${fmt(shrinkPenalty)}")
                }
            }
        }

        // ── 3) 低价龙头加分（仅 fullBoost；非牛市语境下低价股不加分，弱反弹不该追）──
        if (fullBoost && curClose <= lowPriceMax && rank < leaderTopK) {
            delta += leaderBonus
            tags.add("低价龙头+${fmt(leaderBonus)}")
        }

        // ── 4) 死猫跳惩罚：连跌8-9天后弱反弹=下跌中继（回测 fwd+10 胜率仅42.9%、20日新低90.8%）──
        if (deadCatEnabled && deadCatPenalty != 0.0) {
            val dcBars = dao.getByCode(signal.stockCode, 40)
            if (dcBars.size >= 30) {
                deadCatState(dcBars.asReversed(), deadCatWeakMax, deadCatMaxGap)?.let { dc ->
                    delta += deadCatPenalty
                    tags.add("死猫跳${dc.case}跌${"%.0f".format(dc.drop * 100)}%%${fmt(deadCatPenalty)}")
                }
            }
        }
        // ── 5) 三维背离加分（APK 镜像 PC _divergence，2026-11-15）──
        // 底背离看涨 +、顶背离看跌 −；再乘大盘 regime 系数（跌透助力×1.5 / 强势削弱×0.5 /
        // 顶背离在强势更可信×1.3）。同时消费「强共振」（可选，幅度小）：强共振买 +bonus、强共振卖 −bonus。
        val dvBars = dao.getByCode(signal.stockCode, 260).sortedBy { it.date }
        if (dvBars.size >= 40) {
            val bars = dvBars.map {
                DivergenceAlgo.Bar(it.close, it.high, it.low, it.volume.toDouble())
            }
            val div = DivergenceAlgo.divergence3d(bars)
            val (dvPts, _) = DivergenceAlgo.score(div)
            if (dvPts != 0.0) {
                val coef = DivergenceAlgo.regimeCoef(div, regimeLabel)
                val dvDelta = dvPts * coef
                delta += dvDelta
                tags.add("背离${if (dvPts > 0) "+" else ""}${"%.0f".format(dvDelta)}" +
                        if (coef != 1.0) "(×${"%.1f".format(coef)})" else "")
            }
            if (applyResonance) {
                val res = ResonanceAlgo.resonance(ResonanceAlgo.toBars(dvBars))
                if (res.strongBuy) {
                    delta += resonanceBuyBonus
                    tags.add("强共振买+${resonanceBuyBonus.toInt()}")
                } else if (res.strongSell) {
                    delta += resonanceSellPenalty
                    tags.add("强共振卖${resonanceSellPenalty.toInt()}")
                }
            }
        }
        return delta to tags
    }

    /**
     * 大盘 regime 标签（sh000001）：与 PC `_market_env.state3` 同口径的简化版，输出含
     * "跌透" / "强势" / "中线"，供 DivergenceAlgo.regimeCoef 判定背离系数。
     */
    private suspend fun marketRegimeLabel(dao: com.chin.stockanalysis.strategy.backtest.DailySnapshotDao): String {
        val idx = dao.getByCode("sh000001", 65).sortedBy { it.date }
        if (idx.size < 25) return "中线"
        val closes = idx.map { it.close }
        val last = closes.last()
        val ma20 = closes.takeLast(20).average()
        val ma60 = closes.takeLast(60).average()
        val ret5 = (last / closes[closes.size - 6] - 1.0) * 100.0
        val ret20 = (last / closes[closes.size - 21] - 1.0) * 100.0
        val lo60 = closes.takeLast(60).minOrNull() ?: last
        val hi60 = closes.takeLast(60).maxOrNull() ?: last
        val pos60 = if (hi60 > lo60) (last - lo60) / (hi60 - lo60) else 0.5
        return when {
            ret5 <= -4.0 || (last < ma60 && pos60 <= 0.20 && ret20 <= -5.0) -> "跌透"
            last > ma20 && ma20 > ma60 && ret20 >= 3.0 -> "强势"
            else -> "中线"
        }
    }

    /**
     * 基准指数近 N 日涨跌幅(%)：优先 Room daily_snapshot；缺失时兜底本地
     * etf_cache.json（EtfCacheSync 每日自拉含 sh000300）。snaps 统一按降序处理。
     */
    private suspend fun benchReturnPct(
        context: PipelineContext,
        dao: com.chin.stockanalysis.strategy.backtest.DailySnapshotDao,
        nDays: Int
    ): Double? {
        val room = dao.getByCode(benchmark, nDays + 2)
        retPctOf(room.map { it.close }, nDays)?.let { return it }

        // 兜底：手机本地 etf_cache.json（腾讯 qfq，含 sh000300）
        return runCatching {
            val cache = EtfCacheSync(context.androidContext).loadLocalCache()
                ?: return@runCatching null
            val snaps = cache.optJSONObject(benchmark)?.optJSONArray("snaps")
                ?: return@runCatching null
            val closes = (0 until snaps.length()).mapNotNull { i ->
                val c = snaps.optJSONObject(i).optDouble("close", 0.0)
                if (c > 0) c else null
            }
            retPctOf(closes.reversed(), nDays)  // etf snaps 升序 → 反转成降序
        }.getOrNull()
    }

    /** 降序 closes：最新 / n 日前 − 1 的百分比；不足 n+1 根返回 null */
    private fun retPctOf(closesDesc: List<Double>, nDays: Int): Double? {
        if (closesDesc.size <= nDays || closesDesc[nDays] <= 0) return null
        return (closesDesc[0] / closesDesc[nDays] - 1.0) * 100.0
    }

    private fun fmt(v: Double): String = if (v == v.toLong().toDouble()) v.toLong().toString() else "%.1f".format(v)

    /**
     * 死猫跳（下跌中继）实时检测，与 Python `smalltools/_dead_cat.py:current_state` 逐字段同构。
     * bars 须为**升序**（最旧在前、最新在后）——本节点入参为降序，调用方已 `.asReversed()`。
     * 命中返回结果，否则返回 null。
     */
    private data class DeadCatResult(
        val case: String, val drop: Double, val rebGain: Double,
        val rebDate: String?, val sigDate: String?, val gap: Int
    )

    private fun deadCatState(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, weakMax: Double, maxGap: Int): DeadCatResult? {
        val n = bars.size
        if (n < 30) return null
        val start = maxOf(9, n - 16)
        for (i in (n - 1) downTo start) {
            val down9 = (i - 8..i).all { j -> bars[j].close < bars[j - 1].close }
            val case: String
            if (down9) {
                case = "B"
            } else {
                val down8 = (i - 8 until i).all { j -> bars[j].close < bars[j - 1].close }
                if (!down8) continue
                val avgVol = if (i >= 20) (i - 20 until i).sumOf { bars[it].volume.toDouble() } / 20.0 else 0.0
                // case A：连跌8天后第 i 根须缩量(<=0.7*近20日均量)
                if (avgVol <= 0.0 || bars[i].volume.toDouble() >= 0.7 * avgVol) continue
                case = "A"
            }
            // 向后找第一根阳线（反弹）
            var rebI: Int? = null
            for (j in (i + 1) until minOf(i + 1 + 10, n)) {
                if (bars[j].close > bars[j - 1].close) { rebI = j; break }
            }
            if (rebI == null) continue
            val rebGain = (bars[rebI].close - bars[rebI - 1].close) / bars[rebI - 1].close
            if (!(rebGain > 0.0 && rebGain <= weakMax)) continue
            val gap = n - 1 - rebI
            if (gap > maxGap) continue
            val drop = (bars[i].close - bars[maxOf(0, i - 9)].close) / bars[maxOf(0, i - 9)].close
            return DeadCatResult(case, drop, rebGain, bars[rebI].date, bars[i].date, gap)
        }
        return null
    }
}
