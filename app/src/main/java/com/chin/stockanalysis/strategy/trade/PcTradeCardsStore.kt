package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject
import java.io.File

/**
 * PC 端「做T / 波段 / 解套」操作建议卡（本机缓存，2026-12-27）。
 *
 * 数据来源链路：
 *   PC smalltools/push/push_bundle.py::t_cards_section() → push_latest.json::items.t_cards
 *   → APK PushBundleIngest.consumeTCards() → filesDir/push_t_cards.json（本机文件）
 *   → 本类只读本机文件，展示页不直接读 PC 推送包/COS（遵守 apk-pc-data-scope）。
 *
 * 卡片格式（与通知一致）：
 *   12-27 11:46 反T 买回 - 晋控煤业（601001）
 *   [持仓] 16.99 -> 目标 17.20
 *   建议 200 股 | 预期 1.24%
 */
object PcTradeCardsStore {
    private const val FILE = "push_t_cards.json"

    data class Card(val mode: String, val code: String, val name: String,
                    val time: String, val action: String, val text: String)

    fun cards(ctx: Context, mode: String? = null): List<Card> {
        val f = File(ctx.filesDir, FILE)
        if (!f.exists()) return emptyList()
        return try {
            val root = JSONObject(f.readText())
            val arr = root.optJSONArray("cards") ?: return emptyList()
            val out = ArrayList<Card>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val m = o.optString("mode", "")
                if (mode != null && m != mode) continue
                out.add(Card(
                    mode = m,
                    code = o.optString("code", ""),
                    name = o.optString("name", ""),
                    time = o.optString("time", ""),
                    action = o.optString("action", ""),
                    text = o.optString("text", "")
                ))
            }
            out
        } catch (_: Exception) {
            emptyList()
        }
    }

    /** 构造卡片列表视图；无卡返回 null（调用方回落本机现算）。 */
    fun renderView(ctx: Context, mode: String? = null): LinearLayout? {
        val list = cards(ctx, mode)
        if (list.isEmpty()) return null
        val dp = { v: Int -> (v * ctx.resources.displayMetrics.density).toInt() }
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            addView(TextView(ctx).apply {
                text = "⏱ PC 操作建议（${list.size} 条 · 本机缓存）"
                textSize = 12f
                setTextColor(Color.parseColor("#FF8A50"))
                setPadding(dp(4), dp(2), dp(4), dp(4))
            })
            for (c in list) {
                addView(TextView(ctx).apply {
                    text = c.text
                    textSize = 12f
                    setTextColor(Color.parseColor("#263238"))
                    setBackgroundColor(Color.parseColor("#FFFFFF"))
                    setPadding(dp(10), dp(8), dp(10), dp(8))
                    gravity = Gravity.START
                    layoutParams = LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT
                    ).apply { bottomMargin = dp(6) }
                })
            }
        }
    }
}
