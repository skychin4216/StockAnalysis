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

        TabLayoutMediator(tabLayout, viewPager) { tab, position ->
            tab.text = when (position) {
                0 -> "工作台"
                1 -> "📡雷达"
                2 -> "策略库"
                3 -> "技术扫描"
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

    /** 切到「技术扫描」并把指定股票聚焦（个股详情页联动入口） */
    fun openTrendPattern(stockCode: String, stockName: String) {
        viewPager.setCurrentItem(3, false)
        viewPager.postDelayed({
            val tf = childFragmentManager.findFragmentByTag("f3") as? TrendChartTabFragment
            if (tf != null) {
                tf.focusStockOnTrend(stockCode, stockName)
            } else {
                viewPager.postDelayed({
                    (childFragmentManager.findFragmentByTag("f3") as? TrendChartTabFragment)
                        ?.focusStockOnTrend(stockCode, stockName)
                }, 400)
            }
        }, 300)
    }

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

    /** 切到「工作台」并切换其顶部视图模式（0选股/1做T/2解套/3回测/5统计/6持仓/7通知） */
    private fun applyTradeMode(mode: Int) {
        viewPager.setCurrentItem(0, false)
        runOnWorkbench("SWITCH_TRADE_MODE", mode, null)
    }

    private class StrategyTabAdapter(fragment: Fragment) : FragmentStateAdapter(fragment) {
        override fun getItemCount() = 4

        override fun createFragment(position: Int): Fragment {
            return when (position) {
                0 -> com.chin.stockanalysis.strategy.trade.QuantWorkbenchFragment()
                1 -> com.chin.stockanalysis.strategy.trade.AmbushFragment()
                2 -> StrategyListFragment()
                3 -> TrendChartTabFragment()
                else -> throw IllegalStateException("Unknown position: $position")
            }
        }
    }
}
