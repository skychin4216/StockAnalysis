package com.chin.stockanalysis.ui

import android.graphics.Color
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.SectorDailyRecordEntity
import com.chin.stockanalysis.strategy.backtest.flowIntensity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import kotlin.math.abs
import kotlin.math.sqrt

/**
 * 板块资金流热力图（2026-09-22 新增，与「趋势图」并列）。
 *
 * ## 它回答什么问题
 *
 * 「趋势图」看的是**价格**，这里看的是**钱**。X 轴是交易日，Y 轴是板块，
 * 颜色是资金流强度 —— **左右拖动 X 轴就能看到板块轮动的过程**：
 * 今天医药最红，两周前是半导体，一个月前是银行，一眼看出主线怎么换的。
 *
 * ## 着色指标：为什么必须除以市值
 *
 * 直接用「主力净流入」绝对值会**系统性偏向大市值板块**：
 * 银行日净流入 10 亿 vs 小盘题材 2 亿，看着银行强 5 倍；但银行市值约 5 万亿、
 * 题材约 300 亿，**单位市值承载的资金差几十倍** —— 真正的"资金涌入"是题材。
 *
 * 所以主指标是 **资金流强度 = 主力净流入 ÷ 板块市值 × 100%**，
 * 与「换手率 = 成交额 ÷ 流通市值」同构，也和本项目 `_market_env.py` 里
 * 已在用的 CMF / MFI 是同一套语言。
 *
 * ## 两级降级（保证任何数据状态都能出图）
 *
 * 1. `marketCap > 0` → 用**资金流强度**（跨板块可比，最优）
 * 2. `marketCap == 0`（2026-09-22 迁移之前的老数据）→ 退化为**板块内 Z-score**，
 *    即"该板块今天相对自己历史是不是异常流入"，同样不受市值偏差影响。
 *
 * 两条路径都不除零、都不会整片同色。
 */
class SectorFlowHeatmapFragment : Fragment() {

    companion object {
        private const val TAG = "SectorFlowHeatmap"

        /** 展示的交易日数量（板块日记录保留 120 天，这里默认看 60 天，可调）。 */
        private const val DAYS = 60

        /** 最多画多少个板块（Y 轴行数）。太多行会挤成马赛克。 */
        private const val MAX_ROWS = 40
    }

    private var webView: WebView? = null
    private lateinit var statusTv: TextView

    // 2026-10-29 修「热力图空白 / renderHeatmap is not defined」：
    // loadPage() 是异步的，onCreateView 里紧接着 loadData() 就 evaluateJavascript，
    // 此时页面 JS 上下文还没建好 → 报 Uncaught ReferenceError: renderHeatmap is not defined，
    // 而且缓存命中的分支不会再调一次渲染 → 页面永久空白。
    // 现在把要渲染的 JSON 暂存，等 onPageFinished 再 flush（页面没就绪时排队）。
    private var pageReady = false
    private var pendingJs: String? = null

    /** 渲染（页面未就绪则排队，onPageFinished 后自动补渲染） */
    private fun render(json: String) {
        val wv = webView ?: return
        if (!pageReady) { pendingJs = json; return }
        wv.evaluateJavascript("renderHeatmap(${JSONObject.quote(json)})", null)
    }

    override fun onCreateView(
        inflater: android.view.LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        // 每次重建 view 都是新的 WebView 上下文 → 就绪标记与排队数据必须重置，
        // 否则二次进页面时 pageReady 仍是 true，会在页面就绪前就 evaluateJavascript（老 bug 会复现）。
        pageReady = false
        pendingJs = null
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#11151c"))
        }

        statusTv = TextView(ctx).apply {
            text = "正在读取板块资金流…"
            textSize = 11f
            setTextColor(Color.parseColor("#90a4ae"))
            setPadding(dp(12), dp(6), dp(12), dp(6))
        }
        root.addView(statusTv)

        val wv = WebView(ctx).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            setBackgroundColor(Color.parseColor("#11151c"))
            // 允许 JS 弹出「全选/复制」不受影响；本页不需要文件访问
            settings.allowFileAccess = true
            // 2026-10-29：页面加载完成后再 flush 待渲染数据（见 pendingJs 注释）
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    pageReady = true
                    pendingJs?.let { json ->
                        pendingJs = null
                        view?.evaluateJavascript("renderHeatmap(${JSONObject.quote(json)})", null)
                        Log.i(TAG, "页面就绪，补渲染热力图（排队数据 ${json.length} 字符）")
                    }
                }
            }
        }
        root.addView(wv, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        webView = wv

        loadPage(wv)
        loadData()

        return root
    }

    private fun loadPage(wv: WebView) {
        try {
            val html = requireContext().assets.open("sector_flow_heatmap.html")
                .bufferedReader().use { it.readText() }
            wv.loadDataWithBaseURL(
                "file:///android_asset/", html, "text/html", "UTF-8", null
            )
        } catch (e: Exception) {
            Log.e(TAG, "热力图页面加载失败", e)
            status("⚠️ 热力图加载失败: ${e.message}")
        }
    }

    // ══════════════════ 数据装配 ══════════════════

    private fun loadData() {
        // ① 先读磁盘缓存（2026-10-25 新增，kline 同思路）：有缓存立刻渲染，避免每次进页面都
        //    重新扫 60 个交易日 × 几十个板块的 sector_daily_record（用户反馈"加载很久"）。
        val cached = readCache()
        if (cached != null) {
            status("⚡ 缓存 · ${cached.second}")
            render(cached.first)
        } else {
            status("正在读取板块资金流…（首次需扫描 60 个交易日板块记录，之后秒开）")
        }
        viewLifecycleOwner.lifecycleScope.launch {
            // ② 数据指纹（最新几个交易日 + 总行数）：没变就直接用缓存，不再重建
            val fp = withContext(Dispatchers.IO) {
                try { fingerprint() } catch (e: Exception) { Log.w(TAG, "指纹计算失败", e); "" }
            }
            if (cached != null && fp.isNotEmpty() && fp == cachedFp) {
                Log.i(TAG, "热力图缓存命中（fp=$fp），跳过重建")
                return@launch
            }
            if (cached != null) status("板块数据已更新，后台重建热力图…")
            val payload = withContext(Dispatchers.IO) {
                try {
                    buildPayload()
                } catch (e: Exception) {
                    Log.e(TAG, "板块资金流读取失败", e)
                    null
                }
            }
            if (!isAdded) return@launch
            if (payload == null) {
                if (cached == null) status("⚠️ 板块数据读取失败（可稍后重试）")
                return@launch
            }
            val (json, summary) = payload
            status(summary)
            render(json)
            // ③ 落盘缓存（含指纹），下次进页面直接命中
            withContext(Dispatchers.IO) { writeCache(fp, json, summary) }
        }
    }

    // ══════════════════ 磁盘缓存（filesDir/sector_flow_heatmap.json）══════════════════
    //
    // 为什么需要：板块日记录（sector_daily_record）每天收盘写入，60 日 × 几十个板块，
    // 每次进「热力图」都要全表扫一遍 → 首屏长时间停在「正在读取板块资金流…」。
    // 现改为：先把上次算好的 payload 秒渲染，再用「最新交易日 + 总行数」指纹判断是否需要重建。
    // 数据每天只变一次（收盘写入），因此正常情况下一天最多重建一次。

    /** 缓存里的数据指纹（最近几个交易日 + 总行数；任一变化即视为数据已更新） */
    private var cachedFp: String = ""

    private fun cacheFile(): java.io.File =
        java.io.File(requireContext().filesDir, "sector_flow_heatmap.json")

    /** 读缓存 → (payloadJson, summary)；无缓存/损坏返回 null（同时把指纹带回 cachedFp） */
    private fun readCache(): Pair<String, String>? {
        return try {
            val f = cacheFile()
            if (!f.exists() || f.length() < 32) return null
            val o = JSONObject(f.readText())
            val json = o.optString("json")
            if (json.isBlank()) return null
            cachedFp = o.optString("fp")
            val ts = o.optLong("ts", 0L)
            val when_ = if (ts > 0) java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.CHINA)
                .format(java.util.Date(ts)) else ""
            val sum = o.optString("summary")
            json to (if (when_.isEmpty()) sum else "$when_ · $sum")
        } catch (e: Exception) {
            Log.w(TAG, "热力图缓存读取失败（忽略）: ${e.message}")
            null
        }
    }

    private fun writeCache(fp: String, json: String, summary: String) {
        try {
            val o = JSONObject().apply {
                put("ts", System.currentTimeMillis())
                put("fp", fp)
                put("summary", summary)
                put("json", json)
            }
            cacheFile().writeText(o.toString())
        } catch (e: Exception) {
            Log.w(TAG, "热力图缓存写入失败（忽略）: ${e.message}")
        }
    }

    /** 数据指纹 = 最近 3 个交易日 + 总行数（轻量查询，不扫明细） */
    private suspend fun fingerprint(): String {
        val dao = StockDatabase.getInstance(requireContext()).sectorDailyRecordDao()
        val ds = dao.getAvailableDates(3)
        if (ds.isEmpty()) return "empty"
        val cnt = try { dao.countAll() } catch (_: Exception) { 0 }
        return ds.joinToString(",") + "#" + cnt
    }

    /**
     * 读取最近 [DAYS] 个交易日的板块记录，装配成热力图数据。
     *
     * @return (JSON 字符串, 状态栏摘要文案)；无数据时 JSON 为空对象（页面自会提示）
     */
    private suspend fun buildPayload(): Pair<String, String> {
        val dao = StockDatabase.getInstance(requireContext()).sectorDailyRecordDao()
        var rows = dao.getRecentDays(DAYS)
        if (rows.isEmpty()) {
            // ★ 2026-11-06「热力图以前实现过、后来改坏了」：代码其实完整，坏在两处 ——
            //   ① 入口 2026-10-25 从「热门行情」迁到「股票→K线趋势」后找不到（已恢复 Tab）；
            //   ② sector_daily_record 空表时直接返回空 JSON → 整片黑，看起来像没实现。
            //   这里做数据自愈：从 daily_snapshot 反推近 DAYS 日板块日数据再重读一次。
            runCatching {
                com.chin.stockanalysis.strategy.backtest.SectorRotationEngine(requireContext())
                    .rebuildSectorDailyFromSnapshots(DAYS)
            }.onFailure { Log.w(TAG, "板块日数据反推失败", it) }
            rows = dao.getRecentDays(DAYS)
        }
        if (rows.isEmpty()) {
            return JSONObject().toString() to "暂无板块记录（已尝试从日线反推；请先同步日线数据）"
        }

        // X 轴：降序日期（从左到右 = 时间倒推，最新交易日放在最前面，符合「最新在前」的查看习惯）
        val dates = rows.map { it.date }.distinct().sortedDescending()
        val dateIdx = dates.withIndex().associate { (i, d) -> d to i }

        // ── 主指标判定：按**市值覆盖率**而非"任意一条有市值" ──
        //
        // 为什么不能用 `any{}`：市值字段是 2026-09-22 才随本次改动开始记录的。
        // 若今天存了一批带市值的数据就切成「净流入÷市值」，那**之前 59 天的格子
        // 全是 null，整个热力图会几乎全黑**，要等 60 天才能看清 —— 体验很差。
        //
        // 所以要求覆盖率达到 30% 才切换主指标；未达标期间用板块内 Z-score
        // （同样不受市值偏差影响，且历史数据是完整的）。
        val capRows = rows.count { it.marketCap > 0 }
        val capRatio = if (rows.isEmpty()) 0.0 else capRows.toDouble() / rows.size
        val hasCap = capRatio >= 0.30
        val metric = if (hasCap) "flow_intensity" else "zscore"

        // 按板块聚合
        val bySector = rows.groupBy { it.sectorCode }
        data class Row(val name: String, val values: Array<Double?>, val weight: Double)

        val built = ArrayList<Row>(bySector.size)
        for ((_, recs) in bySector) {
            val vals = arrayOfNulls<Double>(dates.size)
            for (r in recs) {
                val i = dateIdx[r.date] ?: continue
                vals[i] = if (hasCap) r.flowIntensity() else null
            }
            // 退化路径：板块内 Z-score（用自身窗口均值/标准差，不跨板块比较）
            if (!hasCap) {
                val nums = vals.filterNotNull()
                if (nums.size >= 3) {
                    val m = nums.average()
                    val sd = sqrt(nums.sumOf { (it - m) * (it - m) } / nums.size)
                    if (sd > 1e-9) {
                        for (i in vals.indices) vals[i] = vals[i]?.let { (it - m) / sd }
                    }
                }
            }
            val present = vals.filterNotNull()
            if (present.isEmpty()) continue
            // 排序权重：窗口内净额的方向与持续性（用绝对值和，突出"大进大出"）
            val weight = present.sumOf { abs(it) }
            built.add(Row(recs.last().sectorName.ifBlank { recs.last().sectorCode }, vals, weight))
        }

        val top = built.sortedByDescending { it.weight }.take(MAX_ROWS)
        if (top.isEmpty()) {
            return JSONObject().toString() to "板块记录里没有有效的资金流数据"
        }

        val rowsJson = JSONArray()
        for (r in top.sortedByDescending { r ->
            // 行序：按窗口内净流入总和排（红的在上，符合直觉）
            r.values.filterNotNull().sum()
        }) {
            rowsJson.put(JSONObject().apply {
                put("name", r.name)
                put("values", JSONArray().apply {
                    r.values.forEach { v -> if (v == null) put(JSONObject.NULL) else put(v) }
                })
            })
        }

        val payload = JSONObject().apply {
            put("dates", JSONArray().apply { dates.forEach { put(it) } })
            put("rows", rowsJson)
            put("metric", metric)
            put("unit", if (hasCap) "%" else "σ")
            put("note",
                if (hasCap) "资金流强度 = 主力净流入 ÷ 板块市值 × 100%，跨板块可比"
                else "市值字段缺失（2026-09-22 之前的历史数据），暂用板块内 Z-score")
        }

        val days = dateIdx.size
        val pct = (capRatio * 100).toInt()
        val summary = if (hasCap)
            "净流入÷市值 · 板块 ${top.size} 个 · $days 个交易日 · 市值覆盖 $pct% · 拖动看轮动"
        else
            "板块内 Z-score（市值覆盖仅 $pct%，需 ≥30% 才切到「净流入÷市值」）· ${top.size} 个板块 · $days 个交易日"

        return payload.toString() to summary
    }

    // ══════════════════ 工具 ══════════════════

    private fun status(s: String) {
        if (!isAdded) return
        activity?.runOnUiThread { if (isAdded) statusTv.text = s }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    override fun onDestroyView() {
        super.onDestroyView()
        webView?.destroy()
        webView = null
    }
}
