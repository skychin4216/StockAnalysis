package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.util.Log
import android.view.Gravity
import android.view.View
import android.widget.TableLayout
import androidx.appcompat.app.AlertDialog
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * ## 长线量化 Tab — 持仓 6 月到 1 年+，价值投资
 *
 * 核心特点：
 * - 策略池：LONG 周期（低估值、基本面筛选、机构增持、行业龙头护城河）
 * - 持仓周期：6 个月 ~ 1 年+
 * - 最大持仓：5 只
 * - 卖出规则：基本面恶化 / 估值过高
 * - 数据频率：周K + 季报
 * - 分析重心：深度基本面
 *
 * onCreateView / initEngine / DAG Pipeline / 回溯测试 已由基类 QuantFragmentBase 统一提供。
 */
class LongTermQuantFragment : QuantFragmentBase() {
    /** 周期独立账户：模拟买入落到「长线」账户，与持仓 tab(main/quant_auto/IDx) 隔离（2026-10-07 修复） */
    override var accountId = "LongTermQuant"

    companion object {
        private const val TAG = "LongTermQuant"
        private const val MAX_HOLDINGS = 5
        private const val OVERVALUED_PE = 80.0
        private const val OVERVALUED_PB = 10.0
    }

    override fun getQuantType() = "LongTermQuant"
    override val positionTitlePrefix = "长线"
    override fun getDefaultUseCaseId() = "long_term"

    override fun onBuildClick(saveAsAiOnly: Boolean) {
        runDagPipeline(
            holdingPeriod = HoldingPeriod.LONG,
            useCaseId = pendingUseCaseId ?: "long_term",
            orderType = "long_term",
            importDays = 60,
            titlePrefix = "长线",
            saveAsAiOnly = saveAsAiOnly,
            seedStageOutputs = pendingSeedStageOutputs,
            parallelMode = pendingParallelMode
        )
    }

    override fun onFittingClick() {
        showFittingParamsReport(titlePrefix = "长线")
    }

    override fun onBacktrackClick() {
        runHistoricalBacktrack(
            holdingPeriod = HoldingPeriod.LONG,
            tradingDays = 60,
            titlePrefix = "长线",
            extraInfo = "持仓: 6月-1年+ | 卖出: 基本面恶化 / 估值过高"
        )
    }

    override fun onClearClick() { clearData() }

    // ── buildUI ──

    override fun buildUI() {
        addTitleRow(getString(com.chin.stockanalysis.R.string.title_long_system))
        rootLayout.addView(createExecLogPanel())
        rootLayout.addView(createButtonRow())
        addSeparator()
        rootLayout.addView(createContentScrollArea())

        refreshPositions()

        // 2026-10-11：连跌榜（APK 本地窄池扫描：我们的持仓+自选+备选池+AI精选+ETF持仓top，≥8连跌 Top60）
        // 放在持仓下方，参考 ETF 页「今日可低吸信号/接近低吸区」的 view 风格。
        rootLayout.addView(QuantUiKit.titleRow(requireContext(), QuantUiKit.DARK,
            "📉 连跌榜（≥8连跌 超跌 · APK本地扫描）", textSize = 13f, topPaddingDp = 6))
        downStreakTable = QuantUiKit.table(requireContext(), QuantUiKit.DARK, downColHead, downColW, rootLayout,
            tip = "← 可左右滑动 → 连跌=连续收盘下跌天数 · 区间跌%=连跌段累计跌幅 · 量比=连跌段均量/前段均量 · 近期低=连跌段最低收盘",
            withHeader = false)
        refreshDownStreak()
    }

    override fun getPeriodTipText(): String = "💎 持仓6月-1年+ | 最多${MAX_HOLDINGS}只 | 深度基本面"

    // ═══════════════════════════════════════════════════
    // 📉 连跌榜（APK 本地窄池扫描，2026-10-11）
    // 宇宙 = 我们的持仓 + 自选 + 备选池 + AI精选 + ETF持仓top（assets/data/_etf_holdings.json 各 ETF 成分并集）
    // 规则：连续收盘下跌 ≥8 天 → 候选；按 连跌天数降序 / 区间跌幅升序 取 Top60
    private lateinit var downStreakTable: TableLayout
    private val downColHead = listOf("名称", "代码", "连跌", "区间跌%", "收盘", "量比", "近期低")
    private val downColW = intArrayOf(88, 78, 44, 70, 62, 50, 66)

    private data class DownStreakRow(
        val code: String, val name: String, val streak: Int,
        val dropPct: Double, val close: Double, val vr: Double, val recentLow: Double
    )

    private fun refreshDownStreak() {
        lifecycleScope.launch {
            val rows = withContext(Dispatchers.IO) { scanDownStreak() }
            if (!isAdded) return@launch
            fillDownStreakTable(rows)
        }
    }

    private suspend fun scanDownStreak(): List<DownStreakRow> {
        val ctx = requireContext()
        val db = StockDatabase.getInstance(ctx)
        val codes = LinkedHashSet<String>()
        runCatching { db.realPositionDao().getAll() }.getOrDefault(emptyList()).forEach { codes.add(it.stockCode) }
        runCatching { db.userWatchlistDao().getBySource("自选") }.getOrDefault(emptyList()).forEach { codes.add(it.stockCode) }
        runCatching { db.userWatchlistDao().getBySource("备选池") }.getOrDefault(emptyList()).forEach { codes.add(it.stockCode) }
        runCatching { db.aiSelectedStockDao().getAll() }.getOrDefault(emptyList()).forEach { codes.add(it.stockCode) }
        runCatching { loadEtfHoldingCodes(ctx) }.getOrDefault(emptySet()).forEach { codes.add(it) }

        val out = ArrayList<DownStreakRow>()
        for (code in codes) {
            val snaps = runCatching { db.dailySnapshotDao().getByCode(code, 45) }.getOrDefault(emptyList())
                .sortedBy { it.date }
            if (snaps.size < 9) continue
            val (streak, row) = computeStreak(code, snaps)
            if (streak >= 8) out.add(row)
        }
        out.sortWith(compareByDescending<DownStreakRow> { it.streak }.thenBy { it.dropPct })
        return out.take(60)
    }

    private fun computeStreak(code: String, snaps: List<DailySnapshotEntity>): Pair<Int, DownStreakRow> {
        val n = snaps.size
        var streak = 0
        for (i in (n - 1) downTo 1) {
            if (snaps[i].close < snaps[i - 1].close) streak++ else break
        }
        val end = n - 1
        val base = snaps[end - streak].close
        val last = snaps[end]
        val dropPct = if (base > 0) (last.close / base - 1.0) * 100.0 else 0.0
        val streakVol = (end - streak + 1..end).map { snaps[it].volume }.average()
        val prevVol = if (end - streak >= streak)
            (end - 2 * streak + 1..end - streak).map { snaps[it].volume }.average() else streakVol
        val vr = if (prevVol > 0) streakVol / prevVol else 0.0
        val recentLow = (end - streak + 1..end).minOfOrNull { snaps[it].low } ?: last.close
        return streak to DownStreakRow(code, last.name, streak, dropPct, last.close, vr, recentLow)
    }

    private fun loadEtfHoldingCodes(ctx: android.content.Context): Set<String> {
        val set = LinkedHashSet<String>()
        try {
            ctx.assets.open("data/_etf_holdings.json").use { s ->
                val obj = JSONObject(s.bufferedReader().readText())
                val keys = obj.keys()
                while (keys.hasNext()) {
                    val etf = obj.optJSONObject(keys.next()) ?: continue
                    val hs = etf.optJSONArray("holdings") ?: continue
                    for (i in 0 until hs.length()) {
                        val c = hs.optJSONObject(i)?.optString("code", "") ?: continue
                        if (c.isNotBlank()) set.add(c)
                    }
                }
            }
        } catch (_: Exception) { }
        return set
    }

    private fun fillDownStreakTable(rows: List<DownStreakRow>) {
        downStreakTable.removeAllViews()
        if (rows.isEmpty()) {
            downStreakTable.addView(QuantUiKit.emptyHint(requireContext(), QuantUiKit.DARK,
                "  （当前无连跌≥8天的个股；或本地日K快照不足）"))
            return
        }
        downStreakTable.addView(QuantUiKit.headerRow(requireContext(), QuantUiKit.DARK, downColHead, downColW))
        for (r in rows) {
            val vals = listOf(
                r.name, r.code, r.streak.toString(),
                "%.1f".format(r.dropPct), "%.2f".format(r.close),
                fmt(r.vr), "%.2f".format(r.recentLow)
            )
            downStreakTable.addView(QuantUiKit.row(
                requireContext(), QuantUiKit.DARK, vals, downColW,
                aligns = IntArray(vals.size) { if (it in 2..6) Gravity.END else Gravity.CENTER },
                colorOf = { idx, v -> downCellColor(idx, v) },
                onClick = { showDownStreakDetail(r) }
            ))
        }
    }

    private fun downCellColor(idx: Int, v: String): Int = when (idx) {
        0 -> Color.parseColor("#FFE0B2")
        1 -> Color.parseColor("#CE93D8")
        2 -> { val s = v.toIntOrNull() ?: 0; if (s >= 12) Color.parseColor("#FF5252") else if (s >= 8) Color.parseColor("#FF8A65") else Color.parseColor("#FFCC00") }
        3 -> { val d = v.toDoubleOrNull() ?: 0.0; if (d <= -25) Color.parseColor("#FF5252") else if (d <= -12) Color.parseColor("#FF8A65") else Color.parseColor("#FFCC00") }
        else -> Color.parseColor("#E0E0E0")
    }

    private fun showDownStreakDetail(r: DownStreakRow) {
        val sb = StringBuilder()
        sb.appendLine("${r.name}（${r.code}）")
        sb.appendLine("连跌天数: ${r.streak}")
        sb.appendLine("区间跌幅: ${"%.1f".format(r.dropPct)}%")
        sb.appendLine("收盘: ${"%.2f".format(r.close)}")
        sb.appendLine("量比: ${"%.2f".format(r.vr)}")
        sb.appendLine("近期低: ${"%.2f".format(r.recentLow)}")
        AlertDialog.Builder(requireContext()).setTitle("📉 连跌个股")
            .setMessage(sb.toString()).setPositiveButton("知道了", null).show()
    }

    private fun fmt(v: Double): String =
        if (v == v.toLong().toDouble()) v.toLong().toString() else "%.2f".format(v)
}
