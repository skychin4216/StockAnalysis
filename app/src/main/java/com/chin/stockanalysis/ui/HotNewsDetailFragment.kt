package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.*
import android.widget.*
import android.widget.LinearLayout.LayoutParams
import com.google.android.material.bottomsheet.BottomSheetDialogFragment
import com.chin.stockanalysis.news.NewsFactorEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.StockDataCenter
import com.chin.stockanalysis.stock.data.sources.SectorSubDivision
import kotlinx.coroutines.*
import androidx.lifecycle.lifecycleScope

/**
 * ## 热点新闻详情 (BottomSheet) v2.0 — 可点击交互版
 *
 * - 板块标签可点击 → 板块详情页
 * - 个股可点击 → StockDetailFragment（AI分析+类似个股）
 * - 相似板块 + 关联股票一键导航
 * - 标签可点击 → StockDataCenter 拼音搜索
 */
class HotNewsDetailFragment : BottomSheetDialogFragment() {

    var newsItem: NewsFactorEntity? = null
    var openStockTab: Boolean = false

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 32, 24, 48)
            setBackgroundColor(Color.WHITE)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
        }
        val n = newsItem ?: return root
        val grade = com.chin.stockanalysis.news.NewsGrade.of(n)

        // 标题行
        val titleRow = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(0, 0, 0, 16) }
        titleRow.addView(TextView(ctx).apply {
            text = if (n.sentiment > 0) "📈" else if (n.sentiment < 0) "📉" else "➖"
            textSize = 24f; layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = 8 }
        })
        // 2026-12-13：消息等级徽标（S/A/B/C，判据见 NewsGrade）
        titleRow.addView(TextView(ctx).apply {
            text = grade.level; textSize = 13f; setTextColor(Color.WHITE)
            setTypeface(null, Typeface.BOLD)
            setBackground(rounded(grade.color, 4))
            setPadding(10, 2, 10, 2)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = 8 }
        })
        titleRow.addView(TextView(ctx).apply {
            text = n.title; textSize = 18f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD)
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        })
        root.addView(titleRow)

        // 日期 + 可点击板块
        val metaRow = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, 0, 0, 12) }
        metaRow.addView(TextView(ctx).apply { text = "🕐 ${n.newsDate}"; textSize = 12f; setTextColor(Color.parseColor("#888888")) })
        if (n.sector.isNotBlank()) {
            val chip = TextView(ctx).apply {
                text = "  🏷 ${n.sector}"; textSize = 12f; setTextColor(Color.parseColor("#1565C0")); setTypeface(null, Typeface.BOLD); setPadding(4, 2, 4, 2)
                setOnClickListener {
                    val d = SectorDetailFragment.newInstance(n.sector, "")
                    activity?.supportFragmentManager?.beginTransaction()?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit(); dismiss()
                }
            }; metaRow.addView(chip)
        }
        val sc = if (n.sentiment > 0) Color.parseColor("#2E7D32") else Color.parseColor("#E53935")
        metaRow.addView(TextView(ctx).apply { text = "  ${if (n.sentiment > 0) "利好" else "利空"} (${n.impactStrength})"; textSize = 12f; setTextColor(sc); setTypeface(null, Typeface.BOLD) })
        metaRow.addView(TextView(ctx).apply {
            text = "  ｜ ${grade.level}级·${grade.label} ${grade.score}分"
            textSize = 12f; setTextColor(grade.color); setTypeface(null, Typeface.BOLD)
        })
        root.addView(metaRow)

        // 等级依据（一句话，用户不必猜「为什么是 S」）
        root.addView(TextView(ctx).apply {
            text = "🎯 分级依据：" + grade.reason
            textSize = 11f; setTextColor(Color.parseColor("#888888"))
            setPadding(0, 0, 0, 10)
        })

        root.addView(View(ctx).apply { setBackgroundColor(Color.parseColor("#EEEEEE")); layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, 2).apply { bottomMargin = 12 } })

        // 内容
        root.addView(TextView(ctx).apply { text = "📰 详细内容:"; textSize = 14f; setTextColor(Color.parseColor("#333333")); setTypeface(null, Typeface.BOLD); setPadding(0, 0, 0, 4) })
        root.addView(TextView(ctx).apply { text = n.content.ifBlank { "暂无详细内容" }; textSize = 14f; setTextColor(Color.parseColor("#444444")); setPadding(0, 0, 0, 12) })

        // 可点击标签行
        if (n.tags.isNotBlank()) {
            root.addView(TextView(ctx).apply { text = "🏷 标签: "; textSize = 12f; setTextColor(Color.parseColor("#666666")); setPadding(0, 0, 0, 4) })
            val tagsRow = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, 0, 0, 12) }
            for (tag in n.tags.split(",").map { it.trim() }.filter { it.isNotBlank() }.take(8)) {
                val tc = TextView(ctx).apply {
                    text = tag; textSize = 10f; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#1565C0")); setPadding(8, 3, 8, 3)
                    (layoutParams as? LayoutParams)?.setMargins(0, 0, 6, 0)
                    setOnClickListener {
                        lifecycleScope.launch {
                            val stocks = StockDataCenter.searchStocks(tag)
                            if (stocks.isNotEmpty()) {
                                val (code, name) = stocks.first()
                                StockDetailNavigator.navigateFromFragment(this@HotNewsDetailFragment, code, name, sectorName = tag)
                                dismiss()
                            } else {
                                val sectors = StockDataCenter.searchSectors(tag)
                                if (sectors.isNotEmpty()) {
                                    val d = SectorDetailFragment.newInstance(sectors.first(), "")
                                    activity?.supportFragmentManager?.beginTransaction()?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit(); dismiss()
                                } else Toast.makeText(ctx, "未找到匹配: $tag", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                }; tagsRow.addView(tc)
            }; root.addView(tagsRow)
        }

        root.addView(View(ctx).apply { setBackgroundColor(Color.parseColor("#EEEEEE")); layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, 2).apply { topMargin = 4; bottomMargin = 12 } })

        // 关联股票标题
        root.addView(TextView(ctx).apply { text = "📊 关联股票 + 相似板块（点击查看详情+AI分析）"; textSize = 15f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD); setPadding(0, 0, 0, 8) })

        val container = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(0, 0, 0, 8) }
        val loadingTv = TextView(ctx).apply { text = "  ⏳ 正在匹配..."; textSize = 12f; setTextColor(Color.parseColor("#999999")) }; container.addView(loadingTv)
        root.addView(container)

        lifecycleScope.launch {
            val stocks = findRelatedStocks(n)
            withContext(Dispatchers.Main) {
                container.removeView(loadingTv)
                val shown = LinkedHashSet<String>()
                if (stocks.isNotEmpty()) {
                    for (s in stocks) {
                        shown.add(s.code.takeLast(6))
                        val row = LinearLayout(ctx).apply {
                            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(4, 8, 4, 8)
                            setBackgroundColor(Color.parseColor("#F5F6FA")); (layoutParams as? LayoutParams)?.setMargins(0, 4, 0, 0)
                            setOnClickListener {
                                StockDetailNavigator.navigateFromFragment(this@HotNewsDetailFragment, s.code, s.name)
                                dismiss()
                            }
                        }
                        row.addView(TextView(ctx).apply { text = "${s.name} (${s.code.takeLast(6)})\n${s.business.take(20)}"; textSize = 13f; setTextColor(Color.parseColor("#333333")); layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f) })
                        val aiBtn = TextView(ctx).apply {
                            text = "🤖 AI分析"; textSize = 10f; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#E65100")); setPadding(8, 4, 8, 4)
                            setOnClickListener {
                                val sector = n.sector.ifBlank { "相关板块" }
                                val q = """请对${s.name}(${s.code.takeLast(6)})进行全面分析：
1. 结合新闻「${n.title}」，判断${if (n.sentiment > 0) "利好" else "利空"}影响程度
2. 当前买点/卖点判断（技术面+基本面）
3. 所在「$sector」板块趋势行情（是否轮动启动）
4. 公司主营业务简介，核心竞争力
5. 是否存在暴雷风险（资金、业绩、债务）
6. 结论：建议持有/买入/观望/规避，并给出理由"""
                                // 2026-12-17：对话改弹窗，解除 MainActivity 类型限制
                                (activity as? androidx.fragment.app.FragmentActivity)?.let {
                                    com.chin.stockanalysis.ui.AiChatLauncher.open(it, q); dismiss()
                                }
                            }
                        }; row.addView(aiBtn); container.addView(row)
                    }
                } else container.addView(TextView(ctx).apply { text = "  ⚠️ 未找到关联股票"; textSize = 12f; setTextColor(Color.parseColor("#999999")); setPadding(0, 4, 0, 0) })
                // 2026-12-13：相似板块放到关联股票之后，并跳过已列出的票 ——
                // 此前两处都按同一个 news.sector 的成分股取，用户看到的是同一批票。
                addSimilarSectors(ctx, n, container, shown)
            }
        }
        return root
    }

    private fun addSimilarSectors(
        ctx: android.content.Context,
        n: NewsFactorEntity,
        container: LinearLayout,
        exclude: Set<String> = emptySet()
    ) {
        if (n.sector.isBlank()) return
        val sub = SectorSubDivision.getSubSectors(n.sector)
        if (sub.isEmpty()) return
        container.addView(TextView(ctx).apply { text = "🔗 相似板块（已剔除上面列过的票）"; textSize = 13f; setTextColor(Color.parseColor("#1A1A2E")); setTypeface(null, Typeface.BOLD); setPadding(0, 8, 0, 4) })
        for (ss in sub.take(3)) {
            val sr = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(4, 6, 4, 6)
                setOnClickListener {
                    val d = SectorDetailFragment.newInstance(ss.name, "")
                    activity?.supportFragmentManager?.beginTransaction()?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit(); dismiss()
                }
            }
            sr.addView(TextView(ctx).apply { text = "📌 ${ss.name}"; textSize = 12f; setTextColor(Color.parseColor("#1565C0")); setTypeface(null, Typeface.BOLD); layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f) })
            sr.addView(TextView(ctx).apply { text = "${ss.mainBoardStocks.size + ss.gemKcbStocks.size}只 →"; textSize = 11f; setTextColor(Color.parseColor("#E65100")) })
            container.addView(sr)
            // 只列没在「关联股票」里出现过的成分（此前两处重复的根因）
            val picks = ss.mainBoardStocks.filter { it.code.takeLast(6) !in exclude }.take(3)
            for (st in picks) {
                val str = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; setPadding(20, 2, 4, 2)
                    setOnClickListener {
                        StockDetailNavigator.navigateFromFragment(this@HotNewsDetailFragment, st.code, st.name)
                        dismiss()
                    }
                }
                str.addView(TextView(ctx).apply { text = "  ${st.name} (${st.code.takeLast(6)})"; textSize = 11f; setTextColor(Color.parseColor("#555555")) })
                container.addView(str)
            }
        }
    }

    data class RelatedStock(val name: String, val code: String, val business: String)

    /** 圆角底色（等级徽标用）。 */
    private fun rounded(color: Int, radiusDp: Int): android.graphics.drawable.GradientDrawable =
        android.graphics.drawable.GradientDrawable().apply {
            setColor(color)
            cornerRadius = radiusDp * resources.displayMetrics.density
        }

    /** 判断是否主板（排除创业板300/301、科创板688、北交所bj） */
    /** 2026-12-13：统一走 BoardUtils（旧排除法对裸码 300750 漏判，创业板票会混进「仅主板」）。 */
    private fun isMainBoard(code: String) = com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)

    private suspend fun findRelatedStocks(news: NewsFactorEntity): List<RelatedStock> = withContext(Dispatchers.IO) {
        try {
            val db = StockDatabase.getInstance(requireContext())
            val results = mutableListOf<RelatedStock>()
            // 1. 精确个股
            if (news.stockCode.isNotBlank()) {
                db.stockBasicDao().getByCode(news.stockCode)?.let { results.add(RelatedStock(it.name, it.code, it.business)) }
            }
            // 2. 标签搜索
            for (tag in news.tags.split(",").map { it.trim() }.filter { it.isNotBlank() }.take(3)) {
                for (m in db.stockBasicDao().searchByName(tag)) {
                    if (results.none { it.code == m.code }) results.add(RelatedStock(m.name, m.code, m.business))
                }
            }
            // 3. 板块关联 — 2026-12-13：只在「直接命中不足」时兜底，且最多补到 6 只。
            //    此前无条件补满 10 只，与下面「相似板块」列出的成分股完全重复。
            if (news.sector.isNotBlank() && results.size < 4) {
                try {
                    val codes = db.sectorStockDao().getStockCodesBySector(news.sector)
                    val all = db.stockBasicDao().getByCodes(codes.take(20))
                    val mainBoard = all.filter { isMainBoard(it.code) }
                    val others = all.filter { !isMainBoard(it.code) }
                    for (b in (mainBoard + others)) {
                        if (results.size >= 6) break
                        if (results.none { it.code == b.code }) results.add(RelatedStock(b.name, b.code, b.business))
                    }
                } catch (_: Exception) {}
            }
            // 主板优先排序
            results.sortedByDescending { isMainBoard(it.code) }.take(10)
        } catch (e: Exception) { emptyList() }
    }
}