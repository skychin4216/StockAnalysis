package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.trading.PositionSync
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale

/**
 * 持仓 → 波段（2026-12-19 镜像 PC `TradeWorkbenchTab(mode="swing")`）。
 *
 * 只列逐票操作方式为「波段」的持仓：趋势没走完一直持有；走平前兆/高位滞涨/大盘弱→先减半，
 * 跌破MA20/MA20下行→清仓（建议由 [PositionAdvice.advice] 模式 swing 统一给出，双端同口径）。
 * 数据只用本机 Room（real_positions + daily_snapshot）。
 */
class SwingHoldingsFragment : Fragment(), WorkbenchRefreshable {

    override fun refreshWorkbench() = refresh()

    private data class Row(
        val code: String, val name: String, val qty: Int, val cost: Double,
        val price: Double, val pnl: Double, val action: String, val line: String
    )

    private lateinit var statusTv: TextView
    private lateinit var tableHost: LinearLayout
    private var loading = false

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.parseColor("#F5F6F8"))
        }
        statusTv = TextView(ctx).apply {
            text = "波段持仓加载中…"
            textSize = 11f
            setTextColor(Color.parseColor("#8A8F98"))
            setPadding(dp(2), dp(2), 0, dp(4))
        }
        root.addView(statusTv)
        // 2026-12-27：PC 波段建议卡（本机缓存，通知格式），优先于本机空态显示
        PcTradeCardsStore.renderView(ctx, "swing")?.let { cards ->
            root.addView(cards, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val scroll = ScrollView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hscroll = HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = true
            addView(tableHost)
        }
        scroll.addView(hscroll, android.widget.FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        root.addView(scroll)
        refresh()
        return root
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun refresh() {
        if (loading) return
        loading = true
        val ctx = requireContext().applicationContext
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val rows = withContext(Dispatchers.IO) { load(ctx) }
                render(rows)
            } catch (e: Exception) {
                statusTv.text = "加载失败: ${e.message?.take(60)}"
            } finally {
                loading = false
            }
        }
    }

    private suspend fun load(ctx: Context): List<Row> {
        val db = StockDatabase.getInstance(ctx)
        val dao = db.dailySnapshotDao()
        val out = ArrayList<Row>()
        for (pos in db.realPositionDao().getAllActive()) {
            if (pos.quantity <= 0) continue
            if (!HoldMode.isSwing(ctx, pos.stockCode)) continue
            val full = PositionSync.full(pos.stockCode)
            val bars = runCatching { dao.getByCode(full, 120).sortedBy { it.date } }.getOrDefault(emptyList())
            val px = bars.lastOrNull()?.close?.takeIf { it > 0 } ?: pos.currentPrice
            val st = runCatching { PositionAdvice.boardState3(ctx, pos.stockCode) }.getOrNull()
            val adv = runCatching {
                PositionAdvice.advice(bars, px, st?.label ?: "中线", pos.stockCode,
                    HoldMode.SWING, pos.avgBuyPrice,
                    breadth = runCatching { MarketBreadth.current(requireContext()) }.getOrNull())
            }.getOrNull()
            val pnl = if (pos.avgBuyPrice > 0 && px > 0) (px / pos.avgBuyPrice - 1) * 100 else 0.0
            // 2026-12-19：冲高清仓计划带「所属板块指数日高预估 + 实时开盘缺口」动态调整
            var exLine: String? = null
            runCatching {
                val (idxCode, idxName) = PositionAdvice.boardIndex(pos.stockCode)
                val mBars = dao.getByCode(idxCode, 60).sortedBy { it.date }
                var gap = 0.0
                var hasGap = false
                val mq = com.chin.stockanalysis.strategy.trade.trading.TradingApi.RealtimeQuoteProvider
                    .quote(idxCode)
                if (mq != null && mq.prevClose > 0) {
                    gap = (mq.price / mq.prevClose - 1.0) * 100.0
                    hasGap = true
                }
                val eh = PositionAdvice.exitHighPlan(bars, px, pos.quantity,
                    mktBars = mBars, mktGapPct = gap, mktName = idxName, hasGap = hasGap)
                if (eh.ok) exLine = eh.line
            }
            // 2026-12-19 条件概率择时提示（尚未拉升时剩余时段达 +1% 概率；与 PC t_position 同口径）
            val nowHH = java.time.LocalTime.now().format(
                java.time.format.DateTimeFormatter.ofPattern("HH:mm"))
            val prevC = bars.dropLast(1).lastOrNull()?.close ?: 0.0
            val gainPct = if (prevC > 0 && px > 0) maxOf(0.0, (px / prevC - 1.0) * 100.0) else 0.0
            val ta = runCatching {
                IntradayTiming.shouldWait(ctx, nowHH, gainPct, st?.label ?: "中线")
            }.getOrNull()
            val timingLine = if (ta != null && ta.ok) "\n" + ta.line else ""
            // 2026-12-31：寻找机会卖出（按票最低浮盈；走弱信号即使未达也可卖，镜像 PC seek_sell.py）
            val sellLine = runCatching {
                if (!SeekSellGate.enabled(ctx, pos.stockCode)) "" else {
                    val r = SeekSellGate.evaluate(pos.avgBuyPrice, px,
                        minGainPct = SeekSellGate.minGainFor(ctx, pos.stockCode), snaps = bars)
                    if (r.action == "SEEK_SELL") "\n📤 " + r.why else ""
                }
            }.getOrDefault("")
            out.add(Row(pos.stockCode, pos.stockName.ifBlank { pos.stockCode.takeLast(6) },
                pos.quantity, pos.avgBuyPrice, px, pnl,
                cnOf(adv), (adv?.line ?: "—") + (if (exLine != null) "\n$exLine" else "") + timingLine + sellLine))
        }
        return out
    }

    private fun cnOf(adv: PositionAdvice.Adv?): String {
        if (adv == null || !adv.ok) return "—"
        return when (adv.action) {
            "HOLD_SWING" -> "波段持有"
            "SELL_HALF" -> "见顶减半"
            "SELL_MORE" -> "大盘转弱减仓"
            "SELL", "SELL_ALL" -> "波段清仓"
            else -> adv.action
        }
    }

    private fun cell(ctx: Context, txt: String, wDp: Int, bold: Boolean = false,
                     color: Int = Color.parseColor("#263238")): TextView =
        TextView(ctx).apply {
            text = txt
            textSize = 11.5f
            maxLines = 2
            setTextColor(color)
            if (bold) setTypeface(null, Typeface.BOLD)
            setPadding(dp(3), dp(3), dp(3), dp(3))
            layoutParams = LinearLayout.LayoutParams(dp(wDp), ViewGroup.LayoutParams.WRAP_CONTENT)
        }

    private fun render(rows: List<Row>) {
        val ctx = requireContext()
        tableHost.removeAllViews()
        statusTv.text = "波段持仓 ${rows.size} 只（趋势持有·见顶减半/清仓）"
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1"))
        }
        for ((t, w) in listOf("名称(代码)" to 92, "持仓" to 58, "成本" to 56, "现价" to 56,
                "盈亏%" to 58, "建议" to 360)) {
            head.addView(cell(ctx, t, w, bold = true, color = Color.parseColor("#546E7A")))
        }
        tableHost.addView(head)
        if (rows.isEmpty()) {
            tableHost.addView(cell(ctx, "暂无波段模式持仓（在 持仓→编辑持仓→操作方式 选择波段）",
                500, color = Color.parseColor("#9E9E9E")))
            return
        }
        for (r in rows) {
            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                setBackgroundColor(Color.WHITE)
                setPadding(0, dp(2), 0, dp(2))
            }
            row.addView(cell(ctx, "${r.name}(${r.code.takeLast(6)})", 92))
            row.addView(cell(ctx, "${r.qty}股", 58))
            row.addView(cell(ctx, "%.2f".format(Locale.US, r.cost), 56))
            row.addView(cell(ctx, "%.2f".format(Locale.US, r.price), 56))
            row.addView(cell(ctx, "%+.2f%%".format(Locale.US, r.pnl), 58,
                color = if (r.pnl > 0) Color.parseColor("#C62828")
                        else if (r.pnl < 0) Color.parseColor("#2E7D32") else Color.parseColor("#263238")))
            val advTxt = if (r.line.length > 90) r.line.take(90) else r.line
            row.addView(cell(ctx, "${r.action}｜$advTxt", 360,
                color = Color.parseColor("#37474F")))
            tableHost.addView(row)
        }
    }
}
