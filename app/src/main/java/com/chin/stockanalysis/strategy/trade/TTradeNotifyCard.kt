package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.strategy.analysis.TechTags
import com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore
import com.chin.stockanalysis.strategy.topology.nodes.InstHoldingsStore
import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * ## 做T通知「富卡片」组装（2026-09-26 用户需求）
 *
 * ### 问题
 * 原做T通知只有 `周期 / 价格 / 数量 / 区间 / 原因` 几行，用户点开看不到"这只票是什么情况"，
 * 希望像**盘中选股推送**那样带上：股票名称、代码、主力成本、所属 ETF、趋势图、VOL、机构股…
 *
 * ### 做法：复用现成数据源，不另起口径
 * | 字段 | 来源 | 与谁同口径 |
 * |---|---|---|
 * | 趋势图(↑上涨·形态) / RSI6 / SAR / MACD / OBV / 跌后K / 距60日高 | [PickTechTable.buildRow] | **盘中选股推送表**同一套 TechTags |
 * | 机构股(A·机构加仓/B·机构参与/C·散户票) | [InstHoldingsStore.gradeLabel] | PC `_publish_candidates._inst_cell` |
 * | 所属 ETF | `data/_etf_holdings.json`（[EtfHoldingsStore]） | PC `_etf_holdings.py` 生成的前五重仓覆盖 |
 * | VOL 量比 / 成交额 | `TechTags.volumeRatio` + `daily_snapshot.amount` | — |
 * | 主力成本 | **20 日成交量加权均价 VWAP20**（本地 K 线估算，标注口径） | PC 精确口径见 `smalltools/_vp.py` |
 * | 主力净流入 | `daily_snapshot.main_net_inflow`（万元） | 东财口径 |
 *
 * 任一数据源缺失都只跳过那一行，**绝不影响做T信号本身的推送**。
 */
object TTradeNotifyCard {

    /**
     * 组装一条做T通知正文（纯文本，系统通知与通知中心共用）。
     *
     * @param signal 做T信号（[TTradeSignal] 已自带 名称/代码/价格/区间/形态/量比 等）
     * @param periodLabel 周期中文名（短线/中线/…）
     */
    suspend fun build(ctx: Context, signal: TTradeSignal, periodLabel: String): String {
        val code6 = signal.stockCode.filter { it.isDigit() }.takeLast(6)
        val sb = StringBuilder()

        // ── ① 标的名（名称 + 代码，用户点名要）──
        sb.appendLine("📌 ${signal.stockName}（$code6）· $periodLabel")

        // 本地 K 线（做T周期票一般都有；缺了后面的技术行会自动跳过）
        val snaps = loadCandles(ctx, signal.stockCode, 30)
        val last = snaps.lastOrNull()
        // 库里真实 code（sh600519 形式）——做T信号可能只带 6 位，技术表要用库内格式
        val dbCode = last?.code ?: signal.stockCode

        // ── ② 执行信息 ──
        sb.appendLine(
            "价格 %.3f → 目标 %.3f | %d股 | 预期 %+.2f%%".format(
                signal.suggestedPrice, signal.targetPrice, signal.quantity, signal.expectedProfitPct
            )
        )
        when {
            signal.inLowZone && signal.lowZoneHigh > 0 ->
                sb.appendLine("🎯 低吸区 %.2f~%.2f（可大胆买）".format(signal.lowZoneLow, signal.lowZoneHigh))
            signal.inHighZone && signal.highZoneLow > 0 ->
                sb.appendLine("🎯 高抛区 %.2f~%.2f（可大胆卖）".format(signal.highZoneLow, signal.highZoneHigh))
            signal.lowZoneHigh > 0 || signal.highZoneLow > 0 ->
                sb.appendLine(
                    "区间 低%.2f~%.2f / 高%.2f~%.2f".format(
                        signal.lowZoneLow, signal.lowZoneHigh, signal.highZoneLow, signal.highZoneHigh
                    )
                )
        }

        // ── ③ 技术面（与盘中选股推送表同一套口径）──
        val row = runCatching {
            PickTechTable.buildRow(
                StockDatabase.getInstance(ctx), dbCode, signal.stockName, "做T", ctx
            )
        }.getOrNull()
        sb.appendLine("── 技术面 ──")
        if (row != null) {
            sb.appendLine("趋势图: ${row.trend}   RSI6 %.1f".format(row.rsi6))
            sb.appendLine("MACD ${row.macd} | OBV ${row.obv} | SAR ${row.sar}")
            sb.appendLine("跌后K ${row.kline} | 距60日高 %.1f%%".format(-row.dd60))
        }
        // 信号侧形态（做T引擎自己算的），与技术列互补
        if (signal.patternName.isNotBlank()) {
            sb.appendLine("形态: ${signal.patternName}（置信度 ${signal.confidence}）")
        }

        // ── ④ VOL：量比 + 成交额 ──
        if (snaps.size >= 6) {
            val vols = snaps.map { it.volume.toDouble() }
            val vr = runCatching { TechTags.volumeRatio(vols) }.getOrDefault(signal.volumeRatio)
            sb.appendLine("VOL 量比 %.2f | 成交额 %s".format(vr, humanAmount(last?.amount ?: 0.0)))
        } else if (signal.volumeRatio > 0) {
            sb.appendLine("VOL 量比 %.2f".format(signal.volumeRatio))
        }

        // ── ⑤ 主力成本（20日 VWAP 估算）+ 主力净流入 ──
        if (snaps.size >= 5) {
            val win = snaps.takeLast(20)
            val amountSum = win.sumOf { it.close * it.volume }
            val volSum = win.sumOf { it.volume.toDouble() }
            if (volSum > 0) {
                val vwap = amountSum / volSum
                val cur = last?.close ?: 0.0
                val dev = if (vwap > 0) (cur - vwap) / vwap * 100 else 0.0
                sb.appendLine("主力成本(20日VWAP) %.2f（现价 %+.1f%%）".format(vwap, dev))
            }
        }
        val flow = last?.mainNetInflow ?: 0.0
        if (flow != 0.0) {
            sb.appendLine("主力净流入 %+,.0f万元".format(flow))
        }

        // ── ⑥ 机构股（季报级，与 PC 推送表同口径）──
        val inst = runCatching { InstHoldingsStore.gradeLabel(ctx, code6) }.getOrDefault("—")
        sb.appendLine("机构股: $inst")

        // ── ⑦ 所属 ETF（前五重仓覆盖）──
        val etf = etfNamesOf(ctx, code6)
        if (etf.isNotBlank()) sb.appendLine("所属ETF: $etf")

        // ── ⑧ 原因收尾 ──
        sb.append("原因: ${signal.reason}")
        return sb.toString().trim()
    }

    /**
     * 读本地 K 线，并做 **code 格式回退**：
     * `daily_snapshot.code` 统一是 `sh600519` 形式，而做T信号有时只带 6 位（或 `600519.SH`）。
     * 先按原样查，不够 6 根再按「位数补 sh/sz 前缀」重试，取更全的那份。
     */
    private suspend fun loadCandles(
        ctx: Context,
        code: String,
        n: Int
    ): List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity> {
        val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
        val direct = runCatching { dao.getByCode(code, n) }.getOrDefault(emptyList())
        if (direct.size >= 6) return direct.sortedBy { it.date }
        val c6 = code.filter { it.isDigit() }.takeLast(6)
        if (c6.length == 6) {
            val prefix = when (c6.first()) {
                '6', '5', '9' -> "sh"
                '0', '1', '2', '3' -> "sz"
                else -> null
            }
            if (prefix != null) {
                val alt = runCatching { dao.getByCode("$prefix$c6", n) }.getOrDefault(emptyList())
                if (alt.size > direct.size) return alt.sortedBy { it.date }
            }
        }
        return direct.sortedBy { it.date }
    }

    /**
     * 个股「所属 ETF」：读 `data/_etf_holdings.json`（PC `_etf_holdings.py` 生成）
     * 的 `stocks[code].funds` 反查基金名称，最多列 [max] 只。
     */
    private fun etfNamesOf(ctx: Context, code6: String, max: Int = 3): String = try {
        val j = EtfHoldingsStore.load(ctx)
        val funds = j?.optJSONArray("funds")
        val st = j?.optJSONObject("stocks")?.optJSONObject(code6)
        val codes = st?.optJSONArray("funds")
        if (funds == null || codes == null) {
            ""
        } else {
            val nameOf = HashMap<String, String>()
            for (i in 0 until funds.length()) {
                val f = funds.optJSONObject(i) ?: continue
                val c = f.optString("code")
                if (c.isNotBlank()) nameOf[c] = f.optString("name")
            }
            val names = ArrayList<String>()
            for (i in 0 until codes.length()) {
                val nm = nameOf[codes.optString(i)]
                if (!nm.isNullOrBlank()) names.add(nm)
            }
            when {
                names.isEmpty() -> ""
                names.size > max -> names.take(max).joinToString(" / ") + " 等${names.size}只"
                else -> names.joinToString(" / ")
            }
        }
    } catch (_: Exception) {
        ""
    }

    /** 成交额人话化：≥1亿 → x.xx亿；≥1万 → x.x万。 */
    private fun humanAmount(v: Double): String = when {
        v >= 1e8 -> "%.2f亿".format(v / 1e8)
        v >= 1e4 -> "%.1f万".format(v / 1e4)
        v > 0 -> "%.0f".format(v)
        else -> "—"
    }
}
