package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.common.StockReportHelper
import com.chin.stockanalysis.config.UiTheme
import com.chin.stockanalysis.strategy.leader.LeaderCore
import com.chin.stockanalysis.strategy.leader.LeaderPipeline
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 🐉 龙头战法（日线可实现版）
 *
 * 规则来源：腾讯云开发者社区《量化占比过半之后，龙头战法选股策略已经变了》、
 * 新浪财经游资复盘系列、华安证券《涨停板背后的 Alpha：首板回调策略》等公开资料，
 * 归纳为「板块梯队 + 连板高度 + 量能 + 封板质量 + 情绪周期 + 5日线纪律」。
 */
class LeaderFragment : Fragment() {

    private lateinit var pipeline: LeaderPipeline
    private lateinit var content: LinearLayout
    private lateinit var statusTv: TextView
    private var data: LeaderPipeline.ScanData? = null
    private var lastBacktest: LeaderCore.BacktestResult? = null
    private var busy = false

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        pipeline = LeaderPipeline(ctx)
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(UiTheme.bgColor(ctx))
        }
        val scroll = ScrollView(ctx)
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(20))
        }
        scroll.addView(box)
        root.addView(scroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
        ))

        box.addView(tv("🐉 龙头战法（日线版）", UiTheme.textPrimary(ctx), 16f, true))
        box.addView(hint(
            "核心：只做「板块梯队 ≥3 家涨停」里辨识度最高的那只。" +
            "买入靠确认（首板/二板放量、首阴缩量低吸、回踩5日线），卖出靠纪律（断板、破5日线、板块退潮）。" +
            "情绪冰点/退潮期空仓，发酵期加仓。🔗 徽章 = SSA多头 / 缠论三买 / BB上穿MA6 / OBV / 筹码低位集中，徽章越多共振越强。"
        ))

        val btnRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, dp(4))
        }
        btnRow.addView(actionBtn("🔄 扫描今日", UiTheme.BLUE) { onScan() })
        btnRow.addView(actionBtn("⬇ 更新数据", UiTheme.ORANGE) { onUpdate() })
        btnRow.addView(actionBtn("🧪 回测", UiTheme.GREEN) { onBacktest() })
        btnRow.addView(actionBtn("📖 战法", Color.parseColor("#6A1B9A")) { showRules() })
        box.addView(btnRow)

        statusTv = TextView(ctx).apply {
            textSize = 11.5f; setTextColor(UiTheme.textSecondary(ctx))
            setPadding(dp(2), dp(2), dp(2), dp(4))
            text = "就绪：先「⬇ 更新数据」补齐日线，再「🔄 扫描今日」。"
        }
        box.addView(statusTv)

        content = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(content)

        lifecycleScope.launch {
            val cached = withContext(Dispatchers.IO) { pipeline.loadCache() }
            if (cached != null) {
                data = cached
                render(cached)
                statusTv.text = "已载入上次扫描（${cached.date}）。点「🔄 扫描今日」刷新。"
            }
        }
        return root
    }

    // ───────────────────────── 操作 ─────────────────────────

    private fun onScan() {
        if (busy) return
        busy = true
        status("⏳ 读取本地日线并扫描…")
        lifecycleScope.launch {
            try {
                val pool = pipeline.currentPool()
                val d = pipeline.scanLocal(pool) { done, total ->
                    if (done % 20 == 0 || done == total) status("⏳ 扫描 $done/$total")
                }
                if (d == null) { status("⚠️ 本地无日线数据，请先点「⬇ 更新数据」"); return@launch }
                data = d
                lastBacktest = null
                render(d)
                status("✅ 扫描完成：${d.date} · ${d.scanned}/${d.total} 票有数据")
            } catch (e: Exception) {
                status("⚠️ 扫描失败：${e.message}")
            } finally { busy = false }
        }
    }

    private fun onUpdate() {
        if (busy) return
        busy = true
        status("⏳ 联网补拉日线（首次较慢，可切后台）…")
        lifecycleScope.launch {
            try {
                val pool = pipeline.currentPool()
                val ok = pipeline.updateData(pool) { done, total, code ->
                    if (done % 10 == 0 || done == total) status("⏳ 更新 $done/$total：$code")
                }
                status("✅ 数据更新完成 $ok/${pool.size} 票，开始扫描…")
                val d = pipeline.scanLocal(pool) { done, total ->
                    if (done % 20 == 0 || done == total) status("⏳ 扫描 $done/$total")
                }
                if (d != null) {
                    data = d
                    lastBacktest = null
                    render(d)
                    status("✅ 完成：${d.date} · ${d.scanned}/${d.total} 票")
                }
            } catch (e: Exception) {
                status("⚠️ 更新失败：${e.message}")
            } finally { busy = false }
        }
    }

    private fun onBacktest() {
        val d = data
        if (d == null || d.barsByCode.isEmpty()) {
            status("请先「🔄 扫描今日」（回测使用当前扫描载入的日线）"); return
        }
        if (busy) return
        busy = true
        status("⏳ 回测中（首板 + 板块梯队≥3 + 量比≥1.5，断板/破MA5卖出）…")
        lifecycleScope.launch {
            try {
                val r = pipeline.backtest(d)
                lastBacktest = r
                render(d)
                status("✅ 回测完成：${r.trades.size} 笔")
            } catch (e: Exception) {
                status("⚠️ 回测失败：${e.message}")
            } finally { busy = false }
        }
    }

    // ───────────────────────── 渲染 ─────────────────────────

    private fun render(d: LeaderPipeline.ScanData) {
        val ctx = requireContext()
        content.removeAllViews()

        // ① 情绪周期
        content.addView(card {
            val e = d.emotion
            it.addView(tv("🌡 市场情绪 · ${e.stage}", stageColor(e.stage), 14f, true))
            it.addView(tv("建议仓位：${e.position}", UiTheme.textPrimary(ctx), 12.5f, true))
            it.addView(tv(
                "涨停 ${e.limitUpCount} 家 · 最高 ${e.maxBoards} 板 · 昨日涨停股今日均 ${"%.1f".format(e.yesterdayAvg)}%",
                UiTheme.textSecondary(ctx), 11.5f, false
            ))
            it.addView(tv(e.note, UiTheme.textSecondary(ctx), 11.5f, false))
        })

        // ② 板块梯队
        content.addView(card {
            it.addView(tv("🏗 板块梯队 Top8（按涨停家数）", UiTheme.BLUE, 13f, true))
            if (d.sectors.isEmpty()) {
                it.addView(tv("今日无板块形成涨停梯队", UiTheme.textSecondary(ctx), 11.5f, false))
            }
            d.sectors.take(8).forEachIndexed { i, s ->
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(3), 0, dp(3))
                }
                row.addView(tv("${i + 1}. ${s.name}", UiTheme.textPrimary(ctx), 12f, false).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.4f)
                })
                row.addView(tv("涨停 ${s.limitUp}", UiTheme.RED, 11.5f, true).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 0.9f)
                })
                row.addView(tv("均 ${"%.1f".format(s.avgPct)}%", pctColor(s.avgPct), 11.5f, false).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                row.addView(tv("龙头 ${s.leaderName} ${s.leaderBoards}板", UiTheme.textSecondary(ctx), 11f, false).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.5f)
                })
                it.addView(row)
            }
        })

        // ③ 龙头候选
        content.addView(card {
            it.addView(tv("🎯 龙头候选 Top${d.candidates.size}", UiTheme.ORANGE, 13f, true))
            if (d.candidates.isEmpty()) {
                it.addView(tv(
                    "今日无符合条件的目标。龙头战法允许空仓——没有板块梯队就休息。",
                    UiTheme.textSecondary(ctx), 11.5f, false
                ))
            }
            d.candidates.forEachIndexed { i, c ->
                val s = c.stat
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(0, dp(5), 0, dp(5))
                    setOnClickListener {
                        StockReportHelper.showReportDialog(
                            this@LeaderFragment, s.code, c.name, c.sector?.name
                        )
                    }
                }
                val line1 = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                }
                line1.addView(tv("${i + 1}. ${c.name}", UiTheme.textPrimary(ctx), 12.5f, true).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                line1.addView(tv("${"%.0f".format(c.score)} 分", UiTheme.BLUE, 12f, true))
                row.addView(line1)
                row.addView(tv(
                    "${s.code} · ${c.sector?.name ?: "无板块"} · ${c.buyType}" +
                        if (c.watchOnly) " · ⚠️只观察" else "",
                    if (c.watchOnly) UiTheme.ORANGE else UiTheme.textSecondary(ctx), 11f, false
                ))
                row.addView(tv(
                    "涨 ${"%.1f".format(s.pct)}% · 连板 ${s.boards} · 量比 ${"%.1f".format(s.volRatio)}" +
                        " · 20日 ${"%.0f".format(s.ret20)}%" +
                        (if (s.isLimitUp) " · ${if (s.isFirstBoard) "首板" else if (s.isSecondBoard) "二板" else "${s.boards}板"}" else ""),
                    UiTheme.textSecondary(ctx), 11f, false
                ))
                if (c.badges.isNotEmpty()) {
                    val warn = c.badges.any { it.contains("⚠️") }
                    row.addView(tv(
                        "🔗 " + c.badges.joinToString(" · "),
                        if (warn) UiTheme.ORANGE else UiTheme.BLUE, 11f, true
                    ))
                }
                if (c.reasons.isNotEmpty()) {
                    row.addView(tv("· " + c.reasons.joinToString("；"), UiTheme.textSecondary(ctx), 10.5f, false))
                }
                it.addView(row)
            }
        })

        // ④ 卖出预警
        content.addView(card {
            it.addView(tv("⚠️ 龙头走弱预警（持仓者看）", UiTheme.GREEN, 13f, true))
            if (d.warnings.isEmpty()) {
                it.addView(tv("暂无断板/破位预警", UiTheme.textSecondary(ctx), 11.5f, false))
            }
            d.warnings.take(12).forEach { (s, reason) ->
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(3), 0, dp(3))
                    setOnClickListener {
                        StockReportHelper.showReportDialog(
                            this@LeaderFragment, s.code, d.names[s.code] ?: s.code, d.sectorOf[s.code]
                        )
                    }
                }
                row.addView(tv("${d.names[s.code] ?: s.code}(${s.code})", UiTheme.textPrimary(ctx), 11.5f)
                    .apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) })
                row.addView(tv(reason, UiTheme.GREEN, 11f, true))
                it.addView(row)
            }
        })

        // ⑤ 回测
        lastBacktest?.let { r ->
            content.addView(card {
                it.addView(tv("🧪 简化日线回测（${"%.1f".format(r.years)} 年）", UiTheme.GREEN, 13f, true))
                it.addView(tv(
                    "交易 ${r.trades.size} 笔 · 胜率 ${"%.0f".format(r.winRate)}% · 均值 ${"%.2f".format(r.avgRet)}%" +
                        " · 中位 ${"%.2f".format(r.medianRet)}%",
                    UiTheme.textPrimary(ctx), 12f, true
                ))
                it.addView(tv(
                    "最好 ${"%.1f".format(r.best)}% · 最差 ${"%.1f".format(r.worst)}% · 逐笔复利 ${"%.0f".format(r.cumulative)}%",
                    UiTheme.textSecondary(ctx), 11.5f, false
                ))
                it.addView(tv(
                    "口径：首板（20日无涨停）+ 板块涨停≥3 + 量比≥1.5 → 次日开盘买入；断板/跌破MA5 → 次日开盘卖出；单边 0.08%。",
                    UiTheme.textSecondary(ctx), 10.5f, false
                ))
                it.addView(tv(
                    "⚠️ 日线回测不含盘中封板/炸板细节，收益偏乐观，仅用于验证规则方向。",
                    UiTheme.ORANGE, 10.5f, false
                ))
            })
        }
    }

    private fun showRules() {
        val ctx = requireContext()
        val body = """
🐉 龙头战法（归纳版）

【一、什么是龙头】
不是涨得最多的票，而是资金共识最强、对板块最有号召力的票。
板块涨它先涨，板块调整它抗跌，板块二波它还能带队，退潮时最后一个倒下。

【二、识别（4 个维度）】
1. 题材地位：板块内最先启动，带动同题材跟涨
2. 走势强度：涨幅、连板高度、封板时间领先板块
3. 量能结构：上涨放量、回调缩量，量比 1.5~3 最健康
4. 资金认可：主力持续流入，换手充分但不崩

量化硬条件（本页扫描口径）：
· 同板块当日涨停 ≥ 3 家（形成梯队，不单兵作战）
· 连板高度板块第一 / 涨幅前列
· 量比 ≥ 1.5，收盘位置 ≥ 0.9（封板扎实）
· 20 日涨幅 > 60% 或 6 板以上 → 只观察不追

【三、买点】
1. 打板确认：首板/二板放量 + 板块共振，次日竞价高开 3~5% 小仓试，二板加仓
2. 首阴低吸：连板股第一根阴线，缩量（量 < 昨日 0.8）且不破 5 日线
3. 回踩低吸：趋势龙头（MA5>MA10>MA20）缩量回踩 5 日线

【四、卖点（纪律优先）】
1. 断板：昨日涨停、今日未封住 → 次日开盘卖
2. 收盘跌破 5 日线 → 无条件减/清仓
3. 高位放量滞涨（20 日涨 >40%、量比 >2、当日涨 <2%）→ 减仓
4. 板块退潮（板块涨停数由 ≥3 骤降到 ≤1）→ 清仓
5. 6 板后只看不买，7 板次日低开概率大

【五、情绪周期与仓位】
· 冰点（涨停 <4 家）：0~1 成，只做首板试错
· 修复（4~9 家）：3 成，做板块龙头首板/二板
· 发酵（10~19 家）：5~7 成，抱紧龙头
· 高潮（≥20 家）：3 成，边拉边出
· 退潮（昨日涨停股今日均跌 >2%）：0~1 成，空仓

【六、风控】
· 单票仓位固定，不满仓单押
· 进场前定止损（跌破 5 日线/亏损 5%），无条件执行
· 高位缩量加速板不接力
· 连续亏损后降仓，避免情绪交易

【七、OBV 研究报告（48票·279个首板样本）】
· OBV 创 20 日新高的首板：规则持有平均 +3.03%（基准 +0.48%），但胜率仅 45%
  → 属"赔率型"信号：少数大牛股拉高均值，需配合板块梯队
· OBV 多头（站上20日均线）+ 价格 20 日低位：5 日平均 +2.00%，胜率 61%
  → 属"蓄势型"信号，适合低吸不适合打板
· 单纯 OBV 斜率无参考价值
结论：OBV 只作辅助徽章，不能单独作为买入依据。

【八、筹码峰研究报告（257个首板样本）】
· 只看"高度集中"会骗人：宽度<20% 组规则 +1.35%，但 5 日为 -0.54%（多是高位套牢盘）
· 低位 + 集中（获利盘<50% 且 90%成本宽度<20%）：5日 +1.27%、规则 +2.11%、胜率 57%
· 单峰占比>8%：5日 +1.19%、胜率 62%，但持有转负 → 适合快进快出
· 获利盘>80%（高位）：5日 -0.79%、胜率仅 30% → 追板负期望，徽章会标 ⚠️
结论：筹码峰可用于"低位蓄势"确认；高位获利盘密集时应回避追板。

资料来源：腾讯云开发者社区《量化占比过半之后，龙头战法选股策略已经变了》、
新浪财经游资复盘系列、华安证券《涨停板背后的 Alpha：首板回调策略》。
        """.trimIndent()
        val tv = TextView(ctx).apply {
            text = body; textSize = 12f; setTextColor(UiTheme.textPrimary(ctx))
            setPadding(dp(16), dp(12), dp(16), dp(12)); setLineSpacing(dp(3).toFloat(), 1f)
        }
        val scroll = ScrollView(ctx).apply { addView(tv) }
        androidx.appcompat.app.AlertDialog.Builder(ctx)
            .setTitle("龙头战法 · 交易规则")
            .setView(scroll)
            .setPositiveButton("知道了", null)
            .show()
    }

    // ───────────────────────── 小工具 ─────────────────────────

    private fun stageColor(stage: String): Int = when {
        stage.contains("冰点") -> UiTheme.BLUE
        stage.contains("修复") -> UiTheme.BLUE
        stage.contains("发酵") -> UiTheme.RED
        stage.contains("高潮") -> UiTheme.ORANGE
        else -> UiTheme.GREEN
    }

    private fun pctColor(v: Double): Int =
        if (v > 0) UiTheme.RED else if (v < 0) UiTheme.GREEN else UiTheme.textSecondary(requireContext())

    private fun hint(t: String): TextView = TextView(requireContext()).apply {
        text = t; textSize = 11.5f; setTextColor(UiTheme.textSecondary(requireContext()))
        setPadding(dp(2), dp(2), dp(2), dp(4)); setLineSpacing(dp(2).toFloat(), 1f)
    }

    private fun tv(t: String, color: Int, size: Float, bold: Boolean = false): TextView =
        TextView(requireContext()).apply {
            text = t; textSize = size; setTextColor(color)
            if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(0, dp(1), 0, dp(1))
        }

    private fun actionBtn(label: String, color: Int, onClick: () -> Unit): Button =
        Button(requireContext()).apply {
            text = label; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(color)
            setPadding(dp(2), 0, dp(2), 0)
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { onClick() }
        }

    private fun card(build: (LinearLayout) -> Unit): LinearLayout {
        val ctx = requireContext()
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                setColor(UiTheme.cardBgColor(ctx))
                cornerRadius = dp(8).toFloat()
                setStroke(dp(1), UiTheme.dividerColor(ctx))
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(6) }
            build(this)
        }
    }

    private fun status(t: String) {
        if (!isAdded) return
        view?.post { statusTv.text = t }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()
}
