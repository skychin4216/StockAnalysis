package com.chin.stockanalysis.util

import android.content.Context
import org.json.JSONObject

/**
 * 长线价值表（PC `_long_value_table.py` / push_latest.long_value_table）本地读取。
 *
 * 字段：n=名称 s=行业 d=TTM每股派息 dy=TTM股息率% r=分红融资比
 * 这里只暴露 r（历史累计现金分红 / IPO+定增+配股+可转债融资），
 * >1 表示历史上分红覆盖融资，才可能是真正值得按高息投资的票；<=1 只按趋势/题材口径。
 *
 * 单一事实源：PC 算好落 filesDir/long_value_table.json，APK 只读，不独立联网。
 */
object LongValueTable {

    data class Entry(
        val name: String,
        val sector: String,
        val ttmDivPerShare: Double,
        val ttmYieldPct: Double,
        val ratio: Double,
        val cyclical: Boolean,
        val st: Boolean
    )

    @Volatile
    private var cache: Map<String, Entry> = emptyMap()

    @Volatile
    private var cacheAt: Long = 0L

    fun load(ctx: Context): Map<String, Entry> {
        val now = System.currentTimeMillis()
        if (cache.isNotEmpty() && now - cacheAt < 60_000L) return cache
        val file = java.io.File(ctx.filesDir, "long_value_table.json")
        if (!file.exists()) return cache
        return try {
            val root = JSONObject(file.readText())
            val items = root.optJSONObject("items") ?: return cache
            val map = HashMap<String, Entry>()
            val keys = items.keys()
            while (keys.hasNext()) {
                val code = keys.next()
                val o = items.optJSONObject(code) ?: continue
                map[code.takeLast(6)] = Entry(
                    name = o.optString("n", ""),
                    sector = o.optString("s", ""),
                    ttmDivPerShare = o.optDouble("d", 0.0),
                    ttmYieldPct = o.optDouble("dy", 0.0) * 100.0,
                    ratio = o.optDouble("r", 0.0),
                    cyclical = o.optInt("c", 0) == 1,
                    st = o.optInt("t", 0) == 1
                )
            }
            cache = map
            cacheAt = now
            map
        } catch (_: Exception) {
            cache
        }
    }

    fun entryOf(ctx: Context, code: String): Entry? = load(ctx)[code.takeLast(6)]

    /**
     * 分红融资比；null = 无可用数据。
     *
     * 2026-12-02：PC 表里 `r=0` 不是"分红/融资=0"，而是**融资明细缺失**（如五粮液/中国铝业
     * 从未在本地融资明细库命中）。若把它当 0 展示会被误读成"融资未覆盖"，
     * 所以 r<=0 一律按"无数据"处理，UI 显示「—」。
     */
    fun ratioOf(ctx: Context, code: String): Double? =
        entryOf(ctx, code)?.ratio?.takeIf { it > 0.0 }

    fun label(ratio: Double?): String = when {
        ratio == null -> "—"
        ratio > 1.0 -> "%.2f（>1，分红覆盖融资）".format(ratio)
        else -> "%.2f（≤1，融资未覆盖）".format(ratio)
    }
}
