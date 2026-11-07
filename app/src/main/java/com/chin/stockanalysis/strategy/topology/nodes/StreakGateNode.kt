package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.predict.AIPredictionEngine
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.MergedSignalPool
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * ## 连板闸门 `streak_gate`（2026-11-05，手册 §37.4 的 APK 镜像）
 *
 * 上游 `n_ai` 的候选池按连板高度 N 过滤，输出到 `stageOutputs["n_streak_gate"]`，
 * 下游 `n_orders` 用 `sourceNode=n_streak_gate` 读取（GenerateOrdersNode 已支持）。
 *
 * 口径与 PC `smalltools/_streak_gate.py` / `_limit_streak_hint.py` 一致：
 *  N=0/1 保留；N=2 剔除；N=3 仅「低位+累计≤45%+大盘不跌透」保留；N>=4 剔除；
 *  N>=1 另加硬剔除 pos60>60 / 累计>70% / 换手>15% / 换手板(下影>3%)。
 * 涨停判定按板块阈值（主板 9.8 / 创业板+科创 19.5 / 北交所 29），用日线 close 环比，
 * 与 PC kline_store 同判据；复权毛刺按 close<=0 与涨幅上界过滤。
 *
 * ⚠ mode=report 只记日志不过滤，mode=off 完全跳过；默认 on（用户要求生效）。
 * ⚠ APK 日线来自 daily_snapshot（PC 保鲜种子），池外票读不到 → 按 N=0 保留，绝不误杀。
 */
class StreakGateNode(
    private val mode: String = "on",
    private val sourceNode: String = "n_ai",
    private val allowN3: Boolean = true,
    private val hardFilter: Boolean = true
) : BaseNode<Any, Any>("streak_gate", "连板闸门", NodeType.FILTER) {

    private data class Feat(
        val pos60: Double, val cum: Double, val turn: Double,
        val seal: Double, val mkt: String
    )

    override suspend fun execute(context: PipelineContext, input: Any): Any {
        if (mode.equals("off", true)) return input
        val src: Any = context.stageOutputs[sourceNode] ?: input
        val dao = try {
            StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
        } catch (e: Exception) {
            android.util.Log.w("StreakGate", "日线库不可用，闸门放行: ${e.message}")
            return src
        }
        val mkt = try {
            marketState(dao.getByCode("sh000001", 65).sortedBy { it.date })
        } catch (e: Exception) {
            "中线"
        }

        val codes: List<String> = when (src) {
            is AIPredictionEngine.AIPrediction -> src.topPicks.map { it.stockCode }
            is MergedSignalPool -> src.boostedSignals.map { it.stockCode }
            else -> emptyList()
        }
        val blocked = HashSet<String>()
        for (c in codes.distinct()) {
            val snaps = try {
                dao.getByCode(c, 80).sortedBy { it.date }
            } catch (e: Exception) {
                continue
            }
            if (snaps.size < 10) continue      // 池外/无日线 → 放行，不误杀
            val n = streakOf(snaps, c)
            if (n <= 0) continue
            val ft = featsOf(snaps, n, mkt)
            if (!keep(n, ft)) blocked.add(c)
        }
        android.util.Log.i(
            "StreakGate",
            "mode=$mode 池=${codes.size} 剔除=${blocked.size} ${blocked.take(5)}"
        )
        if (mode.equals("report", true) || blocked.isEmpty()) return src

        return when (src) {
            is AIPredictionEngine.AIPrediction -> src.copy(
                topPicks = src.topPicks.filterNot { it.stockCode in blocked }
            )
            is MergedSignalPool -> src.copy(
                boostedSignals = src.boostedSignals.filterNot { it.stockCode in blocked }
            )
            else -> src
        }
    }

    private fun thOf(code: String): Double {
        val c6 = code.takeLast(6)
        return when {
            c6.startsWith("300") || c6.startsWith("301") || c6.startsWith("688") -> 19.5
            c6.startsWith("8") || c6.startsWith("4") -> 29.0
            else -> 9.8
        }
    }

    /** 截至最后一根连续涨停板数。 */
    private fun streakOf(snaps: List<DailySnapshotEntity>, code: String): Int {
        val th = thOf(code)
        var n = 0
        for (i in snaps.lastIndex downTo 1) {
            val prev = snaps[i - 1].close
            val cur = snaps[i].close
            if (prev <= 0 || cur <= 0) break
            val chg = (cur / prev - 1.0) * 100.0
            val lu = chg >= th && chg <= th + 1.2 && abs(chg) <= th * 2.2
            if (!lu) break
            n++
        }
        return n
    }

    private fun featsOf(snaps: List<DailySnapshotEntity>, n: Int, mkt: String): Feat {
        val i = snaps.lastIndex
        val i0 = i - n + 1
        if (i0 - 1 < 0 || snaps[i0 - 1].close <= 0) return Feat(50.0, 0.0, 0.0, 0.0, mkt)
        val base = snaps[i0 - 1].close
        val j0 = max(0, i0 - 60)
        var hh = base
        var ll = base
        for (k in j0 until i0) {
            hh = max(hh, snaps[k].high)
            ll = min(ll, snaps[k].low)
        }
        val cur = snaps[i]
        return Feat(
            pos60 = if (hh > ll) (base - ll) / (hh - ll) * 100.0 else 50.0,
            cum = (cur.close / base - 1.0) * 100.0,
            turn = cur.turnoverRate,
            seal = if (cur.close > 0) (cur.close - cur.low) / cur.close * 100.0 else 0.0,
            mkt = mkt
        )
    }

    /** 与 `_market_env.state3` 同阈值的轻量三态（跌透 / 中线 / 强势）。 */
    private fun marketState(snaps: List<DailySnapshotEntity>): String {
        if (snaps.size < 60) return "中线"
        val cl = snaps.map { it.close }
        val i = cl.lastIndex
        if (cl[i] <= 0 || cl[i - 5] <= 0 || cl[i - 20] <= 0) return "中线"
        val r5 = (cl[i] / cl[i - 5] - 1.0) * 100.0
        val r20 = (cl[i] / cl[i - 20] - 1.0) * 100.0
        val ma20 = cl.subList(i - 19, i + 1).average()
        val ma60 = cl.subList(i - 59, i + 1).average()
        val hh = snaps.subList(i - 59, i + 1).maxOf { it.high }
        val ll = snaps.subList(i - 59, i + 1).minOf { it.low }
        val pos60 = if (hh > ll) (cl[i] - ll) / (hh - ll) * 100.0 else 50.0
        return when {
            r5 <= -4 || (cl[i] < ma60 && pos60 <= 20 && r20 <= -5) -> "跌透"
            cl[i] > ma20 && ma20 > ma60 && r20 >= 3 -> "强势"
            else -> "中线"
        }
    }

    private fun keep(n: Int, ft: Feat): Boolean {
        if (hardFilter && (ft.pos60 > 60 || ft.cum > 70 || ft.turn > 15 || ft.seal > 3)) {
            return false
        }
        return when {
            n >= 4 -> false
            n == 2 -> false
            n == 3 -> allowN3 && ft.pos60 <= 40 && ft.cum <= 45 && ft.mkt != "跌透"
            else -> true
        }
    }
}
