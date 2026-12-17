package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity

/**
 * 通知点击后打开的独立结果界面（不是进入 App 主界面）。
 * 读取 [TradeSignalCache] 中对应 usecase 的最近一次执行结果并展示。
 */
class TradeResultActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val usecase = intent.getStringExtra(EXTRA_USECASE) ?: "signal_ttrade"
        val isTt = usecase == "signal_ttrade"
        val dp = { v: Int -> (v * resources.displayMetrics.density).toInt() }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(14), dp(12), dp(14))
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }

        val title = TextView(this).apply {
            text = if (isTt) "做T 信号结果" else "解套 信号结果"
            textSize = 16f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
            setPadding(0, 0, 0, dp(8))
        }
        root.addView(title)

        val list = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            val d = GradientDrawable(); d.cornerRadius = dp(8).toFloat(); d.setStroke(1, Color.parseColor("#E0E0E0")); background = d
            setPadding(dp(4), dp(4), dp(4), dp(4))
        }

        val lines = TradeSignalCache.load(this, usecase)
        if (lines.isEmpty()) {
            list.addView(TextView(this).apply {
                text = "（暂无执行结果，请先在 App 内点击「执行 / 刷新」生成信号）"
                textSize = 12f; setTextColor(Color.parseColor("#999999")); setPadding(dp(8), dp(10), dp(8), dp(10))
            })
        } else {
            val parsed = QuantWorkbenchFragment.parseSignals(lines)
            if (parsed.isEmpty()) {
                // 2026-12-17：解析失败不再空白/只显示占位 —— 退化展示原始行，
                // 保证用户至少能看到守护写入了什么（便于定位格式问题）。
                list.addView(TextView(this).apply {
                    text = "（信号格式未识别，展示原始记录）：\n" + lines.joinToString("\n")
                    textSize = 11f; setTextColor(Color.parseColor("#555555")); setPadding(dp(8), dp(10), dp(8), dp(10))
                })
            } else {
                for ((bare, tri) in parsed) {
                    list.addView(buildRow(tri.first, bare, tri.second, tri.third, dp))
                }
            }
        }
        root.addView(list)

        val scroll = ScrollView(this).apply { addView(root) }
        setContentView(scroll)
    }

    /** 2026-12-17：结果页 singleTop，点新通知不重建 → 缓存已更新但页面空白/旧内容。
     *  收到新 Intent 时重建，重新读最新 TradeSignalCache。 */
    override fun onNewIntent(intent: android.content.Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        recreate()
    }

    private fun buildRow(name: String, bare: String, metrics: String, verdict: String, dp: (Int) -> Int): LinearLayout {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.parseColor("#F7F9FC"))
            val d = GradientDrawable(); d.cornerRadius = dp(6).toFloat(); d.setStroke(1, Color.parseColor("#E3E8EF")); background = d
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.setMargins(0, dp(2), 0, dp(2)); layoutParams = lp
        }
        row.addView(TextView(this).apply {
            text = "$name ($bare)"; textSize = 12.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
        })
        if (metrics.isNotBlank()) row.addView(TextView(this).apply {
            text = metrics; textSize = 11f; setTextColor(Color.parseColor("#555555")); setPadding(0, dp(2), 0, 0)
        })
        if (verdict.isNotBlank()) row.addView(TextView(this).apply {
            text = verdict; textSize = 11.5f; setTextColor(Color.parseColor("#1565C0")); setPadding(0, dp(2), 0, 0)
        })
        return row
    }

    companion object {
        const val EXTRA_USECASE = "usecase"
    }
}
