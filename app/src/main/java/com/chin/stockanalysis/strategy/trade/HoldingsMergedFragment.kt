package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 合并「持仓」页（2026-10-22）：把原 持仓 / 做T / 解套 三个独立页面收敛为一个页，
 * 顶部 Tab 切换 4 个子视图，各自复用既有实现：
 *   0 账户概览 ← UnwindWorkbenchFragment 的「解套操作」表（隐藏其内联 [操作|信号] 切换条）
 *   1 做T信号  ← SignalWorkbenchFragment(signal_only, filter=tt)
 *   2 解套信号 ← SignalWorkbenchFragment(signal_only, filter=un)
 *   3 账户管理 ← SignalWorkbenchFragment(account_tab=manage，隐藏账户切换条；本页内「＋ 新增账户」已含新增功能)
 *
 * 2026-10-23：①Tab 文案收敛为 账户/做T/解套/账户管理（删独立「新增账户」Tab，新增功能并入账户管理页）；
 *            ②Tab 文字固定 11sp（tabTextAppearance=TabText_Small），保证短标签全部完整显示；
 *            ③做T信号(tab1)/解套信号(tab2) 支持未读角标（复用 UseCaseLoader 取 signal_lines 行数）。
 */
class HoldingsMergedFragment : Fragment(), WorkbenchRefreshable {

    private lateinit var tabLayout: TabLayout
    private lateinit var pager: ViewPager2
    private var defaultTab: Int = 0
    private val tabBadges = HashMap<Int, Int>()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        defaultTab = arguments?.getInt("default_tab", 0) ?: 0
        val root = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        tabLayout = TabLayout(ctx).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE)
            tabMode = TabLayout.MODE_FIXED
            elevation = 2f
        }
        root.addView(tabLayout)
        pager = ViewPager2(ctx).apply { id = View.generateViewId() }
        pager.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        root.addView(pager)
        pager.adapter = object : FragmentStateAdapter(this) {
            override fun getItemCount(): Int = TITLES.size
            override fun createFragment(position: Int): Fragment = makeFragment(position)
        }
        TabLayoutMediator(tabLayout, pager) { tab, position ->
            tab.text = TITLES[position]
        }.attach()
        tabLayout.addOnTabSelectedListener(object : TabLayout.OnTabSelectedListener {
            override fun onTabSelected(tab: TabLayout.Tab?) {
                // 查看即清角标（与原「点做T按钮清角标」行为一致）
                tab?.let { tabBadges[it.position] = 0; applyBadges() }
            }
            override fun onTabUnselected(tab: TabLayout.Tab?) {}
            override fun onTabReselected(tab: TabLayout.Tab?) {}
        })
        pager.post {
            pager.currentItem = defaultTab.coerceIn(0, TITLES.size - 1)
            applyTabTextSize()
        }
        applyBadges()
        refreshBadges()
        return root
    }

    private fun makeFragment(pos: Int): Fragment = when (pos) {
        0 -> UnwindWorkbenchFragment().apply {
            arguments = Bundle().apply { putBoolean("hide_toggle", true) }
        }
        1 -> SignalWorkbenchFragment().apply {
            arguments = Bundle().apply {
                putBoolean("signal_only", true)
                putString("signal_filter", "tt")
            }
        }
        2 -> SignalWorkbenchFragment().apply {
            arguments = Bundle().apply {
                putBoolean("signal_only", true)
                putString("signal_filter", "un")
            }
        }
        3 -> SignalWorkbenchFragment().apply {
            arguments = Bundle().apply {
                putString("account_tab", "manage")
                putBoolean("hide_account_toggle", true)
            }
        }
        else -> Fragment()
    }

    /** 由外部（模式栏 持仓 按钮 / 角标刷新）调用，定位到指定子页。 */
    fun selectTab(index: Int) {
        if (::pager.isInitialized) pager.currentItem = index.coerceIn(0, TITLES.size - 1)
    }

    /** 做T信号(tab1)/解套信号(tab2) 未读角标数（由 QuantWorkbenchFragment.refreshTTradeBadge 调用）。 */
    fun updateBadges(tt: Int, un: Int) {
        tabBadges[1] = tt
        tabBadges[2] = un
        applyBadges()
    }

    private fun applyBadges() {
        if (!::tabLayout.isInitialized) return
        for ((idx, count) in tabBadges) {
            val tab = tabLayout.getTabAt(idx) ?: continue
            val badge = tab.getOrCreateBadge()
            if (count <= 0) badge.isVisible = false
            else { badge.isVisible = true; badge.number = count }
        }
    }

    /** Tab 文案固定 11sp（tabTextAppearance 本版本为只读，故 attach 后递归设 TextView 字号）。 */
    private fun applyTabTextSize() {
        val indicator = tabLayout.getChildAt(0) as? ViewGroup ?: return
        for (i in 0 until indicator.childCount) {
            findTabTextView(indicator.getChildAt(i))?.textSize = 11f
        }
    }

    private fun findTabTextView(v: View?): TextView? {
        if (v == null) return null
        if (v is TextView) return v
        if (v is ViewGroup) {
            for (j in 0 until v.childCount) {
                val r = findTabTextView(v.getChildAt(j))
                if (r != null) return r
            }
        }
        return null
    }

    override fun onResume() {
        super.onResume()
        applyTabTextSize()
        refreshBadges()
    }

    private fun refreshBadges() {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val tt = runUsecaseLines("signal_ttrade").count { !it.startsWith("❌") }
                val un = runUsecaseLines("signal_unwind").count { !it.startsWith("❌") }
                withContext(Dispatchers.Main) { updateBadges(tt, un) }
            } catch (_: Exception) {
                // 计算失败不打扰 UI
            }
        }
    }

    private suspend fun runUsecaseLines(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString())
        (res.stageOutputs["signal_lines"] as? List<*>)?.filterIsInstance<String>() ?: emptyList()
    } catch (_: Exception) { emptyList() }

    override fun refreshWorkbench() {
        // 仅刷新当前可见子页（FragmentStateAdapter 只挂载相邻页，可见页即 resumed）
        childFragmentManager.fragments.forEach { f ->
            if (f is WorkbenchRefreshable && f.isResumed) f.refreshWorkbench()
        }
    }

    companion object {
        val TITLES = listOf("账户", "做T", "解套", "账户管理")
    }
}
