package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.ResonanceAlgo
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.MergedSignalPool
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import kotlin.math.max
import kotlin.math.min

/**
 * ## 个股买共振闸 `resonance_gate`（2026-11-17，PC `smalltools/_resonance_gate_run.py` 的 APK 镜像）
 *
 * 用户口径：短线只在「有买点共振、且买共振出现后还没有卖点共振」的票里选。
 *
 * 回测依据（PC `_resonance_timing_bt.py`，全市场 2018-）：
 *   买共振后未出卖共振的票 f5 +2.3~2.7%/胜率 59~62%，
 *   已出卖共振的票 +0.1~0.5%/47%（约等于基线）→「未卖」过滤成立。
 *
 * 口径与 PC `_resonance_gate.state_of_snaps` 完全一致（2026-12-26 信号日细化）：
 *   7 信号（TechSignalEngine 同判据）逐日原始计数（当日、不扩散），
 *   activeBuy = 最近 [fresh] 日内存在 t0 满足：t0 当天买>=minStrong 且当天无卖点，
 *               且 t0+1 若出现卖点则其收盘 >= t0 收盘（次日卖点+下跌→前日失效）。
 *
 * mode：report(只记日志) / boost(activeBuy +resBuyBonus / 其它 -resPenalty) /
 *       filter(硬过滤，空池自动回退) / off。
 * ⚠ APK 日线来自 daily_snapshot（PC 保鲜种子），池外票读不到 → 放行不误杀。
 */
class ResonanceGateNode(
    private val mode: String = "report",
    private val sourceNode: String = "n_d5gate",
    private val minStrong: Int = 3,
    private val fresh: Int = 10,
    private val resBuyBonus: Double = 3.0,
    private val resPenalty: Double = 0.0
) : BaseNode<Any, Any>("resonance_gate", "个股买共振闸", NodeType.FILTER) {

    companion object {
        private const val TAG = "ResonanceGate"
        private const val LOOKBACK = 120   // 与 PC _resonance_gate.LOOKBACK 一致
        private const val TOL = 2          // 共振聚类窗口（与 APK 共振卡一致）
    }

    /** @return Pair(activeBuy, freshness)；数据不足返回 null */
    private fun stateOf(
        snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>
    ): Pair<Boolean, Int>? {
        if (snaps.size < 40) return null
        val bars = ResonanceAlgo.toBars(snaps)
        val n = bars.size
        if (n < 40) return null
        val outcome = TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet())
            ?: return null
        val hi = n - 1
        // 2026-12-26 信号日细化：逐日原始计数（同日、不扩散），供信号日/次日失效判定
        val dayBuy = HashMap<Int, MutableSet<TechSignalEngine.Sig>>()
        val daySell = HashMap<Int, MutableSet<TechSignalEngine.Sig>>()
        outcome.plots.forEach { (sig, pl) ->
            pl.buys.forEach { idx ->
                if (idx in 0..hi) dayBuy.getOrPut(idx) { HashSet() }.add(sig)
            }
            pl.sells.forEach { idx ->
                if (idx in 0..hi) daySell.getOrPut(idx) { HashSet() }.add(sig)
            }
        }
        // ① 信号日当天：买>=minStrong 且 当天无卖点（同日卖点→买点失效）
        // ② 次日出现卖点且收盘下跌（次日收盘<信号日收盘）→ 前一日失效
        fun dayValid(t0: Int): Boolean {
            val sb = dayBuy[t0]?.size ?: 0
            val ss = daySell[t0]?.size ?: 0
            if (!(ss == 0 && sb >= minStrong)) return false
            if (t0 + 1 <= hi) {
                val s1 = daySell[t0 + 1]?.size ?: 0
                val c0 = bars[t0].close.toDouble()
                val c1 = bars[t0 + 1].close.toDouble()
                if (s1 > 0 && c0 > 0.0 && c1 > 0.0 && c1 < c0) return false
            }
            return true
        }
        for (t0 in hi downTo max(0, hi - fresh)) {
            if (dayValid(t0)) return true to (hi - t0)
        }
        return false to -1
    }

    override suspend fun execute(context: PipelineContext, input: Any): Any {
        if (mode.equals("off", true)) return input
        val src: Any = context.stageOutputs[sourceNode] ?: input
        val pool: MergedSignalPool = when (src) {
            is MergedSignalPool -> src
            else -> {
                context.log(nodeId, "$nodeName: 输入非 MergedSignalPool，跳过")
                return src
            }
        }
        if (pool.boostedSignals.isEmpty()) return pool
        val dao = try {
            StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
        } catch (e: Exception) {
            Log.w(TAG, "日线库不可用，闸门放行: ${e.message}")
            return pool
        }

        return try {
            var hits = 0
            // priority 模式：不删票，只把活跃买共振票提到池首（与 PC _resonance_gate_run 同口径）
            val tagged = ArrayList<Pair<com.chin.stockanalysis.strategy.models.StrategySignal, Boolean>>(
                pool.boostedSignals.size)
            val out = ArrayList<com.chin.stockanalysis.strategy.models.StrategySignal>(
                pool.boostedSignals.size)
            for (signal in pool.boostedSignals) {
                val st = try {
                    stateOf(dao.getByCode(signal.stockCode, LOOKBACK).sortedBy { it.date })
                } catch (e: Exception) {
                    null
                }
                val active = st?.first ?: false
                if (active) hits++
                val marked = if (active) signal.copy(
                    signalStrength = (signal.signalStrength + resBuyBonus.toInt())
                        .coerceIn(0, 100),
                    details = signal.details + ("resgate" to
                        "活跃买共振·距今${st?.second ?: 0}日")
                ) else signal
                when {
                    mode.equals("filter", true) -> if (active) out += marked
                    mode.equals("boost", true) ->
                        out += if (active) marked else signal.copy(
                            signalStrength = (signal.signalStrength - resPenalty.toInt())
                                .coerceIn(0, 100),
                            details = signal.details + ("resgate" to "无活跃买共振")
                        )
                    mode.equals("priority", true) -> tagged += (marked to active)
                    else -> out += signal
                }
            }
            if (mode.equals("priority", true)) {
                // 稳定排序：共振票优先，组内保持原分数降序
                tagged.sortByDescending { it.second }
                tagged.forEach { out += it.first }
            }
            // filter 空池回退（与 PC 同：避免整轮空仓）
            if (mode.equals("filter", true) && out.isEmpty()) {
                out.addAll(pool.boostedSignals)
                context.log(nodeId, "⚠ $nodeName: filter 后空池，回退原池 ${pool.boostedSignals.size} 只")
            }
            context.log(
                nodeId,
                "🎯 $nodeName[$mode] minStrong=$minStrong fresh=$fresh: " +
                    "活跃买共振 $hits/${pool.boostedSignals.size}"
            )
            MergedSignalPool(pool.stockHits, pool.stockNames, out)
        } catch (e: Exception) {
            Log.e(TAG, "共振闸异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})，原样通过")
            pool
        }
    }
}
