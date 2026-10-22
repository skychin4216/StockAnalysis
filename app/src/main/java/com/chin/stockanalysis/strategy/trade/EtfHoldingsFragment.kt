package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * 2026-10-21：ETF 持仓成分页（mode 9）。
 * 读取 assets/data/_etf_holdings.json（EtfHoldingsStore），展示每个宽基/行业 ETF 的
 * 前十大重仓股表格（股票 / 占比% / 操作），作为短线/中线/长线选股的参考输入源之一。
 */
class EtfHoldingsFragment : Fragment() {
    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(6), dp(10), dp(6))
        }
        val scroll = ScrollView(ctx)
        val inner = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        scroll.addView(
            inner,
            ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        )
        root.addView(
            scroll,
            ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        )
        lifecycleScope.launch(Dispatchers.IO) {
            val j = runCatching { EtfHoldingsStore.load(ctx) }.getOrNull()
            withContext(Dispatchers.Main) {
                if (j == null) {
                    inner.addView(TextView(ctx).apply {
                        text = "ETF持仓成分读取失败"
                        setTextColor(Color.RED)
                        textSize = 12f
                    })
                    return@withContext
                }
                render(j, inner, ctx)
            }
        }
        return root
    }

    private fun render(j: JSONObject, inner: LinearLayout, ctx: Context) {
        val funds = j.optJSONArray("funds") ?: run {
            inner.addView(TextView(ctx).apply {
                text = "无 ETF 持仓数据"
                setTextColor(Color.parseColor("#90A4AE"))
                textSize = 12f
            })
            return
        }
        for (i in 0 until funds.length()) {
            val f = funds.optJSONObject(i) ?: continue
            val code = f.optString("code", "")
            val name = f.optString("name", "")
            val theme = f.optString("theme", "")
            val top = f.optJSONArray("top") ?: continue
            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(8), dp(6), dp(8), dp(6))
                setBackgroundColor(Color.parseColor("#0E1116"))
                val lp = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
                )
                lp.setMargins(0, 0, 0, dp(8))
                layoutParams = lp
            }
            card.addView(TextView(ctx).apply {
                text = "$name($code)" + if (theme.isNotBlank()) " · $theme" else ""
                textSize = 13f
                setTextColor(Color.parseColor("#FFB74D"))
                setPadding(0, 0, 0, dp(4))
            })
            card.addView(etfRow(ctx, "股票", "占比%", "操作", header = true))
            for (k in 0 until top.length()) {
                val s = top.optJSONObject(k) ?: continue
                val sname = s.optString("name", "?")
                val scode = s.optString("code", "")
                val ratio = s.optDouble("ratio", Double.NaN)
                val ctype = s.optString("chg_type", "")
                val cpct = s.optDouble("chg_pct", Double.NaN)
                val ratioTxt = if (ratio.isNaN()) "—" else "%.2f".format(ratio)
                val chgTxt = ctype + if (cpct.isNaN()) "" else "%+.2f".format(cpct)
                card.addView(etfRow(ctx, "$sname($scode)", ratioTxt, chgTxt, header = false))
            }
            inner.addView(card)
        }
    }

    private fun etfRow(
        ctx: Context, c1: String, c2: String, c3: String, header: Boolean
    ): LinearLayout {
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val col1 = TextView(ctx).apply {
            text = c1; textSize = 10f; gravity = Gravity.START; setPadding(0, 2, 0, 2)
        }
        val col2 = TextView(ctx).apply {
            text = c2; textSize = 10f; gravity = Gravity.CENTER; setPadding(dp(4), 2, dp(4), 2)
        }
        val col3 = TextView(ctx).apply {
            text = c3; textSize = 10f; gravity = Gravity.END; setPadding(0, 2, 0, 2)
        }
        if (header) {
            col1.setTextColor(Color.parseColor("#90A4AE"))
            col2.setTextColor(Color.parseColor("#90A4AE"))
            col3.setTextColor(Color.parseColor("#90A4AE"))
        } else {
            col1.setTextColor(Color.parseColor("#E0E0E0"))
            col2.setTextColor(Color.parseColor("#B0BEC5"))
            col3.setTextColor(Color.parseColor("#80CBC4"))
        }
        val w1 = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.4f)
        val w2 = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        val w3 = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        row.addView(col1, w1); row.addView(col2, w2); row.addView(col3, w3)
        return row
    }

    private fun dp(v: Int): Int =
        (v * requireContext().resources.displayMetrics.density).toInt()
}
