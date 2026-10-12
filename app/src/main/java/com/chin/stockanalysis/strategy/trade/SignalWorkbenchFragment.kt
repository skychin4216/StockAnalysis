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
 * 账户工作台（2026-10-12 重组，原「信号」）。
 * 仅保留「账户概览」：按四个持仓账户（apk 精选 / pc 精选 / ID1 / ID2）分组，
 * 每只持仓列示 操作(选股) / 做T / 解套 三类信号（无信号留空，不显示 ➖）。
 * 选股信号原文已并入「操作」列，不再单列；做T/解套 已有独立圆形页；
 * SSA 为工作台顶层圆形按钮（与「账户」平级）。
 *
 * 数据源：APK 端读 Room 实时持仓（按 accountId 分组）+ 日线快照；
 *       信号来自 signal_selection / signal_ttrade / signal_unwind 三个 usecase。
 */
class SignalWorkbenchFragment : Fragment() {

    private lateinit var overviewTable: LinearLayout

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(10, 10, 10, 10)
        }
        root.addView(TextView(requireContext()).apply {
            text = "📋 账户概览（按持仓账户分组 · 操作=选股信号 / 做T / 解套）"
            textSize = 10.5f; setTextColor(Color.parseColor("#999999")); setPadding(0, 0, 0, 6)
        })
        overviewTable = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        val overviewScroll = ScrollView(requireContext()).apply { addView(overviewTable) }
        root.addView(overviewScroll, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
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
            withContext(Dispatchers.Main) { buildOverview(overviewTable, byAccount, sel, tt, un) }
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

    // 列宽权重：账户(持仓)宽、操作/做T窄、解套适中 → 减小列间空隙
    private fun colWeight(i: Int): Float = when (i) {
        0 -> 2.2f; 1 -> 0.9f; 2 -> 0.9f; else -> 1.5f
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
                val op = selMap[bare]?.second ?: ""
                val ttVal = ttMap[bare]?.second ?: ""
                val unVal = unMap[bare]?.second ?: ""
                container.addView(overviewRow(listOf("$name(${p.stockCode})", op, ttVal, unVal)))
            }
        }
    }

    private fun overviewHeader(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1")); setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        listOf("账户(持仓)", "操作", "做T", "解套").forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 11f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#333333"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, colWeight(i))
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
            orientation = LinearLayout.HORIZONTAL; setPadding(dp(2), dp(7), dp(2), dp(7))
            setBackgroundColor(Color.parseColor("#FFFFFF"))
        }
        cols.forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 11f
                setTextColor(Color.parseColor(if (i == 0) "#212121" else "#37474F"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, colWeight(i))
            })
        }
        return row
    }

    private fun dp(v: Int): Int = (resources.displayMetrics.density * 0.5f + v).toInt()

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }
}
