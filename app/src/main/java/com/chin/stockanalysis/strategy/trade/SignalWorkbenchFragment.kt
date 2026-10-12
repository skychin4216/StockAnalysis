package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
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
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.time.LocalDate

/**
 * 持仓信号视图（2026-10-12 重组）。
 * 原 5 个内部 tab（账户概览/选股信号/做T信号/解套信号/SSA）精简为 2 个：
 *   - 📋 账户概览：按四个持仓账户（apk 精选 / pc 精选 / ID1 / ID2）分组列示
 *     每只持仓的 操作(选股) / 做T / 解套 三类信号；
 *   - 📊 选股信号：选股低吸信号原文。
 * 做T信号 / 解套信号 已有独立「做T」「解套」圆形页，不再重复；
 * SSA 已上提为工作台顶层圆形按钮（与「信号」平级），此处不再内嵌。
 *
 * 数据源：APK 端读 Room 实时持仓（按 accountId 分组）+ 日线快照；
 *       信号来自 signal_selection / signal_ttrade / signal_unwind 三个 usecase。
 */
class SignalWorkbenchFragment : Fragment() {

    private lateinit var selTv: TextView
    private lateinit var overviewTable: LinearLayout
    private lateinit var signalTabs: List<View>
    private lateinit var signalTabViews: List<TextView>

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12, 12, 12, 12)
        }
        // 顶部 2 个可切换 tab：账户概览 / 选股信号（2026-10-12 精简）
        val tabBar = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#ECEFF1"))
        }
        val tabTitles = listOf("📋 账户概览", "📊 选股信号")
        val tabViews = mutableListOf<TextView>()
        tabTitles.forEachIndexed { idx, t ->
            val tv = TextView(requireContext()).apply {
                text = t; textSize = 12f; setTypeface(null, Typeface.BOLD)
                setPadding(dp(14), dp(10), dp(14), dp(10))
                setOnClickListener { switchSignalTab(idx) }
            }
            tabViews.add(tv); tabBar.addView(tv)
        }
        root.addView(tabBar)
        root.addView(TextView(requireContext()).apply {
            text = "（针对持仓股票 · 账户概览=按持仓账户分组列示 操作/做T/解套 信号）"; textSize = 10f
            setTextColor(Color.parseColor("#999999")); setPadding(0, 4, 0, 4)
        })
        overviewTable = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        val overviewScroll = ScrollView(requireContext()).apply { addView(overviewTable) }
        selTv = monoText()
        val selScroll = ScrollView(requireContext()).apply { addView(selTv) }
        signalTabs = listOf(overviewScroll, selScroll)
        signalTabViews = tabViews
        signalTabs.forEach { root.addView(it) }
        switchSignalTab(0)
        return root
    }

    private fun dp(v: Int): Int = (resources.displayMetrics.density * 0.5f + v).toInt()

    private fun switchSignalTab(idx: Int) {
        signalTabs.forEachIndexed { i, v -> v.visibility = if (i == idx) View.VISIBLE else View.GONE }
        signalTabViews.forEachIndexed { i, tv ->
            val sel = i == idx
            tv.setBackgroundColor(Color.parseColor(if (sel) "#1E88E5" else "#ECEFF1"))
            tv.setTextColor(Color.parseColor(if (sel) "#FFFFFF" else "#333333"))
        }
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        refresh()
    }

    private fun monoText(): TextView = TextView(requireContext()).apply {
        textSize = 12f; setTextColor(0xFF212121.toInt())
        setPadding(0, 4, 0, 8)
    }

    private fun refresh() {
        lifecycleScope.launch(Dispatchers.IO) {
            val sel = runOne("signal_selection")
            val tt = runOne("signal_ttrade")
            val un = runOne("signal_unwind")
            val byAccount = loadHoldingsByAccount()
            withContext(Dispatchers.Main) {
                selTv.text = if (sel.isEmpty()) "（无持仓或数据不足）" else sel.joinToString("\n")
                buildOverview(overviewTable, byAccount, sel, tt, un)
            }
        }
    }

    // ── 账户列表（与 HoldingsAccountsFragment 一致：main=apk精选 / quant_auto=pc精选 / 动态 IDx）──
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

    private fun parseSignals(lines: List<String>): LinkedHashMap<String, Pair<String, String>> {
        val map = LinkedHashMap<String, Pair<String, String>>()
        for (raw in lines) {
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("（")) continue
            val cm = Regex("""\(([a-z]{2}\d{6})\)""").find(line) ?: continue
            val code = cm.groupValues[1]
            val bare = code.replace(Regex("^[a-z]{2}"), "")
            val nm = Regex("""^(.+?)\(""").find(line)?.groupValues?.get(1)?.trim() ?: code
            val verdict = line.substringAfterLast("|").trim()
            map[bare] = nm to verdict
        }
        return map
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
            container.addView(accountHeader(accLabel, positions.size))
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
                val op = selMap[bare]?.second ?: "—"
                val ttVal = ttMap[bare]?.second ?: "—"
                val unVal = unMap[bare]?.second ?: "—"
                container.addView(overviewRow(listOf("$name(${p.stockCode})", op, ttVal, unVal)))
            }
        }
    }

    private fun overviewHeader(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1")); setPadding(4, 6, 4, 6)
        }
        listOf("账户(持仓)", "操作", "做T", "解套").forEach { t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 11f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#333333"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
        }
        return row
    }

    private fun accountHeader(label: String, count: Int): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#FFF3E0")); setPadding(8, 8, 8, 8)
        }
        row.addView(TextView(requireContext()).apply {
            text = "$label　($count 只)"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        return row
    }

    private fun overviewRow(cols: List<String>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; setPadding(4, 8, 4, 8)
            setBackgroundColor(Color.parseColor("#FFFFFF"))
        }
        cols.forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 11f
                setTextColor(Color.parseColor(if (i == 0) "#212121" else "#37474F"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
        }
        return row
    }

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }
}
