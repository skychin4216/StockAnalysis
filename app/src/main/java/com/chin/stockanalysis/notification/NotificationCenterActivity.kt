package com.chin.stockanalysis.notification

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.format.DateFormat
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 通知中心（2026-09-25 用户需求，2026-10-12 交互优化）
 *
 * 痛点：APK 会自动发通知（做T买入、自主决策、PC 推送…），但点击通知只回主界面——
 * 看不到详情也没有历史。
 *
 * 本页解决：
 *   1. **历史列表**：所有通知按时间倒序，带来源徽标与未读红点；
 *   2. **列表 ↔ 详情 直接切换**：点一条即在原位全屏展开详情（含「← 返回」按钮，
 *      无需系统返回键），像「做T」页一样即点即看；
 *   3. **详情双向滚动**：纵向 ScrollView 包横向 HorizontalScrollView；正文 `setHorizontallyScrolling`
 *      不自动换行（推送里的对齐文本表格换行会散架），可左右拖 + 显示横向滚动条；
 *   4. **纯文字详情**（2026-11-08）：图表/表格渲染先下线，只显示原文，后续再单独加回。
 *
 * 入口：点击系统通知（`TradeNotifier` 带 `EXTRA_NOTIF_ID` 直达该条）/「工作台 → 通知」圆形钮。
 * 存储：Room 表 `notif_record`（`NotifEntity`），仅保留最近 30 天。
 */
class NotificationCenterActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_NOTIF_ID = "notif_id"
        private const val KEEP_DAYS = 30L
    }

    private lateinit var listContainer: LinearLayout
    private lateinit var listView: RecyclerView
    private lateinit var emptyView: TextView
    private lateinit var detailContainer: LinearLayout
    private lateinit var detailScroll: ScrollView
    private lateinit var detailTitle: TextView
    private lateinit var detailMeta: TextView
    private lateinit var detailBody: TextView
    private lateinit var detailExtra: LinearLayout

    private val items = mutableListOf<NotifEntity>()
    private var currentId: Long = -1L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(buildView())
        currentId = intent.getLongExtra(EXTRA_NOTIF_ID, -1L)
        lifecycleScope.launch(Dispatchers.IO) {
            runCatching {
                StockDatabase.getInstance(this@NotificationCenterActivity).notifDao()
                    .clearBefore(System.currentTimeMillis() - KEEP_DAYS * 24 * 3600 * 1000L)
            }
        }
        // 实时刷新：监听 notif_record 变化，新通知到到达即出现在列表（用户 2026-11-12：需实时验证）。
        // 已打开的详情随数据保持最新；其条目被清掉时自动退回列表。
        lifecycleScope.launch {
            runCatching {
                dao().recentFlow(200).collect { list ->
                    items.clear(); items.addAll(list); adapter.notifyDataSetChanged()
                    emptyView.visibility = if (items.isEmpty()) View.VISIBLE else View.GONE
                    if (detailContainer.visibility == View.VISIBLE && currentId > 0) {
                        val e = items.firstOrNull { it.id == currentId }
                        if (e != null) showDetail(e) else { currentId = -1L; showListMode(); showDetail(null) }
                    }
                }
            }
        }
    }

    // ═══════════════════════════
    //  UI
    // ═══════════════════════════
    private fun buildView(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }

        // ── 标题栏 ──
        root.addView(LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#1B7A3D"))
            setPadding(dp(14), dp(12), dp(14), dp(12))
            addView(TextView(this@NotificationCenterActivity).apply {
                text = "📬 通知中心"
                setTextColor(Color.WHITE); textSize = 17f; gravity = Gravity.CENTER_VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f)
            })
            addView(TextView(this@NotificationCenterActivity).apply {
                text = "全部已读"; setTextColor(Color.WHITE); textSize = 13f; gravity = Gravity.CENTER
                setPadding(dp(10), 0, dp(10), 0)
                setOnClickListener { lifecycleScope.launch(Dispatchers.IO) { dao().markAllRead() } }
            })
            addView(TextView(this@NotificationCenterActivity).apply {
                text = "清空"; setTextColor(Color.WHITE); textSize = 13f; gravity = Gravity.CENTER
                setPadding(dp(10), 0, dp(4), 0)
                setOnClickListener {
                    currentId = -1L
                    lifecycleScope.launch(Dispatchers.IO) { dao().clearAll() }
                    showListMode(); showDetail(null)
                }
            })
        })

        // ── 列表容器（点条目切到详情，无需系统返回键）──
        listContainer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        listView = RecyclerView(this).apply {
            layoutManager = LinearLayoutManager(this@NotificationCenterActivity)
            adapter = this@NotificationCenterActivity.adapter
            setBackgroundColor(Color.WHITE)
        }
        listContainer.addView(listView, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        emptyView = TextView(this).apply {
            text = "暂无通知"; setTextColor(Color.GRAY); textSize = 13f; gravity = Gravity.CENTER
            visibility = View.GONE; setPadding(0, dp(24), 0, dp(24))
        }
        listContainer.addView(emptyView)
        root.addView(listContainer, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))

        // ── 详情容器（圆角白卡；默认隐藏，点条目后全屏展示）──
        detailContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardBg()
            setPadding(dp(14), dp(12), dp(14), dp(14))
            visibility = View.GONE
            addView(TextView(this@NotificationCenterActivity).apply {
                text = "← 返回"; textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE; cornerRadius = dp(14).toFloat()
                    setColor(Color.parseColor("#5E35B1"))
                }
                setPadding(dp(14), dp(6), dp(14), dp(6))
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(10) }
                setOnClickListener { showListMode() }
            })
        }
        detailTitle = TextView(this@NotificationCenterActivity).apply {
            textSize = 16f; setTextColor(Color.parseColor("#212121")); setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, dp(2))
        }
        detailMeta = TextView(this@NotificationCenterActivity).apply {
            textSize = 11f; setTextColor(Color.GRAY); setPadding(0, 0, 0, dp(8))
        }
        detailContainer.addView(detailTitle)
        detailContainer.addView(detailMeta)
        // 正文：纵向 ScrollView 包 横向 HorizontalScrollView（双向滚动条）。
        // 2026-11-08：① 正文 text 不再自动换行（setHorizontallyScrolling），推送里的对齐文本表格
        //             换行会散架，改为整体左右滚动；② 去掉原来写死的 minimumWidth（屏宽-28dp），
        //             它和卡片实际内宽对不上，右侧才会留一截空白。
        detailScroll = ScrollView(this@NotificationCenterActivity).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            isVerticalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
        }
        val hScroll = HorizontalScrollView(this@NotificationCenterActivity).apply {
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT)
            isHorizontalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
            setPadding(0, 0, 0, dp(4))      // 给横向滚动条留位置，避免压住最后一行文字
        }
        val contentBox = LinearLayout(this@NotificationCenterActivity).apply {
            orientation = LinearLayout.VERTICAL
        }
        detailBody = TextView(this@NotificationCenterActivity).apply {
            textSize = 13f; setTextColor(Color.parseColor("#333333"))
            setTextIsSelectable(true); typeface = Typeface.MONOSPACE
            setLineSpacing(0f, 1.35f)
            setHorizontallyScrolling(true)  // 关键：不换行，宽度随内容增长 → 可左右滚动
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        detailExtra = LinearLayout(this@NotificationCenterActivity).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        contentBox.addView(detailBody)
        contentBox.addView(detailExtra)
        // 子容器必须 WRAP_CONTENT，MATCH_PARENT 会把内容钉死在屏宽 → 横向永远滚不动
        hScroll.addView(contentBox, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT))
        detailScroll.addView(hScroll, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT))
        detailContainer.addView(detailScroll)
        // 2026-11-08：去掉左右 10dp 外边距——详情卡直接贴到屏幕两侧，右侧不再有空白条
        root.addView(detailContainer, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f).apply { setMargins(0, dp(8), 0, 0) })

        return root
    }

    private fun cardBg(): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        setColor(Color.WHITE)
        cornerRadius = dp(10).toFloat()
        setStroke(dp(1), Color.parseColor("#E0E0E0"))
    }

    private val adapter = object : RecyclerView.Adapter<NotifVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): NotifVH {
            val box = LinearLayout(this@NotificationCenterActivity).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(14), dp(12), dp(14), dp(12))
                layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            return NotifVH(box)
        }
        override fun getItemCount() = items.size
        override fun onBindViewHolder(h: NotifVH, pos: Int) {
            val e = items[pos]
            val selected = e.id == currentId
            h.box.setBackgroundColor(if (selected) Color.parseColor("#E8F5E9") else Color.WHITE)
            h.title.text = buildString {
                if (!e.read) append("🔴 ")
                append(e.title.ifBlank { "(无标题)" })
            }
            h.meta.text = "%s · %s%s".format(
                DateFormat.format("MM-dd HH:mm", e.ts),
                e.kindLabel,
                if (e.tag.isNotBlank()) " · ${e.tag.take(24)}" else "")
            h.divider.visibility = if (pos == items.size - 1) View.GONE else View.VISIBLE
            h.box.setOnClickListener { openAt(pos) }
        }
    }

    private inner class NotifVH(val box: LinearLayout) : RecyclerView.ViewHolder(box) {
        val title = TextView(this@NotificationCenterActivity).apply {
            textSize = 14f; setTextColor(Color.parseColor("#212121")); box.addView(this)
        }
        val meta = TextView(this@NotificationCenterActivity).apply {
            textSize = 11f; setTextColor(Color.GRAY); box.addView(this)
        }
        val divider = View(this@NotificationCenterActivity).apply {
            setBackgroundColor(Color.parseColor("#EEEEEE"))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1).apply { topMargin = dp(10) }
            box.addView(this)
        }
    }

    // ═══════════════════════════
    //  数据
    // ═══════════════════════════
    private fun dao() = StockDatabase.getInstance(this).notifDao()

    private fun reload() {
        lifecycleScope.launch {
            val list = withContext(Dispatchers.IO) { dao().recent(200) }
            items.clear(); items.addAll(list); adapter.notifyDataSetChanged()
            emptyView.visibility = if (items.isEmpty()) View.VISIBLE else View.GONE
            val idx = if (currentId > 0) items.indexOfFirst { it.id == currentId } else -1
            if (idx >= 0) {
                showDetail(items[idx]); showDetailMode()
            } else {
                currentId = -1L
                showListMode(); showDetail(null)
            }
        }
    }

    private fun openAt(pos: Int) {
        if (pos !in items.indices) return
        currentId = items[pos].id
        adapter.notifyDataSetChanged()
        showDetail(items[pos]); showDetailMode()
        lifecycleScope.launch(Dispatchers.IO) { runCatching { dao().markRead(items[pos].id) } }
    }

    private fun showListMode() {
        listContainer.visibility = View.VISIBLE
        detailContainer.visibility = View.GONE
    }

    private fun showDetailMode() {
        listContainer.visibility = View.GONE
        detailContainer.visibility = View.VISIBLE
        detailScroll.scrollTo(0, 0)
    }

    private fun showDetail(e: NotifEntity?) {
        detailExtra.removeAllViews()
        if (e == null) {
            detailTitle.text = "（选择一条通知查看详情）"
            detailMeta.text = ""; detailBody.text = ""
            return
        }
        detailTitle.text = e.title.ifBlank { "(无标题)" }
        detailMeta.text = "%s · %s · %s".format(
            DateFormat.format("yyyy-MM-dd HH:mm:ss", e.ts), e.kindLabel,
            if (e.read) "已读" else "未读")
        detailBody.text = e.content
        // 2026-11-08（用户口径）：**先把图表去掉，只显示文字版**。
        // 原先是 DownloadResultView.buildInline(content) + push_latest.json 的图表/表格；
        // 图表渲染效果还不成熟，后续再单独加回来。此处保留 detailExtra 容器不删，方便后续挂新视图。
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
}
