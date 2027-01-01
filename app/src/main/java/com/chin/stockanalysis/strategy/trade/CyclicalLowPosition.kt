package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * 高息周期股「S 级低位候选」标记（镜像 PC `dividend/cyclical_low_position.py`，手册 §339）。
 *
 * S 级唯一表示符合低位：股息率≥4% + PB 近 10 年分位≤30% + 经营现金流 TTM 覆盖分红≥1.0
 * + 周期位置不在景气顶部；且已剔除频繁定增。PC 通过
 * `push_latest.items.cyclical_low_position` 下发 `filesDir/cyclical_low_position.json`。
 *
 * 对 PC 已评估的周期高息票：**以 PC 分级覆盖本机 grade（可降级）**，避免本机
 * DividendScanner 按股息率自算的 S 级把「PB 在 10 年高位」的票（如中国铝业）误标为低位。
 */
object CyclicalLowPosition {
    private const val FILE = "cyclical_low_position.json"
    const val S_MARK = "S级·股息≥4%/PB低位/现金流覆盖/非顶部"

    private fun doc(ctx: Context): JSONObject? {
        val f = java.io.File(ctx.filesDir, FILE)
        if (!f.isFile) return null
        return runCatching { JSONObject(f.readText()) }.getOrNull()
    }

    fun sCodes(ctx: Context): Set<String> {
        val arr = doc(ctx)?.optJSONArray("s_codes") ?: return emptySet()
        return (0 until arr.length()).mapNotNull {
            arr.optString(it).takeIf { s -> s.length >= 6 }?.takeLast(6)
        }.toSet()
    }

    /** PC 已评估的周期高息票分级（code6 → grade），用于覆盖本机自算 grade。 */
    fun gradeMap(ctx: Context): Map<String, String> {
        val rows: JSONArray = doc(ctx)?.optJSONArray("rows") ?: return emptyMap()
        val out = HashMap<String, String>()
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            val c6 = r.optString("code").takeLast(6)
            if (c6.length == 6) out[c6] = r.optString("grade", "C")
        }
        return out
    }

    fun isSLow(ctx: Context, code: String): Boolean = code.takeLast(6) in sCodes(ctx)

    fun effectiveGrade(ctx: Context, code: String, localGrade: String): String =
        gradeMap(ctx)[code.takeLast(6)] ?: localGrade

    /** 把 PC 分级覆盖回高息扫描结果行（含降级），S 行附低位标记。 */
    fun upgradeDoc(ctx: Context, doc: JSONObject?): JSONObject? {
        if (doc == null) return null
        val gmap = gradeMap(ctx)
        if (gmap.isEmpty()) return doc
        val s = sCodes(ctx)
        val rows = doc.optJSONArray("rows") ?: return doc
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            val c6 = r.optString("code").takeLast(6)
            val g = gmap[c6] ?: continue
            r.put("grade", g)
            r.put("s_low_position", c6 in s)
            if (c6 in s) r.put("s_low_mark", S_MARK)
        }
        return doc
    }
}
