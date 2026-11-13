package com.chin.stockanalysis.strategy.data

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.agent.stock.StockAnalysisAgent
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate

/**
 * ## 短线 K 线按需补齐（PC `_dynamic_kline.prepare()` 的 APK 镜像，2026-11-11）
 *
 * 用户口径：**主库有就直接读，缺的按需拉**。
 *
 * - 主库 = 本机 Room `daily_snapshot`（设备实测 668 只，均为 `sh600519` 带前缀格式）。
 *   已有 ≥ [MIN_BARS] 根日线 → 直接返回，**零网络请求**。
 * - 缺 K 线的候选票（如池外刚被拉起来的龙头）→ 用 `HistoricalDataFetcher.fetchOneStock`
 *   按「东财→腾讯→新浪」三源回退拉历史日线并 `insertAll` 落回 Room，下次直接命中。
 * - 只作用于**短线**；中线 / 长线仍走 kline_store + 基金口径，本组件不介入。
 *
 * 安全约束（与 PC 完全一致，外网异常时绝不拖慢选股 / 守护）：
 *   · 单轮最多 [MAX_PER_ROUND] 只、总预算 [BUDGET_MS] 毫秒
 *   · 失败按 code 冷却 [COOLDOWN_MS]（SharedPreferences 持久化，跨进程生效）
 *   · ST / 退 / 北交 一律跳过（动态清理垃圾票）
 *   · 全程 try/catch，任何异常都不阻塞选股
 *
 * 数据边界（`.codebuddy/skills/apk-pc-data-scope`）：只读本机 Room + 本机网络行情，
 * **不读任何 PC / COS 云端 JSON**，非白名单页面同样合规。
 *
 * 单一来源（`.codebuddy/skills/apk-shared-controls`）：所有需要「缺 K 线就补」的
 * 选股链都调本 object，不在各 Fragment / Node 里各写一份。
 */
object DynamicKline {

    private const val TAG = "DynamicKline"
    private const val PREF = "dynamic_kline_state"
    private const val MIN_BARS = 20
    private const val MAX_PER_ROUND = 10
    private const val BUDGET_MS = 8_000L
    private const val COOLDOWN_MS = 24 * 60 * 60 * 1000L
    private const val HIST_DAYS = 400L          // ≈ 270 交易日，够 minBars 与均线
    private val JUNK = listOf("ST", "退", "北交")
    private val A_RE = Regex("^(sh|sz)\\d{6}$")

    data class Stat(
        val candidates: Int = 0,
        val hitMain: Int = 0,      // 主库已有，直接读（零网络）
        val cooled: Int = 0,       // 失败冷却中，跳过
        val junk: Int = 0,         // ST/退/北交 清理
        val tried: Int = 0,        // 实际发起拉取
        val fetched: Int = 0,      // 成功落库
        val failed: Int = 0,
        val budgetHit: Int = 0
    ) {
        override fun toString(): String =
            "候选$candidates 主库命中$hitMain 冷却$cooled 垃圾$junk " +
                "拉取$tried 成功$fetched 失败$failed" +
                (if (budgetHit > 0) " (触预算上限)" else "")
    }

    /** 规范化为设备库格式 `sh600519`；港美股 / ETF / 非法码返回 null。 */
    fun normalize(code: String): String? {
        val c = code.trim().lowercase()
        val bare = when {
            A_RE.matches(c) -> c.takeLast(6)
            c.length == 6 && c.all { it.isDigit() } -> c
            else -> return null
        }
        // ETF/基金 与 北交 不是 A 股个股
        if (bare.take(2) in setOf("15", "16", "50", "51", "52", "56", "58")) return null
        if (bare[0] in charArrayOf('4', '8', '9')) return null
        return when (bare[0]) {
            '6' -> "sh$bare"
            '0', '3' -> "sz$bare"
            else -> null
        }
    }

    private fun loadFailed(ctx: Context): MutableMap<String, Long> {
        val out = HashMap<String, Long>()
        val prefs = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        for ((k, v) in prefs.all) {
            if (k.startsWith("fail_") && v is Long) out[k.removePrefix("fail_")] = v
        }
        return out
    }

    private fun saveFailed(ctx: Context, failed: Map<String, Long>, now: Long) {
        val prefs = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        val ed = prefs.edit()
        // 清掉过期冷却，避免无限膨胀
        for ((k, v) in prefs.all) {
            if (k.startsWith("fail_") && (v !is Long || now - v > COOLDOWN_MS)) ed.remove(k)
        }
        for ((code, ts) in failed) ed.putLong("fail_$code", ts)
        ed.apply()
    }

    /**
     * 确保候选票有可用日线。返回统计（供 logcat 与 UI 验证）。
     *
     * @param codes 本轮候选代码（可带前缀或 6 位裸码）
     * @param maxPerRound / budgetMs 单轮上限，防止外网异常时卡住守护
     */
    suspend fun ensure(
        context: Context,
        codes: Collection<String>,
        maxPerRound: Int = MAX_PER_ROUND,
        budgetMs: Long = BUDGET_MS
    ): Stat = withContext(Dispatchers.IO) {
        val appCtx = context.applicationContext
        val stat = Stat()
        var s = stat
        try {
            val dao = StockDatabase.getInstance(appCtx).dailySnapshotDao()
            val now = System.currentTimeMillis()
            val failed = loadFailed(appCtx)
            val distinct = codes.mapNotNull { normalize(it) }.distinct()
            s = s.copy(candidates = distinct.size)

            // ① 主库有 ≥MIN_BARS 根 → 直接读，零网络
            val missing = ArrayList<String>()
            var hit = 0
            var cooled = 0
            for (code in distinct) {
                val n = try {
                    dao.getByCode(code, MIN_BARS).size
                } catch (_: Exception) { 0 }
                if (n >= MIN_BARS) {
                    hit++
                } else if ((failed[code] ?: 0L).let { now - it < COOLDOWN_MS }) {
                    cooled++
                } else {
                    missing.add(code)
                }
            }
            s = s.copy(hitMain = hit, cooled = cooled)

            if (missing.isEmpty()) {
                Log.i(TAG, "✅ $s（无需拉取）")
                return@withContext s
            }

            // ② 缺的按需拉：限量 + 预算 + ST 清理 + 失败冷却
            val fetcher = HistoricalDataFetcher(appCtx)
            val end = LocalDate.now()
            val start = end.minusDays(HIST_DAYS)
            var tried = 0
            var fetched = 0
            var failedCnt = 0
            var junk = 0
            var budgetHit = 0
            val t0 = System.currentTimeMillis()
            var changed = false

            for (code in missing) {
                if (tried >= maxPerRound || System.currentTimeMillis() - t0 > budgetMs) {
                    budgetHit = 1
                    break
                }
                tried++
                try {
                    val (records, name) = fetcher.fetchOneStock(code, start, end)
                    val displayName = name.ifBlank {
                        records.firstOrNull()?.name.orEmpty()
                    }
                    if (JUNK.any { displayName.contains(it) }) {
                        junk++
                        failed[code] = now
                        changed = true
                        continue
                    }
                    if (records.size >= MIN_BARS) {
                        dao.insertAll(records)
                        failed.remove(code)
                        fetched++
                        changed = true
                    } else {
                        failed[code] = now
                        failedCnt++
                        changed = true
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "拉取失败 $code: ${e.message}")
                    failed[code] = now
                    failedCnt++
                    changed = true
                }
            }
            s = s.copy(tried = tried, fetched = fetched, failed = failedCnt,
                junk = junk, budgetHit = budgetHit)
            if (changed) saveFailed(appCtx, failed, now)
            Log.i(TAG, "📥 $s")
        } catch (e: Exception) {
            Log.w(TAG, "ensure 异常（不阻塞选股）: ${e.message}", e)
        }
        s
    }

    /**
     * 本轮短线候选 = 「龙头 / 行业 / 概念」三源（与 PC `hot_stock_pool` 三源同口径）。
     * 只读 APK **内置 assets** `data/candidate_universe.json`，不读任何 PC / COS 云端 JSON，
     * 符合 `apk-pc-data-scope`：非白名单页面只用本机数据。
     *
     * · 龙头 = leaders 各板块成分（60 只）
     * · 行业/概念 = etf_top10 各主题 ETF 重仓（210 只）
     * 主库已有的票在 [ensure] 里会零网络直接命中，只有真正缺 K 线的才按需拉。
     */
    fun localCandidates(context: Context): List<String> {
        val out = LinkedHashSet<String>()
        try {
            val txt = context.assets.open("data/candidate_universe.json")
                .bufferedReader().use { it.readText() }
            val root = org.json.JSONObject(txt)
            val la = root.optJSONArray("leaders")
            if (la != null) {
                for (i in 0 until la.length()) {
                    val ca = la.getJSONObject(i).optJSONArray("codes") ?: continue
                    for (k in 0 until ca.length()) {
                        normalize(ca.optString(k, ""))?.let { out.add(it) }
                    }
                }
            }
            val ea = root.optJSONObject("etf_top10")
            if (ea != null) {
                val keys = ea.keys()
                while (keys.hasNext()) {
                    val arr = ea.optJSONArray(keys.next()) ?: continue
                    for (k in 0 until arr.length()) {
                        normalize(arr.optString(k, ""))?.let { out.add(it) }
                    }
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "读取本机三源候选失败: ${e.message}")
        }
        return out.toList()
    }

    /** 单票便捷入口：主库有直接返回根数，缺则按需补。 */
    suspend fun ensureOne(context: Context, code: String): Int = withContext(Dispatchers.IO) {
        val c = normalize(code) ?: return@withContext 0
        ensure(context, listOf(c), maxPerRound = 1)
        return@withContext try {
            StockDatabase.getInstance(context.applicationContext)
                .dailySnapshotDao().getByCode(c, MIN_BARS).size
        } catch (_: Exception) { 0 }
    }
}
