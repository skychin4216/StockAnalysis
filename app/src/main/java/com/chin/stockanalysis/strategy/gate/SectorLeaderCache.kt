package com.chin.stockanalysis.strategy.gate

import android.content.Context
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.LeaderStock
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * ## 板块成分本地缓存（`filesDir/sector_leaders_cache.json`）
 *
 * 2026-11-14 抽出为**单一来源**：龙头页（[com.chin.stockanalysis.ui.SectorLeaderMapFragment]）、
 * 行业/概念页（[com.chin.stockanalysis.ui.SectorTabFragment]）、持仓成分判定（[SectorHoldIndex]）
 * 三处都读写同一份文件，禁止再各写一份 JSON 逻辑。
 *
 * 结构：
 * ```json
 * { "BK0447": { "time": 1763..., "name": "半导体",
 *               "leaders": [ {code,name,price,chg,turn,flow,cap,board,lim}, ... ] } }
 * ```
 *
 * 用途（2026-11-14 用户口径）：
 *  - **非交易时段不联网**，板块成分不常变，直接用白天落盘的这份缓存；
 *  - 交易时段取数失败（东财限流/网络不通）时也回落到这里，而不是给用户一个空白。
 */
object SectorLeaderCache {

    private const val FILE_NAME = "sector_leaders_cache.json"
    private val lock = Any()

    private fun file(ctx: Context): File = File(ctx.applicationContext.filesDir, FILE_NAME)

    /** 缓存文件是否存在（决定「未下载/从未抓过」的提示语）。 */
    fun exists(ctx: Context): Boolean =
        runCatching { file(ctx).exists() }.getOrDefault(false)

    /** 读单个板块成分；无缓存返回空列表。 */
    fun load(ctx: Context, bk: String): List<LeaderStock> = runCatching {
        synchronized(lock) {
            val f = file(ctx)
            if (!f.exists()) return emptyList()
            val root = JSONObject(f.readText())
            val o = root.optJSONObject(bk) ?: return emptyList()
            parseArr(o.optJSONArray("leaders"))
        }
    }.getOrDefault(emptyList())

    /** 一次读全部板块成分（龙头页批量打分避免逐块读盘）。 */
    fun loadAll(ctx: Context): Map<String, List<LeaderStock>> = runCatching {
        synchronized(lock) {
            val f = file(ctx)
            if (!f.exists()) return emptyMap()
            val root = JSONObject(f.readText())
            val out = HashMap<String, List<LeaderStock>>()
            for (k in root.keys()) {
                val o = root.optJSONObject(k) ?: continue
                val list = parseArr(o.optJSONArray("leaders"))
                if (list.isNotEmpty()) out[k] = list
            }
            out
        }
    }.getOrDefault(emptyMap())

    /** 写回单个板块（合并进已有文件，不覆盖其它板块）。 */
    fun save(ctx: Context, bk: String, name: String, leaders: List<LeaderStock>) {
        if (bk.isBlank() || leaders.isEmpty()) return
        runCatching {
            synchronized(lock) {
                val f = file(ctx)
                val root = if (f.exists()) runCatching { JSONObject(f.readText()) }.getOrDefault(JSONObject())
                else JSONObject()
                val arr = JSONArray()
                for (l in leaders) {
                    arr.put(JSONObject().apply {
                        put("code", l.code); put("name", l.name); put("price", l.price)
                        put("chg", l.changePercent); put("turn", l.turnoverRate)
                        put("flow", l.mainNetInflow); put("cap", l.marketCap)
                        put("board", l.isBoard); put("lim", l.limitDays)
                        put("brd", l.board)
                    })
                }
                root.put(bk, JSONObject().apply {
                    put("time", System.currentTimeMillis()); put("name", name); put("leaders", arr)
                })
                f.writeText(root.toString())
            }
        }
    }

    /** 持仓裸码 → 这些票出现在哪些板块的成分缓存里（返回板块名集合）。 */
    fun boardNamesOf(ctx: Context, holds: Set<String>): Set<String> {
        if (holds.isEmpty()) return emptySet()
        val out = LinkedHashSet<String>()
        runCatching {
            synchronized(lock) {
                val f = file(ctx)
                if (!f.exists()) return out
                val root = JSONObject(f.readText())
                for (bk in root.keys()) {
                    val o = root.optJSONObject(bk) ?: continue
                    val arr = o.optJSONArray("leaders") ?: continue
                    var hit = false
                    for (i in 0 until arr.length()) {
                        val code = bare(arr.optJSONObject(i)?.optString("code") ?: "")
                        if (code.isNotEmpty() && code in holds) { hit = true; break }
                    }
                    if (hit) {
                        val nm = o.optString("name", "")
                        if (nm.isNotBlank()) out.add(nm)
                    }
                }
            }
        }
        return out
    }

    private fun bare(code: String): String {
        val c = code.trim().lowercase()
        return if (c.length > 6 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj"))) c.substring(2) else c
    }

    private fun parseArr(arr: JSONArray?): List<LeaderStock> {
        if (arr == null || arr.length() == 0) return emptyList()
        val out = ArrayList<LeaderStock>(arr.length())
        for (i in 0 until arr.length()) {
            val j = arr.optJSONObject(i) ?: continue
            out.add(
                LeaderStock(
                    code = j.optString("code"), name = j.optString("name"),
                    price = j.optDouble("price"), changePercent = j.optDouble("chg"),
                    turnoverRate = j.optDouble("turn"), mainNetInflow = j.optDouble("flow"),
                    marketCap = j.optDouble("cap"), isBoard = j.optBoolean("board"),
                    limitDays = j.optInt("lim"), board = j.optString("brd", ""),
                )
            )
        }
        return out
    }
}
