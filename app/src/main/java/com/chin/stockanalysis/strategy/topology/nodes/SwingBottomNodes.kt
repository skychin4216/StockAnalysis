package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import kotlin.math.*

/**
 * 波段底线扫描 pipeline（swing_bottom，2026-10-22）：全池扫描找「当前价贴可预测支撑带下沿(slo) + 支撑带上升/走平(漂移>=0)」
 * 且历史回测(贴下沿+支撑上升)的 未来5日收盘超当前 命中率 >= 55% 的票。
 * 与 PC smalltools/_swing_bottom.py 同公式（对数回归 floor+BOLL下轨 互补），双端共享（exe/apk 共用同一 XML）。
 */
private const val SB_BUF = 0.015
private const val SB_LOW_BUF = 0.02
private const val SB_W = 60
private const val SB_SIG_MAX = 1.5
private const val SB_AMP_MIN = 2.0
private const val SB_HIT_GATE = 55.0

private data class SbModel(
    val price: Double, val slo: Double, val shi: Double, val sig: Double,
    val driftF: Double, val driftB: Double, val amp: Double
)
private data class SbCand(
    val code: String, val name: String, val price: Double, val driftF: Double,
    val sig: Double, val amp: Double, val score: Double, val buy: Double, val sell: Double,
    val hit3: Double, val hit5: Double, val n: Int, val err: Double, val cashCow: String = ""
)

private fun sbD(v: Any?): Double = when (v) {
    is Double -> v
    is Float -> v.toDouble()
    is Number -> v.toDouble()
    is String -> v.toDoubleOrNull() ?: 0.0
    else -> 0.0
}

private fun sbLinreg(xs: List<Int>, ys: List<Double>): Pair<Double, Double> {
    val n = xs.size
    val sx = xs.sum().toDouble(); val sy = ys.sum()
    val sxx = xs.sumOf { it.toDouble() * it.toDouble() }
    val sxy = xs.zip(ys) { x, y -> x.toDouble() * y }.sum()
    val d = n * sxx - sx * sx
    if (d == 0.0) return 0.0 to 0.0
    val m = (n * sxy - sx * sy) / d
    return m to (sy - m * sx) / n
}

private fun sbSupportModel(c: List<Double>, h: List<Double>, l: List<Double>, d: Int): SbModel? {
    val lo = d - SB_W + 1
    if (lo < 0) return null
    val win = c.subList(lo, d + 1)
    val floor = (0 until SB_W).map { i ->
        val s = max(0, i - 9)
        win.subList(s, i + 1).minOrNull() ?: 0.0
    }
    val bl = (0 until SB_W).map { i ->
        val s = win.subList(max(0, i - 19), i + 1)
        val mid = s.average()
        val sd = sqrt(s.map { (it - mid) * (it - mid) }.average())
        mid - 2 * sd
    }
    val lf = floor.map { ln(it) }
    val lb = bl.map { ln(it) }
    val xs = (0 until SB_W).toList()
    val (mf, bf) = sbLinreg(xs, lf)
    val (mb, bb) = sbLinreg(xs, lb)
    val rf = lf.mapIndexed { i, v -> v - (mf * i + bf) }
    val rb = lb.mapIndexed { i, v -> v - (mb * i + bb) }
    val sigF = sqrt(rf.map { it * it }.average())
    val sigB = sqrt(rb.map { it * it }.average())
    val price = win.last()
    val nf = exp(mf * SB_W + bf)
    val nb = exp(mb * SB_W + bb)
    val slo = min(nf, nb); val shi = max(nf, nb)
    val pc = (0 until SB_W).map { i -> if (i > 0) win[i - 1] else win[i] }
    val amp = (SB_W - 20 until SB_W).map { i -> (h[lo + i] - l[lo + i]) / max(pc[i], 1e-9) }.sum() / 20.0 * 100.0
    return SbModel(price, slo, shi, max(sigF, sigB) * 100.0,
        (exp(mf) - 1) * 100.0, (exp(mb) - 1) * 100.0, amp)
}

private fun sbLowZone(m: SbModel): Boolean =
    m.price >= m.slo * (1 - SB_BUF) && m.price <= m.slo * (1 + SB_LOW_BUF)

private fun sbRising(m: SbModel): Boolean = m.driftF >= 0 || m.driftB >= 0

private fun sbEvalCurrent(c: List<Double>, h: List<Double>, l: List<Double>, d: Int): SbModel? {
    val m = sbSupportModel(c, h, l, d) ?: return null
    if (!sbLowZone(m) && !sbRising(m)) return null
    if (m.sig > SB_SIG_MAX && m.amp < SB_AMP_MIN) return null
    return m
}

private fun sbBacktest(c: List<Double>, h: List<Double>, l: List<Double>, N: Int): List<Double>? {
    if (N < SB_W + 6) return null
    var w3 = 0; var w5 = 0; var tot = 0; var errSum = 0.0
    val start = max(SB_W - 1, N - 120)
    for (d in start until N - 5) {
        val m = sbSupportModel(c, h, l, d) ?: continue
        if (!sbLowZone(m) && !sbRising(m)) continue
        val entry = m.price; tot++
        if (c[d + 3] > entry) w3++
        if (c[d + 5] > entry) w5++
        errSum += abs(l[d + 1] - m.slo) / entry * 100.0
    }
    if (tot < 3) return null
    return listOf(w3 * 100.0 / tot, w5 * 100.0 / tot, if (tot > 0) errSum / tot else 0.0)
}

/**
 * 单只个股的波段底线支撑（抄底价 slo + 买点 buy），及是否处低点区/上升、5日命中率。
 * 供持仓成本页「ETF抄底」列：展示支撑带下沿（抄底价）+ 数据日期；✅ 表示当前价已贴低点区、可抄底。
 * 与 smalltools/_swing_bottom.py 同公式（对数回归 floor+BOLL下轨 互补）。
 */
data class SwingBottomSupport(
    val slo: Double, val buy: Double, val inLowZone: Boolean, val rising: Boolean, val hit5: Double
)
fun swingBottomSupportFor(snaps: List<DailySnapshotEntity>): SwingBottomSupport? {
    if (snaps.size < SB_W + 6) return null
    val s = snaps.sortedBy { it.date }
    val c = s.map { sbD(it.close) }
    val h = s.map { sbD(it.high) }
    val l = s.map { sbD(it.low) }
    if ((c.takeLast(SB_W).minOrNull() ?: 0.0) <= 0.0) return null
    val m = sbSupportModel(c, h, l, c.size - 1) ?: return null
    val bt = sbBacktest(c, h, l, c.size) ?: return null
    val buy = m.slo * (1 + 0.003)
    return SwingBottomSupport(m.slo, buy, sbLowZone(m), sbRising(m), bt[1])
}

private fun sbCashCowMap(ctx: android.content.Context): Map<String, String> {
    return try {
        val txt = ctx.assets.open("data/_cash_cows.json").bufferedReader().use { it.readText() }
        val arr = JSONObject(txt).optJSONArray("stocks") ?: return emptyMap()
        val m = mutableMapOf<String, String>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val c = o.optString("code")
            if (c.isNotEmpty()) m[c] = o.optString("category")
        }
        m
    } catch (e: Exception) { emptyMap() }
}

class SwingBottomLoadNode : PipelineNode<Any?, Any?> {
    override val nodeId = "swing_bottom_load"; override val nodeName = "全池K线载入"; override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = withContext(Dispatchers.IO) {
            try {
                StockDatabase.getInstance(context.androidContext).stockBasicDao().getAll().map { it.code }
            } catch (e: Exception) {
                context.log("swing_bottom", "载入代码失败: ${e.message}"); emptyList<String>()
            }
        }
        context.stageOutputs["sb_codes"] = codes
        return mapOf("pool" to codes.size)
    }
}

class SwingBottomComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "swing_bottom_compute"; override val nodeName = "支撑带+命中率闸门"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = (context.stageOutputs["sb_codes"] as? List<*>)?.filterIsInstance<String>() ?: emptyList()
        val cands = ArrayList<SbCand>()
        val cc = sbCashCowMap(context.androidContext)
        for (code in codes) {
            val (snaps, name) = withContext(Dispatchers.IO) {
                val db = StockDatabase.getInstance(context.androidContext)
                val s = try { db.dailySnapshotDao().getByCode(code, 200).sortedBy { it.date } } catch (e: Exception) { emptyList<DailySnapshotEntity>() }
                val nm = try { db.stockBasicDao().getByCode(code)?.name } catch (e: Exception) { null }
                s to (nm ?: code)
            }
            if (snaps.size < SB_W + 6) continue
            val c = snaps.map { sbD(it.close) }
            val h = snaps.map { sbD(it.high) }
            val l = snaps.map { sbD(it.low) }
            if ((c.takeLast(SB_W).minOrNull() ?: 0.0) <= 0.0) continue
            val m = sbEvalCurrent(c, h, l, c.size - 1) ?: continue
            val bt = sbBacktest(c, h, l, c.size) ?: continue
            if (bt[1] < SB_HIT_GATE) continue
            val score = if (m.sig > 0) m.amp / m.sig else 0.0
            val buy = m.slo * (1 + 0.003); val sell = m.slo + m.price * m.amp / 100.0 * 0.5
            val cow = cc[code.filter { it.isDigit() }] ?: ""
            cands.add(SbCand(code, name, m.price, m.driftF, m.sig, m.amp, score, buy, sell, bt[0], bt[1], c.size, bt[2], cow))
        }
        // 现金奶牛（长期持有标的）贴可预测支撑下沿时优先置顶
        cands.sortWith(compareBy<SbCand> { it.cashCow.isEmpty() }.thenByDescending { it.hit5 })
        context.stageOutputs["sb_cands"] = cands
        return mapOf("candidates" to cands.size)
    }
}

class SwingBottomOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "swing_bottom_output"; override val nodeName = "波段底线候选输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val cands = (context.stageOutputs["sb_cands"] as? List<*>)?.filterIsInstance<SbCand>() ?: emptyList()
        val lines = ArrayList<String>()
        for (r in cands) {
            val tag = if (r.cashCow.isNotEmpty()) " 🐄" + r.cashCow else ""
            lines.add("%s(%s)%s 价%.2f 漂移%.3f%% 残差%.3f%% 振幅%.2f%% 买%.2f 卖%.2f 命中3d=%.1f%% 命中5d=%.1f%%".format(
                r.name, r.code, tag, r.price, r.driftF, r.sig, r.amp, r.buy, r.sell, r.hit3, r.hit5))
        }
        context.stageOutputs["sb_lines"] = lines
        try {
            val obj = JSONObject()
            obj.put("gate", SB_HIT_GATE)
            obj.put("date", java.time.LocalDate.now().toString())
            val arr = JSONArray()
            for (r in cands) {
                val o = JSONObject()
                o.put("code", r.code); o.put("name", r.name); o.put("price", r.price)
                o.put("drift_f", r.driftF); o.put("sig", r.sig); o.put("amp", r.amp)
                o.put("buy", r.buy); o.put("sell", r.sell); o.put("hit3", r.hit3); o.put("hit5", r.hit5)
                o.put("cash_cow", r.cashCow)
                arr.put(o)
            }
            obj.put("candidates", arr)
            val f = File(context.androidContext.filesDir, "swing_bottom_candidates.json")
            f.writeText(obj.toString(2), Charsets.UTF_8)
        } catch (e: Exception) {
            context.log("swing_bottom", "落盘失败: ${e.message}")
        }
        return mapOf("lines" to lines.size, "saved" to cands.size)
    }
}
