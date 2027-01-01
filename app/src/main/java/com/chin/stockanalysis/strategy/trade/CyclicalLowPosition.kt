package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONObject

/**
 * 高息周期股「S 级低位候选」标记（镜像 PC `dividend/cyclical_low_position.py`，手册 §339）。
 *
 * S 级唯一表示符合低位三条件：PB 近 10 年分位 ≤30% + 经营现金流 TTM 覆盖分红 ≥1.0
 * + 周期位置不在景气顶部；且已剔除频繁定增。PC 通过
 * `push_latest.items.cyclical_low_position` 下发 `filesDir/cyclical_low_position.json`。
 * 本机无 10 年 PB/经营现金流历史，故只消费 PC 结果，不本地自算。
 */
object CyclicalLowPosition {
    private const val FILE = "cyclical_low_position.json"
    const val S_MARK = "S级·PB低位/现金流覆盖/非顶部"

    fun sCodes(ctx: Context): Set<String> {
        val f = java.io.File(ctx.filesDir, FILE)
        if (!f.isFile) return emptySet()
        return runCatching {
            val arr = JSONObject(f.readText()).optJSONArray("s_codes") ?: org.json.JSONArray()
            (0 until arr.length()).mapNotNull { arr.optString(it).takeIf { s -> s.length >= 6 }?.takeLast(6) }.toSet()
        }.getOrDefault(emptySet())
    }

    fun isSLow(ctx: Context, code: String): Boolean = code.takeLast(6) in sCodes(ctx)

    /** 把 S 级低位标记写回高息扫描结果行（grade=S + 标记），供高息页/雷达埋伏统一显示。 */
    fun upgradeDoc(ctx: Context, doc: JSONObject?): JSONObject? {
        if (doc == null) return null
        val s = sCodes(ctx)
        if (s.isEmpty()) return doc
        val rows = doc.optJSONArray("rows") ?: return doc
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            if (r.optString("code").takeLast(6) in s) {
                r.put("grade", "S")
                r.put("s_low_position", true)
                r.put("s_low_mark", S_MARK)
            }
        }
        return doc
    }
}
