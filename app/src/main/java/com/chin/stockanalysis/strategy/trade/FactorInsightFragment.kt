package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 工作台「🧪 因子」页（mode 11）—— 2026-10-28，对齐 exe「🧪 因子」。
 *
 * ## 为什么手机版不是 PC 那套
 * PC「🧪 因子」= **158 个 Alpha158 因子的 IC/ICIR 体检 + LightGBM 排序回测**，需要
 * 150~700 只票 × 8 年面板 + lightgbm，手机端算不动、也没必要重复算（结论应沉淀到
 * `backtest_params.json` 由 PC 拟合）。所以手机端做的是**它最有价值的那一小块**：
 * **单票因子画像** —— 对一只票，用本机日线算 12 个核心因子的当前值，并给出该值在
 * 近 250 日里的**历史分位**，直接回答「这只票现在在哪些维度上极端」。
 *
 * 用途：选股清单里挑票时先看一眼——动量分位 95 的别追、反转分位 5 的才叫超跌、
 * 量比分位 90+ 说明资金已经进场。
 */
class FactorInsightFragment : Fragment() {

    private var p = QuantUiKit.DARK
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var codeEdt: EditText
    private lateinit var statusTv: TextView
    private lateinit var tableHost: LinearLayout

    /** 因子定义：名称、取数 lambda、白话解释。 */
    private data class F(val name: String, val fmt: String, val hint: String)

    private val defs = listOf(
        F("动量5", "%.2f%%", "近5日涨幅；>+8% 短线已热，注意回撤"),
        F("动量20", "%.2f%%", "近20日涨幅；趋势票核心，>+15% 属强势"),
        F("动量60", "%.2f%%", "近60日涨幅；>+30% 已走完主升，追高危险"),
        F("反转20", "%.2f%%", "= -(动量20)；分位极低=超跌，适合低吸而非追涨"),
        F("波动20", "%.2f%%", "近20日收益标准差；高波动=做T空间大但止损要更紧"),
        F("量比5/20", "%.2f", "5日均量/20日均量；>1.5 放量（资金进场或出货）"),
        F("RSI6", "%.1f", "<20 超卖 / >80 超买，低吸信号常用"),
        F("MA20乖离", "%.2f%%", "现价/MA20-1；<-5% 偏离均线过远易反抽"),
        F("距60日高", "%.2f%%", "负值=离60日高点还有多远；≈0 就是新高"),
        F("距250日高", "%.2f%%", "年内位置；>-5% 属年内高位"),
        F("振幅20", "%.2f%%", "近20日振幅中位数；做T区间宽度参考"),
        F("换手均值", "%.2f%%", "近20日换手率均值（有数据才算）")
    )

    override fun onCreateView(
        inflater: android.view.LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        p = QuantUiKit.DARK
        rootScroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
            setBackgroundColor(Color.parseColor(p.bg))
            isFillViewport = true
        }
        inner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(10), dp(10), dp(24))
        }
        rootScroll.addView(inner)

        val titleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        titleRow.addView(TextView(ctx).apply {
            text = "🧪 因子 · 单票画像"
            textSize = 15f
            setTextColor(Color.parseColor(p.title))
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        inner.addView(titleRow)

        val inputRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        codeEdt = EditText(ctx).apply {
            hint = "代码，如 600188 / sz002156"
            textSize = 13f
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine()
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        inputRow.addView(codeEdt)
        inputRow.addView(Button(ctx).apply {
            text = "📊 算因子"
            textSize = 12f
            setOnClickListener { calc() }
        })
        inner.addView(inputRow)

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(6))
        }
        inner.addView(statusTv)

        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(tableHost)

        inner.addView(QuantUiKit.note(
            ctx, p,
            "口径：全部用本机日线（daily_snapshot）离线计算，分位=当前值在近 250 日同类值中的百分位。" +
                "PC 端「🧪 因子」才是 158 因子 IC/ICIR 体检 + LGBM 排序回测（手机算不动，也没必要重复算）。" +
                "分位 ≥80 标红、≤20 标绿：极端值才是信息，中间值不必看。",
            textSize = 10f, colorHex = p.tip
        ))

        statusTv.text = "输入代码后点「📊 算因子」"
        return rootScroll
    }

    private fun calc() {
        val raw = codeEdt.text.toString().trim()
        if (raw.isEmpty()) {
            statusTv.text = "请先输代码"
            return
        }
        val code = fullCode(raw)
        statusTv.text = "正在计算 $code …"
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val res = withContext(Dispatchers.IO) { compute(code) }
                if (res == null) {
                    statusTv.text = "$code 本机无日线数据（PC 未种子该票）"
                    tableHost.removeAllViews()
                    return@launch
                }
                render(code, res)
            } catch (e: Exception) {
                Log.w(TAG, "因子计算失败: ${e.message}")
                statusTv.text = "计算失败：${e.message}"
            }
        }
    }

    private fun fullCode(b: String): String {
        val s = b.lowercase()
        if (s.length > 6) return s
        if (s.length != 6 || !s.all { it.isDigit() }) return s
        return (if (s[0] in "56") "sh" else if (s[0] in "013") "sz" else "bj") + s
    }

    /** 返回 [(因子名, 当前值, 分位0~100)]，数据不足返回 null。 */
    private suspend fun compute(code: String): List<Triple<F, Double, Double>>? {
        val dao = StockDatabase.getInstance(requireContext()).dailySnapshotDao()
        val bars = dao.getByCode(code, 420).sortedBy { it.date }
        if (bars.size < 80) return null
        val c = bars.map { it.close.toDouble() }
        val h = bars.map { it.high.toDouble() }
        val l = bars.map { it.low.toDouble() }
        val v = bars.map { it.volume.toDouble() }
        val turns = bars.map { it.turnoverRate }

        // 每个因子：先算「全序列」，再取最后一个做当前值 + 近250日分位
        val series = LinkedHashMap<String, List<Double>>()
        series["动量5"] = mom(c, 5)
        series["动量20"] = mom(c, 20)
        series["动量60"] = mom(c, 60)
        series["反转20"] = mom(c, 20).map { -it }
        series["波动20"] = volatility(c, 20)
        series["量比5/20"] = volRatio(v)
        series["RSI6"] = rsi(c, 6)
        series["MA20乖离"] = maDev(c, 20)
        series["距60日高"] = distHigh(c, h, 60)
        series["距250日高"] = distHigh(c, h, 250)
        series["振幅20"] = amp20(h, l, c)
        series["换手均值"] = ma(turns.map { it.toDouble() }, 20)

        val out = ArrayList<Triple<F, Double, Double>>()
        for (f in defs) {
            val s = series[f.name] ?: continue
            val cur = s.lastOrNull() ?: continue
            if (cur.isNaN()) continue
            val win = s.takeLast(250).filter { !it.isNaN() }
            if (win.size < 30) continue
            val le = win.count { it <= cur }
            out.add(Triple(f, cur, le * 100.0 / win.size))
        }
        return if (out.isEmpty()) null else out
    }

    // ── 指标 ──
    private fun mom(c: List<Double>, n: Int): List<Double> =
        c.indices.map { i -> if (i < n || c[i - n] == 0.0) Double.NaN else (c[i] / c[i - n] - 1) * 100 }

    private fun volatility(c: List<Double>, n: Int): List<Double> {
        val rets = c.indices.map { i -> if (i == 0 || c[i - 1] == 0.0) 0.0 else c[i] / c[i - 1] - 1 }
        return c.indices.map { i ->
            if (i < n) Double.NaN else {
                val seg = rets.subList(i - n + 1, i + 1)
                val m = seg.average()
                Math.sqrt(seg.sumOf { (it - m) * (it - m) } / seg.size) * 100
            }
        }
    }

    private fun volRatio(v: List<Double>): List<Double> =
        v.indices.map { i ->
            if (i < 20) Double.NaN else {
                val a = v.subList(i - 4, i + 1).average()
                val b = v.subList(i - 19, i + 1).average()
                if (b <= 0) Double.NaN else a / b
            }
        }

    private fun rsi(c: List<Double>, n: Int): List<Double> {
        val out = MutableList(c.size) { Double.NaN }
        if (c.size <= n) return out
        var ag = 0.0
        var al = 0.0
        for (i in 1..n) {
            val d = c[i] - c[i - 1]
            if (d > 0) ag += d else al -= d
        }
        ag /= n
        al /= n
        out[n] = if (al == 0.0) 100.0 else 100 - 100 / (1 + ag / al)
        for (i in n + 1 until c.size) {
            val d = c[i] - c[i - 1]
            ag = (ag * (n - 1) + maxOf(0.0, d)) / n
            al = (al * (n - 1) + maxOf(0.0, -d)) / n
            out[i] = if (al == 0.0) 100.0 else 100 - 100 / (1 + ag / al)
        }
        return out
    }

    private fun ma(xs: List<Double>, n: Int): List<Double> =
        xs.indices.map { i -> if (i < n - 1) Double.NaN else xs.subList(i - n + 1, i + 1).average() }

    private fun maDev(c: List<Double>, n: Int): List<Double> {
        val m = ma(c, n)
        return c.indices.map { i ->
            if (m[i].isNaN() || m[i] == 0.0) Double.NaN else (c[i] / m[i] - 1) * 100
        }
    }

    private fun distHigh(c: List<Double>, h: List<Double>, n: Int): List<Double> =
        c.indices.map { i ->
            if (i < n) Double.NaN else {
                val hi = h.subList(i - n + 1, i + 1).max()
                if (hi <= 0) Double.NaN else (c[i] / hi - 1) * 100
            }
        }

    private fun amp20(h: List<Double>, l: List<Double>, c: List<Double>): List<Double> =
        c.indices.map { i ->
            if (i < 20) Double.NaN else {
                val amps = (i - 19..i).map { j -> if (c[j] > 0) (h[j] - l[j]) / c[j] * 100 else 0.0 }
                amps.sorted()[amps.size / 2]
            }
        }

    private fun render(code: String, rows: List<Triple<F, Double, Double>>) {
        tableHost.removeAllViews()
        val name = code
        statusTv.text = "$name 因子画像（%d 个因子，分位=近250日百分位）".format(rows.size)
        val cols = listOf("因子", "当前", "分位", "读数")
        val widths = intArrayOf(76, 74, 52, 210)
        val table = QuantUiKit.table(requireContext(), p, cols, widths, tableHost)
        for ((f, cur, pct) in rows) {
            table.addView(QuantUiKit.row(
                requireContext(), p,
                listOf(f.name, String.format(java.util.Locale.US, f.fmt, cur),
                    "%.0f".format(pct), f.hint),
                widths,
                aligns = intArrayOf(Gravity.START, Gravity.END, Gravity.END, Gravity.START),
                colorOf = { idx, _ ->
                    when {
                        idx == 2 && pct >= 80 -> Color.parseColor(p.bad)
                        idx == 2 && pct <= 20 -> Color.parseColor(p.ok)
                        else -> null
                    }
                }
            ))
        }
        val strong = rows.filter { it.third >= 80 }.map { it.first.name }
        val weak = rows.filter { it.third <= 20 }.map { it.first.name }
        tableHost.addView(TextView(requireContext()).apply {
            text = "📌 极端维度：强 ${if (strong.isEmpty()) "无" else strong.joinToString("/")}" +
                " ｜ 弱 ${if (weak.isEmpty()) "无" else weak.joinToString("/")}\n" +
                "读法：动量类强 + 距高≈0 → 趋势中但别追；反转类分位极低 + RSI 低 → 才是低吸区；" +
                "量比高位要分清是资金进场还是出货（配合主力相位看）。"
            textSize = 11f
            setTextColor(Color.parseColor(p.subText))
            setLineSpacing(dp(3).toFloat(), 1f)
            setPadding(dp(2), dp(8), dp(2), 0)
        })
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    companion object {
        private const val TAG = "FactorInsight"
    }
}
