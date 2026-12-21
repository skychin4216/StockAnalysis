package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.util.Log
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.PickEval
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * ## 模拟精选引擎（2026-09-26 用户需求 #2/#3）
 *
 * 「apk 精选」(main) 与「pc 精选」(quant_auto) 两个账户由本引擎自动管理，
 * 不再手动重复录入（避免三个账户出现一模一样的数据）：
 *
 * - **写入**：每次选股完成后，把候选票按「选股得分」排序，**最多保留 3 只**；
 * - **最多持有 5 个交易日**：超过 5 个交易日自动「清仓」并记录 5 日涨跌；
 * - **同票不重复买入**：T+5 窗口内（含仍持有的）同代码不再入选，避免反复进出；
 * - **5 日统计**：记录每只模拟票的买入价 / 卖出价 / 5 日涨跌幅，供账户页汇总展示。
 *
 * ### 设计取舍（规避 Room 迁移清库风险）
 * 模拟精选的元数据（来源 / 得分 / 买入价 / 卖出价 / 盈亏）**不新增表字段**，
 * 直接打包进 `real_positions.notes`（前缀 `SIMJSON::` 的 JSON）。
 * `confirmClearRealPositions` 已改为按 `accountId` 清空，所以手动清掉这两个账户也安全。
 *
 * ### 数据源
 * - apk 精选：APK 三周期 + ETF全行业 + ETF top10 选股结果的并集（[QuantFragmentBase] 选股完成时调用 [refine]）；
 * - pc 精选：PC 端 `smalltools/_refine_picks.py` 产出 `pc_refined.json`，手机经 [consumePcRefined] 消费后写入。
 */
object SimulatedPickEngine {

    private const val TAG = "SimulatedPickEngine"
    // 2026-11-03 用户口径（最新版，覆盖 10-31 的 4/5）：
    //   基金账户 1~2 只；股票账户（apk 精选 / pc 精选 / 自建）1~5 只；
    //   「股票 + 基金」综合最多 6 只 → 基金占了名额，股票账户就相应少 1~2 只。
    const val STOCK_MAX_HOLD = 5      // 股票类账户单账户上限（1~5）
    const val TOTAL_MAX_HOLD = 6      // 2026-11-14 用户口径改回 6（股票 1~5 + 基金 1~2 综合上限）
    const val MAX_HOLD = STOCK_MAX_HOLD   // 兼容旧引用（等同股票类账户上限）
    const val MAX_HOLD_DAYS = 5       // 最多持有交易日
    /** 腾笼换鸟门槛（2026-11-09）：新票得分 ≥ 最弱持仓 + 15 才换（与一键建仓/_portfolio_sim 同口径） */
    const val SWAP_MARGIN = 15

    // ── 基金账户（FundQuant）专属规则（2026-10-27 用户口径）─────────────────
    // 「基金只选最好的 3 只；已持 3 只时，除非新预期好很多否则不换仓；
    //   基金是动态买卖，但不需要太频繁」
    // 参考做法：Qlib `TopkDropoutStrategy`（TopK + 掉出榜才换）+ buffer 区间滞回，
    // 避免"每天按排名重排"造成的无谓换手（换手成本吃掉超额收益）。
    const val FUND_ACCOUNT = "FundQuant"
    const val FUND_MAX_HOLD = 2           // 2026-11-14 用户口径改回最多 2 只基金
    /** 参与「综合上限 5 只」计算的本引擎管理账户（apk 精选 / pc 精选 / 基金）。 */
    val MANAGED_ACCOUNTS = listOf("main", "quant_auto", FUND_ACCOUNT)
    const val FUND_HOLD_DAYS = 20         // 持有 20 交易日才到期（原 5 日对基金太频繁）
    const val FUND_MIN_HOLD_DAYS = 5      // 至少持 5 交易日才允许被换出
    const val FUND_REPLACE_MARGIN = 0.30  // 新票得分要比持仓最弱高 30% 才换仓
    private const val SIM_QTY = 100   // 模拟买入股数（仅用于展示，非真实下单）
    private const val SIM_PREFIX = "SIMJSON::"

    /** 一只候选票 */
    data class SimCandidate(
        val code: String,
        val name: String,
        val score: Int,
        val price: Double = 0.0
    )

    /** notes 中打包的模拟元数据 */
    private data class SimMeta(
        val src: String,
        val score: Int,
        val entry: Double,
        val exit: Double = 0.0,
        val pnl: Double? = null,
        val exitDate: String? = null,
        val reached5: Boolean? = null  // 买入后 5 交易日最高价是否触及买入价×(1+0.1%费)
    )

    // ── 工具 ──────────────────────────────────────────

    private val DATE_FMT = DateTimeFormatter.ISO_LOCAL_DATE

    private fun bare(code: String): String =
        code.replace("sh", "", true).replace("sz", "", true).replace("bj", "", true)

    private fun parseDate(s: String): LocalDate = try {
        LocalDate.parse(s, DATE_FMT)
    } catch (_: Exception) {
        LocalDate.of(2000, 1, 1)
    }

    /** 区间内的交易日数量（跳过周末，近似；节假日未排除） */
    private fun tradingDaysBetween(start: LocalDate, end: LocalDate): Int {
        if (end.isBefore(start)) return 0
        var cnt = 0
        var d = start
        while (!d.isAfter(end)) {
            if (d.dayOfWeek != DayOfWeek.SATURDAY && d.dayOfWeek != DayOfWeek.SUNDAY) cnt++
            d = d.plusDays(1)
        }
        return cnt
    }

    private suspend fun lastClose(db: StockDatabase, code: String): Double = try {
        db.dailySnapshotDao().getByCode(code, 1).lastOrNull()?.close ?: 0.0
    } catch (_: Exception) {
        0.0
    }

    private fun packNotes(m: SimMeta): String =
        SIM_PREFIX + JSONObject().apply {
            put("src", m.src); put("score", m.score)
            put("entry", m.entry); put("exit", m.exit)
            if (m.pnl != null) put("pnl", m.pnl) else put("pnl", JSONObject.NULL)
            if (m.reached5 != null) put("reached5", m.reached5) else put("reached5", JSONObject.NULL)
            put("exitDate", m.exitDate ?: "")
        }.toString()

    private fun parseSim(notes: String): SimMeta? {
        if (!notes.startsWith(SIM_PREFIX)) return null
        return try {
            val j = JSONObject(notes.removePrefix(SIM_PREFIX))
            SimMeta(
                src = j.optString("src", "?"),
                score = j.optInt("score", 0),
                entry = j.optDouble("entry", 0.0),
                exit = j.optDouble("exit", 0.0),
                pnl = if (j.isNull("pnl")) null else j.optDouble("pnl"),
                exitDate = j.optString("exitDate").ifEmpty { null },
                reached5 = if (j.isNull("reached5")) null else j.optBoolean("reached5")
            )
        } catch (_: Exception) {
            null
        }
    }

    private fun isSim(notes: String) = notes.startsWith(SIM_PREFIX)

    // ── 主流程 ────────────────────────────────────────

    /**
     * 把候选票精炼写入指定账户（apk精选=main / pc精选=quant_auto）。
     * 规则：先处理到期清仓；账户已满（≥3 只持有）则跳过；否则按得分取前 N 只补足，
     * 排除「5 交易日窗口内已持/已选」的同票。
     */
    /**
     * 2026-11-14 用户口径：账户满仓、腾龙换鸟挤不进来时，候选**不丢弃** →
     * 追加到 filesDir/overflow_candidates.jsonl（保留最近 200 条），由「信号巡诊」页展示。
     */
    fun recordOverflow(
        ctx: android.content.Context, accountId: String,
        code: String, name: String, score: Int, reason: String
    ) {
        runCatching {
            val f = java.io.File(ctx.filesDir, "overflow_candidates.jsonl")
            val line = org.json.JSONObject().apply {
                put("ts", System.currentTimeMillis())
                put("date", LocalDate.now().toString())
                put("account", accountId)
                put("code", code)
                put("name", name)
                put("score", score)
                put("reason", reason)
            }.toString()
            f.appendText(line + "\n")
            val lines = f.readLines()
            if (lines.size > 200) f.writeText(lines.takeLast(200).joinToString("\n") + "\n")
        }
    }

    suspend fun refine(
        ctx: Context,
        accountId: String,
        source: String,
        candidates: List<SimCandidate>
    ) = withContext(Dispatchers.IO) {
        if (candidates.isEmpty()) return@withContext
        processExits(ctx, accountId)
        val db = StockDatabase.getInstance(ctx)
        var all = db.realPositionDao().getAllByAccount(accountId)
        val today = LocalDate.now()
        val todayStr = today.format(DATE_FMT)
        val isFund = accountId == FUND_ACCOUNT
        val ownCap = if (isFund) FUND_MAX_HOLD else STOCK_MAX_HOLD
        // 2026-11-03 用户口径：基金 1~2 只 + 股票 1~5 只，**综合最多 6 只**
        // → 本账户可用名额还要扣除同族（apk 精选 / pc 精选 / 基金）其它账户已持有的只数。
        val siblingActive = if (accountId in MANAGED_ACCOUNTS) {
            MANAGED_ACCOUNTS.filter { it != accountId }
                .sumOf { runCatching { db.realPositionDao().getActiveCountByAccount(it) }.getOrDefault(0) }
        } else 0
        val rawMax = ownCap.coerceAtMost((TOTAL_MAX_HOLD - siblingActive).coerceAtLeast(0))
        // 2026-11-08 用户需求（基金）：基金名额**独立**，不能被股票账户占满而压成 0
        // （旧式 maxHold=0 → activeCount(0) >= 0 成立 → 直接走「已满仓」分支，基金永远不建仓，
        //  表现就是「基金选股后只在结果里看着，基金量化持仓一直是空的」）。
        val maxHold = if (isFund) rawMax.coerceAtLeast(1) else rawMax
        // 2026-11-14 用户口径：账户必须**严格遵守上限**。历史遗留超限（例：9 只 > 上限 5）时，
        //   直接把超出名额的最弱持仓清掉（记「超限清理」），不留到下一轮；清理后重读持仓再往下走。
        var held = all
        if (held.count { it.isActive } > maxHold) {
            val over = held.count { it.isActive } - maxHold
            val pick = held.filter { it.isActive }
                .map { p -> p to (parseSim(p.notes)?.score ?: 0) }
                .sortedBy { it.second }
                .take(over)
            for ((pos, sc) in pick) {
                runCatching {
                    exitOne(db, pos, todayStr, tradingDaysBetween(parseDate(pos.buyDate), today), "超限清理")
                    recordOverflow(ctx, accountId, pos.stockCode, pos.stockName, sc, "账户超限(${held.count { it.isActive }}/$maxHold)已移出")
                }.onFailure { Log.w(TAG, "超限清理失败 ${pos.stockCode}: ${it.message}") }
            }
            Log.w(TAG, "⚠ $accountId 超限 → 已清理 $over 只（上限 $maxHold）")
            held = db.realPositionDao().getAllByAccount(accountId)
        }
        all = held
        // 5 交易日窗口内出现过的代码（含仍持有 / 刚清仓）→ 不重复买入
        val dedupeDays = if (isFund) FUND_MIN_HOLD_DAYS else MAX_HOLD_DAYS
        val recentCodes = all.filter { tradingDaysBetween(parseDate(it.buyDate), today) <= dedupeDays }
            .map { bare(it.stockCode) }.toSet()
        val activeCodes = all.filter { it.isActive }.map { bare(it.stockCode) }.toSet()
        val activeCount = all.count { it.isActive }
        val ranked = candidates.filter { !recentCodes.contains(bare(it.code)) }
            .sortedByDescending { it.score }
        if (activeCount >= maxHold) {
            // 2026-11-09 用户需求⑥：股票类账户满仓不再直接跳过 → **腾笼换鸟**
            //（与 QuantFragmentBase 一键建仓/_portfolio_sim 同口径：新票得分 ≥ 最弱持仓+15 才换 1 只；
            //  最弱票须已持 ≥1 交易日防当日反复换手）。换不掉的新票留在候选（下一轮再比）。
            if (!isFund) {
                val best = ranked.firstOrNull()
                if (best == null) {
                    Log.i(TAG, "💡 $accountId 已满仓($activeCount/$maxHold)，且无新候选")
                    return@withContext
                }
                // 2026-11-14：满仓 + 挤不进来 → 候选写到「巡诊候选池」（overflow_candidates.jsonl），不丢弃
                val heldList = all.filter { it.isActive }
                    .mapNotNull { p -> parseSim(p.notes)?.let { p to it } }
                    .filter { tradingDaysBetween(parseDate(it.first.buyDate), today) >= 1 }
                val weakest = heldList.minByOrNull { it.second.score }
                if (weakest == null) {
                    Log.i(TAG, "💡 $accountId 已满仓，持仓均未满 1 交易日，不换仓")
                    recordOverflow(ctx, accountId, best.code, best.name, best.score, "满仓且持仓未满1日")
                    return@withContext
                }
                if (best.score < weakest.second.score + SWAP_MARGIN) {
                    Log.i(TAG, "💡 $accountId 腾笼换鸟不足：新票 ${best.name}(${best.score}) < " +
                        "最弱 ${weakest.first.stockName}(${weakest.second.score})+$SWAP_MARGIN")
                    recordOverflow(ctx, accountId, best.code, best.name, best.score, "满仓且换鸟不足")
                    return@withContext
                }
                Log.i(TAG, "🔁 $accountId 腾笼换鸟：卖 ${weakest.first.stockName}(${weakest.second.score}) " +
                    "→ 买 ${best.name}(${best.score})")
                exitOne(
                    db, weakest.first, todayStr,
                    tradingDaysBetween(parseDate(weakest.first.buyDate), today), "腾笼换鸟"
                )
                val swapEntry = if (best.price > 0) best.price else lastClose(db, best.code)
                db.realPositionDao().insert(
                    RealPositionEntity(
                        stockCode = best.code,
                        stockName = best.name,
                        quantity = SIM_QTY,
                        avgBuyPrice = swapEntry,
                        buyDate = todayStr,
                        notes = packNotes(SimMeta(src = source, score = best.score, entry = swapEntry)),
                        isActive = true,
                        accountId = accountId
                    )
                )
                Log.i(TAG, "📥 $accountId 换鸟买入 ${best.name}(${best.code}) 得分${best.score}")
                return@withContext
            }
            // 2026-10-27：基金不做「满仓就跳过」，而是**滞回换仓**（用户：已持 3 只时
            // 除非新预期好很多否则不换；基金动态买卖但不要太频繁）：
            // 仅当「新票得分 > 持仓最弱得分 ×(1+30%)」且「最弱那只已持 ≥5 交易日」时换 1 只。
            val best = ranked.firstOrNull()
            if (best == null) {
                Log.i(TAG, "💡 $accountId 已满仓，且无新候选可换")
                return@withContext
            }
            val heldList = all.filter { it.isActive }
                .mapNotNull { p -> parseSim(p.notes)?.let { p to it } }
                .filter {
                    tradingDaysBetween(parseDate(it.first.buyDate), today) >= FUND_MIN_HOLD_DAYS
                }
            val weakest = heldList.minByOrNull { it.second.score }
            if (weakest == null) {
                Log.i(TAG, "💡 $accountId 已满仓，持仓均未满 $FUND_MIN_HOLD_DAYS 交易日，不换仓（防频繁）")
                return@withContext
            }
            val need = weakest.second.score * (1.0 + FUND_REPLACE_MARGIN)
            if (best.score <= need) {
                Log.i(TAG, "💡 $accountId 换仓不足：新票 ${best.name}(${best.score}) ≤ " +
                    "最弱 ${weakest.first.stockName}(${weakest.second.score})×${1 + FUND_REPLACE_MARGIN}")
                return@withContext
            }
            Log.i(TAG, "🔁 $accountId 基金换仓：卖 ${weakest.first.stockName}(${weakest.second.score}) " +
                "→ 买 ${best.name}(${best.score})")
            exitOne(
                db, weakest.first, todayStr,
                tradingDaysBetween(parseDate(weakest.first.buyDate), today), "换仓"
            )
            val swapEntry = if (best.price > 0) best.price else lastClose(db, best.code)
            db.realPositionDao().insert(
                RealPositionEntity(
                    stockCode = best.code,
                    stockName = best.name,
                    quantity = SIM_QTY,
                    avgBuyPrice = swapEntry,
                    buyDate = todayStr,
                    notes = packNotes(SimMeta(src = source, score = best.score, entry = swapEntry)),
                    isActive = true,
                    accountId = accountId
                )
            )
            Log.i(TAG, "📥 $accountId 换仓买入 ${best.name}(${best.code}) 得分${best.score}")
            return@withContext
        }
        val picks = ranked.take(maxHold - activeCount)
        var added = 0
        for (p in picks) {
            val b = bare(p.code)
            if (b in activeCodes) continue
            val entry = if (p.price > 0) p.price else lastClose(db, p.code)
            db.realPositionDao().insert(
                RealPositionEntity(
                    stockCode = p.code,
                    stockName = p.name,
                    quantity = SIM_QTY,
                    avgBuyPrice = entry,
                    buyDate = today.format(DATE_FMT),
                    notes = packNotes(SimMeta(src = source, score = p.score, entry = entry)),
                    isActive = true,
                    accountId = accountId
                )
            )
            added++
            Log.i(TAG, "✅ $accountId 模拟买入 ${p.name}(${p.code}) 得分${p.score} 价${"%.3f".format(entry)}")
        }
        if (added > 0) Log.i(TAG, "📥 $accountId 本轮新增 $added 只，当前持有 ${activeCount + added} 只")
    }

    /**
     * 把 APK 本地 AI 精选（`QuantWorkbenchFragment`「推送」钮触发）写入「apk 精选」(main) 账户。
     * 与 [refine] 区别：不复用 3 只上限 / 5 日去重，每只默认 200 股（2 手），按 (accountId, stockCode) 去重重写；
     * 调用前先 [processExits] 清理 >5 交易日的旧模拟票，保持该账户为「最新精选」。
     */
    suspend fun pushApkPicks(ctx: Context, picks: List<SimCandidate>, qty: Int = 200) =
        withContext(Dispatchers.IO) {
            if (picks.isEmpty()) return@withContext
            processExits(ctx, "main")
            val db = StockDatabase.getInstance(ctx)
            for (p in picks) {
                val price = if (p.price > 0) p.price else lastClose(db, p.code)
                val notes = packNotes(SimMeta(src = "apk", score = p.score, entry = price))
                val existing = db.realPositionDao().getByAccountAndCode("main", p.code)
                if (existing != null) {
                    db.realPositionDao().updatePosition(
                        existing.id, qty, price, p.name, existing.sector, notes, existing.isCore, System.currentTimeMillis()
                    )
                } else {
                    db.realPositionDao().insert(
                        RealPositionEntity(
                            stockCode = p.code,
                            stockName = p.name,
                            quantity = qty,
                            avgBuyPrice = price,
                            buyDate = LocalDate.now().format(DATE_FMT),
                            notes = notes,
                            isActive = true,
                            accountId = "main"
                        )
                    )
                }
            }
            Log.i(TAG, "📥 apk 精选(推送) 写入 ${picks.size} 只，每只 ${qty} 股")
        }

    /** 按账户取「持有多少交易日算到期」：基金慢（20 日），其余 5 日。 */
    private fun holdDaysOf(accountId: String): Int =
        if (accountId == FUND_ACCOUNT) FUND_HOLD_DAYS else MAX_HOLD_DAYS

    /**
     * 单只模拟票清仓（到期 / 换仓共用）：记录 exit/pnl/5 日保本判定，并标记不活跃。
     * 2026-10-27 抽出，供「到期清仓」与「基金换仓」两条路径共用同一套记账。
     */
    private suspend fun exitOne(
        db: StockDatabase,
        p: RealPositionEntity,
        todayStr: String,
        held: Int,
        reason: String
    ) {
        val exit = if (p.currentPrice > 0) p.currentPrice else p.avgBuyPrice
        val entry = p.avgBuyPrice
        val pnl = if (entry > 0) (exit - entry) / entry * 100 else 0.0
        // 选股成败（2026-10-12）：买入后 5 交易日最高价未触及买入价×(1+0.1%费) → 选股失败
        val future = db.dailySnapshotDao().getByCodeAfter(p.stockCode, p.buyDate, 6).sortedBy { it.date }
        val reached = PickEval.reachedBreakeven(entry, future, 5)
        val meta = parseSim(p.notes)?.copy(exit = exit, pnl = pnl, exitDate = todayStr, reached5 = reached)
            ?: SimMeta(src = "?", score = 0, entry = entry, exit = exit, pnl = pnl,
                exitDate = todayStr, reached5 = reached)
        db.realPositionDao().updatePosition(
            p.id, p.quantity, p.avgBuyPrice, p.stockName, p.sector, packNotes(meta), p.isCore,
            System.currentTimeMillis()
        )
        db.realPositionDao().markInactive(p.id)
        Log.i(TAG, "🔚 ${p.accountId} ${p.stockName}(${p.stockCode}) 持有${held}日$reason " +
            "${"%+.2f".format(pnl)}%")
    }

    /** 处理到期：持有 >5 交易日（基金 20 日）的模拟票自动清仓并记录涨跌 */
    suspend fun processExits(ctx: Context, accountId: String) = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx)
        val today = LocalDate.now()
        val todayStr = today.format(DATE_FMT)
        val maxDays = holdDaysOf(accountId)
        for (p in db.realPositionDao().getAllByAccount(accountId)) {
            if (!p.isActive || !isSim(p.notes)) continue
            val held = tradingDaysBetween(parseDate(p.buyDate), today)
            if (held <= maxDays) continue
            exitOne(db, p, todayStr, held, "到期清仓")
        }
    }

    /** 账户页展示用：5 日模拟精选统计 */
    suspend fun simStats(ctx: Context, accountId: String): String = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx)
        val exited = db.realPositionDao().getAllByAccount(accountId)
            .mapNotNull { if (isSim(it.notes)) parseSim(it.notes) else null }
            .filter { it.exit > 0 && it.pnl != null }
        if (exited.isEmpty()) return@withContext "📈 模拟精选：暂无到期记录"
        val avg = exited.mapNotNull { it.pnl }.average()
        val win = exited.count { (it.pnl ?: 0.0) > 0 }
        val failed = exited.count { it.reached5 == false }
        val src = exited.first().src
        "📈 模拟精选($src) 累计${exited.size}只 · 5日均${"%+.2f".format(avg)}% · 胜率${"%.1f".format(win * 100.0 / exited.size)}% · 5日未保本${failed}只"
    }

    /**
     * 消费 PC 端 [_refine_picks.py] 产出的 `pc_refined.json`（JSON 数组：
     * [{code,name,score,price}, ...]），精炼写入 pc 精选(quant_auto)。
     * @return 消费到的只数（0 表示无有效数据）
     */
    suspend fun consumePcRefined(ctx: Context, jsonText: String): Int = withContext(Dispatchers.IO) {
        val arr = try {
            JSONArray(jsonText)
        } catch (_: Exception) {
            Log.w(TAG, "pc_refined.json 解析失败")
            return@withContext 0
        }
        val cands = mutableListOf<SimCandidate>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val code = o.optString("code")
            if (code.isEmpty()) continue
            cands.add(
                SimCandidate(
                    code = code,
                    name = o.optString("name", code),
                    score = o.optInt("score", 0),
                    price = o.optDouble("price", 0.0)
                )
            )
        }
        if (cands.isEmpty()) return@withContext 0
        refine(ctx, "quant_auto", "pc", cands)
        cands.size
    }

    /**
     * 从手机外部文件目录读取 PC 端产出的 `pc_refined.json` 并消费（消费后删除，避免重复）。
     * 放置方式：PC 跑完 [_refine_picks.py] 后，把 `data/sim_picks/pc_refined.json`
     * 通过 adb push 到 `Android/data/<pkg>/files/pc_refined.json`（生产环境改走云同步即可）。
     * @return 消费到的只数
     */
    suspend fun consumePcRefinedFile(ctx: Context): Int = withContext(Dispatchers.IO) {
        val candidates = listOf(
            java.io.File(ctx.getExternalFilesDir(null), "pc_refined.json"),
            java.io.File(ctx.filesDir, "sim_picks/pc_refined.json")
        )
        for (f in candidates) {
            if (!f.exists() || f.length() == 0L) continue
            return@withContext try {
                val text = f.readText(Charsets.UTF_8)
                f.delete()
                val n = consumePcRefined(ctx, text)
                Log.i(TAG, "📥 消费 pc_refined.json: $n 只已写入 pc 精选")
                n
            } catch (e: Exception) {
                Log.w(TAG, "pc_refined.json 消费失败: ${e.message}")
                0
            }
        }
        0
    }

    /**
     * 2026-11-07：消费「远程 → 下载」落盘的 push_latest.json 之 items.picks（19 列主表）。
     * PC 每轮中继推送前都会把同一份精选写进 COS；APK 收到 candidates 推送后调用本方法，
     * 立即写入「持仓 → pc 精选(quant_auto)」。按列名取值，19/13 列都兼容。
     * @return 本次交给 refine 的候选数
     */
    suspend fun consumePushBundlePicks(ctx: Context): Int = withContext(Dispatchers.IO) {
        val f = java.io.File(ctx.filesDir, "push_latest.json")
        if (!f.exists() || f.length() == 0L) return@withContext 0
        return@withContext try {
            val sec = JSONObject(f.readText(Charsets.UTF_8))
                .optJSONObject("items")?.optJSONObject("picks") ?: return@withContext 0
            val hdr = sec.optJSONArray("header") ?: return@withContext 0
            val rows = sec.optJSONArray("rows") ?: return@withContext 0
            val idx = HashMap<String, Int>()
            for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
            fun cell(r: JSONArray, vararg keys: String): String {
                for (k in keys) {
                    val j = idx[k] ?: continue
                    val v = r.optString(j).trim()
                    if (v.isNotBlank() && v != "—" && v != "-") return v
                }
                return ""
            }
            val cands = ArrayList<SimCandidate>()
            for (i in 0 until rows.length()) {
                val r = rows.optJSONArray(i) ?: continue
                val code = cell(r, "代码").takeLast(6)
                if (code.length < 6 || !code.all { it.isDigit() }) continue
                // 2026-12-02：远程精选「只有代码没有名称」统一在这里兜底。
                // 先过已知更名表（如 000831=中国稀土），再按代码样式决定是否联网补名。
                val rawName = cell(r, "名称")
                val name = com.chin.stockanalysis.util.StockNameFix.nameOf(code, rawName)
                val price = cell(r, "入选价", "现价/入选价", "price")
                    .replace(",", "").replace("—", "").trim().toDoubleOrNull() ?: 0.0
                val score = cell(r, "评分", "score").toIntOrNull() ?: (100 - i)
                cands.add(SimCandidate(code, name, score, price))
            }
            if (cands.isEmpty()) return@withContext 0
            // 名称仍是代码样式（PC 推送表缺「名称」列 / 列值为代码）→ 用统一解析器补。
            val nameless = cands.filter {
                com.chin.stockanalysis.stock.database.StockNameResolver
                    .looksLikeCodeName(it.name, it.code)
            }
            if (nameless.isNotEmpty()) {
                val fullCodes = nameless.map {
                    com.chin.stockanalysis.util.StockNameFix.fullCode(it.code)
                }.distinct()
                val resolved = com.chin.stockanalysis.stock.database.StockNameResolver
                    .resolveBatch(ctx, fullCodes)
                nameless.forEach { c ->
                    val full = com.chin.stockanalysis.util.StockNameFix.fullCode(c.code)
                    val nm = resolved[full] ?: resolved[c.code]
                    if (!nm.isNullOrBlank() &&
                        !com.chin.stockanalysis.stock.database.StockNameResolver
                            .looksLikeCodeName(nm, c.code)
                    ) {
                        val pos = cands.indexOfFirst { it.code == c.code }
                        if (pos >= 0) cands[pos] = c.copy(name = nm)
                    }
                }
            }
            refine(ctx, HoldingsAccountStore.ID_PC, "pc_push", cands)
            Log.i(TAG, "📥 push_latest.items.picks → pc 精选: ${cands.size} 只候选")
            cands.size
        } catch (e: Exception) {
            Log.w(TAG, "push_latest.items.picks 消费失败: ${e.message}")
            0
        }
    }

    /**
     * 2026-11-19：消费 push_latest.items.qmt_holdings → real_positions.accountId="qmt_live"。
     * QMT 真实持仓（银泰证券）按原数量/成本**只读展示**，绝不走 refine() 模拟建仓。
     * 全量覆盖（先 deleteByAccount 再插入），保证卖出票不残留。
     * 返回写入数量；无该段返回 0（不视为错误）。
     */
    suspend fun consumePushQmtHoldings(ctx: Context): Int = withContext(Dispatchers.IO) {
        try {
            val f = java.io.File(ctx.filesDir, "push_latest.json")
            if (!f.exists()) return@withContext 0
            val root = JSONObject(f.readText(Charsets.UTF_8))
            val sec = root.optJSONObject("items")?.optJSONObject("qmt_holdings")
                ?: return@withContext 0
            val hdr = sec.optJSONArray("header") ?: return@withContext 0
            val rows = sec.optJSONArray("rows") ?: return@withContext 0
            val idx = HashMap<String, Int>()
            for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
            fun cell(r: org.json.JSONArray, vararg names: String): String {
                for (n in names) {
                    val j = idx[n] ?: continue
                    if (j < r.length()) return r.optString(j)
                }
                return ""
            }
            val dao = StockDatabase.getInstance(ctx).realPositionDao()
            val accountId = HoldingsAccountStore.ID_QMT_LIVE
            // 全量覆盖：QMT 是事实源，APK 只读
            dao.deleteByAccount(accountId)
            val now = System.currentTimeMillis()
            var n = 0
            for (i in 0 until rows.length()) {
                val r = rows.optJSONArray(i) ?: continue
                val code = cell(r, "代码").takeLast(6)
                if (code.length < 6 || !code.all { it.isDigit() }) continue
                val name = cell(r, "名称").ifBlank { code }
                val qty = cell(r, "数量").replace(",", "").toIntOrNull() ?: continue
                if (qty <= 0) continue
                val price = cell(r, "成本价").replace(",", "").toDoubleOrNull() ?: 0.0
                // 2026-12-21：逐票实盘标记（PC holdings.json live → APK HoldMode，默认模拟）
                val liveCell = cell(r, "实盘")
                if (liveCell.isNotBlank()) HoldMode.setLive(ctx, code, liveCell == "1" || liveCell == "true")
                // 2026-12-21：操作方式（manual/tt/un/swing）也从 PC 同步，缺省 manual=不自动交易
                val modeCell = cell(r, "模式")
                if (modeCell.isNotBlank()) HoldMode.setMode(ctx, code, modeCell)
                dao.insert(
                    RealPositionEntity(
                        stockCode = code, stockName = name,
                        quantity = qty, avgBuyPrice = price,
                        buyDate = java.time.LocalDate.now()
                            .format(DateTimeFormatter.ofPattern("yyyy-MM-dd")),
                        accountId = accountId, isActive = true,
                        sector = "", notes = "QMT实盘·银泰证券（PC推送只读）",
                        createdAt = now, updatedAt = now
                    )
                )
                n++
            }
            Log.i(TAG, "📥 push_latest.items.qmt_holdings → qmt_live: $n 只（全量覆盖）")
            n
        } catch (e: Exception) {
            Log.w(TAG, "push_latest.items.qmt 消费失败: ${e.message}")
            0
        }
    }
}
