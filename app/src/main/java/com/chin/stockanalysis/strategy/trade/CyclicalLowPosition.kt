package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONObject

/**
 * 高息周期股「S 级低位」分级算法 **APK 镜像**（与 PC `smalltools/dividend/cyclical_low_position.py`
 * 同阈值、同公式；手册 §339/§340）。
 *
 * PC 仅提供 10 年 PB 历史与经营现金流/定增等**基本面数据输入**
 * （`push_latest.items.cyclical_low_position` → `filesDir/cyclical_low_position.json`），
 * 分级由本机 `DividendScanner` 调本对象现算，不直接覆盖 grade。
 *
 * S 级唯一表示符合低位（收益 = 股息 + 价差，分批买入）：
 * 股息率≥4% + PB 近 10 年分位≤30% + 经营现金流 TTM/年度分红≥1.0
 * + 周期位置不在景气顶部 + 非频繁定增。
 */
object CyclicalLowPosition {
    private const val FILE = "cyclical_low_position.json"
    const val S_MARK = "🔴S级低位·股息≥4%/PB低位/现金流覆盖/非顶部"

    data class Result(val grade: String, val mark: String, val evaluated: Boolean,
                      val pbPct: Double?, val cover: Double?, val stage: String)

    private fun fundamental(ctx: Context, c6: String): JSONObject? {
        val f = java.io.File(ctx.filesDir, FILE)
        if (!f.isFile) return null
        return runCatching {
            val rows = JSONObject(f.readText()).optJSONArray("rows") ?: return null
            for (i in 0 until rows.length()) {
                val r = rows.optJSONObject(i) ?: continue
                if (r.optString("code").takeLast(6) == c6) return r
            }
            null
        }.getOrNull()
    }

    /** 与 PC `cyclical_low_position.py` 完全同式的本机分级计算。 */
    fun evaluate(ctx: Context, code: String, divYield: Double, localGrade: String): Result {
        val c6 = code.takeLast(6)
        val f = fundamental(ctx, c6) ?: return Result(localGrade, "", false, null, null, "")
        val pb = if (f.isNull("pb_pct_10y")) null else f.optDouble("pb_pct_10y")
        val cover = if (f.isNull("ocf_div_cover")) null else f.optDouble("ocf_div_cover")
        val stage = f.optString("cycle_stage", "")
        val dilute = f.optString("dilution_flag", "").isNotBlank()
        val c0 = divYield >= 4.0
        val c1 = pb != null && pb <= 30.0
        val c2 = cover != null && cover >= 1.0
        val c3 = stage != "高位景气" && stage != "高位转弱"
        val n = (if (c1) 1 else 0) + (if (c2) 1 else 0) + (if (c3) 1 else 0)
        val grade = if (c0 && n == 3 && !dilute) "S"
            else if (c0 && n == 2 && !dilute) "A"
            else if (c0 && n == 1 && !dilute) "B" else "C"
        val mark = if (grade == "S") S_MARK
            else "非低位(PB10y${pb?.toInt() ?: "?"}%/覆盖${cover ?: "?"}/$stage)"
        return Result(grade, mark, true, pb, cover, stage)
    }
}
