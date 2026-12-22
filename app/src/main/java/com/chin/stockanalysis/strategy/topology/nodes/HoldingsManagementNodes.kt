package com.chin.stockanalysis.strategy.topology.nodes

import android.content.Context
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.StockNameResolver
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.trade.RealPositionDao
import com.chin.stockanalysis.strategy.trade.RealPositionEntity
import kotlinx.coroutines.flow.first
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

/**
 * 持仓管理最大闭环（holdings_management usecase）APK 侧节点。
 *
 * 与 PC 端 smalltools/_holdings_mgmt.py 同源（同一份 usecases/holdings_management_usecase.xml）：
 *  - 做T信号：由 t_trade_pipeline 步骤（TTradeEngine/DagTradeExecutor）产出，已在后台常驻；
 *  - 本文件覆盖持仓侧节点：载入 → 阈值/减仓/解套/加仓/板块/主力/加息闸/变盘闸/出口管制闸
 *    → 短线10日清仓闸 → 双端同步 → 推送。
 *
 * 宏观闸（加息/变盘/出口管制/主力）PC 守护为事实源并已推送到 APK 中继，APK 端这些节点
 * 在缺少对应实时宏观数据时返回空，避免误报；持仓级阈值/减仓/解套/清仓闸在 APK 用 Room 数据实算。
 */
data class HmHolding(
    val id: Long,
    val code: String,
    val name: String,
    val qty: Int,
    val avg: Double,
    val period: String,
    val sector: String,
    val note: String,
    val accountId: String,
    val buyDate: String,
    val currentPrice: Double,
    val pe: Double,
    val pb: Double,
    val isEtf: Boolean = false,
    val iopv: Double = 0.0,
    val premiumPct: Double = 0.0,
    // 2026-12-20：逐票操作方式（tt=做T / un=解套 / swing=波段）
    val mode: String = "tt",
    // 2026-12-21：逐票实盘/模拟（PC holdings.json live 字段镜像）
    val live: Boolean = false
)

private fun mapPeriod(p: String?): String = when (p) {
    "ShortTermQuant" -> "短线"
    "MidTermQuant" -> "中线"
    "LongTermQuant" -> "长线"
    else -> "未分类"
}

private fun tradingDaysBetween(d1: String, d2: String): Int {
    val sdf = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA)
    return try {
        val a = sdf.parse(d1) ?: return 0
        val b = sdf.parse(d2) ?: return 0
        var n = 0
        val cal = Calendar.getInstance().apply { time = a }
        val end = Calendar.getInstance().apply { time = b }
        while (!cal.after(end)) {
            val dow = cal.get(Calendar.DAY_OF_WEEK)
            if (dow != Calendar.SATURDAY && dow != Calendar.SUNDAY) n++
            cal.add(Calendar.DAY_OF_MONTH, 1)
        }
        n
    } catch (_: Exception) {
        0
    }
}

private suspend fun loadHoldings(ctx: PipelineContext): List<HmHolding> {
    return try {
        val dao: RealPositionDao = StockDatabase.getInstance(ctx.androidContext).realPositionDao()
        // 2026-11-19 修「持仓/板块监控还显示成都先导」：只监控真实券商持仓，
        // 排除 apk精选/pc精选/基金三个模拟账户（成都先导是 pc 精选(quant_auto) 的模拟票，
        // 用户已手动删除真实持仓，不应再被当实仓监控推送）。
        val simulated = setOf(
            com.chin.stockanalysis.strategy.trade.HoldingsAccountStore.ID_MAIN,
            com.chin.stockanalysis.strategy.trade.HoldingsAccountStore.ID_PC,
            com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.FUND_ACCOUNT
        )
        dao.getAllActive().filter { e ->
            (e.accountId ?: "").let { it.isBlank() || it !in simulated }
        }.map { e: RealPositionEntity ->
            HmHolding(
                id = e.id,
                code = e.stockCode,
                name = e.stockName?.takeIf { it.isNotBlank() }
                    ?: StockNameResolver.resolve(ctx.androidContext, e.stockCode) ?: e.stockCode,
                qty = e.quantity,
                avg = e.avgBuyPrice,
                period = mapPeriod(e.periodType),
                sector = e.sector ?: "",
                note = e.notes ?: "",
                accountId = e.accountId ?: "",
                buyDate = e.buyDate ?: "",
                currentPrice = e.currentPrice,
                pe = e.pe,
                pb = e.pb,
                isEtf = com.chin.stockanalysis.util.BoardUtils.isEtf(e.stockCode),
                mode = com.chin.stockanalysis.strategy.trade.HoldMode.modeOf(ctx.androidContext, e.stockCode),
                live = com.chin.stockanalysis.strategy.trade.HoldMode.isLive(ctx.androidContext, e.stockCode)
            )
        }
    } catch (e: Exception) {
        ctx.log("hm", "持仓载入失败: ${e.message}")
        emptyList()
    }
}

// ── 统一持仓载入 ────────────────────────────────────────────────────────
class HmLoadHoldingsNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_load_holdings"
    override val nodeName = "统一持仓载入"
    override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        // 2026-12-19 修：currentPrice 可能是导入时的陈旧价（ETF 588170 成本0.791 旧价显亏但已盈利），
        // 进闸前先取实时行情；拿不到再用持仓缓存价 / 最近日线收盘兜底。
        val raw = loadHoldings(context)
        // 2026-12-19 ETF IOPV/折溢价（腾讯 f78/f77）；指数 PE 也用同一采集器（f39）
        val aqMap = runCatching {
            com.chin.stockanalysis.stock.database.GlobalMarketCollector
                .fetchAQuotes(raw.map { com.chin.stockanalysis.strategy.trade.trading.PositionSync.full(it.code) })
        }.getOrDefault(emptyMap())
        val holdings = raw.map { h ->
            var px = h.currentPrice
            val q = runCatching {
                com.chin.stockanalysis.strategy.trade.trading.TradingApi.RealtimeQuoteProvider.quote(h.code)
            }.getOrNull()
            if (q != null && q.price > 0) {
                px = q.price
            } else if (px <= 0) {
                val snap = runCatching {
                    StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
                        .getByCode(com.chin.stockanalysis.strategy.trade.trading.PositionSync.full(h.code), 1)
                        .maxByOrNull { it.date }
                }.getOrNull()
                if (snap != null && snap.close > 0) px = snap.close
            }
            val aq = aqMap[com.chin.stockanalysis.strategy.trade.trading.PositionSync.full(h.code)]
            h.copy(currentPrice = if (px > 0) px else h.currentPrice,
                iopv = aq?.iopv ?: 0.0, premiumPct = aq?.premiumPct ?: 0.0)
        }
        context.stageOutputs["hm_holdings"] = holdings
        return mapOf("count" to holdings.size)
    }
}

// ── 持仓阈值监控（PB/PE/ROE/分红 近似） ────────────────────────────────
class HmHoldingCheckNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_holding_check"
    override val nodeName = "持仓阈值监控"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["hm_holdings"] as? List<HmHolding>) ?: return emptyMap<String, Any>()
        val msgs = mutableListOf<String>()
        // 2026-12-19：指数 PE 高估专属告警（每日一次，4 大指数 f39；QMT 无指数 PE 接口 → 腾讯源）
        try {
            val prefs = context.androidContext.getSharedPreferences("hm_monitor_state", Context.MODE_PRIVATE)
            val today = context.tradeDate
            if (prefs.getString("index_pe_date", "") != today) {
                val idxQ = com.chin.stockanalysis.stock.database.GlobalMarketCollector.fetchAQuotes(
                    listOf("sh000001", "sz399001", "sz399006", "sh000688"))
                val defs = listOf(
                    Triple("sh000001", "上证", 18.0), Triple("sz399001", "深证成指", 40.0),
                    Triple("sz399006", "创业板", 50.0), Triple("sh000688", "科创50", 60.0))
                var hit = false
                for ((c, nm, thr) in defs) {
                    val pe = idxQ[c]?.peStatic ?: 0.0
                    if (pe > 0 && pe >= thr) {
                        msgs.add("⚠️ 指数高估：%s PE %.2f（≥%.1f）→ 加息/杀估值期注意仓位，ETF 高溢价不追".format(nm, pe, thr))
                        hit = true
                    }
                }
                if (hit) prefs.edit().putString("index_pe_date", today).apply()
            }
        } catch (_: Exception) { }
        // 2026-12-20 用户口径：大盘下跌/震荡转弱 → 中线/长线/ETF 直接卖出清仓（只保留短线）
        val risk = runCatching {
            com.chin.stockanalysis.strategy.techsignal.RiskRegime.evaluate(
                StockDatabase.getInstance(context.androidContext))
        }.getOrNull()
        for (h in hs) {
            if (risk != null && risk.riskOff &&
                com.chin.stockanalysis.strategy.techsignal.RiskRegime.holdingRiskClear(h.period, h.isEtf)) {
                msgs.add("⚠️ 大盘风险清仓：%s(%s) %s（%s）→ 中线/长线/ETF 直接卖出清仓，只保留短线"
                    .format(h.name, h.code, risk.reason, h.period))
            }
            // 2026-12-19 修「APK 盘段守护总是提醒 588170 亏损但实际盈利」：
            // ETF/LOF/基金没有个股 PE/PB 口径（字段为 0 → 被旧逻辑判成 PE<=0 亏损），跳过基本面告警；
            // 改用 IOPV 溢价/折价专属告警（±2% 阈值）；盈亏判断交给 trim/unwind 闸（实时价 vs 成本）。
            if (h.isEtf) {
                if (h.iopv > 0) {
                    if (h.premiumPct >= 2.0) {
                        msgs.add("⚠️ ETF高溢价：%s(%s) 现价%.3f vs IOPV%.3f 溢价%.2f%%（≥2.0%%，追高回落风险）"
                            .format(h.name, h.code, h.currentPrice, h.iopv, h.premiumPct))
                    } else if (h.premiumPct <= -2.0) {
                        msgs.add("💡 ETF折价：%s(%s) 现价%.3f vs IOPV%.3f 折价%.2f%%（≤-2.0%%，相对净值便宜）"
                            .format(h.name, h.code, h.currentPrice, h.iopv, h.premiumPct))
                    }
                }
                continue
            }
            val pe = h.pe
            val pb = h.pb
            if (pb.isFinite() && pb > 0 && pb < 1.0) {
                msgs.add("⚠️ 破净：%s(%s) PB=%.2f（资产质量/安全边际观察）".format(h.name, h.code, pb))
            }
            if (pe.isFinite() && pe > 50) {
                msgs.add("⚠️ 高估值：%s(%s) PE=%.0f（加息/杀估值期注意仓位）".format(h.name, h.code, pe))
            } else if (pe.isFinite() && pe <= 0) {
                msgs.add("⚠️ 亏损：%s(%s) PE为负（业绩拐点前谨慎，按纪律止损）".format(h.name, h.code))
            }
        }
        context.stageOutputs["hm_holding_msgs"] = msgs
        return mapOf("msgs" to msgs)
    }
}

// ── 亏本持仓减仓决策 ──────────────────────────────────────────────────
class HmTrimCheckNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_trim_check"
    override val nodeName = "亏本持仓减仓"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["hm_holdings"] as? List<HmHolding>) ?: return emptyMap<String, Any>()
        val msgs = mutableListOf<String>()
        for (h in hs) {
            // 2026-12-20：mode 分流 —— 解套不砍亏损；手动不自动交易；做T/波段允许减仓
            if (h.mode == "un" || h.mode == "manual") continue
            if (h.avg > 0 && h.currentPrice > 0 && h.currentPrice < h.avg * 0.97) {
                val loss = (h.currentPrice / h.avg - 1) * 100
                msgs.add("🔻 减仓候选：%s(%s) 现价%.2f 较成本%.2f 浮亏%.1f%%（破位/无重大利好可减仓控风险）"
                    .format(h.name, h.code, h.currentPrice, h.avg, loss))
            }
        }
        context.stageOutputs["hm_trim_msgs"] = msgs
        return mapOf("msgs" to msgs)
    }
}

// ── 被套持仓解套分析 ──────────────────────────────────────────────────
class HmUnwindCheckNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_unwind_check"
    override val nodeName = "被套解套分析"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["hm_holdings"] as? List<HmHolding>) ?: return emptyMap<String, Any>()
        val msgs = mutableListOf<String>()
        for (h in hs) {
            // 2026-12-20：解套管线只跑 mode=un
            if (h.mode != "un") continue
            if (h.avg > 0 && h.currentPrice > 0 && h.currentPrice < h.avg * 0.9) {
                val loss = (h.currentPrice / h.avg - 1) * 100
                msgs.add("🪢 解套：%s(%s) 深套%.1f%%（等放量承接再动；被套后有无新资金放量承接是死扛vs锁仓分水岭）"
                    .format(h.name, h.code, loss))
            }
        }
        context.stageOutputs["hm_unwind_msgs"] = msgs
        return mapOf("msgs" to msgs)
    }
}

// ── 盈利持仓加仓信号（贴近做T区间下沿） ───────────────────────────────
class HmAddSignalNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_add_signal"
    override val nodeName = "加仓信号"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["hm_holdings"] as? List<HmHolding>) ?: return emptyMap<String, Any>()
        val msgs = mutableListOf<String>()
        for (h in hs) {
            // 2026-11-12：旧判据只看「现价贴近成本 + 非短线」，与 HmHoldingCheckNode 的
            // 破净/亏损/高估值判据完全不交叉 → 同一只票在一条通知里既「⚠️ 亏损/破净」
            // 又「💡 加仓候选」，方向自相矛盾。基本面风险票一律不出加仓建议。
            val fundamentalRisky = !h.isEtf && ((h.pb.isFinite() && h.pb > 0 && h.pb < 1.0) ||
                (h.pe.isFinite() && (h.pe <= 0 || h.pe > 50)))
            if (h.avg > 0 && h.currentPrice > 0 && h.currentPrice >= h.avg * 0.97 &&
                h.period != "短线" && !fundamentalRisky
            ) {
                msgs.add("💡 加仓候选：%s(%s) 现价%.2f 处成本附近（%s），可分批加仓摊薄"
                    .format(h.name, h.code, h.currentPrice, h.period))
            }
        }
        context.stageOutputs["hm_add_msgs"] = msgs
        return mapOf("msgs" to msgs)
    }
}

// ── 板块资金流监控（用共享大盘研判的板块涨跌） ─────────────────────────
class HmSectorCheckNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_sector_check"
    override val nodeName = "板块监控"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["hm_holdings"] as? List<HmHolding>) ?: return emptyMap<String, Any>()
        val msgs = mutableListOf<String>()
        val report = context.getMarketReport()
        val adviceByCode = report?.holdings?.associateBy { it.stockCode.takeLast(6) } ?: emptyMap()
        for (h in hs) {
            val adv = adviceByCode[h.code.takeLast(6)] ?: continue
            if (adv.action == "REDUCE" || adv.action == "SELL") {
                msgs.add("📉 持仓承压：%s(%s) 大盘研判建议「%s」（%s）".format(h.name, h.code, adv.action, adv.reason))
            }
        }
        context.stageOutputs["hm_sector_msgs"] = msgs
        return mapOf("msgs" to msgs)
    }
}

// ── 主力/加息闸/变盘闸/出口管制闸：APK 缺对应实时宏观数据，交 PC 守护为事实源 ──
class HmMainforceCheckNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_mainforce_check"
    override val nodeName = "主力监控"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        context.stageOutputs["hm_mainforce_msgs"] = emptyList<String>()
        return emptyMap<String, Any>()
    }
}

class HmFedhikeGateNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_fedhike_gate"
    override val nodeName = "加息杀估值闸"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        context.stageOutputs["hm_fedhike_msgs"] = emptyList<String>()
        return emptyMap<String, Any>()
    }
}

class HmRegimeGateNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_regime_gate"
    override val nodeName = "变盘止损闸"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        context.stageOutputs["hm_regime_msgs"] = emptyList<String>()
        return emptyMap<String, Any>()
    }
}

class HmExportGateNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_export_gate"
    override val nodeName = "出口管制闸"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        context.stageOutputs["hm_export_msgs"] = emptyList<String>()
        return emptyMap<String, Any>()
    }
}

// ── 短线10日清仓闸 ────────────────────────────────────────────────────
class HmForceClearNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_force_clear"
    override val nodeName = "短线10日清仓闸"
    override val nodeType = NodeType.FILTER
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val hs = (context.stageOutputs["hm_holdings"] as? List<HmHolding>) ?: return emptyMap<String, Any>()
        val today = context.tradeDate
        val cleared = mutableListOf<String>()
        val dao: RealPositionDao = StockDatabase.getInstance(context.androidContext).realPositionDao()
        for (h in hs) {
            // ETF 无论何时保留一手，不参与短线清仓闸
            if (h.isEtf) continue
            if ((h.accountId == "quant_auto" || h.accountId == "apk精选") &&
                h.period == "短线" && h.buyDate.isNotBlank()
            ) {
                val days = tradingDaysBetween(h.buyDate, today)
                if (days > 10) {
                    try {
                        dao.markInactive(h.id)
                        cleared.add("%s(%s) 持有%s交易日".format(h.name, h.code, days))
                    } catch (_: Exception) {
                    }
                }
            }
        }
        context.stageOutputs["hm_clear_msgs"] = cleared.map { "  · $it" }
        return mapOf("cleared" to cleared)
    }
}

// ── 双端同步（APK 端为云拉取侧，仅打点） ─────────────────────────────
class HmSyncNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_sync"
    override val nodeName = "双端同步"
    override val nodeType = NodeType.FILTER
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        context.stageOutputs["hm_sync"] = true
        return mapOf("synced" to true)
    }
}

// ── 推送（持仓/板块监控 汇总通知） ────────────────────────────────────
class HmPublishNode : PipelineNode<Any?, Any?> {
    override val nodeId = "hm_publish"
    override val nodeName = "推送"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val keys = listOf(
            "hm_holding_msgs", "hm_trim_msgs", "hm_unwind_msgs", "hm_add_msgs",
            "hm_sector_msgs", "hm_mainforce_msgs", "hm_fedhike_msgs",
            "hm_regime_msgs", "hm_export_msgs", "hm_clear_msgs"
        )
        val all = keys.flatMap { (context.stageOutputs[it] as? List<*>) ?: emptyList() }
            .map { it.toString() }
        // 2026-11-12：出口再做一次按票裁决，防止后续新增闸绕过源头检查。
        // 同一只票有风险提示（破净/亏损/高估值/减仓/解套/板块承压）时，抑制它的加仓建议。
        val codeRe = Regex("\\(([a-zA-Z]{2}\\d{6}|\\d{6})\\)")
        fun codeOf(s: String): String = codeRe.find(s)?.groupValues?.getOrNull(1).orEmpty()
        val risky = all.filter {
            it.startsWith("⚠️") || it.startsWith("🔻") ||
                it.startsWith("🪢") || it.startsWith("📉")
        }.map { codeOf(it) }.filter { it.isNotBlank() }.toSet()
        var suppressed = 0
        val msgs = all.filterNot {
            if (it.startsWith("💡") && codeOf(it) in risky) {
                suppressed++
                true
            } else false
        }
        if (msgs.isEmpty()) return mapOf("monitor_msgs" to 0)
        val header = (if ((context.stageOutputs["hm_clear_msgs"] as? List<*>)?.isNotEmpty() == true) {
            "【短线10日清仓闸】已执行\n"
        } else "") + (if (suppressed > 0) "【同票风险优先】已抑制 $suppressed 条加仓建议\n" else "")
        val body = header + msgs.joinToString("\n")
        try {
            TradeNotifier.send(context.androidContext, "持仓/板块监控", body, "hm_monitor", TradeNotifier.KIND_SIGNAL)
        } catch (e: Exception) {
            context.log("hm", "推送失败: ${e.message}")
        }
        return mapOf("monitor_msgs" to msgs.size)
    }
}
