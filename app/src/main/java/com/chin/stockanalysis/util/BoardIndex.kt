package com.chin.stockanalysis.util

import android.content.Context
import org.json.JSONObject

/**
 * ## 板块 / 概念 / 子行业「名称 → 成分股」索引（APK 端单一事实源）
 *
 * 数据来自 PC `data/board_index.json`（102 行业 + 18 概念 + 20 子行业），
 * 由 `smalltools/_sync_board_index.py` 同步到 `assets/data/board_index.json`。
 * 两端读同一份映射，避免 APK 另写一套硬编码板块表（历史上 `SectorSubDivision`
 * 只有「光通信/CPO」等 20 来个键，没有「消费电子」「消费」，导致搜不到）。
 *
 * 反建 `code → [板块名]` 后，搜索时把板块名当作该股的 tags 交给 [FuzzySearch]：
 * 输入「消费」→ 命中 tag「消费电子」的成分股；输入「光」→ 命中「光通信 / 光学光电子 /
 * CPO光模块 / 光伏设备」的成分股。全部离线、无网络、无未来函数。
 */
object BoardIndex {

    private val byCode = HashMap<String, MutableSet<String>>()
    private val sectorNames = ArrayList<String>()
    private val sectorSizes = HashMap<String, Int>()

    @Volatile
    private var loaded = false
    private val lock = Any()

    /** 由公共 UI（[com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.radarBar]）在构造时调用一次。 */
    fun ensure(ctx: Context) {
        if (loaded) return
        synchronized(lock) {
            if (loaded) return
            runCatching {
                val app = ctx.applicationContext
                val txt = app.assets.open("data/board_index.json")
                    .bufferedReader(Charsets.UTF_8).use { it.readText() }
                val j = JSONObject(txt)
                for (group in arrayOf("industry", "concept", "subindustry")) {
                    val m = j.optJSONObject(group) ?: continue
                    val keys = m.keys()
                    while (keys.hasNext()) {
                        val name = keys.next()
                        val arr = m.optJSONArray(name) ?: continue
                        if (!sectorNames.contains(name)) sectorNames.add(name)
                        sectorSizes[name] = arr.length()
                        for (i in 0 until arr.length()) {
                            val c = arr.optString(i)?.trim().orEmpty()
                            if (c.isEmpty()) continue
                            byCode.getOrPut(c) { LinkedHashSet() }.add(name)
                            byCode.getOrPut(bare(c)) { LinkedHashSet() }.add(name)
                        }
                    }
                }
            }
            loaded = true   // assets 缺失时保持空索引：搜索退化为纯代码/名称匹配，不崩
        }
    }

    private fun bare(c: String): String =
        c.removePrefix("sh").removePrefix("sz").removePrefix("bj")

    /** 该股所属板块名（可能多个）；同时兼容全码与裸码。 */
    fun tagsOf(code: String): List<String> = synchronized(lock) {
        (byCode[code] ?: byCode[bare(code)])?.toList() ?: emptyList()
    }

    /** 查询词命中了哪些板块名（模糊包含，支持「消费」→「消费电子」）。 */
    fun hitSectors(query: String): List<String> {
        val q = FuzzySearch.normalize(query)
        if (q.isEmpty()) return emptyList()
        return synchronized(lock) {
            sectorNames.filter { FuzzySearch.normalize(it).contains(q) }.distinct()
        }
    }

    /** 「板块：消费电子(10) · 光通信(10)」这样的一行提示；没命中返回空串。 */
    fun sectorHint(query: String): String {
        val hits = hitSectors(query)
        if (hits.isEmpty()) return ""
        return "板块：" + hits.take(6).joinToString(" · ") { "$it(${sectorSizes[it] ?: 0})" }
    }

    /** 诊断：是否已加载 / 板块数 / 有板块标签的股票数。 */
    fun stats(): String = synchronized(lock) {
        "loaded=$loaded sectors=${sectorNames.size} tagged=${byCode.size}"
    }
}
