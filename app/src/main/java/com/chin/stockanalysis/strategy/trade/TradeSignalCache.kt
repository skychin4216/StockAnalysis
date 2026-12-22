package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 执行结果落盘缓存（按 usecaseId 存储最近一次「通过三级门槛」的信号行）。
 * 供点击通知打开的独立结果界面 [TradeResultActivity] 在 App 被杀后也能读取展示。
 */
object TradeSignalCache {
    private const val FILE_NAME = "trade_signal_cache.json"

    private fun file(ctx: Context) = File(ctx.filesDir, FILE_NAME)

    @Synchronized
    fun save(ctx: Context, usecase: String, lines: List<String>) {
        try {
            val obj = runCatching { JSONObject(file(ctx).readText()) }.getOrDefault(JSONObject())
            val arr = JSONArray()
            lines.forEach { arr.put(it) }
            obj.put(usecase, arr)
            file(ctx).writeText(obj.toString())
        } catch (_: Exception) {
            // 落盘失败不阻塞主流程
        }
    }

    fun load(ctx: Context, usecase: String): List<String> {
        return try {
            val obj = JSONObject(file(ctx).readText())
            val arr = obj.optJSONArray(usecase) ?: return emptyList()
            (0 until arr.length()).map { arr.getString(it) }
        } catch (_: Exception) {
            emptyList()
        }
    }
}
