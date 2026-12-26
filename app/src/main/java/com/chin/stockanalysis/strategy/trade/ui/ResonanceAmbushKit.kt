package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.UserWatchlistEntity
import com.chin.stockanalysis.strategy.trade.LimitLeaderRank
import com.chin.stockanalysis.strategy.techsignal.MacdTurnAlgo
import com.chin.stockanalysis.util.StockNameFix
import com.chin.stockanalysis.strategy.gate.BenchGate
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 强共振「埋伏」扫描 + 面板（2026-11-16 用户需求①，股池四页签共用）
 *
 * 口径（用户原话）：找**近 1~3 个交易日出现强共振买入信号、但股价没怎么涨**的股票
 * （甚至随大盘一起下跌），或**当日刚出强共振信号**的票；先显示信号最新的，
 * 不同交易日中间隔开。可一键加入自选（source=resonance_ambush）。
 *
 * 单一来源：扫描器 + 面板 + 加自选只在本文件实现，龙头/行业/概念/备选池四页只持有一个
 * [Controller]，点「埋伏」调 [Controller.show]、点「持仓成分」调 [Controller.hide]。
 *
 * 数据源约束：只扫**本机** daily_snapshot（APK 本机口径），不读任何 PC 下发候选名单。
 * 强共振判定统一走 [TechChartKit.resonanceOf]（与详情页 K 线红圈同一实现，2026-11-17 起），
 * 保证「埋伏列出≥3共振 → 详情页同日必画同数量圈」。
 */
object ResonanceAmbushKit {

    const val MAX_GAIN_PCT = 3.0      // 仅展示用（涨幅不再筛选，用户口径）
    // 2026-11-18 用户Q6：四页签埋伏改为**近5日持续展示**强共振票，按日期分隔符分组。
    // （原 LOOKBACK_DAYS=0 只看当天，信号一出隔天就消失、无法回看）
    const val LOOKBACK_DAYS = 5
    const val MIN_RESONANCE = 3       // ≥3 个信号同日共振才显示
    /** 2026-12-25 严格共振闸门；12-26 细化：信号日当天 买>=3 且 卖=0（同日卖点失效；次日卖点+下跌失效）。 */
    const val MIN_NET_RESONANCE = 3
    /** P0 修复：埋伏扫描与详情页「指标信号」页必须同根数，否则 MACD/RSI/OBV 递推到末根的值不同 → 圈对不上。 */
    const val RESONANCE_BARS = 80

    data class Hit(
        val code: String,
        val name: String,
        val price: Double,
        val signalDate: String,
        val gainPct: Double,        // 信号日涨幅（原列）
        val buyCount: Int,          // 买共振信号数
        val benchText: String,
        val latestGainPct: Double = 0.0,  // 2026-11-17：最新交易日涨幅（表格新增列）
        val score: Int = 0,               // 2026-11-17：综合排序分（共振×10 + 涨幅惩罚）
        val trendLabel: String = "",      // 2026-11-17：趋势判定标签（必要条件闸）
        // 2026-11-24 用户明确要求：信号价 + D+1~D+10 逐日涨幅（直接铺列显示）
        val signalPrice: Double = 0.0,
        /** D+1~D+10：每天 (当日最高涨幅%, 当日最低跌幅%)，相对信号价 */
        val dnRange: List<Pair<Double, Double>?> = emptyList(),
        // 2026-11-24 用户任务2：APK 本地判定结果（六维+分级+市场闸门+D型）
        val grade: String = "",
        val sixScore: Int = 0,
        val localBuy: Boolean = false,
        val localD: Boolean = false,
        // 2026-12-03 龙头 v2.4 标签（合并进「强势」列，不新增列）
        val leaderTag: String = "",
        /** 2026-12-14 新增列：MACD 绿翻红（近3日金叉+当前红柱+站上MA20）→「翻红」/「金叉D+n」，空=无 */
        val macdTurn: String = "",
        // 兼容旧字段
        val dnhigh: Double? = null,
        val dnlow: Double? = null,
        /** 2026-12-15 新增：首次被扫到的时刻 HH:MM（落盘保留，跨刷新不漂移） */
        val signalTime: String = "",
        /** 2026-12-15：首次被扫到那一刻的现价（不再用信号日收盘冒充） */
        val hitPrice: Double = 0.0
    )

    data class Group(val date: String, val hits: List<Hit>)

    /**
     * 逐日「同向不同指标信号数」原始计数（不做 >=2 共振截断），与 PC
     * `resonance_signals._signal_points` 的 buy/sell 集合口径完全一致，
     * 用来判「信号日当天 买>=3 且 卖=0」的严格共振闸门。
     */
    private fun rawSignalCounts(
        outcome: com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Outcome,
        n: Int
    ): Pair<Map<Int, Int>, Map<Int, Int>> {
        fun one(sel: (com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Plot) -> List<Int>): Map<Int, Int> {
            val cnt = HashMap<Int, MutableSet<com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig>>()
            outcome.plots.forEach { (sig, pl) ->
                sel(pl).forEach { idx ->
                    if (idx in 0 until n) cnt.getOrPut(idx) { HashSet() }.add(sig)
                }
            }
            return cnt.mapValues { it.value.size }
        }
        return one { it.buys } to one { it.sells }
    }

    /** 2026-11-18 用户Q5：垃圾股过滤单一来源（埋伏/备选池共用）。
     *  ST、*ST、退市、北交、ETF 一律不展示（与 PC _pool_filters.is_tradeable_code 对齐）。
     */
    fun isTradeable(code: String, name: String?): Boolean {
        val n = (name ?: "").uppercase()
        if (n.contains("ST") || n.contains("退") || n.contains("PT")) return false
        if (code.startsWith("bj8")) return false
        return true
    }

    /** 备选池专用：只滤 ST/退市，保留 ETF（ETF 有独立分类页，不能一刀切）。 */
    fun isTradeableForPool(code: String, name: String?): Boolean {
        val n = (name ?: "").uppercase()
        return !n.contains("ST") && !n.contains("退") && !n.contains("PT")
    }

    // ── 首次命中记录落盘（2026-12-15 用户口径修正）──
    // value = "HH:mm|当时现价"。用户反馈两个 bug：
    //   ① 所有分时都是 01:14（首装那晚首扫时刻）→ 加「信号日非当日则作废重记」+ 提供 clearFirstSeen
    //   ② 信号价 = 现价（代码用信号日收盘，信号就是末根时相同）→ 落盘首次命中那一分钟的现价
    private data class Seen(val time: String, val price: Double, val date: String) {
        fun encode() = "$time|$price|$date"
        companion object {
            fun decode(v: String): Seen? {
                val p = v.split("|")
                if (p.size < 3) return null
                return Seen(p[0], p[1].toDoubleOrNull() ?: 0.0, p[2])
            }
        }
    }

    private fun firstSeenFile(ctx: Context) = java.io.File(ctx.filesDir, "ambush_first_seen.json")

    /** 用户点「从现在开始记录」/ 发现旧数据全同一时刻时调用。 */
    fun clearFirstSeen(ctx: Context) {
        try { firstSeenFile(ctx).delete() } catch (_: Exception) { }
    }

    private fun loadFirstSeen(ctx: Context): MutableMap<String, Seen> {
        try {
            val f = firstSeenFile(ctx)
            if (!f.exists()) return mutableMapOf()
            val o = org.json.JSONObject(f.readText())
            val m = mutableMapOf<String, Seen>()
            val today = java.time.LocalDate.now().toString()
            o.keys().forEach { k ->
                Seen.decode(o.getString(k))?.let { s ->
                    // 信号日不是今天 → 旧数据（隔夜/隔周）作废，从现在重新记
                    if (s.date == today) m[k] = s
                }
            }
            return m
        } catch (_: Exception) { return mutableMapOf() }
    }

    private fun saveFirstSeen(ctx: Context, m: Map<String, Seen>) {
        try {
            val o = org.json.JSONObject()
            m.forEach { (k, v) -> o.put(k, v.encode()) }
            firstSeenFile(ctx).writeText(o.toString())
        } catch (_: Exception) { }
    }

    private fun nowHHMM(): String =
        java.text.SimpleDateFormat("HH:mm", java.util.Locale.CHINA).format(java.util.Date())

    data class ScanResult(
        val groups: List<Group>, val scanned: Int, val note: String,
        /** 2026-11-17 方案A：自选里当日无 ≥3 共振的票，单列「观察中」，搜索添加后立即可见。 */
        val watching: List<Hit> = emptyList()
    )

    /**
     * 扫描本机日线池。所有重活在 IO 线程。
     * 2026-11-19：加 [scopeCodes] 范围过滤——非 null 时只扫该范围内的票（裸码/带前缀均可），
     * null=全池（备选池/雷达页保持原逻辑）。按裸码匹配，避免 scope 给裸码、DB 存 sh/sz 全码零命中。
     */
    suspend fun scan(ctx: Context, scopeCodes: Set<String>? = null): ScanResult = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx.applicationContext)
        val dao = db.dailySnapshotDao()
        // 2026-11-17 修复「华贸物流 603128 无共振信号」：该票不在 kline_store 727 池，
        // 本机日线为空 → getAllCodes 扫不到。补数：用户自选里本机日线不足 40 根的票，
        // 联网补近 2 年日线（限量 30 只，避免首次进入埋伏页长时间等待）。
        var replenished = 0
        // 2026-11-17 方案A：全部自选代码（供末尾生成「观察中」列表），补数仍限量 30 只。
        val allWatch = try { db.userWatchlistDao().getAll().map { it.stockCode }.distinct() } catch (_: Exception) { emptyList() }
        try {
            val watch = allWatch.take(30)
            val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(ctx.applicationContext)
            val endDate = java.time.LocalDate.now()
            val startDate = endDate.minusDays(800)
            for (wc in watch) {
                val sn = dao.getByCode(wc, 40).sortedBy { it.date }
                // 2026-11-19 审查修（中国电影绿点根因之一）：旧版只看根数≥40就跳过补数，
                // 末根停在13号的陈旧票照样算共振 → 与详情页(会查末根日期补数)取到不同80根窗口。
                // 与详情页口径一致：根数不足 OR 末根距今>3天 都补数。
                // 2026-12-09：改为「末根 < 最近交易日」判陈旧（原来 >3 自然日太松，
                // 周三时停在周一的票仍被当成新鲜 → 巡诊/现价用了旧根）。
                val targetDay = try {
                    com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay()
                } catch (_: Exception) { java.time.LocalDate.now() }
                val stale = sn.lastOrNull()?.date?.let { lastDate ->
                    runCatching { java.time.LocalDate.parse(lastDate).isBefore(targetDay) }
                        .getOrDefault(false)
                } ?: true
                if (sn.size >= 40 && !stale) continue
                val (fetched, _) = fetcher.fetchOneStock(wc, startDate, endDate)
                if (fetched.isNotEmpty()) { dao.insertAll(fetched); replenished++ }
            }
        } catch (e: Exception) {
            android.util.Log.w("ResonanceAmbush", "自选日线补数失败: ${e.message}")
        }
        val allCodes = try { dao.getAllCodes() } catch (_: Exception) { emptyList() }
        // 2026-12-15 用户口径：埋伏只扫**股池算法**筛出的 500~800 只，不再全量 1796。
        // 股池 = CandidatePool 落 prefs 的 pool_codes（核心龙头+强势+PC中军+板块三大三小）。
        // 池未生成/为空时回落全量（首次安装兜底），并在 note 里标注。
        var poolFallback = false
        val poolCodes = try {
            ctx.getSharedPreferences("candidate_pool_prefs", Context.MODE_PRIVATE)
                .getStringSet("pool_codes", emptySet())?.toList().orEmpty()
        } catch (_: Exception) { emptyList() }
        val baseCodes = if (poolCodes.isNotEmpty()) poolCodes else {
            poolFallback = true; allCodes
        }
        val codes = if (scopeCodes.isNullOrEmpty()) {
            baseCodes
        } else {
            // 纯数字取末6位：兼容裸码/sh/sz 前缀/QMT 后缀(.SZ) 三种格式
            fun bare6(c: String) = c.filter { it.isDigit() }.takeLast(6)
            val scopeBare = scopeCodes.map(::bare6).toSet()
            baseCodes.filter { bare6(it) in scopeBare }
        }
        if (codes.isEmpty()) {
            return@withContext ScanResult(emptyList(), 0,
                if (scopeCodes.isNullOrEmpty()) "⚠ 本机无日线数据（kline_universe 未同步）"
                else "⚠ 本页范围(${scopeCodes.size}只)暂无本机日线，请先在对应页加载/补数")
        }
        val hits = mutableListOf<Hit>()
        // 2026-12-15：首次命中时刻（同一 code+信号日 跨刷新沿用，不随扫描时间漂移）
        val firstSeen = loadFirstSeen(ctx)
        val nowT = nowHHMM()
        val todayStr = java.time.LocalDate.now().toString()
        var timeDirty = false
        data class First(val time: String, val price: Double)
        fun firstTime(code: String, date: String, priceNow: Double = 0.0): First {
            val key = "$code|$date"
            val got = firstSeen[key]
            if (got != null) return First(got.time, got.price)
            timeDirty = true
            val s = Seen(nowT, priceNow, todayStr)
            firstSeen[key] = s
            return First(nowT, priceNow)
        }
        val weakTrend = mutableListOf<Pair<String, String>>()   // 共振达标但趋势弱的自选票（进观察区标注）
        // 2026-12-03：PC 龙头 v2.4 标签（wave_alerts 顶层字段），按裸码映射，合并进「强势」列
        val leaderMap: Map<String, String> = runCatching {
            com.chin.stockanalysis.daemon.PcCandidateBridge
                .readWaveAlerts(ctx.applicationContext)
        }.getOrNull()?.let { wa ->
            (wa.alerts + wa.watch).associateBy(
                { StockNameFix.bare(it.code) },
                { it.leaderTag.ifBlank { it.themeTag } }
            )
        } ?: emptyMap()
        // 基准状态最多算 3 次（科创50/创业板/上证），避免每只票都查一次指数日线
        val benchCache = HashMap<String, String>()
        var scanned = 0
        for (code in codes) {
            // 2026-11-18 用户Q5：垃圾股清理——ST/*ST/退市/北交/ETF 不进埋伏与备选池展示。
            // 名称从本机快照或自选表取；含 ST（大小写不敏感）一律排除。
            val rawName = (dao.getByCode(code, 1).lastOrNull()?.name ?: "")
            if (!isTradeable(code, rawName)) {
                // 2026-11-18 用户Q5：ST/退市票扫描时从**自选表+候选池清单**移除（垃圾股清理），
                // 不删 daily_snapshot 历史（名称可能临时误标，保留日线避免不可逆误删）。
                try { db.userWatchlistDao().deleteByCode(code) } catch (_: Exception) { }
                continue
            }
            val snaps = try {
                // 2026-11-20：统一消毒——与详情页 bars 同源同口径，防串码脏点造成假共振/圈圈错位
                com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                    dao.getByCode(code, RESONANCE_BARS).sortedBy { it.date })
            } catch (_: Exception) { emptyList() }
            if (snaps.size < 40) continue
            scanned++
            val n = snaps.size
            // 2026-11-16 用户口径：埋伏只是「详情页共振 + 一个涨幅过滤」，共振算法必须**完全一致**。
            // 直接用详情页的 TechSignalEngine.evaluate + TechChartKit.resonanceStrength（图上红圈同源），
            // 得到逐日买共振强度图（key=bar下标, value=不同信号数，>=2 算共振），不再用 ResonanceAlgo。
            // 2026-11-17：与详情页 K 线共振圈同源——bars 用 barsOf（open==0 兜底 close），
            // 共振用 resonanceOf（真实同日、不压缩），保证「埋伏列出≥3 → 详情页同日必画同数量圈」。
            // 旧版用 ResonanceAlgo.toBars(open 不兜底) + 各自 raw，与详情页 compress 口径分叉，
            // 导致埋伏有信号而详情页 K 线圈对不上。
            val bars = TechChartKit.barsOf(snaps)
            val outcome = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
                .evaluate(bars, com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet())
                ?: continue
            // 2026-12-25：净共振用逐信号原始计数（与 PC _signal_points 同口径）。
            val (rawBuy, rawSell) = rawSignalCounts(outcome, n)
            // 2026-12-26 信号日口径（细化）：当天买>=3 且当天无卖点（同日卖点→买点失效）；
            //   次日出现卖点且收盘下跌→前一日买点失效。信号日后不再做无卖共振后视过滤。
            fun signalDayOk(d: Int): Boolean {
                val b = rawBuy[d] ?: 0
                val s = rawSell[d] ?: 0
                return s == 0 && b >= MIN_RESONANCE
            }
            fun nextDayInvalid(d: Int): Boolean {
                if (d + 1 >= n) return false
                val s1 = rawSell[d + 1] ?: 0
                val c0 = bars[d].close.toDouble()
                val c1 = bars[d + 1].close.toDouble()
                return s1 > 0 && c0 > 0.0 && c1 > 0.0 && c1 < c0
            }
            val lowest = maxOf(0, n - 1 - LOOKBACK_DAYS)
            val lastBuy = (n - 1 downTo lowest).firstOrNull { d -> signalDayOk(d) && !nextDayInvalid(d) }
            // 2026-12-14 用户需求：增第四路「MACD 从股池筛选从绿翻红的票」。
            // 与共振同表（新增 MACD 列），互不排斥：共振命中时也标 MACD 状态。
            val macdR = runCatching {
                MacdTurnAlgo.hit(snaps.map { it.close }, MacdTurnAlgo.LOOKBACK)
            }.getOrNull()
            val macdHit = macdR?.hit == true
            val d: Int
            val trendLabel: String
            if (lastBuy != null) {
                // 2026-12-26：信号日当天已按 signalDayOk 判定；信号日之后不再做「无卖共振」后视过滤
                // （之后的卖共振由退出/反T处理，不是否决买入信号的理由）。
                // 2026-11-17 趋势必要条件（用户口径）：共振≥3 还不够，趋势必须向上/有支撑。
                // 剑桥科技这类中枢持续下移的票，即使最低位共振买也不入选 —— 风险太大。
                val trend = com.chin.stockanalysis.strategy.gate.TrendGate.evaluate(bars)
                if (!trend.pass) {
                    // 自选票的弱趋势共振 → 观察区标注原因（让用户理解"为何没入选"），非自选直接跳过
                    if (code in allWatch) {
                        weakTrend.add(code to trend.label)
                    }
                    continue
                }
                // 2026-11-18 用户口径①：历史「买共振后均收益≤0」的票不能买（有效性过滤）。
                // 样本不足(<2笔)保守放行，不误杀新票；已验证无效的进观察区标注。
                val eff = ResonanceTradeAlgo.effectiveness(bars, rawBuy, rawSell, code)
                if (eff.n >= 2 && !eff.valid) {
                    if (code in allWatch) weakTrend.add(code to
                        "共振历史均收益${"%.2f".format(eff.avgPct)}%·胜率${"%.0f".format(eff.winPct)}%（买入无效）")
                    continue
                }
                d = lastBuy
                trendLabel = trend.label
            } else {
                // 第二路：仅 MACD 绿翻红（回测 2012-2026 全池 PF1.54，见 MacdTurnAlgo 注释）
                if (!macdHit) continue
                d = n - 1 - (macdR?.daysAgo ?: 0)
                trendLabel = "MACD绿翻红"
            }
            val strength = rawBuy[d] ?: 0
            val sigDate = snaps[d].date
            val sigClose = snaps[d].close
            val gain = if (d >= 1 && sigClose > 0 && snaps[d - 1].close > 0) {
                (sigClose / snaps[d - 1].close - 1.0) * 100.0   // 仅展示：共振日相对前一日涨幅
            } else 0.0
            val last = snaps.last()
            // 2026-11-17：最新交易日涨幅（表格新增列）+ 综合排序分
            val latestGain = if (n >= 2 && snaps[n - 2].close > 0) {
                (last.close / snaps[n - 2].close - 1.0) * 100.0
            } else 0.0
            val score = strength * 10 - kotlin.math.abs(latestGain).toInt().coerceAtMost(50)
            val benchCode = com.chin.stockanalysis.strategy.trade.PositionAdvice.boardIndex(code).first
            val bench: String = benchCache[benchCode] ?: try {
                BenchGate.evaluate(ctx.applicationContext, code, last.name).text
            } catch (_: Exception) { "" }.also { benchCache[benchCode] = it }
            // 2026-11-24 用户纠正：信号价应是【得出信号那一分钟的价格】。
            // APK 本机只有日线，暂用信号日收盘近似；QMT 分时接上后替换为真实分钟价。
            // D+1~D+10 = 每天的 (最高涨幅, 最低跌幅)，相对信号价。
            var sigPx = 0.0
            val dnRangeList = mutableListOf<Pair<Double, Double>?>()
            var dnHi: Double? = null
            var dnLo: Double? = null
            try {
                val si = snaps.indexOfFirst { it.date == sigDate }
                if (si >= 0 && snaps[si].close > 0) {
                    sigPx = snaps[si].close
                    for (d in 1..10) {
                        val j = si + d
                        if (j < snaps.size && sigPx > 0) {
                            val day = snaps[j]
                            val hi = if (day.high > 0) day.high else day.close
                            val lo = if (day.low > 0) day.low else day.close
                            val hiPct = (hi / sigPx - 1.0) * 100.0
                            val loPct = (lo / sigPx - 1.0) * 100.0
                            dnRangeList.add(hiPct to loPct)
                        } else dnRangeList.add(null)
                    }
                    val fut = snaps.drop(si + 1).take(5)
                    if (fut.isNotEmpty()) {
                        dnHi = (fut.maxOf { if (it.high > 0) it.high else it.close } / sigPx - 1.0) * 100.0
                        dnLo = (fut.minOf { if (it.low > 0) it.low else it.close } / sigPx - 1.0) * 100.0
                    }
                }
            } catch (_: Exception) { }
            // 2026-11-24 用户任务2：APK 本机跑六维+分级+市场闸门+D型（不依赖PC）
            var localGrade = ""; var localSix = 0; var localBuy = false; var localDTurn = false
            try {
                val v = com.chin.stockanalysis.strategy.techsignal.WaveLocalEngine.evaluate(
                    ctx, code, snaps)
                localGrade = v.grade; localSix = v.six.score
                localBuy = v.isBuy; localDTurn = v.turningD
            } catch (_: Exception) { }
            val seen = firstTime(code, sigDate, last.close)
            hits.add(Hit(code, last.name, last.close, sigDate, gain, strength, bench,
                latestGainPct = latestGain, score = score, trendLabel = trendLabel,
                signalPrice = sigPx, dnRange = dnRangeList, dnhigh = dnHi, dnlow = dnLo,
                grade = localGrade, sixScore = localSix, localBuy = localBuy, localD = localDTurn,
                leaderTag = leaderMap[StockNameFix.bare(code)] ?: "",
                macdTurn = macdR?.takeIf { it.hit }?.text() ?: "",
                signalTime = seen.time,
                hitPrice = seen.price))
        }
        // 2026-11-17 方案A：自选里当日「无 ≥3 共振」的票 → 观察区（如赤峰黄金这类机构票）。
        // 已命中共振的自选票不重复列；本机无日线的票也列出（标注"缺日线"），让用户搜到加上后立刻可见。
        val hitCodes = hits.map { it.code }.toSet()
        val weakTrendMap = weakTrend.toMap()
        // 2026-12-24：自选票的历史信号日记录在 notes（共振埋伏(信号YYYY-MM-DD)），
        // 观察区按该信号日补算 D+1~D+10（原来观察区一律给 10 个 null，前几天埋伏选中的票
        // 华微电子/海峡创新等巡诊数据全空）。
        val watchNotes: Map<String, String> = runCatching {
            db.userWatchlistDao().getAll().associate { it.stockCode to (it.notes ?: "") }
        }.getOrDefault(emptyMap())
        val watching = mutableListOf<Hit>()
        for (wc in allWatch) {
            if (wc in hitCodes) continue
            // 2026-11-26：观察中也带信号价(=当前实时价)，D+1~D+10 用未来根(有则显示)
            // 2026-12-14：40→80 根 —— 要在观察区算 MACD(12/26/9)，EMA 暖机需 ≥78 根，
            // 用 40 根会算飞（与主表 80 根口径不一致）。
            val sn = try { dao.getByCode(wc, 80).sortedBy { it.date } } catch (_: Exception) { emptyList() }
            if (sn.isEmpty()) {
                val nm = try { db.userWatchlistDao().getByCode(wc)?.stockName } catch (_: Exception) { null } ?: wc
                val sw = firstTime(wc, "缺日线", 0.0)
                watching.add(Hit(wc, nm, 0.0, "缺日线", 0.0, 0, "本机无日线·下拉可补",
                    signalTime = sw.time, hitPrice = sw.price))
                continue
            }
            val last = sn.last()
            val prev = if (sn.size >= 2) sn[sn.size - 2].close else 0.0
            val g = if (prev > 0) (last.close / prev - 1.0) * 100.0 else 0.0
            val watchNote = weakTrendMap[wc]?.let { "共振达标·$it（趋势闸拦截）" }
                ?: "当日无≥${MIN_RESONANCE}买共振"
            // 2026-12-24：定位历史信号日（优先 notes 里记的日期，其次在近 60 根里找最近一次 ≥3 买共振），
            // 用信号日收盘作信号价补算 D+1~D+10 最高/最低涨幅，旧的观察中票也能看到巡诊数据。
            var si = -1
            var wBuyCount = 0
            val noteSig = Regex("信号(\\d{4}-\\d{2}-\\d{2})")
                .find(watchNotes[wc] ?: "")?.groupValues?.getOrNull(1) ?: ""
            if (noteSig.isNotBlank()) si = sn.indexOfFirst { it.date == noteSig }
            try {
                val wbars = TechChartKit.barsOf(com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(sn))
                val wout = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
                    .evaluate(wbars, com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet())
                if (wout != null) {
                    val (wbm, _wsm) = TechChartKit.resonanceOf(wout, sn.size)
                    if (si >= 0) {
                        wBuyCount = wbm[si] ?: 0
                    } else {
                        val lo = maxOf(0, sn.size - 1 - 60)
                        for (i in (sn.size - 1) downTo lo) {
                            val bc = wbm[i] ?: 0
                            if (bc >= MIN_RESONANCE) { si = i; wBuyCount = bc; break }
                        }
                    }
                }
            } catch (_: Exception) { }
            if (si >= 0 && sn[si].close > 0) {
                val sigPx = sn[si].close
                val dn = mutableListOf<Pair<Double, Double>?>()
                for (d in 1..10) {
                    val j = si + d
                    if (j < sn.size) {
                        val day = sn[j]
                        val hi = if (day.high > 0) day.high else day.close
                        val lo = if (day.low > 0) day.low else day.close
                        dn.add((hi / sigPx - 1.0) * 100.0 to (lo / sigPx - 1.0) * 100.0)
                    } else dn.add(null)
                }
                val wSigDate = sn[si].date
                val wGain = if (si >= 1 && sn[si - 1].close > 0) {
                    (sigPx / sn[si - 1].close - 1.0) * 100.0
                } else 0.0
                val seenW = firstSeen["$wc|$wSigDate"]
                val wMacd = runCatching {
                    MacdTurnAlgo.hit(sn.map { it.close }, MacdTurnAlgo.LOOKBACK)
                }.getOrNull()?.takeIf { it.hit }?.text() ?: ""
                watching.add(Hit(wc, last.name, last.close, wSigDate, wGain,
                    wBuyCount, watchNote,
                    latestGainPct = g, trendLabel = "观察中", signalPrice = sigPx,
                    dnRange = dn, macdTurn = wMacd,
                    signalTime = seenW?.time ?: "",
                    hitPrice = seenW?.price ?: sigPx))
                continue
            }
            // 无历史共振记录：维持原逻辑（当前观察中，D 列留空）
            val dn = List(10) { null as Pair<Double, Double>? }
            // 2026-12-14：观察中票也带 MACD 绿翻红标注（自选里同样需要看这个状态）
            val wMacd = runCatching {
                MacdTurnAlgo.hit(sn.map { it.close }, MacdTurnAlgo.LOOKBACK)
            }.getOrNull()?.takeIf { it.hit }?.text() ?: ""
            watching.add(Hit(wc, last.name, last.close, last.date, g, 0, watchNote,
                latestGainPct = g, signalPrice = last.close,
                trendLabel = "观察中", dnRange = dn, macdTurn = wMacd,
                signalTime = firstTime(wc, last.date, last.close).time,
                hitPrice = firstTime(wc, last.date, last.close).price))
        }
        // 按信号交易日分组（日期倒序 = 最新在前），组内按涨幅升序（越没涨/跌得越多越靠前）
        val groups = hits.groupBy { it.signalDate }
            .toSortedMap(compareByDescending { it })
            // 2026-12-11：按四信号组合统计排序（D型是核心，共振+D最优；六维+D次之）。
            // data/stats/signal_combo_bt.json：RES+D n=591 胜67.3%/+2.55%；D n=744 胜65.6%/+2.24%。
            .map { (date, list) ->
                Group(date, list.sortedByDescending { h ->
                    (if (h.localD) 100 else 0) +
                        (if (h.buyCount >= 3) 40 else 0) +
                        (if (h.sixScore >= 5 && h.localBuy) 20 else 0) +
                        (if (h.trendLabel.contains("MA20多头")) 5 else 0) -
                        h.gainPct / 100.0
                })
            }
        val replenishNote = if (replenished > 0) " · 已补自选日线 $replenished 只" else ""
        val macdN = hits.count { it.macdTurn.isNotBlank() }
        val macdNote = if (macdN > 0) " · 其中 MACD绿翻红 $macdN 只" else ""
        val poolNote = if (poolFallback) " · 股池未生成→回落全量(${allCodes.size})" else " · 股池${poolCodes.size}只"
        val note = if (groups.isEmpty())
            "今日无「信号日买≥${MIN_RESONANCE}且卖=0」共振买或「MACD绿翻红」的票$replenishNote$poolNote"
        else "扫描 ${scanned} 只 · 今日命中 ${hits.size} 只（信号日买≥${MIN_RESONANCE}且卖=0" +
            " 或 MACD绿翻红）$macdNote$replenishNote$poolNote"
        if (timeDirty) saveFirstSeen(ctx, firstSeen)   // 首次命中时刻落盘，跨刷新/跨天保留
        ScanResult(groups, scanned, note, watching)
    }

    /** 排序列：默认按共振信号数降序；点表头切换升/降。 */
    private enum class SortKey(val label: String) {
        RESONANCE("共振"), STRONG("强势"), GAIN("涨幅"), PRICE("现价"), CODE("代码"), DATE("信号日"), NAME("股票")
    }

    /**
     * 2026-11-17 用户口径：埋伏表格加表头「股票 代码 涨幅 共振（现价/信号日）」，
     * 支持点任意列排序。为让排序生效，取消原「按信号日分组」，全部平铺，信号日作为一列。
     */
    fun buildPanel(
        ctx: Context,
        r: ScanResult,
        strong: List<LimitLeaderRank.Row> = emptyList(),
        onOpen: (Hit) -> Unit,
        onAdd: (Hit) -> Unit
    ): View {
        val scroll = android.widget.ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = false
            setBackgroundColor(Color.parseColor("#0E1116"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT)
        }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 8), dp(ctx, 8), dp(ctx, 8), dp(ctx, 24))
        }
        scroll.addView(box, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        data class PanelRow(val hit: Hit, val strong: LimitLeaderRank.Row?)

        // 强势龙头单独入表时也要带 v2.4 标签（同一「强势」列合并显示）
        val leaderMap2: Map<String, String> = runCatching {
            com.chin.stockanalysis.daemon.PcCandidateBridge
                .readWaveAlerts(ctx.applicationContext)
        }.getOrNull()?.let { wa ->
            (wa.alerts + wa.watch).associateBy(
                { StockNameFix.bare(it.code) },
                { it.leaderTag.ifBlank { it.themeTag } }
            )
        } ?: emptyMap()

        fun strongToHit(s: LimitLeaderRank.Row): Hit = Hit(
            code = s.code, name = s.name, price = s.price,
            signalDate = s.signalDate, gainPct = 0.0, buyCount = 0,
            benchText = "", latestGainPct = 0.0, signalPrice = s.signalPrice,
            dnRange = s.dnRange, grade = "", sixScore = 0,
            leaderTag = leaderMap2[StockNameFix.bare(s.code)] ?: ""
        )

        val strongByBare = strong.associateBy { StockNameFix.bare(it.code) }
        val allRows = mutableListOf<PanelRow>()
        val seenBare = HashSet<String>()
        for (g in r.groups) {
            for (h in g.hits) {
                allRows.add(PanelRow(h, strongByBare[StockNameFix.bare(h.code)]))
                seenBare.add(StockNameFix.bare(h.code))
            }
        }
        // 强势信号也进同一张表；共振列留空，强势列有值。
        for (s in strong) {
            if (StockNameFix.bare(s.code) !in seenBare) {
                allRows.add(PanelRow(strongToHit(s), s))
                seenBare.add(StockNameFix.bare(s.code))
            }
        }
        val watchingRows = r.watching
            .filter { StockNameFix.bare(it.code) !in seenBare }
            .map { PanelRow(it, strongByBare[StockNameFix.bare(it.code)]) }

        box.addView(TextView(ctx).apply {
            text = "🔥 共振埋伏 + 强势龙头 + MACD翻红 · ${r.note}\n" +
                "共振：信号日买≥${MIN_RESONANCE}且当天卖点=0（同日卖点→买点失效；次日卖点+下跌则前日失效）；强势=10日≥5板/连板，或首板/回踩·强分 · 两列都有值=双命中\n" +
                "MACD=12/26/9 绿翻红（近3日金叉+当前红柱+站上MA20）：翻红=今日金叉 / 金叉D+n=距金叉n日\n" +
                "强分=启动前特征分(0~100)：一字首板13%成强票、缩量首板7%、连跌≥5后4.9%、断板1~3日守MA5回撤≤15%达7~24%\n" +
                "六维: C级·数字=六维分(≥5优) │ D型=超卖+前低+阳线+次日确认(四项同时,罕见) · D+n=当日最高/最低涨幅\n"
            textSize = 11f; setTextColor(Color.parseColor("#FFB74D"))
            setPadding(dp(ctx, 4), 0, dp(ctx, 4), dp(ctx, 8))
        })

        if (allRows.isEmpty() && watchingRows.isEmpty()) {
            box.addView(TextView(ctx).apply {
                text = "😴 ${r.note}\n可稍后下拉刷新，或调低共振阈值后再看。"
                textSize = 12f; setTextColor(Color.parseColor("#90A4AE"))
                setPadding(dp(ctx, 8), dp(ctx, 16), dp(ctx, 8), dp(ctx, 8))
            })
        }

        // 表头行（可点击排序）+ 箭头提示
        val headRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#1C2A3A"))
            setPadding(dp(ctx, 3), dp(ctx, 5), dp(ctx, 3), dp(ctx, 5))
        }
        val rowsBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        // 2026-11-18 用户Q6：默认按信号日分组（带日期分隔符），点表头可切其它列
        var sortKey = SortKey.DATE
        var desc = true

        fun render() {
            rowsBox.removeAllViews()
            val sorted = allRows.sortedWith(Comparator { a, b ->
                val c = when (sortKey) {
                    SortKey.RESONANCE -> a.hit.buyCount.compareTo(b.hit.buyCount)
                    SortKey.STRONG -> {
                        val ab = a.strong
                        val bb = b.strong
                        // 先按板数（≥5 板的真强票优先），同板数按启动强分
                        val c1 = (ab?.board10 ?: -1).compareTo(bb?.board10 ?: -1)
                        if (c1 != 0) c1 else (ab?.prob ?: -1).compareTo(bb?.prob ?: -1)
                    }
                    SortKey.GAIN -> a.hit.latestGainPct.compareTo(b.hit.latestGainPct)
                    SortKey.PRICE -> a.hit.price.compareTo(b.hit.price)
                    SortKey.CODE -> a.hit.code.takeLast(6).compareTo(b.hit.code.takeLast(6))
                    SortKey.DATE -> a.hit.signalDate.compareTo(b.hit.signalDate)
                    SortKey.NAME -> a.hit.name.compareTo(b.hit.name)
                }
                if (desc) -c else c
            })
            // 2026-11-18 用户Q6：近5日强共振按**日期分隔符**分组展示。
            var lastDate = ""
            for (row in sorted) {
                if (sortKey == SortKey.DATE && row.hit.signalDate != lastDate) {
                    lastDate = row.hit.signalDate
                    rowsBox.addView(TextView(ctx).apply {
                        text = "━━━ 📅 $lastDate  (>=${MIN_RESONANCE}共振 / 强势 / MACD翻红 · 分时为首次命中时刻) ━━━"
                        textSize = 10f; setTextColor(Color.parseColor("#4DD0E1"))
                        gravity = Gravity.CENTER
                        setPadding(dp(ctx, 4), dp(ctx, 8), dp(ctx, 4), dp(ctx, 4))
                    })
                }
                rowsBox.addView(buildTableRow(ctx, row.hit, row.strong, onOpen, onAdd))
            }
            // 2026-11-26 用户要求：观察中并入主表，同列结构 + 同左右滑动 + 同 D+1~D+10
            if (watchingRows.isNotEmpty()) {
                rowsBox.addView(TextView(ctx).apply {
                    text = "👀 观察中（自选 · 今日无≥${MIN_RESONANCE}买共振，${watchingRows.size} 只 · 在自选里就一直显示，无天数限制）"
                    textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
                    setPadding(dp(ctx, 4), dp(ctx, 12), dp(ctx, 4), dp(ctx, 4))
                })
                for (row in watchingRows) {
                    val v = buildTableRow(ctx, row.hit, row.strong, onOpen, onAdd)
                    v.alpha = 0.72f
                    rowsBox.addView(v)
                }
            }
        }

        // 2026-11-24 用户明确列序：名称 | 涨幅 | 现价 | 信号价 | 信号日 | D+1~D+10
        fun headCell(text: String, w: Int, key: SortKey? = null): TextView = TextView(ctx).apply {
            this.text = text
            textSize = 9.5f; setTextColor(Color.parseColor("#FFD54F"))
            gravity = Gravity.START
            layoutParams = LinearLayout.LayoutParams(dp(ctx, w), ViewGroup.LayoutParams.WRAP_CONTENT)
            if (key != null) {
                isClickable = true
                setOnClickListener {
                    if (sortKey == key) desc = !desc else { sortKey = key; desc = true }
                    render()
                }
            }
        }
        headRow.addView(headCell("股票名称", 88, SortKey.NAME))
        headRow.addView(headCell("六维", 44))
        headRow.addView(headCell("共振", 38, SortKey.RESONANCE))
        headRow.addView(headCell("强势", 48, SortKey.STRONG))
        headRow.addView(headCell("MACD", 46))     // 2026-12-14：绿翻红（近3日金叉·站上MA20）
        headRow.addView(headCell("D型", 32))
        headRow.addView(headCell("涨幅", 50, SortKey.GAIN))
        headRow.addView(headCell("现价", 48, SortKey.PRICE))
        headRow.addView(headCell("命中价", 54))   // 2026-12-15：首次扫到时的现价
        headRow.addView(headCell("分时", 52, SortKey.DATE))   // 2026-12-15：日期已在分隔线，这里只显示首次命中 HH:mm
        for (d in 1..10) headRow.addView(headCell("D+$d", 46))
        headRow.addView(headCell("＋", 20))
        // 2026-11-19：表格支持左右滑（列宽合计 396dp + 左右padding 12dp = 408dp，窄屏不再裁切）。
        // 参考 AmbushFragment.hscroll()，外层横滑 + 内层固定宽度；外层 scroll 仍管上下滚。
        val tableInner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            // 2026-12-14：新增 MACD 列 + D+10 补齐后总宽约 980dp，固定 760 会裁切 → 交自适应
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        tableInner.addView(headRow)
        tableInner.addView(rowsBox)
        val hscroll = android.widget.HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = false
            addView(tableInner, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        box.addView(hscroll, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        render()   // 默认按共振数降序（含尾部「观察中」）
        return scroll
    }

    /** 表格数据行（与表头列宽一一对应）。 */
    private fun buildTableRow(
        ctx: Context, h: Hit, strong: LimitLeaderRank.Row?,
        onOpen: (Hit) -> Unit, onAdd: (Hit) -> Unit
    ): View {
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(ctx, 6), dp(ctx, 7), dp(ctx, 6), dp(ctx, 7))
            background = GradientDrawable().apply { setColor(Color.parseColor("#121A24")) }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(ctx, 3) }
            isClickable = true
            setOnClickListener { onOpen(h) }
        }
        // 2026-11-24：各列左对齐；A股涨红跌绿
        fun cell(text: String, w: Int, color: String, size: Float = 8.8f): TextView =
            TextView(ctx).apply {
                this.text = text; textSize = size; setTextColor(Color.parseColor(color))
                gravity = Gravity.START; maxLines = 1
                layoutParams = LinearLayout.LayoutParams(dp(ctx, w),
                    ViewGroup.LayoutParams.WRAP_CONTENT)
            }
        val gainColor = if (h.latestGainPct > 0) "#FF5252"
                        else if (h.latestGainPct < 0) "#69F0AE" else "#B0BEC5"
        // 名称 + 代码（用户要求：代码在名称正下方，全局约定）
        val nameCol = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(dp(ctx, 88), ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        nameCol.addView(TextView(ctx).apply {
            text = h.name; textSize = 9.5f; setTextColor(Color.parseColor("#FFFFFF"))
            maxLines = 1; gravity = Gravity.START
        })
        nameCol.addView(TextView(ctx).apply {
            text = h.code.takeLast(6); textSize = 8f; setTextColor(Color.parseColor("#78909C"))
            maxLines = 1; gravity = Gravity.START
        })
        row.addView(nameCol)
        // 六维级 = APK本机分级·六维分（用户要求放名称后）
        val localTxt = if (h.grade.isNotBlank()) "${h.grade}·${h.sixScore}" else "—"
        val localColor = when (h.grade) {
            "S" -> "#FF5252"; "A" -> "#FFB74D"; "B" -> "#4DD0E1"
            "C" -> "#90A4AE"; else -> "#546E7A"
        }
        row.addView(cell(localTxt, 44, localColor, 8.5f))
        // 三个买点指示器：🔥共振数 / 六维ok / D型
        row.addView(cell(if (h.buyCount > 0) "🔥${h.buyCount}" else "—", 38,
            if (h.buyCount >= 3) "#FF8A65" else "#546E7A", 9f))
        // 2026-12-02：强势列兼容三种——已达 5 板 / 首板启动 / 断板回踩（强分 0~100）
        val baseStrong = when {
            strong == null -> "—"
            strong.board10 >= 5 || strong.streak >= 5 ->
                "${strong.board10}板" + if (strong.streak > 0) "·${strong.streak}连" else ""
            strong.stage.isNotEmpty() -> "${strong.stage}·${strong.prob}"
            else -> "${strong.board10}板" + if (strong.streak > 0) "·${strong.streak}连" else ""
        }
        // 2026-12-03：用户确认「龙头并入强势列」，不新增列。v2.4 标签缩短后前置。
        val leadShort = when (h.leaderTag) {
            "情绪龙" -> "情绪"; "周期龙" -> "周期"; "游资龙" -> "游资"
            "反包龙" -> "反包"; else -> h.leaderTag
        }
        val strongTxt = when {
            leadShort.isNotBlank() && baseStrong != "—" -> "$leadShort·$baseStrong"
            leadShort.isNotBlank() -> leadShort
            else -> baseStrong
        }
        val strongColor = when {
            leadShort.isNotBlank() -> "#FF5252"
            strong == null -> "#546E7A"
            strong.board10 >= 5 || strong.streak >= 5 -> "#FF5252"
            strong.stage.isNotEmpty() -> "#FFB74D"
            else -> "#546E7A"
        }
        row.addView(cell(strongTxt, 48, strongColor, 8.5f))
        // 2026-12-14 新增列：MACD 绿翻红
        val macdFill = "#FF5252"
        row.addView(cell(
            if (h.macdTurn.isNotBlank()) h.macdTurn else "—", 46,
            if (h.macdTurn.isNotBlank()) macdFill else "#546E7A", 8.5f))
        row.addView(cell(if (h.localD) "✅" else "—", 32,
            if (h.localD) "#FFD54F" else "#546E7A", 9f))
        row.addView(cell("%+.2f%%".format(h.latestGainPct), 50, gainColor))
        row.addView(cell("%.2f".format(h.price), 48, "#CFD8DC"))
        // 2026-12-15：信号价 = 首次扫到那一刻的现价（不再是信号日收盘/当前价）
        row.addView(cell(
            if (h.hitPrice > 0) "%.2f".format(h.hitPrice)
            else if (h.signalPrice > 0) "%.2f".format(h.signalPrice) else "—",
            54, "#FFD54F"))
        // 2026-12-15：显示首次命中时刻（HH:mm）；无记录时回退日期（兼容旧数据）
        row.addView(cell(if (h.signalTime.isNotBlank()) h.signalTime else h.signalDate.takeLast(5),
            52, if (h.signalTime.isNotBlank()) "#FFD54F" else "#78909C"))
        // D+1~D+10：当天最大涨幅 / 最低跌幅（两行小字）
        // 2026-12-14 修：表头画了 D+1~D+10 共 10 列，这里原来只画 5 列（0 until 5）→ 整行错位。
        for (d in 0 until 10) {
            val rg = h.dnRange.getOrNull(d)
            val cellBox = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.START
                layoutParams = LinearLayout.LayoutParams(dp(ctx, 46),
                    ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            if (rg == null) {
                cellBox.addView(TextView(ctx).apply {
                    text = "—"; textSize = 8.5f; setTextColor(Color.parseColor("#546E7A"))
                    gravity = Gravity.CENTER
                })
            } else {
                cellBox.addView(TextView(ctx).apply {
                    text = "+%.1f".format(rg.first); textSize = 8.5f
                    setTextColor(Color.parseColor(if (rg.first >= 5) "#FF5252" else "#EF9A9A"))
                    gravity = Gravity.START
                })
                cellBox.addView(TextView(ctx).apply {
                    text = "%.1f".format(rg.second); textSize = 8f
                    setTextColor(Color.parseColor(if (rg.second <= -5) "#69F0AE" else "#A5D6A7"))
                    gravity = Gravity.START
                })
            }
            row.addView(cellBox)
        }
        row.addView(TextView(ctx).apply {
            text = "＋"; textSize = 14f; setTextColor(Color.parseColor("#69F0AE"))
            gravity = Gravity.CENTER; isClickable = true
            layoutParams = LinearLayout.LayoutParams(dp(ctx, 20),
                ViewGroup.LayoutParams.WRAP_CONTENT)
            setOnClickListener { onAdd(h) }
        })
        return row
    }

    private fun dp(ctx: Context, v: Int) = QuantUiKit.dp(ctx, v)

    /**
     * 2026-11-19：埋伏项选中 → 前5交易日信号巡诊（D+1~D+10 最高涨幅）。
     * 口径与 PC _pick_eval.max_high_window 一致：入选价=信号日收盘，
     * 未来5个交易日每日最高价/入选价-1，取最大值展示（最高价口径）。
     * watching 区的 signalDate 是占位文本，调用方需排除。
     */
    fun showPatrolDialog(fragment: Fragment, h: Hit, onGotoDetail: () -> Unit) {
        val ctx = fragment.context ?: return
        // 用 viewLifecycleOwner.lifecycleScope：Fragment 销毁后协程自动取消，
        // 避免用已销毁 Activity Context 弹窗导致 BadTokenException / 内存泄漏。
        fragment.viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val lines = try {
                // 2026-11-20：消毒——未来窗口里的脏 high 会算出 +30000% 假巡诊
                val snaps = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                    StockDatabase.getInstance(ctx.applicationContext)
                        .dailySnapshotDao().getByCode(h.code, 120).sortedBy { it.date })
                val idx = snaps.indexOfFirst { it.date >= h.signalDate }
                if (idx < 0 || idx >= snaps.size) listOf("⚠ 本机无信号日 ${h.signalDate} 的日线，无法巡诊")
                else {
                    val entry = snaps[idx].close
                    if (entry <= 0) listOf("⚠ 信号日收盘价异常，无法巡诊")
                    else {
                        val out = mutableListOf<String>()
                        var maxHigh = 0.0
                        for (d in 1..10) {
                            val j = idx + d
                            if (j >= snaps.size) { out.add("D+$d  —（未来数据不足）"); continue }
                            val s = snaps[j]
                            val hi = if (s.high > 0) s.high else s.close
                            val gain = (hi / entry - 1) * 100
                            if (gain > maxHigh) maxHigh = gain
                            // 带符号：正显示 +x%，负显示 -x%（避免 "+-2.35%"）
                            out.add("D+$d  ${s.date.takeLast(5)}  最高 ${"%.2f".format(hi)}  ${"%+.2f".format(gain)}%")
                        }
                        out.add(0, "入选价(信号日收盘) ${"%.2f".format(entry)}")
                        out.add("━━━━━━━━━━━━")
                        val verdict = if (maxHigh >= 5) "✅ 达标(+5%)" else if (maxHigh >= 1) "🟡 尚可(+1%)" else "🔴 未保本"
                        out.add("5日内最高 ${"%+.2f".format(maxHigh)}%  $verdict")
                        out
                    }
                }
            } catch (e: Exception) {
                listOf("巡诊失败：${e.message}")
            }
            withContext(Dispatchers.Main) {
                if (!fragment.isAdded || fragment.context == null) return@withContext
                androidx.appcompat.app.AlertDialog.Builder(ctx)
                    .setTitle("🔍 ${h.name} ${h.code.takeLast(6)} · 信号巡诊")
                    .setMessage(lines.joinToString("\n"))
                    .setPositiveButton("进详情") { _, _ -> onGotoDetail() }
                    .setNegativeButton("关闭", null)
                    .show()
            }
        }
    }

    /**
     * 加自选（单一来源）：股池四页 Controller 与雷达第6页 ResonanceAmbushFragment 共用。
     * @param afterAdded 加成功后回主线程执行的重扫回调（可空）。
     */
    fun addToWatchlist(ctx: Context, fragment: Fragment, h: Hit, afterAdded: (() -> Unit)? = null) {
        fragment.viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val today = java.time.LocalDate.now().toString()
                val dao = StockDatabase.getInstance(ctx.applicationContext).userWatchlistDao()
                if (dao.getByCode(h.code) != null) {
                    withContext(Dispatchers.Main) { Toast.makeText(ctx, "${h.name} 已在自选", Toast.LENGTH_SHORT).show() }
                    return@launch
                }
                dao.insertAll(listOf(UserWatchlistEntity(
                    stockCode = h.code, stockName = h.name, source = "resonance_ambush",
                    addedDate = today, buyPrice = 0.0, scoreAtAdd = 0,
                    status = "WATCHING", notes = "共振埋伏(信号${h.signalDate})"
                )))
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "✅ ${h.name} 已加入自选", Toast.LENGTH_SHORT).show()
                    afterAdded?.invoke()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { Toast.makeText(ctx, "加入失败：${e.message}", Toast.LENGTH_SHORT).show() }
            }
        }
    }

    /**
     * 页签控制器：在列表容器位置插入同名覆盖层，show/hide 切换。
     * 一个页签持有一个实例，四个页签行为完全一致。
     */
    class Controller(
        private val fragment: Fragment,
        private val root: LinearLayout,
        private val anchor: View,
        /** 2026-11-19：埋伏范围提供者（延迟到 show() 调用，避免异步缓存未就绪）。null/空=全池。 */
        private val scopeProvider: (() -> Set<String>?)? = null
    ) {
        private var overlay: View? = null
        private var showing = false

        /** 2026-11-17 方案A：丢弃缓存的覆盖层，下次 show() 会重新扫描全池（搜索/加自选后调用）。 */
        fun invalidate() {
            overlay?.let { ov -> (ov.parent as? ViewGroup)?.removeView(ov) }
            overlay = null
            // P1 修复：若当前正显示埋伏面板，清缓存后必须恢复 anchor，否则控制条下方一片空白。
            if (showing) anchor.visibility = View.VISIBLE
            showing = false
        }

        /** 真正建覆盖层 + 扫描。抽出来供 show() 与加自选后重扫复用。 */
        private fun doScan() {
            val lp = anchor.layoutParams
            val w = lp?.width ?: LinearLayout.LayoutParams.MATCH_PARENT
            val h = lp?.height ?: 0
            val wt = (lp as? LinearLayout.LayoutParams)?.weight ?: 1f
            val ov = LinearLayout(fragment.requireContext()).apply {
                orientation = LinearLayout.VERTICAL
                setBackgroundColor(Color.parseColor("#0E1116"))
                layoutParams = LinearLayout.LayoutParams(w, h, wt)
            }
            overlay = ov
            val idx = root.indexOfChild(anchor).coerceAtLeast(0)
            root.addView(ov, idx)
            val ctx = fragment.requireContext()
            val status = TextView(ctx).apply {
                text = "⏳ 扫描本机全池：近 ${LOOKBACK_DAYS} 日强共振 + 10日≥5板/连板…"
                textSize = 12f; setTextColor(Color.parseColor("#90A4AE"))
                setPadding(dp(ctx, 12), dp(ctx, 12), dp(ctx, 12), dp(ctx, 12))
            }
            ov.addView(status)
            fragment.viewLifecycleOwner.lifecycleScope.launch {
                // 2026-11-19：show() 时才取 scope（此时异步加载的龙头/成分缓存已就绪）
                val r = scan(ctx, scopeProvider?.invoke())
                // 2026-12-02：强势龙头与共振同一张表，共振列/强势列分开显示。
                val strongRows = runCatching { LimitLeaderRank.scan(ctx) }
                    .getOrNull()?.rows.orEmpty()
                if (!fragment.isAdded || overlay != ov) return@launch
                val panel = buildPanel(ctx, r, strong = strongRows,
                    onOpen = { hit ->
                        if (hit.price <= 0) {
                            Toast.makeText(ctx, "本机无 ${hit.name} 日线，请先下拉或到远程补数", Toast.LENGTH_SHORT).show()
                        } else {
                            val gotoDetail = {
                                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                                    fragment, hit.code, hit.name, hit.price, hit.latestGainPct
                                )
                            }
                            // 2026-11-24 用户明确要求：D+1~D+10 已直接铺在表格列里，
                            // 点股票【直接进详情页】，不再多一层巡诊弹窗。
                            gotoDetail()
                        }
                    },
                    onAdd = { hit ->
                        addToWatchlist(ctx, fragment, hit, afterAdded = {
                            // 2026-11-18 审查修 H1：旧实现只 removeAllViews 不清 overlay，
                            // doScan() 又 addView 一个新覆盖层 → 双层叠加空白。必须先从父容器移除旧层。
                            if (showing) {
                                (ov.parent as? ViewGroup)?.removeView(ov)
                                overlay = null
                                doScan()
                            }
                        })
                    }
                )
                ov.removeAllViews()
                ov.addView(panel)
            }
        }

        fun show() {
            if (!fragment.isAdded) return
            if (showing) { hide(); return }
            showing = true
            anchor.visibility = View.GONE
            if (overlay == null) doScan()
            overlay?.visibility = View.VISIBLE
        }

        fun hide() {
            showing = false
            overlay?.visibility = View.GONE
            anchor.visibility = View.VISIBLE
        }
    }
}
