package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import org.json.JSONObject
import java.io.File

/**
 * ## 📡 雷达（原提议名「埋伏」，2026-11-05 用户定名「雷达」）
 *
 * 工作台右侧的独立页：把原先散在「我的工作台」的 抄底 / ETF / 高息 / 因子 / 指标 收拢到这里，
 * 最前面加「埋伏 TOP5」—— 五路结果综合打分选出最值得埋伏的 5 只票
 * （PC smalltools/_ambush_rank.py 产出 data/_ambush_top5.json，经 COS 镜像到 filesDir，
 *  本页只展示不自算，保证 PC/APK 口径一致）。
 *
 * 二级页签：埋伏TOP5 | 抄底 | ETF | 高息 | 因子 | 指标（子页复用已有 Fragment）
 */
class AmbushFragment : Fragment() {

    private lateinit var tabRow: LinearLayout
    private lateinit var host: FrameLayout
    private val tabs = listOf("📡雷达TOP5", "抄底", "ETF", "高息", "因子", "指标")
    private var current = -1
    private var tabViews: List<TextView> = emptyList()

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#0E1116"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        tabRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(6), dp(4), dp(6), dp(4))
        }
        root.addView(tabRow)
        // ⚠ 2026-11-05 修：host 必须显式分配 id，否则 host.id == View.NO_ID(-1)，
        // 下面 replace(host.id, frag, ...) 会抛 IllegalArgumentException
        // 「No view found for id 0xffffffff」→ 切到 抄底/ETF/高息/因子/指标 任一子页直接崩。
        host = FrameLayout(ctx).apply { id = View.generateViewId() }
        root.addView(host, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        buildTabs()
        select(0)
        return root
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun buildTabs() {
        val ctx = requireContext()
        tabViews = tabs.mapIndexed { i, label ->
            TextView(ctx).apply {
                text = label
                textSize = 11f
                setPadding(dp(8), dp(4), dp(8), dp(4))
                isClickable = true
                setOnClickListener { select(i) }
            }
        }
        tabViews.forEachIndexed { i, tv ->
            tabRow.addView(tv)
            if (i < tabViews.size - 1) {
                tabRow.addView(View(ctx).apply {
                    layoutParams = LinearLayout.LayoutParams(0, 1, 1f)
                })
            }
        }
    }
    private fun styleTabs() {
        tabViews.forEachIndexed { i, tv ->
            val on = i == current
            tv.setTextColor(Color.parseColor(if (on) "#E65100" else "#90A4AE"))
            tv.background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor(if (on) "#1B2430" else "#0E1116"))
                cornerRadius = dp(10).toFloat()
            }
        }
    }

    private fun select(index: Int) {
        if (index == current) return
        current = index
        styleTabs()
        childFragmentManager.fragments.forEach {
            childFragmentManager.beginTransaction().remove(it).commitNowAllowingStateLoss()
        }
        host.removeAllViews()
        if (index == 0) {
            host.addView(buildTop5View(), FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
            ))
            return
        }
        val frag: Fragment = when (index) {
            1 -> QuantWorkbenchFragment().also { wb ->
                // 600ms 内用户若已切走，wb 已 detach，直接调 handleExternalCommand 会访问空 binding → 崩
                host.postDelayed({
                    if (wb.isAdded) wb.handleExternalCommand("SWITCH_TRADE_MODE", 8, null)
                }, 600L)
            }
            2 -> EtfHoldingsFragment()
            3 -> DividendWatchFragment()
            4 -> FactorInsightFragment()
            else -> TechIndicatorQuantFragment()
        }
        childFragmentManager.beginTransaction()
            .replace(host.id, frag, "ambush$index").commitAllowingStateLoss()
    }

    private fun buildTop5View(): View {
        val ctx = requireContext()
        val scroll = ScrollView(ctx).apply { isFillViewport = true }
        val col = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(24))
        }
        scroll.addView(col)
        col.addView(TextView(ctx).apply {
            text = "📡 雷达 TOP5（抄底 × ETF × 高息 × 因子 × 指标）"
            textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(6))
        })
        val rows = readTop5()
        if (rows.isEmpty()) {
            col.addView(TextView(ctx).apply {
                text = "暂无雷达名单。\nPC 侧执行 python smalltools/_ambush_rank.py --save，" +
                    "守护经 COS 下发到本机 ambush_top5.json 后此处自动显示。"
                textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            })
            return scroll
        }
        rows.forEachIndexed { i, r ->
            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(8), dp(6), dp(8), dp(6))
                setBackgroundColor(Color.parseColor("#141C26"))
            }
            card.addView(TextView(ctx).apply {
                text = "%d. %s（%s）  埋伏分 %.0f".format(i + 1, r.name, r.code, r.score)
                textSize = 12f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#E0E0E0"))
            })
            if (r.reason.isNotBlank()) card.addView(TextView(ctx).apply {
                text = r.reason; textSize = 10.5f
                setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0)
            })
            if (r.price > 0) card.addView(TextView(ctx).apply {
                text = "现价 %.2f · 参考买区 %s".format(r.price, r.zone)
                textSize = 10.5f; setTextColor(Color.parseColor("#4DB6AC"))
                setPadding(0, dp(2), 0, 0)
            })
            col.addView(card)
        }
        return scroll
    }

    private data class AmbushRow(
        val code: String, val name: String, val score: Double,
        val reason: String, val price: Double, val zone: String
    )

    private fun readTop5(): List<AmbushRow> {
        val out = ArrayList<AmbushRow>()
        try {
            val f = File(requireContext().filesDir, "ambush_top5.json")
            if (!f.exists()) return out
            val arr = JSONObject(f.readText()).optJSONArray("items") ?: return out
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                out.add(AmbushRow(
                    o.optString("code"), o.optString("name"),
                    o.optDouble("score", 0.0), o.optString("reason"),
                    o.optDouble("price", 0.0), o.optString("zone", "—")
                ))
            }
        } catch (e: Exception) {
            android.util.Log.w("Ambush", "读取雷达名单失败: ${e.message}")
        }
        return out
    }
}