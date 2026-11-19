package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.DivergenceAlgo
import com.chin.stockanalysis.strategy.trade.trading.PositionSync
import com.chin.stockanalysis.strategy.topology.core.*

/**
 * ## 三维背离检测（APK 镜像，对应 PC smalltools/_divergence.py，2026-11-15）
 *
 * 价格↔MACD(DIF) / 价格↔OBV / 价格↔RSI(6) 三个维度的顶/底背离，与 Python 端同口径：
 * pivot 识别价格摆点 → 价格创极值而指标未同步 = 背离；摆点幅度 ≥2%、确认极点距今 ≤30 日才计分。
 * 底背离看涨（选股加分）、顶背离看跌（减分）。
 *
 * 输出 [DivergenceAlgo.Divergence3D]，存入 stageOutputs["n_divergence"]，供选股打分节点消费
 * （底背离 +3/维、顶背离 -4/维；并接大盘 regime 闸：跌透助力底背离、强势削弱）。
 *
 * 候选代码：优先用节点 config 的 `code`，否则取 input（字符串）。缺日K 或不足 40 根 → 优雅降级。
 */
class DivergenceNode(
    private val code: String = "",
    private val maxBars: Int = 260
) : BaseNode<Any, DivergenceAlgo.Divergence3D>(
    "divergence", "三维背离检测", NodeType.FACTOR_COMPUTE
) {

    companion object {
        private const val TAG = "Divergence"
    }

    override suspend fun execute(context: PipelineContext, input: Any): DivergenceAlgo.Divergence3D {
        return try {
            val raw = if (code.isNotEmpty()) code else input.toString()
            val full = if (raw.startsWith("sh") || raw.startsWith("sz") || raw.startsWith("bj")) raw
            else PositionSync.full(raw)
            val dao = StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
            val snaps = dao.getByCode(full, maxBars).sortedBy { it.date }
            if (snaps.size < 40) {
                val r = DivergenceAlgo.Divergence3D(null, null, null, "数据不足(${snaps.size})")
                context.setStageOutput("n_divergence", r)
                context.log(nodeId, "🔀 $nodeName: ${r.text}")
                return r
            }
            val bars = snaps.map {
                DivergenceAlgo.Bar(it.close, it.high, it.low, it.volume.toDouble())
            }
            val divs = DivergenceAlgo.divergence3d(bars)
            context.setStageOutput("n_divergence", divs)
            context.log(nodeId, "🔀 三维背离: ${divs.text}")
            divs
        } catch (e: Exception) {
            Log.e(TAG, "三维背离异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})")
            val r = DivergenceAlgo.Divergence3D(null, null, null, "异常: ${e.message}")
            context.setStageOutput("n_divergence", r)
            r
        }
    }
}
