package com.chin.stockanalysis.strategy.trade.trading

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.io.File
import java.time.LocalDate

/**
 * ## 事件拦截闸（2026-10-31，用户需求：定增直接拦截，后续可扩展）
 *
 * 与 PC 端 `smalltools/_placement_gate.py` **同结构、同口径**：
 * 读 `filesDir/placement_plan.json`
 * ```json
 * {"updated":"2026-10-31","default_days":180,
 *  "rules":[{"code":"sh600141","type":"定增","date":"2026-09-20","days":180,
 *            "note":"定增预案 30 亿","block":true}]}
 * ```
 * 类型不写死：定增 / 减持 / 问询函 / 立案调查 / 退市风险 … 都只是 `type` 取值。
 * `block=false` 可降级为只提示；超过 `days` 窗口自动失效（不会永久拉黑）。
 *
 * 接入点：`GenerateOrdersNode` 在 ST 剔除之后、三重拦截之前调用 [hit]，命中即剔除。
 * 文件缺失/解析失败一律**放行**（宁可漏拦，不能把所有票都拦掉）。
 */
object PlacementGate {

    private const val TAG = "PlacementGate"
    private const val FILE = "placement_plan.json"

    @Volatile
    private var appCtx: Context? = null

    @Volatile
    private var cache: List<JSONObject> = emptyList()

    @Volatile
    private var cacheMtime: Long = -1

    @Volatile
    private var defaultDays: Int = 180

    fun init(ctx: Context) {
        appCtx = ctx.applicationContext
    }

    private fun bare(code: String): String {
        val c = code.trim().lowercase()
        for (p in listOf("sh", "sz", "bj")) if (c.startsWith(p)) return c.substring(2)
        return if (c.length >= 6) c.takeLast(6) else c
    }

    private fun rules(): List<JSONObject> {
        val ctx = appCtx ?: return emptyList()
        val f = File(ctx.filesDir, FILE)
        if (!f.exists()) return emptyList()
        val mt = f.lastModified()
        if (mt == cacheMtime) return cache
        return try {
            val o = JSONObject(f.readText())
            val arr = o.optJSONArray("rules") ?: return emptyList()
            val list = ArrayList<JSONObject>(arr.length())
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { list.add(it) }
            defaultDays = o.optInt("default_days", 180)
            cache = list
            cacheMtime = mt
            list
        } catch (e: Exception) {
            Log.w(TAG, "placement_plan.json 解析失败，按放行处理: ${e.message}")
            emptyList()
        }
    }

    /** 命中返回描述文本（用于 note/日志），否则 null。 */
    fun hit(code: String, types: Set<String>? = null): String? {
        val c = bare(code)
        if (c.isEmpty()) return null
        val today = LocalDate.now()
        for (r in rules()) {
            if (bare(r.optString("code")) != c) continue
            if (!r.optBoolean("block", true)) continue
            val type = r.optString("type")
            if (types != null && type !in types) continue
            val d0 = runCatching { LocalDate.parse(r.optString("date").take(10)) }.getOrNull()
                ?: continue
            val age = java.time.temporal.ChronoUnit.DAYS.between(d0, today).toInt()
            val days = if (r.has("days")) r.optInt("days", defaultDays) else defaultDays
            if (age >= 0 && age > days) continue
            val note = r.optString("note")
            return "$type（${r.optString("date").take(10)}，第 ${age.coerceAtLeast(0)} 天）" +
                if (note.isBlank()) "" else "：$note"
        }
        return null
    }
}
