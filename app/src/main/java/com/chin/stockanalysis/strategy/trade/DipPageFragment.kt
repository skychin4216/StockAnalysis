package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.StockPoolAggregator
import com.chin.stockanalysis.strategy.topology.nodes.IndexBeta
import com.chin.stockanalysis.strategy.trade.ui.PageResultCache
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext

/**
 * ## 🎯 抄底（独立页，2026-11-05 从 QuantWorkbenchFragment 抽出）
 *
 * 用户口径：**一页一个 Fragment，上半部分控制条本页手写（不调公共 topBar），
 * 下半部分只绘制本页自己的表格**。以前这里是把整个 QuantWorkbenchFragment 塞进雷达页
 * 再切 tradeMode=8，于是把工作台的圆形导航行（选股/持仓/回测/统计/通知）、公共周期行、
 * 外部参数条一起带了进来，控制条被顶到屏幕中部 —— 现在彻底不复用工作台外壳。
 *
 * ⚠ 2026-11-05 踩坑：**"照抄 ETF 页"指的是照抄它「手写控制条」这件事**，不是照抄外观。
 * ETF 页不坏是因为它压根没用 [QuantUiKit.topBar]；只抄外观仍调 topBar，会把
 * `root` 自带的 layoutParams 带进 ScrollView(fillViewport)，被量成整页高，
 * 下面的 tab 行 / 表格全变 0 高。详见 .codebuddy/skills/apk-ui-style/SKILL.md。
 *
 * 数据源与算法：**全部本机自算**（2026-11-08 去掉 PC 收盘缓存/COS 依赖），
 * 扫描池 = 本机 daily_snapshot 全样本 ∪ ETF 持有 ∪ 股票池 ∪ 自选 ∪ AI精选。
 */
class DipPageFragment : Fragment() {

    /** 页内状态行，供 [refresh] 复用（避免重建整页） */
    private var dipStatusTv: TextView? = null

    // 2026-11-08：控制条统一走 QuantUiKit.radarBar（六页共用，禁止各页手写）
    private lateinit var rootScroll: ScrollView
    private lateinit var dipInner: LinearLayout
    private lateinit var dipTabBar: com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.RadarBar

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View = buildDipView()

    /** 顶部「刷新」/外部刷新入口：只重跑扫描，不重建视图。 */
    fun refresh() {
        dipStatusTv?.let { runDipFromCache(it) }
    }

    override fun onDestroyView() {
        dipStatusTv = null
        super.onDestroyView()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()

    /**
     * 抄底独立页 —— 2026-11-05 **完全照抄 ETF 页（EtfHoldingsFragment）的写法**。
     *
     * 用户口径：不要抽公共类、不要复用封装。这里把 ETF 的 onCreateView 逐行搬过来：
     *   ScrollView(MATCH_PARENT) → column → ① 手写控制条(仅主板|日期|spacer|刷新)
     *   → ② tab 行(持仓成分|可埋伏|spacer|🔍搜索) → ③ 搜索行(默认隐藏) → ④ 内容区
     * 唯一区别：内容区里画的是**抄底自己的表格**（每类别一张表，见 [addDipTable] / [addLaunchTable]）。
     */
    private fun buildDipView(): View {
        val ctx = requireContext()
        dipScanFinished = false

        // 根 = ScrollView 本身，显式 MATCH_PARENT，不依赖任何 weight
        rootScroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        }
        val column = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(6), dp(10), dp(6))
        }
        rootScroll.addView(column, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))

        // ── ① 统一控制条（2026-11-08 用户定稿，公共函数 QuantUiKit.radarBar）──
        //   行1：持仓成分  仅主板●  pos120●  🔍  埋伏   ……   刷新
        //   不再显示日期（用户口径：彻底删掉，第一行不放日期以免挤动其它控件）
        dipTabBar = QuantUiKit.radarBar(
            ctx,
            onlyMain = dipOnlyMain,
            onOnlyMain = { c -> dipOnlyMain = c; renderDipRight() },
            holdSelected = dipHoldOnly,
            onHold = { setDipTab(true) },
            onAmbush = { setDipTab(false) },
            onSearchText = { q -> dipQuery = q; renderDipRight() },
            searchHint = "代码/名称/拼音/板块 · 输入即筛选",
            onPos120 = { renderDipRight() }
        )
        // ⚠ 显式 MATCH×WRAP：复用自带 lp 在 ScrollView 里会被量成整页高（见 apk-ui-style §7）
        column.addView(dipTabBar.root, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))

        // ── ④ 内容区（WRAP_CONTENT，随内容增长，由外层 ScrollView 滚动）──
        val inner = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        column.addView(inner, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        dipInner = inner

        // 状态行
        val statusTv = TextView(ctx).apply {
            textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            setPadding(dp(2), dp(4), 0, dp(6))
        }
        inner.addView(statusTv)
        dipStatusTv = statusTv

        // 2026-10-29 用户需求：banner 不再硬编码，改读「AI 分析 → 🧠 市场记忆设置」的关注板块
        val focusBanner = TextView(ctx).apply {
            text = "★ 近期重点关注：读取中…"
            textSize = 11f; setTextColor(Color.parseColor("#FFFFFF"))
            setPadding(dp(8), dp(6), dp(8), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(8).toFloat()
                setColor(Color.parseColor("#5E35B1"))
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, dp(4), 0, dp(4)) }
        }
        inner.addView(focusBanner)

        // 单列：直接按 5 大类别列出命中标的（外层已经是 ScrollView，这里不再嵌套滚动）
        dipRightBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(6), dp(4), dp(6), dp(4))
        }
        inner.addView(dipRightBox, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))

        lifecycleScope.launch(Dispatchers.IO) {
            // 2026-10-29：banner 内容 = AI 分析页「市场记忆」里的启用板块（原来硬编码在代码里）
            val focus = runCatching {
                com.chin.stockanalysis.strategy.sector.UserMarketMemory(ctx.applicationContext)
                    .getActiveSectors()
            }.getOrDefault(emptyList())
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                // 2026-11-01 用户口径：抄底页去掉「成功率」展示（后续统一放统计页）
                if (focus.isEmpty()) {
                    focusBanner.text = "★ 近期重点关注：未设置（AI 分析 → 🧠 市场记忆设置 里添加板块）"
                    (focusBanner.background as? GradientDrawable)?.setColor(Color.parseColor("#78909C"))
                } else {
                    focusBanner.text = "★ 近期重点关注：" + focus.joinToString(" · ")
                }
            }
        }

        // 2026-11-05：公共骨架对齐因子页后，数据已接回（先铺占位 → 扫描完成替换）。
        // 2026-12-13 用户口径：有上次结果先显示（不重扫）；没结果才自动跑一次；下拉必重算。
        val restored = restoreCachedDip()
        statusTv.text = if (restored) "上次扫描结果（用力下拉重算）" else "正在自动扫描抄底候选…"
        renderDipRight()
        if (!restored && QuantUiKit.shouldAutoRefresh("dip", false)) {
            rootScroll.post { if (isAdded && view != null) runDipFromCache(statusTv) }
        }
        return QuantUiKit.attachLazyRefresh(requireContext(), rootScroll, onRefresh = {
            dipStatusTv?.let { s -> runDipFromCache(s) }
        })
    }

    /** 2026-12-13：进页先还原进程内上次结果（切页重建 Fragment 时实例字段会丢）。 */
    private fun restoreCachedDip(): Boolean {
        val rows = PageResultCache.get<Map<String, DipRow>>("dip_rows") ?: return false
        if (rows.isEmpty()) return false
        dipAllRows = rows
        dipLaunchPicks = PageResultCache.get<List<LaunchSignal.Pick>>("dip_launch") ?: emptyList()
        dipScanFinished = true
        return true
    }

    // 2026-10-20 抄底策略目录（顶部可点击表）：连跌榜 / ETF低吸 / 热门埋伏 / 周期埋伏 / 主力启动
    private val DIP_STRATEGIES = listOf(
        Triple("连跌榜", "连跌≥5 / 超跌(连跌≥4+段跌≥10%+RSI6≤30或WR≥75) / 短线连跌(连跌≥4+段跌≥8%) + 大盘情绪确认", "idea_liandie"),
        Triple("ETF低吸", "ETF持仓池回踩支撑位低吸 (etf_dip usecase)", "idea_etfdip"),
        Triple("热门埋伏", "近一年成交额Top热门池 动量/资金潜伏 (sector_ambush 动量榜)", "idea_hot"),
        Triple("周期埋伏", "周期板块资金流入潜伏 (sector_ambush 资金流入榜)", "idea_cycle"),
        Triple("主力启动", "低位+横盘蓄势+放量突破+缩量回踩+资金在场+MACD + 基本面兜底 + 板块共振 + 纪律profile", "idea_launch"),
    )

    private val DIP_IDEAS = mapOf(
        "idea_liandie" to ("连跌榜" to
            "捕捉连续急跌后的超跌反弹/抄底机会（暴跌期放宽门槛，确保能出标的）。\n\n" +
            "【筛选】连跌≥5天；或超跌组合：连跌≥4 + 区间跌幅≥10% + (RSI6≤30 或 WR10≥75)；或短线连跌：连跌≥4 + 段跌≥8%（做个短线也行）。\n" +
            "【买点】超跌时尽量在当天最低价格区域附近挂单（贴近日内低点），而非追收盘；成功口径：信号后 5 个交易日内最高价 > 买点 +0.2% 即算成功（投1万收益>20，按+2%则>200）。\n" +
            "【确认】叠加「大盘情绪确认」(MarketSupport.dipConfirm)：宽基(上证/深证/创业板/科创50) 用 MA20/MA60 方向多数投票定档(上行/下行/震荡) + 上证支撑位 bias 合成情绪分∈[-1,1]。大盘定档下行/情绪分过低时，仅允许深超跌(段跌≥18%)小仓试探。\n" +
            "【纪律】抄底要慢——需『三天不新低』(近3日low>前3日最低) + MA5/10/30 粘合向上 才加仓；首阳弱反弹(≤1.5%)多为死猫跳，应做T卖出而非持有。\n" +
            "【统计】买在当日最低价→持到收盘 ≥+0.5% 的概率（2015起 164.7万样本）：1日 68.2% / 3日 61.4% / 5日 59.2%；" +
            "冰点日(指数当日≤-1.5%) 5日仅 57.2%、破低率 81.7%、中位最大浮亏 -3.2%；" +
            "而『弱势期』(指数5日≤-4%) 5日 65.4%、中位利差 +4.9% 最优；2026-10 月 5日只有 36.2%。\n" +
            "【结论】跌透之后再吸（指数连跌 5 日≤-4%），不要冰点当天抢；没走出右侧前 T+1~T+3 就出，别拿 5 日。\n" +
            "【左右侧】本策略=左侧(支撑/超跌反弹)；要右侧确认(均线多头+放量突破/底背离三步)看『主力启动』。\n" +
            "【出处】本机算法 _dip_scan / _dip_confirm / _left_low_bt。"),
        "idea_etfdip" to ("ETF低吸" to
            "在 ETF 持仓池内，挑出回踩关键支撑位(均线/前低)且缩量的 ETF 做低吸。\n\n" +
            "【数据】EtfHoldingsStore 持仓基金 + 对应 ETF 行情；支撑位由 MarketSupport.applyBias 结合大盘 bias/振幅给出区间(center±amp)。\n" +
            "【信号】价格落入支撑下沿附近 + 量缩 + 大盘情绪非『下行』→ 低吸信号。\n" +
            "【纪律】ETF 不宜追涨，回踩不破支撑才吸；分批，破位止损。\n" +
            "【出处】APK EtfDipFragment / etf_dip usecase。"),
        "idea_hot" to ("热门埋伏" to
            "在「近一年成交额 Top 热门池」里，借板块动量榜提前潜伏即将启动的强势题材（区别于追已启动的）。\n\n" +
            "【池】ETF持仓 ∪ 近一年成交额Top(见 _hot_sector_pool)，数百只高流动性标的。\n" +
            "【引擎】sector_ambush 动量榜（universe=hot_sector）：先取『板块动量榜 topSectors』(近N日板块涨幅排序)，再在榜内个股筛「2~3连阳 + 多头排列 + 主力埋伏」且尚未加速的票。\n" +
            "【口径】板块动量领先 + 个股技术面刚转强(非已暴涨) → 提前埋伏；再叠加真实板块共振过滤孤军奋战的票。\n" +
            "【出处】etf_dip 内 sector_ambush_signal(universe=hot_sector)。"),
        "idea_cycle" to ("周期埋伏" to
            "专盯周期板块(有色/化工/航运等)的资金流入榜，在『资金悄悄流入但价格未反应』时埋伏。\n\n" +
            "【引擎】sector_ambush 资金流入榜（universe=cyclical）：取『板块主力净流入榜 inflowSectors』，在榜内找低位 + 有真实资金承接的票。\n" +
            "【硬闸】① 低位：距60高回撤 ≥18%；② 还没拉：近5/10/20日涨幅封顶(非已启动)；③ 真实资金流入方向：CMF/量价偏多/OBV/吸筹相位 四项中 ≥3 项共振。\n" +
            "【哲学】周期股买在 PE 高(利润低/亏损)、卖在 PE 低(利润爆表)；故不排斥利润低/亏损，反而可能是周期底部。需配合商品期货/景气拐点验证。\n" +
            "【出处】etf_dip 内 sector_ambush_signal(universe=cyclical)。"),
        "idea_launch" to ("主力启动" to
            "捕捉「主力建仓完毕、即将启动」的票（区别于抄底，可在低位/中位）。五维打分框架(_launch_signal)：\n\n" +
            "① 位置：低位>中位>高位(高位爆量视为派发风险)。\n" +
            "② 形态：横盘蓄势(均线粘合) + 放量突破 + 缩量回踩不破 + 均线多头 + MACD金叉红柱。\n" +
            "③ 资金：主力在场/吸筹 + OBV向上 + 主力阶段BUILD/WASH/PULL(剔除DUMP派发)。\n" +
            "④ 题材(代理)：个股20日相对强度 vs 上证。\n" +
            "⑤ 基本面兜底(实时)：腾讯PE静/PB/市值 + 东财营收%/净利%/ROE；亏损/微利=题材脉冲陷阱(扣分)，盈利正增+ROE≥15=真启动配比(加分)。\n" +
            "⑥ 真实板块共振(实时)：行业→个股映射 + 板块主力净流入/20日动量，板块资金进场+梯队完整才协同加分。\n" +
            "【四维共振闸】技术面/资金面各自累计分需同时过闸，避免单维误触发。\n" +
            "【纪律profile】真启动(板块↑+共振+质量)→回踩不破介入·止损-5%·做T降成本；题材陷阱→仅超短紧止损-3%；蓄势→观察不追高。\n" +
            "【注】历史回测显示纯技术/资金方向近随机(5d/20d跑输基线)，基本面+板块共振是抬赔率(而非胜率)的关键，须配紧止损/做T。"),
    )

    /** 左列策略目录：可点击行；点「本日精选」=显示全部，点某策略=弹详情并筛选右列。 */

    private fun showDipIdea(ctx: Context, key: String) {
        val pair = DIP_IDEAS[key] ?: return
        AlertDialog.Builder(ctx)
            .setTitle(pair.first)
            .setMessage(pair.second)
            .setPositiveButton("知道了", null)
            .show()
    }

    private data class DipRow(
        val name: String, val code: String, val sources: List<String>,
        val etfFunds: List<String>, val sectors: List<String>,
        val streak: Int, val drop: Double, val rsi: Double, val wr: Double,
        val amtYi: Double, val close: Double, val vr: Double, val recentLow: Double,
        val low: String, val high: String, val amp: Double,
        val confirm: String,
        val high52Adj: Double? = null,
        val low52Adj: Double? = null,
        val categories: List<String> = emptyList()
    )

    // 抄底两列布局状态（2026-10-20）
    private var dipAllRows: Map<String, DipRow> = emptyMap()


    // 2026-11-01：抄底页顶栏与 ETF 页统一 —— 仅主板 / 持仓成分 / 可埋伏 / 搜索（都只过滤展示）
    private var dipOnlyMain: Boolean
        get() = QuantWorkbenchState.mainBoardOnly
        set(v) { QuantWorkbenchState.mainBoardOnly = v }
    private var dipHoldOnly = false
    private var dipQuery = ""
    private var dipHoldCodes: Set<String> = emptySet()
    /** 2026-11-05：tab/搜索行由本页**手写**（照抄 ETF 页，不调 QuantUiKit.topBar）。 */

    /** 主板口径（与因子/指标页一致）：排除创业板 sz300/sz301、科创板 sh688、北交所 bj。 */
    private fun isDipMainBoard(code: String): Boolean =
        !(code.startsWith("sz300") || code.startsWith("sz301") ||
            code.startsWith("sh688") || code.startsWith("bj"))
    private var dipLaunchPicks: List<LaunchSignal.Pick> = emptyList()
    private lateinit var dipRightBox: LinearLayout
    /** 2026-11-05：抄底扫描是否已跑完 —— 决定表格区首屏显示「正在扫描」还是「今日无命中」 */
    private var dipScanFinished = false

    /** 合并四路抄底来源，结果存入 dipAllRows/dipLaunchPicks，由 renderDipRight 渲染到右列。
     * 参数保留向后兼容（均为空）；实际始终只扫本机全样本，不读任何 PC 缓存。 */
    private fun runDipConsolidated(
        statusTv: TextView,
        cacheCats: Map<String, List<String>>? = null,
        cacheNames: Map<String, String>? = null,
        forceCodes: Set<String>? = null
    ) {
        val ctx = requireContext()
        statusTv.text = "扫描中…"
        lifecycleScope.launch(Dispatchers.IO) {
            val rows = LinkedHashMap<String, DipRow>()
            var launchPicks = emptyList<LaunchSignal.Pick>()
            var poolSize = 0          // 状态行展示用（pool 在 try 内声明）
            // 2026-12-26 改版：抄底前置闸 = 三类买点任一成立（恐慌 / 左侧共振 / 右侧确认）
            val bpState = runCatching {
                com.chin.stockanalysis.strategy.techsignal.BuyPointGate.evaluate(ctx)
            }.getOrNull()
            val dipGateOk = bpState?.anyOk == true
            val bpLabel = bpState?.label ?: "无数据"
            try {
                val db = StockDatabase.getInstance(ctx)
                val idx = IndexBeta.series(ctx)   // 上证指数序列（叠加上证算高低点）
                // ── ① 热门池：ETF持仓 ∪ 近一年成交额Top ──
                val etfFundsOf = HashMap<String, List<String>>()
                val etfSectorOf = HashMap<String, List<String>>()
                try {
                    val ej = com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore.loadBuiltIn(ctx)
                    val fname = HashMap<String, String>()
                    for (i in 0 until (ej?.optJSONArray("funds")?.length() ?: 0)) {
                        val f = ej!!.optJSONArray("funds").optJSONObject(i) ?: continue
                        fname[f.optString("code")] = f.optString("name")
                    }
                    val st = ej?.optJSONObject("stocks")
                    st?.keys()?.forEach { k ->
                        val o = st.optJSONObject(k) ?: return@forEach
                        val bare = k.takeLast(6)
                        val fl = mutableListOf<String>()
                        val arr = o.optJSONArray("funds")
                        for (i in 0 until (arr?.length() ?: 0)) fl.add(arr!!.optString(i))
                        etfFundsOf[bare] = fl
                        etfSectorOf[bare] = fl.map { fname[it] ?: it }
                    }
                } catch (_: Exception) { }

                // 抄底扫描池：
                //  - 默认（无缓存）：扫「ETF持有top10 ∪ 统一股票池 ∪ 自选 ∪ AI精选」并去重（2026-10-24 整改，避免扫全样本卡顿）。
                //  - 缓存模式（forceCodes!=null）：直接只扫 PC 收盘缓存给出的候选集，不再现扫 714。
                val pool = if (forceCodes != null) forceCodes.toHashSet()
                else HashSet<String>(etfFundsOf.keys)   // ETF持有 top10 并集
                val all = db.stockBasicDao().getAll()          // 仅用于名称映射与代码补全，不入扫描池
                if (forceCodes == null) {
                    try {
                        val agg = runBlocking { StockPoolAggregator.collect(ctx) }
                        agg.codes.forEach { c -> if (c.isNotBlank()) pool.add(if (c.length >= 6) c.takeLast(6) else c) }
                    } catch (_: Exception) { }
                    try {
                        db.userWatchlistDao().getAll().forEach { if (it.stockCode.isNotBlank()) pool.add(it.stockCode.takeLast(6)) }
                    } catch (_: Exception) { }
                    try {
                        db.aiSelectedStockDao().getAll().forEach { if (it.stockCode.isNotBlank()) pool.add(it.stockCode.takeLast(6)) }
                    } catch (_: Exception) { }
                    // 2026-11-08：补「本机全样本」——不再依赖 PC 收盘缓存给候选，
                    // 凡是本机 daily_snapshot 有日线的票都进扫描池（PC 只负责把日线种子下来）。
                    try {
                        db.dailySnapshotDao().getAllCodes().forEach { c ->
                            if (c.isNotBlank()) pool.add(if (c.length >= 6) c.takeLast(6) else c)
                        }
                    } catch (_: Exception) { }
                }
                val nameOf = all.associate { it.code.takeLast(6) to it.name } + (cacheNames ?: emptyMap())
                // 裸码 → 全码 一次建表（原来在 700 只的循环里 firstOrNull 扫 5000 条 basic，O(n²)）
                val fullCodeOf = all.associate { it.code.takeLast(6) to it.code }
                poolSize = pool.size

                // ── ② 扫描：连跌/超跌 ──
                for (bare in pool) {
                    val code = fullCodeOf[bare] ?: guessFullCode(bare) ?: continue
                    val snaps = try {
                        db.dailySnapshotDao().getByCode(code, 250)
                    } catch (_: Exception) { emptyList() }
                    if (snaps.size < 25) continue
                    var streak = 0
                    for (j in snaps.indices.reversed()) {
                        val cp = snaps[j].changePct
                        when {
                            cp < 0 -> streak++
                            Math.abs(cp) < 0.01 -> continue
                            else -> break
                        }
                        if (streak >= 15) break
                    }
                    val ck = snaps.last().close
                    val ck0 = snaps[snaps.size - 1 - streak].close
                    val drop = if (ck > 0 && ck0 > 0) (ck0 / ck - 1.0) * 100 else 0.0
                    val w20 = snaps.takeLast(21)
                    var up = 0.0; var dn = 0.0
                    for (i in (w20.size - 6).coerceAtLeast(1) until w20.size) {
                        val d = w20[i].close - w20[i - 1].close
                        if (d > 0) up += d else dn -= d
                    }
                    val rsi = if (up + dn > 0) up / (up + dn) * 100 else 50.0
                    val hh = w20.takeLast(10).maxOfOrNull { it.high } ?: 0.0
                    val ll = w20.takeLast(10).minOfOrNull { it.low } ?: 0.0
                    val wr = if (hh > ll) (hh - ck) / (hh - ll) * 100 else 0.0
                    val amtYi = w20.sumOf { it.volume * it.close } / w20.size / 1e8
                    // 2026-10-24：暴跌期放宽门槛，确保能出标的（连跌≥5 / 超跌 / 短线连跌）
                    val isStreakBoard = streak >= 5
                    val isOverSold = streak >= 4 && drop >= 10 && (rsi <= 30 || wr >= 75)
                    val isShortTerm = streak >= 4 && drop >= 8
                    // 缓存模式：候选已由 PC 收盘扫描确认，不再二次过滤；默认模式按连跌/超跌门槛过滤
                    if (cacheCats == null && !isStreakBoard && !isOverSold && !isShortTerm) continue

                    val srcs = mutableListOf<String>()
                    if (isStreakBoard) srcs.add("连跌榜")
                    if (isOverSold) srcs.add("超跌")
                    if (isShortTerm) srcs.add("短线连跌")
                    // 2026-10-29：低吸/高抛逐字对齐 PC 最佳口径 _t_range.predict_range
                    // （PC 抄底扫描 _dip_scan / 做T操作表 / 解套分析同一事实源），
                    // 不再自算「典型价加权中枢(0.7/0.3) ± 振幅半幅」，避免区间口径分裂。
                    //   base = 最新收盘；amp = 近20日振幅中位数（偶数取两中位均值）；
                    //   up_share = mean((high-open)/(high-low))，clamp 0.15~0.85。
                    val amps = ArrayList<Double>()
                    var upSum = 0.0
                    var upN = 0
                    for (i in snaps.size - 20 until snaps.size) {
                        val prev = snaps[i - 1].close
                        val h = snaps[i].high; val l = snaps[i].low; val o = snaps[i].open
                        if (prev <= 0 || h <= 0 || l <= 0 || h <= l) continue
                        amps.add((h - l) / prev * 100)
                        upSum += (h - o) / (h - l); upN++
                    }
                    amps.sort()
                    val amp = when {
                        amps.isEmpty() -> 0.0
                        amps.size % 2 == 0 -> (amps[amps.size / 2 - 1] + amps[amps.size / 2]) / 2.0
                        else -> amps[amps.size / 2]
                    }
                    val upShare = if (upN > 0) (upSum / upN).coerceIn(0.15, 0.85) else 0.5
                    val center = ck
                    val lo = center * (1 - amp * (1 - upShare) / 100)
                    val hi = center * (1 + amp * upShare / 100)
                    // 抄底确认：大盘情绪分定档（与 PC _dip_confirm 同口径）
                    val dc = MarketSupport.dipConfirm(ctx)
                    // 2026-11-14 与回测同口径（docs §62）：右侧 = 收盘 > MA5 且 今日跌幅 < 1%。
                    // 只做**软标记**（不剔除左侧：回测左侧 5日 +1.58%/胜52.7% 优于右侧 +1.16%/50.8%）。
                    val ma5Now = if (snaps.size >= 5) snaps.takeLast(5).map { it.close }.average() else 0.0
                    val prevClose = if (snaps.size >= 2) snaps[snaps.size - 2].close else 0.0
                    val lastChgPct = if (prevClose > 0) (ck / prevClose - 1.0) * 100.0 else 0.0
                    val rightSideNow = ma5Now > 0 && ck > ma5Now && lastChgPct > -1.0
                    val confirm = (if (rightSideNow) "右·" else "左·") +
                        (if (dc.label == "谨慎" && drop >= 18.0) "谨慎(深超跌可小仓)" else dc.label)
                    val confirmShow = if (dipGateOk) confirm else "待三类买点"
                    // 长线页「连跌榜」曾展示的 收盘/量比/近期低，这里一并算出，保证抄底页可完整查看
                    val end = snaps.size - 1
                    val s1 = (end - streak + 1).coerceAtLeast(0)
                    val streakVol = snaps.subList(s1, end + 1).map { it.volume }.average()
                    val pvEnd = s1 - 1
                    val s2 = (pvEnd - streak + 1).coerceAtLeast(0)
                    val prevVol = if (pvEnd >= s2) snaps.subList(s2, pvEnd + 1).map { it.volume }.average() else streakVol
                    val vr = if (prevVol > 0) streakVol / prevVol else 0.0
                    val recentLow = snaps.subList(s1, end + 1).minOfOrNull { it.low } ?: ck
                    val adj = runCatching {
                        IndexBeta.compute(snaps.map { IndexBeta.Bar(it.date, it.high, it.low, it.close) }, idx)
                    }.getOrNull()
                    rows[bare] = DipRow(
                        nameOf[bare] ?: bare, bare, srcs,
                        etfFundsOf[bare] ?: emptyList(), etfSectorOf[bare] ?: emptyList(),
                        streak, drop, rsi, wr, amtYi, ck, vr, recentLow,
                        "%.2f~%.2f".format(lo, center), "%.2f~%.2f".format(center, hi), amp,
                        confirmShow,
                        high52Adj = adj?.high52Adj, low52Adj = adj?.low52Adj,
                        categories = cacheCats?.get(bare) ?: emptyList()
                    )
                }

                // ④ ETF低吸 / 热门埋伏 / 周期埋伏：埋伏三节点已并入 etf_dip，统一跑一次并按节点分别打标
                markAmbushFromEtfDip(ctx, rows)
                // 主力启动（Kotlin 移植）：对全池做技术+资金打分，挑 ≥40 的候选
                launchPicks = try {
                    LaunchSignal.scan(ctx, all, pool, nameOf)
                } catch (_: Exception) {
                    emptyList()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { statusTv.text = "扫描失败: ${e.message?.take(60)}" }
            }

            val list = rows.values.sortedWith(
                compareByDescending<DipRow> { it.sources.size }.thenByDescending { it.drop })
            // 2026-12-26 改版：抄底信号 → 通知（三类买点闸通过 + 同日同名单去重）
            if (dipGateOk && list.isNotEmpty()) {
                runCatching {
                    val prefs = ctx.getSharedPreferences("dip_notify", Context.MODE_PRIVATE)
                    val today = java.time.LocalDate.now().toString()
                    val key = today + "|" + list.take(12).joinToString(",") { it.code }
                    if (prefs.getString("last_key", "") != key) {
                        val title = "🔻 抄底信号 $today（${list.size}只｜$bpLabel）"
                        val body = "买点: $bpLabel (${bpState?.date ?: ""})\n${bpState?.note ?: ""}\n" + list.take(10).mapIndexed { i, r ->
                            "${i + 1}. ${r.code} ${r.name} 连跌${r.streak} 段跌${
                                "%.1f".format(r.drop)
                            }% RSI${"%.1f".format(r.rsi)} 低吸${r.low} 高抛${r.high}"
                        }.joinToString("\n")
                        com.chin.stockanalysis.notification.TradeNotifier.send(
                            ctx, title, body, tag = "dip_$today",
                            kind = com.chin.stockanalysis.notification.TradeNotifier.KIND_SIGNAL)
                        prefs.edit().putString("last_key", key).apply()
                    }
                }
            }
            withContext(Dispatchers.Main) {
                val dc = MarketSupport.dipConfirm(ctx)
                // 2026-11-08：状态行只报本机扫描口径（雷达全部本机自算，不再读 PC 收盘缓存）
                val gHint = com.chin.stockanalysis.strategy.gate.BoardPosGate.statusHint(requireContext())
                statusTv.text = dc.note() +
                    "\n本机扫描（全样本 $poolSize 只）：命中 ${list.size} 只（连跌≥5 / 超跌 / 短线连跌）· 短线反弹持≤3日" +
                    (if (dipGateOk) " · 买点:$bpLabel" else " · ⚠无三类买点(恐慌/左侧共振/右侧确认)") +
                    (if (gHint.isNotBlank()) "\n$gHint" else "")
                dipAllRows = rows
                dipLaunchPicks = launchPicks
                dipScanFinished = true
                // 2026-12-13：存进程内结果，供切回本页时秒出（下拉才重算）
                PageResultCache.put("dip_rows", rows)
                PageResultCache.put("dip_launch", launchPicks)
                renderDipRight()
            }
        }
    }

    /**
     * 抄底页 ⟳ 刷新（2026-11-08 用户口径：**雷达全部本机自算，不再读 PC 收盘缓存/COS**）。
     *
     * 扫描池 = 本机 daily_snapshot 全样本 ∪ ETF 持有 top10 ∪ 统一股票池 ∪ 自选 ∪ AI精选，
     * 形态/连跌/RSI/振幅/低吸高抛区间全部在设备上现算，PC 只作为日线数据源（kline_store 种子）。
     * 保留原方法名只是为了不改动既有调用点。
     */
    private fun runDipFromCache(statusTv: TextView) {
        statusTv.text = "本机扫描中（全样本，约 5~20 秒）…"
        runDipConsolidated(statusTv)
    }


    /** 跑指定 usecase，把命中的票打上来源标记（失败静默跳过）。 */
    private suspend fun markSources(
        ctx: android.content.Context,
        rows: MutableMap<String, DipRow>,
        usecase: String,
        tag: String
    ) {
        try {
            val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
                .run(usecase, java.time.LocalDate.now().toString())
            if (res.errors.isNotEmpty()) {
                android.util.Log.w("QuantWorkbench", "markSources usecase=$usecase 执行有误: ${res.errors}")
            }
            val codes = HashSet<String>()
            fun collect(o: Any?) {
                when (o) {
                    is org.json.JSONObject -> {
                        o.optJSONArray("rows")?.let { a ->
                            for (i in 0 until a.length()) {
                                a.optJSONObject(i)?.optString("code")?.takeIf { it.isNotBlank() }
                                    ?.let { codes.add(it.takeLast(6)) }
                            }
                        }
                        o.keys().forEach { collect(o.opt(it)) }
                    }
                    is org.json.JSONArray -> for (i in 0 until o.length()) collect(o.opt(i))
                }
            }
            collect(res.stageOutputs)
            codes.forEach { c ->
                rows[c]?.let { r ->
                    if (tag !in r.sources) rows[c] = r.copy(sources = r.sources + tag)
                }
            }
        } catch (_: Exception) { }
    }

    /**
     * 2026-10-24：埋伏三节点（n_sector_ambush / n_etf_ambush / n_cyclical_ambush）已并入 etf_dip pipeline，
     * 独立 usecase（sector_ambush_hot / sector_ambush_cyclical）已删除。故只跑一次 etf_dip，
     * 按节点 stageOutputs 分别打标，避免「热门埋伏 / 周期埋伏」永远为空。
     */
    private suspend fun markAmbushFromEtfDip(
        ctx: android.content.Context,
        rows: MutableMap<String, DipRow>
    ) {
        try {
            val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
                .run("etf_dip", java.time.LocalDate.now().toString())
            if (res.errors.isNotEmpty()) {
                android.util.Log.w("QuantWorkbench", "markAmbushFromEtfDip etf_dip 执行有误: ${res.errors}")
            }
            val so = res.stageOutputs as? org.json.JSONObject ?: return
            val mapping = listOf(
                "n_etf_signal" to "ETF低吸",
                "n_etf_ambush" to "ETF低吸",
                "n_sector_ambush" to "热门埋伏",
                "n_cyclical_ambush" to "周期埋伏"
            )
            for ((node, tag) in mapping) {
                val arr = so.optJSONObject(node)?.optJSONArray("rows") ?: continue
                for (i in 0 until arr.length()) {
                    val c = arr.optJSONObject(i)?.optString("code", "")?.takeIf { it.isNotBlank() }?.takeLast(6)
                        ?: continue
                    rows[c]?.let { r -> if (tag !in r.sources) rows[c] = r.copy(sources = r.sources + tag) }
                }
            }
        } catch (_: Exception) { }
    }

    /** 切 tab：true=持仓成分（只看实仓），false=可埋伏（全池，默认）。只过滤展示。 */
    private fun setDipTab(hold: Boolean) {
        dipHoldOnly = hold
        if (::dipTabBar.isInitialized) dipTabBar.setSelected(hold)
        if (hold && dipHoldCodes.isEmpty()) {
            lifecycleScope.launch {
                dipHoldCodes = withContext(Dispatchers.IO) {
                    runCatching {
                        com.chin.stockanalysis.stock.database.StockDatabase
                            .getInstance(requireContext().applicationContext)
                            .realPositionDao().getAllActive().map { it.stockCode }.toSet()
                    }.getOrDefault(emptySet())
                }
                if (!isAdded) return@launch
                renderDipRight()
            }
        }
        renderDipRight()
    }

    /** 抄底命中标的：按 5 大类别（连跌榜/ETF低吸/热门埋伏/周期埋伏/主力启动）分组，每类一张表格。 */
    /**
     * 2026-12-05 用户口径：抄底页（连跌榜等）必须叠加当日共振买点 >=3。
     * 与雷达/短线链同口径：TechChartKit.barsOf + TechSignalEngine.evaluate + resonanceOf。
     * 龙头（近 3 日有涨停）豁免 —— 与 n_ambush_pool 的龙头例外一致。
     */
    private fun dipResonanceOk(code: String): Boolean {
        try {
        val c = if (code.length > 6) code else (if (code.startsWith("6")) "sh$code" else "sz$code")
        val bars = kotlinx.coroutines.runBlocking {
            com.chin.stockanalysis.stock.database.StockDatabase.getInstance(requireContext())
                .dailySnapshotDao().getByCode(c, 90)
        }.sortedBy { it.date }
        if (bars.size < 30) return false
        // 龙头豁免：近 3 根有涨停（换手/涨幅近似 9.8%/19.8%）
        val recent = bars.takeLast(3)
        if (recent.any { it.changePct >= (if (c.takeLast(6).startsWith(("6"))) 9.5 else 19.0) }) return true
        val tb = com.chin.stockanalysis.strategy.trade.ui.TechChartKit.barsOf(bars)
        val outcome = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.evaluate(
            tb, com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet())
            ?: return false
        val (bm, sm) = com.chin.stockanalysis.strategy.trade.ui.TechChartKit
            .rawResonanceCounts(outcome, tb.size)
        val i = tb.size - 1
            val b = bm[i] ?: 0
            val s = sm[i] ?: 0
            // 2026-12-26 信号日细化：当日买>=3 且 当天无卖点（同日卖点→买点失效）
            return s == 0 && b >= 3
        } catch (_: Exception) {
            return false
        }
    }

    private fun renderDipRight() {
        dipRightBox.removeAllViews()
        // 2026-11-05：表格区首屏**同步占位**（与「指标」页 renderIdleHint / 因子页 tableHost 同范式）。
        // 上半部分（仅主板|日期|刷新 + tab + 搜索）由本页**手写**（与 ETF 页逐行同构，不调 topBar），
        // 这里只负责本页自己的表格：扫描未完成时先给一行状态，避免整页只剩控制条。
        if (!dipScanFinished && dipAllRows.isEmpty() && dipLaunchPicks.isEmpty()) {
            dipRightBox.addView(TextView(requireContext()).apply {
                text = "⏳ 正在扫描抄底候选…（本机全样本日线，约 5~20 秒）"
                textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
                setPadding(dp(8), dp(12), dp(8), dp(12))
            })
            return
        }
        // 2026-11-01：与 ETF 页统一 —— 仅主板 / 持仓成分 / 搜索词，全部只过滤展示，不改扫描口径
        var base = com.chin.stockanalysis.util.StockSearch.rank(
            dipQuery,
            dipAllRows.values.filter { r ->
                (!dipOnlyMain || isDipMainBoard(r.code)) &&
                    (!dipHoldOnly || dipHoldCodes.contains(r.code))
            }
        ) { listOf(it.code, it.name) }
        // 2026-11-08 用户定稿：pos120 开 = **只留 pos120<0.5**（板块高位直接筛掉）+ 按加减分重排
        base = com.chin.stockanalysis.strategy.gate.BoardPosGate.filterOutHigh(
            requireContext(), base, { it.code }
        )
        base = com.chin.stockanalysis.strategy.gate.BoardPosGate.order(requireContext(), base, { it.code })
        // 「主力启动」同样受 仅主板 / 持仓成分 / 搜索 过滤（先算好，供下面判断"是否全被过滤掉"）
        val launchAll = com.chin.stockanalysis.strategy.gate.BoardPosGate.filterOutHigh(
            requireContext(),
            com.chin.stockanalysis.util.StockSearch.rank(
                dipQuery,
                dipLaunchPicks.filter { p ->
                    (!dipOnlyMain || isDipMainBoard(p.code)) &&
                        (!dipHoldOnly || dipHoldCodes.contains(p.code))
                }
            ) { listOf(it.code, it.name) },
            { it.code }
        )
        // 2026-11-05：全是「仅主板/持仓/搜索」滤掉时必须明说 —— 否则 5 个空分组看起来像"算法没跑"。
        // 真实情况：抄底候选天然偏创业板/科创板（连跌榜尤甚），而「仅主板」默认是开的。
        if (base.isEmpty() && launchAll.isEmpty() && dipAllRows.isNotEmpty()) {
            val total = dipAllRows.size
            val nonMain = dipAllRows.values.count { !isDipMainBoard(it.code) }
            val reasons = mutableListOf<String>()
            if (dipOnlyMain && nonMain > 0) reasons.add("「仅主板」滤掉 $nonMain 只（创业板/科创板）")
            if (dipHoldOnly) reasons.add("「持仓成分」只显示实仓票")
            if (dipQuery.isNotBlank()) reasons.add("搜索词「$dipQuery」不匹配")
            dipRightBox.addView(dipBox("⚠ 候选被过滤条件隐藏了（不是没扫到）", "#FFB74D").apply {
                addView(TextView(requireContext()).apply {
                    text = "本轮共扫到 $total 只候选，但 ${reasons.joinToString("；").ifBlank { "当前过滤条件" }}" +
                        " 把它们全部隐藏。\n关掉上方「仅主板」或切到「埋伏」即可看到。"
                    textSize = 11.5f
                    setTextColor(Color.parseColor("#E0E0E0"))
                    setLineSpacing(dp(3).toFloat(), 1f)
                    setPadding(dp(4), dp(6), dp(4), dp(4))
                })
            })
            return
        }
        // 缓存模式：按 主力控盘/产业主线(近期热门)/周期股/其他抄底 四大分类分组（用户需求：抄底页按主题分类，而非扫一堆股票）
        val hasCat = base.any { it.categories.isNotEmpty() }
        val cats = if (hasCat) listOf(
            "主力控盘" to base.filter { "主力控盘" in it.categories },
            "产业主线(近期热门)" to base.filter { "产业主线(近期热门)" in it.categories },
            "周期股" to base.filter { "周期股" in it.categories },
            "其他抄底" to base.filter { "其他抄底" in it.categories },
            "主力启动" to null
        ) else listOf(
            "连跌榜" to base.filter { "连跌榜" in it.sources },
            "ETF低吸" to base.filter { "ETF低吸" in it.sources },
            "热门埋伏" to base.filter { "热门埋伏" in it.sources },
            "周期埋伏" to base.filter { "周期埋伏" in it.sources },
            "主力启动" to null
        )
        for ((cat, rows) in cats) {
            val launch = cat == "主力启动"
            val lp = if (launch) launchAll else emptyList()
            val n = if (launch) lp.size else (rows?.size ?: 0)
            dipRightBox.addView(dipSectionHeader(cat, n))
            if (launch) addLaunchTable(dipRightBox, lp)
            else addDipTable(dipRightBox, rows ?: emptyList())
        }
    }

    /** 提示卡片（标题 + 内容由调用方 addView）。 */
    private fun dipBox(title: String, titleColorHex: String): LinearLayout {
        val ctx = requireContext()
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#0E1116"))
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, dp(2), 0, dp(6)) }
            addView(TextView(ctx).apply {
                text = title; textSize = 12.5f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor(titleColorHex))
            })
            // 调用方随后 addView 正文，再把整个卡片挂到页面
        }
    }

    /** 类别小标题：显示「名称 （数量）」，点击弹出该策略说明。 */
    private fun dipSectionHeader(name: String, count: Int): View {
        val ctx = requireContext()
        val key = DIP_STRATEGIES.firstOrNull { it.first == name }?.third
        return TextView(ctx).apply {
            text = "$name （$count）"
            textSize = 13f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FF8A50"))
            setPadding(dp(4), dp(10), dp(4), dp(2))
            isClickable = true
            setOnClickListener { if (key != null) showDipIdea(ctx, key) }
        }
    }

    /**
     * 抄底候选表（2026-11-05 用户口径：**每类画自己的表格**，不再堆卡片）。
     * 列：名称 | 代码 | 来源 | 连跌 | 段跌% | RSI | 量比 | 收盘 | 低吸区 | 高抛区
     * 表体横向可滑（[QuantUiKit.table] 内建 HorizontalScrollView），不挤压在 360dp 里。
     */
    private fun addDipTable(box: LinearLayout, rows: Collection<DipRow>) {
        val ctx = requireContext()
        if (rows.isEmpty()) { addDipEmpty(box); return }
        val p = QuantUiKit.DARK
        val card = dipCard(box)
        val cols = listOf("名称", "代码", "来源", "连跌", "段跌%", "RSI", "量比", "收盘", "低吸区", "高抛区", "确认", "叠高/低②")
        val widths = intArrayOf(66, 54, 86, 34, 48, 34, 40, 48, 74, 74, 66, 70)
        val aligns = intArrayOf(
            Gravity.START, Gravity.START, Gravity.START, Gravity.END, Gravity.END,
            Gravity.END, Gravity.END, Gravity.END, Gravity.END, Gravity.END, Gravity.START, Gravity.END
        )
        val t = QuantUiKit.table(ctx, p, cols, widths, card)
        // 2026-11-08：🧭板块位置开启时，保留上层已按系数排好的顺序（不再按来源数/跌幅覆盖），
        //   并在名称后加 🧭 标记（中位/高位票）。
        val gateOn = com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx)
        (if (gateOn) rows.toList()
         else rows.sortedWith(compareByDescending<DipRow> { it.sources.size }.thenByDescending { it.drop }))
            .forEach { r ->
                val ft = focusTag(r.name, r.sectors)
                val gateTag = if (gateOn)
                    com.chin.stockanalysis.strategy.gate.BoardPosGate.tagOf(ctx, r.code) else ""
                val adjHL = if (r.high52Adj != null && r.low52Adj != null)
                    "%.2f/%.2f".format(r.high52Adj, r.low52Adj) else "—"
                val dr = QuantUiKit.row(
                    ctx, p,
                    listOf(
                        (if (ft != null) "★" else "") + r.name + gateTag,
                        r.code,
                        r.sources.joinToString("+").ifBlank { "—" },
                        if (r.streak > 0) r.streak.toString() else "—",
                        "%.1f".format(r.drop),
                        // 缓存兜底行没有本机日线 → rsi/vr 为 0，显示 "—" 而不是假的 "0"
                        if (r.rsi > 0) "%.0f".format(r.rsi) else "—",
                        if (r.vr > 0) "%.2f".format(r.vr) else "—",
                        if (r.close > 0) "%.2f".format(r.close) else "—",
                        r.low,
                        r.high,
                        r.confirm.ifBlank { "—" },
                        adjHL
                    ),
                    widths, aligns = aligns,
                    colorOf = { idx, _ ->
                        when {
                            idx == 0 && ft != null -> Color.parseColor("#FFB300")
                            idx == 3 || idx == 4 ->
                                if (r.drop >= 10 || r.streak >= 5) Color.parseColor("#E57373") else null
                            idx == 8 || idx == 9 -> Color.parseColor("#64B5F6")
                            idx == 11 -> Color.parseColor("#90A4AE")
                            else -> null
                        }
                    }
                )
                // 2026-11-13 用户口径：抄底逐行点击跳股票详情页
                dr.isClickable = true
                dr.setOnClickListener {
                    com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                        this@DipPageFragment, r.code, r.name, price = r.close)
                }
                t.addView(dr)
            }
    }

    /** 主力启动表：名称 | 代码 | 评分 | 标签（标签列给足宽度，横向可滑）。 */
    private fun addLaunchTable(box: LinearLayout, picks: List<LaunchSignal.Pick>) {
        val ctx = requireContext()
        if (picks.isEmpty()) { addDipEmpty(box); return }
        val p = QuantUiKit.DARK
        val card = dipCard(box)
        val cols = listOf("名称", "代码", "评分", "标签")
        val widths = intArrayOf(66, 54, 44, 240)
        val t = QuantUiKit.table(ctx, p, cols, widths, card)
        picks.sortedByDescending { it.score }.forEach { pk ->
            val lr = QuantUiKit.row(
                ctx, p,
                listOf(pk.name, pk.code, pk.score.toString(), pk.tags),
                widths,
                aligns = intArrayOf(Gravity.START, Gravity.START, Gravity.END, Gravity.START),
                colorOf = { idx, _ ->
                    if (idx == 2 && pk.score >= 55) Color.parseColor("#69F0AE") else null
                }
            )
            // 2026-11-13 用户口径：主力启动逐行点击跳股票详情页
            lr.isClickable = true
            lr.setOnClickListener {
                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                    this@DipPageFragment, pk.code, pk.name)
            }
            t.addView(lr)
        }
    }

    /** 表格卡片壳（与因子页 cardView 同观感：#0E1116 + 圆角 10 + 上下 2/6dp 间距）。 */
    private fun dipCard(box: LinearLayout): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(6), dp(4), dp(6), dp(4))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#0E1116"))
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, dp(2), 0, dp(6)) }
        }
        box.addView(card)
        return card
    }

    /** 空段占位（该策略今日无命中）。 */
    private fun addDipEmpty(box: LinearLayout) {
        box.addView(TextView(requireContext()).apply {
            text = "（该策略今日无命中标的）"; textSize = 11f
            setTextColor(Color.parseColor("#6B7C8C")); setPadding(dp(8), dp(10), dp(8), dp(8))
        })
    }

    /** 裸6位代码补全市场前缀（kline_store 全样本可能不在 stockBasicDao 内，扫描循环用它兜底解析）。 */
    private fun guessFullCode(bare: String): String? {
        if (bare.length != 6) return null
        val p = when (bare[0]) {
            '6' -> "sh"; '0', '3' -> "sz"; '8', '4' -> "bj"; else -> return null
        }
        return p + bare
    }

    /**
     * 近期重点关注主题打标（2026-10-29 用户口径：**彻底去掉硬编码**）。
     *
     * 以前这里写死「超跌锂 / 物理AI / 端侧AI」三条规则，所以清空市场记忆后抄底结果里
     * 还会冒出「★超跌锂」。现在主题一律取自 AI 分析页「🧠 市场记忆设置」里用户关注的板块：
     * 用板块名（去掉「板块/概念/行业」后缀）匹配个股名称 + 所属板块，命中就返回该主题；
     * 记忆为空 → 不打任何标签。
     */
    private fun focusTag(name: String, sectors: List<String> = emptyList()): String? {
        val themes = runCatching {
            com.chin.stockanalysis.strategy.sector.UserMarketMemory(requireContext().applicationContext)
                .activeSectorsCached()
        }.getOrDefault(emptyList())
        if (themes.isEmpty()) return null
        val hay = name + "|" + sectors.joinToString("|")
        for (t in themes) {
            val key = t.replace("板块", "").replace("概念", "").replace("行业", "").trim()
            if (key.length < 2) continue
            if (hay.contains(key, ignoreCase = true)) return t
        }
        return null
    }

}
