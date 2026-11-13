package com.chin.stockanalysis.ui

import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.LinearLayout.LayoutParams
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.LeaderStock
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.dragon.DragonHeadEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap

/**
 * ## 热门行情 →「🐉 龙头」页（2026-11-05 重做）
 *
 * 旧版是「每个行业一张卡片 + 卡片内 3 只市值龙头」：15 张卡片一次性铺 15 个「⏳ 龙头获取中」骨架，
 * 请求失败/慢时整片空白，且没有评分——不符合「龙头节点选股方案」的判定口径。
 *
 * 新版 = **一张紧凑表格 + 点行展开评分榜**：
 *   列：板块 | 涨幅 | 主力净流入 | 涨停 | 🐉真龙头(排第一) | 分
 *   点行 → 展开该板块 Top20 成分的**打分榜**（真龙头永远第一行）
 *   点板块名 → 进板块详情页（原 Top20 完整龙头表）
 *
 * 打分口径 = `DragonHeadEngine`（镜像 PC `smalltools/_dragon_head.py`），
 * 板块上下文用「Top20 成分当日涨幅分布」近似（设备端拿不到全量成分与历史资金流，UI 已注明）。
 *
 * 数据：东财板块榜（[EastMoneyHotSectorSource.industrySectors]）+ 板块成分
 *      [EastMoneyHotSectorSource.fetchSectorLeaders] + 本机日线 daily_snapshot。
 */
class SectorLeaderMapFragment : Fragment() {

    companion object {
        private const val ARG_TITLE = "title"
        private const val MAX_SECTORS = 12          // 表格覆盖的活跃行业数
        private const val LEADERS_TOP_N = 20        // 每板块成分（打分池）
        private const val SHOW_ROWS = 8             // 展开后展示前 N 名
        private const val CACHE_TTL_MS = 10 * 60_000L

        fun newInstance(title: String = "行业龙头（打分）"): SectorLeaderMapFragment =
            SectorLeaderMapFragment().also {
                it.arguments = Bundle().apply { putString(ARG_TITLE, title) }
            }

        private val cache = ConcurrentHashMap<String, Entry>()

        /** 2026-11-08：列权重（去掉「分」列后 5 列）板块/涨幅/主力/涨停/龙头 */
        private val COL_W = floatArrayOf(2.05f, 1.0f, 1.10f, 0.75f, 2.60f)
        private val COL_KEYS = arrayOf("", "chg", "flow", "lu", "")

        private const val C_BG = "#F5F6FA"
        private const val C_CARD = "#FFFFFF"
        private const val C_UP = "#E53935"
        private const val C_DOWN = "#43A047"
        private const val C_TEXT = "#1A1A2E"
        private const val C_SUB = "#8A94A6"
        private const val C_HEAD = "#E3F2FD"
        private const val C_HEAD_TX = "#1565C0"
    }

    private lateinit var column: LinearLayout
    private lateinit var updateTv: TextView
    private lateinit var summaryTv: TextView
    private var job: Job? = null
    private var fillJob: Job? = null
    private val rows = LinkedHashMap<String, RowHolder>()
    private var expandedCode: String? = null
    private var builtFor = ""          // 已建表的板块集合指纹（变了才重建，否则只刷新数字）
    /** 2026-11-08：排序状态 "" | chg(涨幅) | flow(主力) | lu(涨停) */
    private var sortKey: String = ""
    private var sortAsc: Boolean = true

    /** 板块成分 + 打分结果缓存条目（按板块代码，10 分钟） */
    private class Entry(
        val time: Long,
        val rows: List<DragonHeadEngine.Row>,
        val luCnt: Int,
        val height: Int,
        val upRatio: Double,
        val fromCache: Boolean = false,
    )

    private class RowHolder(
        val row: LinearLayout,
        val chgTv: TextView,
        val flowTv: TextView,
        val luTv: TextView,
        val leaderTv: TextView,
        val detail: LinearLayout,
    )

    override fun onCreateView(inflater: LayoutInflater, c: ViewGroup?, b: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor(C_BG))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }

        // ── 顶栏（2 行，紧凑）──
        val top = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(12), dp(6), dp(12), dp(6))
        }
        val t1 = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        }
        // 2026-11-08：去掉「🐉 行业龙头（打分）」标题（用户要求删掉），只留右上角更新时间
        t1.addView(View(ctx), LayoutParams(0, 1, 1f))
        updateTv = TextView(ctx).apply {
            text = "加载中…"; textSize = 10f; setTextColor(Color.parseColor(C_SUB))
        }
        t1.addView(updateTv)
        top.addView(t1)
        summaryTv = TextView(ctx).apply {
            text = "点板块行展开评分榜；🐉=真龙头（放板块第一位）｜ 涨幅/主力/涨停 可点表头排序"
            textSize = 10f; setTextColor(Color.parseColor(C_SUB)); setPadding(0, dp(2), 0, 0)
        }
        top.addView(summaryTv)
        root.addView(top, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))

        column = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(16))
        }
        val sv = ScrollView(ctx).apply { isVerticalScrollBarEnabled = false }
        sv.addView(column, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        val swipe = QuantUiKit.swipeWrap(requireContext(), sv, onRefresh = {
            lifecycleScope.launch {
                val s = withContext(Dispatchers.IO) {
                    EastMoneyHotSectorSource().fetchSectorsByTypeDirect(2, MAX_SECTORS)
                }
                if (s.isNotEmpty()) renderSectors(s)
            }
        })
        root.addView(swipe, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))
        return root
    }

    override fun onDestroyView() {
        job?.cancel(); fillJob?.cancel()
        rows.clear(); builtFor = ""; expandedCode = null
        super.onDestroyView()
    }

    // ══════════════ 主循环：跟随池调度刷新 ══════════════

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        // 2026-11-12：确保热门板块调度器在跑（否则 industrySectors 永不更新 → 龙头长期空白/不刷新）。
        // 之前只有「热门行情」页会启动它，龙头页自己从不启动，这就是「龙头没有刷新」的根因。
        runCatching { EastMoneyHotSectorSource.startPoolScheduler(viewLifecycleOwner.lifecycleScope) }
        // 2026-11-13（任务2）：龙头页首屏先出**上次板块列表盘缓存**，再后台刷新。
        // 之前 industrySectors 是进程内静态、冷启必为空 → 必须等一次网络（下班后/弱网时就是长时间「加载中…」），
        // 这也是「其他页签先出、只有龙头慢」的根因（行业/概念/指数页有本地缓存兜底）。
        val cachedFirst = readSectorListCache(requireContext())
        if (cachedFirst.isNotEmpty()) {
            renderSectors(cachedFirst.take(MAX_SECTORS), fromCache = true)
            summaryTv.text = "⏳ 显示上次缓存，正在刷新板块数据…"
        }
        job = viewLifecycleOwner.lifecycleScope.launch {
            var fail = 0
            while (isActive) {
                val sectors = EastMoneyHotSectorSource.industrySectors
                if (sectors.isNotEmpty()) {
                    fail = 0
                    renderSectors(sectors.take(MAX_SECTORS))
                } else {
                    fail++
                    // 自愈：调度器未提供数据时直拉一次兜底（行业 type=2），避免「龙头空白/不刷新」
                    runCatching {
                        withContext(Dispatchers.IO) {
                            EastMoneyHotSectorSource().fetchSectorsByTypeDirect(2, MAX_SECTORS)
                        }
                    }.getOrNull()?.takeIf { it.isNotEmpty() }?.let { renderSectors(it) }
                }
                // 成功分支 30s 轮询（之前 10 分钟，导致列表长期不更新）；失败按 2s/5s 递增重试
                delay(when (fail) { 1 -> 2_000L; 2 -> 5_000L; else -> 30_000L })
            }
        }
    }

    override fun onResume() {
        super.onResume()
        // 回到本页时强制重建表格（分数仍走 10 分钟缓存、不重算，所以很快），让数字/排序立即生效
        builtFor = ""
    }

    // ══════════════ 建表 / 刷新 ══════════════

    // ── 2026-11-13（任务2）：板块列表盘缓存（龙头页首屏秒出）──
    private fun sectorListCacheFile(ctx: android.content.Context) =
        java.io.File(ctx.filesDir, "sector_leader_list.json")

    private fun saveSectorListCache(ctx: android.content.Context, sectors: List<EastMoneyHotSectorSource.HotSector>) {
        runCatching {
            val arr = org.json.JSONArray()
            for (s in sectors.take(MAX_SECTORS)) {
                arr.put(org.json.JSONObject().apply {
                    put("code", s.code); put("name", s.name)
                    put("chg", s.changePercent); put("idx", s.sectorIndex)
                    put("flow", s.mainNetInflow); put("tr", s.turnoverRate)
                    put("cap", s.marketCap)
                    put("t1n", s.top1StockName); put("t1c", s.top1StockCode)
                    put("t1chg", s.top1ChangePercent); put("type", s.sectorType)
                    put("c5", s.change5d); put("c10", s.change10d); put("c20", s.change20d)
                })
            }
            sectorListCacheFile(ctx).writeText(arr.toString())
        }
    }

    private fun readSectorListCache(ctx: android.content.Context): List<EastMoneyHotSectorSource.HotSector> = runCatching {
        val f = sectorListCacheFile(ctx)
        if (!f.exists()) return emptyList()
        val arr = org.json.JSONArray(f.readText())
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            EastMoneyHotSectorSource.HotSector(
                code = o.optString("code"), name = o.optString("name"),
                changePercent = o.optDouble("chg", 0.0), sectorIndex = o.optDouble("idx", 0.0),
                turnoverRate = o.optDouble("tr", 0.0), mainNetInflow = o.optDouble("flow", 0.0),
                marketCap = o.optDouble("cap", 0.0),
                top1StockName = o.optString("t1n"), top1StockCode = o.optString("t1c"),
                top1ChangePercent = o.optDouble("t1chg", 0.0),
                sectorType = o.optInt("type", 2),
                change5d = o.optDouble("c5", 0.0), change10d = o.optDouble("c10", 0.0),
                change20d = o.optDouble("c20", 0.0)
            )
        }
    }.getOrDefault(emptyList())

    private fun renderSectors(sectors: List<EastMoneyHotSectorSource.HotSector>, fromCache: Boolean = false) {
        if (!isAdded || view == null) return
        // 2026-11-08：指纹带上排序状态 —— 点表头排序时自动重建（分数有 10 分钟缓存，重建很快）
        val key = sectors.joinToString(",") { it.code } + "|" + sortKey + "|" + sortAsc
        if (key == builtFor) {          // 同一批板块：只更新数字，不重建（避免闪一下）
            for (s in sectors) {
                val h = rows[s.code] ?: continue
                bindNumbers(h, s)
            }
            updateTv.text = "更新于 " + nowHms()
            return
        }
        builtFor = key
        if (!fromCache) saveSectorListCache(requireContext(), sectors)
        rows.clear()
        column.removeAllViews()
        expandedCode = null

        // 汇总行
        val upCnt = sectors.count { it.changePercent > 0 }
        summaryTv.text = "活跃行业 ${sectors.size} 个 ｜ 上涨 $upCnt 个 ｜ " +
            "🐉真龙头排板块第一位（回测：真龙头 T+5 +1.28% vs 跟风 +1.06%）" +
            if (sortKey.isNotBlank()) " ｜ 排序：${sortKeyLabel(sortKey)}${if (sortAsc) "↑" else "↓"}" else ""
        updateTv.text = "更新于 " + nowHms()

        column.addView(tableHead())
        // 2026-11-08：按表头选中的列排序（涨停取已缓存的分板块涨停数，未算出时按 -1 排最后）
        val ordered = when (sortKey) {
            "chg" -> sectors.sortedBy { it.changePercent }
            "flow" -> sectors.sortedBy { it.mainNetInflow }
            "lu" -> sectors.sortedBy { cache[it.code]?.luCnt ?: -1 }
            else -> sectors
        }.let { if (sortKey.isNotBlank() && !sortAsc) it.reversed() else it }
        for (s in ordered) {
            val row = buildRow(s)
            column.addView(row.row)
            column.addView(row.detail)
            rows[s.code] = row
        }
        fillScores(sectors)
    }

    private fun tableHead(): LinearLayout {
        val ctx = requireContext()
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor(C_HEAD))
            setPadding(dp(6), dp(4), dp(6), dp(4))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
                .apply { setMargins(0, 0, 0, dp(4)) }
        }
        // 2026-11-08：标题全部左对齐；「🐉 龙头(真龙头优先)」→「龙头」；删掉「分」列；
        // 涨幅/主力/涨停 可点排序（⇅ → ▲ → ▼ → 取消）
        val labels = listOf("板块", "涨幅", "主力", "涨停", "龙头")
        val keys = arrayOf("", "chg", "flow", "lu", "")
        labels.forEachIndexed { i, t ->
            val sortable = keys[i].isNotEmpty()
            val active = sortable && sortKey == keys[i]
            head.addView(TextView(ctx).apply {
                text = when {
                    !sortable -> t
                    active -> t + if (sortAsc) " ▲" else " ▼"
                    else -> t + " ⇅"
                }
                textSize = 9.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor(if (active) "#C62828" else C_HEAD_TX))
                gravity = Gravity.START or Gravity.CENTER_VERTICAL
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, COL_W[i])
                if (sortable) {
                    isClickable = true
                    setOnClickListener { toggleSort(keys[i]) }
                }
            })
        }
        return head
    }

    /** 表头点击：同列 递增 → 递减 → 取消；换列从递增开始 */
    private fun toggleSort(key: String) {
        if (sortKey == key) {
            if (sortAsc) sortAsc = false else { sortKey = ""; sortAsc = true }
        } else {
            sortKey = key
            sortAsc = true
        }
        renderSectors(EastMoneyHotSectorSource.industrySectors.take(MAX_SECTORS))
    }

    private fun buildRow(s: EastMoneyHotSectorSource.HotSector): RowHolder {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor(C_CARD))
            setPadding(dp(6), dp(5), dp(6), dp(5))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
                .apply { setMargins(0, 0, 0, 1) }
            isClickable = true
            setOnClickListener { toggle(s.code) }
        }
        val w = COL_W

        row.addView(TextView(ctx).apply {
            text = s.name
            textSize = 11.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor(C_TEXT))
            maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[0])
            isClickable = true
            setOnClickListener {
                if (s.code.isNotEmpty()) {
                    val d = SectorDetailFragment.newInstance(s.name, s.code)
                    activity?.supportFragmentManager?.beginTransaction()
                        ?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit()
                }
            }
        })
        val chgTv = numCell(w[1], 11.5f, bold = true)
        val flowTv = numCell(w[2], 10.5f)
        val luTv = numCell(w[3], 10.5f)
        val leaderTv = TextView(ctx).apply {
            text = "…"; textSize = 10.5f; setTextColor(Color.parseColor(C_SUB))
            maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(dp(3), 0, 0, 0)
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[4])
        }
        row.addView(chgTv); row.addView(flowTv); row.addView(luTv)
        row.addView(leaderTv)

        val detail = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#FBFCFE"))
            setPadding(dp(6), dp(2), dp(6), dp(6))
            visibility = View.GONE
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
                .apply { setMargins(0, 0, 0, dp(3)) }
        }
        val h = RowHolder(row, chgTv, flowTv, luTv, leaderTv, detail)
        bindNumbers(h, s)
        return h
    }

    private fun bindNumbers(h: RowHolder, s: EastMoneyHotSectorSource.HotSector) {
        val up = s.changePercent >= 0
        h.chgTv.text = fmtPct(s.changePercent)
        h.chgTv.setTextColor(Color.parseColor(if (up) C_UP else C_DOWN))
        h.flowTv.text = "${if (s.mainNetInflow >= 0) "+" else ""}${"%.1f".format(s.mainNetInflow)}亿"
        h.flowTv.setTextColor(Color.parseColor(if (s.mainNetInflow >= 0) C_UP else C_DOWN))
    }

    private fun toggle(code: String) {
        val h = rows[code] ?: return
        if (expandedCode == code) {
            h.detail.visibility = View.GONE
            expandedCode = null
            return
        }
        expandedCode?.let { rows[it] }?.detail?.visibility = View.GONE
        expandedCode = code
        h.detail.visibility = View.VISIBLE
        if (h.detail.childCount == 0) {
            h.detail.addView(note("⏳ 正在取成分并打分…"))
            viewLifecycleOwner.lifecycleScope.launch { loadDetail(code, h) }
        }
    }

    // ══════════════ 打分（IO 取数 → 主线程填表）══════════════

    /** 把一条打分结果写入某行（龙头名 + 涨停数）。 */
    private fun bindLeader(h: RowHolder, e: Entry) {
        val top = e.rows.firstOrNull()
        h.leaderTv.text = if (top == null) "—" else
            "${if (top.trueDragon) "🐉" else ""}${top.name} ${"%d".format(top.score)}分"
        h.leaderTv.setTextColor(
            Color.parseColor(
                when {
                    top == null -> C_SUB
                    top.trueDragon -> "#C62828"
                    top.score >= 7 -> "#E65100"
                    else -> "#455A64"
                }
            )
        )
        h.luTv.text = e.luCnt.toString()
        h.luTv.setTextColor(Color.parseColor(if (e.luCnt >= 3) C_UP else C_SUB))
    }

    /**
     * 2026-11-13 优化（用户反馈「龙头页要加载很久」）：
     *  - 其他页签（ETF/抄底）读本地缓存 JSON 一次性渲染所以快；龙头每个板块都要**网络取成分再打分**，
     *    原来 `for` 串行等待 → 12 个板块逐个 1~2s 累加，整页要几十秒才填满。
     *  - 改为：① 先用内存里上一次的分数**秒回填**（stale-while-revalidate，重进页面立刻有内容）；
     *          ② 再以信号量限 4 并发地并行打分，**算好一个显示一个**，整体耗时降到约 1/4。
     */
    private fun fillScores(sectors: List<EastMoneyHotSectorSource.HotSector>) {
        // ① 秒回填：内存里已有（可能上一次的）分数先铺上，避免一片「…」
        for (s in sectors) {
            val e = cache[s.code] ?: continue
            rows[s.code]?.let { bindLeader(it, e) }
        }
        // ② 并行刷新（限 4 并发，避免打爆东财），每个算完立即回填
        fillJob?.cancel()
        fillJob = viewLifecycleOwner.lifecycleScope.launch {
            val appCtx = requireContext().applicationContext
            val db = StockDatabase.getInstance(appCtx)
            val sem = Semaphore(4)
            coroutineScope {
                for (s in sectors) launch {
                    sem.withPermit {
                        if (!isAdded) return@withPermit
                        val e = ensureScored(db, s, appCtx) ?: return@withPermit
                        withContext(Dispatchers.Main) {
                            if (!isAdded) return@withContext
                            rows[s.code]?.let { bindLeader(it, e) }
                        }
                    }
                }
            }
        }
    }

    private suspend fun loadDetail(code: String, h: RowHolder) {
        val s = EastMoneyHotSectorSource.industrySectors.firstOrNull { it.code == code }
        val appCtx = requireContext().applicationContext
        val db = StockDatabase.getInstance(appCtx)
        val e = if (s != null) ensureScored(db, s, appCtx) else null
        withContext(Dispatchers.Main) {
            if (!isAdded) return@withContext
            h.detail.removeAllViews()
            if (e == null || e.rows.isEmpty()) {
                h.detail.addView(note("⚠ 取不到板块成分（东财接口超时/限流），稍后再点一次"))
                return@withContext
            }
            // 2026-11-13 用户口径：东财限流回落到本地缓存时，明确标注「非实时」，不误导。
            if (e.fromCache) {
                h.detail.addView(note("⚠ 东财接口限流，显示白天缓存成分（非实时）"))
            }
            renderDetail(h.detail, e)
        }
    }

    /** 取成分 + 算分（带 10 分钟内存缓存 + 本地持久化缓存回落）。必须在协程里调用。 */
    private suspend fun ensureScored(
        db: StockDatabase,
        s: EastMoneyHotSectorSource.HotSector,
        appCtx: android.content.Context,
    ): Entry? {
        val now = System.currentTimeMillis()
        cache[s.code]?.let { if (now - it.time < CACHE_TTL_MS) return it }
        if (s.code.isEmpty()) return null
        val leaders: List<LeaderStock> = withContext(Dispatchers.IO) {
            runCatching {
                EastMoneyHotSectorSource().fetchSectorLeaders(s.code, LEADERS_TOP_N, "f3")
            }.getOrDefault(emptyList())
        }
        // 2026-11-13 用户口径：半夜东财限流/超时 → 回落本地持久化缓存（板块成分不常变，
        // 白天成功抓取过即可离线查看），不再直接报「取不到板块成分」。
        // 注意：缓存读写放在 IO 调度器，避免在主线程做文件 I/O。
        val fromCache = leaders.isEmpty()
        val effectiveLeaders =
            if (fromCache) withContext(Dispatchers.IO) { loadCachedLeaders(appCtx, s.code) } ?: emptyList() else leaders
        if (leaders.isNotEmpty()) withContext(Dispatchers.IO) { saveCachedLeaders(appCtx, s.code, s.name, leaders) }
        if (effectiveLeaders.isEmpty()) return null

        // 本地日线：并行拉取（每只 130 根≈半年，足够 60 日均线 + 20 日涨幅），避免逐只串行读 DB 拖慢展开
        val barsMap = withContext(Dispatchers.IO) {
            coroutineScope {
                val deferreds = effectiveLeaders.map { l ->
                    async {
                        val b = runCatching {
                            db.dailySnapshotDao().getByCode(DragonHeadEngine.fullCode(l.code), 130)
                        }.getOrDefault(emptyList()).sortedBy { it.date }
                        if (b.isNotEmpty()) DragonHeadEngine.bare(l.code) to b else null
                    }
                }
                val m = HashMap<String, List<DailySnapshotEntity>>()
                deferreds.awaitAll().forEach { it?.let { (k, v) -> m[k] = v } }
                m
            }
        }
        // 板块上下文（用 Top20 成分近似）
        val upRatio = effectiveLeaders.count { it.changePercent > 0 }.toDouble() / effectiveLeaders.size
        val luCnt = effectiveLeaders.count { it.isBoard || it.limitDays >= 1 }
        val height = effectiveLeaders.maxOfOrNull { it.limitDays } ?: 0
        val ret3List = effectiveLeaders.mapNotNull { l ->
            val b = barsMap[DragonHeadEngine.bare(l.code)] ?: return@mapNotNull null
            if (b.size < 4) null else (b.last().close / b[b.size - 4].close - 1.0) * 100.0
        }
        val ret3 = if (ret3List.isEmpty()) 0.0 else ret3List.average()
        val c20List = effectiveLeaders.mapNotNull { l ->
            barsMap[DragonHeadEngine.bare(l.code)]?.let { DragonHeadEngine.chg20Of(it) }
        }
        val medianC20 = if (c20List.isEmpty()) 0.0 else c20List.sorted()[c20List.size / 2]
        val idxRet3 = withContext(Dispatchers.IO) {
            val b = runCatching {
                db.dailySnapshotDao().getByCode("sh000001", 6)
            }.getOrDefault(emptyList()).sortedBy { it.date }
            if (b.size < 4) 0.0 else (b.last().close / b[b.size - 4].close - 1.0) * 100.0
        }
        val sctx = DragonHeadEngine.SectorCtx(
            upRatio = upRatio, luCnt = luCnt, height = height,
            ret3 = ret3, idxRet3 = idxRet3, medianC20 = medianC20,
        )
        val scored = withContext(Dispatchers.Default) {
            DragonHeadEngine.scoreSector(effectiveLeaders, barsMap, sctx)
        }
        val e = Entry(now, scored, luCnt, height, upRatio, fromCache)
        cache[s.code] = e
        return e
    }

    // ════════════════ 板块成分本地持久化缓存（东财限流/超时回落用）═══════════════
    // 板块成分不常变，白天成功抓取一次即可离线查看；文件落在 filesDir，跨进程/跨 midnight 保留。
    private fun leadersCacheFile(ctx: android.content.Context): java.io.File =
        java.io.File(ctx.filesDir, "sector_leaders_cache.json")

    // 缓存文件读写并发保护：fillScores 批量 + loadDetail 单列可能同时写同一文件
    private val cacheLock = Any()

    private fun saveCachedLeaders(
        ctx: android.content.Context, code: String, name: String, leaders: List<LeaderStock>,
    ) {
        runCatching {
            synchronized(cacheLock) {
                val f = leadersCacheFile(ctx)
                val root = if (f.exists()) runCatching { JSONObject(f.readText()) }.getOrDefault(JSONObject())
                else JSONObject()
                val arr = JSONArray()
                for (l in leaders) {
                    arr.put(JSONObject().apply {
                        put("code", l.code); put("name", l.name); put("price", l.price)
                        put("chg", l.changePercent); put("turn", l.turnoverRate)
                        put("flow", l.mainNetInflow); put("cap", l.marketCap)
                        put("board", l.isBoard); put("lim", l.limitDays)
                    })
                }
                root.put(code, JSONObject().apply {
                    put("time", System.currentTimeMillis()); put("name", name); put("leaders", arr)
                })
                f.writeText(root.toString())
            }
        }
    }

    private fun loadCachedLeaders(ctx: android.content.Context, code: String): List<LeaderStock>? {
        return runCatching {
            synchronized(cacheLock) {
                val f = leadersCacheFile(ctx)
                if (!f.exists()) return@synchronized emptyList()
                val root = JSONObject(f.readText())
                val o = root.optJSONObject(code) ?: return@synchronized emptyList()
                val arr = o.optJSONArray("leaders") ?: return@synchronized emptyList()
                if (arr.length() == 0) return@synchronized emptyList()
                val out = ArrayList<LeaderStock>()
                for (i in 0 until arr.length()) {
                    val j = arr.optJSONObject(i) ?: continue
                    out.add(LeaderStock(
                        code = j.optString("code"), name = j.optString("name"),
                        price = j.optDouble("price"), changePercent = j.optDouble("chg"),
                        turnoverRate = j.optDouble("turn"), mainNetInflow = j.optDouble("flow"),
                        marketCap = j.optDouble("cap"), isBoard = j.optBoolean("board"),
                        limitDays = j.optInt("lim"),
                    ))
                }
                out
            }
        }.getOrNull()?.ifEmpty { null }
    }

    private fun renderDetail(box: LinearLayout, e: Entry) {
        val ctx = requireContext()
        val phase = DragonHeadEngine.phaseOf(e.luCnt, e.height)
        box.addView(note(
            "成分涨停 ${e.luCnt} 只 ｜ 最高 ${e.height} 板 ｜ 上涨占比 " +
                "${"%.0f".format(e.upRatio * 100)}% ｜ 情绪代理：$phase"
        ))
        // 表头
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#EEF3FA")); setPadding(dp(4), dp(3), dp(4), dp(3))
        }
        val labels = listOf("龙头", "分", "技/情/板", "板", "粘合", "执行")
        val w = floatArrayOf(2.1f, 0.6f, 1.1f, 0.5f, 0.9f, 1.9f)
        labels.forEachIndexed { i, t ->
            head.addView(TextView(ctx).apply {
                text = t; textSize = 9f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor(C_HEAD_TX)); gravity = Gravity.CENTER
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[i])
            })
        }
        box.addView(head)

        for ((idx, r) in e.rows.take(SHOW_ROWS).withIndex()) {
            val line = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(4), dp(4), dp(4), dp(4))
                if (idx % 2 == 1) setBackgroundColor(Color.parseColor("#F6F8FC"))
                isClickable = true
                setOnClickListener {
                    StockDetailNavigator.navigateFromFragment(
                        this@SectorLeaderMapFragment, r.code, r.name, r.price, r.chg
                    )
                }
            }
            line.addView(TextView(ctx).apply {
                text = "${if (r.trueDragon) "🐉" else ""}${r.name}"
                textSize = 11f
                setTypeface(null, if (r.trueDragon) Typeface.BOLD else Typeface.NORMAL)
                setTextColor(Color.parseColor(if (r.trueDragon) "#C62828" else C_TEXT))
                maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[0])
            })
            line.addView(TextView(ctx).apply {
                text = r.score.toString(); textSize = 11f; gravity = Gravity.CENTER
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor(if (r.score >= 7) C_UP else C_SUB))
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[1])
            })
            line.addView(TextView(ctx).apply {
                text = "${r.tech}/${r.emo}/${r.sec}"; textSize = 9.5f; gravity = Gravity.CENTER
                setTextColor(Color.parseColor(C_SUB))
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[2])
            })
            line.addView(TextView(ctx).apply {
                text = if (r.limitDays > 0) "${r.limitDays}" else "-"
                textSize = 9.5f; gravity = Gravity.CENTER
                setTextColor(Color.parseColor(if (r.limitDays >= 2) C_UP else C_SUB))
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[3])
            })
            line.addView(TextView(ctx).apply {
                text = r.glue?.let { "%.1f%%".format(it) } ?: "—"
                textSize = 9.5f; gravity = Gravity.CENTER
                setTextColor(Color.parseColor(
                    if (r.glue != null && r.glue <= 4.0) "#00897B" else C_SUB
                ))
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[4])
            })
            line.addView(TextView(ctx).apply {
                text = DragonHeadEngine.planOf(r, phase)
                textSize = 9f; setTextColor(Color.parseColor(
                    when {
                        text.contains("放弃") -> C_DOWN
                        text.contains("低吸") -> "#00897B"
                        else -> C_SUB
                    }
                ))
                maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
                layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, w[5])
            })
            box.addView(line)
        }
        box.addView(note("点任一行看个股详情 ｜ 口径同 PC smalltools/_dragon_head.py"))
    }

    // ══════════════ 小工具 ══════════════

    private fun numCell(weight: Float, size: Float, bold: Boolean = false): TextView =
        TextView(requireContext()).apply {
            text = "—"; textSize = size; gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setTextColor(Color.parseColor(C_SUB))
            if (bold) setTypeface(null, Typeface.BOLD)
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, weight)
        }

    private fun note(t: String): TextView = TextView(requireContext()).apply {
        text = t; textSize = 10f; setTextColor(Color.parseColor(C_SUB))
        setPadding(dp(2), dp(3), dp(2), dp(3))
    }

    private fun sortKeyLabel(k: String): String = when (k) {
        "chg" -> "涨幅"
        "flow" -> "主力"
        "lu" -> "涨停"
        else -> ""
    }

    private fun fmtPct(v: Double): String = "${if (v >= 0) "+" else ""}${"%.2f".format(v)}%"

    private fun nowHms(): String =
        java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date())

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()
}
