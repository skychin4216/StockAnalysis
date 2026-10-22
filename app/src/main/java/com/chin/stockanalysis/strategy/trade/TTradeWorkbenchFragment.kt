package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.SmartMoneyCache
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import com.chin.stockanalysis.strategy.trade.macro.MacroEnvironmentAnalyzer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.time.LocalDate

/**
 * 账户工作台（2026-10-12 重组，原「信号」）。
 * 单视图「账户概览」：按四个持仓账户（apk 精选 / pc 精选 / ID1 / ID2）分组，每只持仓一行。
 * 列（固定列宽，外层横向滚动）：账户(持仓) | 操作 | 做T | 解套 | 参数。
 *   - 操作/做T/解套 只放「动作短标签」：低吸 / 正T·反T+买~卖 / 做T·反弹减仓；
 *   - 参数 列统一收纳数值：选股(MA20/MA60/BIAS/量比/主力) + 做T(VWAP/BOLL/量比/ATR/J)
 *     + 解套(套牢%/成本/现价)；无明确信号则对应列留空，但参数仍显示（供参考）。
 * 选股信号原文已并入「操作」；做T/解套 各自有独立圆形页。
 */
class TTradeWorkbenchFragment : Fragment(), WorkbenchRefreshable {
    override fun refreshWorkbench() = refresh()

    // 固定列宽(dp)，总和 > 屏宽 → 横向滚动
    // 做T tab 列：账户(持仓) | 操作 | 持仓 | 成本 | 现价 | 盈亏% | 振幅% | 参数 | 备注
    // （低吸/高抛 合并进「操作」列；死猫跳仅在账户 tab 展示，本 tab 移除）
    private val W_DP = intArrayOf(72, 104, 34, 96, 40, 38, 76, 96, 72, 380, 340)
    private val HEAD_COLS = listOf("账户(持仓)", "操作", "持仓", "成本", "盈亏%", "振幅%", "体制", "触发", "适宜度", "参数", "备注")

    private lateinit var overviewTable: LinearLayout
    private lateinit var tableHost: FrameLayout
    private lateinit var signalHost: FrameLayout
    /** 上次刷新各持仓的触发状态（✅开头=已触发），用于「状态变为触发才通知」，避免每次刷新重复弹 */
    private val prevTriggers = mutableMapOf<String, String>()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8, 8, 8, 8)
        }
        // 顶部 in-page 切换：做T操作 | 信号（2026-10-21 用户需求：信号移入做T/解套 tab 内联切换）
        val toggle = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val opBtn = TextView(ctx).apply { text = "做T操作"; textSize = 13f; setTypeface(null, Typeface.BOLD); setPadding(px(10), px(4), px(10), px(4)) }
        val sigBtn = TextView(ctx).apply { text = "信号"; textSize = 13f; setTypeface(null, Typeface.BOLD); setPadding(px(10), px(4), px(10), px(4)) }
        toggle.addView(opBtn); toggle.addView(sigBtn)
        root.addView(toggle)
        // 操作表宿主
        tableHost = FrameLayout(ctx)
        overviewTable = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hscroll = HorizontalScrollView(ctx)
        hscroll.addView(overviewTable)
        val vscroll = ScrollView(ctx); vscroll.addView(hscroll)
        tableHost.addView(vscroll, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        root.addView(tableHost, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        // 信号宿主（默认隐藏）
        signalHost = FrameLayout(ctx); signalHost.id = View.generateViewId()
        root.addView(signalHost, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        signalHost.visibility = View.GONE
        fun upd(showOp: Boolean) {
            opBtn.setTextColor(Color.parseColor(if (showOp) "#E65100" else "#9E9E9E"))
            sigBtn.setTextColor(Color.parseColor(if (showOp) "#9E9E9E" else "#E65100"))
        }
        upd(true)
        opBtn.setOnClickListener { tableHost.visibility = View.VISIBLE; signalHost.visibility = View.GONE; removeSignalFrag(); upd(true) }
        sigBtn.setOnClickListener { tableHost.visibility = View.GONE; signalHost.visibility = View.VISIBLE; showSignalFrag(); upd(false) }
        return root
    }

    /** 内联宿主「信号」页（signalOnly 模式，仅展示信号聚合）。 */
    private fun showSignalFrag() {
        if (childFragmentManager.findFragmentByTag("tt_signal") != null) return
        val f = SignalWorkbenchFragment().apply { arguments = Bundle().apply { putBoolean("signal_only", true); putString("signal_filter", "tt") } }
        childFragmentManager.beginTransaction().add(signalHost.id, f, "tt_signal").commit()
    }

    private fun removeSignalFrag() {
        val f = childFragmentManager.findFragmentByTag("tt_signal") ?: return
        childFragmentManager.beginTransaction().remove(f).commit()
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        refresh()
    }

    /** 做T信号历史已迁移至「持仓/信号」页（mode 6）的「信号」标签页聚合展示。 */

    fun refresh() {
        lifecycleScope.launch(Dispatchers.IO) {
            val sel = runOne("signal_selection")
            val tt = runOne("signal_ttrade")
            val un = runOne("signal_unwind")
            val byAccount = loadHoldingsByAccount()
            TPlanCache.load(requireContext())   // 做T 低吸/高抛 区间（PC 推送）
            // 低吸/高抛/振幅：优先 PC 推送区间；无推送时用本地 K 线推算（口径同 _t_range.py）
            // 一次计算多因子环境（大盘支撑/情绪冰点/外围环境风险），供本地做T区间使用
            val msEnv = MarketSupport.ofIndex(requireContext())
            val dipEnv = MarketSupport.dipConfirm(requireContext())
            val macroEnv = MacroEnvironmentAnalyzer.cached(requireContext())
            val env = TradeEnv(
                msBias = msEnv.bias,
                msTrend = msEnv.trend,
                sent = dipEnv.sentiment,
                macroRisk = macroEnv?.overallRisk ?: 0,
                macroRiskOff = macroEnv?.indexRiskOff?.values?.any { it } ?: false
            )
            val rangeMap = HashMap<String, TRange?>()
            val triggerCur = HashMap<String, String>()
            val nameCur = HashMap<String, String>()
            for ((_, positions) in byAccount) {
                for (p in positions) {
                    // 2026-10-15：优先用「实时价」作中枢重算做T区间（低吸<实时价<高抛），
                    // 直接修掉 PC 推送/末收锚点脱节导致的「低吸悬浮在实时价之上」异常；
                    // 仅在无实时价时退回 PC 推送端点或本地推算。
                    val liveRg = if (p.currentPrice > 0) localTRange(p.stockCode, p.currentPrice, env) else null
                    if (liveRg != null) {
                        triggerCur[p.stockCode] = liveRg.trigger
                        nameCur[p.stockCode] = p.stockName
                    }
                    rangeMap[p.stockCode] = liveRg ?: run {
                        val cached = TPlanCache.pairFor(p.stockCode)
                        if (cached != null) {
                            val cur0 = if (p.currentPrice > 0) p.currentPrice else cached.second
                            val amp = if (cur0 > 0) (cached.second - cached.first) / cur0 * 100 else 0.0
                            TRange.of(cached.first, cached.second, amp)
                        } else {
                            localTRange(p.stockCode, 0.0, env)
                        }
                    }
                }
            }
            // ── 盘中确认触发 → 自动通知：仅「状态由非触发变为✅」时弹，避免重复打扰 ──
            val newly = mutableListOf<Pair<String, String>>()
            for ((code, trig) in triggerCur) {
                val prev = prevTriggers[code] ?: ""
                if (trig.startsWith("\u2705") && !prev.startsWith("\u2705")) newly.add(code to trig)
            }
            prevTriggers.clear(); prevTriggers.putAll(triggerCur)
            for ((code, trig) in newly) {
                val nm = nameCur[code] ?: code
                TradeNotifier.sendSystemOnly(
                    requireContext(), "做T触发：$nm",
                    "$trig（实时价确认）", "TTRIG_$code", TradeNotifier.KIND_T_TRADE
                )
            }
            // 均价预测（日均价做T基础）：T-1 用历史偏置+beta估计当日均价
            val dayAvgMap = HashMap<String, DayAvgPredictor.V2Anchor?>()
            for ((_, positions) in byAccount) {
                for (p in positions) dayAvgMap[p.stockCode] = localDayAvg(p.stockCode, p.currentPrice)
            }
            // 参数列补全：本地日K算文档要求的补充指标（MACD/RSI6/WR10/BOLL下轨/风控）+ 大盘支撑位
            val extraMap = HashMap<String, String>()
            val ms = msEnv
            val mktNote = ms.note()
            for ((_, positions) in byAccount) {
                for (p in positions) {
                    val e = TradeTechExtras.compute(requireContext(), p.stockCode)
                    var s = TradeTechExtras.formatFor(true, e, p.turnoverRate) + "\n" + mktNote
                    val da = dayAvgMap[p.stockCode]
                    if (da != null) {
                        val cur = p.currentPrice
                        val z = if (cur > 0) DayAvgPredictor.tZoneV2(da.anchor, da.lo, da.hi, cur, da.regime, lowVol = da.lowVol) else null
                        s += String.format("\n稳定锚≈%.2f 回归带[%.2f,%.2f] 趋势:%s%s", da.anchor, da.lo, da.hi, da.regime, if (da.lowVol) " 低波不T" else "")
                        if (z != null) s += String.format(" 现价%.2f→%s(置信%.2f)", cur, z.action, z.conf)
                    }
                    extraMap[p.stockCode] = s
                }
            }
            // 成本列（实时价/主力成本/套牢成本）+ overload 适宜度：IO 段预读本地日线，避免主线程读 DB
            val dbC = StockDatabase.getInstance(requireContext())
            val costMap = HashMap<String, Pair<Double, Double?>>()
            val overlapMap = HashMap<String, OverlapMetrics.Info>()
            for ((_, positions) in byAccount) {
                for (p in positions) {
                    val cur0 = if (p.currentPrice > 0) p.currentPrice else (rangeMap[p.stockCode]?.sellHi ?: p.avgBuyPrice)
                    val snaps = try { dbC.dailySnapshotDao().getByCode(p.stockCode, 120).sortedBy { it.date } } catch (_: Exception) { emptyList() }
                    val mc = if (snaps.size >= 5) CostMetrics.mainCost(snaps) else 0.0
                    val tc = if (snaps.size >= 5) CostMetrics.trappedCost(snaps, cur0) else null
                    costMap[p.stockCode] = mc to tc
                    if (snaps.size >= 6) overlapMap[p.stockCode] = OverlapMetrics.bandQuality(snaps)
                }
            }
            withContext(Dispatchers.Main) {
                buildOverview(overviewTable, byAccount, sel, tt, un, rangeMap, extraMap, costMap, overlapMap)
            }
        }
    }

    /**
     * 本地 K 线推算次日做T区间（TPlanCache 无 PC 推送时兜底，保证低吸/高抛/振幅列有数）。
     * 口径同 PC `smalltools/_t_range.py`：近20日振幅**中位数** + 非对称分配
     * up_share=(high-open)/(high-low)，以最新收盘为基准展开 [pred_low, pred_high]；
     * 再按 `_t_range.tiers()` 切成 **低吸档(下半部) / 高抛档(上半部)**，两者不重叠。
     * 并把预测区间约束在近20日实际高低点附近（±5%），避免算出脱离近期价格的范围。
     */
    /**
     * 本地 K 线推算做T区间（TPlanCache 无 PC 推送时兜底，保证低吸/高抛/振幅列有数）。
     * 口径同 PC `smalltools/_t_range.py`：近20日振幅**中位数** + 非对称分配
     * up_share=(high-open)/(high-low)，以最新收盘为基准展开 [pred_low, pred_high]；
     * 再按 `_t_range.tiers()` 切成 **低吸档(下半部) / 高抛档(上半部)**，两者不重叠。
     * 并把预测区间约束在近20日实际高低点附近（±5%），避免算出脱离近期价格的范围。
     *
     * 2026-10-15 修正：中枢优先用「实时价 live」——低吸必须在均价(≈实时价)下方、高抛在上方
     * （正T：下方买/上方卖，有持仓尽量做日内T）。旧逻辑用末根收盘价作中枢，当 snaps 末根与
     * 实时价脱节（如当日大幅低开）时，整条带会悬浮在实时价之上（如 浪潮 57 却显示低吸 71+）。
     */
    private suspend fun localTRange(code: String, live: Double = 0.0, env: TradeEnv? = null): TRange? {
        return try {
            val db = StockDatabase.getInstance(requireContext())
            // 2026-10-18 修复：DAO 是 ORDER BY date DESC（最新在前），而下面全部按「升序」语义索引
            // （prev=snaps[i-1] 前收 / tp.last() 最新一根 / takeLast(20) 近20日 / snaps[n-1] 最新）。
            // 未排序时：中枢取到窗口内**最老一根**、振幅分母取到更晚的收盘、gapOpen 方向反
            // → 做T区间整条悬浮（用户反馈"严重背离"）。全量回测（smalltools/_t_range_audit.py，
            // 5.9万窗口）：修复前整根覆盖 1.9%/双边可成交 8.4%/中枢误差 2.10 倍振幅，
            // 修复后 17.4%/50.0%/0.31 倍，与 PC smalltools/_t_range.predict_range 完全一致。
            val all = db.dailySnapshotDao().getByCode(code, 260).sortedBy { it.date }
            if (all.size < 5) return null
            val snaps = all.takeLast(21)   // 区间用近21日（保持原近20日振幅中位数语义）；amp_regime 用全量 all
            val amps = ArrayList<Double>()
            var upSum = 0.0; var upN = 0
            for (i in 1 until snaps.size) {
                val prev = snaps[i - 1].close
                val h = snaps[i].high; val l = snaps[i].low; val o = snaps[i].open
                if (prev <= 0 || h <= 0 || l <= 0) continue
                amps.add((h - l) / prev * 100)
                if (h > l) { upSum += (h - o) / (h - l); upN++ }
            }
            if (amps.isEmpty()) return null
            amps.sort()
            val amp = amps[amps.size / 2]                       // 近20日振幅中位数(%)
            val up = if (upN > 0) (upSum / upN).coerceIn(0.15, 0.85) else 0.5
            // 中枢 = 实时价（用户口径：低吸在均价下方、高抛在上方）；无实时价退回「预测日线均价」
            val tp = snaps.map { (it.high + it.low + it.close) / 3.0 }.filter { it > 0 }
            if (tp.isEmpty()) return null
            var base = if (live > 0) live else (0.7 * tp.last() + 0.3 * tp.takeLast(10).average())
            if (base <= 0) return null

            // ── 多因子中枢偏移（围绕实时价/预测均价，幅度受振幅约束）──
            val n = snaps.size
            val prevClose = snaps[n - 2].close
            val gapOpen = if (n >= 2 && prevClose > 0) (snaps[n - 1].open - prevClose) / prevClose * 100 else 0.0
            // 主力资金(本地K线)：MFI/CMF/A-D 合成 → [-1,1]（正=流入支撑，负=流出压制）
            val sm = run {
                val s = SmartMoneyCache.computeMFI(snaps, 14).score
                val c = SmartMoneyCache.computeCMF(snaps, 20).score
                val a = SmartMoneyCache.computeADSignal(snaps).score
                (s * 0.4 + c * 0.3 + a * 0.3) / 50.0 - 1.0
            }
            val shift = if (env != null) {
                // 大盘支撑强/情绪冰点→均值回归(中枢上移)；资金流出/低开/环境风险高→中枢下移
                (env.msBias * 0.45 + env.sent * 0.40 + sm * 0.45) * (amp / 100.0) * 0.6
                + (gapOpen / 100.0) * 0.5
                - (env.macroRisk / 100.0) * (amp / 100.0) * 0.5
            } else {
                sm * (amp / 100.0) * 0.3
            }
            var center = base * (1.0 + shift)
            // 大盘支撑位偏向（贴近强支撑→重心上移；破位→重心下移）
            center = MarketSupport.applyBias(center, env?.msBias ?: 0.0, amp)
            var pLow = center * (1 - amp * (1 - up) / 100)
            var pHigh = center * (1 + amp * up / 100)
            // 约束在近20日实际高低点附近（±5%），保证在近期价格上下浮动
            val w = snaps.takeLast(20)
            val lo20 = w.minOf { it.low }; val hi20 = w.maxOf { it.high }
            if (lo20 > 0 && hi20 > 0) {
                val floor = lo20 * 0.95; val ceil = hi20 * 1.05
                pLow = pLow.coerceIn(floor, ceil)
                pHigh = pHigh.coerceIn(floor, ceil)
                if (pHigh <= pLow) { pLow = center * 0.98; pHigh = center * 1.02 }
            }
            // ── 缺口分隔：低吸/高抛不重叠 ──
            val mid = (pLow + pHigh) / 2
            val gap = (pHigh - pLow) * 0.18
            val buyHi = (mid - gap).coerceAtLeast(pLow)
            val sellLo = (mid + gap).coerceAtMost(pHigh)
            // ── 方向：正T(先低吸后高抛) / 反T(先高抛后低吸) ──
            val reverseT = env != null && (
                env.macroRisk >= 45 || env.macroRiskOff ||
                (gapOpen < -1.5 && env.sent < -0.1) ||
                (sm < -0.3 && env.msBias < 0)
            )
            val dir = if (reverseT) "反T" else "正T"
            val regime = run {
                // 镜像 PC smalltools/_t_range.amp_regime（2026-10-16 全池实证落地）：
                // 近20日滚动振幅中位数序列 → rel(相对自身常态) / grp(沉寂/收缩中/扩张启动/高位活跃/常态)
                // + 近60日高点定位 zone(低位/中位/高位) → 返回 "grp·zone" 短标签。
                val a = all
                val nn = a.size
                if (nn < 23) return@run "常态"
                val a20s = ArrayList<Double>()
                for (i in 19 until nn) {
                    val vals = ArrayList<Double>()
                    for (j in (i - 18)..i) {
                        val pc = if (j - 1 >= 0) a[j - 1].close else 0.0
                        val hi = a[j].high; val lo = a[j].low
                        if (pc > 0 && hi > 0 && lo > 0) vals.add((hi - lo) / pc * 100)
                    }
                    if (vals.isNotEmpty()) a20s.add(vals.sorted().let { it[it.size / 2] })
                }
                if (a20s.size < 2) return@run "常态"
                val a20 = a20s.last()
                val mm = a20s.size
                val idxs = ArrayList<Int>()
                for (k in 0..12) { val ii = mm - 1 - k * 20; if (ii >= 0) idxs.add(ii) }
                val base = idxs.map { a20s[it] }.sorted().let { it[it.size / 2] }
                val rel = if (base > 0) a20 / base else 1.0
                val a20p = if (mm >= 21) a20s[mm - 21] else null
                val grp = when {
                    rel <= 0.75 && a20 <= 3.0 -> "沉寂"
                    a20p != null && a20p > 0 && a20 / a20p <= 0.70 -> "收缩中"
                    a20p != null && a20p > 0 && a20 / a20p >= 1.50 && a20 >= 3.0 -> "扩张启动"
                    rel >= 1.50 && a20 >= 5.0 -> "高位活跃"
                    else -> "常态"
                }
                val hi60 = a.takeLast(60).maxOfOrNull { it.high } ?: 0.0
                val cc = a.last().close
                val pos60 = if (hi60 > 0) (cc / hi60 - 1) * 100 else 0.0
                val zone = if (pos60 <= -20) "低位" else if (pos60 <= -5) "中位" else "高位"
                "$grp·$zone"
            }
            // ── 盘中确认触发状态（2026-10-19 落地：做T页从"T-1静态区间"升级为"T-1区间+盘中实时确认触发"）
            // 回测(smalltools/_t_research_bt.py)：静态挂单均盈亏 -0.028，盘中"触及低吸档+收盘收回支撑"确认后均盈亏 +0.251（约9倍），
            // 并自动避开 5993 笔假突破。此处据此在 APK 做T页标注每只用「触发状态」，指导实盘而非盲目挂单。
            val trigger = run {
                val n2 = snaps.size
                val prevC = if (n2 >= 2) snaps[n2 - 2].close else snaps.last().close
                val cur = if (live > 0) live else snaps.last().close
                val sdf = java.text.SimpleDateFormat("yyyy-MM-dd")
                val todayStr = sdf.format(java.util.Date())
                val lastBar = all.last()
                val isToday = lastBar.date == todayStr
                val todayLow = if (isToday) lastBar.low else 0.0
                val gapPct = if (prevC > 0) (cur - prevC) / prevC * 100 else 0.0
                val sb = StringBuilder()
                if (cur > sellLo && gapPct > 1.5) {
                    // 跳空高开到高抛区：放弃低吸（避免追高），仅保留反T/高抛机会
                    sb.append("⚠跳空高开·放弃低吸")
                } else {
                    if (todayLow > 0 && todayLow <= buyHi && cur > buyHi) sb.append("✅已触发低吸")
                    else if (todayLow <= 0 && cur <= buyHi) sb.append("✅可低吸")
                    if (cur >= sellLo) { if (sb.isNotEmpty()) sb.append("｜"); sb.append("✅可高抛") }
                    if (sb.isEmpty()) sb.append("⏳待触发")
                }
                sb.toString()
            }
            TRange(pLow, buyHi, sellLo, pHigh, amp, dir, regime, trigger)
        } catch (_: Exception) { null }
    }

    /**
     * 日均价(VWAP代理)预测（做T 基础）。口径同 PC smalltools/_t_avg_pred.py：
     * 近60日 bias=typAvg/open-1 均值 + 个股对上证 beta，开盘前用末收锚定。
     * 返回 DayAvgPredictor.PredResult（含 predAvg/beta/conf），供参数列与做T动作展示。
     */
    private suspend fun localDayAvg(code: String, live: Double = 0.0): DayAvgPredictor.V2Anchor? {
        return try {
            val db = StockDatabase.getInstance(requireContext())
            // 2026-10-18 修复：同 localTRange —— DAO 返回 DESC，DayAvgPredictor/ beta 都要求升序
            val snaps = db.dailySnapshotDao()
                .getByCode(code, DayAvgPredictor.LOOKBACK + 5).sortedBy { it.date }
            if (snaps.size < 30) return null
            val bars = snaps.map { DayAvgPredictor.Bar(it.open, it.high, it.low, it.close, it.volume.toDouble()) }
            val idx = db.dailySnapshotDao()
                .getByCode("sh000001", DayAvgPredictor.LOOKBACK + 5).sortedBy { it.date }
            val idxRets = ArrayList<Double>()
            for (i in 1 until idx.size) {
                val a = idx[i - 1].close; val b = idx[i].close
                idxRets.add(if (a > 0) b / a - 1.0 else 0.0)
            }
            DayAvgPredictor.avgAnchorV2(bars, bars.size - 1, 0.0, idxRets, live = live)
        } catch (_: Exception) { null }
    }

    /** 做T区间：低吸档/高抛档各是一段范围，中点留缺口分隔（不重叠）。dir=正T/反T 方向。 */
    private data class TRange(
        val buyLo: Double, val buyHi: Double,     // 低吸区间（下半部，buyHi 上方为缺口）
        val sellLo: Double, val sellHi: Double,   // 高抛区间（上半部，sellLo 下方为缺口）
        val amp: Double,                           // 预期振幅%
        val dir: String = "正T",                  // 正T=先低吸后高抛；反T=先高抛后低吸
        val regime: String = "常态",              // 振幅体制（镜像 PC _t_range.amp_regime：grp·zone）
        val trigger: String = ""                  // 盘中确认触发状态（跳空放弃/已触发低吸/可高抛/待触发）
    ) {
        companion object {
            fun of(pLow: Double, pHigh: Double, amp: Double, dir: String = "正T", regime: String = "常态", trigger: String = ""): TRange {
                val mid = (pLow + pHigh) / 2
                val gap = (pHigh - pLow) * 0.18
                return TRange(
                    pLow, (mid - gap).coerceAtLeast(pLow),
                    (mid + gap).coerceAtMost(pHigh), pHigh, amp, dir, regime, trigger
                )
            }
        }
    }

    /** 做T 多因子环境（refresh 一次性计算，传给 localTRange）。 */
    private data class TradeEnv(
        val msBias: Double,       // 大盘支撑偏向 [-1,1]（正=贴近强支撑）
        val msTrend: String,      // 多/空
        val sent: Double,         // 情绪冰点分 [-1,1]（负=冰点，超跌反弹概率高）
        val macroRisk: Int,       // 环境风险 0-100（含外围美股/韩股弱、大盘转弱、事件升级）
        val macroRiskOff: Boolean // 大盘是否 RISK_OFF 转弱
    )

    private fun accountList(): List<Pair<String, String>> {
        val list = mutableListOf("main" to "apk 精选", "quant_auto" to "pc 精选")
        val sp = requireContext().getSharedPreferences("holding_accounts", Context.MODE_PRIVATE)
        try {
            val arr = JSONArray(sp.getString("accounts", "[]") ?: "[]")
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id"); val label = o.optString("label")
                if (id.isEmpty() || id == "main" || id == "quant_auto") continue
                list.add(id to if (label.isEmpty()) id else label)
            }
        } catch (_: Exception) { }
        return list
    }

    private suspend fun loadHoldingsByAccount(): List<Pair<String, List<RealPositionEntity>>> {
        val db = StockDatabase.getInstance(requireContext())
        return accountList().map { (id, label) ->
            label to db.realPositionDao().getAllActiveByAccount(id)
        }
    }

    /** 解析信号行 → (名称, 参数文本(管道前), 结论文本(管道后)) */
    private fun parseSignals(lines: List<String>): LinkedHashMap<String, Triple<String, String, String>> {
        val map = LinkedHashMap<String, Triple<String, String, String>>()
        for (raw in lines) {
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("（") || line.startsWith("⚠️")) continue
            val cm = Regex("""\(([a-z]{2}\d{6})\)""").find(line) ?: continue
            val code = cm.groupValues[1]
            val bare = code.replace(Regex("^[a-z]{2}"), "")
            val nm = Regex("""^(.+?)\(""").find(line)?.groupValues?.get(1)?.trim() ?: code
            val metrics = line.substringAfter(")").substringBeforeLast("|").trim()
            val verdict = line.substringAfterLast("|").trim()
            map[bare] = Triple(nm, metrics, verdict)
        }
        return map
    }

    private fun r(s: String, pat: String): String? = Regex(pat).find(s)?.groupValues?.getOrNull(1)

    // ── 操作(选股) ──
    private fun opLabel(verdict: String): String = if (verdict.contains("低吸")) "低吸" else ""

    // ── 做T：标签 ──
    private fun ttTag(verdict: String): String = when {
        verdict.contains("正T") -> "正T"
        verdict.contains("反T") -> "反T"
        else -> ""
    }

    /** 「操作」列 = 预测区间 + 低吸(<)/高抛(>) 阈值（区间下方低吸、上方高抛，与个股一一对应）。 */
    private fun buildOpCell(tag: String, rg: TRange?): String {
        val s = rg ?: return "—"
        val sb = StringBuilder()
        if (tag.isNotEmpty()) sb.append(tag).append("\n")
        sb.append("区间 %.2f~%.2f\n".format(s.buyLo, s.sellHi))
        sb.append("低吸<%.2f｜高抛>%.2f".format(s.buyHi, s.sellLo))
        return sb.toString()
    }

    // ── 解套：标签 ──
    private fun unLabel(verdict: String): String = when {
        verdict.contains("做T降成本") || verdict.contains("网格做T") || verdict.contains("未套牢") -> "做T"
        verdict.contains("反弹减仓") -> "反弹减仓"
        else -> ""
    }

    // ── 参数列：选股 / 做T / 解套 数值 ──
    private fun selParams(m: String): String {
        val parts = listOfNotNull(
            r(m, "MA20=([\\d.]+)")?.let { "MA20=$it" },
            r(m, "MA60=([\\d.]+)")?.let { "MA60=$it" },
            r(m, "BIAS=([\\d.]+)")?.let { "BIAS=$it" },
            r(m, "量比([\\d.]+)")?.let { "量比$it" },
            r(m, "主力=(\\S+)")?.let { "主力$it" }
        )
        return parts.joinToString(" ")
    }

    private fun ttParams(m: String): String {
        val boll = Regex("""BOLL中([\d.]+)/上([\d.]+)""").find(m)
        val parts = listOfNotNull(
            r(m, "VWAP≈([\\d.]+)")?.let { "VWAP≈$it" },
            if (boll != null) "BOLL${boll.groupValues[1]}~${boll.groupValues[2]}" else null,
            r(m, "量比([\\d.]+)")?.let { "量比$it" },
            r(m, "ATR([\\d.]+)%")?.let { "ATR${it}%" },
            r(m, "KDJ_J=([\\d.]+)")?.let { "J=$it" }
        )
        return parts.joinToString(" ")
    }

    private fun unParams(m: String): String {
        val parts = listOfNotNull(
            r(m, "套([\\d.]+)%")?.let { "套${it}%" },
            r(m, "成本([\\d.]+)")?.let { "成本$it" },
            r(m, "现([\\d.]+)")?.let { "现$it" },
            r(m, "主力=(\\S+)")?.let { "主力$it" }
        )
        return parts.joinToString(" ")
    }

    private suspend fun buildOverview(
        container: LinearLayout,
        byAccount: List<Pair<String, List<RealPositionEntity>>>,
        sel: List<String>, tt: List<String>, un: List<String>,
        rangeMap: Map<String, TRange?>,
        extraMap: Map<String, String>,
        costMap: Map<String, Pair<Double, Double?>>,
        overlapMap: Map<String, OverlapMetrics.Info>
    ) {
        container.removeAllViews()
        val selMap = parseSignals(sel)
        val ttMap = parseSignals(tt)
        val unMap = parseSignals(un)
        container.addView(overviewHeader())
        if (byAccount.isEmpty()) {
            container.addView(TextView(requireContext()).apply {
                text = "（无持仓账户）"; textSize = 12f
                setTextColor(Color.parseColor("#999999")); setPadding(0, 8, 0, 8)
            })
            return
        }
        for ((accLabel, positions) in byAccount) {
            container.addView(accountHeader(accLabel, positions))
            if (positions.isEmpty()) {
                container.addView(TextView(requireContext()).apply {
                    text = "（无持仓）"; textSize = 11f
                    setTextColor(Color.parseColor("#999999")); setPadding(8, 4, 8, 8)
                })
                continue
            }
            for (p in positions) {
                val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                val name = if (p.stockName.isNotBlank()) p.stockName else p.stockCode
                val ttTag0 = ttTag(ttMap[bare]?.third ?: "")
                val ttMetrics = ttMap[bare]?.second ?: ""
                val params = listOfNotNull(
                    (selMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "选 ${selParams(it)}" },
                    ttMetrics.takeIf { it.isNotBlank() }?.let { "T ${ttParams(it)}" },
                    (unMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "套 ${unParams(it)}" }
                ).joinToString("\n")
                // 持仓/成本/现价/盈亏% 来自实仓；振幅% 来自 rangeMap；低吸/高抛合并进「操作」
                val rg = rangeMap[p.stockCode]
                val cur = if (p.currentPrice > 0) p.currentPrice else (rg?.sellHi ?: p.avgBuyPrice)
                val pnlPct = if (p.avgBuyPrice > 0) (cur - p.avgBuyPrice) / p.avgBuyPrice * 100 else 0.0
                val amp = rg?.amp ?: 0.0
                val dirTag = rg?.dir ?: ""
                val tag = listOfNotNull(ttTag0.takeIf { it.isNotEmpty() }, dirTag.takeIf { it.isNotEmpty() }).joinToString("·")
                val opCell = buildOpCell(tag, rg)
                container.addView(overviewRow(name, p.stockCode, listOf(
                    opCell,
                    "${p.quantity}", run {
                        val cc = costMap[p.stockCode]
                        val mc = cc?.first ?: 0.0
                        val tc = cc?.second
                        "现价 ${fmt2(cur)}\n主力 ${if (mc > 0) fmt2(mc) else "—"}\n套牢 ${if (tc != null) fmt2(tc) else "—"}"
                        },
                    "%.2f".format(pnlPct),
                    if (amp > 0) "%.1f".format(amp) else "—",
                    rg?.regime ?: "—",
                    rg?.trigger ?: "—",
                    overlapMap[p.stockCode]?.label ?: "—",
                    fullParamsOf(params, extraMap[p.stockCode]), paramNote(fullParamsOf(params, extraMap[p.stockCode]))
                )))
            }
        }
    }

    private fun overviewHeader(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1"))
            setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        HEAD_COLS.forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 10.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#333333"))
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i]), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
        }
        return row
    }

    /** 账户行：账户名 + 成功率（间隔约2个中文字）；点成功率弹出该账户历史做T记录。刷新已移到顶部「交易日/仅主板」之后。 */
    private fun accountHeader(label: String, positions: List<RealPositionEntity>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FFF3E0")); setPadding(8, 8, 8, 8)
        }
        row.addView(TextView(requireContext()).apply {
            text = label; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
        })
        val rateTv = TextView(requireContext()).apply {
            text = "成功率 —"; textSize = 11f; setTextColor(Color.parseColor("#2E7D32"))
            setPadding(dp(22), 0, 0, 0)   // 与账户名间隔约 2 个中文字
            isClickable = true
        }
        rateTv.setOnClickListener { showAccountHistory(label, positions) }
        row.addView(rateTv)
        lifecycleScope.launch(Dispatchers.IO) {
            val (w, t) = accountWinRate(positions.map { it.stockCode })
            withContext(Dispatchers.Main) {
                rateTv.text = if (t > 0) "成功率 %.0f%%".format(w * 100.0 / t) else "成功率 —"
            }
        }
        return row
    }

    /** 点「成功率」弹出：该账户各持仓的历史做T记录（已配对），并给出胜/总与成功率。 */
    private fun showAccountHistory(label: String, positions: List<RealPositionEntity>) {
        lifecycleScope.launch(Dispatchers.IO) {
            val db = StockDatabase.getInstance(requireContext())
            val lines = ArrayList<String>()
            var win = 0; var total = 0
            for (p in positions) {
                val recs = runCatching { db.tTradeRecordDao().getByCode(p.stockCode, 200) }.getOrDefault(emptyList())
                for (r in recs) {
                    if (r.status != "CLOSED") continue
                    total++; if (r.profit > 0) win++
                    val tt = when (r.tradeType) {
                        "T_BUY" -> "正T买"; "T_SELL" -> "正T卖"
                        "RT_SELL" -> "反T卖"; "RT_BUY" -> "反T买回"
                        else -> r.tradeType
                    }
                    lines.add("%s %s(%s) %s %d股@%.2f → 配对%.2f 盈亏%+.2f(%.2f%%)".format(
                        r.tradeDate, r.stockName, r.stockCode.takeLast(6), tt,
                        r.quantity, r.price, r.pairedPrice, r.profit, r.profitPct))
                }
            }
            val rate = if (total > 0) "%.0f%%".format(win * 100.0 / total) else "—"
            withContext(Dispatchers.Main) {
                val ctx = requireContext()
                val box = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(12), dp(12), dp(12))
                }
                box.addView(TextView(ctx).apply {
                    text = "$label：已配对 $total 笔，盈利 $win 笔，成功率 $rate"
                    textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                    setTextColor(Color.parseColor("#212121")); setPadding(0, 0, 0, dp(8))
                })
                if (lines.isEmpty()) {
                    box.addView(TextView(ctx).apply {
                        text = "（暂无已配对记录）"; textSize = 11f; setTextColor(Color.parseColor("#999999"))
                    })
                } else {
                    lines.take(300).forEach { l ->
                        box.addView(TextView(ctx).apply {
                            text = l; textSize = 10.5f; setTextColor(Color.parseColor("#333333"))
                            setPadding(0, dp(3), 0, dp(3))
                        })
                    }
                }
                val sv = android.widget.ScrollView(ctx).apply { addView(box) }
                android.app.AlertDialog.Builder(ctx)
                    .setTitle("$label · 成功率明细")
                    .setView(sv)
                    .setPositiveButton("关闭", null)
                    .show()
            }
        }
    }

    private fun overviewRow(name: String, code: String, cells: List<String>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(2), dp(7), dp(2), dp(7))
            setBackgroundColor(Color.parseColor("#FFFFFF"))
        }
        // 账户(持仓)：名称 + 代码
        val c0 = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        c0.addView(TextView(requireContext()).apply {
            text = name; textSize = 11f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
        })
        c0.addView(TextView(requireContext()).apply {
            text = code; textSize = 9f; setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0)
        })
        row.addView(c0, LinearLayout.LayoutParams(px(W_DP[0]), LinearLayout.LayoutParams.WRAP_CONTENT))
        // 操作 | 持仓 | 成本 | 现价 | 盈亏% | 振幅% | 死猫跳 | 参数 | 备注
        cells.forEachIndexed { i, t ->
            val tv = TextView(requireContext()).apply {
                text = t; textSize = if (i >= 6) 10f else 10.5f
                val color = when (i) {
                    0 -> 0xFF37474F.toInt()   // 操作
                    else -> 0xFF263238.toInt()
                }
                setTextColor(color)
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), LinearLayout.LayoutParams.WRAP_CONTENT)
            }
            if (i == 8) {   // 「参数」列：点击拷贝全文（删除现价列后参数移到 index 8）
                tv.isClickable = true
                tv.setOnClickListener { copyText("做T参数", t) }
            }
            row.addView(tv)
        }
        return row
    }

    // ── 成功率：该账户持仓票的历史做T记录（CLOSED）盈利占比 ──
    private suspend fun accountWinRate(codes: List<String>): Pair<Int, Int> {
        val db = StockDatabase.getInstance(requireContext())
        var win = 0; var total = 0
        for (c in codes) {
            val recs = runCatching { db.tTradeRecordDao().getByCode(c, 200) }.getOrDefault(emptyList())
            for (r in recs) if (r.status == "CLOSED") { total++; if (r.profit > 0) win++ }
        }
        return Pair(win, total)
    }

    private fun fmt2(v: Double): String = if (v.isNaN()) "-" else "%.2f".format(v)

    /** 参数列 = 原信号参数 + 本地补全参数（换行分隔，供点击拷贝）。 */
    private fun fullParamsOf(base: String, extra: String?): String =
        if (extra.isNullOrBlank()) base else (if (base.isBlank()) extra else base + "\n" + extra)

    /** 点「参数」列 → 拷贝全文到剪贴板。 */
    private fun copyText(label: String, text: String) {
        try {
            val cm = requireContext().getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                    as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText(label, text))
            android.widget.Toast.makeText(requireContext(), "已复制$label", android.widget.Toast.LENGTH_SHORT).show()
        } catch (_: Exception) { }
    }

    /** 备注列：把「参数」列翻译成大白话，方便理解。 */
    private fun paramNote(p: String): String {
        if (p.isBlank()) return "—"
        val out = ArrayList<String>()
        fun v(pat: String): String? = Regex(pat).find(p)?.groupValues?.getOrNull(1)
        v("VWAP≈([\\d.]+)")?.let { out.add("主力均价约$it（低吸参考）") }
        Regex("""BOLL([\d.]+)~([\d.]+)""").find(p)?.let {
            out.add("布林中轨${it.groupValues[1]}~上轨${it.groupValues[2]}（高抛参考）")
        }
        v("ATR([\\d.]+)%")?.let { out.add("日均波动约${it}%，用来算买卖区间") }
        v("量比([\\d.]+)")?.let { out.add("成交量约${it}倍于近期均量") }
        v("J=([\\d.]+)")?.let { j ->
            val jv = j.toDoubleOrNull()
            out.add(if (jv == null) "J=$j" else when {
                jv > 100 -> "J=$j 超买，偏高抛"
                jv < 0 -> "J=$j 超卖，偏低吸"
                else -> "J=$j 中性"
            })
        }
        v("套([\\d.]+)%")?.let { out.add("当前套牢约${it}%") }
        v("成本([\\d.]+)")?.let { out.add("持仓成本$it") }
        v("现([\\d.]+)")?.let { out.add("现价$it") }
        v("MA20=([\\d.]+)")?.let { out.add("20日线$it") }
        v("MA60=([\\d.]+)")?.let { out.add("60日线$it") }
        v("BIAS=([\\d.]+)")?.let { out.add("乖离$it") }
        v("主力([^\\s；、]+)")?.let { out.add("主力$it") }
        // ── 2026-10-14 补全项（本地日K算）──
        v("MACD=([^\\s]+)")?.let { out.add("MACD：$it") }
        v("RSI6=([\\d.]+)")?.let { x ->
            val r = x.toDoubleOrNull()
            out.add(if (r == null) "RSI6=$x" else when {
                r > 80 -> "RSI6=$x 超买"; r < 20 -> "RSI6=$x 超卖"; else -> "RSI6=$x 中性" })
        }
        v("WR10=([\\d.]+)")?.let { x ->
            val w = x.toDoubleOrNull()
            out.add(if (w == null) "威廉WR10=$x" else when {
                w > 80 -> "威廉WR10=$x 超卖（与KDJ同超卖更强）"
                w < 20 -> "威廉WR10=$x 超买"
                else -> "威廉WR10=$x 中性" })
        }
        v("BOLL下=([\\d.]+)")?.let { out.add("布林下轨$it（正T低吸参考）") }
        v("筹码峰≈([\\d.]+)")?.let { out.add("筹码密集区约$it（上方套牢压力参考）") }
        v("换手=([\\d.]+)%")?.let { out.add("换手率${it}%（3%~8%较活跃）") }
        v("成交额=([^\\s]+)")?.let { out.add("成交额$it") }
        v("周线([^\\s]+)")?.let { out.add("周线MACD：$it") }
        if (p.contains("风控:")) out.add("风控：" + p.substringAfter("风控:"))
        if (p.contains("资金连续性=—")) out.add("资金连续性需资金流数据，本机日K算不出")
        // 大盘支撑位（贴近强支撑→低吸可积极；破位→谨慎）
        if (p.contains("大盘")) {
            val seg = p.substringAfter("大盘").substringBefore("\n")
            out.add("大盘$seg（贴近强支撑低吸可积极，破位则谨慎）")
        }
        return if (out.isEmpty()) "—" else out.joinToString("；")
    }

    private fun dp(v: Int): Int = (resources.displayMetrics.density * 0.5f + v).toInt()
    private fun px(dp: Int): Int = (resources.displayMetrics.density * dp + 0.5f).toInt()

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }
}
