package com.chin.stockanalysis.notification

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import com.chin.stockanalysis.strategy.trade.ui.DownloadResultView
import org.json.JSONObject

/**
 * 通知详情界面（2026-10-14）：点通知栏的「自主决策」等信息类推送时，
 * 打开**独立界面**展示完整内容，而不是跳进 App 主界面（用户明确要求）。
 *
 * 与做T结果界面 [com.chin.stockanalysis.strategy.trade.TradeResultActivity] 的区别：
 * 本页展示**任意**通知的标题 + 正文全文（可点按拷贝），做T结果页展示结构化信号列表。
 */
class PushDetailActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val title = intent.getStringExtra(EXTRA_TITLE) ?: "通知详情"
        val body = intent.getStringExtra(EXTRA_BODY) ?: ""
        val dp = { v: Int -> (v * resources.displayMetrics.density).toInt() }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(16), dp(14), dp(16))
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }

        root.addView(TextView(this).apply {
            text = title
            textSize = 16f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#212121")); setPadding(0, 0, 0, dp(10))
        })

        val bodyTv = TextView(this).apply {
            text = if (body.isBlank()) "（无正文）" else body
            textSize = 12f; setTextColor(Color.parseColor("#333333"))
            setLineSpacing(4f, 1.0f)
            setPadding(dp(10), dp(10), dp(10), dp(10))
            setBackgroundColor(Color.WHITE)
            val d = android.graphics.drawable.GradientDrawable()
            d.cornerRadius = dp(8).toFloat()
            d.setStroke(1, Color.parseColor("#E0E0E0"))
            background = d
            isClickable = true
            setOnClickListener { copyText(title, body) }
        }
        root.addView(bodyTv)

        root.addView(TextView(this).apply {
            text = "（点击正文可复制）"
            textSize = 10f; setTextColor(Color.parseColor("#999999")); setPadding(0, dp(6), 0, 0)
        })

        // 2026-11-26：大盘异动等纯文本通知不做表格化（表格会变成宽表需左右滑），
        // 正文 TextView 已左对齐完整展示；只有结构化推送(含表格分隔)才图表化。
        // 2026-12-08 修「通知里连续出现两次『通知正文（图表/表格）』」：
        //   根因 = 纯文本正文也走 buildInline 生成同名卡片，再叠加 push_latest 的
        //   buildInlineFromRoot（同标题）→ 看起来标题重复两遍。
        //   现在：只有正文**确实含表格分隔**才出卡片，且标题区分为「正文表格」。
        val isPlainTextNotice = title.contains("大盘突然") || title.contains("提醒")
        val isTabular = !isPlainTextNotice && run {
            val lines = body.lines()
            val sep = lines.count { it.contains(" | ") || it.contains("│") || it.contains("\t") }
            sep >= 2 || body.contains("| ---") || body.contains("┌")
        }
        if (isTabular) {
            runCatching {
                root.addView(
                    DownloadResultView.buildInline(
                        this, body, "正文表格", includeText = false
                    )
                )
            }
        }

        // 2026-11-06：PC 推送的结构化表格/图表（远程 → 📥 下载 → 推送表 后落盘）
        val pushFile = java.io.File(filesDir, "push_latest.json")
        if (pushFile.isFile) {
            root.addView(android.widget.Button(this).apply {
                text = "📊 表格 / 图表（完整弹窗）"
                textSize = 12f; isAllCaps = false
                minHeight = 0; minimumHeight = 0
                setPadding(dp(10), dp(4), dp(10), dp(4))
                setOnClickListener {
                    DownloadResultView.show(
                        this@PushDetailActivity, "推送表格", "push_latest.json", "本机推送表")
                }
            })
            runCatching {
                val pushJson = JSONObject(pushFile.readText())
                root.addView(
                    DownloadResultView.buildInlineFromRoot(
                        this, pushJson, "PC 推送表（图表 / 表格）", includeText = false
                    )
                )
            }
        }

        // 2026-11-26 用户要求：正文/股票列表左对齐，不套整页横滚。
        // 只有内层表格(DownloadResultView.buildInline)自带横滚，正文永远贴左对齐。
        root.minimumWidth = 0
        val vScroll = ScrollView(this).apply {
            isFillViewport = false
            addView(root, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT))
        }
        setContentView(vScroll)
    }

    private fun copyText(label: String, text: String) {
        try {
            val cm = getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                    as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText(label, text))
            android.widget.Toast.makeText(this, "已复制", android.widget.Toast.LENGTH_SHORT).show()
        } catch (_: Exception) { }
    }

    companion object {
        const val EXTRA_TITLE = "push_title"
        const val EXTRA_BODY = "push_body"
    }
}
