package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.view.Gravity
import android.view.ViewGroup
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.strategy.sector.StrategyMarketContext
import com.chin.stockanalysis.strategy.sector.UserMarketMemory
import com.chin.stockanalysis.ui.FlowLayout
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 市场记忆设置对话框（2026-10-15 从 QuantFragmentBase.showMarketMemoryDialog 抽为顶层扩展，
 * 供 AI分析 tab 复用；账户 tab 的持仓编辑界面不再内置此设置）。
 * 数据模型沿用 UserMarketMemory / StrategyMarketContext。
 */
fun Fragment.showMarketMemoryDialog() {
    val memory = UserMarketMemory(requireContext())
    val ctx = requireContext()
    val container = android.widget.LinearLayout(ctx).apply {
        orientation = android.widget.LinearLayout.VERTICAL
        setPadding(24, 16, 24, 8)
    }
    container.addView(TextView(ctx).apply {
        text = "⏳ 正在载入市场记忆数据..."
        textSize = 13f
        setPadding(16, 24, 16, 24)
        gravity = Gravity.CENTER
    })
    val dialog = AlertDialog.Builder(ctx)
        .setTitle("🧠 市场记忆设置")
        .setView(container)
        .setNegativeButton("关闭", null)
        .show()

    lifecycleScope.launch(Dispatchers.IO) {
        val aiDetection = memory.aiYearDetection
        val allSectors = memory.getAllFocusSectors()
        withContext(Dispatchers.Main) {
            if (!isAdded) { dialog.dismiss(); return@withContext }
            container.removeAllViews()
            container.addView(TextView(ctx).apply {
                text = "🤖 AI 市场检测\n📊 风格判断：$aiDetection"
                textSize = 12f
                setTextColor(Color.parseColor("#1565C0"))
                setPadding(16, 12, 16, 8)
            })

            val manual = android.widget.LinearLayout(ctx).apply {
                orientation = android.widget.LinearLayout.VERTICAL
                setPadding(16, 12, 16, 12)
            }
            manual.addView(TextView(ctx).apply {
                text = "📋 已记录的主力板块（点击切换启用/停用）"
                textSize = 13f
                setTextColor(Color.parseColor("#E65100"))
                setTypeface(null, Typeface.BOLD)
            })
            if (allSectors.isNotEmpty()) {
                val flow = FlowLayout(ctx)
                for (sector in allSectors) {
                    val isActive = sector.isActive
                    val chip = TextView(ctx).apply {
                        text = if (isActive) "✓ ${sector.sectorName}" else "☐ ${sector.sectorName}"
                        textSize = 11f
                        setPadding(20, 8, 20, 8)
                        setTextColor(if (isActive) Color.WHITE else Color.parseColor("#999999"))
                        background = android.graphics.drawable.GradientDrawable().apply {
                            cornerRadius = 16f
                            setColor(if (isActive) Color.parseColor("#4CAF50") else Color.parseColor("#EEEEEE"))
                        }
                        setOnClickListener {
                            lifecycleScope.launch(Dispatchers.IO) {
                                memory.toggleSector(sector.sectorName, !isActive)
                                StrategyMarketContext.invalidateCache()
                                withContext(Dispatchers.Main) { dialog.dismiss(); showMarketMemoryDialog() }
                            }
                        }
                    }
                    val lp = FlowLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
                    )
                    lp.setMargins(0, 0, 8, 8)
                    chip.layoutParams = lp
                    flow.addView(chip)
                }
                manual.addView(flow)
            }
            container.addView(manual)
        }
    }
}
