package com.chin.stockanalysis.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * ## 通知面板（2026-12-17）
 *
 * 通知从工作台 mode7 移到**持仓页第4个子Tab**。逻辑从 QuantWorkbenchFragment
 * `renderNotifInline` 原样搬来（版式/复制/清空/标记已读全部保留），独立成页避免
 * 把 2400 行的工作台类拖进持仓页。
 */
class NotificationPanelFragment : Fragment() {

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = FrameLayout(ctx)
        val minRowW = resources.displayMetrics.widthPixels

        val list = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(10), 0, dp(12))
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        val vScroll = ScrollView(ctx).apply {
            isFillViewport = false
            isVerticalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
            addView(list, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val hScroll = HorizontalScrollView(ctx).apply {
            isFillViewport = false
            isHorizontalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
            addView(vScroll, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }
        root.addView(hScroll, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        fun render(clear: () -> Unit) {
            viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                val db = StockDatabase.getInstance(ctx)
                val rows = runCatching { db.notifDao().recent(60) }.getOrDefault(emptyList())
                runCatching { db.notifDao().markAllRead() }
                val fmt = SimpleDateFormat("MM-dd HH:mm", Locale.CHINA)
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    list.removeAllViews()
                    if (rows.isEmpty()) {
                        list.addView(TextView(ctx).apply {
                            text = "（暂无通知）"; textSize = 12f; setTextColor(Color.parseColor("#999999"))
                        })
                    } else {
                        val hintRow = LinearLayout(ctx).apply {
                            orientation = LinearLayout.HORIZONTAL
                            gravity = Gravity.CENTER_VERTICAL
                            setPadding(dp(12), 0, dp(6), 0)
                            layoutParams = LinearLayout.LayoutParams(
                                minRowW, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(6) }
                        }
                        hintRow.addView(TextView(ctx).apply {
                            text = "全部通知保留文字，可左右滑动或复制。"
                            textSize = 10f; setTextColor(Color.parseColor("#78909C"))
                            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                        })
                        hintRow.addView(TextView(ctx).apply {
                            text = "🧹"; textSize = 14f; setTextColor(Color.parseColor("#1565C0"))
                            setPadding(dp(10), dp(2), dp(2), dp(2))
                            contentDescription = "清空通知"; isClickable = true
                            setOnClickListener { clear() }
                        })
                        list.addView(hintRow)

                        rows.forEach { e ->
                            val copy = { copyNotif(e.title, e.content) }
                            val row = LinearLayout(ctx).apply {
                                orientation = LinearLayout.VERTICAL
                                setBackgroundColor(Color.WHITE)
                                setPadding(dp(12), dp(6), dp(12), dp(6))
                                minimumWidth = minRowW
                                layoutParams = LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                    ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(6) }
                            }
                            row.addView(TextView(ctx).apply {
                                text = "· ${fmt.format(Date(e.ts))}  ${e.title}\n${e.content}"
                                textSize = 11.5f; setTextColor(Color.parseColor("#333333"))
                                setLineSpacing(2f, 1.0f); setPadding(0, dp(4), 0, dp(4))
                                setTextIsSelectable(true); setHorizontallyScrolling(true)
                                layoutParams = LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                                isClickable = true; setOnClickListener { copy() }
                            })
                            row.addView(TextView(ctx).apply {
                                text = "📋 复制"; textSize = 11f; setTextColor(Color.parseColor("#1565C0"))
                                setPadding(0, dp(2), 0, dp(2)); gravity = Gravity.END
                                layoutParams = LinearLayout.LayoutParams(minRowW - dp(24),
                                    ViewGroup.LayoutParams.WRAP_CONTENT)
                                isClickable = true; setOnClickListener { copy() }
                            })
                            list.addView(row)
                        }
                    }
                }
            }
        }

        fun clearAll() {
            viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                runCatching { StockDatabase.getInstance(ctx).notifDao().clearAll() }
                withContext(Dispatchers.Main) { if (isAdded) render { clearAll() } }
            }
        }

        render { clearAll() }
        return root
    }

    private fun copyNotif(title: String, content: String) {
        try {
            val cm = requireContext().getSystemService(android.content.Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText(title, content))
            Toast.makeText(requireContext(), "已复制：$title", Toast.LENGTH_SHORT).show()
        } catch (_: Exception) { }
    }
}
