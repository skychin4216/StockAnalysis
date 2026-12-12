package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.util.LinkedHashMap
import java.util.regex.Pattern

/**
 * ③ APK 内联渲染：PC 减仓决策推送（含逐标的减仓/做T建议）经
 * [RemoteControlPanel.consumePush] 解析后缓存到本机，供「工作台→持仓」逐标的展示。
 *
 * 推送正文形如：
 * ```
 * 【持仓减仓决策】
 * 🔴 兖矿能源(600188) 浮亏-0.7% | 现价.. | 主力..
 *     留作做T：✅ 是（低吸≈18.86 / 高抛≈19.55，偏上沿→宜高抛(反T先卖后买)）
 *     ...
 * 🔴 锡业股份(000960) ...
 * ```
 * 解析出每只票的「(代码) → 该票建议全文」，按去皮前缀代码缓存，持仓页据此渲染。
 */
object TrimAdviceCache {
    private const val FILE = "trim_advice_cache.json"
    private const val MARK = "持仓减仓决策"
    private val CODE_RE = Pattern.compile("\\((\\d{6})\\)")

    // code(去皮前缀) -> 建议文本
    private val map = LinkedHashMap<String, String>()
    private var ts: Long = 0L

    /** 解析减仓决策推送并缓存（含落盘）。content 通常已是减仓建议全文。 */
    @Synchronized
    fun ingest(content: String, ctx: Context) {
        if (!content.contains(MARK)) return
        val blocks = parseBlocks(content)
        if (blocks.isEmpty()) return
        map.clear()
        map.putAll(blocks)
        ts = System.currentTimeMillis()
        save(ctx)
    }

    /** 从本机缓存加载（持仓页渲染前调用，保证跨推送/重启后仍可读）。 */
    @Synchronized
    fun load(ctx: Context) {
        try {
            val f = File(ctx.filesDir, FILE)
            if (!f.exists()) return
            val obj = JSONObject(f.readText())
            ts = obj.optLong("ts", 0L)
            val jmap = obj.optJSONObject("map") ?: return
            map.clear()
            val it = jmap.keys()
            while (it.hasNext()) {
                val k = it.next()
                map[k] = jmap.optString(k)
            }
        } catch (_: Exception) {
        }
    }

    /** 取某只票的减仓/做T建议（code 可带 sh/sz/bj 前缀）。无则返回 null。 */
    @Synchronized
    fun adviceFor(code: String): String? {
        val bare = code.replace(Regex("^(sh|sz|bj)"), "")
        return map[bare]
    }

    /** 缓存时间戳（毫秒）。 */
    @Synchronized
    fun timestamp(): Long = ts

    private fun parseBlocks(text: String): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        var curCode: String? = null
        val buf = StringBuilder()
        for (raw in text.split("\n")) {
            val m = CODE_RE.matcher(raw)
            val isHeader = m.find() && (raw.contains("🔴") || raw.contains("⚠") || raw.contains(MARK))
            if (isHeader) {
                if (curCode != null) out[curCode!!] = buf.toString().trim()
                curCode = m.group(1)
                buf.setLength(0)
                buf.appendLine(raw)
            } else if (curCode != null) {
                buf.appendLine(raw)
            }
        }
        if (curCode != null) out[curCode!!] = buf.toString().trim()
        return out
    }

    @Synchronized
    private fun save(ctx: Context) {
        try {
            val obj = JSONObject()
            obj.put("ts", ts)
            val jmap = JSONObject()
            for ((k, v) in map) jmap.put(k, v)
            obj.put("map", jmap)
            File(ctx.filesDir, FILE).writeText(obj.toString())
        } catch (_: Exception) {
        }
    }
}
