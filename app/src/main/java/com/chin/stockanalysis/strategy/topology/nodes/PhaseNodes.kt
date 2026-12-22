package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.backtest.MathIndicators
import com.chin.stockanalysis.strategy.gsp.SectorResonanceEngine
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.StockPool
import com.chin.stockanalysis.strategy.topology.pipelines.StockCheckPipeline
import com.chin.stockanalysis.strategy.topology.pipelines.StockCheckPipeline.Companion.AnalysisMode
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs

/**
 * ## 四相选股链（A 先验 → B 粗筛 → C 打分 → D 否决）的 APK 端节点（2026-11-01）
 *
 * PC 侧是单一事实源：`app/src/main/assets/usecases/phase_*.xml`（5 个层文件）+ `smalltools/_phase_core.py`。
 * 本文件把其中 4 个 module 镜像到 Kotlin，使 APK 能直接跑同一份 XML：
 *
 * | XML 节点 | module | 本文件类 | PC 实现 |
 * |---|---|---|---|
 * | `n_prior` | `phase_prior` | [PhasePriorNode] | `_phase_core.phase_prior` |
 * | `n_screen` | `phase_screen` | [PhaseScreenNode] | `_phase_core.phase_screen` |
 * | `n_score1/2` | `phase_score` | [PhaseScoreNode] | `_phase_core.phase_score`（C1/C2 两段） |
 * | `n_veto` | `phase_veto` | [PhaseVetoNode] | `_phase_core.phase_veto` |
 *
 * 设计口径（与 PC 完全一致，不要自行发挥）：
 * 1. **A 相不筛票**：只出 regime / 仓位上限 / 板块排名，候选集完全不碰；
 * 2. **只改排序不删票**：板块系数、经验因子都只乘分，真正剔除只留给 D 相那几条硬规则；
 * 3. **层间传参靠 stageOutputs**：`n_prior` / `phase_feats` / `phase_hard` 跨 pipeline 共享，
 *    不靠 XML 连边（5 个层是 5 条独立 pipeline）。
 *
 * ⚠️ 与 PC 的两处已知近似（有注释标注，改 PC 时要一起看）：
 *   · 筹码获利盘用「近 120 日 close 占比」近似 `_chip_dist` 的真实成本分布；
 *   · 板块 relScore 的 leadShare 项按扩散类型回代（Kotlin 的 `classifyDiffusion` 不回 leadShare）。
 */
private const val PHASE_TAG = "PhaseNodes"

/** 统一的取 K 线入口（各节点共用，避免重复代码） */
private suspend fun readBars(
    context: PipelineContext,
    code: String,
    limit: Int
): List<PhaseAlgo.Bar> {
    if (code.length != 6 || !code.all { it.isDigit() }) return emptyList()
    return try {
        val list: List<DailySnapshotEntity> = StockDatabase.getInstance(context.androidContext)
            .dailySnapshotDao().getByCode(code, limit)
        PhaseAlgo.barsOf(list)
    } catch (e: Exception) {
        Log.w(PHASE_TAG, "读取日线失败 $code: ${e.message}")
        emptyList()
    }
}

/** 取原始日线实体（供 `StockCheckPipeline.analyzeSnaps` 复用三态六项严选，对齐 PC `analyze_snaps`）。 */
private suspend fun readSnaps(
    context: PipelineContext,
    code: String,
    limit: Int
    ): List<DailySnapshotEntity> {
    if (code.length != 6 || !code.all { it.isDigit() }) return emptyList()
    return try {
        // DAO 是 ORDER BY date DESC，analyzeSnaps 需要「最后一根=最新」的升序序列，
        // 且必须裁掉 asof 之后的数据（与 PC `_phase_core.phase_score` 的 `<= ctx.asof` 一致）。
        val asof = context.tradeDate ?: ""
        StockDatabase.getInstance(context.androidContext).dailySnapshotDao().getByCode(code, limit)
            .sortedBy { it.date }
            .filter { asof.isBlank() || it.date <= asof }
    } catch (e: Exception) {
        Log.w(PHASE_TAG, "读取日线失败 $code: ${e.message}")
        emptyList()
    }
}

/**
 * 构造「纯六项严选」的 [StockCheckPipeline]（mode 恒 CONVERGENCE，参数对齐 PC `backtest_guangmo.PARAMS`）。
 *
 * 注意：**不能用** `shortTermParams`（它 mode=TREND_FOLLOW）——PC 端四相 `phase_score` 调的是
 * `backtest_guangmo.analyze_snaps`，那是纯均线粘合口径，短线也走粘合（不趋势跟随）。
 * 也不套 `BacktestParamsLoader.applySelectOverrides`（PC 用硬编码 PARAMS，不套拟合覆盖）。
 */
private fun buildCheckPipeline(period: String, marketTrend: String?): StockCheckPipeline {
    val mode = AnalysisMode.CONVERGENCE
    return when (period) {
        "mid" -> StockCheckPipeline(
            convergenceThreshold = 2.5, useMA60 = true, convergenceDurationDays = 15,
            minDrawdownPct = 15.0, requireMA60Rising = true, requireAboveAllMAs = true,
            allowLowAmbush = true, moderateVolumeLower = 1.2, moderateVolumeUpper = 1.8,
            lookbackDays = 120, minPassCount = 6, requireThreeDayConfirm = true,
            marketTrend = marketTrend, mode = mode
        )
        "long" -> StockCheckPipeline(
            convergenceThreshold = 2.5, useMA60 = true, convergenceDurationDays = 20,
            minDrawdownPct = 10.0, requireMA60Rising = true, maRisingDays = 10,
            requireMA250Rising = true, useMA250InBullish = true, requireAboveYearLine = true,
            requireVolumeShrink = true, volumeShrinkRatio = 0.7, lookbackDays = 250,
            minPassCount = 6, requireThreeDayConfirm = true, allowLowAmbush = true,
            marketTrend = marketTrend, mode = mode
        )
        else -> StockCheckPipeline(
            convergenceThreshold = 3.0, useMA60 = true, convergenceDurationDays = 10,
            volumeBreakoutRatio = 1.5, minChangePct = 3.0, requireChangePct = true,
            minDrawdownPct = 20.0, requireAboveAllMAs = true, lookbackDays = 60,
            minPassCount = 6, requireThreeDayConfirm = true, allowQuietRise = true,
            quietVolumeRatio = 1.0, allowStableDip = true, marketTrend = marketTrend, mode = mode
        )
    }
}

/**
 * 六项严选的方向参数（对齐 PC `_phase_core.phase_score` 的 `_adir`）：
 * 中长线按 A 相 regime 映射（强势→BULLISH / 跌透→BEARISH），中线再按上证 MA 空头排列 +
 * 科创50 趋势 + 大盘位置/涨跌细分；短线恒 OSCILLATION（不放宽不收紧，靠动量不靠左侧严选）。
 */
private suspend fun resolveAnalyzeDirection(
    context: PipelineContext,
    period: String,
    prior: JSONObject,
    code: String = ""
): String {
    if (period != "mid" && period != "long") return "OSCILLATION"
    val regime = prior.optString("regime", "")
    val dir0 = when (regime) {
        "强势" -> "BULLISH"
        "跌透" -> "BEARISH"
        else -> null
    }
    if (dir0 != null) return dir0
    // 中线细分：上证 MA5<10<20 空头排列 + 板块指数标签 + 大盘 20 日涨跌 + 60 日位置
    var maBear = false
    val bench = readBars(context, "sh000001", 40)
    if (bench.size >= 20) {
        val bcl = bench.map { it.close }
        val m5 = bcl.takeLast(5).average()
        val m10 = bcl.takeLast(10).average()
        val m20 = bcl.takeLast(20).average()
        maBear = m5 < m10 && m10 < m20
    }
    // 2026-11-18：按板块选指数（镜像 PC _phase_core）：
    // 科创板(sh688/689)→科创50；创业板(sz300/301)→创业板指(sz399006)；主板→平(只看上证均线)
    val boardLabel = when {
        code.startsWith("sh688") || code.startsWith("sh689") ->
            prior.optJSONObject("kc")?.optString("label", "平") ?: "平"
        code.startsWith("sz300") || code.startsWith("sz301") ->
            prior.optJSONObject("cyb")?.optString("label", "平") ?: "平"
        else -> "平"
    }
    val p60 = prior.optDouble("pos60Index", 50.0)
    val c20 = prior.optDouble("chg20", 0.0)
    return when {
        maBear || boardLabel == "下" || c20 < -3.0 || p60 <= 30.0 -> "BEARISH"
        (boardLabel == "上" && c20 > 0.0) || c20 > 3.0 || p60 >= 70.0 -> "BULLISH"
        else -> "OSCILLATION"
    }
}

/** code(6位) → 名称。一次 `getByDate` 全市场查询，比逐只查 name 便宜得多。 */
private suspend fun loadNameMap(context: PipelineContext): Map<String, String> {
    val out = HashMap<String, String>()
    try {
        for (e in StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
            .getByDate(context.tradeDate)) {
            val c = e.code.takeLast(6)
            if (c.length == 6 && c.all { it.isDigit() }) out[c] = e.name ?: ""
        }
    } catch (e: Exception) {
        Log.w(PHASE_TAG, "读取名称映射失败: ${e.message}")
    }
    return out
}

/**
 * ## A 相 · 先验（`phase_prior`）
 *
 * 只产出参数：大盘三态 regime / 仓位上限 / 板块 GSP 排名 + 龙头启动分。**不筛票**。
 *
 * 数据来源：
 *   · 大盘 = `daily_snapshot` 的 `sh000001`（缺则 `sh000300`）
 *   · 板块成分 = `sector_stocks` 表（code → 板块名）
 *   · 板块结构 = `SectorResonanceEngine.analyze`（GSP 热核扩散，与 PC `_gsp_diffusion` 同源）
 *   · 龙头启动 = [PhaseAlgo.judgeLaunch]（纯 close，20 日动量 + 超额）
 *
 * 性能：单板块要跑 40×40 邻接 + 切比雪夫扩散，故只对「候选所在板块」算，
 * 且带 [MAX_GSP_MS] 预算——超预算的板块退化为「只有龙头启动、无 GSP 状态」，
 * 不会因为慢而整条链超时（DAG 单节点默认 60s）。
 */
class PhasePriorNode(
    private val maxBoards: Int = 12,
    private val maxStocks: Int = 30
) : BaseNode<Any, JSONObject>("phase_prior", "A相·先验(大盘+板块启动)", NodeType.FACTOR_COMPUTE) {

    companion object {
        private const val BENCH_BARS = 200
        private const val MIN_MEMBER_BARS = 120
        /** GSP 总预算（ms）：超出后剩余板块只算龙头启动 */
        private const val MAX_GSP_MS = 25_000L
        /** 每个板块最多读多少只成员的日线（读太多纯浪费，PC 默认 40） */
        private const val MAX_BOARD_MEMBERS = 40

        /** 9 个 usecase 声明的三态 → 绝对标签（对应 `_phase_core._STAKE_ALIAS`） */
        private val STAKE_ALIAS = mapOf(
            "bullish" to "强势", "oscillation" to "中线", "bearish" to "跌透"
        )
        private val STAKE = mapOf(
            "跌透" to (0.05 to "跌透：只做超跌反弹，小仓位"),
            "中线" to (0.10 to "中线：常规仓位"),
            "强势" to (0.15 to "强势：可加仓，但贴新高不追")
        )
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val dao = StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
        val bench = readBars(context, "sh000001", BENCH_BARS)
            .ifEmpty { readBars(context, "sh000300", BENCH_BARS) }
        if (bench.size < 60) {
            context.log(nodeId, "⚠ 指数日线不足 60 根（sh000001/sh000300），A 相降级为中线")
        }
        val st = PhaseAlgo.state3(bench)
        val benchCloses = bench.map { it.close }
        val benchDates = bench.map { it.date }

        // ── 本轮候选（只用于「优先覆盖候选所在板块」，不影响候选集本身）──
        val poolCodes: List<String> = run {
            val pool = context.stageOutputs["n_pool"] as? StockPool
            if (pool != null && pool.stocks.isNotEmpty()) {
                pool.stocks.mapNotNull { it.code }
            } else {
                try {
                    dao.getByDate(context.tradeDate).map { it.code }
                } catch (e: Exception) {
                    Log.w(PHASE_TAG, "读取当日全市场失败: ${e.message}")
                    emptyList()
                }
            }
        }

        // ── 板块 → 成员 ──
        val codeToSector = HashMap<String, String>()
        val sectorMembers = LinkedHashMap<String, MutableList<String>>()
        try {
            val pairs = StockDatabase.getInstance(context.androidContext)
                .sectorStockDao().getAllStockSectorPairs()
            for (p in pairs) {
                val c = bare(p.stock_code)
                if (c.isBlank()) continue
                codeToSector[c] = p.sector_name
                sectorMembers.getOrPut(p.sector_name) { ArrayList() }.add(c)
            }
        } catch (e: Exception) {
            Log.w(PHASE_TAG, "读取板块成分失败: ${e.message}")
        }

        val poolSet = poolCodes.map { bare(it) }.toHashSet()
        val picked = sectorMembers.entries
            .filter { it.value.size >= PhaseAlgo.MIN_MEMBERS }
            .sortedWith(compareByDescending<Map.Entry<String, MutableList<String>>> {
                it.value.count { c -> c in poolSet }
            }.thenByDescending { it.value.size })
            .take(maxBoards)

        val boards = JSONObject()
        val scores = LinkedHashMap<String, Double>()
        val gspBudgetEnd = System.currentTimeMillis() + MAX_GSP_MS

        for ((sector, members) in picked) {
            val useCodes = members.take(minOf(maxStocks, MAX_BOARD_MEMBERS))
            val memberBars = ArrayList<Triple<String, String, List<PhaseAlgo.Bar>>>(useCodes.size)
            for (code in useCodes) {
                // 一次查询同时拿 K 线与名称（此前多查一次 name，360 只成员白多 360 次查询）
                val ent: List<DailySnapshotEntity> = try {
                    dao.getByCode(code, MIN_MEMBER_BARS)
                } catch (e: Exception) {
                    continue
                }
                if (ent.size < 62) continue
                val bars = PhaseAlgo.barsOf(ent)
                val nm = ent.last().name
                memberBars.add(Triple(code, if (nm.isBlank()) code else nm, bars))
            }
            if (memberBars.size < PhaseAlgo.MIN_MEMBERS) continue

            val launch = PhaseAlgo.judgeLaunch(
                memberBars.map { PhaseAlgo.Member(it.first, it.second, it.third.map { b -> b.close }) },
                benchCloses
            )

            var state: String? = null
            var breadth = 0.0
            var tau = 0.0
            var diffusion: String? = null
            var leaderCode: String? = null
            var rel: Double
            if (System.currentTimeMillis() < gspBudgetEnd) {
                try {
                    val stocks = memberBars.map {
                        SectorResonanceEngine.Stock(
                            code = it.first,
                            name = it.second,
                            close = it.third.map { b -> b.close }.toDoubleArray(),
                            marketCap = it.third.lastOrNull()?.marketCap ?: 0.0
                        )
                    }
                    val r = SectorResonanceEngine.analyze(
                        boardCode = sector, boardName = sector, stocks = stocks,
                        benchmarkClose = benchCloses.toDoubleArray(),
                        dates = benchDates, leaderMode = 1
                    )
                    if (r != null) {
                        state = r.state.label
                        breadth = r.breadth
                        tau = r.tau
                        diffusion = r.diffusion?.name
                        leaderCode = r.leaderCode
                    }
                } catch (e: Exception) {
                    Log.w(PHASE_TAG, "GSP 分析失败 $sector: ${e.message}")
                }
            } else {
                context.log(nodeId, "⏱ GSP 预算用尽，$sector 退化为「只有龙头启动」")
            }
            // 近似点：Kotlin classifyDiffusion 不回 leadShare，由 relScore 内部按扩散类型回代
            rel = PhaseAlgo.relScore(breadth, tau, diffusion, true)

            boards.put(sector, JSONObject()
                .put("state", state ?: "")
                .put("breadth", PhaseAlgo.round(breadth, 3))
                .put("tau", PhaseAlgo.round(tau, 2))
                .put("diffusion", diffusion ?: "")
                .put("leaderCode", leaderCode ?: "")
                .put("relScore", rel)
                .put("nMembers", memberBars.size)
                .put("launch", launch?.let {
                    JSONObject()
                        .put("leaderMom", it.leaderMom)
                        .put("groupMom", it.groupMom)
                        .put("excess", it.excess)
                        .put("launched", it.launched)
                        .put("score", it.score)
                } ?: JSONObject()))
            scores[sector] = rel
        }

        // relRank：1 = 最强，0 = 最弱（对应 `_phase_core._board_snapshot` 的归一化）
        val ordered = scores.entries.sortedByDescending { it.value }
        val nBoard = ordered.size
        ordered.forEachIndexed { i, e ->
            val rank = if (nBoard > 1) 1.0 - i.toDouble() / (nBoard - 1) else 0.5
            boards.optJSONObject(e.key)?.put("relRank", PhaseAlgo.round(rank, 4))
        }

        // ── 科创50 趋势 + 顶层轮次闸门（2026-11-01：大盘 × 科创50，决定这一轮开不开仓）──
        val kcBars = readBars(context, "sh000688", BENCH_BARS)
        val kc = if (kcBars.isNotEmpty()) PhaseAlgo.trend3(kcBars)
        else PhaseAlgo.Trend("平", 0.0, 50.0, null, null, "科创50 数据缺失，按平处理")
        // 三指数(深成/创业)共振：与 PC `_market_env.index_resonance` 对齐
        val szBars = readBars(context, "sz399001", BENCH_BARS)
        val cyBars = readBars(context, "sz399006", BENCH_BARS)
        // 2026-11-18：创业板指趋势（创业板票 sz300/301 方向看它，不看科创50）
        val cyb = if (cyBars.isNotEmpty()) PhaseAlgo.trend3(cyBars)
        else PhaseAlgo.Trend("平", 0.0, 50.0, null, null, "创业板指 数据缺失，按平处理")
        val reso = PhaseAlgo.indexResonance(bench, szBars, cyBars)
        val gateMode = context.config.gateMode.ifBlank { "stock" }
        val gate = PhaseAlgo.gateOf(st.label, kc.label, gateMode, st.chg5, reso)

        // ── 仓位上限：stake 声明值优先，否则用实测 regime（对应 PC 的 declared/regime 双写）；
        //    再乘闸门系数：闸门不放行 → 0（整轮空仓） ──
        val regime = st.label
        val declared = STAKE_ALIAS[context.config.stake.trim().lowercase()] ?: regime
        val capPair = STAKE[declared] ?: STAKE.getValue("中线")
        val positionCap = if (gate.allow) PhaseAlgo.round(capPair.first * gate.capScale, 4) else 0.0

        val stateDist = JSONObject()
        for (i in 0 until boards.length()) {
            val name = boards.names()?.optString(i) ?: continue
            val s = boards.optJSONObject(name)?.optString("state") ?: ""
            if (s.isNotBlank()) stateDist.put(s, stateDist.optInt(s) + 1)
        }

        val out = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("regime", regime)
            .put("regimeDeclared", declared)
            .put("stakeMismatch", declared != regime)
            .put("regimeNote", st.note)
            .put("pos60Index", st.pos60)
            .put("chg5", st.chg5)
            .put("chg20", st.chg20)
            .put("kc", JSONObject()
                .put("label", kc.label)
                .put("chg20", kc.chg20)
                .put("pos60", kc.pos60)
                .put("note", kc.note))
            .put("cyb", JSONObject()
                .put("label", cyb.label)
                .put("chg20", cyb.chg20)
                .put("pos60", cyb.pos60)
                .put("note", cyb.note))
            .put("gate", JSONObject()
                .put("allow", gate.allow)
                .put("mode", gate.mode)
                .put("level", gate.level)
                .put("capScale", gate.capScale)
                .put("reason", gate.reason))
            .put("positionCap", positionCap)
            .put("stakeNote", capPair.second)
            .put("nBoards", boards.length())
            .put("boards", boards)
            .put("stateDist", stateDist)
            .put("nPool", poolCodes.size)
        context.stageOutputs[nodeId] = out
        context.log(
            nodeId,
            "A相 大盘=$regime 科创50=${kc.label} → 闸门[${gate.mode}] " +
                "${if (gate.allow) "放行" else "空仓"}·${gate.level}" +
                "（仓位上限 $positionCap）板块 ${boards.length()} 个 状态 $stateDist"
        )
        return out
    }

    private fun bare(code: String): String {
        val s = code.trim()
        if (s.length >= 6) {
            val tail = s.substring(s.length - 6)
            if (tail.all { it.isDigit() }) return tail
        }
        return ""
    }
}

/**
 * ## B 相 · 粗筛（`phase_screen`）
 *
 * 只看便宜特征、**只砍「不可能」，不砍方向**：ST / 价格 / 数据不足 / 停牌 / 20 日深跌。
 * 输出高召回候选（约 220~260 只）给 C 相。
 *
 * 两段式（为了在手机上不超时）：
 *   1. `getByDate(tradeDate)` 一次拿到全市场当日快照 → 先做 ST/价格/成交量过滤（便宜）；
 *   2. 只对通过者逐只读 [PhaseAlgo.Tune.minBars] 根日线算「bar 数 / 20 日跌幅」。
 */
class PhaseScreenNode(
    private val minPrice: Double = 2.0,
    private val period: String = ""
) : BaseNode<Any, JSONObject>("phase_screen", "B相·横截面粗筛", NodeType.FILTER) {

    companion object {
        /** 单轮最多扫多少只（控制耗时；全市场约 700 只） */
        private const val MAX_SCAN = 900
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val cfgPeriod = period.ifBlank { context.config.period }
        val tune = PhaseAlgo.tune(cfgPeriod)
        val dao = StockDatabase.getInstance(context.androidContext).dailySnapshotDao()

        // ① 当日全市场快照（一次查询）
        val today = try {
            dao.getByDate(context.tradeDate)
        } catch (e: Exception) {
            Log.w(PHASE_TAG, "B相读取当日快照失败: ${e.message}")
            emptyList()
        }
        // ★ 2026-11-01 用户口径：系统里「只选主板」开关**默认打开**
        //   （StrategyDataFeed.DataFeedConfig.onlyMainBoard=true / _pool_filters.MAIN_BOARD_ONLY=1），
        //   四相 B 相此前没接 → 实测回测/线上 top1 43/43 全是双创，与三态 26/26 全主板不一致。
        //   这里与 PC `_phase_core.phase_screen` 完全同口径：排除 300/301/688/689/北交/ETF。
        val source: List<String> = run {
            val pool = context.stageOutputs["n_pool"] as? StockPool
            if (pool != null && pool.stocks.isNotEmpty()) {
                pool.stocks.mapNotNull { it.code }
            } else {
                today.map { it.code }
            }
        }.filter { isMainBoard(it) }.take(MAX_SCAN)

        val byCode = HashMap<String, DailySnapshotEntity>()
        for (e in today) byCode[e.code] = e
        for (e in today) if (e.code.length > 6) byCode[e.code.takeLast(6)] = e

        val dropped = JSONObject()
            .put("st", 0).put("price", 0).put("bars", 0).put("drop", 0).put("halt", 0)
            .put("nodata", 0).put("board", 0)
        fun bump(k: String) = dropped.put(k, dropped.optInt(k) + 1)

        val rows = JSONArray()
        val codes = ArrayList<String>()
        for (full in source) {
            val code = bareCode(full)
            if (code.isBlank()) continue
            val snap = byCode[code] ?: byCode[full]
            if (snap == null) {
                bump("nodata")
                continue
            }
            val name = snap.name ?: ""
            if (name.uppercase().contains("ST") || name.contains("退")) {
                bump("st")
                continue
            }
            if (snap.close <= 0 || snap.close < minPrice) {
                bump("price")
                continue
            }
            if (snap.volume <= 0) {
                bump("halt")
                continue
            }
            val bars = readBars(context, code, tune.minBars)
            if (bars.size < tune.minBars) {
                bump("bars")
                continue
            }
            val cl = bars.map { it.close }
            if (PhaseAlgo.chg(cl, 20) < -abs(tune.maxDrop20)) {
                bump("drop")
                continue
            }
            codes.add(code)
            rows.put(JSONObject().put("code", code).put("name", name).put("close", snap.close))
            if (codes.size >= tune.screenMaxOut) break
        }

        val out = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("n", codes.size)
            .put("n_input", source.size)
            .put("period", cfgPeriod.ifBlank { "short" })
            .put("codes", JSONArray(codes))
            .put("rows", rows)
            .put("dropped", dropped)
            .put("note", "高召回粗筛：只砍不可能，不砍方向")
        context.stageOutputs[nodeId] = out
        context.recordStockFlow(
            nodeId = nodeId, nodeName = nodeName,
            inputCount = source.size, outputCount = codes.size,
            filterCount = source.size - codes.size,
            filterReason = "ST/价格/数据不足/停牌/深跌 $dropped",
            inputCodes = source.take(5).map { bareCode(it) },
            outputCodes = codes.take(5)
        )
        context.log(nodeId, "B相 粗筛 ${source.size} -> ${codes.size} $dropped")
        return out
    }

    /** 主板判定：全码走 [MainBoardFilterNode] 前缀表，裸码按号段判（口径与 PC 一致）。 */
    private fun isMainBoard(code: String): Boolean {
        // 2026-12-13：统一走节点主板闸（内部 = BoardUtils + ETF 前缀排除）
        return MainBoardFilterNode.isMainBoardStock(code.trim())
    }

    private fun bareCode(code: String): String {
        val s = code.trim()
        if (s.length >= 6) {
            val tail = s.takeLast(6)
            if (tail.all { it.isDigit() }) return tail
        }
        return ""
    }
}

/**
 * ## C 相 · 打分（`phase_score`）
 *
 * 拆两段跑（贵因子不能在 700 只全池上跑）：
 *   · `stage=c1`：5 个便宜技术特征 + 截断 top-M（短 60 / 中 80 / 长 100，走周期档位）
 *   · `stage=c2`：只对这 M 只加经验因子（主力/控盘/筹码/振幅）+ 板块启动系数
 *
 * 打分公式与 `_phase_core.phase_score` 逐项对齐（权重 W_MOM5/W_POS/W_AMP/W_VOLR/W_BOARD/W_DIFF/P_HIGH）。
 *
 * 副作用（D 相消费）：`stageOutputs["phase_feats"]`（逐票特征）与
 * `stageOutputs["phase_hard"]`（高位放量滞涨硬剔除名单）。
 */
class PhaseScoreNode(
    private val stage: String = "all",
    private val srcNode: String = "",
    private val priorNode: String = "n_prior",
    private val useFactors: Boolean = true,
    private val factorOff: Set<String> = emptySet(),
    private val wLaunchCfg: Double? = null,
    private val wGspCfg: Double? = null,
    private val expScaleCfg: Double? = null,
    private val launchSignCfg: Double? = null,
    private val maxOutCfg: Int? = null,
    private val periodCfg: String = "",
    /** C2 入选分下限（null = 走周期档位 minScore） */
    private val minScoreCfg: Double? = null,
    /** C2 入选线按池内分位取前 K%（null = 走周期档位 scorePct，0.7=保留前 30%） */
    private val scorePctCfg: Double? = null,
    /** C1 基础分是否复用三态六项严选 `analyzeSnaps`（对应 PC `_use_analyze`，默认开） */
    private val useAnalyze: Boolean = true,
    /** 右侧动量项权重（对应 PC `PHASE_MOM_W`，默认 10） */
    private val momentumW: Double = 10.0
) : BaseNode<Any, JSONObject>("phase_score", "C相·打分(C1技术/C2经验+板块)", NodeType.FACTOR_COMPUTE) {

    companion object {
        // 与 `_phase_core` 完全一致的权重，改那边要同步改这里
        const val W_MOM5 = 8.0
        const val W_POS = 10.0
        const val W_AMP = 6.0
        const val W_VOLR = 5.0
        const val W_BOARD = 12.0
        const val W_DIFF = 6.0
        const val P_HIGH = 10.0
        private const val WINDOW = 160
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val period = (periodCfg.ifBlank { context.config.period }).ifBlank { "short" }.lowercase()
        val tune = PhaseAlgo.tune(period)
        val def = PhaseAlgo.PERIOD_DEF[period] ?: PhaseAlgo.PERIOD_DEF.getValue("mid")
        val expScale = expScaleCfg ?: def.first
        val launchSign = launchSignCfg ?: def.second
        val wLaunch = wLaunchCfg ?: def.third
        val wGsp = wGspCfg ?: 1.0

        val prior = (context.stageOutputs[priorNode] as? JSONObject) ?: JSONObject()
        val boards = prior.optJSONObject("boards") ?: JSONObject()
        val codeToSector = sectorMap(context)

        // 2026-11-06 P0: 与 PC _phase_core.phase_score 对齐，C1/C2 基础分改走三态六项严选。
        // 此前 useAnalyze 参数已声明但从未接线，两端四相打分口径不一致。
        // 2026-11-18：方向按票选（科创→kc / 创业→cyb / 主板→上证），故预建 3 个方向的 pipeline，
        // 循环内按票 code 选对应方向（避免每票重建）。不使用 analyze 时全部走 OSCILLATION。
        // 2026-11-18 性能优化：方向判定预计算成 3 档（科创/创业/主板），循环内纯查表，
        // 避免 mid/long+中线 时每票重复 readBars("sh000001")（2000票=2000次DB查询）。
        val dirByBoard = if (useAnalyze && (period == "mid" || period == "long")) {
            mapOf(
                "kc" to resolveAnalyzeDirection(context, period, prior, "sh688000"),
                "cyb" to resolveAnalyzeDirection(context, period, prior, "sz300000"),
                "main" to resolveAnalyzeDirection(context, period, prior, "")
            )
        } else if (useAnalyze) {
            mapOf("kc" to "OSCILLATION", "cyb" to "OSCILLATION", "main" to "OSCILLATION")
        } else emptyMap()
        val dirSet = dirByBoard.values.toSet().ifEmpty { setOf("OSCILLATION") }
        val pipeMap = if (useAnalyze) dirSet.associateWith { d ->
            runCatching { buildCheckPipeline(period, d) }.getOrNull()
        } else emptyMap()
        @Suppress("UNCHECKED_CAST")
        val defensiveCodes: Set<String> = runCatching {
            context.stageOutputs["defensive_codes"] as? Set<String> ?: emptySet()
        }.getOrDefault(emptySet())

        val pool = extractPairs(context, input)
        val maxOut = maxOutCfg ?: if (stage == "c1") tune.c1MaxOut else 0
        // C2 入选分下限：C1 是粗筛段不过滤（否则截断前就把池子砍没了）
        val minScore = minScoreCfg ?: tune.minScore
        // 池内分位（2026-11-02）：绝对分标尺会随基础分口径漂移，分位线不随口径漂移
        val scorePct = scorePctCfg ?: tune.scorePct

        val featsOut = JSONObject()
        val hardArr = JSONArray()
        val scored = ArrayList<Pair<String, Double>>()
        val meta = HashMap<String, JSONObject>()
        val names = loadNameMap(context)
        var nExpHard = 0

        // 2026-11-29 长线价值豁免（镜像 PC `_phase_core._relax_value_keep`）：
        // 过了「高息×周期×分红融资比」价值闸的票集合。PC 闸在 C 相首位输出到
        // stageOutputs["long_value_gate"]，APK 同一节点同一 stage key → 同口径。
        val valueCodes: Set<String> = runCatching {
            val g = context.stageOutputs["long_value_gate"]
            val out = HashSet<String>()
            when (g) {
                is JSONObject -> {
                    g.optJSONArray("codes")?.let { arr ->
                        for (i in 0 until arr.length()) out.add(arr.optString(i).takeLast(6))
                    }
                }
                is List<*> -> for (it in g) {
                    when (it) {
                        is Pair<*, *> -> out.add((it.first?.toString() ?: "").takeLast(6))
                        is String -> out.add(it.takeLast(6))
                        is Map<*, *> -> out.add((it["code"]?.toString() ?: "").takeLast(6))
                    }
                }
            }
            out.filter { it.length == 6 }.toSet()
        }.getOrDefault(emptySet())
        val relaxValue = valueCodes.isNotEmpty() && period == "long"

        for ((code, _) in pool) {
            val bars = readBars(context, code, WINDOW)
            if (bars.size < 60) continue
            val cl = bars.map { it.close }
            val pos = PhaseAlgo.pos60(cl)
            val amp = PhaseAlgo.amp20(bars)
            val vr = PhaseAlgo.volr(bars)
            val m5 = PhaseAlgo.chg(cl, 5)
            val ma5 = PhaseAlgo.ma(cl, 5) ?: 0.0
            val ma10 = PhaseAlgo.ma(cl, 10) ?: 0.0
            val ma20 = PhaseAlgo.ma(cl, 20) ?: 0.0
            val c20 = PhaseAlgo.chg(cl, 20)
            val c1 = PhaseAlgo.chg(cl, 1)

            var s = 50.0
            var usedAnalyze = false
            var analyzeKeep = true
            val checkPipe = if (useAnalyze) {
                // 纯查表：按板块取预计算的方向（不重复读指数日线）
                val board = when {
                    code.startsWith("sh688") || code.startsWith("sh689") -> "kc"
                    code.startsWith("sz300") || code.startsWith("sz301") -> "cyb"
                    else -> "main"
                }
                pipeMap[dirByBoard[board]] ?: pipeMap["OSCILLATION"]
            } else null
            if (checkPipe != null) {
                try {
                    val bare = code.takeLast(6)
                    val snaps = readSnaps(context, bare, 260)
                    if (snaps.size >= 60) {
                        val r = checkPipe.analyzeSnaps(snaps, null)
                        val isMidLong = period == "mid" || period == "long"
                        val sAn = if (isMidLong) r.passCount * 6.0 else 0.0
                        val valueKeep = relaxValue && code.takeLast(6) in valueCodes
                        // 2026-11-18：熊市超跌豁免的板块指数按票选（创业→cyb / 科创→kc）
                        val boardBear = when {
                            code.startsWith("sh688") || code.startsWith("sh689") ->
                                (prior.optJSONObject("kc")?.optString("label", "") ?: "") == "下"
                            code.startsWith("sz300") || code.startsWith("sz301") ->
                                (prior.optJSONObject("cyb")?.optString("label", "") ?: "") == "下"
                            else -> false
                        }
                        val bearOversold =
                            (prior.optString("regime", "") == "跌透" || boardBear) &&
                                (-m5 >= 8.0) && (pos <= 20.0)
                        usedAnalyze = true
                        when {
                            isMidLong && bare in defensiveCodes && !r.passed -> s = maxOf(sAn, 30.0)
                            isMidLong && bearOversold && !r.passed -> s = maxOf(sAn, 35.0)
                            // 2026-11-29 长线价值豁免（镜像 PC `_phase_core._relax_value_keep`）：
                            // 过了「高息×周期×分红融资比」价值闸的长线票，不过六项严选时
                            // 降权保留而不是淘汰 —— 六项严选是短线入场条件，周期低位股必然不过。
                            isMidLong && !r.passed && valueKeep -> s = maxOf(sAn, 20.0)
                            isMidLong && !r.passed -> analyzeKeep = false
                            else -> s = if (r.passed) sAn else sAn * 0.75
                        }
                        if (analyzeKeep && momentumW != 0.0) {
                            val hi = cl.takeLast(60).maxOrNull() ?: cl.last()
                            val dist = if (hi > 0.0) (cl.last() / hi - 1.0) * 100.0 else -15.0
                            val mom = 0.45 * minOf(1.0, maxOf(-1.0, c20 / 20.0)) +
                                0.35 * minOf(1.0, maxOf(0.0, (dist + 15.0) / 15.0)) +
                                0.20 * minOf(1.0, maxOf(0.0, vr - 1.0))
                            s += momentumW * mom
                        }
                    }
                } catch (e: Exception) {
                    Log.w(PHASE_TAG, "analyzeSnaps 失败 " + code + ": " + (e.message ?: ""))
                    usedAnalyze = false
                }
            }
            if (usedAnalyze && !analyzeKeep) continue
            if (!usedAnalyze) {
                s += W_MOM5 * minOf(1.5, maxOf(-1.0, m5 / 5.0))
                s += W_POS * (1.0 - abs(pos - 55.0) / 55.0)
                s += W_AMP * (if (amp in 2.0..6.0) 1.0 else if (amp < 2.0) 0.4 else 0.55)
                s += W_VOLR * (if (vr >= 1.0 && vr <= 2.5) 1.0 else if (vr < 1.0) 0.30 else 0.20)
            }

            val sector = codeToSector[code] ?: ""
            val b = boards.optJSONObject(sector) ?: JSONObject()
            val relRank = if (b.has("relRank")) b.optDouble("relRank", 0.5) else 0.5
            s += W_BOARD * (relRank - 0.5) * 2.0
            s -= P_HIGH * maxOf(0.0, pos - 90.0) / 10.0

            var exp = PhaseAlgo.Exp(0.0, false, emptyList(), emptyMap())
            var coef = 1.0
            if (stage != "c1") {
                if (useFactors) {
                    val mv = bars.lastOrNull()?.marketCap?.let { if (it > 0) it / 1e8 else null }
                    exp = try {
                        PhaseAlgo.expFactors(bars, off = factorOff, marketCapYi = mv, period = period)
                    } catch (e: Exception) {
                        PhaseAlgo.Exp(0.0, false, emptyList(), emptyMap())
                    }
                    s += exp.delta * expScale
                    if (exp.hard) {
                        nExpHard++
                        hardArr.put(JSONArray().put(code).put("high_dump_stall"))
                    }
                }
                val launchObj = b.optJSONObject("launch")
                val launch = if (launchObj != null && launchObj.length() > 0) {
                    PhaseAlgo.Launch(
                        leaderMom = launchObj.optDouble("leaderMom", 0.0),
                        groupMom = launchObj.optDouble("groupMom", 0.0),
                        benchMom = launchObj.optDouble("benchMom", 0.0),
                        excess = launchObj.optDouble("excess", 0.0),
                        launched = launchObj.optBoolean("launched", false),
                        score = launchObj.optDouble("score", 0.5),
                        nMembers = 0, leaderCodes = emptyList()
                    )
                } else null
                val gspState = b.optString("state").ifBlank { null }
                coef = try {
                    PhaseAlgo.boardCoef(
                        launch = launch, relRank = null,
                        gspState = if (wGsp != 0.0) gspState else null,
                        wLaunch = wLaunch, sign = launchSign
                    )
                } catch (e: Exception) {
                    1.0
                }
                s *= coef
            }

            // 2026-11-03 熊市超跌反弹 bias（镜像 PC `_phase_core.phase_score` 的 `_bear_bias`）：
            //   科创50空头/大盘跌透时，深跌超跌票加分、仍高位上涨票减分，把候选拉到超跌侧。
            //   数据 `_bear_rebound_bt`/`_bear_sector_bt`：深跌(5日跌≥8%且pos60≤20) 峰值94.2%/收盘+3.44%；
            //   熊市追动量(20日仍涨) 20日 -7.6%/胜16.7% 是唯一该避开的。
            val _rg = prior.optString("regime", "")
            // 2026-11-18：熊市 bias 按板块指数（科创→kc / 创业→cyb / 主板→仅大盘跌透）
            val boardBearBias = when {
                code.startsWith("sh688") || code.startsWith("sh689") ->
                    (prior.optJSONObject("kc")?.optString("label", "") ?: "") == "下"
                code.startsWith("sz300") || code.startsWith("sz301") ->
                    (prior.optJSONObject("cyb")?.optString("label", "") ?: "") == "下"
                else -> false
            }
            if (_rg == "跌透" || boardBearBias) {
                val drop5 = -m5                     // 5 日跌幅（正=跌）
                if (drop5 >= 8.0 && pos <= 20.0) s += 16.0
                else if (drop5 >= 5.0) s += 6.0
                if (c20 > 3.0 && pos > 50.0) s -= 12.0
            }

            s = s.coerceIn(0.0, 100.0)
            scored.add(code to PhaseAlgo.round(s, 3))
            featsOut.put(code, JSONObject()
                .put("pos60", PhaseAlgo.round(pos, 1))
                .put("amp20", PhaseAlgo.round(amp, 2))
                .put("volr", PhaseAlgo.round(vr, 2))
                .put("chg5", PhaseAlgo.round(m5, 2))
                .put("chg1", PhaseAlgo.round(c1, 2))
                .put("chg20", PhaseAlgo.round(c20, 2))
                .put("ma5", PhaseAlgo.round(ma5, 3))
                .put("ma10", PhaseAlgo.round(ma10, 3))
                .put("ma20", PhaseAlgo.round(ma20, 3))
                .put("board", sector)
                .put("relRank", PhaseAlgo.round(relRank, 3))
                .put("coef", PhaseAlgo.round(coef, 3))
                .put("exp", exp.delta)
                .put("hard", exp.hard)
                .put("period", period))
            meta[code] = featsOut.optJSONObject(code)!!
        }

        scored.sortByDescending { it.second }
        val nBefore = scored.size
        // 2026-11-02：minScore 默认 0，改走池内分位 scorePct（保留前 K%），
        // 避免绝对分 65 在 analyze_snaps 新标尺下把候选坍缩到 0~2 只。
        // scored 已按分数降序，take(K) = 保留前 scorePct 比例（0.3 = 前 30%）。
        // 2026-11-04 PC 口径：scorePct 与 minScore 必须串联（先分位截断再卡绝对分），
        // 原来用 when 互斥会让配了 scorePct 时 minScore 彻底旁路，APK 同步修。
        val byPct = if (stage != "c1" && scorePct > 0 && scorePct < 1 && scored.size >= 5)
            scored.take(maxOf(1, (scored.size * scorePct).toInt())) else scored
        val filtered = if (stage != "c1" && minScore > 0) byPct.filter { it.second >= minScore } else byPct
        var kept = if (stage == "c1" && maxOut > 0) filtered.take(maxOut) else filtered
        // 2026-12-17：MACD 绿区过滤 —— 仅中线/长线四相链（period ∈ mid/long）。
        // 短线(period=short)与做T完全不触发，原样透传。回测 §194：20日绿区 PF 0.97
        // 负期望 vs 红区 1.37；5日几乎无差，故不碰短线。与 PC phase_core.phase_score 镜像。
        if (stage != "c1" && (period == "mid" || period == "long") && kept.isNotEmpty()) {
            try {
                val greenKept = kept.filter { (code, _) ->
                    val snaps = readSnaps(context, code.takeLast(6), 80)
                    if (snaps.size < 35) return@filter false   // 无日线保守剔除
                    val closes = snaps.map { it.close }
                    MathIndicators.macd(closes, 12, 26, 9).third >= 0.0
                }
                Log.i("PhaseNodes", "MACD绿区过滤[$period]: ${kept.size}→${greenKept.size}")
                kept = greenKept
            } catch (_: Exception) {}
        }

        val rows = JSONArray()
        for ((code, sc) in kept) {
            val f = meta[code]
            rows.put(JSONObject()
                .put("code", code)
                .put("name", names[code] ?: "")
                .put("score", sc)
                .put("pos60", f?.optDouble("pos60", 50.0) ?: 50.0)
                .put("board", f?.optString("board") ?: "")
                .put("coef", f?.optDouble("coef", 1.0) ?: 1.0)
                .put("exp", f?.optDouble("exp", 0.0) ?: 0.0))
        }

        val out = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("stage", stage)
            .put("period", period)
            .put("n", kept.size)
            .put("n_input", pool.size)
            .put("expScale", expScale)
            .put("launchSign", launchSign)
            .put("wLaunch", wLaunch)
            .put("minScore", minScore)
            .put("n_before_minScore", nBefore)
            .put("useFactors", useFactors)
            .put("codes", JSONArray(kept.map { it.first }))
            .put("rows", rows)
        context.stageOutputs[nodeId] = out
        // 跨层共享（D 相直接用，避免重复读库）
        context.stageOutputs["phase_feats"] = featsOut
        if (stage != "c1") context.stageOutputs["phase_hard"] = hardArr

        context.recordStockFlow(
            nodeId = nodeId, nodeName = nodeName,
            inputCount = pool.size, outputCount = kept.size,
            filterCount = pool.size - kept.size,
            filterReason = if (stage == "c1") "截断 top${maxOut}" else "数据不足",
            inputCodes = pool.take(5).map { it.first },
            outputCodes = kept.take(5).map { it.first }
        )
        context.log(
            nodeId,
            "C相[$stage/$period] ${kept.size} 只" +
                "（minScore=${PhaseAlgo.fmt1(minScore)} 砍 ${maxOf(0, nBefore - filtered.size)}，" +
                "经验因子=${if (useFactors) "on" else "off"}" +
                "，expScale=$expScale，launchSign=$launchSign，wLaunch=$wLaunch，硬剔除=${hardArr.length()}）"
        )
        return out
    }

    /** 上游 → [(code, score)]：只认本链自己的 rows/codes，不把整池当候选 */
    private fun extractPairs(context: PipelineContext, input: Any): List<Pair<String, Double>> {
        val src = (if (srcNode.isNotBlank()) context.stageOutputs[srcNode] else null)
            ?: input
        val obj = src as? JSONObject
        if (obj != null) {
            val rows = obj.optJSONArray("rows")
            if (rows != null) {
                val list = ArrayList<Pair<String, Double>>(rows.length())
                for (i in 0 until rows.length()) {
                    val o = rows.optJSONObject(i) ?: continue
                    val c = o.optString("code", "")
                    if (c.isNotBlank()) list.add(c to o.optDouble("score", 0.0))
                }
                if (list.isNotEmpty()) return list
            }
            val codes = obj.optJSONArray("codes")
            if (codes != null) {
                val list = ArrayList<Pair<String, Double>>(codes.length())
                for (i in 0 until codes.length()) {
                    val c = codes.optString(i)
                    if (c.isNotBlank()) list.add(c to 0.0)
                }
                return list
            }
        }
        val pool = src as? StockPool
        if (pool != null) return pool.stocks.mapNotNull { it.code?.let { c -> c to 0.0 } }
        return emptyList()
    }

    private suspend fun sectorMap(context: PipelineContext): Map<String, String> {
        val out = HashMap<String, String>()
        try {
            val pairs = StockDatabase.getInstance(context.androidContext)
                .sectorStockDao().getAllStockSectorPairs()
            for (p in pairs) {
                val c = p.stock_code.takeLast(6)
                if (c.length == 6 && c.all { it.isDigit() }) out[c] = p.sector_name
            }
        } catch (e: Exception) {
            Log.w(PHASE_TAG, "读取板块映射失败: ${e.message}")
        }
        return out
    }
}

/**
 * ## D 相 · 否决（`phase_veto`）
 *
 * 只做少数几条有把握的硬规则，**否决不改分**：
 *   · high_dump_stall 高位放量滞涨（C 相已标记，DUMP 里唯一前向显著为负的子集）
 *   · downtrend       MA5<MA10<MA20 且 20 日 < −10%
 *   · chase_high      位置 > chasePos 且当日涨幅 > chaseChg（走周期档位）
 *   · lone_leader     板块「恶性扩散」且本人是龙头
 *
 * 输出兼容 E 相 `generate_orders` 的 JSONObject 分支：除 `rows/codes` 外还写
 * **`scored`**（[{secid, name, score, reason}]）—— 那是它唯一认的候选数组。
 */
class PhaseVetoNode(
    private val srcNode: String = "n_score2",
    private val priorNode: String = "n_prior",
    private val dropDowntrend: Boolean = true,
    private val dropLoneLeader: Boolean = true,
    /** 2026-11-02：上升通道破位/织布机 否决（对应 PC `_phase_core.phase_veto` 的 dropChannelWeave） */
    private val dropChannelWeave: Boolean = true,
    /** 2026-11-02：追涨中段否决（pos>80高位 / 温和上涨 / 短线强动量） */
    private val dropChaseLoose: Boolean = true,
    /** 2026-11-02：机构票否决（仅短线） */
    private val dropInstitution: Boolean = true,
    private val chasePosCfg: Double? = null,
    private val chaseChgCfg: Double? = null,
    private val periodCfg: String = "",
    /** 顶层轮次闸门：A 相 gate.allow=false 时整轮空仓（对应 PC `phase_veto` 的 gate 参数） */
    private val gate: Boolean = true
) : BaseNode<Any, JSONObject>("phase_veto", "D相·否决环", NodeType.FILTER) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val period = (periodCfg.ifBlank { context.config.period }).ifBlank { "short" }.lowercase()
        val tune = PhaseAlgo.tune(period)
        val chasePos = chasePosCfg ?: tune.chasePos
        val chaseChg = chaseChgCfg ?: tune.chaseChg

        val prior = (context.stageOutputs[priorNode] as? JSONObject) ?: JSONObject()
        val boards = prior.optJSONObject("boards") ?: JSONObject()
        val feats = (context.stageOutputs["phase_feats"] as? JSONObject) ?: JSONObject()
        val regime = prior.optString("regime", "")

        // 顶层轮次闸门（2026-11-01）：大盘 × 科创50 不满足 → 整轮空仓。
        // 放在 D 相最省事：5 层结构不变，E 相拿到空 scored 自然不下单。
        val gateObj = prior.optJSONObject("gate")
        if (gate && gateObj != null && !gateObj.optBoolean("allow", true)) {
            val level = gateObj.optString("level")
            val reason = gateObj.optString("reason")
            val empty = JSONObject()
                .put("as_of", context.tradeDate ?: "")
                .put("period", period)
                .put("n_kept", 0)
                .put("n_veto", 0)
                .put("n_input", 0)
                .put("codes", JSONArray())
                .put("rows", JSONArray())
                .put("scored", JSONArray())
                .put("veto", JSONArray())
                .put("gate", gateObj)
            context.stageOutputs[nodeId] = empty
            context.stageOutputs["phase_veto"] = JSONArray()
            context.log(nodeId, "D相 整轮空仓（闸门：$level / $reason）")
            return empty
        }

        // C 相标记的硬剔除（高位放量滞涨）
        val hardSet = HashSet<String>()
        (context.stageOutputs["phase_hard"] as? JSONArray)?.let { arr ->
            for (i in 0 until arr.length()) {
                val it = arr.optJSONArray(i) ?: continue
                hardSet.add(it.optString(0))
            }
        }

        val pool = extractPairs(context, input)
        val kept = JSONArray()
        val scored = JSONArray()
        val veto = JSONArray()
        val keptCodes = ArrayList<String>()
        // E 相生成订单要用真名（ST 判定、UI 展示都靠它），一次全市场查询即可
        val nameMap = loadNameMap(context)

        for ((code, score) in pool) {
            if (code in hardSet) {
                veto.put(JSONObject().put("code", code).put("reason", "high_dump_stall"))
                continue
            }
            var f = feats.optJSONObject(code)
            if (f == null) {
                val bars = readBars(context, code, 120)
                if (bars.size < 60) {
                    // 数据不足：不做否决（PC 同样放行），避免误杀
                    kept.put(JSONObject().put("code", code).put("score", score))
                    scored.put(JSONObject().put("secid", code).put("name", "").put("score", score))
                    keptCodes.add(code)
                    continue
                }
                val cl = bars.map { it.close }
                f = JSONObject()
                    .put("pos60", PhaseAlgo.pos60(cl))
                    .put("chg1", PhaseAlgo.chg(cl, 1))
                    .put("chg20", PhaseAlgo.chg(cl, 20))
                    .put("ma5", PhaseAlgo.ma(cl, 5) ?: 0.0)
                    .put("ma10", PhaseAlgo.ma(cl, 10) ?: 0.0)
                    .put("ma20", PhaseAlgo.ma(cl, 20) ?: 0.0)
            }
            val pos = f.optDouble("pos60", 50.0)
            val chg1 = f.optDouble("chg1", 0.0)
            val chg20 = f.optDouble("chg20", 0.0)
            val ma5 = f.optDouble("ma5", 0.0)
            val ma10 = f.optDouble("ma10", 0.0)
            val ma20 = f.optDouble("ma20", 0.0)

            if (dropDowntrend && ma5 > 0 && ma10 > 0 && ma20 > 0 &&
                ma5 < ma10 && ma10 < ma20 && chg20 < -10.0
            ) {
                veto.put(JSONObject().put("code", code).put("reason", "downtrend"))
                continue
            }
            if (pos > chasePos && chg1 > chaseChg) {
                veto.put(JSONObject().put("code", code).put("reason", "chase_high"))
                continue
            }
            // 追涨中段否决（regime-conditional，2026-11-02 _phase_loser_mine 数据驱动）
            if (dropChaseLoose && regime != "强势") {
                if (pos >= 80 && chg20 > 0) {
                    veto.put(JSONObject().put("code", code).put("reason", "chase_high_loose"))
                    continue
                }
                if (pos >= 50 && chg20 > 0 && chg20 <= 10) {
                    veto.put(JSONObject().put("code", code).put("reason", "mid_trend_chase"))
                    continue
                }
            }
            // 强动量追涨（短线）：20日已涨≥12% 仍在追，短线均值回归
            if (dropChaseLoose && period == "short" && chg20 >= 12) {
                veto.put(JSONObject().put("code", code).put("reason", "momentum_chase"))
                continue
            }
            // 机构票否决（仅短线；_phase_loser_mine：短线机构票 -2.79%/44.4%，中线/长线转正）
            if (dropInstitution && period == "short") {
                val ctlBars = readBars(context, code, 60)
                if (ctlBars.size >= 60) {
                    val mv = ctlBars.lastOrNull()?.marketCap?.let { if (it > 0) it / 1e8 else null }
                    val ctl = PhaseAlgo.controlFactor(ctlBars, mv)
                    if (ctl.label == "机构票" || ctl.label == "多主力博弈") {
                        veto.put(JSONObject().put("code", code).put("reason", "institution"))
                        continue
                    }
                }
            }
            if (dropLoneLeader) {
                val sec = f.optString("board").ifBlank { boardOf(code, boards) }
                val b = boards.optJSONObject(sec)
                val diffusion = b?.optString("diffusion") ?: ""
                val leader = b?.optString("leaderCode") ?: ""
                if (diffusion.contains("MALIGNANT") && leader == code) {
                    veto.put(JSONObject().put("code", code).put("reason", "lone_leader"))
                    continue
                }
            }
            if (dropChannelWeave) {
                // 2026-11-02：上升通道破位/织布机（三态 channel_weave_filter 的 D 相否决版）
                val cwBars = readBars(context, code, 130)
                if (cwBars.size >= 121) {
                    val (inUp, broken) = PhaseAlgo.channelState(cwBars, cwBars.size - 1, 120)
                    // 破位 = 走弱；但只在强势市才否决——中线/跌透里「破位」多为洗盘/超跌反弹前兆
                    if (inUp == true && broken == true && regime == "强势") {
                        veto.put(JSONObject().put("code", code).put("reason", "channel_break"))
                        continue
                    }
                    if (period == "short" || period == "mid") {
                        if (PhaseAlgo.weave(cwBars, cwBars.size - 1, 10, 0.025, 0.5) == true) {
                            veto.put(JSONObject().put("code", code).put("reason", "weave"))
                            continue
                        }
                    }
                }
            }
            val nm = nameMap[code] ?: ""
            kept.put(JSONObject().put("code", code).put("score", score).put("name", nm))
            scored.put(JSONObject()
                .put("secid", code).put("name", nm).put("score", score)
                .put("reason", "四相链通过（${period}，分${PhaseAlgo.fmt1(score)}）"))
            keptCodes.add(code)
        }

        val out = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("period", period)
            .put("n_kept", keptCodes.size)
            .put("n_veto", veto.length())
            .put("n_input", pool.size)
            .put("codes", JSONArray(keptCodes))
            .put("rows", kept)
            // E 相 generate_orders 只认 scored（[{secid,name,score}]）
            .put("scored", scored)
            .put("veto", veto)
        context.stageOutputs[nodeId] = out
        context.stageOutputs["phase_veto"] = veto
        context.recordStockFlow(
            nodeId = nodeId, nodeName = nodeName,
            inputCount = pool.size, outputCount = keptCodes.size,
            filterCount = veto.length(), filterReason = "四相否决",
            inputCodes = pool.take(5).map { it.first },
            outputCodes = keptCodes.take(5)
        )
        context.log(nodeId, "D相 保留 ${keptCodes.size} 剔除 ${veto.length()}（period=$period）")
        return out
    }

    private fun boardOf(code: String, boards: JSONObject): String {
        // f.board 缺失时的兜底：翻 boards 找 leaderCode 命中的板块（只在极端情况下用）
        val names = boards.names() ?: return ""
        for (i in 0 until names.length()) {
            val n = names.optString(i)
            if (boards.optJSONObject(n)?.optString("leaderCode") == code) return n
        }
        return ""
    }

    private fun extractPairs(context: PipelineContext, input: Any): List<Pair<String, Double>> {
        val src = (if (srcNode.isNotBlank()) context.stageOutputs[srcNode] else null) ?: input
        val obj = src as? JSONObject
        if (obj != null) {
            val rows = obj.optJSONArray("rows")
            if (rows != null) {
                val list = ArrayList<Pair<String, Double>>(rows.length())
                for (i in 0 until rows.length()) {
                    val o = rows.optJSONObject(i) ?: continue
                    val c = o.optString("code", "")
                    if (c.isNotBlank()) list.add(c to o.optDouble("score", 0.0))
                }
                if (list.isNotEmpty()) return list
            }
            val codes = obj.optJSONArray("codes")
            if (codes != null) {
                val list = ArrayList<Pair<String, Double>>(codes.length())
                for (i in 0 until codes.length()) {
                    val c = codes.optString(i)
                    if (c.isNotBlank()) list.add(c to 0.0)
                }
                return list
            }
        }
        return emptyList()
    }
}

/**
 * ## 通用轮次闸门（`phase_gate`，2026-11-01）
 *
 * 供**非四相链**复用同一份「大盘 × 科创50」判定：ETF 筛选、高息埋伏、恐慌抄底。
 * 对应 PC `_phase_core.phase_gate`，规则集中在 `PhaseAlgo.gateOf`（mode 决定差异）。
 *
 * | 链 | mode | 行为 |
 * |---|---|---|
 * | ETF / 基金五条件 | `etf` | 科创空头+大盘跌透 → 空仓；科创空头 → 只买红利/低波 |
 * | 高息 dividend_watch | `dividend` | 永不空仓，只调 capScale（强势 0.6 / 避险 1.0） |
 * | 恐慌抄底 dip_buy | `dip` | **只在恐慌时开仓**（与个股正相反），其余空仓 |
 *
 * 插在 DAG 中间时用 `emptyAsJson=true`：不通过返回 `{ok:false}`，
 * 与 `etf_gate` 的输出同类型，下游不会被喂成 list 而崩。
 */
class PhaseGateNode(
    private val priorNode: String = "n_prior",
    private val modeCfg: String = "",
    private val dropAll: Boolean = true,
    private val emptyAsJson: Boolean = false
) : BaseNode<Any, Any>("phase_gate", "四相轮次闸门(大盘×科创50)", NodeType.FILTER) {

    override suspend fun execute(context: PipelineContext, input: Any): Any {
        val mode = modeCfg.ifBlank { context.config.gateMode }.ifBlank { "stock" }.lowercase()
        val prior = context.stageOutputs[priorNode] as? JSONObject
        var gateObj = prior?.optJSONObject("gate")
        var kcLabel = prior?.optJSONObject("kc")?.optString("label") ?: "平"

        if (gateObj == null) {
            // 现场兜底：只算大盘 + 科创50（不算板块，避免在 ETF 链上跑 GSP 重活）
            val bench = readBars(context, "sh000001", 200)
                .ifEmpty { readBars(context, "sh000300", 200) }
            val st = PhaseAlgo.state3(bench)
            val kcBars = readBars(context, "sh000688", 200)
            val kc = if (kcBars.isNotEmpty()) PhaseAlgo.trend3(kcBars)
            else PhaseAlgo.Trend("平", 0.0, 50.0, null, null, "科创50 数据缺失")
            kcLabel = kc.label
            val reso = PhaseAlgo.indexResonance(bench,
                readBars(context, "sz399001", 200), readBars(context, "sz399006", 200))
            val g = PhaseAlgo.gateOf(st.label, kc.label, mode, st.chg5, reso)
            gateObj = JSONObject()
                .put("allow", g.allow).put("mode", g.mode).put("level", g.level)
                .put("capScale", g.capScale).put("reason", g.reason)
        }

        val g2: JSONObject = gateObj ?: JSONObject()
        val allow = g2.optBoolean("allow", true)
        val payload = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("mode", mode)
            .put("allow", allow)
            .put("level", g2.optString("level"))
            .put("capScale", g2.optDouble("capScale", 1.0))
            .put("reason", g2.optString("reason"))
            .put("regime", prior?.optString("regime") ?: "")
            .put("kc", kcLabel)
        context.stageOutputs[nodeId] = payload
        context.log(
            nodeId,
            "闸门[$mode] ${if (allow) "放行" else "空仓"}·${payload.optString("level")}" +
                "（${payload.optString("reason")}）"
        )

        if (!allow && dropAll) {
            return if (emptyAsJson) {
                JSONObject().put("ok", false).put("allow", false).put("mode", mode)
                    .put("note", payload.optString("reason"))
            } else emptyList<Any>()
        }
        return input
    }
}
