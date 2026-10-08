package com.chin.stockanalysis.strategy.analysis

import android.content.Context
import org.json.JSONObject

/**
 * ## 形态→未来 N 日上涨概率（PC 端真实回测）
 *
 * 数据来源：`assets/pattern_winrate.json`，由 PC 端 `smalltools/_pattern_winrate.py`
 * 对 `data/kline_store.json`（688 只全历史 2008 起）做无未来函数回测产出：
 * 对每个交易日 t 用 [0..t] 历史判定形态（看涨吞没/锤子线/三白兵/上升趋势/SAR 翻转），
 * 统计 close[t+N]/close[t]-1（N=3/5/10）上涨占比。
 *
 * ⚠️ 实测结论：A股个股短期方向近随机，这些形态 3/5/10 日上涨概率普遍 **~48%~51%**，
 * 即单看形态胜率并不高——与项目已知「5日方向 AUC≈0.51」一致。
 * 故概率仅作参考，实战须配合赔率/紧止损纪律（低胜率高盈亏比才是正确 profile）。
 */
object PatternProbability {

    private var table: Map<String, Row>? = null
    private var loaded = false

    private data class Row(val p3: Double, val p5: Double, val p10: Double, val n: Int)

    /** 从 assets/pattern_winrate.json 加载（幂等，调用一次即可）。 */
    fun load(ctx: Context) {
        if (loaded) return
        loaded = true
        try {
            ctx.assets.open("pattern_winrate.json").bufferedReader().use { rd ->
                val json = JSONObject(rd.readText())
                val m = mutableMapOf<String, Row>()
                val keys = json.keys()
                while (keys.hasNext()) {
                    val k = keys.next()
                    val o = json.getJSONObject(k)
                    m[k] = Row(o.getDouble("p3"), o.getDouble("p5"), o.getDouble("p10"), o.optInt("n"))
                }
                table = m
            }
        } catch (e: Exception) {
            table = emptyMap()
        }
    }

    /**
     * @return 未来 3/5/10 日上涨概率三元组；按 tag 优先，无则按 SAR 状态查；查不到返回 null。
     */
    fun of(tag: String?, state: String?): Triple<Double, Double, Double>? {
        val t = table ?: return null
        val row = t[tag] ?: t[state] ?: return null
        return Triple(row.p3, row.p5, row.p10)
    }

    /** 格式化为「后3/5/10日上涨 49%/49%/50%」 */
    fun format(p: Triple<Double, Double, Double>): String =
        "后3/5/10日上涨 %.0f%%/%.0f%%/%.0f%%".format(p.first * 100, p.second * 100, p.third * 100)
}
