package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.trade.RealPositionDao
import com.chin.stockanalysis.strategy.trade.RealPositionEntity
import com.chin.stockanalysis.strategy.trade.TTradeRecommendationEntity
import com.chin.stockanalysis.strategy.trade.gapPctOf
import com.chin.stockanalysis.strategy.trade.gapTDecision
import com.chin.stockanalysis.strategy.trade.GapTDecision
import kotlinx.coroutines.flow.first
import kotlin.math.sqrt

/**
 * 开盘跳空缺口做T信号 pipeline（tt_gap，2026-10-21）：C(缺口规则 gapTDecision) 为核心 + A(技术面快照) 反向否决。
 * 与 PC smalltools/_tt_gap.py::tt_gap_signal 同一公式（回测最优 ENS_CA：胜率78.7% 累计+81.5%）。
 * APK 端独立生成并落库（t_trade_recommendations 表 source="TT_GAP"），解套/做T「信号」视图与通知共用。
 * 同名 private 辅助加 tg 前缀以避免与 SignalNodes.kt 同包冲突。
 */
private data class TtGapSnap(val close: Double, val high: Double, val low: Double, val open: Double, val volume: Double)
private data class TtGapResult(
    val action: String, val buyZone: Double, val sellZone: Double,
    val gap: Double, val note: String
)
private data class TtGapRow(val h: SigHolding, val result: TtGapResult?, val err: String?)

private fun tgD(v: Any?): Double = when (v) {
    is Double -> v
    is Float -> v.toDouble()
    is Number -> v.toDouble()
    is String -> v.toDoubleOrNull() ?: 0.0
    else -> 0.0
}

private fun tgSma(s: List<Double>, n: Int): Double? =
    if (s.size < n || n <= 0) null else s.takeLast(n).average()

private fun tgBoll(c: List<Double>, n: Int = 20, k: Int = 2): Triple<Double?, Double?, Double?> {
    val mid = tgSma(c, n) ?: return Triple(null, null, null)
    val varr = c.takeLast(n).map { (it - mid) * (it - mid) }.average()
    val sd = sqrt(varr)
    return Triple(mid - k * sd, mid, mid + k * sd)
}

private fun tgKdj(h: List<Double>, l: List<Double>, c: List<Double>, n: Int = 9): Triple<Double?, Double?, Double?> {
    if (c.size < n) return Triple(null, null, null)
    val ks = ArrayList<Double>()
    for (i in n - 1 until c.size) {
        val wh = if (i < h.size) h.subList(i - n + 1, i + 1).maxOrNull()!! else c.subList(i - n + 1, i + 1).maxOrNull()!!
        val wl = if (i < l.size) l.subList(i - n + 1, i + 1).minOrNull()!! else c.subList(i - n + 1, i + 1).minOrNull()!!
        val rng = wh - wl
        ks.add(if (rng > 0) (c[i] - wl) / rng * 100.0 else 50.0)
    }
    val k = ks.last()
    val prevK = if (ks.size >= 2) ks[ks.size - 2] else k
    val dd = (2.0 / 3) * prevK + (1.0 / 3) * k
    val j = 3 * k - 2 * dd
    return Triple(k, dd, j)
}

private fun tgBare2full(c: String): String {
    val s = c.trim()
    if (s.startsWith("sh") || s.startsWith("sz") || s.startsWith("bj")) return s
    if (s.startsWith("6")) return "sh$s"
    if (s.startsWith("0") || s.startsWith("3")) return "sz$s"
    if (s.startsWith("8") || s.startsWith("4")) return "bj$s"
    return s
}

private fun tgMapPeriod(p: String?): String = when (p) {
    "ShortTermQuant" -> "短线"; "MidTermQuant" -> "中线"; "LongTermQuant" -> "长线"; else -> "未分类"
}

private suspend fun tgLoadHoldings(ctx: PipelineContext): List<SigHolding> {
    val json = tgLoadHoldingsFromJson(ctx)
    if (json != null) return json
    return try {
        val dao: RealPositionDao = StockDatabase.getInstance(ctx.androidContext).realPositionDao()
        dao.getAllActive().map { e: RealPositionEntity ->
            SigHolding(
                code = e.stockCode, name = e.stockName ?: e.stockCode,
                cost = e.avgBuyPrice, price = e.currentPrice,
                period = tgMapPeriod(e.periodType), sector = e.sector ?: ""
            )
        }
    } catch (e: Exception) {
        ctx.log("tt_gap", "持仓载入失败: ${e.message}")
        emptyList()
    }
}

private fun tgLoadHoldingsFromJson(ctx: PipelineContext): List<SigHolding>? {
    return try {
        val f = java.io.File(ctx.androidContext.filesDir, "_holdings.json")
        if (!f.exists()) return null
        val arr = org.json.JSONArray(f.readText(Charsets.UTF_8))
        val out = ArrayList<SigHolding>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val qty = o.optDouble("qty", o.optDouble("quantity", 0.0))
            if (qty <= 0) continue
            val raw = o.optString("code", o.optString("secid", "").split(".").last())
            val code = tgBare2full(raw)
            val cost = o.optDouble("avg", o.optDouble("avgBuyPrice", 0.0))
            out.add(
                SigHolding(
                    code = code, name = o.optString("name", code), cost = cost, price = 0.0,
                    period = tgMapPeriod(o.optString("periodType", o.optString("period", ""))),
                    sector = o.optString("sector", "")
                )
            )
        }
        out.ifEmpty { null }
    } catch (e: Exception) {
        ctx.log("tt_gap", "holdings.json 解析失败: ${e.message}")
        null
    }
}

private suspend fun tgSnapsOf(ctx: PipelineContext, code: String, n: Int = 60): List<DailySnapshotEntity> {
    return try {
        StockDatabase.getInstance(ctx.androidContext).dailySnapshotDao().getByCode(code, n)
            .sortedBy { it.date }
    } catch (_: Exception) {
        emptyList()
    }
}

private fun tgToSnapList(snaps: List<DailySnapshotEntity>): List<TtGapSnap> = snaps.map {
    TtGapSnap(tgD(it.close), tgD(it.high), tgD(it.low), tgD(it.open), tgD(it.volume))
}

// 缺口档 → (平均下影%, 平均上影%)，取自 smalltools/_t_decision.py::_SHADOW（与 PC 同一张）
private val TTGAP_SHADOW = listOf(
    doubleArrayOf(-99.0, -5.0, 1.69, 3.34),
    doubleArrayOf(-5.0, -3.0, 1.58, 2.37),
    doubleArrayOf(-3.0, -2.0, 1.34, 1.98),
    doubleArrayOf(-2.0, -1.0, 1.08, 1.60),
    doubleArrayOf(-1.0, -0.5, 0.89, 1.27),
    doubleArrayOf(-0.5, 0.5, 0.86, 1.02),
    doubleArrayOf(0.5, 1.0, 1.03, 1.13),
    doubleArrayOf(1.0, 2.0, 1.25, 1.37),
    doubleArrayOf(2.0, 3.0, 1.50, 1.69),
    doubleArrayOf(3.0, 5.0, 1.62, 2.02),
    doubleArrayOf(5.0, 99.0, 2.42, 2.04),
)
private fun tgShadowEst(g: Double): Pair<Double, Double> {
    for (r in TTGAP_SHADOW) {
        if (g >= r[0] && g < r[1]) return r[2] to r[3]
    }
    return 0.9 to 1.0
}

// ── 载入（与 signal_load 同口径，独立 module 保证两端 stage key 一致）──
class TtGapLoadNode : PipelineNode<Any?, Any?> {
    override val nodeId = "tt_gap_load"; override val nodeName = "持仓载入+日K"; override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = tgLoadHoldings(context)
        context.stageOutputs["signal_holdings"] = hs
        context.stageOutputs["tt_gap_holdings"] = hs
        return mapOf("count" to hs.size)
    }
}

// ── 计算：C(缺口规则)为核心 + A(技术面)反向否决 ──
class TtGapComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "tt_gap_compute"; override val nodeName = "开盘跳空缺口做T信号(C核心+A否决)"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["signal_holdings"] as? List<*>)?.filterIsInstance<SigHolding>() ?: emptyList()
        val rows = hs.map { h ->
            val snaps = tgToSnapList(tgSnapsOf(context, h.code, 60))
            if (snaps.size < 2) return@map TtGapRow(h, null, "无K线")
            val c = snaps.map { it.close }; val hi = snaps.map { it.high }; val lo = snaps.map { it.low }; val v = snaps.map { it.volume }
            val prevClose = c[c.size - 2]
            val openToday = snaps.last().open
            // C 核心：缺口规则（与 PC _t_decision.decide 同表）
            val gap = gapPctOf(prevClose, openToday)
            val crash = false   // 大盘暴跌代理：APK 端如需可接实时上证跌幅
            val dec: GapTDecision = gapTDecision(gap, crash)
            var action = when (dec.action) {
                "T_BUY" -> "正T"; "RT_SELL" -> "反T"; else -> "震荡"
            }
            // 价位（镜像 _t_decision.decide 缺口下/上影定价）
            val (loSh, upSh) = tgShadowEst(gap)
            val buyZone = openToday * (1 - loSh * 0.5 / 100)
            val sellZone = openToday * (1 + upSh * 0.5 / 100)
            // A 否决：技术面快照（镜像 SignalTtComputeNode）
            val vwap = (hi.last() + lo.last() + c.last()) / 3.0
            val vr = v.last() / (tgSma(v, 5) ?: 1.0)
            val (_, _, bup) = tgBoll(c, 20, 2)
            val (_, _, j) = tgKdj(hi, lo, c, 5)
            val aAction = if (c.last() >= vwap && vr > 1.0 && (j != null && j < 70)) "正T"
                          else if ((bup != null && c.last() >= bup) && vr > 1.5 && (j != null && j > 70)) "反T" else "震荡"
            if (action != "震荡" && aAction != "震荡" && aAction != action) action = "震荡"
            TtGapRow(h, TtGapResult(action, buyZone, sellZone, gap, dec.note ?: ""), null)
        }
        context.stageOutputs["tt_gap_rows"] = rows
        return mapOf("rows" to rows.size)
    }
}

// ── 输出：写 stageOutputs["tt_gap_lines"] + 落库 t_trade_recommendations(source=TT_GAP) ──
class TtGapOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "tt_gap_output"; override val nodeName = "开盘跳空缺口做T信号输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val rows = (context.stageOutputs["tt_gap_rows"] as? List<*>) ?: emptyList<Any>()
        val lines = ArrayList<String>()
        val entities = ArrayList<TTradeRecommendationEntity>()
        val today = java.time.LocalDate.now().toString()
        for (r in rows) {
            try {
                val t = r as? TtGapRow ?: continue
                if (t.err != null) { lines.add("⚠️ ${t.h.name}(${t.h.code})：${t.err}"); continue }
                val res = t.result ?: continue
                val verdict = when (res.action) {
                    "正T" -> "➡️ 正T(回踩买区低吸)"
                    "反T" -> "↩️ 反T(冲高卖区高抛)"
                    else -> "➖ 震荡"
                }
                lines.add("%s(%s) 缺口%+.2f%% %s 买%.2f 卖%.2f | %s".format(
                    t.h.name, t.h.code, res.gap, verdict, res.buyZone, res.sellZone, res.note))
                // 落库（仅正T/反T，震荡不落）
                if (res.action != "震荡") {
                    val (sigType, suggested, target) = if (res.action == "正T")
                        Triple("T_BUY", res.buyZone, res.sellZone)
                    else Triple("RT_SELL", res.sellZone, res.buyZone)
                    val exp = if (suggested > 0) (target - suggested) / suggested * 100 else 0.0
                    entities.add(TTradeRecommendationEntity(
                        stockCode = t.h.code, stockName = t.h.name, tradeDate = today,
                        signalType = sigType, suggestedPrice = suggested, targetPrice = target,
                        quantity = 0, expectedProfitPct = exp, reason = res.note,
                        status = "PENDING", source = "TT_GAP"
                    ))
                }
            } catch (e: Exception) {
                lines.add("⚠️ 信号渲染失败：${e.message}")
            }
        }
        context.stageOutputs["tt_gap_lines"] = lines
        // 持久化到 Room（复用 t_trade_recommendations 表，source=TT_GAP，每日覆盖）
        try {
            val dao = StockDatabase.getInstance(context.androidContext).tTradeRecommendationDao()
            dao.deleteBySource("TT_GAP")
            if (entities.isNotEmpty()) dao.insertAll(entities)
        } catch (e: Exception) {
            context.log("tt_gap", "落库失败: ${e.message}")
        }
        return mapOf("lines" to lines.size, "saved" to entities.size)
    }
}
