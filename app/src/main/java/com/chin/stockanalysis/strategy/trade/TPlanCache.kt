package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.util.LinkedHashMap
import java.util.regex.Pattern

/**
 * 今日做T计划区间缓存（2026-10-08）：PC 守护跑 `_t_range.py` 后对全部持仓出
 * 「次日做T高低区间」，经推送文本（【今日做T计划】）解析后缓存到本机，
 * 供「工作台→持仓」统一表逐标的展示「做T计划区间」列。
 *
 * 与 [TrimAdviceCache] 区别：覆盖**全部持仓**（含微利票，如兆易创新），
 * 不受「减仓决策仅浮亏持仓」的闸限制。
 *
 * 推送正文形如：
 * ```
 * 【今日做T计划】
 * 兆易创新(603986) 低吸347.71 / 高抛359.66
 * 英维克(002837) 低吸53.11 / 高抛54.75
 * ```
 */
object TPlanCache {
    private const val FILE = "t_plan_cache.json"

    /**
     * 2026-10-31：PC 做T推送改为「持仓做T计划（次日区间）」多行排版（用户指定格式），
     * 标题不再是「今日做T计划」→ 两种标题都认，否则新版推送进不来，做T计划区间列会一直空。
     */
    private val MARKS = listOf("今日做T计划", "持仓做T计划")
    private val CODE_RE = Pattern.compile("\\((\\d{6})\\)")
    private val LOW_RE = Pattern.compile("低吸([\\d.]+)")
    private val HIGH_RE = Pattern.compile("高抛([\\d.]+)")
    /** 新排版：`  区间 40.88~43.07  振幅5.18%` */
    private val RANGE_RE = Pattern.compile("区间\\s*([\\d.]+)\\s*[~～\\-]\\s*([\\d.]+)")

    // code(去皮前缀) -> (pred_low, pred_high)
    private val map = LinkedHashMap<String, Pair<Double, Double>>()
    private var ts: Long = 0L

    /** 解析今日做T计划推送并缓存（含落盘）。content 通常已是计划全文。 */
    @Synchronized
    fun ingest(content: String, ctx: Context) {
        if (MARKS.none { content.contains(it) }) return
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
                val v = jmap.optJSONObject(k) ?: continue
                val low = v.optDouble("low", Double.NaN)
                val high = v.optDouble("high", Double.NaN)
                if (low.isNaN() || high.isNaN()) continue
                map[k] = Pair(low, high)
            }
        } catch (_: Exception) {
        }
    }

    /** 取某只票的今日做T计划区间（code 可带 sh/sz/bj 前缀）。无则返回 null。 */
    @Synchronized
    fun rangeFor(code: String): String? {
        val bare = code.replace(Regex("^(sh|sz|bj)"), "")
        val p = map[bare] ?: return null
        return "低吸%.2f / 高抛%.2f".format(p.first, p.second)
    }

    /** 取某只票的今日做T计划 (低吸, 高抛) 数值对（code 可带 sh/sz/bj 前缀）。无则返回 null。 */
    @Synchronized
    fun pairFor(code: String): Pair<Double, Double>? {
        val bare = code.replace(Regex("^(sh|sz|bj)"), "")
        return map[bare]
    }

    /** 缓存时间戳（毫秒）。 */
    @Synchronized
    fun timestamp(): Long = ts

    private fun parseBlocks(text: String): Map<String, Pair<Double, Double>> {
        val out = LinkedHashMap<String, Pair<Double, Double>>()
        var curCode: String? = null
        for (raw in text.split("\n")) {
            val cm = CODE_RE.matcher(raw)
            if (cm.find()) {
                curCode = cm.group(1)
                // 旧排版（一行一只）：`兆易创新(603986) 低吸347.71 / 高抛359.66`
                val lowM = LOW_RE.matcher(raw)
                val highM = HIGH_RE.matcher(raw)
                if (curCode != null && lowM.find() && highM.find()) {
                    runCatching {
                        out[curCode!!] = Pair(lowM.group(1)!!.toDouble(), highM.group(1)!!.toDouble())
                    }
                }
                continue
            }
            // 新排版（多行一只）：
            //   兆易创新(603986) 昨收275.99
            //     区间 267.16~281.04  振幅5.03%
            val rm = RANGE_RE.matcher(raw)
            val code = curCode ?: continue
            if (rm.find()) {
                runCatching {
                    out[code] = Pair(rm.group(1)!!.toDouble(), rm.group(2)!!.toDouble())
                }
            }
        }
        return out
    }

    @Synchronized
    private fun save(ctx: Context) {
        try {
            val obj = JSONObject()
            obj.put("ts", ts)
            val jmap = JSONObject()
            for ((k, v) in map) {
                val o = JSONObject()
                o.put("low", v.first)
                o.put("high", v.second)
                jmap.put(k, o)
            }
            obj.put("map", jmap)
            File(ctx.filesDir, FILE).writeText(obj.toString())
        } catch (_: Exception) {
        }
    }
}
