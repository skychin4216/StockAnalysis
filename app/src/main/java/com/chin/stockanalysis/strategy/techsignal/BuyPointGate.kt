package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import kotlin.math.abs

/**
 * 三类买点（2026-12-26 改版，替代「冰点 + 四指数≥3 UP」旧抄底闸）。
 *
 * PC 单一事实源：`smalltools/market/buy_point_signal.py`（双端同阈值/同文案/同口径）。
 * 规则：
 *  1) 恐慌性买点：跌停家数(A)进入近60交易日TOP3且>=前20日均值×2；
 *                 全池等权平均跌幅(B)进入近60交易日TOP3且跌幅>=前20日负均值×2；A&B同时。
 *  2) 左侧共振买点：全部可用指数最近3日 low 逐日抬高(low[t-2]<=low[t-1]<=low[t])，
 *                 且当日收阳(close>open)且 low>=前日 low。
 *  3) 右侧确认买点：近5交易日内(含当日)有左侧买点，且今日上证涨幅>=1.0%收阳
 *                 且放量（上证量比>=1.0 且 可用指数多数(4中>=3/3中>=2/2全部)量比>=1.2）。
 *  4) 右侧入场确认(2026-12-27)：中阳后次日 A 缩量小阴冲高回落 / B 放量低开探底回升暴力洗盘，
 *                 任一指数满足且中阳前5日内有左侧买点 → 入场日标记「右侧入场确认」。
 *
 * 数据：Room daily_snapshot（四大指数 getByCode 140 根 + getRecentDays 取近90日全市场快照）。
 * 口径：2008-2026 回测详见 data/stats_archive/three_buy_points_2008.json / 手册 §256。
 */
object BuyPointGate {

    private val INDEX_CODES = listOf(
        "sh000001" to "上证",
        "sz399001" to "深证成指",
        "sz399006" to "创业板",
        "sh000688" to "科创50"
    )
    private const val INDEX_MIN_BARS = 25
    private const val PANIC_WIN = 60
    private const val PANIC_BASE = 20
    private const val PANIC_TOP_K = 3
    private const val PANIC_MULT = 2.0
    private const val PANIC_MIN_DROP = 1.0
    private const val RIGHT_WINDOW = 5
    private const val MID_YANG_PCT = 1.0
    private const val VOL_RATIO_MIN = 1.2
    private const val VOL_BASE_DAYS = 5
    private const val RECENT_DAYS = 95
    private const val RC_A_ENTITY_MAX = 0.8
    private const val RC_A_VOL_MAX = 0.85
    private const val RC_B_OPEN_MAX = 1.003
    private const val RC_B_HIGH_MAX = 1.015
    private const val RC_B_LOW_MAX = 0.990
    private const val RC_B_REBOUND_MIN = 1.003
    private const val RC_B_VOL_MIN = 1.0

    data class Bar(
        val date: String, val open: Double, val high: Double, val low: Double,
        val close: Double, val volume: Double, val chg: Double, val vr5: Double?,
        val lowAsc3: Boolean, val stopFall: Boolean, val midYang: Boolean, val nth: Int
    )

    data class MarketRec(var n: Int = 0, var sum: Double = 0.0, var ld: Int = 0) {
        val avg: Double get() = if (n > 0) sum / n else 0.0
    }

    data class State(
        val ok: Boolean,
        val date: String,
        val anyOk: Boolean,
        val panicOk: Boolean,
        val leftOk: Boolean,
        val rightOk: Boolean,
        val rightConfirmOk: Boolean,
        val types: List<String>,
        val label: String,
        val note: String,
        val panic: JSONObject,
        val left: JSONObject,
        val right: JSONObject,
        val rightConfirm: JSONObject
    ) {
        fun gateJson(): JSONObject = JSONObject()
            .put("ok", anyOk)
            .put("date", date)
            .put("streak", 0)
            .put("fired", JSONArray(types))
            .put("note", note)
            .put("label", label)
            .put("types", JSONArray(types))
            .put("points", JSONObject().put("panic", panic).put("left", left)
                .put("right", right).put("right_confirm", rightConfirm))
    }

    private fun emptyState(date: String, note: String): State = State(
        ok = false, date = date, anyOk = false, panicOk = false, leftOk = false, rightOk = false,
        rightConfirmOk = false, types = emptyList(), label = "无数据", note = note,
        panic = JSONObject(), left = JSONObject(), right = JSONObject(), rightConfirm = JSONObject()
    )

    private fun isStock(code: String): Boolean =
        code.startsWith("sh60") || code.startsWith("sh688") ||
            code.startsWith("sz00") || code.startsWith("sz30")

    private fun limitDownThreshold(name: String, code: String): Double = when {
        name.uppercase().contains("ST") -> 4.9
        code.startsWith("sz30") || code.startsWith("sh688") -> 19.6
        else -> 9.8
    }

    private fun buildIndexBars(rows: List<DailySnapshotEntity>): Map<String, Bar> {
        val sorted = rows.sortedBy { it.date }
        val out = LinkedHashMap<String, Bar>()
        for (i in sorted.indices) {
            val s = sorted[i]
            if (s.close <= 0.0 || s.low <= 0.0 || s.low > s.high) continue
            val prevClose = if (i > 0) sorted[i - 1].close else 0.0
            val prevLow = if (i > 0) sorted[i - 1].low else 0.0
            val chg = if (prevClose > 0.0) (s.close / prevClose - 1.0) * 100.0 else 0.0
            var vr5: Double? = null
            if (i >= VOL_BASE_DAYS) {
                var sumVol = 0.0
                for (k in i - VOL_BASE_DAYS until i) sumVol += sorted[k].volume.toDouble()
                val base = sumVol / VOL_BASE_DAYS
                if (base > 0.0) vr5 = s.volume.toDouble() / base
            }
            var lowAsc3 = false
            if (i >= 2) {
                val l0 = sorted[i - 2].low
                val l1 = sorted[i - 1].low
                val l2 = s.low
                lowAsc3 = l0 <= l1 && l1 <= l2
            }
            val stopFall = s.close > s.open && prevLow > 0.0 && s.low >= prevLow
            out[s.date] = Bar(
                date = s.date, open = s.open, high = s.high, low = s.low, close = s.close,
                volume = s.volume.toDouble(), chg = chg, vr5 = vr5,
                lowAsc3 = lowAsc3, stopFall = stopFall,
                midYang = chg >= MID_YANG_PCT && s.close > s.open, nth = i + 1
            )
        }
        return out
    }

    private fun buildMarketStats(rows: List<DailySnapshotEntity>): Map<String, MarketRec> {
        val byCode = HashMap<String, MutableList<DailySnapshotEntity>>()
        for (row in rows) {
            if (!isStock(row.code)) continue
            byCode.getOrPut(row.code) { ArrayList() }.add(row)
        }
        val out = HashMap<String, MarketRec>()
        for ((code, list) in byCode) {
            list.sortBy { it.date }
            var prevClose = 0.0
            for (s in list) {
                val cur = s.close
                if (cur <= 0.0) { prevClose = 0.0; continue }
                if (prevClose > 0.0) {
                    val chg = (cur / prevClose - 1.0) * 100.0
                    if (abs(chg) <= 25.0) {
                        val rec = out.getOrPut(s.date) { MarketRec() }
                        rec.n += 1
                        rec.sum += chg
                        if (chg <= -limitDownThreshold(s.name, code)) rec.ld += 1
                    }
                }
                prevClose = cur
            }
        }
        return out
    }

    private fun leftAt(day: String, indexMaps: Map<String, Map<String, Bar>>):
        Triple<Boolean, Int, JSONObject> {
        val detail = JSONObject()
        var avail = 0
        var allOk = true
        for ((code, label) in INDEX_CODES) {
            val bar = indexMaps[code]?.get(day) ?: continue
            if (bar.nth < INDEX_MIN_BARS) continue
            avail += 1
            val one = bar.lowAsc3 && bar.stopFall
            detail.put(label, JSONObject()
                .put("no_new_low3", bar.lowAsc3)
                .put("stop_fall", bar.stopFall)
                .put("ok", one))
            if (!one) allOk = false
        }
        return Triple(avail >= 2 && allOk, avail, detail)
    }

    private fun rightAt(
        day: String, calendar: List<String>, indexMaps: Map<String, Map<String, Bar>>,
        leftFlags: Map<String, Boolean>
    ): JSONObject {
        val pos = calendar.indexOf(day)
        if (pos < 0) return JSONObject().put("ok", false).put("reason", "非交易日")
        val recent = calendar.subList(maxOf(0, pos - RIGHT_WINDOW + 1), pos + 1)
        val leftDays = recent.filter { leftFlags[it] == true }
        val sh = indexMaps["sh000001"]?.get(day)
        val mid = sh?.midYang == true
        val vr = sh?.vr5
        val avail = INDEX_CODES.mapNotNull { (code, _) ->
            val b = indexMaps[code]?.get(day)
            if (b != null && b.nth >= INDEX_MIN_BARS) b else null
        }
        val need = maxOf(2, avail.size - 1)
        val volCnt = avail.count { it.vr5 != null && it.vr5 >= VOL_RATIO_MIN }
        val volOk = vr != null && vr >= 1.0 && volCnt >= need
        val ok = leftDays.isNotEmpty() && mid && volOk
        return JSONObject()
            .put("ok", ok)
            .put("left_within", leftDays.isNotEmpty())
            .put("left_days", JSONArray(leftDays))
            .put("mid_yang", mid)
            .put("chg", round2(sh?.chg ?: 0.0))
            .put("vol_ratio", if (vr != null) round2(vr) else JSONObject.NULL)
            .put("vol_count", volCnt)
            .put("vol_need", need)
            .put("vol_ok", volOk)
    }

    /** 中阳后次日入场确认：A 缩量小阴冲高回落 / B 放量低开探底回升（暴力洗盘）。 */
    private fun rightConfirmAt(
        day: String, calendar: List<String>, indexMaps: Map<String, Map<String, Bar>>,
        leftFlags: Map<String, Boolean>
    ): JSONObject {
        val pos = calendar.indexOf(day)
        if (pos < 1) return JSONObject().put("ok", false)
        val d0 = calendar[pos - 1]
        val leftDays = calendar.subList(maxOf(0, pos - RIGHT_WINDOW), pos)
            .filter { leftFlags[it] == true }
        val kinds = ArrayList<String>()
        val detail = JSONObject()
        for ((code, label) in INDEX_CODES) {
            val mp = indexMaps[code] ?: continue
            val y = mp[d0] ?: continue
            val c = mp[day] ?: continue
            if (!y.midYang || y.close <= 0.0 || y.volume <= 0.0 || c.volume <= 0.0) continue
            val entity = if (c.close < c.open) (c.open - c.close) / y.close * 100.0 else 0.0
            val aOk = c.close < c.open && entity <= RC_A_ENTITY_MAX &&
                c.volume <= y.volume * RC_A_VOL_MAX && c.high > y.close
            val bOk = c.close < c.open && c.open <= y.close * RC_B_OPEN_MAX &&
                c.high <= y.close * RC_B_HIGH_MAX && c.low < c.open * RC_B_LOW_MAX &&
                c.close > c.low * RC_B_REBOUND_MIN && c.volume >= y.volume * RC_B_VOL_MIN
            if (!aOk && !bOk) continue
            val kind = if (aOk) "A缩量冲高回落" else "B放量探底回升"
            kinds.add(kind)
            detail.put(label, JSONObject()
                .put("kind", kind)
                .put("entity_pct", round2(entity))
                .put("vol_ratio_yang", round2(c.volume / y.volume)))
        }
        return JSONObject()
            .put("ok", kinds.isNotEmpty() && leftDays.isNotEmpty())
            .put("kinds", JSONArray(kinds.distinct()))
            .put("left_days", JSONArray(leftDays))
            .put("yang_day", d0)
            .put("detail", detail)
    }

    private fun panicAt(day: String, calendar: List<String>, market: Map<String, MarketRec>): JSONObject {
        val pos = calendar.indexOf(day)
        val rec = market[day]
        if (pos < 0 || rec == null || pos < PANIC_BASE) {
            return JSONObject().put("ok", false).put("a", false).put("b", false)
        }
        val winDays = calendar.subList(maxOf(0, pos - PANIC_WIN + 1), pos + 1)
        val winLd = ArrayList<Int>()
        val winAvg = ArrayList<Double>()
        for (d in winDays) {
            val r = market[d] ?: continue
            winLd.add(r.ld)
            winAvg.add(r.avg)
        }
        if (winLd.size < 10) return JSONObject().put("ok", false).put("a", false).put("b", false)
        val topk = minOf(PANIC_TOP_K, winLd.size)
        val ldThr = winLd.sortedDescending()[topk - 1]
        val avgThr = winAvg.sorted()[topk - 1]
        val baseDays = calendar.subList(maxOf(0, pos - PANIC_BASE), pos)
        var baseLdSum = 0.0
        var baseLdN = 0
        var negSum = 0.0
        var negN = 0
        for (d in baseDays) {
            val r = market[d] ?: continue
            baseLdSum += r.ld
            baseLdN += 1
            if (r.avg < 0.0) { negSum += -r.avg; negN += 1 }
        }
        val baseLd = if (baseLdN > 0) baseLdSum / baseLdN else 0.0
        val baseDrop = if (negN > 0) negSum / negN else 0.0
        val a = rec.ld > 0 && rec.ld >= ldThr && rec.ld >= PANIC_MULT * baseLd
        val b = rec.avg <= -PANIC_MIN_DROP && rec.avg <= avgThr &&
            (baseDrop <= 0.0 || -rec.avg >= PANIC_MULT * baseDrop)
        return JSONObject()
            .put("ok", a && b).put("a", a).put("b", b)
            .put("ld", rec.ld).put("ld_thr", ldThr).put("ld_base", round1(baseLd))
            .put("avg", round2(rec.avg)).put("avg_thr", round2(avgThr)).put("avg_base", round2(baseDrop))
            .put("n_stock", rec.n)
    }

    private fun round1(v: Double): Double = Math.round(v * 10.0) / 10.0
    private fun round2(v: Double): Double = Math.round(v * 100.0) / 100.0

    suspend fun evaluate(ctx: Context, asof: String? = null): State = withContext(Dispatchers.IO) {
        val day = (asof?.take(10) ?: "").ifBlank { LocalDate.now().toString() }
        try {
            val db = StockDatabase.getInstance(ctx.applicationContext)
            val dao = db.dailySnapshotDao()
            val indexMaps = HashMap<String, Map<String, Bar>>()
            for ((code, _) in INDEX_CODES) {
                val rows = dao.getByCode(code, 140).filter { it.date <= day }
                indexMaps[code] = buildIndexBars(rows)
            }
            val calendar = indexMaps["sh000001"]?.keys?.sorted() ?: emptyList()
            if (calendar.isEmpty()) return@withContext emptyState(day, "指数日线数据不足")
            val useDay = when {
                calendar.contains(day) -> day
                else -> calendar.lastOrNull { it <= day } ?: calendar.last()
            }
            val market = buildMarketStats(dao.getRecentDays(RECENT_DAYS).filter { it.date <= day })
            val leftFlags = HashMap<String, Boolean>()
            val leftDetails = HashMap<String, JSONObject>()
            val leftAvail = HashMap<String, Int>()
            for (d in calendar) {
                val (ok, avail, detail) = leftAt(d, indexMaps)
                leftFlags[d] = ok
                leftDetails[d] = detail
                leftAvail[d] = avail
            }
            val panic = panicAt(useDay, calendar, market)
            val leftOk = leftFlags[useDay] == true
            val leftJson = JSONObject()
                .put("ok", leftOk)
                .put("avail", leftAvail[useDay] ?: 0)
                .put("detail", leftDetails[useDay] ?: JSONObject())
            val right = rightAt(useDay, calendar, indexMaps, leftFlags)
            val rightOk = right.optBoolean("ok", false)
            val rightConfirm = rightConfirmAt(useDay, calendar, indexMaps, leftFlags)
            val rightConfirmOk = rightConfirm.optBoolean("ok", false)
            val types = ArrayList<String>()
            if (panic.optBoolean("ok", false)) types.add("恐慌性买点")
            if (leftOk) types.add("左侧共振买点")
            if (rightOk) types.add("右侧确认买点")
            if (rightConfirmOk) types.add("右侧入场确认")
            val primary = when {
                rightOk -> "右侧确认买点"
                leftOk -> "左侧共振买点"
                panic.optBoolean("ok", false) -> "恐慌性买点"
                else -> ""
            }
            val label = if (types.isEmpty()) "无买点" else types.joinToString("+")
            val notes = ArrayList<String>()
            if (rightConfirmOk) {
                val det = rightConfirm.optJSONObject("detail")
                val parts = ArrayList<String>()
                if (det != null) for (k in det.keys()) {
                    val v = det.optJSONObject(k) ?: continue
                    parts.add("%s %s(实体%.2f%%/量比%.2f)".format(
                        k, v.optString("kind"), v.optDouble("entity_pct"),
                        v.optDouble("vol_ratio_yang")))
                }
                notes.add("右侧入场: ${rightConfirm.optString("yang_day")}中阳后 ${parts.joinToString(", ")}")
            }
            if (rightOk) {
                notes.add(
                    "右侧确认: 上证中阳${"%.2f".format(right.optDouble("chg", 0.0))}%/" +
                        "量比${"%.2f".format(right.optDouble("vol_ratio", 0.0))}/" +
                        "左信号${right.optJSONArray("left_days")?.let { arr ->
                            (0 until arr.length()).joinToString(",") { arr.optString(it) }
                        } ?: ""}"
                )
            }
            if (leftOk) notes.add("左侧共振: ${leftAvail[useDay] ?: 0}指数3日不新低+收阳止跌")
            if (panic.optBoolean("ok", false)) {
                notes.add(
                    "恐慌: 跌停${panic.optInt("ld")}(前20均${panic.optDouble("ld_base")})/" +
                        "全池均${"%+.2f".format(panic.optDouble("avg"))}%" +
                        "(前20均跌${"%.2f".format(panic.optDouble("avg_base"))})"
                )
            }
            if (types.isEmpty()) {
                notes.add(
                    "无买点(恐慌A${if (panic.optBoolean("a")) "✓" else "✗"}/" +
                        "B${if (panic.optBoolean("b")) "✓" else "✗"}, 左侧${if (leftOk) "✓" else "✗"}, " +
                        "右侧左信号${if (right.optBoolean("left_within", false)) "✓" else "✗"})"
                )
            }
            State(
                ok = true, date = useDay, anyOk = types.isNotEmpty(),
                panicOk = panic.optBoolean("ok", false), leftOk = leftOk, rightOk = rightOk,
                rightConfirmOk = rightConfirmOk,
                types = types, label = label, note = notes.joinToString(" | "),
                panic = panic, left = leftJson, right = right, rightConfirm = rightConfirm
            )
        } catch (e: Exception) {
            emptyState(day, "买点判定失败: ${e.message?.take(80)}")
        }
    }

    suspend fun gateOk(ctx: Context, asof: String? = null): Pair<Boolean, State> {
        val st = evaluate(ctx, asof)
        return Pair(st.anyOk, st)
    }
}
