package com.chin.stockanalysis.ui

import android.graphics.Color
import android.util.Log
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.*
import android.widget.LinearLayout.LayoutParams
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.strategy.data.CandidatePool
import com.chin.stockanalysis.common.StockDataService
import com.chin.stockanalysis.common.StockTableHelper
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 备选池 Fragment
 *
 * 显示 CandidatePool 中的股票列表，支持仅主板过滤。
 * 所有字段通过 StockDataService.enrich() 批量填充。
 */
class CandidatePoolFragment : Fragment() {

    private lateinit var container: LinearLayout
    private lateinit var refreshBtn: TextView
    private lateinit var countTv: TextView
    private lateinit var updateTimeTv: TextView
    private lateinit var mainBoardSwitch: Switch

    private var currentSnapshot: CandidatePool.PoolSnapshot? = null
    private var showOnlyMainBoard: Boolean
        get() = com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly
        set(v) { com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly = v }

    override fun onCreateView(
        inflater: LayoutInflater, containerView: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = false
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }

        val outer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            setPadding(16, 16, 16, 80)
        }
        root.addView(outer)

        // ── 标题栏 ──
        val headerRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        headerRow.addView(TextView(ctx).apply {
            text = "备选池"
            textSize = 18f
            setTextColor(Color.parseColor("#1A1A2E"))
            setTypeface(null, Typeface.BOLD)
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        })

        // 2026-12-08：池大小 300/500/800；2026-12-09 增加「不限」（0=全部，默认）
        val prefs0 = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
        val curMax = prefs0.getInt("pool_max_size", 0)
        val poolSpinner = android.widget.Spinner(ctx).apply {
            adapter = android.widget.ArrayAdapter(
                ctx, android.R.layout.simple_spinner_dropdown_item,
                listOf("300只", "500只", "800只", "不限")
            )
            setSelection(when (curMax) { 300 -> 0; 500 -> 1; 800 -> 2; else -> 3 })
            setPadding(4, 0, 8, 0)
            onItemSelectedListener = object : android.widget.AdapterView.OnItemSelectedListener {
                override fun onItemSelected(p0: android.widget.AdapterView<*>?, v: android.view.View?, pos: Int, id: Long) {
                    val n = when (pos) { 0 -> 300; 1 -> 500; 2 -> 800; else -> 0 }
                    if (n != prefs0.getInt("pool_max_size", 0)) {
                        prefs0.edit().putInt("pool_max_size", n).apply()
                        loadPool(true)
                    }
                }
                override fun onNothingSelected(p0: android.widget.AdapterView<*>?) {}
            }
        }
        headerRow.addView(poolSpinner)

        // 仅主板 Switch
        val switchRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        switchRow.addView(TextView(ctx).apply {
            text = "仅主板"
            textSize = 13f
            setTextColor(Color.parseColor("#333333"))
            setPadding(0, 0, 8, 0)
        })
        mainBoardSwitch = Switch(ctx)
        com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.bindMainBoardSwitch(mainBoardSwitch) { renderList() }
        switchRow.addView(mainBoardSwitch)
        headerRow.addView(switchRow)


        refreshBtn = TextView(ctx).apply {
            text = "刷新"
            textSize = 13f
            setTextColor(Color.parseColor("#1565C0"))
            setPadding(12, 6, 12, 6)
            setOnClickListener { loadPool(true) }
        }
        headerRow.addView(refreshBtn)
        outer.addView(headerRow)

        // ── 统计信息 ──
        val statsRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 8, 0, 12)
        }
        countTv = TextView(ctx).apply {
            text = "加载中..."
            textSize = 12f
            setTextColor(Color.parseColor("#666666"))
        }
        statsRow.addView(countTv)
        updateTimeTv = TextView(ctx).apply {
            text = ""
            textSize = 11f
            setTextColor(Color.parseColor("#AAAAAA"))
            setPadding(12, 0, 0, 0)
        }
        statsRow.addView(updateTimeTv)
        outer.addView(statsRow)

        outer.addView(TextView(ctx).apply {
            text = "核心龙头 + ETF热门板块 + 东方财富热门板块，去重后约100-200只主板股票"
            textSize = 11f
            setTextColor(Color.parseColor("#999999"))
            setPadding(0, 0, 0, 12)
        })

        container = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        outer.addView(container)

        loadPool(false)
        return root
    }

    private fun loadPool(forceRefresh: Boolean) {
        lifecycleScope.launch {
            refreshBtn.isEnabled = false; refreshBtn.text = "刷新中..."
            container.removeAllViews()
            try {
                val snapshot = withContext(Dispatchers.IO) {
                    CandidatePool.getPool(requireContext(), forceRefresh)
                }
                currentSnapshot = snapshot
                renderList()
            } catch (e: Exception) {
                container.addView(TextView(requireContext()).apply {
                    text = "加载失败: ${e.message}"
                    textSize = 14f; setTextColor(Color.parseColor("#E53935"))
                    setPadding(0, 20, 0, 20)
                })
            }
            refreshBtn.isEnabled = true; refreshBtn.text = "刷新"
        }
    }

    private fun renderList() {
        val snapshot = currentSnapshot ?: return
        val ctx = requireContext()
        container.removeAllViews()

        val allStocks = snapshot.stocks
        val filteredStocks = if (showOnlyMainBoard) {
            allStocks.filter { isMainBoard(it.code) }
        } else {
            allStocks
        }.sortedByDescending { it.changePct }

        val mainBoardCount = allStocks.count { isMainBoard(it.code) }
        val kcCyCount = allStocks.size - mainBoardCount
        countTv.text = "主板 ${mainBoardCount} 只 / 科创/创业 ${kcCyCount} 只"
        updateTimeTv.text = "更新: ${snapshot.updateTime}"

        if (filteredStocks.isEmpty()) {
            container.addView(TextView(ctx).apply {
                text = "暂无数据"; textSize = 14f
                setTextColor(Color.parseColor("#999999"))
                gravity = Gravity.CENTER; setPadding(0, 48, 0, 48)
            })
            return
        }

        // 异步填充完整数据
        lifecycleScope.launch {
            try {
                val codes = filteredStocks.map { it.code }
                // 2026-12-08：先算异动标记（名称黄+❗），再渲染表格
                try {
                    com.chin.stockanalysis.strategy.data.AbnormalFlag.load(ctx, codes)
                } catch (_: Exception) { }
                val items = StockDataService.enrich(ctx, codes)
                withContext(Dispatchers.Main) {
                    container.removeAllViews()
                    container.addView(
                        StockTableHelper.createDynamicTable(
                            context = ctx,
                            columns = StockTableHelper.extendedColumns(),
                            items = items,
                            onItemClick = { item ->
                                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                                    this@CandidatePoolFragment,
                                    item.code, item.name,
                                    item.price, item.changePct, item.sector
                                )
                            },
                            onClearAll = {
                                currentSnapshot = currentSnapshot?.let { it.copy(stocks = emptyList()) }
                                val prefs = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
                                prefs.edit().remove("pool_codes").apply()
                                renderList()
                            },
                            onDelete = { deleted ->
                                currentSnapshot = currentSnapshot?.let { snapshot ->
                                    snapshot.copy(stocks = snapshot.stocks.filter { it.code != deleted.code })
                                }
                                val prefs = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
                                val codes = (prefs.getStringSet("pool_codes", emptySet()) ?: emptySet()).toMutableSet()
                                codes.remove(deleted.code)
                                prefs.edit().putStringSet("pool_codes", codes).apply()
                                renderList()
                            }
                        )
                    )
                }
            } catch (e: Exception) {
                Log.e("CandidatePool", "渲染失败", e)
                withContext(Dispatchers.Main) { /* show empty */ }
            }
        }
    }

    private fun isMainBoard(code: String): Boolean {
        // 2026-12-13：统一走 BoardUtils（旧 sh6/sz0/sz2 会放过 sz200 B 股、误杀裸码 600519）
        return com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)
    }
}