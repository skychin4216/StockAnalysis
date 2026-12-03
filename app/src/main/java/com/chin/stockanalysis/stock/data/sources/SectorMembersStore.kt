package com.chin.stockanalysis.stock.data.sources

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.daemon.PushBundleIngest
import org.json.JSONObject

/**
 * 板块成分本地缓存（PC 下发兜底，2026-12-04）。
 *
 * 背景：龙头页 / 股池「行业 / 概念」点击后要向东财 push2 取板块成分，经常超时或限流
 * （用户反馈「正在取成分…」卡住、化工等板块取不到）。PC 侧 `push_bundle` 已把
 * `data/_board_members.json`（496 板块）精简成 `board_members` 挂到 `push_latest.json`，
 * APK 消费后落 `filesDir/board_members.json`（见 [PushBundleIngest.consumeBoardMembers]）。
 *
 * 本对象负责读取并用它兜底：
 * ```
 * val codes = SectorMembersStore.members(ctx, "化工")   // 取不到返回 null
 * val st = SectorMembersStore.status(ctx)              // "缓存 474 板块 · 2026-12-04" 供 UI 标注
 * ```
 *
 * 匹配规则：先精确匹配；再去掉「Ⅱ / Ⅲ / Ⅳ」「-」后缀、去空格后匹配；
 * 仍不中则做「包含」匹配（取最长命中，避免「化工」误配「化工原料Ⅰ」以外的噪声）。
 */
object SectorMembersStore {

    private const val TAG = "SectorMembers"
    private const val FILE = PushBundleIngest.FILE_BOARD_MEMBERS

    @Volatile
    private var cache: Map<String, List<String>>? = null

    @Volatile
    private var cacheKey: String = ""

    /** 读取并缓存（文件不存在返回空表）。 */
    @Synchronized
    fun load(ctx: Context): Map<String, List<String>> {
        val app = ctx.applicationContext
        val f = java.io.File(app.filesDir, FILE)
        val key = "${f.lastModified()}:${f.length()}"
        val cur = cache
        if (cur != null && key == cacheKey) return cur
        val out = LinkedHashMap<String, List<String>>()
        try {
            val txt = app.openFileInput(FILE).bufferedReader().use { it.readText() }
            val obj = JSONObject(txt)
            obj.keys().forEach { k ->
                val arr = obj.optJSONArray(k) ?: return@forEach
                val list = ArrayList<String>(arr.length())
                for (i in 0 until arr.length()) {
                    val c = arr.optString(i)
                    if (c.length >= 8) list.add(c)      // sh600000 / sz000001
                }
                if (list.isNotEmpty()) out[k] = list
            }
            Log.i(TAG, "板块成分缓存已载入 ${out.size} 个板块")
        } catch (e: Exception) {
            Log.w(TAG, "板块成分缓存不可读: ${e.message}")
        }
        cache = out
        cacheKey = key
        return out
    }

    /** 命中则返回成分代码（sh/sz 前缀），未命中返回 null。 */
    fun members(ctx: Context, sectorName: String): List<String>? {
        if (sectorName.isBlank()) return null
        val m = load(ctx)
        if (m.isEmpty()) return null
        m[sectorName]?.let { return it }
        val norm = normalize(sectorName)
        for ((k, v) in m) {
            if (normalize(k) == norm) return v
        }
        // 包含匹配：取名字最长的一条，避免「化工」命中「化工原料」以外的短名
        var best: String? = null
        for (k in m.keys) {
            val nk = normalize(k)
            if (nk.contains(norm) || norm.contains(nk)) {
                if (best == null || nk.length > normalize(best).length) best = k
            }
        }
        return best?.let { m[it] }
    }

    /** 供 UI 标注：`缓存 474 板块`；无缓存返回 null。 */
    fun status(ctx: Context): String? {
        val n = load(ctx).size
        return if (n > 0) "缓存 $n 板块" else null
    }

    /** 去掉 Ⅱ/Ⅲ/Ⅳ、( ) - 空格等噪声，便于跨源匹配。 */
    private fun normalize(s: String): String =
        s.replace("Ⅱ", "").replace("Ⅲ", "").replace("Ⅳ", "")
            .replace("(", "").replace(")", "").replace("（", "").replace("）", "")
            .replace("-", "").replace(" ", "").replace("　", "").trim()

    /** 供测试/排查：清空内存缓存。 */
    fun invalidate() {
        cache = null
        cacheKey = ""
    }
}
