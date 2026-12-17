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
 * ## 板块容器（2026-12-17）：股池「行业」「概念」合并为一个入口
 *
 * 行业/概念本是同一个 `SectorTabFragment` 跑不同 type（2=行业 / 3=概念），UI 零差异、
 * 但数据源不同（东财 t:2 vs t:3），不能删数据。这里只在股池层合并入口为二级 Tab，
 * **不碰 SectorTabFragment 共享类**（热门行情页 MarketHotFragment 仍独立用行业/概念/指数）。
 */
class SectorBoardFragment : Fragment() {

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT)
        }
        val tabs = TabLayout(ctx).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE)
            elevation = 2f
            tabMode = TabLayout.MODE_FIXED
        }
        root.addView(tabs)
        val pager = ViewPager2(ctx).apply {
            adapter = BoardAdapter(this@SectorBoardFragment)
            offscreenPageLimit = 1
            isUserInputEnabled = true
        }
        root.addView(pager, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        TabLayoutMediator(tabs, pager) { tab, pos ->
            tab.text = if (pos == 0) "行业" else "概念"
        }.attach()
        return root
    }

    private class BoardAdapter(fragment: Fragment) : FragmentStateAdapter(fragment) {
        override fun getItemCount() = 2
        override fun createFragment(position: Int): Fragment =
            SectorTabFragment.newInstance(if (position == 0) 2 else 3)
    }
}
