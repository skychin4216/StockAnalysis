package com.chin.stockanalysis.ui

import android.graphics.Color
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
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.Companion.globalIndices
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.Companion.startPoolScheduler
import com.chin.stockanalysis.stock.database.ChinaMarketTradingHours as A股TradingHours
import com.chin.stockanalysis.stock.database.StockDataCenter
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator
import kotlinx.coroutines.*

class MarketHotFragment : Fragment() {

    private lateinit var viewPager: ViewPager2
    private lateinit var tabLayout: TabLayout
    private lateinit var indexRow: LinearLayout
    private lateinit var marketStatusBar: LinearLayout
    private lateinit var marketStatusTv: TextView
    private var refreshJob: Job? = null
    private var cachedIndices: List<EastMoneyHotSectorSource.GlobalIndex> = emptyList()
    private var lastIndexFetchTime: Long = 0L   // 上次拉取时间戳

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }
        tabLayout = TabLayout(requireContext()).apply {
            // 2026-11-05 UI 重排：固定 4 个 Tab（行业/概念/指数/龙头），MODE_FIXED 均分铺满，
            // 不再 SCROLLABLE 横向挤（4 个短词完全可以均分，滑动手感也没了）
            tabMode = TabLayout.MODE_FIXED
            tabGravity = TabLayout.GRAVITY_FILL
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#8A94A6"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE)
            setPadding(0, 0, 0, 0)
        }
        root.addView(tabLayout, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))

        // ── 指数条 + 市场状态**合并成一行**（原先是两条：指数行 + 黄色状态条，白占一屏高度）──
        val headerRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(8, 2, 8, 3)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
        }
        marketStatusTv = TextView(requireContext()).apply {
            text = buildStatusLine()
            textSize = 9f; setTextColor(Color.parseColor("#E65100"))
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(0, 0, 8, 0)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
        }
        headerRow.addView(marketStatusTv)
        indexRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
        }
        headerRow.addView(HorizontalScrollView(requireContext()).apply {
            isHorizontalScrollBarEnabled = false
            addView(indexRow)
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        })
        marketStatusBar = headerRow
        root.addView(headerRow)

        viewPager = ViewPager2(requireContext()).apply {
            adapter = SectorTabAdapter(this@MarketHotFragment)
            offscreenPageLimit = 2
        }
        root.addView(viewPager, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))
        TabLayoutMediator(tabLayout, viewPager) { tab, pos ->
            // 2026-11-06 用户反馈「热力图还没有实现，以前实现过后来改坏了」：
            //   代码一直完整，是 2026-10-25 把入口从本页迁到「股票 → K线趋势」后**找不到**了。
            //   资金流是主线板块判定的核心输入，这里恢复一个明确入口（K线趋势页仍保留）。
            tab.text = when(pos) {
                0 -> "行业"; 1 -> "概念"; 2 -> "指数"; 3 -> "龙头"; 4 -> "🔥热力"
                else -> ""
            }
        }.attach()

        startPoolScheduler(lifecycleScope)
        startAutoRefresh()
        return root
    }

    private class SectorTabAdapter(f: Fragment) : FragmentStateAdapter(f) {
        override fun getItemCount() = 5      // 2026-11-06：热力图 Tab 恢复（与 K线趋势 页并存）
        override fun createFragment(pos: Int) = when(pos) {
            0 -> SectorTabFragment.newInstance(2)
            1 -> SectorTabFragment.newInstance(3)
            2 -> SectorTabFragment.newInstance(1)
            3 -> SectorLeaderMapFragment.newInstance("行业龙头（打分）")
            4 -> SectorFlowHeatmapFragment()
            else -> SectorTabFragment.newInstance(2)
        }
    }

    private fun startAutoRefresh() {
        refreshJob = lifecycleScope.launch {
            updateIndexRowFromCache()
            updateMarketStatusBar()
            while (isActive) {
                // A股交易中用标准间隔（约3s），其他情况1分钟刷新一次UI
                // (pool scheduler 已在后台每1分钟更新 globalIndices 缓存)
                val interval = if (A股TradingHours.a股是否交易中()) A股TradingHours.获取刷新间隔() else 60_000L
                delay(interval)
                if (isActive) {
                    updateIndexRowFromCache()
                    updateMarketStatusBar()
                }
            }
        }
    }

    /** 更新市场状态栏（只显示A股状态，不重复显示美股状态） */
    private fun updateMarketStatusBar() {
        lifecycleScope.launch(Dispatchers.Main) {
            marketStatusTv.text = buildStatusLine()
        }
    }

    override fun onDestroyView() { super.onDestroyView(); refreshJob?.cancel() }

    private fun updateIndexRowFromCache() {
        val now = System.currentTimeMillis()
        val latest = globalIndices
        val useData = if (latest.isNotEmpty()) {
            cachedIndices = latest; lastIndexFetchTime = now; latest
        } else if (cachedIndices.isNotEmpty()) {
            cachedIndices
        } else {
            emptyList()
        }
        lifecycleScope.launch(Dispatchers.Main) {
            marketStatusTv.text = buildStatusLine()
            updateIndexRow(useData)
        }
    }

    /** 紧凑状态行：{状态} {HH:mm:ss}（2026-11-05：原两条栏合并成一行，去掉日期省宽度） */
    private fun buildStatusLine(): String {
        val statusText = when (A股TradingHours.a股状态()) {
            A股TradingHours.MarketStatus.交易中 -> "交易中"
            A股TradingHours.MarketStatus.已收盘 -> "已收盘"
            A股TradingHours.MarketStatus.未开盘 -> "未开盘"
            else -> "休市"
        }
        val ts = if (lastIndexFetchTime > 0) lastIndexFetchTime else System.currentTimeMillis()
        val fmt = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault())
        return "$statusText ${fmt.format(java.util.Date(ts))}"
    }

    private fun updateIndexRow(indices: List<EastMoneyHotSectorSource.GlobalIndex>) {
        if (!isAdded) return
        indexRow.removeAllViews()
        if (indices.isEmpty()) {
            indexRow.addView(TextView(requireContext()).apply{text="更新中...";textSize=10f;setTextColor(Color.parseColor("#999999"));setPadding(4,4,4,4)})
            return
        }
        for (idx in indices) {
            val card = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER; setPadding(8, 1, 8, 1)
                setBackgroundColor(Color.parseColor("#F8F9FC"))
                layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
                    .apply { setMargins(2, 0, 2, 0) }
            }
            card.addView(TextView(requireContext()).apply{text=idx.name;textSize=9f;setTextColor(Color.parseColor("#8A94A6"))})
            card.addView(TextView(requireContext()).apply{text=String.format("%.0f",idx.price);textSize=12f;setTextColor(Color.parseColor("#1A1A2E"));setTypeface(null,Typeface.BOLD)})
            card.addView(TextView(requireContext()).apply{
                val sign=if(idx.changePercent>=0) "+" else ""
                text="$sign${"%.2f".format(idx.changePercent)}%";textSize=10f
                setTextColor(if(idx.changePercent>=0)Color.parseColor("#E53935") else Color.parseColor("#43A047"))
            })
            // 所有指数卡片点击 → 可查看对应板块
            if (idx.code.isNotEmpty()) {
                card.setOnClickListener {
                    if (idx.name == "ETF") {
                        val d = SectorDetailFragment.newInstance("ETF", "")
                        activity?.supportFragmentManager?.beginTransaction()?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit()
                    } else {
                        // 其他指数也跳转到对应板块
                        val d = SectorDetailFragment.newInstance(idx.name, idx.code)
                        activity?.supportFragmentManager?.beginTransaction()?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit()
                    }
                }
            }
            indexRow.addView(card)
        }
    }
}