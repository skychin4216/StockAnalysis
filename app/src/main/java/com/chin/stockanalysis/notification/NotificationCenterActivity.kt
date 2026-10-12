package com.chin.stockanalysis.notification

import android.graphics.Color
import android.os.Bundle
import android.text.format.DateFormat
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 通知中心（2026-09-25 用户需求）
 *
 * 痛点：APK 会自动发通知（做T买入、自主决策、PC 推送…），
 * 但点击通知只回到主界面 —— **看不到详情，也没有历史**。
 *
 * 本页解决两件事：
 *   1. **历史列表**：所有发出过的通知按时间倒序，带来源徽标（做T/自主决策/PC推送…）与未读红点；
 *   2. **全文详情**：点一条在下方展开完整正文（等宽字体、可长按选中复制）。
 *
 * 入口：
 *   - 点击系统通知（`TradeNotifier` 带 `EXTRA_NOTIF_ID` 直达该条详情）；
 *   - 「我的工作台 → 统计」后的「通知」圆形按钮（`QuantWorkbenchFragment`）；
 *   - 顶部「全部 / 做T信号」Tab 可筛选只看做T信号。
 *
 * 存储：Room 表 `notif_record`（`NotifEntity`），只保留最近 30 天。
 */
class NotificationCenterActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_NOTIF_ID = "notif_id"
        private const val KEEP_DAYS = 30L
    }

    private lateinit var listView: RecyclerView
    private lateinit var detailTitle: TextView
    private lateinit var detailMeta: TextView
    private lateinit var detailBody: TextView
    private lateinit var emptyView: TextView
    private lateinit var tabAll: TextView
    private lateinit var tabT: TextView

    private val items = mutableListOf<NotifEntity>()
    private var currentId: Long = -1L
    private var currentKind: String? = null   // null=全部；"t_trade"=做T信号

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(buildView())
        currentId = intent.getLongExtra(EXTRA_NOTIF_ID, -1L)
        // 顺手清理 30 天前的历史，避免无限膨胀
        lifecycleScope.launch(Dispatchers.IO) {
            runCatching {
                StockDatabase.getInstance(this@NotificationCenterActivity).notifDao()
                    .clearBefore(System.currentTimeMillis() - KEEP_DAYS * 24 * 3600 * 1000L)
            }
        }
        reload()
    }

    // ═══════════════════════════════════════
    //  UI（代码动态构建，与项目主流做法一致）
    // ═══════════════════════════════════════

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
                setTextColor(Color.WHITE)
                textSize = 17f
                gravity = Gravity.CENTER_VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f)
            })
            addView(TextView(this@NotificationCenterActivity).apply {
                text = "全部已读"
                setTextColor(Color.WHITE)
                textSize = 13f
                gravity = Gravity.CENTER
                setPadding(dp(10), 0, dp(10), 0)
                setOnClickListener {
                    lifecycleScope.launch { withContext(Dispatchers.IO) { dao().markAllRead() }; reload() }
                }
            })
            addView(TextView(this@NotificationCenterActivity).apply {
                text = "清空"
                setTextColor(Color.WHITE)
                textSize = 13f
                gravity = Gravity.CENTER
                setPadding(dp(10), 0, dp(4), 0)
                setOnClickListener {
                    lifecycleScope.launch { withContext(Dispatchers.IO) { dao().clearAll() }; items.clear(); adapter.notifyDataSetChanged(); showDetail(null) }
                }
            })
        })

        // ── 筛选 Tab（全部 / 做T信号）──
        tabAll = TextView(this).apply {
            text = "全部"; textSize = 13f; gravity = Gravity.CENTER
            setPadding(dp(16), dp(8), dp(16), dp(8))
            setOnClickListener { selectKind(null, tabAll, tabT) }
        }
        tabT = TextView(this).apply {
            text = "做T信号"; textSize = 13f; gravity = Gravity.CENTER
            setPadding(dp(16), dp(8), dp(16), dp(8))
            setOnClickListener { selectKind(TradeNotifier.KIND_T_TRADE, tabT, tabAll) }
        }
        root.addView(LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.WHITE)
            addView(tabAll, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(tabT, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        })
        selectKind(null, tabAll, tabT)

        // ── 列表（上半）──
        listView = RecyclerView(this).apply {
            layoutManager = LinearLayoutManager(this@NotificationCenterActivity)
            adapter = this@NotificationCenterActivity.adapter
            setBackgroundColor(Color.WHITE)
        }
        root.addView(listView, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))

        emptyView = TextView(this).apply {
            text = "暂无通知"
            setTextColor(Color.GRAY)
            textSize = 13f
            gravity = Gravity.CENTER
            visibility = View.GONE
            setPadding(0, dp(24), 0, dp(24))
        }
        root.addView(emptyView)

        // ── 详情（下半）──
        root.addView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(14), dp(10), dp(14), dp(14))
            detailTitle = TextView(this@NotificationCenterActivity).apply {
                textSize = 15f
                setTextColor(Color.parseColor("#212121"))
                setPadding(0, 0, 0, dp(2))
            }
            detailMeta = TextView(this@NotificationCenterActivity).apply {
                textSize = 11f
                setTextColor(Color.GRAY)
                setPadding(0, 0, 0, dp(8))
            }
            addView(detailTitle)
            addView(detailMeta)
            addView(ScrollView(this@NotificationCenterActivity).apply {
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
                addView(TextView(this@NotificationCenterActivity).apply {
                    detailBody = this
                    textSize = 12.5f
                    setTextColor(Color.parseColor("#333333"))
                    setTextIsSelectable(true)
                    typeface = android.graphics.Typeface.MONOSPACE
                })
            })
        }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))

        return root
    }

    private val adapter = object : RecyclerView.Adapter<NotifVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int) = NotifVH(
            LinearLayout(this@NotificationCenterActivity).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(14), dp(10), dp(14), dp(10))
                layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            }
        )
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
            h.box.setOnClickListener { openAt(pos) }
        }
    }

    private inner class NotifVH(val box: LinearLayout) : RecyclerView.ViewHolder(box) {
        val title = TextView(this@NotificationCenterActivity).apply {
            textSize = 14f
            setTextColor(Color.parseColor("#212121"))
            box.addView(this)
        }
        val meta = TextView(this@NotificationCenterActivity).apply {
            textSize = 11f
            setTextColor(Color.GRAY)
            box.addView(this)
        }
    }

    // ═══════════════════════════════════════
    //  数据
    // ═══════════════════════════════════════

    private fun dao() = StockDatabase.getInstance(this).notifDao()

    private fun reload() {
        lifecycleScope.launch {
            val list = withContext(Dispatchers.IO) {
                if (currentKind == null) dao().recent(200) else dao().listByKind(currentKind!!, 200)
            }
            items.clear()
            items.addAll(list)
            adapter.notifyDataSetChanged()
            emptyView.visibility = if (items.isEmpty()) View.VISIBLE else View.GONE
            // 通知点击进入 → 自动定位该条；否则默认展示最新一条
            val idx = if (currentId > 0) items.indexOfFirst { it.id == currentId } else 0
            if (idx >= 0) openAt(idx) else showDetail(null)
        }
    }

    private fun selectKind(kind: String?, selected: TextView, other: TextView) {
        currentKind = kind
        selected.setBackgroundColor(Color.parseColor("#1B7A3D"))
        selected.setTextColor(Color.WHITE)
        other.setBackgroundColor(Color.WHITE)
        other.setTextColor(Color.parseColor("#212121"))
        reload()
    }

    private fun openAt(pos: Int) {
        if (pos !in items.indices) return
        currentId = items[pos].id
        adapter.notifyDataSetChanged()
        showDetail(items[pos])
        lifecycleScope.launch(Dispatchers.IO) { runCatching { dao().markRead(items[pos].id) } }
    }

    private fun showDetail(e: NotifEntity?) {
        if (e == null) {
            detailTitle.text = "（选择一条通知查看详情）"
            detailMeta.text = ""
            detailBody.text = ""
            return
        }
        detailTitle.text = e.title.ifBlank { "(无标题)" }
        detailMeta.text = "%s · %s · %s".format(
            DateFormat.format("yyyy-MM-dd HH:mm:ss", e.ts), e.kindLabel,
            if (e.read) "已读" else "未读")
        detailBody.text = e.content
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
}
