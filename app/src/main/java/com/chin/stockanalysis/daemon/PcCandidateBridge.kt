package com.chin.stockanalysis.daemon

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.time.LocalDate
import java.util.Locale

/**
 * ## P2：PC 主算候选桥（2026-11-09 用户需求⑥：candidates.json 通道已删）
 *
 * 分工口径（AGENTS.md §3.2，2026-11-10 用户澄清）：PC 有 714 只全历史 K 线 +
 * 周拟合 + 宏观情报 + COS 中枢，是**主算（优先、最主要）**；APK **默认优先**消费本桥
 * 读到的 PC 结果，但**不是纯消费者** —— 文件缺失 / 非当日 / 解析失败时
 * `AutoPickScheduler` 用本机 daily_snapshot 跑完整同口径本地 DAG 兜底（同算法独立实现）。
 * 两端结果用不同 source 前缀分开记账，避免污染台账。
 *
 * **数据源切换**：旧 `pc_candidates.json`（独立 COS 通道）已随「PC 选股候选」下载行一起删除；
 * PC 每轮本来就把同一份精选写进 `push_latest.json` 的 `items.picks`（19 列主表），
 * 本桥改读 push_latest，一条通道同时服务 ①pc 精选账户 ingest（PushBundleIngest）
 * ②后台自动选股跟随（AutoPickScheduler → 本桥），不再两套。
 *
 * **集合竞价龙头 v3.0 的单端分工（2026-12-07 用户确认，勿在此加本地算法）**：
 * 9:25 竞价快照（逐笔委托/量比/gap/封单）只有 PC 侧有数据源，APK 无竞价行情通道，
 * 因此 `auction` 标记与 `auto_auction_*` 结果**只能由 PC 计算后随 push_latest 下发**，
 * APK 只负责解析「来源」列打标并写入候选池，不镜像竞价算法、不自行补算 gap。
 * PC 结果缺失时 APK 的本地 DAG 兜底只跑日线同口径链（source=`auto_local_*`），
 * 不会伪造竞价直达票。其它算法新增/修改仍按双端同式镜像约定执行。
 */
object PcCandidateBridge {

    data class Pick(
        val code: String,
        val name: String,
        val period: String,
        val score: Int,
        val price: Double,
        val auction: Boolean = false,
        /** PC 推送的 pick_meta.picked_at 转毫秒；0 = 老推包无该字段，回落落库时刻 */
        val pickedAtMs: Long = 0L,
        /** 2026-12-23 硬门槛：买/卖共振信号数、K线末根日期、信号时间/价格 */
        val buyResonance: Int = 0,
        val sellResonance: Int = 0,
        val klineDate: String = "",
        val signalTime: String = "",
        val signalPrice: Double = 0.0
    )

    /**
     * 2026-11-23 用户要求：wave 信号分级(S/A/B/C)同步到 APK。
     *
     * PC 侧 `_push_bundle.publish_push_bundle` 把 `_wave_alert_export.export()`
     * 的结果挂在 push_latest.json 顶层 `wave_alerts`，这里读出来给 UI 展示。
     */
    data class WaveAlert(
        val code: String,
        val name: String,
        val grade: String,       // S/A/B/C
        val label: String,       // ⚡ 极好 / 🔥 很好 ...
        val disc: Double,        // 折价%
        val win: Double,         // 历史胜率%
        val avg: Double,         // 历史期望%
        val action: String,      // 建议重仓/多买/正常/小仓
        val reason: String,
        val price: Double,
        val waveDir: String = "",       // 2026-11-25 双向 wave：UP / DOWN / FLAT
        val waveAction: String = "",    // LOW_BUY / HIGH_SELL_KEEP / T_SELL / T_BUY_BACK / HOLD
        val waveWhy: String = "",       // 中文理由
        val waveKeepRatio: Double = 0.0,// 高抛留仓比例
        val buyType: String = "",       // S级·OBV谷拐上 等特殊标志
        val mainFlag: String = "",      // 2026-11-25 主战场 ⚡C/📈B/▲A
        val mainScheme: String = "",
        val mainColor: String = "",
        val themeTag: String = "",        // 2026-11-26 题材龙头标记 🔥/🎯/🔄/📈
        val themeBuyable: Boolean = false,// 妖股可入手
        val leaderTag: String = "",       // 2026-12-03 龙头 v2.4 标签（并入强势列）
        val leaderRole: String = "",      // emotion/cycle/hot_money/middle_army/rebound
        val leaderScore: Double = 0.0     // v2.4 LS 日线代理分
    )

    data class WaveAlerts(
        val updated: String,
        val kcDev: Double?,          // 科创50距MA20
        val alerts: List<WaveAlert>, // S/A 级（值得提醒加仓）
        val watch: List<WaveAlert>   // B/C 级（仅展示）
    ) {
        val isEmpty: Boolean get() = alerts.isEmpty() && watch.isEmpty()
    }

    private fun parseAlert(o: JSONObject): WaveAlert = WaveAlert(
        code = o.optString("code"),
        name = o.optString("name"),
        grade = o.optString("grade"),
        label = o.optString("label"),
        disc = o.optDouble("disc", 0.0),
        win = o.optDouble("win", 0.0),
        avg = o.optDouble("avg", 0.0),
        action = o.optString("action"),
        reason = o.optString("reason"),
        price = o.optDouble("price", 0.0),
        waveDir = o.optString("wave_dir"),
        waveAction = o.optString("wave_action"),
        waveWhy = o.optString("wave_why"),
        waveKeepRatio = o.optDouble("wave_keep_ratio", 0.0),
        buyType = o.optString("buy_type"),
        mainFlag = o.optString("main_flag"),
        mainScheme = o.optString("main_scheme"),
        mainColor = o.optString("main_color"),
        themeTag = o.optString("theme_tag"),
        themeBuyable = o.optBoolean("theme_buyable", false),
        leaderTag = o.optString("leader_tag"),
        leaderRole = o.optString("leader_role"),
        leaderScore = o.optDouble("leader_score", 0.0)
    )

    /** 读取 PC 推送的 wave 分级提醒；文件缺失/无该字段返回 null。 */
    fun readWaveAlerts(c: Context): WaveAlerts? {
        val f = File(c.filesDir, "push_latest.json")
        if (!f.exists() || f.length() < 20) return null
        val root = runCatching { JSONObject(f.readText()) }.getOrNull() ?: return null
        val wa = root.optJSONObject("wave_alerts") ?: return null
        val alerts = ArrayList<WaveAlert>()
        wa.optJSONArray("alerts")?.let { arr ->
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { alerts.add(parseAlert(it)) }
        }
        val watch = ArrayList<WaveAlert>()
        wa.optJSONArray("watch")?.let { arr ->
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { watch.add(parseAlert(it)) }
        }
        return WaveAlerts(
            updated = wa.optString("updated"),
            kcDev = if (wa.isNull("kc_dev")) null else wa.optDouble("kc_dev"),
            alerts = alerts,
            watch = watch
        )
    }

    /** 返回当日 PC 精选；文件缺失 / 非当日 / 解析失败 / 空池一律返回 null（触发本地兜底）。 */
    fun readToday(c: Context): List<Pick>? {
        val f = File(c.filesDir, "push_latest.json")
        if (!f.exists() || f.length() < 20) return null
        val root = runCatching { JSONObject(f.readText()) }.getOrNull() ?: return null
        // 2026-11-12 B2：旧判定用 LocalDate.now()，而 PC 每次 build() 都写
        // generated_at=now / asof=date.today() → 闸门恒放行，昨天的旧包也会被当成
        // 「当日 PC 主算」，先清空本地 auto_* 再插入旧名单并 return，跳过本地 DAG 与首板三闸。
        // 改为按「最近交易日」判：数据日与生成日均早于最近交易日 → 判陈旧，触发本地兜底。
        val minDay = com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay()
            .format(java.time.format.DateTimeFormatter.ISO_LOCAL_DATE)
        val generated = root.optString("generated_at", "")
        val asof = root.optString("asof", "")
        val genDay = generated.take(10)
        val asofDay = asof.take(10)
        if ((asofDay.isBlank() || asofDay < minDay) && (genDay.isBlank() || genDay < minDay)) {
            return null
        }
        val picks = root.optJSONObject("items")?.optJSONObject("picks") ?: return null
        val hdr = picks.optJSONArray("header") ?: return null
        val rows = picks.optJSONArray("rows") ?: return null
        // 列名 → 下标（19/13 列兼容，按列名取值不依赖顺序）
        val idx = HashMap<String, Int>()
        for (i in 0 until hdr.length()) idx[hdr.optString(i).trim()] = i
        fun col(r: org.json.JSONArray, vararg names: String): String {
            for (n in names) {
                val i = idx[n]
                if (i != null && i >= 0 && i < r.length()) {
                    val v = r.optString(i, "").trim()
                    if (v.isNotBlank() && v != "—") return v
                }
            }
            return ""
        }
        val out = LinkedHashMap<String, Pick>()
        // 2026-12-07：PC 每轮 push_latest 顶层 pick_meta = {code6:{picked_at,picked_price,minute}}，
        // 用它覆盖表里可能为空/占位的「入选价」，并把真实入选时刻传给落库（created_at）。
        val pickMeta = root.optJSONObject("pick_meta")?.optJSONObject("items")
        fun pickedAtMs(code: String): Long {
            val s = pickMeta?.optJSONObject(code)?.optString("picked_at", "") ?: return 0L
            if (s.length < 19) return 0L
            return try {
                SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).parse(s)?.time ?: 0L
            } catch (_: Exception) { 0L }
        }
        // 2026-11-12 B3：旧代码从「主表 title」推一个 period 给全表所有行，
        // 逐行「周期」列被忽略 → 短/中/长全被打成同一周期，胜率台账口径污染。
        val defaultPeriod = picks.optString("title", "短线")
            .replace(Regex("（.*?）"), "").replace("当日选股主表", "短线").trim().ifBlank { "短线" }
        for (i in 0 until rows.length()) {
            val r = rows.optJSONArray(i) ?: continue
            val name = col(r, "名称", "股票名称")
            if (name.isBlank()) continue
            val codeRaw = col(r, "代码", "股票代码", "secid")
            val code = codeRaw.takeLast(6)
            if (!code.all { it.isDigit() }) continue
            val scoreStr = col(r, "评分", "总分", "score")
            val score = scoreStr.toDoubleOrNull()?.toInt()?.coerceIn(0, 100) ?: 60
            val priceStr = col(r, "买点", "现价", "收盘", "入选价", "price")
            val colPrice = priceStr.toDoubleOrNull() ?: 0.0
            val metaPrice = try { pickMeta?.optJSONObject(code)?.optDouble("picked_price", 0.0) ?: 0.0 } catch (_: Exception) { 0.0 }
            val price = if (metaPrice > 0) metaPrice else colPrice
            val period = col(r, "周期", "持仓周期").ifBlank { defaultPeriod }
            // 竞价直达票用 auto_auction_ 前缀单独记账（旧代码 auction 恒 false，该分支是死的）
            val auction = col(r, "来源", "信号来源").contains("竞价")
            // 2026-12-23 用户硬门槛：买共振≥3 且 K线末根=最近交易日（PC push_bundle 已落这些字段）
            val meta = pickMeta?.optJSONObject(code)
            val buyRes = meta?.optInt("buy_resonance", -1) ?: -1
            val sellRes = meta?.optInt("sell_resonance", 0) ?: 0
            val kd = meta?.optString("kline_date", "")?.take(10)?.replace("-", "") ?: ""
            val minCompact = minDay.replace("-", "")
            // 2026-12-26 信号日细化：买共振≥3 且 当日卖点=0（同日卖点→买点失效）
            if (sellRes > 0 || buyRes in 0..2) continue
            if (kd.isNotBlank() && kd < minCompact) continue
            val sigTime = meta?.optString("signal_time", "") ?: ""
            val sigPrice = try { meta?.optDouble("signal_price", 0.0) ?: 0.0 } catch (_: Exception) { 0.0 }
            if (!out.containsKey(code)) out[code] = Pick(
                code, name, period, score, price, auction, pickedAtMs(code),
                if (buyRes > 0) buyRes else 0, sellRes, kd, sigTime, if (sigPrice > 0) sigPrice else price
            )
        }
        return out.values.toList().takeIf { it.isNotEmpty() }
    }

    /** 2026-12-23：买/卖信号的时间点与价格落 APK 台账（filesDir/resonance_signals.jsonl）。 */
    fun recordSignals(c: Context, picks: List<Pick>, side: String = "buy") {
        if (picks.isEmpty()) return
        runCatching {
            val f = File(c.filesDir, "resonance_signals.jsonl")
            val exist = if (f.exists()) f.readLines().takeLast(400).toSet() else emptySet()
            val ts = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(java.util.Date())
            val lines = picks.map { p ->
                val time = p.signalTime.ifBlank { ts }
                val px = if (p.signalPrice > 0) p.signalPrice else p.price
                """{"ts":"$time","date":"${time.take(10)}","code":"${p.code}","side":"$side","price":$px,"buy_resonance":${p.buyResonance},"sell_resonance":${p.sellResonance},"kline_date":"${p.klineDate}","src":"pc_push"}"""
            }.filterNot { exist.contains(it) }
            if (lines.isNotEmpty()) {
                f.appendText(lines.joinToString("\n") + "\n")
            }
        }
    }

    /**
     * 2026-12-11：push_latest 到达即把今日 PC 候选写入 ai_selected_stock，
     * 不再等「盘段守护跑一轮」。否则用户看到的状态/明细会停在上一个有票的日子。
     */
    suspend fun persistTodayToSelected(c: Context): Int {
        val pc = readToday(c) ?: return 0
        val today = LocalDate.now().toString()
        val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(c.applicationContext)
        val dao = db.aiSelectedStockDao()
        dao.deleteByDateAndSourcePrefix(today, "auto_pc_%")
        dao.deleteByDateAndSourcePrefix(today, "auto_auction_%")
        val waGrade = runCatching {
            readWaveAlerts(c)?.let { w ->
                (w.alerts + w.watch).associate { it.code.takeLast(6) to it.grade }
            }
        }.getOrNull().orEmpty()
        recordSignals(c, pc)
        dao.insertAll(pc.map { q ->
            com.chin.stockanalysis.stock.database.AiSelectedStockEntity(
                stockCode = q.code, stockName = q.name,
                source = (if (q.auction) "auto_auction_" else "auto_pc_") + q.period,
                selectedDate = today, score = q.score,
                reason = "PC主算 push_latest.json｜买共振${q.buyResonance}/卖共振${q.sellResonance}｜K线${q.klineDate}",
                buyPrice = if (q.signalPrice > 0) q.signalPrice else q.price,
                createdAt = if (q.pickedAtMs > 0) q.pickedAtMs else System.currentTimeMillis(),
                waveLevel = waGrade[q.code.takeLast(6)].orEmpty(),
                resonance = if (q.buyResonance >= 3) 1 else 0,
                resonanceStrength = q.buyResonance.toDouble()
            )
        })
        return pc.size
    }
}
