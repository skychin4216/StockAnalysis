package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.*

/**
 * ## 短线买点质量闸门（d5_gate，即 D+5 数据修正版买点闸门，超短/短线专用）
 *
 * 与 Python 端 `usecase_pipeline._d5_gate` 同构（参数全部在 pipeline XML，双端同源）。
 * 依据 smalltools/_feature_mining.py 在 24435 笔历史台账上的挖掘结果：
 *
 * ### ① 「水下」成本线闸门（本次新增，实测效果最强）
 *   现价 < 市场加权平均买入价(avg) / 主力成本(main) 才买。
 *   实测（_bt_d5 --ledger --belowcost avg）：期望 +1.34% → **+2.25%**，盈亏比 1.73 → **3.48**。
 *
 * ### ② 六项否决闸门
 *   低波动死股(amp20<2.46) / 无动量(gain5<0.3) / 缩量(volr<1.0) /
 *   深回调(pull20>10%) / 20日大跌(gain20<-11%) / 高开过多(gap>0.5%)
 *
 * ### ③ 加分
 *   放量(volr≥1.38) +35% / 强动量(gain5≥4.28) +25% / 贴新高(pos60≥80) +20% /
 *   连涨(≥3) +10% / 小幅低开(gap≤-0.15) +10%
 *
 * ⚠️ 与 D5 文档「缩量回调低吸」相反：我们数据上【放量+强动量+浅回调】期望显著更高
 *    （缩量桶 +0.39% vs 放量桶 +1.69%；回调10~14% 桶 +0.47% vs 浅回调桶 +1.42%）。
 *    「水下」也必须相对**筹码成本线**定义，相对"前收盘挂单等砸盘"会逆向选择、期望反而降。
 */
class D5GateNode(
    private val amp20Min: Double = 2.46,
    private val gain5Min: Double = 0.30,
    private val volrMin: Double = 1.00,
    private val pull20Max: Double = 10.0,
    private val gain20Min: Double = -11.0,
    private val gapMax: Double = 0.50,
    private val bonus: Double = 12.0,
    private val penalty: Double = 0.0,
    private val veto: Boolean = true,
    private val belowCost: String = ""
) : BaseNode<Any, MergedSignalPool>("d5_gate", "短线买点质量闸门", NodeType.ENRICHMENT) {

    companion object {
        private const val TAG = "D5GateNode"
        // 2026-09-27 修正：必须 ≥120，否则 avgCost 的 takeLast(120) 只能拿到 70 根，
        // 与 Python 端 _d5_avg_cost(window=120) 口径不一致 → 双端闸门判定结果不同。
        private const val LOOKBACK = 125
    }

    private data class F(
        val amp20: Double, val gain5: Double, val gain20: Double, val pull20: Double,
        val pos60: Double, val volr: Double, val consecUp: Int, val gap: Double
    )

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
            var dropped = 0
            val out = pool.boostedSignals.mapNotNull { signal ->
                val snaps = dao.getByCode(signal.stockCode, LOOKBACK).sortedBy { it.date }
                if (snaps.size < 65) {
                    if (veto) return@mapNotNull null
                    return@mapNotNull signal
                }
                val cur = snaps.last().close
                if (cur <= 0.0) {
                    if (veto) return@mapNotNull null
                    return@mapNotNull signal
                }

                // ① 水下：现价必须低于筹码成本线
                var passed = true
                if (belowCost == "avg" || belowCost == "main") {
                    val costs = avgCost(snaps)
                    if (costs == null) {
                        passed = false
                    } else {
                        val cost = if (belowCost == "main") costs.second else costs.first
                        if (cur >= cost) passed = false
                    }
                }

                // ② 六项否决
                val f = features(snaps)
                if (f == null) {
                    if (veto) return@mapNotNull null
                    return@mapNotNull signal
                }
                if (passed && (f.amp20 < amp20Min || f.gain5 < gain5Min || f.volr < volrMin ||
                    f.pull20 > pull20Max || f.gain20 < gain20Min || f.gap > gapMax)
                ) {
                    passed = false
                }

                if (!passed) {
                    if (veto) {
                        dropped++
                        return@mapNotNull null
                    }
                    return@mapNotNull signal.copy(
                        signalStrength = (signal.signalStrength - penalty).coerceIn(0.0, 100.0).toInt(),
                        details = signal.details + ("d5" to "未过闸·软保留")
                    )
                }

                // ③ 加分（通过者）
                var b = 0.0
                if (f.volr >= 1.38) b += bonus * 0.35
                if (f.gain5 >= 4.28) b += bonus * 0.25
                if (f.pos60 >= 80.0) b += bonus * 0.20
                if (f.consecUp >= 3) b += bonus * 0.10
                if (f.gap <= -0.15) b += bonus * 0.10
                signal.copy(
                    signalStrength = (signal.signalStrength + b).coerceIn(0.0, 100.0).toInt(),
                    details = signal.details + ("d5" to "水下+放量+动量")
                )
            }.sortedByDescending { it.signalStrength }

            val mode = if (veto) "硬否决" else "只加分(软)"
            val water = if (belowCost == "avg") "水下<平均成本" else if (belowCost == "main") "水下<主力成本" else "不限水位"
            context.log(nodeId, "🚦 $nodeName[$mode]($water): ${out.size}/${pool.boostedSignals.size}（否决 $dropped 只）")
            MergedSignalPool(pool.stockHits, pool.stockNames, out)
        } catch (e: Exception) {
            Log.e(TAG, "D5闸门异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})，原样通过")
            pool
        }
    }

    /** 技术特征（无未来函数，只用入选日及之前的 K 线） */
    private fun features(snaps: List<DailySnapshotEntity>): F? {
        if (snaps.size < 65) return null
        val cl = snaps.map { it.close }
        val cur = cl.last()
        if (cur <= 0.0) return null
        val hi60 = cl.takeLast(60).maxOrNull() ?: return null
        val lo60 = cl.takeLast(60).minOrNull() ?: return null
        if (hi60 <= 0.0) return null
        val rng = hi60 - lo60
        var cu = 0
        for (k in cl.size - 1 downTo 1) {
            if (cl[k] > cl[k - 1]) cu++ else break
        }
        val amp = snaps.takeLast(20).map {
            if (it.close > 0) (it.high - it.low) / it.close * 100.0 else 0.0
        }.average()
        val vol5 = snaps.takeLast(5).map { it.volume.toDouble() }.average()
        val volr = if (vol5 > 0) snaps.last().volume.toDouble() / vol5 else 1.0
        val prev = if (cl.size >= 2) cl[cl.size - 2] else cur
        val gap = if (prev > 0) (snaps.last().open - prev) / prev * 100.0 else 0.0
        val gain5 = if (cl.size >= 6 && cl[cl.size - 6] > 0) (cur / cl[cl.size - 6] - 1) * 100.0 else 0.0
        val gain20 = if (cl.size >= 21 && cl[cl.size - 21] > 0) (cur / cl[cl.size - 21] - 1) * 100.0 else 0.0
        return F(
            amp20 = amp,
            gain5 = gain5,
            gain20 = gain20,
            pull20 = (hi60 - cur) / hi60 * 100.0,
            pos60 = if (rng > 0) (cur - lo60) / rng * 100.0 else 50.0,
            volr = volr,
            consecUp = minOf(cu, 5),
            gap = gap
        )
    }

    /**
     * 市场加权平均买入成本（与 smalltools/_chip_dist.compute 同口径）
     * 典型价 =(H+L+C)/3；权重按半衰期 60 日指数衰减。返回 (avgCost, mainCost)。
     */
    private fun avgCost(snaps: List<DailySnapshotEntity>): Pair<Double, Double>? {
        val sub = snaps.takeLast(120)
        val n = sub.size
        if (n < 20) return null
        val typical = sub.map { (it.high + it.low + it.close) / 3.0 }
        val vols = sub.map { it.volume.toDouble() }
        val w = (0 until n).map { i -> Math.pow(0.5, (n - 1 - i) / 60.0) }
        val sw = w.sum()
        if (sw <= 0.0) return null
        val wn = w.map { it / sw }
        val avg = typical.zip(wn).sumOf { (p, x) -> p * x }
        val k = maxOf(1, (n * 0.3).toInt())
        val big = vols.zip(typical).sortedByDescending { it.first }.take(k)
        val vs = big.sumOf { it.first }
        val main = if (vs > 0.0) big.sumOf { (v, t) -> t * v } / vs else avg
        return Pair(avg, main)
    }
}
