package com.chin.stockanalysis.strategy.data

import android.content.Context
import android.graphics.Color
import android.widget.TextView
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 监管异动代理标记（2026-12-08 用户方案 A，与 PC `smalltools/screen/abnormal_flag.py` 同口径）。
 *
 * 用户口径：「有一些龙头纯炒作，但经过卡异动之后有可能向上突破」——被卡异动的票要在
 * 「股池」和「股池→埋伏」里标黄（名字黄色 + ❗），提示随时可能被问询/核查。
 *
 * 判据（本地日K，无未来函数）：
 *  ① 近 5 日涨跌停 ≥2 次（主板 ±9.8 / 创业科创 ±19.8 / ST ±4.8）
 *  ② 近 5 日单日换手 >15%
 *  ③ 5 日振幅 (最高-最低)/最低 >40%
 *  ④ 连涨 ≥3 日 且 近 3 日累计 >+20%（龙虎榜代理，本机没有榜单数据源）
 */
object AbnormalFlag {

    /** 黄色（深色背景上可读的琥珀色） */
    val COLOR_AMBER = Color.parseColor("#FFC107")

    private val cache = HashMap<String, List<String>>()

    /** 全局查询（供表格/列表渲染时同步取用；由 load()/loadFor() 预先填充）。 */
    fun cached(code: String): List<String> = cache[code] ?: emptyList()

    fun isAbnormal(code: String): Boolean = cached(code).isNotEmpty()

    private fun limitOf(code: String, name: String): Double {
        val b = code.removePrefix("sh").removePrefix("sz").removePrefix("bj")
        val nm = name.uppercase()
        return when {
            nm.contains("ST") -> 4.8
            b.startsWith("300") || b.startsWith("301") ||
                b.startsWith("688") || b.startsWith("689") -> 19.8
            else -> 9.8
        }
    }

    /** 单只判定（bars 需按日期升序）。返回命中标签，空 = 非异动。 */
    fun tagsOf(code: String, name: String, bars: List<DailySnapshotEntity>): List<String> {
        val rows = bars.filter { it.close > 0 }
        if (rows.size < 6) return emptyList()
        val lim = limitOf(code, name)
        val tags = ArrayList<String>(3)

        fun pct(i: Int): Double {
            if (i <= 0) return 0.0
            val p0 = rows[i - 1].close
            val p1 = rows[i].close
            return if (p0 > 0 && p1 > 0) (p1 / p0 - 1) * 100 else 0.0
        }

        var nLim = 0
        for (i in rows.size - 5 until rows.size) if (Math.abs(pct(i)) >= lim - 0.6) nLim++
        if (nLim >= 2) tags.add("5日${nLim}次涨跌停")

        val maxTo = rows.takeLast(5).maxOfOrNull { it.turnoverRate } ?: 0.0
        if (maxTo > 15.0) tags.add("换手%.0f%%".format(maxTo))

        val hi = rows.takeLast(5).maxOfOrNull { if (it.high > 0) it.high else it.close } ?: 0.0
        val lo = rows.takeLast(5).minOfOrNull { if (it.low > 0) it.low else it.close } ?: 0.0
        if (lo > 0 && (hi - lo) / lo * 100 > 40) {
            tags.add("5日振幅%.0f%%".format((hi - lo) / lo * 100))
        }

        var up = 0
        for (i in rows.size - 1 downTo 1) {
            if (pct(i) > 0) up++ else break
        }
        val cum3 = if (rows.size >= 4 && rows[rows.size - 4].close > 0)
            (rows.last().close / rows[rows.size - 4].close - 1) * 100 else 0.0
        if (up >= 3 && cum3 > 20) tags.add("连涨${up}日+%.0f%%".format(cum3))
        return tags
    }

    /** 批量预取（雷达/股池一次渲染前调用）。返回 code → tags。 */
    suspend fun load(ctx: Context, codes: Collection<String>): Map<String, List<String>> =
        withContext(Dispatchers.IO) {
            val out = HashMap<String, List<String>>()
            val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
            for (c in codes) {
                val tags = cache[c] ?: try {
                    val bars = dao.getByCode(c, 70).sortedBy { it.date }
                    val nm = bars.lastOrNull()?.name ?: ""
                    tagsOf(c, nm, bars).also { cache[c] = it }
                } catch (_: Exception) { emptyList() }
                if (tags.isNotEmpty()) out[c] = tags
            }
            out
        }

    /** 名称着色 + 追加 ❗（命中异动时）。返回是否异动，便于调用方填备注。 */
    fun mark(tv: TextView, code: String, abnormal: Map<String, List<String>>) {
        val tags = abnormal[code] ?: return
        if (tags.isEmpty()) return
        tv.setTextColor(COLOR_AMBER)
        val t = tv.text?.toString().orEmpty()
        if (t.isNotEmpty() && !t.endsWith("❗")) tv.text = "$t❗"
    }

    fun brief(abnormal: Map<String, List<String>>, code: String): String =
        abnormal[code]?.joinToString("·") ?: ""
}
