package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.*

/**
 * ## 上升通道破位(regime-conditional) + 日线织布机 软罚分节点 (2026-10-11)
 *
 * 与 Python 端 `usecase_pipeline._channel_weave_filter` 同构（参数全部在 pipeline XML，双端同源）。
 * 回测(smalltools/_channel_weave_bt.py)结论：
 *   · 织布机(日线窄幅频繁反转)短/中线显著弱(fwd10 +0.28% vs +1.08%) → soft-penalty 排除短/中线
 *   · 通道破位在「恐慌/科创50超卖」regime 反而最弱(fwd60 +2.80% vs +8.39%)，
 *     故破位罚分在 buy_dip 时放大(非放宽)——推翻"恐慌期放行"假设
 *   · 正常 regime 破位≈在通道内(中性)，罚分小
 *
 * 软罚分(veto=false 默认)：不剔除，仅降 signalStrength；破位在恐慌/超卖 regime 时罚分放大。
 * regime: buy_dip = limit_stats.regime=="panic" OR 科创50 index_deviation.techSignal=="ADD"(超卖)
 */
class ChannelWeaveNode(
    private val enabled: Boolean = true,
    private val channelWin: Int = 120,
    private val channelPenalty: Double = 4.0,
    private val channelBuyDipMult: Double = 1.5,
    private val weaveWin: Int = 10,
    private val weaveAmpMax: Double = 2.5,   // 百分比(%)：平均振幅 < 此值视为织布机
    private val weaveRevRatio: Double = 0.5,
    private val weavePenalty: Double = 5.0,
    private val weavePeriods: String = "short,mid"
) : BaseNode<Any, MergedSignalPool>("channel_weave_filter", "上升通道/织布机过滤", NodeType.ENRICHMENT) {

    companion object {
        private const val TAG = "ChannelWeaveNode"
    }

    override suspend fun execute(context: PipelineContext, input: Any): MergedSignalPool {
        val pool: MergedSignalPool = when (input) {
            is MergedSignalPool -> input
            else -> {
                context.log(nodeId, "$nodeName: 输入非 MergedSignalPool，跳过")
                return MergedSignalPool(emptyMap(), emptyMap(), emptyList())
            }
        }
        if (!enabled || pool.boostedSignals.isEmpty()) return pool
        return try {
            val dao = StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
            val period = context.config.holdingPeriod
            val weaveOn = period in weavePeriods.split(",")
            // regime: buy_dip
            val ls = context.getStageOutput<Map<String, Any?>>("limit_stats")
            val regime = (ls?.get("regime") as? String) ?: "normal"
            val idx = context.getStageOutput<IndexDeviationNode.IndexDeviationResult>("n_idx_dev")
            val idxSig = idx?.techSignal ?: "NEUTRAL"
            val buyDip = regime == "panic" || idxSig == "ADD"
            var tagged = 0
            var channelTag = 0
            var weaveTag = 0
            val out = pool.boostedSignals.map { signal ->
                val snaps = dao.getByCode(signal.stockCode, channelWin + 5).sortedBy { it.date }
                var delta = 0.0
                var why = ""
                if (snaps.size >= channelWin + 5) {
                    val st = channelState(snaps, snaps.lastIndex, channelWin)
                    if (st.first == true && st.second) {
                        delta -= channelPenalty * (if (buyDip) channelBuyDipMult else 1.0)
                        channelTag++
                        why = "通道破位" + if (buyDip) "[恐慌放大]" else ""
                    }
                }
                if (weaveOn && snaps.size >= weaveWin + 2) {
                    if (weave(snaps, snaps.lastIndex, weaveWin, weaveAmpMax, weaveRevRatio)) {
                        delta -= weavePenalty
                        weaveTag++
                        why = if (why.isEmpty()) "织布机" else why
                    }
                }
                if (delta < 0) {
                    tagged++
                    signal.copy(
                        signalStrength = (signal.signalStrength.toDouble() + delta).coerceIn(0.0, 100.0).toInt(),
                        details = signal.details + ("cw" to why)
                    )
                } else signal
            }.sortedByDescending { it.signalStrength }
            context.log(nodeId, "📐 $nodeName: buy_dip=$buyDip 周期=$period 罚分 $tagged/${pool.boostedSignals.size}（通道$channelTag/织布机$weaveTag）")
            MergedSignalPool(pool.stockHits, pool.stockNames, out)
        } catch (e: Exception) {
            Log.e(TAG, "通道/织布机异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})，原样通过")
            pool
        }
    }

    /** 方法B：最近两个显著低点连线为下轨，外推到当前；返回(是否上升通道, 是否破位)。 */
    private fun channelState(snaps: List<DailySnapshotEntity>, idx: Int, win: Int): Pair<Boolean?, Boolean> {
        if (idx < win) return Pair(null, false)
        val seg = snaps.subList(idx - win, idx + 1)
        val lows = seg.map { it.low }
        val cl = snaps[idx].close
        if (cl <= 0.0) return Pair(null, false)
        val sl = swingLows(lows)
        if (sl.size < 2) return Pair(null, false)
        val i1 = sl[sl.lastIndex - 1]
        val i2 = sl.last()
        if (i2 - i1 < 5) return Pair(null, false)
        val y1 = lows[i1]
        val y2 = lows[i2]
        val slope = (y2 - y1) / (i2 - i1)
        if (slope <= 0) return Pair(false, false)
        val lowerNow = y2 + slope * ((win - 1) - i2)
        return Pair(true, cl < lowerNow)
    }

    private fun swingLows(lows: List<Double>): List<Int> {
        val out = mutableListOf<Int>()
        val n = lows.size
        for (i in 5 until n - 2) {
            val w = lows.subList(i - 5, i + 3)
            if (lows[i] == w.minOrNull()) out.add(i)
        }
        return out
    }

    /** 日线级织布机：近 win 日平均振幅窄 + 涨跌方向频繁反转。 */
    private fun weave(snaps: List<DailySnapshotEntity>, idx: Int, win: Int, ampMax: Double, revRatio: Double): Boolean {
        if (idx < win) return false
        val seg = snaps.subList(idx - win + 1, idx + 1)
        val amps = mutableListOf<Double>()
        var rev = 0
        var prev = 0
        for (s in seg) {
            val lo = s.low
            if (lo <= 0.0) return false
            amps.add((s.high - lo) / lo * 100.0)
            val d = if (s.close >= s.open) 1 else -1
            if (prev != 0 && d != prev) rev++
            prev = d
        }
        return amps.average() < ampMax && rev >= win * revRatio
    }
}
