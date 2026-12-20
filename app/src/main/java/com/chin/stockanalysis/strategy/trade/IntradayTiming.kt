package com.chin.stockanalysis.strategy.trade

import android.content.Context
import org.json.JSONObject

/**
 * 做T条件概率择时（2026-12-19，镜像 PC `smalltools/screen/intraday_timing.py::should_wait`）。
 *
 * 资产 `assets/data/intraday_timing.json` 由 PC `intraday_timing.py` 生成（PC 单一事实源，APK 只读本机资产）。
 * 口径：目标 = 自开盘最大涨幅首次达到 +1%（target_pct）；时点 <= now 的最近检查点上，
 * 「尚未拉升」条件下剩余时段达到概率 p_rest 与后30分钟概率 p_next30：
 *   wait = p_rest >= 45% 且 p_next30 >= 15% → 可等后续高概率时段（高抛延后）；
 *   否则概率偏低 → 按现价/现规则操作。
 * 大盘三态映射：强势→走强、跌透→走弱、其余→震荡。
 */
object IntradayTiming {

    data class Advice(
        val ok: Boolean,
        val wait: Boolean,
        val at: String = "",
        val pNext30: Double = 0.0,
        val pRest: Double = 0.0,
        val line: String = ""
    )

    @Volatile private var cached: JSONObject? = null

    private fun load(ctx: Context): JSONObject? {
        cached?.let { return it }
        return try {
            val txt = ctx.applicationContext.assets.open("data/intraday_timing.json")
                .bufferedReader().use { it.readText() }
            JSONObject(txt).also { cached = it }
        } catch (_: Exception) {
            null
        }
    }

    fun resetCache() { cached = null }

    private fun fmtTarget(x: Double): String =
        if (x == Math.floor(x)) x.toInt().toString() else "%.1f".format(x)

    fun shouldWait(
        ctx: Context,
        nowHhmm: String,
        curMaxGainPct: Double,
        regimeLabel: String
    ): Advice {
        if (nowHhmm.isBlank()) return Advice(false, false)
        val root = load(ctx) ?: return Advice(false, false)
        val reg = when (regimeLabel) {
            "强势" -> "走强"; "跌透" -> "走弱"; else -> "震荡"
        }
        val r = root.optJSONObject("regimes")?.optJSONObject(reg) ?: return Advice(false, false)
        val cond = r.optJSONObject("conditional") ?: return Advice(false, false)
        val target = root.optDouble("target_pct", 1.0)
        if (curMaxGainPct >= target) return Advice(false, false)
        val keys = cond.keys()
        val all = ArrayList<String>()
        while (keys.hasNext()) all.add(keys.next())
        all.sort()
        var cp = ""
        for (k in all) if (k <= nowHhmm) cp = k
        if (cp.isBlank()) return Advice(false, false)
        val c = cond.optJSONObject(cp) ?: return Advice(false, false)
        if (c.isNull("p_next30") || c.isNull("p_hit_rest")) return Advice(false, false)
        val p30 = c.optDouble("p_hit_next30", 0.0)
        val prest = c.optDouble("p_hit_rest", 0.0)
        val wait = prest >= 45.0 && p30 >= 15.0
        val line = "择时：尚未拉升，剩余达+%s%%概率%.0f%%（后30分钟%.0f%%）→ %s".format(
            fmtTarget(target), prest, p30,
            if (wait) "可等后续高概率时段" else "概率偏低，按现价/现规则操作")
        return Advice(true, wait, cp, p30, prest, line)
    }
}
