package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.time.LocalDate

/**
 * 账户工作台（2026-10-12 重组，原「信号」）。
 * 单视图「账户概览」：按四个持仓账户（apk 精选 / pc 精选 / ID1 / ID2）分组，每只持仓一行。
 * 列（固定列宽，外层横向滚动）：账户(持仓) | 操作 | 做T | 解套 | 参数。
 *   - 操作/做T/解套 只放「动作短标签」：低吸 / 正T·反T+买~卖 / 做T·反弹减仓；
 *   - 参数 列统一收纳数值：选股(MA20/MA60/BIAS/量比/主力) + 做T(VWAP/BOLL/量比/ATR/J)
 *     + 解套(套牢%/成本/现价)；无明确信号则对应列留空，但参数仍显示（供参考）。
 * 选股信号原文已并入「操作」；做T/解套 各自有独立圆形页。
 */
class TTradeWorkbenchFragment : Fragment() {

    // 固定列宽(dp)，总和 > 屏宽 → 横向滚动
    // 做T tab 列：账户(持仓) | 做T | 持仓 | 成本 | 现价 | 盈亏% | 低吸 | 高抛 | 振幅% | 参数 | 备注
    private val W_DP = intArrayOf(72, 112, 44, 52, 52, 50, 52, 52, 48, 200, 180)
    private val HEAD_COLS = listOf("账户(持仓)", "做T", "持仓", "成本", "现价", "盈亏%", "低吸", "高抛", "振幅%", "参数", "备注")

    private lateinit var overviewTable: LinearLayout

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8, 8, 8, 8)
        }
        overviewTable = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        val hscroll = HorizontalScrollView(requireContext()).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        hscroll.addView(overviewTable)
        val vscroll = ScrollView(requireContext()).apply { addView(hscroll) }
        root.addView(vscroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        return root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        refresh()
    }

    private fun refresh() {
        lifecycleScope.launch(Dispatchers.IO) {
            val sel = runOne("signal_selection")
            val tt = runOne("signal_ttrade")
            val un = runOne("signal_unwind")
            val byAccount = loadHoldingsByAccount()
            TPlanCache.load(requireContext())   // 做T 低吸/高抛 区间
            withContext(Dispatchers.Main) { buildOverview(overviewTable, byAccount, sel, tt, un) }
        }
    }

    private fun accountList(): List<Pair<String, String>> {
        val list = mutableListOf("main" to "apk 精选", "quant_auto" to "pc 精选")
        val sp = requireContext().getSharedPreferences("holding_accounts", Context.MODE_PRIVATE)
        try {
            val arr = JSONArray(sp.getString("accounts", "[]") ?: "[]")
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id"); val label = o.optString("label")
                if (id.isEmpty() || id == "main" || id == "quant_auto") continue
                list.add(id to if (label.isEmpty()) id else label)
            }
        } catch (_: Exception) { }
        return list
    }

    private suspend fun loadHoldingsByAccount(): List<Pair<String, List<RealPositionEntity>>> {
        val db = StockDatabase.getInstance(requireContext())
        return accountList().map { (id, label) ->
            label to db.realPositionDao().getAllActiveByAccount(id)
        }
    }

    /** 解析信号行 → (名称, 参数文本(管道前), 结论文本(管道后)) */
    private fun parseSignals(lines: List<String>): LinkedHashMap<String, Triple<String, String, String>> {
        val map = LinkedHashMap<String, Triple<String, String, String>>()
        for (raw in lines) {
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("（") || line.startsWith("⚠️")) continue
            val cm = Regex("""\(([a-z]{2}\d{6})\)""").find(line) ?: continue
            val code = cm.groupValues[1]
            val bare = code.replace(Regex("^[a-z]{2}"), "")
            val nm = Regex("""^(.+?)\(""").find(line)?.groupValues?.get(1)?.trim() ?: code
            val metrics = line.substringAfter(")").substringBeforeLast("|").trim()
            val verdict = line.substringAfterLast("|").trim()
            map[bare] = Triple(nm, metrics, verdict)
        }
        return map
    }

    private fun r(s: String, pat: String): String? = Regex(pat).find(s)?.groupValues?.getOrNull(1)

    // ── 操作(选股) ──
    private fun opLabel(verdict: String): String = if (verdict.contains("低吸")) "低吸" else ""

    // ── 做T：标签 + 买/卖区间 ──
    private fun ttTag(verdict: String): String = when {
        verdict.contains("正T") -> "正T"
        verdict.contains("反T") -> "反T"
        else -> ""
    }

    private fun ttBuySell(metrics: String): String {
        val price = r(metrics, "现([\\d.]+)")?.toDoubleOrNull()
        val vwap = r(metrics, "VWAP≈([\\d.]+)")?.toDoubleOrNull() ?: return ""
        val bollUp = Regex("""BOLL中[\d.]+/上([\d.]+)""").find(metrics)?.groupValues?.getOrNull(1)?.toDoubleOrNull() ?: return ""
        val atrPct = r(metrics, "ATR([\\d.]+)%")?.toDoubleOrNull() ?: 0.0
        val atr = (price ?: vwap) * atrPct / 100.0
        val buyLo = vwap - 0.5 * atr; val buyHi = vwap + 0.5 * atr
        val sellLo = bollUp - 0.5 * atr; val sellHi = bollUp + 0.5 * atr
        return "买 %.2f~%.2f\n卖 %.2f~%.2f".format(buyLo, buyHi, sellLo, sellHi)
    }

    // ── 解套：标签 ──
    private fun unLabel(verdict: String): String = when {
        verdict.contains("做T降成本") || verdict.contains("网格做T") || verdict.contains("未套牢") -> "做T"
        verdict.contains("反弹减仓") -> "反弹减仓"
        else -> ""
    }

    // ── 参数列：选股 / 做T / 解套 数值 ──
    private fun selParams(m: String): String {
        val parts = listOfNotNull(
            r(m, "MA20=([\\d.]+)")?.let { "MA20=$it" },
            r(m, "MA60=([\\d.]+)")?.let { "MA60=$it" },
            r(m, "BIAS=([\\d.]+)")?.let { "BIAS=$it" },
            r(m, "量比([\\d.]+)")?.let { "量比$it" },
            r(m, "主力=(\\S+)")?.let { "主力$it" }
        )
        return parts.joinToString(" ")
    }

    private fun ttParams(m: String): String {
        val boll = Regex("""BOLL中([\d.]+)/上([\d.]+)""").find(m)
        val parts = listOfNotNull(
            r(m, "VWAP≈([\\d.]+)")?.let { "VWAP≈$it" },
            if (boll != null) "BOLL${boll.groupValues[1]}~${boll.groupValues[2]}" else null,
            r(m, "量比([\\d.]+)")?.let { "量比$it" },
            r(m, "ATR([\\d.]+)%")?.let { "ATR${it}%" },
            r(m, "KDJ_J=([\\d.]+)")?.let { "J=$it" }
        )
        return parts.joinToString(" ")
    }

    private fun unParams(m: String): String {
        val parts = listOfNotNull(
            r(m, "套([\\d.]+)%")?.let { "套${it}%" },
            r(m, "成本([\\d.]+)")?.let { "成本$it" },
            r(m, "现([\\d.]+)")?.let { "现$it" },
            r(m, "主力=(\\S+)")?.let { "主力$it" }
        )
        return parts.joinToString(" ")
    }

    private fun buildOverview(
        container: LinearLayout,
        byAccount: List<Pair<String, List<RealPositionEntity>>>,
        sel: List<String>, tt: List<String>, un: List<String>
    ) {
        container.removeAllViews()
        val selMap = parseSignals(sel)
        val ttMap = parseSignals(tt)
        val unMap = parseSignals(un)
        container.addView(overviewHeader())
        if (byAccount.isEmpty()) {
            container.addView(TextView(requireContext()).apply {
                text = "（无持仓账户）"; textSize = 12f
                setTextColor(Color.parseColor("#999999")); setPadding(0, 8, 0, 8)
            })
            return
        }
        for ((accLabel, positions) in byAccount) {
            container.addView(accountHeader(accLabel, positions.size, positions))
            if (positions.isEmpty()) {
                container.addView(TextView(requireContext()).apply {
                    text = "（无持仓）"; textSize = 11f
                    setTextColor(Color.parseColor("#999999")); setPadding(8, 4, 8, 8)
                })
                continue
            }
            for (p in positions) {
                val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                val name = if (p.stockName.isNotBlank()) p.stockName else p.stockCode
                val tag = ttTag(ttMap[bare]?.third ?: "")
                val ttMetrics = ttMap[bare]?.second ?: ""
                val ttCell = if (tag.isNotEmpty()) "$tag\n${ttBuySell(ttMetrics)}" else ""
                val params = listOfNotNull(
                    (selMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "选 ${selParams(it)}" },
                    ttMetrics.takeIf { it.isNotBlank() }?.let { "T ${ttParams(it)}" },
                    (unMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "套 ${unParams(it)}" }
                ).joinToString("\n")
                // 持仓/成本/现价/盈亏% 来自实仓；低吸/高抛/振幅% 来自 TPlanCache（今日做T计划）
                val plan = TPlanCache.pairFor(p.stockCode)
                val low = plan?.first; val high = plan?.second
                val cur = if (p.currentPrice > 0) p.currentPrice else (high ?: p.avgBuyPrice)
                val pnlPct = if (p.avgBuyPrice > 0) (cur - p.avgBuyPrice) / p.avgBuyPrice * 100 else 0.0
                val amp = if (low != null && high != null && high > low && cur > 0) (high - low) / cur * 100 else 0.0
                container.addView(overviewRow(name, p.stockCode, listOf(
                    ttCell,
                    "${p.quantity}", fmt2(p.avgBuyPrice), fmt2(cur),
                    "%.2f".format(pnlPct),
                    if (low != null) fmt2(low) else "—",
                    if (high != null) fmt2(high) else "—",
                    if (amp > 0) "%.1f".format(amp) else "—",
                    params, paramNote(params)
                )))
            }
        }
    }

    private fun overviewHeader(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1"))
            setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        HEAD_COLS.forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 10.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#333333"))
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i]), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
        }
        return row
    }

    /** 账户行：账户名(只数) + 成功率 + ⟳ 刷新（重跑本页信号/区间）。 */
    private fun accountHeader(label: String, count: Int, positions: List<RealPositionEntity>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FFF3E0")); setPadding(8, 8, 8, 8)
        }
        row.addView(TextView(requireContext()).apply {
            text = "$label　($count 只)"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        val rateTv = TextView(requireContext()).apply {
            text = "成功率 —"; textSize = 11f; setTextColor(Color.parseColor("#2E7D32")); setPadding(dp(4), 0, dp(4), 0)
        }
        row.addView(rateTv)
        row.addView(TextView(requireContext()).apply {
            text = "⟳"; textSize = 16f; setTextColor(Color.parseColor("#1565C0")); gravity = android.view.Gravity.CENTER
            setPadding(dp(8), 0, dp(2), 0); isClickable = true
            setOnClickListener { refresh() }
        })
        lifecycleScope.launch(Dispatchers.IO) {
            val (w, t) = accountWinRate(positions.map { it.stockCode })
            withContext(Dispatchers.Main) {
                rateTv.text = if (t > 0) "成功率 %.0f%%(%d/%d)".format(w * 100.0 / t, w, t) else "成功率 —"
            }
        }
        return row
    }

    private fun overviewRow(name: String, code: String, cells: List<String>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(2), dp(7), dp(2), dp(7))
            setBackgroundColor(Color.parseColor("#FFFFFF"))
        }
        // 账户(持仓)：名称 + 代码
        val c0 = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        c0.addView(TextView(requireContext()).apply {
            text = name; textSize = 11f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
        })
        c0.addView(TextView(requireContext()).apply {
            text = code; textSize = 9f; setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0)
        })
        row.addView(c0, LinearLayout.LayoutParams(px(W_DP[0]), LinearLayout.LayoutParams.WRAP_CONTENT))
        // 做T | 持仓 | 成本 | 现价 | 盈亏% | 低吸 | 高抛 | 振幅% | 参数 | 备注
        cells.forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = if (i >= 8) 10f else 10.5f
                setTextColor(Color.parseColor(if (i == 0) "#37474F" else "#263238"))
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
        }
        return row
    }

    // ── 成功率：该账户持仓票的历史做T记录（CLOSED）盈利占比 ──
    private suspend fun accountWinRate(codes: List<String>): Pair<Int, Int> {
        val db = StockDatabase.getInstance(requireContext())
        var win = 0; var total = 0
        for (c in codes) {
            val recs = runCatching { db.tTradeRecordDao().getByCode(c, 200) }.getOrDefault(emptyList())
            for (r in recs) if (r.status == "CLOSED") { total++; if (r.profit > 0) win++ }
        }
        return Pair(win, total)
    }

    private fun fmt2(v: Double): String = if (v.isNaN()) "-" else "%.2f".format(v)

    /** 备注列：把「参数」列翻译成大白话，方便理解。 */
    private fun paramNote(p: String): String {
        if (p.isBlank()) return "—"
        val out = ArrayList<String>()
        fun v(pat: String): String? = Regex(pat).find(p)?.groupValues?.getOrNull(1)
        v("VWAP≈([\\d.]+)")?.let { out.add("主力均价约$it（低吸参考）") }
        Regex("""BOLL([\d.]+)~([\d.]+)""").find(p)?.let {
            out.add("布林中轨${it.groupValues[1]}~上轨${it.groupValues[2]}（高抛参考）")
        }
        v("ATR([\\d.]+)%")?.let { out.add("日均波动约${it}%，用来算买卖区间") }
        v("量比([\\d.]+)")?.let { out.add("成交量约${it}倍于近期均量") }
        v("J=([\\d.]+)")?.let { j ->
            val jv = j.toDoubleOrNull()
            out.add(if (jv == null) "J=$j" else when {
                jv > 100 -> "J=$j 超买，偏高抛"
                jv < 0 -> "J=$j 超卖，偏低吸"
                else -> "J=$j 中性"
            })
        }
        v("套([\\d.]+)%")?.let { out.add("当前套牢约${it}%") }
        v("成本([\\d.]+)")?.let { out.add("持仓成本$it") }
        v("现([\\d.]+)")?.let { out.add("现价$it") }
        v("MA20=([\\d.]+)")?.let { out.add("20日线$it") }
        v("MA60=([\\d.]+)")?.let { out.add("60日线$it") }
        v("BIAS=([\\d.]+)")?.let { out.add("乖离$it") }
        v("主力([^\\s；、]+)")?.let { out.add("主力$it") }
        return if (out.isEmpty()) "—" else out.joinToString("；")
    }

    private fun dp(v: Int): Int = (resources.displayMetrics.density * 0.5f + v).toInt()
    private fun px(dp: Int): Int = (resources.displayMetrics.density * dp + 0.5f).toInt()

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }
}
