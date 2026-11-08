package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Locale

/**
 * ## 🎯 埋伏对照（四源共振）
 *
 * 2026-11-08 用户需求（item 5「工作台整页双向滚动 + 对照显股」）：
 * 在「我的工作台」新增一节，把四个埋伏源的具体股票并排列出，便于一眼看出共振。
 *
 * 四源（与雷达聚合同口径；原复盘页 ReviewFragment 已于 2026-11-08 删除）：
 *  - ETF持仓  → filesDir/etf_holdings.json        （stocks: code→{name,pos60,n,sum_ratio}，取 pos60≤-25 低位）
 *  - 高息     → filesDir/dividend_watch.json       （rows: {name,code,grade,state,price,div_yield,score}，取 S/A/入场）
 *  - 因子     → filesDir/factor_universe.json      （rows: [code,name,price,mom20,dist60,amp20,score]）
 *  - 信号/低吸 → filesDir/etf_live_picks.json      （signal_today + approach: {name,code,close,dd60,rsi6}）
 *
 * 整页竖向 ScrollView + 每个源表自带 HorizontalScrollView（QuantUiKit.table 内置），满足双向滚动。
 * 顶部「共振」卡：出现在 ≥2 个源的裸码，列为潜在埋伏共振候选。
 *
 * ⚠ 设备端只消费本机已下载的 JSON（远程 → 📥 下载），缺哪类哪类为空，不造假数据。
 */
class BuriedCompareFragment : Fragment() {

    private lateinit var statusTv: TextView
    private lateinit var body: LinearLayout
    private var dp = 1

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        dp = (ctx.resources.displayMetrics.density).toInt()
        val scroll = ScrollView(ctx).apply {
            isFillViewport = false
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        val col = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp * 10, dp * 8, dp * 10, dp * 24)
        }
        scroll.addView(col)

        col.addView(TextView(ctx).apply {
            text = "🎯 埋伏对照（四源共振）"
            textSize = 14f
            setTextColor(Color.parseColor("#FFB74D"))
            setTypeface(null, android.graphics.Typeface.BOLD)
            setPadding(0, 0, 0, dp * 4)
        })
        statusTv = TextView(ctx).apply {
            text = "⏳ 读取本机埋伏源…"
            textSize = 10.5f
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, 0, 0, dp * 6)
        }
        col.addView(statusTv)
        body = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        col.addView(body)

        load()
        return scroll
    }

    private fun dip(v: Int) = v * dp

    private fun load() {
        statusTv.text = "⏳ 读取本机埋伏源（ETF持仓 / 高息 / 因子 / 信号低吸）…"
        body.removeAllViews()
        lifecycleScope.launch {
            val data = withContext(Dispatchers.IO) { readSources() }
            if (!isAdded) return@launch
            body.removeAllViews()
            if (data.isEmpty()) {
                statusTv.text = "本机无埋伏源数据：去「远程 → 📥 下载」拉取 ETF持仓 / 高息扫描 / 因子 / 抄底宇宙（信号低吸），或先刷新各源页面"
                return@launch
            }
            val parts = data.map { "${it.label} ${it.rows.size}" }
            statusTv.text = "埋伏对照 · " + parts.joinToString(" · ") +
                "\n（数据来自本机已下载 JSON；点对应源页刷新后再进本页即更新）"

            // ① 共振卡（≥2 源同码）
            val reso = computeResonance(data)
            if (reso.isNotEmpty()) {
                body.addView(sectionTitle("🔥 共振候选（≥2 源同票，共 ${reso.size} 只）"))
                val rows = reso.map {
                    listOf(it.name, it.code, it.count.toString(), it.sources.joinToString("/"))
                }
                addTable(body, listOf("名称", "代码", "源数", "来源"), intArrayOf(80, 52, 44, 200), rows)
            }
            // ② 各源卡
            for (src in data) {
                body.addView(sectionTitle("${src.label}（${src.rows.size} 只）"))
                if (src.rows.isEmpty()) {
                    body.addView(TextView(requireContext()).apply {
                        text = "  本源为空（无达标票 / 文件缺失）"
                        textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
                        setPadding(0, 0, 0, dip(6))
                    })
                    continue
                }
                addTable(body, src.cols, src.widths, src.rows)
            }
        }
    }

    private data class SourceBlock(
        val label: String,
        val cols: List<String>,
        val widths: IntArray,
        val rows: List<List<String>>
    )

    /** 读取四个埋伏源，返回有数据的块（顺序：ETF持仓 / 高息 / 因子 / 信号低吸）。 */
    private fun readSources(): List<SourceBlock> {
        val out = mutableListOf<SourceBlock>()
        readJson("etf_holdings.json", "_etf_holdings.json")?.let { j ->
            val stocks = j.optJSONObject("stocks") ?: JSONObject()
            val rows = mutableListOf<List<String>>()
            for (code in stocks.keys().asSequence().toList()) {
                val o = stocks.optJSONObject(code) ?: continue
                val pos60 = o.optDouble("pos60", 0.0)
                if (pos60 > -25) continue
                rows.add(listOf(
                    o.optString("name", "—"), code.takeLast(6),
                    "%.1f".format(pos60), o.optInt("n", 0).toString(),
                    "%.1f".format(o.optDouble("sum_ratio", 0.0)), "低位·等企稳"
                ))
            }
            if (rows.isNotEmpty())
                out.add(SourceBlock("ETF持仓（低位成分）",
                    listOf("名称", "代码", "距60高%", "ETF数", "合计%", "建议"),
                    intArrayOf(80, 52, 64, 52, 64, 80), rows))
        }
        readJson("dividend_watch.json", "_dividend_watch.json")?.let { j ->
            val arr = j.optJSONArray("rows") ?: JSONArray()
            val rows = mutableListOf<List<String>>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val g = o.optString("grade"); val st = o.optString("state")
                if (g != "S" && g != "A" && !st.contains("入场")) continue
                val pr = o.optDouble("price", 0.0)
                rows.add(listOf(
                    o.optString("name", "—"), o.optString("code").takeLast(6),
                    "%.2f".format(o.optDouble("div_yield", 0.0)),
                    "%.0f".format(o.optDouble("score", 0.0)), g,
                    if (pr > 0) "%.2f".format(pr) else "—"
                ))
            }
            if (rows.isNotEmpty())
                out.add(SourceBlock("高息（S/A/入场）",
                    listOf("名称", "代码", "股息率%", "得分", "评级", "现价"),
                    intArrayOf(80, 52, 64, 52, 44, 56), rows))
        }
        readJson("factor_universe.json")?.let { j ->
            val arr = j.optJSONArray("rows") ?: JSONArray()
            val rows = mutableListOf<List<String>>()
            for (i in 0 until arr.length()) {
                val r = arr.optJSONArray(i) ?: continue
                rows.add(listOf(
                    r.optString(1, "—"), r.optString(0).takeLast(6),
                    if (r.optDouble(2, 0.0) > 0) "%.2f".format(r.optDouble(2, 0.0)) else "—",
                    "%.1f".format(r.optDouble(3, 0.0)),
                    "%.1f".format(r.optDouble(4, 0.0)),
                    r.optInt(6, 0).toString()
                ))
            }
            if (rows.isNotEmpty())
                out.add(SourceBlock("因子（全池分位）",
                    listOf("名称", "代码", "现价", "20日动量%", "距60高%", "评分"),
                    intArrayOf(80, 52, 56, 64, 64, 50), rows))
        }
        readJson("etf_live_picks.json", "_etf_live_picks.json")?.let { j ->
            val rows = mutableListOf<List<String>>()
            val sig = j.optJSONArray("signal_today")
            for (i in 0 until (sig?.length() ?: 0)) {
                val o = sig?.optJSONObject(i) ?: continue
                rows.add(pickRow(o, "信号"))
            }
            val ap = j.optJSONArray("approach")
            for (i in 0 until (ap?.length() ?: 0)) {
                val o = ap?.optJSONObject(i) ?: continue
                rows.add(pickRow(o, "观察"))
            }
            if (rows.isNotEmpty())
                out.add(SourceBlock("信号/低吸（ETF dip）",
                    listOf("名称", "代码", "现价", "回撤60%", "RSI6", "类型"),
                    intArrayOf(80, 52, 56, 64, 52, 50), rows))
        }
        return out
    }

    private fun pickRow(o: JSONObject, kind: String): List<String> = listOf(
        o.optString("name", "—"), o.optString("code").takeLast(6),
        "%.3f".format(o.optDouble("close", 0.0)),
        "%.1f".format(o.optDouble("dd60", 0.0)),
        "%.1f".format(o.optDouble("rsi6", 0.0)), kind
    )

    /** 共振：裸码出现在 ≥2 源 → 列出名称/代码/源数/来源。 */
    private fun computeResonance(data: List<SourceBlock>): List<ResoRow> {
        val byCode = LinkedHashMap<String, ResoRow>()
        data.forEachIndexed { idx, blk ->
            for (r in blk.rows) {
                val code = r.getOrNull(1) ?: return@forEachIndexed
                val bare = code.takeLast(6)
                val name = r.firstOrNull() ?: "—"
                val cur = byCode.getOrPut(bare) { ResoRow(name, bare, 0, mutableSetOf()) }
                cur.count += 1
                cur.sources.add(blk.label.split("（").first())
            }
        }
        return byCode.values.filter { it.count >= 2 }
            .sortedByDescending { it.count }
    }

    private data class ResoRow(
        val name: String, val code: String, var count: Int,
        val sources: MutableSet<String>
    )

    private fun sectionTitle(text: String): TextView =
        TextView(requireContext()).apply {
            this.text = text
            textSize = 12f
            setTextColor(Color.parseColor("#FFB74D"))
            setTypeface(null, android.graphics.Typeface.BOLD)
            setPadding(0, dip(10), 0, dip(4))
        }

    /** 用 QuantUiKit.table（自带 HorizontalScrollView 横滑）渲染一张表，加到 host。 */
    private fun addTable(
        host: LinearLayout, cols: List<String>, widths: IntArray, rows: List<List<String>>
    ) {
        val ctx = requireContext()
        val table = QuantUiKit.table(ctx, QuantUiKit.DARK, cols, widths, host, withHeader = true)
        val aligns = IntArray(cols.size) { Gravity.CENTER }
        for (r in rows) {
            val fixed = List(cols.size) { i -> r.getOrElse(i) { "—" } }
            table.addView(QuantUiKit.row(ctx, QuantUiKit.DARK, fixed, widths, aligns = aligns, padV = 5))
        }
    }

    private fun readJson(vararg names: String): JSONObject? {
        val ctx = context ?: return null
        for (n in names) {
            val f = File(ctx.filesDir, n)
            if (f.exists() && f.length() > 0) {
                return try { JSONObject(f.readText()) } catch (_: Exception) { null }
            }
        }
        return null
    }
}
