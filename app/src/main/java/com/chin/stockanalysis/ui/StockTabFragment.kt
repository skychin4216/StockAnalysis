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
 * 单行 4 个「叶子 Tab」，无任何内层嵌套：
 * - Tab 0：备选池（WatchlistUnifiedFragment，默认备选池视图）
 * - Tab 1：龙头（SectorLeaderMapFragment，真龙头打分）
 * - Tab 2：行业（SectorTabFragment type=2）
 * - Tab 3：概念（SectorTabFragment type=3）
 *
 * 相对早期版本的删减：
 * - 热门行情里的「指数 / 热力」删除（指数是看大盘不是选股；热力与行业/概念重叠）。
 * - 「策略库 + 扫描股票池 + 趋势图」迁入「工作台」。
 * - 「对照」（与雷达TOP10重复）与「热门新闻」移除。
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
            // 2026-12-17 用户口径：备选池 / 雷达 / 扫描 / 龙头 / 行业 / 概念
            tab.text = when (position) {
                0 -> "备选池"
                1 -> "📡雷达"
                2 -> "扫描"
                3 -> "龙头"
                4 -> "行业"
                5 -> "概念"
                else -> ""
            }
        }.attach()

        return root
    }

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
        override fun getItemCount() = 6

        override fun createFragment(position: Int): Fragment = when (position) {
            0 -> WatchlistUnifiedFragment()                       // 备选池（2026-11-19 置顶）
            1 -> com.chin.stockanalysis.strategy.trade.AmbushFragment()  // 雷达（原工作台）
            2 -> TrendChartTabFragment()                          // 扫描（原工作台技术扫描）
            3 -> SectorLeaderMapFragment.newInstance("行业龙头（打分）")
            4 -> SectorTabFragment.newInstance(2)                  // 行业
            5 -> SectorTabFragment.newInstance(3)                  // 概念
            else -> throw IllegalArgumentException("Unknown position: $position")
        }
    }
}
