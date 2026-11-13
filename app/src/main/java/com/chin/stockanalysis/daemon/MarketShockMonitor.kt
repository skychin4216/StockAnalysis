package com.chin.stockanalysis.daemon

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.service.MarketShockStore
import com.chin.stockanalysis.service.PickAlertOverlayService
import com.chin.stockanalysis.stock.database.GlobalMarketCollector
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotDao
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.trading.AutoTradeExecutor
import com.chin.stockanalysis.util.BoardIndex
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Calendar
import java.util.Locale
import kotlin.math.abs

/**
 * APK 本机「大盘突然拉升 / 下跌」监控（2026-11-12）。
 *
 * 数据边界（apk-pc-data-scope）：
 *  - 只使用 APK 本机 Room daily_snapshot + APK assets 板块映射 + 腾讯实时行情；
 *  - 不读 push_latest.json / dip_universe_cache / dividend_watch / factor_universe 等 PC 包，
 *    不调 CloudSyncManager / PushBundleIngest / AutoPickScheduler / refreshRealtimeForUniverse；
 *  - 浮窗只消费 MarketShockStore 的本机缓存，Monitor 不触发 PC 下载，也不重跑选股。
 *
 * 分析口径（sector-hunter + sector-picks）：
 *  ① 先定大盘：五指数实时 + 四/五指数日线 MA 结构 + 大盘三态 + 仓位纪律；
 *  ② 再找板块：按 BoardIndex 成分股聚合实时涨跌，标生命周期，剔除鱼尾；
 *  ③ 再找龙头 / 个股：本机日线做 20 日涨幅、60/250 日位置和年线验证，
 *     只给「回踩低吸 / 观察 / 止损 / 证伪」，不给无依据追价建议；
 *  ④ 未核验消息催化，卡片明确写「仅量价异动提示」。
 */
object MarketShockMonitor {
    private const val TAG = "MarketShockMonitor"
    private const val PREFS = "market_shock_monitor"
    private const val KEY_LAST_SCAN_MS = "last_scan_ms"
    private const val KEY_LAST_DAY = "last_day"
    private const val KEY_LAST_SH_PCT = "last_sh_pct"
    private const val KEY_LAST_ALERT_MS = "last_alert_ms"
    private const val KEY_LAST_DIR = "last_dir"

    /** AutoPickDaemon 循环 60s，这里再兜底节流，避免守护唤醒补跑叠加请求。 */
    private const val SCAN_INTERVAL_MS = 60_000L
    /** 同方向 30 分钟内不重复打扰。 */
    private const val COOLDOWN_MS = 30 * 60_000L
    /** 阈值沿用现有口径：PC _market_scan 涨跌 1pp / _session_factor 早盘 0.5~-1.5 / 手册冰点 -1.5。 */
    private const val PULSE_DELTA = 0.45
    private const val FIRST_POLL_LEVEL = 1.20
    private const val RALLY_LEVEL = 0.50
    private const val DROP_LEVEL = -0.80
    private const val MAX_CODES = 800
    private val TS = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm", Locale.CHINA)
    private val INDEXES = listOf(
        Triple("sh000001", "上证", "上证指数"),
        Triple("sz399001", "深证", "深证成指"),
        Triple("sz399006", "创业", "创业板指"),
        Triple("sh000688", "科创50", "科创50"),
        Triple("sh000300", "沪深300", "沪深300")
    )
    private val INDEX_BARE = setOf("000001", "399001", "399006", "000688", "000300")

    private data class Candidate(
        val code: String,
        val name: String,
        val price: Double,
        val pct: Double,
        val mcap: Double,
        val tags: List<String>
    )

    private data class Stats(
        val chg20: Double = 0.0,
        val chg250: Double = 0.0,
        val dist250: Double = 0.0,
        val dist60: Double = -99.0,
        val ma20Up: Boolean = false
    )

    private data class SectorRow(
        val name: String,
        val avgPct: Double,
        val count: Int,
        val avg20: Double,
        val life: String
    )

    private data class PickRow(
        val code: String,
        val name: String,
        val sector: String,
        val price: Double,
        val pct: Double,
        val stats: Stats,
        val score: Double
    )

    /** 由 AutoPickDaemon 在应用级 scope 每分钟调用；函数自身全在 IO，失败由调用方兜底。 */
    suspend fun tick(ctx: Context) = withContext(Dispatchers.IO) {
        val c = ctx.applicationContext
        if (!isTradingTime()) return@withContext
        val prefs = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        val today = LocalDate.now().toString()
        if (prefs.getString(KEY_LAST_DAY, "").orEmpty() != today) {
            prefs.edit()
                .putString(KEY_LAST_DAY, today)
                .remove(KEY_LAST_SH_PCT)
                .remove(KEY_LAST_ALERT_MS)
                .remove(KEY_LAST_DIR)
                .apply()
        }
        if (now - prefs.getLong(KEY_LAST_SCAN_MS, 0L) < SCAN_INTERVAL_MS - 5_000L) return@withContext
        val prev = prefs.getString(KEY_LAST_SH_PCT, "").orEmpty().toDoubleOrNull()
            ?.takeIf { finite(it) }

        val indexQuotes = GlobalMarketCollector.fetchAQuotes(INDEXES.map { it.first })
        val shRaw = quoteOf(indexQuotes, "sh000001")?.pct
        if (shRaw == null || !finite(shRaw)) {
            prefs.edit().putLong(KEY_LAST_SCAN_MS, now).putString(KEY_LAST_DAY, today).apply()
            return@withContext
        }
        val sh = shRaw
        val idxPcts = INDEXES.mapNotNull { quoteOf(indexQuotes, it.first)?.pct }
            .filter { finite(it) }
        val avgPct = if (idxPcts.isEmpty()) sh else idxPcts.average()
        val delta = if (prev == null) 0.0 else sh - prev

        prefs.edit()
            .putLong(KEY_LAST_SCAN_MS, now)
            .putString(KEY_LAST_DAY, today)
            .putString(KEY_LAST_SH_PCT, sh.toString())
            .apply()

        val direction = detect(prev, sh, delta, avgPct) ?: return@withContext
        val lastAlert = prefs.getLong(KEY_LAST_ALERT_MS, 0L)
        val lastDir = prefs.getString(KEY_LAST_DIR, "").orEmpty()
        if (now - lastAlert < COOLDOWN_MS && lastDir == direction) return@withContext

        val card = buildCard(c, direction, prev, sh, delta, avgPct, indexQuotes)
            ?: return@withContext
        val noAttribution = card.lines.any {
            it.startsWith("板块归因：本机全池实时行情未取到")
        }
        // 与「APK 0 候选不得覆盖已有结果」同口径：无板块/个股归因时不覆盖旧卡片。
        if (noAttribution && MarketShockStore.load(c) != null) return@withContext
        if (!MarketShockStore.save(c, card)) return@withContext

        try {
            TradeNotifier.sendSystemOnly(
                c,
                card.title,
                card.fullText(),
                "MARKET_SHOCK_${direction}_${today}_${now / 60_000L}",
                TradeNotifier.KIND_INTEL
            )
        } catch (e: Exception) {
            Log.w(TAG, "通知栏发送失败: ${e.message}")
        }
        // 只重绘本机缓存；不下载 PC 包、不触发选股轮。
        PickAlertOverlayService.render(c)
        prefs.edit()
            .putLong(KEY_LAST_ALERT_MS, now)
            .putString(KEY_LAST_DIR, direction)
            .apply()
        Log.i(TAG, "大盘异动已保存本机缓存: $direction 上证=${pct(sh)} 变化=${pp(delta)}")
    }

    private fun detect(prev: Double?, sh: Double, delta: Double, avgPct: Double): String? {
        if (prev == null) {
            return when {
                sh >= FIRST_POLL_LEVEL && avgPct >= 0.20 -> "拉升"
                sh <= -FIRST_POLL_LEVEL && avgPct <= -0.20 -> "下跌"
                else -> null
            }
        }
        val rally = delta >= PULSE_DELTA &&
            (sh >= RALLY_LEVEL || delta >= 0.80) &&
            avgPct >= -0.20
        val drop = delta <= -PULSE_DELTA &&
            (sh <= DROP_LEVEL || delta <= -0.80) &&
            avgPct <= 0.20
        return when {
            rally -> "拉升"
            drop -> "下跌"
            else -> null
        }
    }

    private suspend fun buildCard(
        ctx: Context,
        direction: String,
        prev: Double?,
        sh: Double,
        delta: Double,
        avgPct: Double,
        indexQuotes: Map<String, GlobalMarketCollector.AQuote>
    ): MarketShockStore.Card? {
        BoardIndex.ensure(ctx)
        val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
        val state = AutoTradeExecutor.marketState3(ctx)
        val generatedAt = LocalDateTime.now().format(TS)
        val title = "大盘突然${direction}提醒"
        val lines = ArrayList<String>()

        val idxLine = INDEXES.mapNotNull { meta ->
            quoteOf(indexQuotes, meta.first)?.pct?.let { "${meta.second} ${pct(it)}" }
        }.joinToString(" / ")
        lines.add("大盘：" + idxLine.ifBlank { "上证 ${pct(sh)}" })
        lines.add("日线结构：" + indexStructure(dao))
        lines.add("三态：${state.label} · ${state.note}")
        lines.add(
            "脉冲：上证 " + (prev?.let { pct(it) + " → " + pct(sh) } ?: "首次扫描 ${pct(sh)}") +
                "；本次变化 ${pp(delta)}；五指数均值 ${pct(avgPct)}"
        )
        lines.add(positionLine(state.label, direction, sh))

        val stockCodes = dao.getAllCodes()
            .filter { isStockCode(it) }
            .map { fullCode(it) }
            .distinct()
            .take(MAX_CODES)
        val stockQuotes = if (stockCodes.isEmpty()) emptyMap()
        else GlobalMarketCollector.fetchAQuotes(stockCodes)
        val candidates = stockQuotes.values.mapNotNull { q ->
            val p = q.pct
            val price = q.price
            if (p == null || !finite(p) || price == null || price <= 0.0) return@mapNotNull null
            val code = fullCode(q.code)
            if (!isStockCode(code)) return@mapNotNull null
            val name = q.name.trim()
            if (name.isBlank() || name.contains("ST") || p >= 9.0) return@mapNotNull null
            val tags = BoardIndex.tagsOf(code).ifEmpty { BoardIndex.tagsOf(bare(code)) }
            if (tags.isEmpty()) return@mapNotNull null
            Candidate(code, name, price, p, q.mcapYi ?: 0.0, tags)
        }
        val sectors = sectorRowsOf(dao, candidates)
        if (candidates.isEmpty() || sectors.isEmpty()) {
            lines.add("板块归因：本机全池实时行情未取到或板块样本不足，暂不提供龙头/个股建议。")
            lines.add("操作：只看大盘风险，不据此选股；等行情源恢复或打开 App 复核。")
            lines.add(commonTriggerLine())
            lines.add(dataScopeLine())
            return MarketShockStore.Card(generatedAt, direction, title, lines)
        }

        val topSectors = if (direction == "拉升") {
            sectors.filter { it.avgPct >= 0.80 && it.life != "鱼尾警戒" }.take(3)
        } else {
            sectors.sortedBy { it.avgPct }.take(3)
        }
        val defensive = sectors.filter { it.avgPct > 0.0 && it.life != "鱼尾警戒" }.take(2)
        val targetSectors = if (direction == "拉升") topSectors else defensive
        val leaderSet = (if (direction == "拉升") topSectors else sectors.sortedBy { it.avgPct }.take(3))
            .map { it.name }.toSet()
        val leaders = candidates.filter { q -> q.tags.any { it in leaderSet } }
            .let { list ->
                if (direction == "拉升") list.sortedByDescending { it.pct }.take(3)
                else list.sortedBy { it.pct }.take(3)
            }

        val sectorLabel = if (direction == "拉升") "领涨板块" else "拖累板块"
        lines.add(
            "$sectorLabel：" + topSectors.joinToString(" · ") {
                "${it.name} ${pct(it.avgPct)}（${it.life}，20日 ${pct(it.avg20)}，样本${it.count}）"
            }.ifBlank { "板块样本不足" }
        )
        val leaderLabel = if (direction == "拉升") "带动龙头" else "带跌龙头"
        lines.add(
            "$leaderLabel：" + leaders.joinToString(" / ") {
                "${it.name}(${bare(it.code)}) ${pct(it.pct)}"
            }.ifBlank { "本机板块成分未覆盖到明显龙头" }
        )

        if (direction == "拉升" && sh < 0.0) {
            lines.add("水下修复：指数仍在水下，只观察，不提供追涨个股。")
        } else if (direction == "下跌") {
            lines.add(
                "相对抗跌板块：" + defensive.joinToString(" · ") {
                    "${it.name} ${pct(it.avgPct)}（${it.life}）"
                }.ifBlank { "无明确抗跌主线，先控仓" }
            )
        } else {
            lines.add(
                "跟涨观察板块：" + topSectors.joinToString(" · ") { it.name }
                    .ifBlank { "无板块达到 0.80% 且通过生命周期过滤" }
            )
        }

        val picks = picksOf(dao, candidates, targetSectors, direction)
        if (picks.isEmpty()) {
            lines.add("个股观察：鱼尾、年线假低位、涨停附近或数据不足已剔除，本轮不推具体个股。")
        } else {
            lines.add(if (direction == "拉升") "个股观察（只等回踩，不追价）：" else "抗跌观察（不追跌，等大盘企稳）：")
            picks.forEach { lines.add("· " + pickLine(it, direction)) }
        }
        lines.add(commonTriggerLine())
        lines.add(dataScopeLine())
        return MarketShockStore.Card(generatedAt, direction, title, lines)
    }

    private suspend fun indexStructure(dao: DailySnapshotDao): String {
        val parts = ArrayList<String>()
        for (meta in INDEXES) {
            val bars: List<DailySnapshotEntity> = try {
                dao.getByCode(meta.first, 70).sortedBy { it.date }
            } catch (_: Exception) {
                emptyList()
            }
            val tag = if (bars.size < 20) {
                "缺日线"
            } else {
                val cl = bars.map { it.close }
                val c = cl.last()
                val ma20 = cl.takeLast(20).average()
                val ma60 = if (cl.size >= 60) cl.takeLast(60).average() else 0.0
                when {
                    ma20 > 0.0 && ma60 > 0.0 && c > ma20 && ma20 > ma60 -> "多头"
                    ma20 > 0.0 && c < ma20 && ma20 < ma60 -> "空头"
                    else -> "纠缠"
                }
            }
            parts.add("${meta.second}:$tag")
        }
        return parts.joinToString(" / ")
    }

    private suspend fun sectorRowsOf(
        dao: DailySnapshotDao,
        candidates: List<Candidate>
    ): List<SectorRow> {
        val agg = HashMap<String, MutableList<Candidate>>()
        for (q in candidates) {
            for (tag in q.tags) agg.getOrPut(tag) { ArrayList() }.add(q)
        }
        val rows = ArrayList<SectorRow>()
        for ((name, list) in agg) {
            if (list.size < 3) continue
            val avgPct = list.map { it.pct }.average()
            val top = list.sortedByDescending { abs(it.pct) }.take(8)
            var sum20 = 0.0
            for (q in top) sum20 += statsOf(dao, q.code).chg20
            val avg20 = if (top.isEmpty()) 0.0 else sum20 / top.size
            rows.add(SectorRow(name, avgPct, list.size, avg20, lifeOf(avgPct, avg20)))
        }
        return rows.sortedByDescending { it.avgPct }
    }

    private suspend fun picksOf(
        dao: DailySnapshotDao,
        candidates: List<Candidate>,
        sectors: List<SectorRow>,
        direction: String
    ): List<PickRow> {
        val out = ArrayList<PickRow>()
        for (s in sectors) {
            val pool = candidates.filter { q -> q.tags.contains(s.name) }
                .filter { q -> if (direction == "拉升") q.pct >= 0.5 else q.pct >= 0.0 }
                .sortedByDescending { it.pct }
                .take(12)
            val scored = ArrayList<PickRow>()
            for (q in pool) {
                val st = statsOf(dao, q.code)
                val fakeLow = st.chg250 > 200.0 && st.dist250 < -35.0
                val fishTail = st.chg20 >= 50.0 && st.dist60 > -5.0
                if (fakeLow || fishTail || q.pct >= 9.0) continue
                val capFit = if (q.mcap in 80.0..300.0) 1.5 else 0.0
                val score = q.pct + capFit - abs(q.pct - s.avgPct) +
                    (if (st.ma20Up) 0.5 else 0.0)
                scored.add(PickRow(q.code, q.name, s.name, q.price, q.pct, st, score))
            }
            out.addAll(scored.sortedByDescending { it.score }.take(2))
        }
        return out.sortedByDescending { it.score }.take(4)
    }

    private suspend fun statsOf(dao: DailySnapshotDao, code: String): Stats {
        val bars: List<DailySnapshotEntity> = try {
            dao.getByCode(fullCode(code), 260).sortedBy { it.date }
        } catch (_: Exception) {
            emptyList()
        }
        if (bars.size < 25) return Stats()
        val cl = bars.map { it.close }
        val c = cl.last()
        if (c <= 0.0) return Stats()
        val chg20 = if (cl.size >= 21 && cl[cl.size - 21] > 0.0) {
            (c / cl[cl.size - 21] - 1.0) * 100.0
        } else 0.0
        val win250 = bars.takeLast(minOf(250, bars.size))
        val chg250 = if (win250.size >= 2 && win250.first().close > 0.0) {
            (c / win250.first().close - 1.0) * 100.0
        } else 0.0
        val hi250 = win250.maxOf { it.high }
        val dist250 = if (hi250 > 0.0) (c / hi250 - 1.0) * 100.0 else 0.0
        val win60 = bars.takeLast(minOf(60, bars.size))
        val hi60 = win60.maxOf { it.high }
        val dist60 = if (hi60 > 0.0) (c / hi60 - 1.0) * 100.0 else -99.0
        val ma20Now = cl.takeLast(20).average()
        val ma20Prev = if (cl.size >= 25) cl.subList(cl.size - 25, cl.size - 5).average() else ma20Now
        return Stats(chg20, chg250, dist250, dist60, ma20Now >= ma20Prev)
    }

    private fun lifeOf(avgPct: Double, avg20: Double): String = when {
        avg20 >= 50.0 || (avg20 >= 35.0 && avgPct >= 3.0) -> "鱼尾警戒"
        avgPct >= 3.0 && avg20 >= 10.0 -> "鱼身"
        avgPct >= 0.80 -> "初升"
        avgPct <= -1.50 -> "退潮"
        else -> "底部/观察"
    }

    private fun positionLine(label: String, direction: String, sh: Double): String = when {
        label == "强势" -> "仓位：可小仓跟随已验证主线，单票不超过 1.5 成，仍忌追高。"
        label == "跌透" || direction == "下跌" -> "仓位：大盘未转强，总仓不超过 3 成、单票不超过 1.5 成；只观察或回踩低吸。"
        sh < 0.0 -> "仓位：脉冲后指数仍在水下，总仓不超过 3 成；不把修复当反转。"
        else -> "仓位：中线按 3~5 成上限控制，先等回踩，不在通知里给追价。"
    }

    private fun commonTriggerLine(): String =
        "触发器：龙头回踩当日均价/MA5 不破、板块至少 3 只保持红盘、指数回落小于 0.4pp；" +
            "证伪线：指数回吐本次脉冲一半、领涨板块转负或龙头跌破当日均价，触发即撤。"

    private fun dataScopeLine(): String =
        "口径：本机 daily_snapshot + APK 板块索引 + 腾讯实时；未读 PC/COS，未核验消息催化；" +
            "未做财务粗筛，仅量价异动提示，不构成追价建议。"

    private fun pickLine(p: PickRow, direction: String): String {
        val lowA = money(p.price * 0.985)
        val lowB = money(p.price * 0.995)
        val stop = money(p.price * 0.97)
        val year = if (p.stats.chg250 == 0.0 && p.stats.dist250 == 0.0) {
            "年线样本不足"
        } else {
            "年线250日 ${pct(p.stats.chg250)}/距250高 ${pct(p.stats.dist250)}"
        }
        val action = if (direction == "拉升") {
            "回踩低吸 $lowA~$lowB；止损 $stop"
        } else {
            "只观察，等上证收复本次脉冲一半后再按 $lowA~$lowB 评估；暂不买入"
        }
        return "${p.name}(${bare(p.code)}) ${pct(p.pct)} · ${p.sector}；现价 ${money(p.price)}；" +
            "$action；$year；证伪：板块转负/指数回吐脉冲一半"
    }

    private fun quoteOf(
        map: Map<String, GlobalMarketCollector.AQuote>,
        code: String
    ): GlobalMarketCollector.AQuote? =
        map[code] ?: map[bare(code)] ?: map["s_$code"] ?: map["s_${bare(code)}"]

    private fun isTradingTime(): Boolean {
        val c = Calendar.getInstance()
        val dow = c.get(Calendar.DAY_OF_WEEK)
        if (dow == Calendar.SATURDAY || dow == Calendar.SUNDAY) return false
        val m = c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE)
        return (m in 570..690) || (m in 780..900)
    }

    private fun isStockCode(c: String): Boolean {
        if (c.startsWith("s_")) return false
        if (c.startsWith("sh000") || c.startsWith("sz399")) return false
        val b = bare(c)
        if (b in INDEX_BARE) return false
        return b.length == 6 && b.all { it.isDigit() }
    }

    private fun fullCode(c: String): String {
        if (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj") || c.startsWith("s_")) return c
        val b = bare(c)
        return when {
            b.startsWith("6") -> "sh$b"
            b.startsWith("0") || b.startsWith("3") -> "sz$b"
            b.startsWith("8") || b.startsWith("4") -> "bj$b"
            else -> "sh$b"
        }
    }

    private fun bare(c: String): String =
        c.removePrefix("s_").removePrefix("sh").removePrefix("sz").removePrefix("bj")

    private fun finite(v: Double): Boolean = !v.isNaN() && !v.isInfinite()

    /** 注意：字面百分号必须写 %%，裸 % 会触发 UnknownFormatConversionException。 */
    private fun pct(v: Double): String =
        (if (v >= 0.0) "+" else "") + String.format(Locale.CHINA, "%.2f%%", v)

    private fun pp(v: Double): String =
        (if (v >= 0.0) "+" else "") + String.format(Locale.CHINA, "%.2fpp", v)

    private fun money(v: Double): String = String.format(Locale.CHINA, "%.2f", v)
}
