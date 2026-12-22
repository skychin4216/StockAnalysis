package com.chin.stockanalysis.ui

import android.graphics.Color
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import androidx.fragment.app.Fragment
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator

/**
 * ## 选股栏目（2026-11-08 最终版：2 层）
 *
 * 2026-12-21 合并 dev 导航重构 + maosheng 独有页面：
 * - Tab 0：备选池（WatchlistUnifiedFragment，默认备选池视图）
 * - Tab 1：📡雷达（AmbushFragment，原工作台）
 * - Tab 2：扫描（TrendChartTabFragment，原工作台技术扫描）
 * - Tab 3：龙头（SectorLeaderMapFragment，真龙头打分）
 * - Tab 4：板块（SectorTabFragment type=2，行业/概念合并）
 * - Tab 5：指标回测（IndicatorBacktestFragment，maosheng 线保留）
 * - Tab 6：SSA 奇异谱分析（SsaAnalysisFragment，maosheng 线保留）
 *
 * dev 侧删减（保留口径）：热门行情里的「指数 / 热力」删除；「策略库 + 扫描股票池 + 趋势图」迁入「工作台」；
 * 「对照」与「热门新闻」移除。maosheng 线的指标回测 / SSA 页无等价实现，故补在末尾两个 Tab。
 */
class StockTabFragment : Fragment() {

    private lateinit var viewPager: ViewPager2

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }

        val tabLayout = TabLayout(ctx).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE)
            elevation = 2f
            // 2026-12-17：雷达/技术扫描从工作台移入 → 6 个 Tab，改可滚动避免挤压
            tabMode = TabLayout.MODE_SCROLLABLE
            isTabIndicatorFullWidth = false
        }
        root.addView(tabLayout)

        viewPager = ViewPager2(ctx).apply {
            adapter = Adapter(this@StockTabFragment)
            offscreenPageLimit = 1
            // 只点 Tab 切换，避免与内层列表的横滑/长按手势冲突
            isUserInputEnabled = false
        }
        root.addView(viewPager, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        TabLayoutMediator(tabLayout, viewPager) { tab, position ->
            // 2026-12-17 用户口径：备选池 / 雷达 / 扫描 / 龙头 / 板块（行业+概念合并）；
            // 2026-12-21 合并 maosheng 线：末尾补回「指标回测」「SSA」两个独有页面
            val label = when (position) {
                0 -> "备选池"
                1 -> "📡雷达"
                2 -> "扫描"
                3 -> "龙头"
                4 -> "板块"
                5 -> "指标回测"
                6 -> "SSA"
                else -> ""
            }
            // 2026-10-09：6 个页签，用自定义 11sp 粗体视图，保证窄屏一屏全部可见
            tab.customView = android.widget.TextView(ctx).apply {
                text = label
                textSize = 11f
                gravity = android.view.Gravity.CENTER
                maxLines = 1
                setPadding(dp6(ctx), dp3(ctx), dp6(ctx), dp3(ctx))
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setTextColor(if (position == 0) Color.parseColor("#E65100") else Color.parseColor("#999999"))
            }
        }.attach()

        tabLayout.addOnTabSelectedListener(object : TabLayout.OnTabSelectedListener {
            override fun onTabSelected(tab: TabLayout.Tab) {
                (tab.customView as? android.widget.TextView)
                    ?.setTextColor(Color.parseColor("#E65100"))
            }
            override fun onTabUnselected(tab: TabLayout.Tab) {
                (tab.customView as? android.widget.TextView)
                    ?.setTextColor(Color.parseColor("#999999"))
            }
            override fun onTabReselected(tab: TabLayout.Tab) = Unit
        })

        return root
    }

    private fun dp6(c: android.content.Context): Int =
        (6 * c.resources.displayMetrics.density + 0.5f).toInt()
    private fun dp3(c: android.content.Context): Int =
        (3 * c.resources.displayMetrics.density + 0.5f).toInt()

    /** 切到「备选池」（2026-11-19 起为 Tab 0） */
    fun switchToWatchlist() {
        viewPager.setCurrentItem(0, false)
    }

    /** 切到「备选池」并落到 AI 精选并入的备选池视图 */
    fun switchToInstitutional() {
        viewPager.setCurrentItem(0, false)
        viewPager.postDelayed({ getWatchlistFragment()?.switchToInstitutionalMode() }, 300)
    }

    /** 获取候选池 Fragment（遍历 childFragmentManager，避免依赖 ViewPager2 内部 tag） */
    fun getWatchlistFragment(): WatchlistUnifiedFragment? =
        childFragmentManager.fragments.firstOrNull { it is WatchlistUnifiedFragment } as? WatchlistUnifiedFragment

    /** 2026-12-17：切到「扫描」Tab 并聚焦指定股票（个股详情页联动入口） */
    fun openTrendPattern(stockCode: String, stockName: String) {
        viewPager.setCurrentItem(2, false)
        viewPager.postDelayed({
            val tf = childFragmentManager.fragments
                .firstOrNull { it is TrendChartTabFragment } as? TrendChartTabFragment
            tf?.focusStockOnTrend(stockCode, stockName)
        }, 350)
    }

    private class Adapter(fragment: Fragment) : FragmentStateAdapter(fragment) {
        override fun getItemCount() = 7

        override fun createFragment(position: Int): Fragment = when (position) {
            0 -> WatchlistUnifiedFragment()                       // 备选池（2026-11-19 置顶）
            1 -> com.chin.stockanalysis.strategy.trade.AmbushFragment()  // 雷达（原工作台）
            2 -> TrendChartTabFragment()                          // 扫描（原工作台技术扫描）
            3 -> SectorLeaderMapFragment.newInstance("行业龙头（打分）")
            // 2026-12-17：板块直接=行业页（行业/概念内容重复，删除概念二级切换，内容上移）
            4 -> SectorTabFragment.newInstance(2)
            // 2026-12-21：maosheng 线独有页面
            5 -> IndicatorBacktestFragment()
            6 -> SsaAnalysisFragment()
            else -> throw IllegalArgumentException("Unknown position: $position")
        }
    }
}
