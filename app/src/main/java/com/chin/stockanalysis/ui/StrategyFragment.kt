package com.chin.stockanalysis.ui

import android.graphics.Color
import android.os.Bundle
import android.util.Log
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 工作台栏目（2026-11-08 UI 重构）
 *
 * 底栏「策略」→「工作台」，集中「执行/监控 + 技术工具」：
 * - Tab 0：工作台（QuantWorkbenchFragment）— 选股(短/中/长/基金) / 持仓 / 统计 / 回溯 / 通知
 * - Tab 1：📡雷达（AmbushFragment）— 雷达TOP10 + 抄底/ETF/高息/因子/指标
 * - Tab 2：策略库（StrategyListFragment）
 * - Tab 3：技术扫描（TrendChartTabFragment）— 扫描股票池 + 趋势图（原 K线趋势 迁移至此）
 */
class StrategyFragment : Fragment() {

    private lateinit var viewPager: ViewPager2
    private lateinit var tabLayout: TabLayout

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }

        tabLayout = TabLayout(ctx).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE)
            elevation = 2f
            tabMode = TabLayout.MODE_FIXED
        }
        root.addView(tabLayout)

        viewPager = ViewPager2(ctx).apply {
            adapter = StrategyTabAdapter(this@StrategyFragment)
            offscreenPageLimit = 1
        }
        root.addView(viewPager, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        // 监听跨 Tab 指令
        observeCommands()
        // 2026-10-12：通知点击切换工作台子 tab（MainActivity 已写入 pendingTradeMode 兜底）
        CrossTabBus.pendingTradeMode?.let { m ->
            CrossTabBus.pendingTradeMode = null
            applyTradeMode(m)
        }

        // 2026-12-17 用户定稿：工作台内改为 4 个并列一级 Tab
        //   选股 / 统计 / 行情 / 策略库（持仓已独立底栏、通知已移入持仓页、回测隐藏）
        // 每 Tab 挂独立 Fragment，不用 setViewMode 内联切换。
        TabLayoutMediator(tabLayout, viewPager) { tab, position ->
            tab.text = when (position) {
                0 -> "选股"
                1 -> "统计"
                2 -> "行情"
                3 -> "AI"          // 2026-12-17：AI 全屏分析页加回工作台
                4 -> "策略库"
                else -> ""
            }
        }.attach()

        // MODE_FIXED 下每个 tab 平均分配屏幕宽度；清除默认最小宽度与内边距，避免挤压不均
        for (i in 0 until tabLayout.tabCount) {
            tabLayout.getTabAt(i)?.view?.let { tabView ->
                tabView.minimumWidth = 0
                tabView.setPadding(0, 0, 0, 0)
                (tabView.layoutParams as? ViewGroup.MarginLayoutParams)?.setMargins(0, 0, 0, 0)
            }
        }

        // 切换 tab 时自动刷新持仓/结果
        viewPager.registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
            override fun onPageSelected(position: Int) {
                super.onPageSelected(position)
                childFragmentManager.executePendingTransactions()
                val frag = childFragmentManager.findFragmentByTag("f$position")
                when {
                    frag is com.chin.stockanalysis.strategy.trade.QuantFragmentBase -> frag.refreshPositions()
                    frag is com.chin.stockanalysis.strategy.trade.QuantWorkbenchFragment -> frag.refreshAll()
                }
            }
        })

        return root
    }

    // 2026-12-17：技术扫描已移到股池页，个股详情页联动改走
    // MainActivity.navigateToTrendPattern() → StockTabFragment.openTrendPattern()。

    private fun observeCommands() {
        lifecycleScope.launch(Dispatchers.IO) {
            CrossTabBus.commandFlow.collect { cmd ->
                Log.i("StrategyFragment", "📢 收到指令: ${cmd.action}")
                when (cmd.action) {
                    "EXECUTE_SIMULATE_TRADE" -> {
                        withContext(Dispatchers.Main) {
                            viewPager.setCurrentItem(0, true)  // Tab 0 = 工作台
                            runOnWorkbench("EXECUTE_SIMULATE_TRADE", null, null)
                        }
                    }
                    "RUN_PIPELINE" -> {
                        withContext(Dispatchers.Main) {
                            viewPager.setCurrentItem(0, true)
                            runOnWorkbench("RUN_PIPELINE", null, null)
                        }
                    }
                    "SWITCH_TO_STRATEGY_TAB" -> {
                        withContext(Dispatchers.Main) {
                            (activity as? MainActivity)?.switchToStrategyTab()
                        }
                    }
                    "SWITCH_PERIOD_TAB" -> {
                        withContext(Dispatchers.Main) {
                            val period = cmd.extraParams["period"]?.toIntOrNull()
                            if (period == null || period !in 0..3) {
                                Log.w("StrategyFragment", "无效周期指令: ${cmd.extraParams}")
                                return@withContext
                            }
                            viewPager.setCurrentItem(0, true)
                            runOnWorkbench("SWITCH_PERIOD_TAB", period, cmd.extraParams["op"] ?: "refresh")
                        }
                    }
                    "SWITCH_TRADE_MODE" -> {
                        val m = cmd.extraParams["mode"]?.toIntOrNull() ?: CrossTabBus.pendingTradeMode
                        if (m != null && m in 0..6) withContext(Dispatchers.Main) { applyTradeMode(m) }
                    }
                }
            }
        }
    }

    /** 切换到「工作台」并等待其就绪后转发指令（每 150ms 重试，最长约 1.8s）。 */
    private fun runOnWorkbench(action: String, period: Int?, op: String?, attempt: Int = 0) {
        childFragmentManager.executePendingTransactions()
        val frag = childFragmentManager.findFragmentByTag("f0")
            as? com.chin.stockanalysis.strategy.trade.QuantWorkbenchFragment
        if (frag != null) {
            frag.handleExternalCommand(action, period, op)
            return
        }
        if (attempt >= 12) {
            Log.w("StrategyFragment", "工作台模块未就绪($action)")
            Toast.makeText(requireContext(), "工作台模块未就绪，请稍后重试", Toast.LENGTH_SHORT).show()
            return
        }
        viewPager.postDelayed({ runOnWorkbench(action, period, op, attempt + 1) }, 150L)
    }

    /** 2026-12-17：深链 mode → 新并列 Tab。
     *  0选股→Tab0 / 5统计→Tab1 / 14行情→Tab2 / 其余(1做T/2解套/6持仓/7通知/3回测)→对应页。 */
    private fun applyTradeMode(mode: Int) {
        val tab = when (mode) {
            5 -> 1                        // 统计
            14 -> 2                       // 行情
            else -> 0                     // 选股及其余旧 mode（持仓/通知/回测走各自入口）
        }
        viewPager.setCurrentItem(tab, false)
    }

    private class StrategyTabAdapter(fragment: Fragment) : FragmentStateAdapter(fragment) {
        // 2026-12-17：选股/统计/行情/策略库 4 个并列一级 Tab。
        // 统计/行情用独立 Fragment（StrategyImportFragment.statsOnly / MarketOverviewFragment），
        // 选股用 QuantWorkbenchFragment（隐藏其顶部 chip 行，避免与本层 Tab 重复）。
        override fun getItemCount() = 5

        override fun createFragment(position: Int): Fragment {
            return when (position) {
                0 -> com.chin.stockanalysis.strategy.trade.QuantWorkbenchFragment().apply {
                    arguments = Bundle().apply { putBoolean("hide_top_chips", true) }
                }
                1 -> com.chin.stockanalysis.ui.StrategyImportFragment().apply {
                    arguments = Bundle().apply { putBoolean("statsOnly", true) }
                }
                2 -> com.chin.stockanalysis.strategy.trade.MarketOverviewFragment()
                3 -> AIAnalysisFragment()   // 2026-12-17：AI 全屏分析页（root MATCH_PARENT）
                4 -> StrategyListFragment()
                else -> throw IllegalStateException("Unknown position: $position")
            }
        }
    }
}
