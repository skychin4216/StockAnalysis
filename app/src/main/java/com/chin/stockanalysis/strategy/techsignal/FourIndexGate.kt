package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 四大指数闸（2026-12-13，用户口径「选股一定要考虑上证/科创50/创业板/深证成指」）。
 *
 * PC 单一事实源：`smalltools/wbo/wbo_short.py::four_index_state / four_index_gate`，
 * 本文件为 APK 同式镜像（判据/阈值/文案一致，改一端必须同改另一端）。
 *
 * 判据：指数 close > MA20 且 MA20(今) > MA20(5日前) 记「UP」。
 * 回测（PC 48 锚点 2015-01~2026-12 step3，183 笔短线）：
 *   UP 0 → 54.7%/+1.56% | 1 → 55.2%/+1.36% | 2 → 41.4%/-0.34%
 *   3 → 43.8%/-1.05% | 4 → 32.4%/-0.66%
 *   剔除 UP>=2 → 104 笔 54.8%/+1.50%（被剔除 79 笔 38.0%/-0.62%）
 * 即短线是低吸型：四大指数集体走强=位置高，追高失败率高。
 */
object FourIndexGate {

    private const val PREF = "quant_strategy"
    private const val K_MODE = "short_idx_gate"      // on | report | off
    private const val K_UP = "short_idx_gate_up"     // 阈值，默认 2

    private val IDX = listOf(
        "sh000001" to "上证",
        "sh000688" to "科创50",
        "sz399006" to "创业板",
        "sz399001" to "深证成指"
    )

    data class State(val up: Int, val detail: Map<String, String>) {
        val ok: Boolean get() = detail.isNotEmpty()
    }

    // 2026-12-26 用户确认：默认 on（与 PC wbo_short._idx_mode 同源），使三类买点豁免真正改变短线选票
    fun mode(c: Context): String =
        (c.getSharedPreferences(PREF, Context.MODE_PRIVATE).getString(K_MODE, "on") ?: "on").lowercase()

    fun setMode(c: Context, m: String) {
        c.getSharedPreferences(PREF, Context.MODE_PRIVATE).edit().putString(K_MODE, m.lowercase()).apply()
    }

    fun threshold(c: Context): Int =
        c.getSharedPreferences(PREF, Context.MODE_PRIVATE).getInt(K_UP, 2).coerceIn(1, 4)

    fun setThreshold(c: Context, n: Int) {
        c.getSharedPreferences(PREF, Context.MODE_PRIVATE).edit().putInt(K_UP, n.coerceIn(1, 4)).apply()
    }

    /** 读四大指数状态；指数数据不足 2 个时 detail 为空 → 调用方 fail-open。 */
    suspend fun state(ctx: Context, asof: String? = null): State = withContext(Dispatchers.IO) {
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        var up = 0
        val detail = LinkedHashMap<String, String>()
        for ((code, label) in IDX) {
            val bars = try {
                dao.getByCode(code, 60).sortedBy { it.date }
            } catch (_: Exception) {
                emptyList()
            }
            val use = if (asof.isNullOrBlank()) bars else bars.filter { it.date <= asof }
            if (use.size < 25) continue
            val cl = use.map { it.close.toDouble() }
            val i = cl.size - 1
            val ma20 = cl.subList(i - 19, i + 1).average()
            val ma20Prev = cl.subList(i - 24, i - 4).average()
            val st = when {
                cl[i] > ma20 && ma20 > ma20Prev -> "UP"
                cl[i] < ma20 && ma20 <= ma20Prev -> "DOWN"
                else -> "MID"
            }
            if (st == "UP") up++
            detail[label] = st
        }
        State(up, detail)
    }

    /** 2026-12-26 抄底/回补前置闸：四大指数至少 minUp 个共振向上（UP 判据同 state）。 */
    suspend fun revUp(ctx: Context, minUp: Int = 3, asof: String? = null): Boolean {
        val st = state(ctx, asof)
        return st.detail.size >= 2 && st.up >= minUp
    }

    /**
     * D 型直达单的大盘闸（2026-12-15 回测 market_gate_bt，与 PC wbo_short._d_market_ok 同式）。
     * · 四大指数全 UP（≈PC state3「强势」）→ 禁 D（回测 D 在强势区 PF0.89）
     * · 上证高开 >0.5% → 禁 D（祖训「高开要跑」，高仓位直达单更谨慎）
     * · 个股高开 >5% → 禁 D（全样本胜36.5%/PF1.35）
     * 数据不足 fail-open（与 apply 一致）。
     */
    suspend fun dOk(ctx: Context, bars: List<DailySnapshotEntity>,
                    i: Int, asof: String? = null): Boolean {
        try {
            val st = state(ctx, asof)
            if (st.up >= IDX.size) return false                 // 四指数全 UP = 强势
            val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
            val sh = dao.getByCode("sh000001", 60).sortedBy { it.date }
            if (sh.size >= 2) {
                val last = sh.last()
                val prev = sh[sh.size - 2]
                if (last.open > 0 && prev.close > 0 &&
                    (last.open / prev.close - 1.0) * 100 > 0.5) return false
            }
            if (i >= 1 && bars[i].open > 0 && bars[i - 1].close > 0 &&
                (bars[i].open / bars[i - 1].close - 1.0) * 100 > 5.0) return false
        } catch (_: Exception) { return true }
        return true
    }

    /** 按四大指数状态裁剪短线候选：on=整轮不新开（默认）/ report=只标注 / off=不干预。 */
    suspend fun apply(ctx: Context, picks: List<WboShort.Pick>, asof: String? = null): List<WboShort.Pick> {
        val m = mode(ctx)
        if (m == "off" || picks.isEmpty()) return picks
        val s = state(ctx, asof)
        if (!s.ok) return picks
        val thr = threshold(ctx)
        val hot = s.up >= thr
        if (!hot) return picks
        val tag = "四大指数UP ${s.up}/${IDX.size}（" +
            s.detail.entries.joinToString(" ") { "${it.key}${it.value}" } + "）"
        return if (m == "on") {
            emptyList()
        } else {
            picks.map { it.copy(reason = "${it.reason} ｜⚠$tag") }
        }
    }
}
