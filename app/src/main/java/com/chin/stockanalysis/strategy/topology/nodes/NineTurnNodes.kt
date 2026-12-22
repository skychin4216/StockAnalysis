package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.min

/**
 * 九转（TD Buy Setup）+ **大盘闸** 扫描节点（nine_turn，2026-10-25）。
 *
 * 与 PC `smalltools/_nine_turn.py` 的 `scan()/market_gate()` 同口径（双端共享同一份
 * `nine_turn_pipeline.xml`）：
 *   · 信号：TD9 = 连续 9 根 `close[i] < close[i-4]`（也接受 8 连跌 `downStreak>=8`）
 *   · 大盘闸①：指数（默认 sh000001）收盘必须 < MA20 —— 上方为**负期望**
 *   · 大盘闸②：指数当日跌幅 > maxDayDrop（默认 -3.5%，超出=自由落体，不出信号）
 *   · 加分：指数自身 TD >= indexTdBonus（大盘同步超卖，胜率 55.3%→59.1%）
 *
 * 统计依据（719 只 / 2015-2026，`_nine_turn_market_bt.py --combo`）：
 *   TD9 基础 T+5 胜率 53.1%/+1.14%；MA20 上方 44.6%/-0.41%（负期望）；
 *   MA20 下 + 指数TD>=7 → 59.1%；MA20 下 + 当日跌 1~2% → +2.79%/盈亏比 1.78；
 *   MA20 下 + 当日跌 >2% → 盈亏比仅 0.75（禁）。
 *   详见 docs/经验笔记.md 第七节。
 *
 * 输出（JSONObject，供 generate_orders 的 directField 直达机制消费）：
 *   { as_of, gate:{...}, rows:[...], n, note, scored:[{code,score,name,secid}],
 *     signal_today:[{code,secid,name,reason,score}] }
 *   ⚠ signal_today 的元素必须带 `secid` —— Kotlin 端 GenerateOrdersNode 用
 *   `instBuyCodes.addAll(... map { it.optString("secid","") })` 判定「跳过三重拦截」，
 *   缺 secid 会导致抄底票被趋势拦截全部杀掉。
 */
class NineTurnScanNode(
    private val minTd: Int = 9,
    private val topN: Int = 6,
    private val indexCode: String = "sh000001",
    private val requireBelowMa20: Boolean = true,
    private val maxDayDrop: Double = -3.5,
    private val indexTdBonus: Int = 7
) : PipelineNode<Any?, Any?> {

    override val nodeId = "nine_turn_scan"
    override val nodeName = "九转+大盘闸扫描"
    override val nodeType = NodeType.STRATEGY

    private data class Row(
        val code: String, val name: String, val td: Int, val downStreak: Int,
        val close: Double, val pos60: Double, val chg5: Double, val score: Int
    )

    private fun dbl(v: Any?): Double = when (v) {
        is Double -> v
        is Float -> v.toDouble()
        is Number -> v.toDouble()
        is String -> v.toDoubleOrNull() ?: 0.0
        else -> 0.0
    }

    /** TD 买入结构连续计数（close[i] < close[i-4]）。 */
    private fun tdCount(c: List<Double>): Int {
        var cnt = 0
        for (i in 4 until c.size) cnt = if (c[i] < c[i - 4]) cnt + 1 else 0
        return cnt
    }

    /** 连续下跌根数（close[i] < close[i-1]）。 */
    private fun downStreak(c: List<Double>): Int {
        var cnt = 0
        for (i in 1 until c.size) cnt = if (c[i] < c[i - 1]) cnt + 1 else 0
        return cnt
    }

    /** 指数/ETF/板块代码剔除（与 PC `_nine_turn.scan` 的池过滤同口径）。 */
    private fun isIndexOrFund(code: String): Boolean {
        val b = code.filter { it.isDigit() }
        if (b.length != 6) return true
        val lower = code.lowercase()
        if (lower.startsWith("sh") && b.startsWith("000")) return true      // sh000001 等指数
        if (b.startsWith("399") || b.startsWith("880")) return true         // 深证指数/板块
        if (b.startsWith("5") || b.startsWith("15") || b.startsWith("16")) return true  // 场内 ETF/LOF
        return false
    }

    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val ctx = context.androidContext
        val db = StockDatabase.getInstance(ctx)
        val asOf = context.tradeDate

        // ── ① 大盘闸 ──────────────────────────────────────────────────────
        val idxSnaps = withContext(Dispatchers.IO) {
            try {
                db.dailySnapshotDao().getByCode(indexCode, 260)
                    .filter { asOf.isBlank() || it.date <= asOf }   // 无未来函数：截到 tradeDate
                    .sortedBy { it.date }
            } catch (e: Exception) {
                context.log(nodeId, "指数 $indexCode 读取失败: ${e.message}")
                emptyList<DailySnapshotEntity>()
            }
        }
        if (idxSnaps.size < 26) {
            val out = emptyResult(asOf, "指数 $indexCode 数据不足(${idxSnaps.size}根<26)，大盘闸无法判定")
            context.log(nodeId, "⚠ ${out.optString("note")}")
            context.stageOutputs[nodeId] = out
            return out
        }
        val idxClose = idxSnaps.map { dbl(it.close) }
        val ma20 = idxClose.takeLast(20).average()
        val last = idxClose.last()
        val prev = idxClose[idxClose.size - 2]
        val dayChg = if (prev > 0) (last / prev - 1) * 100 else 0.0
        val ret5 = if (idxClose.size >= 6 && idxClose[idxClose.size - 6] > 0)
            (last / idxClose[idxClose.size - 6] - 1) * 100 else 0.0
        val iTd = tdCount(idxClose)
        val iDown = downStreak(idxClose)
        val aboveMa = last >= ma20
        val gateOk = (dayChg > maxDayDrop) && (!requireBelowMa20 || !aboveMa)

        val gate = JSONObject()
            .put("ok", gateOk)
            .put("above_ma20", aboveMa)
            .put("day_chg", round2(dayChg))
            .put("ret5", round2(ret5))
            .put("index_td", iTd)
            .put("down_days", iDown)
            .put("index_close", round2(last))
            .put("ma", round2(ma20))
        val detail = ("指数%s 收%.2f vs MA20 %.2f → %s；当日%+.2f%%；指数TD=%d；连跌%d日")
            .format(indexCode, last, ma20, if (aboveMa) "MA20上方(禁做)" else "MA20下方(可做)",
                dayChg, iTd, iDown) +
            (if (dayChg <= maxDayDrop) "；⚠ 当日跌>%.1f%% 自由落体档(禁/仅半仓)".format(-maxDayDrop) else "")
        gate.put("detail", detail)
        context.log(nodeId, "🌐 大盘闸: ok=$gateOk · $detail")

        if (requireBelowMa20 && !gateOk) {
            val out = emptyResult(asOf, "大盘闸未通过 → 不出信号（$detail）")
            out.put("gate", gate)
            context.log(nodeId, "⊘ ${out.optString("note")}")
            context.stageOutputs[nodeId] = out
            return out
        }

        // ── ② 候选池：优先上游 rows，否则全池 ─────────────────────────────
        val upstreamCodes = collectUpstreamCodes(input)
        val pool: List<String> = if (upstreamCodes.isNotEmpty()) upstreamCodes else withContext(Dispatchers.IO) {
            try {
                db.stockBasicDao().getAll().map { it.code }.filter { !isIndexOrFund(it) }
            } catch (e: Exception) {
                context.log(nodeId, "载入代码失败: ${e.message}")
                emptyList()
            }
        }
        context.log(nodeId, "🔍 扫描池 ${pool.size} 只（minTd=$minTd, topN=$topN）")

        // ── ③ 逐票算 TD / 连跌 ────────────────────────────────────────────
        val rows = ArrayList<Row>()
        var scanned = 0
        for (code in pool) {
            scanned++
            if (scanned % 200 == 0) context.log(nodeId, "  …已扫 $scanned/${pool.size}")
            val snaps = withContext(Dispatchers.IO) {
                try {
                    db.dailySnapshotDao().getByCode(code, 200)
                        .filter { asOf.isBlank() || it.date <= asOf }   // 无未来函数：截到 tradeDate
                        .sortedBy { it.date }
                } catch (e: Exception) {
                    emptyList<DailySnapshotEntity>()
                }
            }
            if (snaps.size < 120) continue
            val c = snaps.map { dbl(it.close) }
            if (c.last() <= 0) continue
            val td = tdCount(c)
            val dn = downStreak(c)
            if (td < minTd && dn < 8) continue
            val hi60 = if (c.size >= 60) c.takeLast(60).max() else c.max()
            val pos60 = if (hi60 > 0) (c.last() / hi60 - 1) * 100 else 0.0
            val chg5 = if (c.size >= 6 && c[c.size - 6] > 0) (c.last() / c[c.size - 6] - 1) * 100 else 0.0
            val name = withContext(Dispatchers.IO) {
                try {
                    db.stockBasicDao().getByCode(code)?.name ?: code
                } catch (e: Exception) {
                    code
                }
            }
            val score = min(95, 55 + (td - 9) * 4 + (if (iTd >= indexTdBonus) 8 else 0))
            rows.add(Row(code, name, td, dn, c.last(), pos60, chg5, score))
        }

        // 与 PC 一致：先按 TD 降序，再按距 60 日高升序（越深跌越前）
        rows.sortWith(compareByDescending<Row> { it.td }.thenBy { it.pos60 })
        val picked = if (rows.size > topN) rows.subList(0, topN) else rows

        // ── ④ 组输出（generate_orders 的 directField 消费） ────────────────
        val out = JSONObject()
        out.put("as_of", asOf)
        out.put("gate", gate)
        val rowsArr = JSONArray()
        val scoredArr = JSONArray()
        val sigArr = JSONArray()
        for (r in picked) {
            val o = JSONObject()
                .put("code", r.code).put("secid", r.code).put("name", r.name)
                .put("td", r.td).put("down_streak", r.downStreak)
                .put("close", round2(r.close)).put("pos60", round2(r.pos60))
                .put("chg5", round2(r.chg5)).put("score", r.score)
                .put("reason", "九转TD${r.td}").put("above_ma20", false)
            rowsArr.put(o)
            // scored 供候选池；signal_today 供直达（Kotlin 端两者都要求 JSONObject 元素）
            scoredArr.put(JSONObject().put("code", r.code).put("secid", r.code)
                .put("name", r.name).put("score", r.score).put("reason", "九转TD${r.td}"))
            sigArr.put(JSONObject().put("code", r.code).put("secid", r.code)
                .put("name", r.name).put("score", r.score).put("reason", "九转TD${r.td}"))
        }
        out.put("rows", rowsArr)
        out.put("n", picked.size)
        out.put("scored", scoredArr)
        out.put("signal_today", sigArr)
        out.put("note", "九转(TD>=$minTd)扫描：命中 ${picked.size} 只；$detail")

        context.log(nodeId, "✅ ${out.optString("note")}")
        for (r in picked.take(8)) {
            context.log(nodeId, "  · ${r.name}(${r.code}) TD=${r.td} 连跌${r.downStreak} 收${round2(r.close)} 距60高${round2(r.pos60)}%")
        }
        context.stageOutputs[nodeId] = out
        return out
    }

    private fun emptyResult(asOf: String, note: String): JSONObject = JSONObject()
        .put("as_of", asOf).put("n", 0)
        .put("rows", JSONArray()).put("scored", JSONArray()).put("signal_today", JSONArray())
        .put("note", note)

    /** 上游若给了 rows（如 stock_pool 节点），只在其内部扫；否则全池。 */
    private fun collectUpstreamCodes(input: Any?): List<String> {
        val obj = input as? JSONObject ?: return emptyList()
        val arr = obj.optJSONArray("rows") ?: obj.optJSONArray("candidates") ?: return emptyList()
        val out = ArrayList<String>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val c = o.optString("code").ifBlank { o.optString("secid") }
            if (c.isNotBlank() && !isIndexOrFund(c)) out.add(c)
        }
        return out
    }

    private fun round2(v: Double): Double = Math.round(v * 100.0) / 100.0
}
