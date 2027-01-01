package com.chin.stockanalysis.daemon

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.strategy.trade.SimulatedPickEngine
import com.chin.stockanalysis.ui.CrossTabBus
import org.json.JSONObject

/**
 * push_latest.json 的单一消费入口（2026-11-07）。
 *
 * 之前 AutoPickDaemon 后台轮询、RemoteControlPanel 收到 candidates、手动下载三条路径
 * 各自下载并 refine 到 quant_auto，容易同一份内容重复建仓。这里统一「下载 → 内容指纹
 * → 写 pc 精选 → 刷新持仓页」，force=true 仅用于用户手工点「下载」。
 */
object PushBundleIngest {
    private const val TAG = "PushBundleIngest"
    private const val PREFS = "push_bundle_ingest"
    private const val KEY_SIG = "last_sig"
    private const val KEY_SIG_LITE = "last_sig_lite"
    private const val KEY_LITE_PICKS = "lite_picks"
    private const val KEY_LITE_TPLAN = "lite_tplan"
    /** 静态包版本（push_static.json 的 asof），变化才重新下载 */
    private const val KEY_STATIC_ASOF = "static_asof"
    const val FILE_BOARD_MEMBERS = "board_members.json"
    const val FILE_FUTURES = "futures.json"

    /** 2026-12-09：轻量入口「选股结果 / 做T消息」——只消费 picks + tplan。
     *  雷达/板块池/期货/长线价值表等数据请走「完整数据包」下载项，避免互相牵连。
     */
    suspend fun ingestLite(context: Context, force: Boolean = false): Pair<Int, Int> {
        val ctx = context.applicationContext
        return try {
            val mgr = CloudSyncManager(ctx)
            val cfg = mgr.loadConfig()
            if (!mgr.isConfigured(cfg)) return 0 to 0
            val r = mgr.downloadPushBundle(cfg)
            if (!r.isSuccess) return 0 to 0
            val text = r.getOrNull().orEmpty()
            if (text.isBlank()) return 0 to 0
            val sig = "lite:" + signatureOf(text)
            val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            if (!force && sig == prefs.getString(KEY_SIG_LITE, "")) {
                return (prefs.getInt(KEY_LITE_PICKS, 0) to prefs.getInt(KEY_LITE_TPLAN, 0))
            }
            val n = SimulatedPickEngine.consumePushBundlePicks(ctx)
            val m = consumeTPlan(ctx, text)
            consumeTCards(ctx, text)
            consumeEtfUniverse(ctx, text)
            consumeAuctionDirect(ctx, text)
            com.chin.stockanalysis.ui.CrossTabBus.postHoldingsChanged()
            com.chin.stockanalysis.service.PickAlertOverlayService.render(ctx)
            prefs.edit().putString(KEY_SIG_LITE, sig)
                .putInt(KEY_LITE_PICKS, n).putInt(KEY_LITE_TPLAN, m).apply()
            Log.i(TAG, "选股/做T轻量包: $n 只候选→pc精选；$m 条做T消息")
            n to m
        } catch (e: Exception) {
            Log.w(TAG, "轻量包消费失败: ${e.message}")
            0 to 0
        }
    }

    /** items.t_cards → filesDir/push_t_cards.json（PC 做T/波段/解套建议卡，本机缓存）。 */
    fun consumeTCards(ctx: Context, text: String): Int {
        try {
            val root = org.json.JSONObject(text)
            val cards = (root.optJSONObject("items") ?: return 0).optJSONObject("t_cards") ?: return 0
            ctx.openFileOutput("push_t_cards.json", Context.MODE_PRIVATE).use {
                it.write(cards.toString().toByteArray())
            }
            return cards.optInt("total", 0)
        } catch (e: Exception) {
            Log.w(TAG, "t_cards 落盘失败: ${e.message}")
            return 0
        }
    }

    /** items.auction_direct → filesDir/auction_direct.json（PC 9:25 稳定层低吸直达命中，巡诊页标记用）。 */
    fun consumeAuctionDirect(ctx: Context, text: String): Int {
        try {
            val root = org.json.JSONObject(text)
            val ad = (root.optJSONObject("items") ?: return 0).optJSONObject("auction_direct") ?: return 0
            if ((ad.optJSONArray("hits") ?: org.json.JSONArray()).length() == 0) return 0
            ctx.openFileOutput("auction_direct.json", Context.MODE_PRIVATE).use {
                it.write(ad.toString().toByteArray())
            }
            return ad.optJSONArray("hits").length()
        } catch (e: Exception) {
            Log.w(TAG, "auction_direct 落盘失败: ${e.message}")
            return 0
        }
    }

    /** items.etf_universe → filesDir/etf_universe.json（全市场 ETF 池，雷达 ETF 搜索覆盖所有 ETF）。 */
    fun consumeEtfUniverse(ctx: Context, text: String): Int {
        try {
            val root = org.json.JSONObject(text)
            val eu = (root.optJSONObject("items") ?: return 0).optJSONObject("etf_universe") ?: return 0
            val arr = eu.optJSONArray("rows") ?: return 0
            val rows = org.json.JSONArray()
            for (i in 0 until arr.length()) {
                val r = arr.optJSONArray(i) ?: continue
                if (r.length() < 2) continue
                rows.put(org.json.JSONObject()
                    .put("code", r.optString(0, ""))
                    .put("name", r.optString(1, ""))
                    .put("price", r.optDouble(2, 0.0))
                    .put("pct", r.optDouble(3, 0.0)))
            }
            if (rows.length() < 500) return 0
            val doc = org.json.JSONObject()
                .put("asof", eu.optString("asof", ""))
                .put("count", rows.length())
                .put("rows", rows)
            ctx.openFileOutput("etf_universe.json", Context.MODE_PRIVATE).use {
                it.write(doc.toString().toByteArray())
            }
            return rows.length()
        } catch (e: Exception) {
            Log.w(TAG, "etf_universe 落盘失败: ${e.message}")
            return 0
        }
    }

    /** items.tplan → filesDir/push_tplan.json（做T消息，供工作台/详情页展示）。 */
    fun consumeTPlan(ctx: Context, text: String): Int {
        try {
            val root = org.json.JSONObject(text)
            val tplan = (root.optJSONObject("items") ?: return 0).optJSONObject("tplan") ?: return 0
            ctx.openFileOutput("push_tplan.json", Context.MODE_PRIVATE).use {
                it.write(tplan.toString().toByteArray())
            }
            return tplan.optInt("total", 0).let { if (it > 0) it else tplan.length() }
        } catch (e: Exception) {
            Log.w(TAG, "tplan 落盘失败: ${e.message}")
            return 0
        }
    }

    suspend fun ingest(context: Context, force: Boolean = false): Int {
        val ctx = context.applicationContext
        return try {
            val mgr = CloudSyncManager(ctx)
            val cfg = mgr.loadConfig()
            if (!mgr.isConfigured(cfg)) return 0
            val r = mgr.downloadPushBundle(cfg)
            if (!r.isSuccess) return 0
            val text = r.getOrNull().orEmpty()
            if (text.isBlank()) return 0
            // 2026-12-09：静态大块（长线价值表/板块成分/周更宇宙）从独立包取
            val staticText = ensureStaticBundle(ctx, mgr, cfg, text)
            val sig = signatureOf(text)
            val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            if (!force && sig == prefs.getString(KEY_SIG, "")) {
                // 2026-12-11：内容未变也必须保证今日精选表已写（安装/重启后旧 sig 命中会提前返回，
                // 导致状态页停在上一个交易日）。只 upsert 今日 PC 候选，不做重下载。
                runCatching { PcCandidateBridge.persistTodayToSelected(ctx) }
                return 0
            }
            val n = SimulatedPickEngine.consumePushBundlePicks(ctx)
            // 2026-12-11：今日 PC 候选同步写 ai_selected_stock，状态/明细不再停在旧日期。
            val selN = runCatching { PcCandidateBridge.persistTodayToSelected(ctx) }.getOrDefault(0)
            // 2026-11-19：QMT 实盘持仓（qmt_live）按真实数量/成本只读写入（不走 refine 模拟建仓）
            val qmtN = SimulatedPickEngine.consumePushQmtHoldings(ctx)
            consumeTCards(ctx, text)
            consumeEtfUniverse(ctx, text)
            consumeAuctionDirect(ctx, text)
            // 2026-11-29 §128：共振埋伏候选落盘，供 WboShort.scan 读（与PC +20口径一致）
            consumeResonanceAmbush(ctx, text)
            // 2026-12-21：PC WBO 股池落盘（WboUniverse 读 filesDir/wbo_pool.json）
            consumeJsonFile(ctx, text, "wbo_pool", "wbo_pool.json")
            // 2027-01-01：单票寻找机会卖出意图 + 按票最低浮盈阈值（SeekSellGate 消费）
            consumeJsonFile(ctx, text, "seek_sell_intents", "seek_sell_intents.json")
            // 2027-01-01：高息周期股 S 级低位候选（PB10年低分位+经营现金流覆盖+周期非顶部）
            consumeJsonFile(ctx, text, "cyclical_low_position", "cyclical_low_position.json")
            // 2026-11-29 §139：长线价值闸的数据表（高息×周期×分红融资比），PC 单一事实源
            consumeLongValueTable(ctx, staticText)
            // 2026-12-04：板块成分随包下发（东财限流时龙头页/股池的本地兜底）
            consumeBoardMembers(ctx, staticText)
            // 2026-12-04：期货只读监控（股指基差/美股期货/商品）落盘，供雷达页展示
            consumeFutures(ctx, text)
            // 2026-12-05：雷达信号效益（D+1~D+5 最高价/收盘口径）落盘
            consumeJsonFile(ctx, text, "radar_stats", "radar_stats.json")
            // 2026-12-06：周更基础池覆盖文件（PC midcap_dynamic 产物）
            consumeJsonFile(ctx, staticText, "candidate_universe", "candidate_universe_override.json")
            // 2026-12-09：板块池分类（PC 主算：传统≤4 / 冷门1 / 暴涨后暴跌≤4 / 热门9），
            // 股池取样优先读它（HotSectorStockPool.loadPcModes），缺失才本地判定。
            consumeJsonFile(ctx, text, "sector_pool", "sector_pool.json")
            CrossTabBus.postHoldingsChanged()
            // 2026-11-07：新推送到达时让后台浮窗立刻重绘（只重绘、不再下载，避免递归）。
            com.chin.stockanalysis.service.PickAlertOverlayService.render(ctx)
            prefs.edit().putString(KEY_SIG, sig).apply()
            Log.i(TAG, "push_latest 已消费: $n 只候选→pc精选；$qmtN 只→qmt_live；$selN 只→今日精选表")
            n
        } catch (e: Exception) {
            Log.w(TAG, "push_latest 消费失败: ${e.message}")
            0
        }
    }

    /**
     * 2026-12-09：静态大块已拆到 `push_static.json`（长线价值表 343KB + 板块成分 165KB +
     * 周更宇宙 99KB），主包只剩 13KB 动态段。这里按主包的 `static_asof` 判断：
     *  · 与本地一致 → 直接读已落盘的静态包（零网络）
     *  · 不一致 → 下载静态包（带 ETag 条件请求）
     *  · 旧包没有 static_asof → 回落主包文本（兼容未升级的 PC）
     */
    private suspend fun ensureStaticBundle(
        ctx: Context,
        mgr: CloudSyncManager,
        cfg: CloudSyncManager.CloudConfig,
        mainText: String
    ): String {
        val asof = try {
            org.json.JSONObject(mainText).optString("static_asof")
        } catch (_: Exception) {
            ""
        }
        if (asof.isBlank()) return mainText
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val f = java.io.File(ctx.filesDir, "push_static.json")
        if (prefs.getString(KEY_STATIC_ASOF, "") == asof && f.isFile && f.length() > 0) {
            return runCatching { f.readText() }.getOrDefault(mainText)
        }
        val base = cfg.pushKey.trim().trimEnd('/').substringBeforeLast('/')
        val key = "$base/push_static.json"
        val r = mgr.downloadJsonTo(cfg, key, "push_static.json", "静态包")
        return if (r.isSuccess) {
            prefs.edit().putString(KEY_STATIC_ASOF, asof).apply()
            r.getOrNull().orEmpty().ifBlank { mainText }
        } else {
            Log.w(TAG, "静态包下载失败，回落主包: ${r.exceptionOrNull()?.message}")
            mainText
        }
    }

    /** 共振埋伏候选落盘（PC _push_bundle 挂顶层 resonance_ambush）。 */
    fun consumeResonanceAmbush(ctx: Context, text: String) {
        try {
            val root = JSONObject(text)
            val ra = root.optJSONObject("resonance_ambush") ?: return
            val codes = ra.optJSONArray("codes") ?: return
            val arr = org.json.JSONArray()
            for (i in 0 until codes.length()) arr.put(codes.optString(i))
            ctx.openFileOutput("resonance_ambush.json", Context.MODE_PRIVATE).use {
                it.write(org.json.JSONObject().put("codes", arr).toString().toByteArray())
            }
            Log.i(TAG, "共振埋伏候选已落盘 ${codes.length()} 只")
        } catch (e: Exception) {
            Log.w(TAG, "共振埋伏落盘失败: ${e.message}")
        }
    }

    /** 通用：把 push_latest 顶层某个 JSON 对象落到 filesDir/<fileName>。 */
    fun consumeJsonFile(ctx: Context, text: String, key: String, fileName: String) {
        try {
            val o = JSONObject(text).optJSONObject(key) ?: return
            ctx.openFileOutput(fileName, Context.MODE_PRIVATE).use { it.write(o.toString().toByteArray()) }
        } catch (e: Exception) {
            Log.w(TAG, "$key 落盘失败: ${e.message}")
        }
    }

    /** 期货只读监控落盘（PC futures_monitor；push_latest 顶层 futures）。 */
    fun consumeFutures(ctx: Context, text: String) {
        try {
            val f = JSONObject(text).optJSONObject("futures") ?: return
            ctx.openFileOutput(FILE_FUTURES, Context.MODE_PRIVATE).use {
                it.write(f.toString().toByteArray())
            }
            Log.i(TAG, "期货监控已落盘")
        } catch (e: Exception) {
            Log.w(TAG, "期货监控落盘失败: ${e.message}")
        }
    }

    /**
     * 板块成分落盘（PC `push_bundle` 挂顶层 `board_members = {count, items:{板块名:[sh600000,...]}}`）。
     * 用途：东财 push2 限流/超时时，龙头页与股池用本地成分兜底，不再「正在取成分」卡住。
     */
    fun consumeBoardMembers(ctx: Context, text: String) {
        try {
            val bm = JSONObject(text).optJSONObject("board_members") ?: return
            val items = bm.optJSONObject("items") ?: return
            if (items.length() == 0) return
            ctx.openFileOutput(FILE_BOARD_MEMBERS, Context.MODE_PRIVATE).use {
                it.write(items.toString().toByteArray())
            }
            Log.i(TAG, "板块成分已落盘 ${items.length()} 个板块")
        } catch (e: Exception) {
            Log.w(TAG, "板块成分落盘失败: ${e.message}")
        }
    }

    /** 长线价值宇宙表落盘（PC _long_value_table.py 算好，push_latest 顶层 long_value_table）。 */
    fun consumeLongValueTable(ctx: Context, text: String) {
        try {
            val lvt = JSONObject(text).optJSONObject("long_value_table") ?: return
            val items = lvt.optJSONObject("items") ?: return
            val out = JSONObject().put("asof", lvt.optString("asof"))
                .put("minDivYield", lvt.optDouble("minDivYield", 4.0))
                .put("minDivFinRatio", lvt.optDouble("minDivFinRatio", 1.0))
                .put("items", items)
            ctx.openFileOutput("long_value_table.json", Context.MODE_PRIVATE).use {
                it.write(out.toString().toByteArray())
            }
            Log.i(TAG, "长线价值表已落盘 ${items.length()} 只")
        } catch (e: Exception) {
            Log.w(TAG, "长线价值表落盘失败: ${e.message}")
        }
    }

    /** 按列名取代码/名称，不依赖 19 列主表的列顺序；generated_at 变化也视为新内容。 */
    fun signatureOf(text: String): String {
        val root = JSONObject(text)
        val sec = root.optJSONObject("items")?.optJSONObject("picks")
            ?: return text.hashCode().toString()
        val hdr = sec.optJSONArray("header") ?: return text.hashCode().toString()
        val rows = sec.optJSONArray("rows") ?: return text.hashCode().toString()
        val idx = HashMap<String, Int>()
        for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
        val codeIdx = idx["代码"] ?: return text.hashCode().toString()
        val nameIdx = idx["名称"] ?: 0
        val sb = StringBuilder()
            .append(root.optString("generated_at")).append('|')
            .append(sec.optString("title")).append('|')
            .append(rows.length()).append('|')
        for (i in 0 until rows.length()) {
            val r = rows.optJSONArray(i) ?: continue
            sb.append(r.optString(codeIdx)).append(',')
                .append(r.optString(nameIdx)).append(';')
        }
        // 2026-11-19：把 QMT 实盘持仓段并入指纹——只变持仓、picks 没变时也要消费，
        // 否则 APK 会因指纹相同跳过，新持仓永远不生效。
        val qh = root.optJSONObject("items")?.optJSONObject("qmt_holdings")
        if (qh != null) {
            val qhRows = qh.optJSONArray("rows")
            sb.append("|QMT|").append(qhRows?.length() ?: 0)
            if (qhRows != null) {
                for (i in 0 until qhRows.length()) {
                    val r = qhRows.optJSONArray(i) ?: continue
                    sb.append(r.optString(0)).append(':').append(r.optString(2)).append(';')
                }
            }
        }
        // 2026-11-29：长线价值表 asof 变化也触发消费（否则长线闸一直用旧比值）。
        val lvt = root.optJSONObject("long_value_table")
        if (lvt != null) sb.append("|LVT|").append(lvt.optString("asof"))
        return sb.toString().hashCode().toString()
    }
}
