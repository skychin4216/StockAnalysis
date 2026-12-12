package com.chin.stockanalysis.ui

import android.graphics.Color
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.abs

/**
 * 板块轮动热力图（股票 → K线趋势 → 轮动）。
 *
 * 展示不同时间周期内热门板块的涨跌幅，一眼看出板块轮动规律：
 * - 行（Y）：热门板块（行业 + 概念，按综合得分取前 25）
 * - 列（X）：今日 / 5日 / 10日 / 20日 涨跌幅
 * - 颜色：红=涨、绿=跌，深浅=幅度
 *
 * 数据来源：东方财富即时行情（行业=2、概念=3）。优先用 App 运行时已刷新的缓存池
 * （EastMoneyHotSectorSource.industrySectors / conceptSectors，由「热门行情」页 3 分钟刷新），
 * 缓存为空时即时拉取，保证本页独立也能出图。
 */
class SectorRotationChartFragment : Fragment() {

    private var webView: WebView? = null
    private lateinit var statusTv: TextView
    private lateinit var retryBtn: Button

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            setPadding(12, 12, 12, 12)
        }

        root.addView(TextView(ctx).apply {
            text = "🔄 板块轮动热力图"
            textSize = 16f
            setTextColor(Color.parseColor("#333333"))
            setPadding(0, 0, 0, 4)
        })

        statusTv = TextView(ctx).apply {
            textSize = 11f
            setTextColor(Color.parseColor("#888888"))
            setPadding(0, 0, 0, 8)
        }
        root.addView(statusTv)

        val wv = WebView(ctx).apply {
            settings.javaScriptEnabled = false
            setBackgroundColor(Color.WHITE)
        }
        root.addView(wv, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        webView = wv

        retryBtn = Button(ctx).apply {
            text = "重试"
            visibility = View.GONE
            setOnClickListener { loadRotationData() }
        }
        root.addView(retryBtn)

        loadRotationData()
        return root
    }

    private fun loadRotationData() {
        statusTv.text = "正在加载板块轮动数据…"
        retryBtn.visibility = View.GONE
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                // 1) 优先用运行中已刷新的缓存池（行业 + 概念）
                var sectors = (EastMoneyHotSectorSource.industrySectors +
                        EastMoneyHotSectorSource.conceptSectors).distinctBy { it.name }
                // 2) 缓存为空则即时直拉（本页独立也能出图）
                if (sectors.isEmpty()) {
                    val src = EastMoneyHotSectorSource()
                    sectors = (src.fetchSectorsByTypeDirect(2, 30) +
                            src.fetchSectorsByTypeDirect(3, 30)).distinctBy { it.name }
                }
                if (sectors.isEmpty()) {
                    // 2026-10-29：东财 push2delay 本机经常整段超时（logcat 里成片
                    // HttpRetry: unexpected end of stream）→ 原先直接「请稍后重试」= 页面永远空。
                    // 现在降级用本机 sector_daily_record（板块日记录，无网络也可用）离线出图。
                    val offline = offlineRows()
                    withContext(Dispatchers.Main) {
                        if (!isAdded) return@withContext
                        if (offline.isEmpty()) {
                            statusTv.text = "暂无板块数据（实时与离线板块日记录都为空），请稍后重试"
                            retryBtn.visibility = View.VISIBLE
                        } else {
                            webView?.loadDataWithBaseURL(
                                "file:///android_asset/", buildHeatmapHtml(offline),
                                "text/html", "UTF-8", null
                            )
                            statusTv.text = "共 ${offline.size} 个板块 | 离线模式：本机板块日记录" +
                                "（东财实时不可达，颜色=涨跌幅，红涨绿跌）"
                        }
                    }
                    return@launch
                }

                val top = sectors.sortedByDescending { it.compositeScore }.take(25)
                // 10日/29日 涨跌幅 clist 接口不提供，需从板块日K推算（并行拉取，约 25 次）
                statusTv.text = "正在计算板块 10日/29日 涨跌幅…"
                val src = EastMoneyHotSectorSource()
                val changes = coroutineScope {
                    val ds = top.mapTo(mutableListOf()) { s ->
                        async(Dispatchers.IO) { s.code to src.fetchBoardNdayChanges(s.code) }
                    }
                    ds.awaitAll().toMap()
                }
                val rows = top.map { s ->
                    RotationRow(
                        name = s.name,
                        today = s.changePercent,
                        d5 = s.change5d,
                        d10 = changes[s.code]?.first ?: 0.0,
                        d20 = changes[s.code]?.second ?: 0.0
                    )
                }
                val html = buildHeatmapHtml(rows)
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    webView?.loadDataWithBaseURL(
                        "file:///android_asset/", html, "text/html", "UTF-8", null
                    )
                    val hasNday = changes.values.any { it.first != 0.0 || it.second != 0.0 }
                    statusTv.text =
                        "共 ${rows.size} 个板块 | 来源：东方财富实时行情（颜色=涨跌幅，红涨绿跌）" +
                            if (hasNday) " | 含 10日/20日" else "（10日/20日 行情获取失败，仅今日/5日）"
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    statusTv.text = "载入失败：${e.message?.take(60)}"
                    retryBtn.visibility = View.VISIBLE
                }
            }
        }
    }

    /**
     * 离线兜底：用本机 `sector_daily_record`（最近 25 个交易日的板块日记录）合成轮动表。
     *
     * 为什么需要：本页数据全走东财 `push2delay`，而该域名在手机上经常整段超时
     * （logcat 成片 `HttpRetry: unexpected end of stream on https://push2delay.eastmoney.com`），
     * 原先拿不到就直接「请稍后重试」→ 用户看到的是加载很久后一个重试按钮、永远没图。
     * 板块日记录是收盘时本地落库的，不依赖网络，正好当兜底。
     */
    private suspend fun offlineRows(): List<RotationRow> {
        return try {
            val dao = com.chin.stockanalysis.stock.database.StockDatabase
                .getInstance(requireContext()).sectorDailyRecordDao()
            val recs = dao.getRecentDays(25)
            if (recs.isEmpty()) return emptyList()
            val dates = recs.map { it.date }.distinct().sortedDescending()
            fun cum(list: List<com.chin.stockanalysis.strategy.backtest.SectorDailyRecordEntity>, n: Int): Double {
                val win = dates.take(n).toSet()
                val pick = list.filter { it.date in win }
                if (pick.isEmpty()) return 0.0
                var f = 1.0
                pick.forEach { f *= (1 + it.changePct / 100.0) }
                return (f - 1) * 100
            }
            recs.groupBy { it.sectorCode }.values.mapNotNull { lst ->
                val latest = lst.firstOrNull { it.date == dates.first() } ?: return@mapNotNull null
                val name = latest.sectorName.ifBlank { latest.sectorCode }
                RotationRow(name, latest.changePct, cum(lst, 5), cum(lst, 10), cum(lst, 20))
            }.sortedByDescending { it.today }.take(25)
        } catch (e: Exception) {
            android.util.Log.w("SectorRotation", "离线板块日记录读取失败: ${e.message}")
            emptyList()
        }
    }

    private fun escapeHtml(s: String): String =
        s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    /** 一行轮动数据（今日/5日/10日/20日涨跌幅，%）。实时与离线数据都归一到这里，渲染只认它。 */
    private data class RotationRow(
        val name: String, val today: Double, val d5: Double, val d10: Double, val d20: Double
    ) {
        fun v(i: Int) = when (i) {
            0 -> today; 1 -> d5; 2 -> d10; 3 -> d20; else -> 0.0
        }
    }

    private fun buildHeatmapHtml(rows: List<RotationRow>): String {
        val cols = listOf("今日", "5日", "10日", "20日")
        fun getv(s: RotationRow, i: Int) = s.v(i)
        val allVals = rows.flatMap { r -> (0..3).map { getv(r, it) } }.filter { it != 0.0 }
        var maxAbs = 5.0
        for (x in allVals) {
            val a = abs(x)
            if (a > maxAbs) maxAbs = a
        }
        if (maxAbs < 3.0) maxAbs = 3.0

        fun colorFor(v: Double): String {
            if (v == 0.0) return "#F2F2F2"
            val ratio = abs(v) / maxAbs
            val r = if (ratio > 1.0) 1.0 else ratio
            val t = (r * 200 + 55).toInt().coerceIn(55, 255)
            return if (v > 0) "rgb(255,${255 - t},${255 - t})" else "rgb(${255 - t},255,${255 - t})"
        }
        fun txtColor(v: Double): String =
            if (v == 0.0) "#999999" else if (abs(v) / maxAbs > 0.7) "#FFFFFF" else "#222222"

        val sb = StringBuilder()
        sb.append("<!DOCTYPE html><html><head><meta charset='utf-8'><style>")
        sb.append("body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:8px;background:#fff;}")
        sb.append("table{border-collapse:collapse;width:100%;font-size:12px;}")
        sb.append("th,td{border:1px solid #E0E0E0;padding:4px 6px;text-align:center;}")
        sb.append("th{background:#FAFAFA;color:#666;font-weight:600;}")
        sb.append("td.name{text-align:left;color:#333;font-weight:600;white-space:nowrap;}")
        sb.append(".legend{margin-top:8px;font-size:11px;color:#888;}")
        sb.append("</style></head><body>")
        sb.append("<table><tr><th>板块</th>")
        cols.forEach { sb.append("<th>$it</th>") }
        sb.append("</tr>")
        for (r in rows) {
            sb.append("<tr><td class='name'>").append(escapeHtml(r.name)).append("</td>")
            for (i in 0..3) {
                val v = getv(r, i)
                val txt = if (v == 0.0) "—" else "${"%.1f".format(v)}%"
                sb.append("<td style='background:${colorFor(v)};color:${txtColor(v)}'>$txt</td>")
            }
            sb.append("</tr>")
        }
        sb.append("</table>")
        sb.append("<div class='legend'>深红=大涨 | 浅红=小涨 | 浅绿=小跌 | 深绿=大跌 | —=无数据</div>")
        sb.append("</body></html>")
        return sb.toString()
    }

    override fun onDestroyView() {
        super.onDestroyView()
        webView?.destroy()
        webView = null
    }
}
