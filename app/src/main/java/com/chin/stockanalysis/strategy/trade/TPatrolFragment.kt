package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.trading.PositionSync
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.time.LocalDate
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

/**
 * 做T巡诊（2026-12-19 镜像 PC `AutoQuant/ui/gui/t_patrol_tab.py`）。
 *
 * 把「做T」与「巡诊」结合，服务反复做T的持仓票：
 *  - 四大指数卡：上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001；
 *  - 逐票：T信号数、已配对、胜率%、累计盈亏、今日盈亏、最近T时间；
 *  - 点行 → 明细（时间/方向/价格/数量/配对价/盈亏/状态）+ 近60日收盘走势（红买绿卖标记）。
 * 数据全部为 APK 本机 Room（t_trade_records + t_trade_recommendations + daily_snapshot），
 * 不读 PC 推送包/COS（遵守 apk-pc-data-scope）。
 */
class TPatrolFragment : Fragment(), WorkbenchRefreshable {

    override fun refreshWorkbench() = refresh()

    private data class IdxCard(val name: String, val code: String, val price: Double,
                               val chgPct: Double, val ok: Boolean)

    private data class PatrolRow(
        val code: String, var name: String, var signals: Int = 0, var closed: Int = 0,
        var win: Int = 0, var profit: Double = 0.0, var today: Double = 0.0,
        var last: String = "", val records: MutableList<TTradeRecordEntity> = mutableListOf()
    )

    private data class PatrolData(val idx: List<IdxCard>, val rows: List<PatrolRow>,
                                  val pickNote: String = "")

    private lateinit var idxHost: LinearLayout
    private lateinit var statusTv: TextView
    private lateinit var btnRefresh: Button
    private lateinit var summaryTable: LinearLayout
    private lateinit var detailHost: LinearLayout
    private lateinit var trendView: PatrolTrendView
    private lateinit var detailTitle: TextView

    private var rows: List<PatrolRow> = emptyList()
    private var curCode: String = ""
    private var loading: Boolean = false

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.parseColor("#F5F6F8"))
        }

        // ── 四大指数卡 ──
        idxHost = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        for ((nm, code) in IDX) {
            val card = TextView(ctx).apply {
                tag = code
                text = nm
                textSize = 10.5f
                gravity = Gravity.CENTER
                setTextColor(Color.parseColor("#263238"))
                setPadding(dp(4), dp(5), dp(4), dp(5))
                maxLines = 2
                background = GradientDrawable().apply {
                    cornerRadius = dp(6).toFloat()
                    setColor(Color.WHITE)
                    setStroke(dp(1), Color.parseColor("#DDE3EA"))
                }
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    setMargins(dp(2), 0, dp(2), dp(4))
                }
            }
            idxHost.addView(card)
        }
        root.addView(idxHost)

        // ── 控制条：刷新 + 状态行 ──
        val ctrl = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        btnRefresh = Button(ctx).apply {
            text = "刷新"; textSize = 12f
            minHeight = 0; minimumHeight = 0; minWidth = 0; minimumWidth = 0
            setPadding(dp(12), dp(4), dp(12), dp(4))
            isAllCaps = false
            setOnClickListener { refresh() }
        }
        ctrl.addView(btnRefresh)
        statusTv = TextView(ctx).apply {
            text = "做T巡诊加载中…"
            textSize = 11f
            setTextColor(Color.parseColor("#8A8F98"))
            setPadding(dp(8), 0, 0, 0)
            maxLines = 2
        }
        ctrl.addView(statusTv, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        root.addView(ctrl)

        // ── 内容区（纵向滚）──
        val scroll = ScrollView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            isFillViewport = false
        }
        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = android.widget.FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        summaryTable = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val sumHScroll = HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = true
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            addView(summaryTable)
        }
        body.addView(sumHScroll)

        detailTitle = TextView(ctx).apply {
            text = "明细"
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#37474F"))
            setPadding(dp(2), dp(8), 0, dp(2))
        }
        body.addView(detailTitle)

        trendView = PatrolTrendView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(150)).apply {
                setMargins(0, 0, 0, dp(4))
            }
        }
        body.addView(trendView)

        detailHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val detHScroll = HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = true
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            addView(detailHost)
        }
        body.addView(detHScroll)

        scroll.addView(body)
        root.addView(scroll)
        refresh()
        return root
    }

    // ───────────────────────── 数据 ─────────────────────────

    private fun refresh() {
        if (loading) return
        loading = true
        runCatching { btnRefresh.isEnabled = false }
        val ctx = requireContext().applicationContext
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val data = withContext(Dispatchers.IO) { loadData(ctx) }
                renderIdx(data.idx)
                rows = data.rows
                renderSummary()
                val sig = rows.sumOf { it.signals }
                val cls = rows.sumOf { it.closed }
                statusTv.text = "做T巡诊 %d 只（信号 %d｜已配对 %d）%s".format(
                    rows.size, sig, cls, data.pickNote)
                if (rows.isNotEmpty()) {
                    val pick = rows.firstOrNull { it.code == curCode } ?: rows.first()
                    selectRow(pick)
                } else {
                    detailHost.removeAllViews()
                    trendView.setData(emptyList(), emptyList())
                    detailTitle.text = "明细（暂无做T记录）"
                }
            } catch (e: Exception) {
                statusTv.text = "加载失败: ${e.message?.take(60)}"
            } finally {
                loading = false
                runCatching { btnRefresh.isEnabled = true }
            }
        }
    }

    private suspend fun loadData(ctx: Context): PatrolData {
        val db = StockDatabase.getInstance(ctx)
        val dao = db.dailySnapshotDao()
        val idx = IDX.map { (name, code) ->
            val bars = runCatching { dao.getByCode(code, 30).sortedBy { it.date } }.getOrDefault(emptyList())
            if (bars.size >= 2) {
                val cur = bars.last().close
                val prev = bars[bars.size - 2].close
                IdxCard(name, code, cur, if (prev > 0) (cur / prev - 1) * 100 else 0.0, cur > 0)
            } else IdxCard(name, code, 0.0, 0.0, false)
        }
        val recs = runCatching { db.tTradeRecordDao().getRecentAll(1000) }.getOrDefault(emptyList())
        val recommends = runCatching { db.tTradeRecommendationDao().getRecentAll(1000) }.getOrDefault(emptyList())
        val names = runCatching {
            db.realPositionDao().getAllActive().associate { PositionSync.bare(it.stockCode) to it.stockName }
        }.getOrDefault(emptyMap())
        val today = LocalDate.now().toString()
        val map = LinkedHashMap<String, PatrolRow>()
        fun rowOf(code0: String, name0: String): PatrolRow {
            val b = PositionSync.bare(code0).ifBlank { code0.takeLast(6) }
            val r = map.getOrPut(b) { PatrolRow(b, names[b]?.takeIf { it.isNotBlank() } ?: name0.ifBlank { b }) }
            if ((r.name == b || r.name.isBlank()) && name0.isNotBlank()) r.name = name0
            return r
        }
        for (r in recommends) {
            val x = rowOf(r.stockCode, r.stockName)
            x.signals += 1
            val d = r.tradeDate.take(19)
            if (d > x.last) x.last = d
        }
        for (r in recs) {
            val x = rowOf(r.stockCode, r.stockName)
            x.signals += 1
            x.records.add(r)
            val d = r.tradeDate.take(19)
            if (d > x.last) x.last = d
            if (r.status == "CLOSED") {
                x.closed += 1
                x.profit += r.profit
                if (r.profit > 0) x.win += 1
                if (r.tradeDate.take(10) == today) x.today += r.profit
            }
        }
        val rows = map.values.sortedWith(
            compareByDescending<PatrolRow> { it.closed }.thenByDescending { it.signals }
        )
        // 2026-12-19 用户问「QMT 持仓超标，选股信号如何巡诊」：
        // autoBuyNew 因超仓不建仓时把候选写入 pick_patrol.json（JSON 数组）；这里按入选价回看 D+1~D+5 最高价
        //（成功=窗口内最高 ≥ 入选价×1.001，与 PickSignalLedger 同口径；纯本机日线，不读 PC 数据）。
        val pickNote = runCatching {
            val f = File(ctx.filesDir, "pick_patrol.json")
            if (!f.exists()) "" else {
                val since = LocalDate.now().minusDays(30).toString()
                val arr = JSONArray(f.readText())
                val items = (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }
                    .filter { it.optString("date") >= since }
                    .distinctBy { it.optString("date") + "|" + it.optString("code") }
                if (items.isEmpty()) "" else {
                    var win = 0; var cnt = 0; var sumHi = 0.0
                    for (o in items) {
                        val code = o.optString("code")
                        val day0 = o.optString("date")
                        val bars = runCatching {
                            dao.getByCode(PositionSync.full(code), 30).sortedBy { it.date }
                        }.getOrDefault(emptyList())
                        if (bars.isEmpty()) continue
                        val i0 = bars.indexOfFirst { it.date.take(10) >= day0 }
                        if (i0 < 0) continue
                        val base = if (o.optDouble("price", 0.0) > 0) o.optDouble("price", 0.0) else bars[i0].close
                        if (base <= 0) continue
                        val hi = bars.drop(i0).take(6).map { it.high }.maxOrNull() ?: 0.0
                        if (hi <= 0) continue
                        val pct = (hi / base - 1) * 100
                        cnt++; sumHi += pct
                        if (pct >= 0.1) win++
                    }
                    if (cnt <= 0) "｜选股信号仅巡诊 ${items.size} 只（待日线回填）"
                    else "｜选股信号仅巡诊 %d 只：成功%d(%d%%) 均最高%+.1f%%".format(
                        cnt, win, Math.round(win * 100.0 / cnt), sumHi / cnt)
                }
            }
        }.getOrDefault("")
        return PatrolData(idx, rows, pickNote)
    }

    // ───────────────────────── 渲染 ─────────────────────────

    private fun renderIdx(idx: List<IdxCard>) {
        for ((i, c) in idx.withIndex()) {
            val tv = idxHost.getChildAt(i) as? TextView ?: continue
            if (c.ok) {
                tv.text = "%s %.2f\n%+.2f%%".format(c.name, c.price, c.chgPct)
                tv.setTextColor(Color.parseColor(if (c.chgPct >= 0) "#D32F2F" else "#2E7D32"))
            } else {
                tv.text = "%s\n—".format(c.name)
                tv.setTextColor(Color.parseColor("#9E9E9E"))
            }
        }
    }

    private fun renderSummary() {
        summaryTable.removeAllViews()
        val head = listOf("代码", "名称", "T信号", "已配对", "胜率%", "累计盈亏", "今日盈亏", "最近T时间")
        summaryTable.addView(tableRow(head, SUM_W, header = true, onClick = null))
        for (r in rows) {
            val wr = if (r.closed > 0) "%.0f".format(Locale.US, r.win * 100.0 / r.closed) else "—"
            val cells = listOf(
                r.code, r.name, r.signals.toString(), r.closed.toString(), wr,
                "%+.2f".format(Locale.US, r.profit), "%+.2f".format(Locale.US, r.today),
                r.last.take(16)
            )
            summaryTable.addView(tableRow(cells, SUM_W, header = false, onClick = { selectRow(r) },
                colorCol = mapOf(5 to r.profit, 6 to r.today),
                highlight = r.code == curCode))
        }
    }

    private fun tableRow(cells: List<String>, widths: IntArray, header: Boolean,
                         onClick: (() -> Unit)?, colorCol: Map<Int, Double> = emptyMap(),
                         highlight: Boolean = false): LinearLayout {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor(
                if (header) "#ECEFF1" else if (highlight) "#FFF3E0" else "#FFFFFF"))
            setPadding(dp(4), dp(4), dp(4), dp(4))
            if (onClick != null) {
                isClickable = true
                setOnClickListener { onClick() }
            }
        }
        for ((i, txt) in cells.withIndex()) {
            val w = widths.getOrElse(i) { 56 }
            val tv = TextView(ctx).apply {
                text = txt
                textSize = if (header) 11f else 11.5f
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.END
                gravity = Gravity.CENTER_VERTICAL
                if (header) {
                    setTextColor(Color.parseColor("#546E7A"))
                    setTypeface(null, Typeface.BOLD)
                } else {
                    val num = colorCol[i]
                    setTextColor(when {
                        num != null && num > 0 -> Color.parseColor("#C62828")
                        num != null && num < 0 -> Color.parseColor("#2E7D32")
                        else -> Color.parseColor("#263238")
                    })
                }
                setPadding(dp(3), 0, dp(3), 0)
                layoutParams = LinearLayout.LayoutParams(dp(w), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            row.addView(tv)
        }
        return row
    }

    private fun selectRow(r: PatrolRow) {
        curCode = r.code
        // 重新着色选中行
        renderSummary()
        val recs = r.records.sortedByDescending { it.tradeDate + it.createdAt.toString().padStart(14, '0') }
        detailTitle.text = "明细 · ${r.name}(${r.code}) 已配对${r.closed}笔 胜率${
            if (r.closed > 0) "%.0f%%".format(Locale.US, r.win * 100.0 / r.closed) else "—"
        }"
        detailHost.removeAllViews()
        val head = listOf("时间", "方向", "价格", "数量", "配对价", "盈亏", "状态")
        detailHost.addView(tableRow(head, DET_W, header = true, onClick = null))
        for (x in recs) {
            val cells = listOf(
                x.tradeDate.take(16),
                sideCn(x.tradeType),
                "%.2f".format(Locale.US, x.price),
                x.quantity.toString(),
                if (x.status == "CLOSED") "%.2f".format(Locale.US, x.pairedPrice) else "—",
                if (x.status == "CLOSED") "%+.2f".format(Locale.US, x.profit) else "—",
                statusCn(x.status)
            )
            detailHost.addView(tableRow(cells, DET_W, header = false, onClick = null,
                colorCol = mapOf(5 to x.profit)))
        }
        if (recs.isEmpty()) {
            detailHost.addView(TextView(requireContext()).apply {
                text = "暂无做T执行明细"
                textSize = 11f
                setTextColor(Color.parseColor("#9E9E9E"))
                setPadding(dp(4), dp(6), 0, dp(6))
            })
        }
        // 走势：本机日线近 60 根收盘 + 做T日期标记（买=红 / 卖=绿）
        val ctx = requireContext().applicationContext
        val code = r.code
        val marks = recs.map { it.tradeDate.take(10) to (it.tradeType == "T_BUY" || it.tradeType == "RT_BUY") }
        viewLifecycleOwner.lifecycleScope.launch {
            val pts = withContext(Dispatchers.IO) {
                runCatching {
                    val bars = StockDatabase.getInstance(ctx).dailySnapshotDao()
                        .getByCode(PositionSync.full(code), 90).sortedBy { it.date }
                    bars.takeLast(60).filter { it.close > 0 }.map { it.date.take(10) to it.close }
                }.getOrDefault(emptyList())
            }
            // 防止快速连点时旧结果覆盖新选中
            if (curCode == code) trendView.setData(pts, marks)
        }
    }

    private fun sideCn(t: String): String = when (t) {
        "T_BUY" -> "正T买"; "T_SELL" -> "正T卖"; "RT_SELL" -> "反T卖"; "RT_BUY" -> "反T买回"
        else -> t
    }

    private fun statusCn(s: String): String = when (s) {
        "OPEN" -> "未配对"; "CLOSED" -> "已配对"; else -> s
    }

    companion object {
        private val IDX = listOf(
            "上证" to "sh000001", "科创50" to "sh000688",
            "创业板" to "sz399006", "深证成指" to "sz399001"
        )
        private val SUM_W = intArrayOf(58, 76, 46, 46, 46, 62, 62, 98)
        private val DET_W = intArrayOf(92, 62, 56, 50, 56, 58, 56)
    }
}

/** 轻量走势：近 60 日收盘折线 + 做T日期标记（红=买 / 绿=卖），纯 Canvas 绘制。 */
private class PatrolTrendView(ctx: Context) : View(ctx) {
    private var pts: List<Pair<String, Double>> = emptyList()
    private var marks: List<Pair<String, Boolean>> = emptyList()
    private val density = ctx.resources.displayMetrics.density
    private val lineP = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeWidth = 1.6f * density
        color = Color.parseColor("#1565C0")
    }
    private val gridP = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#E3E8EE"); strokeWidth = 1f
    }
    private val txtP = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#78848F"); textSize = 10f * density
    }
    private val redP = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#D32F2F") }
    private val greenP = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#2E7D32") }
    private val bgP = Paint().apply { color = Color.parseColor("#FFFFFF") }

    fun setData(points: List<Pair<String, Double>>, markList: List<Pair<String, Boolean>>) {
        pts = points
        marks = markList
        invalidate()
    }

    override fun onDraw(c: Canvas) {
        super.onDraw(c)
        c.drawRect(0f, 0f, width.toFloat(), height.toFloat(), bgP)
        if (pts.size < 2) {
            c.drawText("暂无日线走势", 12f * density, height / 2f, txtP)
            return
        }
        val padL = 8f * density
        val padR = 8f * density
        val padT = 16f * density
        val padB = 8f * density
        val w = width - padL - padR
        val h = height - padT - padB
        val ys = pts.map { it.second }
        val lo = ys.min(); val hi = ys.max()
        val span = if (hi - lo > 1e-6) hi - lo else 1.0
        for (k in 0..3) {
            val y = padT + h * k / 3f
            c.drawLine(padL, y, padL + w, y, gridP)
        }
        val path = android.graphics.Path()
        val xs = FloatArray(pts.size)
        val yd = FloatArray(pts.size)
        for (i in pts.indices) {
            xs[i] = padL + w * i / (pts.size - 1).toFloat()
            yd[i] = padT + ((hi - pts[i].second) / span * h).toFloat()
            if (i == 0) path.moveTo(xs[i], yd[i]) else path.lineTo(xs[i], yd[i])
        }
        c.drawPath(path, lineP)
        val idxByDate = pts.mapIndexed { i, p -> p.first to i }.toMap()
        for ((d, buy) in marks) {
            val i = idxByDate[d] ?: continue
            c.drawCircle(xs[i], yd[i], 3.6f * density, if (buy) redP else greenP)
        }
        c.drawText("高 %.2f  低 %.2f  ·  红=买 / 绿=卖".format(hi, lo),
            padL, 11f * density, txtP)
    }
}
