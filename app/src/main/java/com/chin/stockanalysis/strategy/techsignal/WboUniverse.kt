package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.util.StockSearchResolver

/**
 * WBO 选股宇宙（2026-12-21 用户口径：APK 宇宙向 PC 端收敛）。
 *
 * PC 推送包 push_latest.json 顶层 `wbo_pool.codes`（= PC `resonance_pool.pool_codes`
 * + `kline_store_short` 动态补票）由 PushBundleIngest 落盘 filesDir/wbo_pool.json；
 * APK 扫描时与 Room daily_snapshot 全量代码取交集，不再全量扫 Room。
 * 顺序：filesDir/wbo_pool.json → assets/data/wbo_pool.json（内置兜底）→ 全量 Room。
 * WboLoadNode 与 AutoPickScheduler 共用本对象（单一来源，禁止各页手搓）。
 */
object WboUniverse {
    private const val FILE_NAME = "wbo_pool.json"
    private const val ASSET_PATH = "data/wbo_pool.json"

    fun load(ctx: Context, roomCodes: List<String>): List<String> {
        val normRoom = roomCodes.map { StockSearchResolver.fullCodeOf(it) }.filter { it.isNotBlank() }.distinct()
        val pool = readPool(ctx)
        if (pool.isEmpty()) return normRoom
        val roomSet = normRoom.toSet()
        val inter = pool.map { StockSearchResolver.fullCodeOf(it) }
            .filter { it in roomSet }.distinct()
        // 交集为空（推送池与本地日线完全对不上）时回退全量 Room，避免选股空转
        return if (inter.isNotEmpty()) inter else normRoom
    }

    private fun readPool(ctx: Context): List<String> {
        try {
            val f = java.io.File(ctx.filesDir, FILE_NAME)
            if (f.isFile && f.length() > 0) {
                val codes = parse(f.readText())
                if (codes.isNotEmpty()) return codes
            }
        } catch (_: Exception) { }
        try {
            val txt = ctx.assets.open(ASSET_PATH).bufferedReader().use { it.readText() }
            return parse(txt)
        } catch (_: Exception) { }
        return emptyList()
    }

    private fun parse(txt: String): List<String> {
        return try {
            val arr = org.json.JSONObject(txt).optJSONArray("codes") ?: return emptyList()
            (0 until arr.length()).mapNotNull {
                val s = arr.optString(it, "").trim()
                if (s.isNotBlank()) s else null
            }
        } catch (_: Exception) {
            emptyList()
        }
    }
}
