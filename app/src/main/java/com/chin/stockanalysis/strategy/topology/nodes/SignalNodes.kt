package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.trade.RealPositionDao
import com.chin.stockanalysis.strategy.trade.RealPositionEntity
import kotlinx.coroutines.flow.first
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * 持仓信号三合一节点（APK 端，2026-10-11）。
 * 与 PC smalltools/_signal_lib.py 同一参数口径（选股/做T/解套），共用 usecases/signal_*_pipeline.xml。
 * 持仓成本用 Room avgBuyPrice；主力净流入/筹码峰在 APK 端无本地实时数据，标注「需联网」。
 */
data class SigHolding(
    val code: String, val name: String, val cost: Double, val price: Double,
    val period: String, val sector: String,
    // 2026-12-16：买入日期（T+1 闸门用）。空 = 买入日未知 → 按存量老仓处理。
    val buyDate: String = "",
    // 2026-12-20：逐票操作方式（tt=做T / un=解套 / swing=波段），与 PC holdings.json mode 同口径
    val mode: String = "tt",
    // 2026-12-21：逐票实盘/模拟（PC holdings.json live 字段镜像）
    val live: Boolean = false
)

/**
 * 2026-12-16：「一次涨停都解不了套」所需的最小亏损幅度（%）。
 * 与 PC 端 smalltools/screen/hold_age.py::one_limit_unbind_pct 同口径。
 * 现价 P、成本 C；涨停后 P*(1+L) >= C 才解套 ⇒ 临界亏损 = 1 - 1/(1+L)。
 * 主板 L=10% → 9.09%；双创 L=20% → 16.67%；北交所 L=30% → 23.08%。
 */
private fun oneLimitUnbindPct(code: String, name: String = ""): Double {
    val bare = code.takeLast(6)
    val limit = when {
        name.uppercase().removePrefix("*").startsWith("ST") -> 0.05   // 2026-12-17: ST 看名称
        bare.startsWith("30") || bare.startsWith("68") -> 0.20
        bare.startsWith("4") || bare.startsWith("8") -> 0.30
        else -> 0.10
    }
    return (1.0 - 1.0 / (1.0 + limit)) * 100.0
}

private fun d(v: Any?): Double = when (v) {
    is Double -> v
    is Float -> v.toDouble()
    is Number -> v.toDouble()
    is String -> v.toDoubleOrNull() ?: 0.0
    else -> 0.0
}

private fun sma(s: List<Double>, n: Int): Double? =
    if (s.size < n || n <= 0) null else s.takeLast(n).average()

private fun atr(h: List<Double>, l: List<Double>, c: List<Double>, n: Int = 14): Double? {
    if (c.size < 2) return null
    val trs = ArrayList<Double>()
    for (i in 1 until c.size) {
        val pc = c[i - 1]
        val hh = if (i < h.size) h[i] else c[i]
        val ll = if (i < l.size) l[i] else c[i]
        trs.add(max(hh - ll, max(kotlin.math.abs(hh - pc), kotlin.math.abs(ll - pc))))
    }
    if (trs.size < n) return if (trs.isEmpty()) null else trs.average()
    return trs.takeLast(n).average()
}

private fun bias(c: List<Double>, n: Int = 6): Double? {
    val ma = sma(c, n) ?: return null
    if (ma == 0.0) return null
    return (c.last() - ma) / ma * 100.0
}

private fun boll(c: List<Double>, n: Int = 20, k: Int = 2): Triple<Double?, Double?, Double?> {
    val mid = sma(c, n) ?: return Triple(null, null, null)
    val varr = c.takeLast(n).map { (it - mid) * (it - mid) }.average()
    val sd = sqrt(varr)
    return Triple(mid - k * sd, mid, mid + k * sd)
}

private fun macd(c: List<Double>, fast: Int = 12, slow: Int = 26, sig: Int = 9): Triple<Double?, Double?, Double?> {
    if (c.size < slow + sig) return Triple(null, null, null)
    fun ema(seq: List<Double>, p: Int): List<Double> {
        val k = 2.0 / (p + 1)
        val out = ArrayList<Double>()
        out.add(seq[0])
        for (i in 1 until seq.size) out.add(out.last() * (1 - k) + seq[i] * k)
        return out
    }
    val ef = ema(c, fast); val es = ema(c, slow)
    val dif = ef.mapIndexed { i, v -> v - es[i] }
    val dea = ema(dif, sig)
    val hist = dif.mapIndexed { i, v -> v - dea[i] }
    return Triple(dif.last(), dea.last(), hist.last())
}

private fun kdj(h: List<Double>, l: List<Double>, c: List<Double>, n: Int = 9): Triple<Double?, Double?, Double?> {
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

private fun bare2full(c: String): String {
    val s = c.trim()
    if (s.startsWith("sh") || s.startsWith("sz") || s.startsWith("bj")) return s
    if (s.startsWith("6")) return "sh$s"
    if (s.startsWith("0") || s.startsWith("3")) return "sz$s"
    if (s.startsWith("8") || s.startsWith("4")) return "bj$s"
    return s
}

/**
 * 与 PC 对齐：优先读 app filesDir 下的 _holdings.json（PC 同款文件，可通过云同步/导出落地，
 * 字段 code/name/qty/avg/secid/sector），存在则以其为准；否则回落 Room real_positions
 * （Room 本就由云同步 real_positions 填充，与 PC _holdings.json 同源）。
 */
private suspend fun loadHoldings(ctx: PipelineContext): List<SigHolding> {
    val json = loadHoldingsFromJson(ctx)
    if (json != null) return json
    return try {
        val dao: RealPositionDao = StockDatabase.getInstance(ctx.androidContext).realPositionDao()
        dao.getAllActive().map { e: RealPositionEntity ->
            SigHolding(
                code = e.stockCode, name = e.stockName ?: e.stockCode,
                cost = e.avgBuyPrice, price = e.currentPrice,
                period = mapPeriod(e.periodType), sector = e.sector ?: "",
                buyDate = e.buyDate ?: "",
                mode = com.chin.stockanalysis.strategy.trade.HoldMode.modeOf(ctx.androidContext, e.stockCode),
                live = com.chin.stockanalysis.strategy.trade.HoldMode.isLive(ctx.androidContext, e.stockCode)
            )
        }
    } catch (e: Exception) {
        ctx.log("signal", "持仓载入失败: ${e.message}")
        emptyList()
    }
}

private fun loadHoldingsFromJson(ctx: PipelineContext): List<SigHolding>? {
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
            val code = bare2full(raw)
            val cost = o.optDouble("avg", o.optDouble("avgBuyPrice", 0.0))
            out.add(
                SigHolding(
                    code = code, name = o.optString("name", code), cost = cost, price = 0.0,
                    period = mapPeriod(o.optString("periodType", o.optString("period", ""))),
                    sector = o.optString("sector", ""),
                    // 2026-12-16：T+1 闸门用买入日期（PC 镜像键：entered_date / buy_date）
                    buyDate = o.optString("entered_date", o.optString("buy_date", o.optString("buyDate", ""))),
                    mode = run {
                        val m = o.optString("mode", "").trim().lowercase()
                        if (m == "un" || m == "swing") m
                        else com.chin.stockanalysis.strategy.trade.HoldMode.modeOf(ctx.androidContext, code)
                    },
                    live = o.optBoolean("live", false)
                )
            )
        }
        out.ifEmpty { null }
    } catch (e: Exception) {
        ctx.log("signal", "holdings.json 解析失败: ${e.message}")
        null
    }
}

private fun mapPeriod(p: String?): String = when (p) {
    "ShortTermQuant" -> "短线"; "MidTermQuant" -> "中线"; "LongTermQuant" -> "长线"; else -> "未分类"
}

private suspend fun snapsOf(ctx: PipelineContext, code: String, n: Int = 60): List<DailySnapshotEntity> {
    return try {
        // 2026-11-20：统一消毒——原始表里平安银行11-13串码(high=3634)会让 ATR 算成 4320%
        com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
            StockDatabase.getInstance(ctx.androidContext).dailySnapshotDao().getByCode(code, n)
                .sortedBy { it.date })
    } catch (_: Exception) {
        emptyList()
    }
}

private fun toSnapList(snaps: List<DailySnapshotEntity>): List<Snap> = snaps.map {
    Snap(d(it.close), d(it.high), d(it.low), d(it.open), d(it.volume))
}

private data class Snap(val close: Double, val high: Double, val low: Double, val open: Double, val volume: Double)

// ── 载入 ──
class SignalLoadNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_load"; override val nodeName = "信号持仓载入"; override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = loadHoldings(context)
        context.stageOutputs["signal_holdings"] = hs
        return mapOf("count" to hs.size)
    }
}

// ── 选股(日线多因子) ──
class SignalSelComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_sel_compute"; override val nodeName = "选股参数计算"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["signal_holdings"] as? List<SigHolding>) ?: return emptyMap<String, Any>()
        val rows = hs.map { h ->
            val snaps = toSnapList(snapsOf(context, h.code, 60))
            if (snaps.isEmpty()) return@map Triple(h, null, "无K线")
            val c = snaps.map { it.close }; val hi = snaps.map { it.high }; val lo = snaps.map { it.low }; val v = snaps.map { it.volume }
            val ma20 = sma(c, 20); val ma60 = sma(c, 60)
            val at = atr(hi, lo, c, 14)
            val bi = bias(c, 6); val (_, bmid, _) = boll(c, 20, 2)
            val vol5 = sma(v, 5) ?: 0.0; val vr = if (vol5 > 0) v.last() / vol5 else 1.0
            val atrPct = if (at != null && c.last() > 0) at / c.last() * 100 else null
            val m = mapOf("ma20" to ma20, "ma60" to ma60, "atr" to at, "atrPct" to atrPct,
                "bias" to bi, "bollMid" to bmid, "volRatio" to vr, "price" to c.last())
            Triple(h, m, null)
        }
        context.stageOutputs["signal_sel_rows"] = rows
        return mapOf("rows" to rows.size)
    }
}

class SignalSelOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_sel_output"; override val nodeName = "选股信号输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val rows = (context.stageOutputs["signal_sel_rows"] as? List<*>) ?: emptyList<Any>()
        val lines = ArrayList<String>()
        for (r in rows) {
            try {
                val t = r as? Triple<*, *, *> ?: continue
                val h = t.first as? SigHolding ?: continue
                val m = (t.second as? Map<*, *>) ?: emptyMap<Any, Any>()
                val err = t.third as? String
                if (err != null) { lines.add("⚠️ ${h.name}(${h.code})：$err"); continue }
                val p = (m["price"] as? Number)?.toDouble() ?: 0.0
                val ma20 = (m["ma20"] as? Number)?.toDouble()
                val ma60 = (m["ma60"] as? Number)?.toDouble()
                val bias = (m["bias"] as? Number)?.toDouble()
                val atrPct = (m["atrPct"] as? Number)?.toDouble()
                val volRatio = (m["volRatio"] as? Number)?.toDouble() ?: 0.0
                val trendUp = (ma20 != null && p >= (ma20 * 0.98)) || (ma60 != null && p >= ma60)
                val lowAbsorb = (bias != null && bias >= -5 && bias <= 5)
                val atrOk = (atrPct != null && atrPct >= 2 && atrPct <= 5)
                val flags = ArrayList<String>()
                if (trendUp) flags.add("趋势向上")
                if (lowAbsorb) flags.add("BIAS健康(-5~5)")
                if (atrOk) flags.add("ATR空间%.1f%%".format(atrPct))
                val verdict = if (trendUp) "✅ 低吸/可埋伏" else "➖ 观察"
                lines.add("%s(%s) 现%.2f MA20=%s MA60=%s BIAS=%s 量比%.2f | %s %s".format(
                    h.name, h.code, p,
                    "%.2f".format(ma20 ?: 0.0), "%.2f".format(ma60 ?: 0.0),
                    "%.1f".format(bias ?: 0.0), volRatio, verdict, flags.joinToString(" ")
                ))
            } catch (e: Exception) {
                lines.add("⚠️ 信号渲染失败：${e.message}")
            }
        }
        context.stageOutputs["signal_lines"] = lines
        return mapOf("lines" to lines.size)
    }
}

// ── 做T(分时+5/15分) ──
class SignalTtComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_tt_compute"; override val nodeName = "做T参数计算"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = ((context.stageOutputs["signal_holdings"] as? List<SigHolding>) ?: emptyList())
            .filter { it.mode == "tt" || it.mode == "swing" }  // 2026-12-21：手动/解套不走做T信号（解套走 signal_unwind）
        val rows = hs.map { h ->
            val snaps = toSnapList(snapsOf(context, h.code, 60))
            if (snaps.isEmpty()) return@map Triple(h, null, "无K线")
            val c = snaps.map { it.close }; val hi = snaps.map { it.high }; val lo = snaps.map { it.low }; val v = snaps.map { it.volume }
            val vwap = (hi.last() + lo.last() + c.last()) / 3.0
            val vr = v.last() / (sma(v, 5) ?: 1.0)
            val (_, bmid, bup) = boll(c, 20, 2)
            val (_, _, hist) = macd(c, 6, 13, 5)
            val (_, _, j) = kdj(hi, lo, c, 5)
            val at = atr(hi, lo, c, 14)
            val atrPct = if (at != null && c.last() > 0) at / c.last() * 100 else null
            val m = mapOf("vwap" to vwap, "price" to c.last(), "volRatio" to vr,
                "bollMid" to bmid, "bollUp" to bup, "macdHist" to hist, "kdjJ" to j, "atrPct" to atrPct)
            Triple(h, m, null)
        }
        context.stageOutputs["signal_tt_rows"] = rows
        return mapOf("rows" to rows.size)
    }
}

class SignalTtOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_tt_output"; override val nodeName = "做T信号输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val rows = (context.stageOutputs["signal_tt_rows"] as? List<*>) ?: emptyList<Any>()
        val lines = ArrayList<String>()
        for (r in rows) {
            try {
                val t = r as? Triple<*, *, *> ?: continue
                val h = t.first as? SigHolding ?: continue
                val m = (t.second as? Map<*, *>) ?: emptyMap<Any, Any>()
                val err = t.third as? String
                if (err != null) { lines.add("⚠️ ${h.name}(${h.code})：$err"); continue }
                val price = (m["price"] as? Number)?.toDouble() ?: 0.0
                val vwap = (m["vwap"] as? Number)?.toDouble() ?: 0.0
                val volRatio = (m["volRatio"] as? Number)?.toDouble() ?: 0.0
                val bollMid = (m["bollMid"] as? Number)?.toDouble() ?: 0.0
                val bollUp = (m["bollUp"] as? Number)?.toDouble()
                val macdHist = (m["macdHist"] as? Number)?.toDouble() ?: 0.0
                val kdjJ = (m["kdjJ"] as? Number)?.toDouble() ?: 0.0
                val atrPct = (m["atrPct"] as? Number)?.toDouble() ?: 0.0
                val aboveVwap = price >= vwap
                val posT = aboveVwap && volRatio > 1.0 && kdjJ < 70
                val negT = (bollUp != null && price >= bollUp) && volRatio > 1.5 && kdjJ > 70
                val verdict = if (posT) "➡️ 正T(回踩VWAP低吸)" else if (negT) "↩️ 反T(冲高上轨高抛)" else "➖ 震荡"
                lines.add("%s(%s) 现%.2f VWAP≈%.2f 量比%.2f BOLL中%.2f/上%.2f MACD柱=%.2f KDJ_J=%.1f ATR%.1f%% | %s".format(
                    h.name, h.code, price, vwap, volRatio, bollMid, bollUp ?: 0.0, macdHist, kdjJ, atrPct, verdict))
            } catch (e: Exception) {
                lines.add("⚠️ 信号渲染失败：${e.message}")
            }
        }
        context.stageOutputs["signal_lines"] = lines
        return mapOf("lines" to lines.size)
    }
}

// ── 解套(日线+周线+成本筹码) ──
class SignalUnComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_un_compute"; override val nodeName = "解套参数计算"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = ((context.stageOutputs["signal_holdings"] as? List<SigHolding>) ?: emptyList())
            .filter { it.mode == "un" }  // 2026-12-20：解套管线只跑 mode=un
        val rows = hs.filter { it.cost > 0 }.map { h ->
            val snaps = toSnapList(snapsOf(context, h.code, 60))
            if (snaps.isEmpty()) return@map Triple(h, null, "无K线")
            val c = snaps.map { it.close }
            val ma20 = sma(c, 20); val ma60 = sma(c, 60)
            val wk = ArrayList<Double>()
            var i = 0
            while (i + 5 <= c.size) { wk.add(sma(c.subList(i, i + 5), 5) ?: c[i]); i += 5 }
            val (_, _, wkHist) = macd(wk, 6, 13, 5)
            val m = mapOf("cost" to h.cost, "price" to c.last(), "ma20" to ma20, "ma60" to ma60, "wkMacdHist" to wkHist)
            Triple(h, m, null)
        }
        context.stageOutputs["signal_un_rows"] = rows
        return mapOf("rows" to rows.size)
    }
}

class SignalUnOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "signal_un_output"; override val nodeName = "解套信号输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val rows = (context.stageOutputs["signal_un_rows"] as? List<*>) ?: emptyList<Any>()
        val lines = ArrayList<String>()
        for (r in rows) {
            try {
                val t = r as? Triple<*, *, *> ?: continue
                val h = t.first as? SigHolding ?: continue
                val m = (t.second as? Map<*, *>) ?: emptyMap<Any, Any>()
                val err = t.third as? String
                if (err != null) { lines.add("⚠️ ${h.name}(${h.code})：$err"); continue }
                val cost = (m["cost"] as? Number)?.toDouble() ?: 0.0
                val p = (m["price"] as? Number)?.toDouble() ?: 0.0
                val ma20 = (m["ma20"] as? Number)?.toDouble()
                val ma60 = (m["ma60"] as? Number)?.toDouble()
                val wkMacdHist = (m["wkMacdHist"] as? Number)?.toDouble()
                if (cost <= 0) { lines.add("${h.name}(${h.code}) 现%.2f 成本%.2f 未套牢（走做T/持有）".format(p, cost)); continue }
                val loss = (cost - p) / cost * 100.0
                if (loss <= 0) { lines.add("${h.name}(${h.code}) 现%.2f 成本%.2f 未套牢（走做T/持有）".format(p, cost)); continue }
                // 2026-12-16 用户口径：解套信号同样要求 **持仓 T+1**，且只处理
                // 「跌得多、一次涨停都解不了套」的票（浅套一次涨停即可回本 → 不出方案）。
                val today = java.time.LocalDate.now().toString()
                if (h.buyDate.take(10) == today) {
                    lines.add("${h.name}(${h.code}) 今日买入·T+1 未满，不出解套信号")
                    continue
                }
                val need = oneLimitUnbindPct(h.code, h.name)
                if (loss < need) {
                    lines.add("${h.name}(${h.code}) 套%.1f%% < 一次涨停解套临界%.1f%%（一次涨停可回本，暂不处理）".format(loss, need))
                    continue
                }
                val trendUp = (ma20 != null && p >= ma20)
                val wkUp = (wkMacdHist != null && wkMacdHist > 0)
                val verdict = if (trendUp && wkUp) "✅ 做T降成本（趋势向上+周线改善）"
                    else if (!trendUp) "⚠️ 反弹减仓（趋势弱）"
                    else "🟡 周线改善·网格做T"
                lines.add("%s(%s) 成本%.2f 现%.2f 套%.1f%% MA20=%s MA60=%s 周MACD柱=%s | %s".format(
                    h.name, h.code, cost, p, loss,
                    "%.2f".format(ma20 ?: 0.0), "%.2f".format(ma60 ?: 0.0),
                    "%.2f".format(wkMacdHist ?: 0.0), verdict
                ))
            } catch (e: Exception) {
                lines.add("⚠️ 信号渲染失败：${e.message}")
            }
        }
        context.stageOutputs["signal_lines"] = lines
        return mapOf("lines" to lines.size)
    }
}
