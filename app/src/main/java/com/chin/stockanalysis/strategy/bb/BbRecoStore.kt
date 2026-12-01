package com.chin.stockanalysis.strategy.bb

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.file.Files

/**
 * ## BB 荐股快照存储层（纯 Kotlin，File 注入便于 JVM 单测）
 *
 * 目录结构：
 *  - index.json          池索引（code→最新日/根数）
 *  - bars_{code}.json    单票全历史 bars（BB 计算轻量，每日更新全史重放，无需增量状态）
 *  - reco_latest.json    最近一次构建/更新后的推荐卡片缓存（UI 直接读）
 *
 * ⚠️ 日期格式须为可字典序比较的 yyyy-MM-dd。
 */
class BbRecoStore(private val dir: File) {

    init { dir.mkdirs() }

    data class RecoCard(val code: String, val snap: BbRecoCore.Snapshot)
    data class IndexEntry(val code: String, val lastDate: String, val barCount: Int)

    /** 单只推荐记录 */
    data class PickRecord(
        val code: String,
        val close: Double,
        val advice: Int,
        val score: Double,
        var nextClose: Double? = null,
        var retPct: Double? = null,
        var nextDate: String? = null
    )

    /** 每日推荐快照 */
    data class DailyRecoSnapshot(val date: String, val picks: List<PickRecord>)

    private val indexFile = File(dir, "index.json")
    private val latestFile = File(dir, "reco_latest.json")
    private val historyFile = File(dir, "reco_history.json")
    private fun barsFile(code: String) = File(dir, "bars_$code.json")

    /** seed/更新最少 K 线数（覆盖 N+M 暖机 + 统计样本） */
    private val minBars = 60
    /** bars 保存上限（防状态文件无限增长；600+ 交易日足够） */
    private val maxBars = 700

    // ═══════════════════════════════ 索引 ═══════════════════════════════

    @Synchronized
    fun loadIndex(): Map<String, IndexEntry> {
        if (!indexFile.exists()) return emptyMap()
        return try {
            val arr = JSONObject(indexFile.readText()).optJSONArray("stocks") ?: JSONArray()
            (0 until arr.length()).map { i ->
                val o = arr.getJSONObject(i)
                IndexEntry(o.getString("code"), o.optString("lastDate", ""), o.optInt("barCount", 0))
            }.associateBy { it.code }
        } catch (e: Exception) { emptyMap() }
    }

    private fun flushIndex(map: Map<String, IndexEntry>) {
        val arr = JSONArray()
        map.values.sortedBy { it.code }.forEach { e ->
            arr.put(JSONObject().apply {
                put("code", e.code); put("lastDate", e.lastDate); put("barCount", e.barCount)
            })
        }
        writeSafe(indexFile, JSONObject().put("stocks", arr).toString())
    }

    @Synchronized
    fun stateCount(): Int = loadIndex().size

    // ═══════════════════════════ 单票 bars ═══════════════════════════

    @Synchronized
    fun loadBars(code: String): List<BbRecoCore.Bar>? {
        val f = barsFile(code)
        if (!f.exists()) return null
        return try {
            val arr = JSONObject(f.readText()).getJSONArray("bars")
            (0 until arr.length()).map { i ->
                val b = arr.getJSONArray(i)
                BbRecoCore.Bar(b.getString(0), b.getDouble(1), b.getDouble(2),
                    b.getDouble(3), b.getDouble(4))
            }
        } catch (e: Exception) { null }
    }

    /** bars 落盘（截尾保存）+ 索引同步；card 非空时同步卡片缓存 */
    @Synchronized
    fun saveBars(code: String, bars: List<BbRecoCore.Bar>, card: RecoCard? = null) {
        val tail = if (bars.size > maxBars) bars.takeLast(maxBars) else bars
        val arr = JSONArray()
        tail.forEach { b -> arr.put(JSONArray().put(b.date).put(b.open).put(b.high).put(b.low).put(b.close)) }
        writeSafe(barsFile(code), JSONObject().put("bars", arr).toString())
        val idx = loadIndex().toMutableMap()
        idx[code] = IndexEntry(code, tail.last().date, tail.size)
        flushIndex(idx)
        if (card != null) {
            val m = latestMap().toMutableMap(); m[code] = card; flushLatest(m.values.toList())
        }
    }

    // ═══════════════════════ 构建与每日更新 ═══════════════════════

    /**
     * 首次构建：对缺状态的票逐票取数→评估→落盘。幂等可续跑可中断。
     * @return 本次完成票数
     */
    @Synchronized
    fun seedMissing(
        codes: List<String>,
        barsProvider: (code: String) -> List<BbRecoCore.Bar>?,
        isCancelled: () -> Boolean = { false },
        onProgress: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): Int {
        val idx = loadIndex()
        val todo = codes.filter { it !in idx }
        var done = 0
        for (code in todo) {
            if (isCancelled()) break
            onProgress(done, todo.size, code)
            val bars = try { barsProvider(code) } catch (e: Exception) { null }
            if (bars == null || bars.size < minBars) continue   // 数据不足，留待下次
            try {
                val snap = BbRecoCore.evaluate(bars) ?: continue
                saveBars(code, bars)
                val m = latestMap().toMutableMap()
                m[code] = RecoCard(code, snap)
                flushLatest(m.values.toList())
                done++
            } catch (e: Exception) { /* 单票失败不影响整体 */ }
        }
        return done
    }

    /**
     * 每日增量更新：合并新K（按日期去重）→ 全史重放评估 → 落盘。
     * @return 处理后的全部卡片（写入 reco_latest.json）
     */
    @Synchronized
    fun dailyUpdate(
        barsByCode: Map<String, List<BbRecoCore.Bar>>,
        onProgress: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): List<RecoCard> {
        val idx = loadIndex()
        val cards = latestMap().toMutableMap()
        var done = 0
        for (e in idx.values) {
            onProgress(done, idx.size, e.code)
            val all = barsByCode[e.code]
            if (all != null) try {
                val old = loadBars(e.code)
                if (old != null) {
                    val merged = (old + all.filter { f -> old.none { it.date == f.date } })
                        .sortedBy { it.date }
                    if (merged.size > old.size || cards[e.code] == null) {
                        val snap = BbRecoCore.evaluate(merged)
                        if (snap != null) {
                            saveBars(e.code, merged)
                            cards[e.code] = RecoCard(e.code, snap)
                        }
                    }
                }
            } catch (e2: Exception) { /* 单票异常跳过 */ }
            done++
        }
        flushLatest(cards.values.toList())
        return cards.values.toList()
    }

    // ═════════════════════════ 卡片缓存 ═════════════════════════

    @Synchronized
    fun loadLatestCards(): List<RecoCard> = latestMap().values.toList()

    private fun latestMap(): Map<String, RecoCard> {
        if (!latestFile.exists()) return emptyMap()
        return try {
            val arr = JSONObject(latestFile.readText()).optJSONArray("cards") ?: JSONArray()
            (0 until arr.length()).mapNotNull { i -> decodeCard(arr.getJSONObject(i)) }
                .associateBy { it.code }
        } catch (e: Exception) { emptyMap() }
    }

    private fun flushLatest(cards: List<RecoCard>) {
        val arr = JSONArray()
        cards.sortedBy { it.code }.forEach { arr.put(encodeCard(it)) }
        writeSafe(latestFile, JSONObject().put("cards", arr).toString())
    }

    private fun encodeCard(c: RecoCard): JSONObject {
        val s = c.snap
        val rec = JSONArray()
        s.recent.forEach { r ->
            rec.put(JSONObject().apply {
                put("date", r.date); put("advice", r.advice); put("close", r.close)
                put("r1", r.r1 ?: JSONObject.NULL); put("r3", r.r3 ?: JSONObject.NULL)
                put("r5", r.r5 ?: JSONObject.NULL)
            })
        }
        fun stat(a: BbRecoCore.Stat) = JSONObject().apply {
            put("count", a.count); put("w3", a.win3Pct); put("a5", a.avgRet5Pct)
        }
        return JSONObject().apply {
            put("code", c.code)
            put("advice", s.advice); put("reason", s.reason)
            put("date", s.date); put("close", s.close)
            put("bb", s.bb); put("ma6", s.ma6)
            put("closes30", JSONArray().apply { s.closes30.forEach { put(it) } })
            put("bb30", JSONArray().apply { s.bb30.forEach { put(it) } })
            put("ma30", JSONArray().apply { s.ma30.forEach { put(it) } })
            put("recent", rec)
            put("buyStat", stat(s.buyStat)); put("sellStat", stat(s.sellStat))
            put("totalRet", s.totalRetPct); put("mdd", s.mddPct); put("trades", s.trades)
        }
    }

    private fun decodeCard(o: JSONObject): RecoCard? = try {
        val ra = o.optJSONArray("recent") ?: JSONArray()
        val rec = (0 until ra.length()).map { i ->
            val r = ra.getJSONObject(i)
            BbRecoCore.RecentAdvice(
                r.getString("date"), r.getInt("advice"), r.getDouble("close"),
                r.optDouble("r1", Double.NaN).takeUnless { it.isNaN() },
                r.optDouble("r3", Double.NaN).takeUnless { it.isNaN() },
                r.optDouble("r5", Double.NaN).takeUnless { it.isNaN() })
        }
        fun stat(key: String): BbRecoCore.Stat {
            val s = o.optJSONObject(key) ?: JSONObject()
            return BbRecoCore.Stat(s.optInt("count", 0), s.optDouble("w3", 0.0), s.optDouble("a5", 0.0))
        }
        fun arr(key: String): List<Double> =
            o.optJSONArray(key)?.let { a -> (0 until a.length()).map { a.getDouble(it) } } ?: emptyList()
        val snap = BbRecoCore.Snapshot(
            advice = o.getInt("advice"), reason = o.optString("reason", ""),
            date = o.getString("date"), close = o.getDouble("close"),
            bb = o.optDouble("bb", Double.NaN), ma6 = o.optDouble("ma6", Double.NaN),
            closes30 = arr("closes30"), bb30 = arr("bb30"), ma30 = arr("ma30"),
            recent = rec, buyStat = stat("buyStat"), sellStat = stat("sellStat"),
            totalRetPct = o.optDouble("totalRet", 0.0), mddPct = o.optDouble("mdd", 0.0),
            trades = o.optInt("trades", 0))
        RecoCard(o.getString("code"), snap)
    } catch (e: Exception) { null }

    /** 原子写：先写临时文件再替换，防中断产生半截文件 */
    private fun writeSafe(f: File, text: String) {
        val tmp = File(f.parentFile, f.name + ".tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(f)) {
            Files.copy(tmp.toPath(), f.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING)
            tmp.delete()
        }
    }

    // ═════════════════════════ 每日推荐历史（日历表）════════════════════════════

    /** 读取全部历史快照（按日期降序）；旧的「次收=当日收」脏数据自动作废 */
    @Synchronized
    fun loadHistory(): List<DailyRecoSnapshot> {
        if (!historyFile.exists()) return emptyList()
        return try {
            val arr = JSONObject(historyFile.readText()).optJSONArray("history") ?: JSONArray()
            (0 until arr.length()).mapNotNull { i -> decodeDaily(arr.getJSONObject(i)) }
                .map { snap ->
                    val cleaned = snap.picks.map { p ->
                        if (p.nextClose != null && kotlin.math.abs(p.nextClose!! - p.close) < 1e-9) {
                            p.copy(nextClose = null, retPct = null, nextDate = null)
                        } else p
                    }
                    snap.copy(picks = cleaned)
                }
                .sortedByDescending { it.date }
        } catch (e: Exception) { emptyList() }
    }

    /**
     * 保存当日推荐快照（Top N）。若当日已存在则覆盖。
     * @param date 推荐日期（yyyy-MM-dd）
     * @param picks 推荐记录列表
     */
    @Synchronized
    fun saveDailySnapshot(date: String, picks: List<PickRecord>) {
        if (date.isBlank() || picks.isEmpty()) return
        val list = loadHistory().toMutableList()
        list.removeAll { it.date == date }
        list.add(DailyRecoSnapshot(date, picks.toList()))
        flushHistory(list.sortedByDescending { it.date })
    }

    /**
     * 回填历史推荐收益：只有最新 K 线日期 **晚于** 推荐日期时才结算，
     * 避免把推荐当日收盘价当成次日价（收益恒为 0）。
     * @param latestByCode code -> (最新K线日期, 最新收盘价)
     */
    @Synchronized
    fun backfillReturns(latestByCode: Map<String, Pair<String, Double>>) {
        val list = loadHistory()
        var changed = false
        val updated = list.map { snap ->
            val picks = snap.picks.map { p ->
                if (p.nextClose != null) return@map p
                val info = latestByCode[p.code] ?: return@map p
                val (d, nc) = info
                if (d <= snap.date || nc <= 0 || p.close <= 0) return@map p
                changed = true
                p.copy(nextClose = nc, retPct = (nc / p.close - 1.0) * 100.0, nextDate = d)
            }
            snap.copy(picks = picks)
        }
        if (changed) flushHistory(updated)
    }

    private fun flushHistory(list: List<DailyRecoSnapshot>) {
        val arr = JSONArray()
        list.take(90).forEach { snap ->   // 最多保留 90 天
            arr.put(JSONObject().apply {
                put("date", snap.date)
                put("picks", JSONArray().apply {
                    snap.picks.forEach { p ->
                        put(JSONObject().apply {
                            put("code", p.code); put("close", p.close)
                            put("advice", p.advice); put("score", p.score)
                            put("nextClose", p.nextClose ?: JSONObject.NULL)
                            put("retPct", p.retPct ?: JSONObject.NULL)
                            put("nextDate", p.nextDate ?: JSONObject.NULL)
                        })
                    }
                })
            })
        }
        writeSafe(historyFile, JSONObject().put("history", arr).toString())
    }

    private fun decodeDaily(o: JSONObject): DailyRecoSnapshot? = try {
        val pa = o.optJSONArray("picks") ?: JSONArray()
        val picks = (0 until pa.length()).map { i ->
            val p = pa.getJSONObject(i)
            PickRecord(
                code = p.getString("code"),
                close = p.getDouble("close"),
                advice = p.getInt("advice"),
                score = p.optDouble("score", 0.0),
                nextClose = p.optDouble("nextClose", Double.NaN).takeUnless { it.isNaN() },
                retPct = p.optDouble("retPct", Double.NaN).takeUnless { it.isNaN() },
                nextDate = p.optString("nextDate", "").takeUnless { it.isBlank() || it == "null" }
            )
        }
        DailyRecoSnapshot(o.getString("date"), picks)
    } catch (e: Exception) { null }
}
