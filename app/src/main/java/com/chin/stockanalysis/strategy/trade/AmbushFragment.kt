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
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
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
            // 2026-11-05 修「进来先闪一下选股页的『仅主板/刷新』控制条」：
            // 原来 postDelayed 600ms 才切 mode 8，期间显示的是工作台默认「选股」页参数条。
            // 改为把 mode 作为初始参数传给工作台，buildUI 末尾直接按 8 构建，不再有中间态。
            1 -> QuantWorkbenchFragment().apply {
                arguments = Bundle().apply { putInt("initial_mode", 8) }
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

        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        head.addView(TextView(ctx).apply {
            text = "📡 雷达 TOP5（本机自算）"
            textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFB74D"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        head.addView(TextView(ctx).apply {
            text = "⟳ 重算"; textSize = 11f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(10), dp(3), dp(10), dp(3))
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#1565C0")); cornerRadius = dp(8).toFloat()
            }
            isClickable = true
            setOnClickListener {
                statusTv?.let { s -> bodyBox?.let { b -> loadTop5(s, b) } }
            }
        })
        col.addView(head, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(2) })

        val status = TextView(ctx).apply {
            text = "⏳ 本机自算中（抄底 × ETF持仓 × 高息 × ETF低吸）…"
            textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, 0, 0, dp(6))
        }
        col.addView(status)
        val body = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        col.addView(body)
        statusTv = status
        bodyBox = body
        loadTop5(status, body)
        return scroll
    }

    private var statusTv: TextView? = null
    private var bodyBox: LinearLayout? = null

    /** 本机自算 TOP5（AmbushRank，与 PC `_ambush_rank.py` 同口径）；无候选时回落到 PC 下发的名单。 */
    private fun loadTop5(status: TextView, body: LinearLayout) {
        status.text = "⏳ 本机自算中（抄底 × ETF持仓 × 高息 × ETF低吸）…"
        viewLifecycleOwner.lifecycleScope.launch {
            val rows = try {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    AmbushRank.rank(requireContext(), 5)
                }
            } catch (e: Exception) {
                android.util.Log.w("Ambush", "本机自算失败: ${e.message}")
                emptyList()
            }
            if (!isAdded) return@launch
            body.removeAllViews()
            if (rows.isEmpty()) {
                val pc = readPcTop5()
                if (pc.isNotEmpty()) {
                    status.text = "本机暂无候选，显示 PC 下发的名单（远程 → 下载 → 雷达TOP5）"
                    renderRows(body, pc)
                } else {
                    status.text = "本机暂无候选：先到「抄底」页刷新一次（生成本机抄底缓存），" +
                        "或在「高息」页点 ⟳ 刷新，再回来点「⟳ 重算」"
                }
                return@launch
            }
            status.text = "本机自算 · ${rows.size} 只 · 多路共振加权（与 PC _ambush_rank 同口径）"
            renderRows(body, rows)
        }
    }

    private fun renderRows(body: LinearLayout, rows: List<AmbushRank.Row>) {
        val ctx = requireContext()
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
            body.addView(card, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(6) })
        }
    }

    /** PC 下发兜底：远程 → 下载 → 雷达TOP5（PC `_ambush_rank.py --save --upload`）。 */
    private fun readPcTop5(): List<AmbushRank.Row> {
        val out = ArrayList<AmbushRank.Row>()
        try {
            val f = File(requireContext().filesDir, "ambush_top5.json")
            if (!f.exists()) return out
            val arr = JSONObject(f.readText()).optJSONArray("items") ?: return out
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                out.add(AmbushRank.Row(
                    code = o.optString("code"), name = o.optString("name"),
                    score = o.optDouble("score", 0.0), price = o.optDouble("price", 0.0),
                    zone = o.optString("zone", "—"), reason = o.optString("reason"),
                    sources = listOf("PC")
                ))
            }
        } catch (e: Exception) {
            android.util.Log.w("Ambush", "读取 PC 雷达名单失败: ${e.message}")
        }
        return out
    }
}