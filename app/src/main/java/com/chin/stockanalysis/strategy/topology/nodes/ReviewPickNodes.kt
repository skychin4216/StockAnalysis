package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.MergedSignalPool
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * ## A 周期股标记节点（cyclical_tag，2026-09-25 用户需求 A）
 *
 * 与 PC 侧 `smalltools/_review_nodes.py::cyclical_turn()` 同口径，**且继承它的回测结论**：
 *
 *   用 `_cycle_stats` 的真实年报序列（`_review_backtest.py a`，23 只周期票 / 255 样本年）验证过，
 *   CYCLICAL_TURN 组次年收益 中位 +16.59%、胜率 61.3%，对比**全样本基准 +15.23% / 63.9%**
 *   没有优势，胜率甚至低于无标签组。
 *
 *   → 说明「周期反转判据」能预测**业绩会不会回升**，但**预测不了股价涨不涨**
 *     （市场早就把业绩拐点 priced in 了）。
 *
 *   因此本节点恪守这条数据结论：**只打标签、不改分数、不剔除**，
 *   绝不把一个已被回测证伪的因子塞进选股打分里。它的用途是给人工判断和
 *   D 节点（`PickReasonNode`）的理由汇总提供素材。
 *
 * 判定口径（App 侧没有历史财务序列，只能用当日快照，故为**简化版**）：
 *   - 周期行业判定：板块名 / 股票名命中周期关键词（煤钢有色化工石油航运水泥纸橡胶…）
 *   - CYCLE_LOW  周期低位：roeTTM ∈ (0, 8]（盈利被压薄）或 pe ≤ 0（亏损）
 *   - CYCLE_LOSS 周期亏损：pe ≤ 0 且 roeTTM ≤ 0
 *   - 非周期行业：不打标，直接透传
 *
 * 容错：快照缺失 / 查询失败 → 不打标透传（不猜、不崩）。
 */
class CyclicalTagNode(
    private val roeLow: Double = 8.0
) : BaseNode<Any, MergedSignalPool>("cyclical_tag", "周期股标记(仅打标不改分)", NodeType.ENRICHMENT) {

    companion object {
        private const val TAG = "CyclicalTag"
        /** 周期行业关键词（与 Python 侧 CYCLICAL_INDUSTRIES 对齐） */
        private val CYCLICAL_KW = listOf(
            "煤炭", "有色", "化工", "石油", "石化", "钢铁", "航运", "水泥",
            "造纸", "橡胶", "稀有金属", "工业金属", "贵金属", "化学制品"
        )
    }

    private fun isCyclical(sectors: List<String>, name: String): Boolean {
        if (CYCLICAL_KW.any { kw -> sectors.any { it.contains(kw) } }) return true
        return CYCLICAL_KW.any { name.contains(it) }
    }

    override suspend fun execute(context: PipelineContext, input: Any): MergedSignalPool {
        val pool: MergedSignalPool = when (input) {
            is MergedSignalPool -> input
            else -> context.getStageOutput<MergedSignalPool>("n_smart")
                ?: context.getStageOutput<MergedSignalPool>("smart_money_filter")
                ?: return MergedSignalPool(emptyMap(), emptyMap(), emptyList())
        }
        if (pool.boostedSignals.isEmpty()) return pool

        val db = StockDatabase.getInstance(context.androidContext)
        val snaps = try {
            db.dailySnapshotDao().getByDate(context.tradeDate).associateBy { it.code }
        } catch (e: Exception) {
            android.util.Log.w(TAG, "快照读取失败，透传不打标: ${e.message}")
            return pool
        }

        var nTag = 0
        var nLow = 0
        val out = ArrayList<StrategySignal>()
        for (sig in pool.boostedSignals) {
            val sectors = try {
                db.sectorStockDao().getSectorNamesByStockCode(sig.stockCode)
            } catch (_: Exception) {
                emptyList<String>()
            }
            if (!isCyclical(sectors, sig.stockName)) {
                out.add(sig)
                continue
            }
            val snap = snaps[sig.stockCode]
            val roe = snap?.roeTTM ?: 0.0
            val pe = snap?.pe ?: 0.0
            if (snap == null) {
                out.add(sig.copy(reason = "${sig.reason} · 周期股(财务缺失)"))
                continue
            }

            val tags = ArrayList<String>()
            val why = ArrayList<String>()
            when {
                pe <= 0 && roe <= 0 -> {
                    tags.add("CYCLE_LOSS"); why.add("周期亏损(PE≤0)")
                }
                roe > 0 && roe <= roeLow -> {
                    tags.add("CYCLE_LOW"); why.add("周期低位(ROE${"%.1f".format(roe)}%)")
                }
            }
            if (tags.isEmpty()) {
                out.add(sig.copy(reason = "${sig.reason} · 周期股(ROE${"%.1f".format(roe)}%未入低位)"))
                continue
            }
            nTag++
            if (tags.first() == "CYCLE_LOW") nLow++
            // ⚠ 关键：只追加 reason，**不调整 score**（回测已证无超额收益）
            out.add(sig.copy(reason = "${sig.reason} · ${why.joinToString("/")}"))
        }

        context.log(nodeId, "📤 $nodeName: 候选 ${pool.boostedSignals.size}，周期打标 $nTag（其中低位 $nLow），分数一律不动")
        return pool.copy(boostedSignals = out)
    }
}

/**
 * ## D 选中理由汇总节点（pick_reason，2026-09-25 用户需求 D）
 *
 * 让「为什么选它」可追溯，而不是黑箱一个总分。
 * 汇总各上游留在 `stageOutputs` 里的证据，产出结构化理由并写回 `StrategySignal.reason`：
 *   - `main_force_stage`   → 建仓/拉升/洗盘/出货 + 置信度 + 触发原因
 *   - `financial_health`   → 财务分
 *   - `cyclical_tag`(本 A) → 周期低位/亏损标签
 *
 * 与 PC 侧 `_review_nodes.py::explain_pick()` 同口径（结构化 item/delta + 一句话摘要）。
 */
class PickReasonNode : BaseNode<Any, MergedSignalPool>(
    "pick_reason", "选中理由汇总", NodeType.ENRICHMENT
) {

    companion object {
        private const val TAG = "PickReason"
    }

    override suspend fun execute(context: PipelineContext, input: Any): MergedSignalPool {
        val pool: MergedSignalPool = when (input) {
            is MergedSignalPool -> input
            else -> context.getStageOutput<MergedSignalPool>("ai_predict")
                ?: context.getStageOutput<MergedSignalPool>("n_smart")
                ?: return MergedSignalPool(emptyMap(), emptyMap(), emptyList())
        }
        if (pool.boostedSignals.isEmpty()) return pool

        // ── 从上游 stageOutputs 抽取证据 ──
        val mfRows = HashMap<String, Pair<String, MutableList<String>>>()
        (context.stageOutputs["main_force_stage"] as? org.json.JSONObject)?.let { jo ->
            val rows = jo.optJSONArray("rows")
            if (rows != null) {
                for (i in 0 until rows.length()) {
                    val o = rows.optJSONObject(i) ?: continue
                    val code = o.optString("code", "")
                    if (code.isEmpty()) continue
                    val stage = o.optString("mfStage", "NONE")
                    val reasons = ArrayList<String>()
                    val arr = o.optJSONArray("mfReasons")
                    if (arr != null) for (k in 0 until arr.length()) reasons.add(arr.optString(k))
                    mfRows[code] = Pair(stage, reasons)
                }
            }
        }

        val out = ArrayList<StrategySignal>()
        for (sig in pool.boostedSignals) {
            val items = ArrayList<String>()

            mfRows[sig.stockCode]?.let { (stage, reasons) ->
                val cn = StageCn.cn(stage)
                items.add("主力:$cn")
                if (reasons.isNotEmpty()) items.add(reasons.first())
            }
            // 财务/周期标签已由各节点写进 reason，这里去重保序汇总
            val existing = sig.reason.split("·").map { it.trim() }.filter { it.isNotEmpty() }
            val merged = LinkedHashSet<String>()
            merged.addAll(items)
            merged.addAll(existing)
            out.add(sig.copy(reason = merged.joinToString(" · ")))
        }

        context.log(nodeId, "📤 $nodeName: ${out.size} 只已附结构化理由（${if (mfRows.isEmpty()) "无主力阶段数据" else "含主力阶段 ${mfRows.size} 条"}）")
        return pool.copy(boostedSignals = out)
    }
}

/**
 * ## B 主力阶段接主链的**打分适配节点**（main_force_score，2026-09-25 用户需求 B）
 *
 * ### 为什么必须多这一个节点
 * `MainForceStageNode` 读的是 `stageOutputs[sourceNode] as? JSONObject` 的 `rows`
 * （JSONObject 流），而 12 条主选股链（smart_money_filter → news_guard → ai_predict）
 * 走的是 **`MergedSignalPool`** 流，**两者不能直接串接** —— 硬插一条 `<Link>` 会因为
 * 输出类型不匹配而拿不到数据。本节点就是那个"桥"：
 *
 *     main_force_stage (JSONObject rows，并行算)
 *              └─ stageOutputs 被本节点消费 ─→ MergedSignalPool 的 strength 调整
 *
 * ### 分数来自回测，不是拍脑袋（`_review_backtest.py b`，60票/70个asof/2021起）
 *   实测 T+10 中位：WASH +2.52% > BUILD +0.84% ≈ PULL +0.81% >> DUMP -1.16%
 *   实测 T+5：WASH +1.79%(胜率67.6%)、**PULL -0.66%** ←「追拉高的票」反而吃亏
 * → 故 PULL **不给加分**（0），且触发「追高」时额外扣分；DUMP **直接剔除**。
 *
 * 与 PC 侧 `_review_nodes.py::main_force_adjust()` 同口径。
 */
class MainForceScoreNode(
    private val env: String = "oscillation",
    private val dropDump: Boolean = true
) : BaseNode<Any, MergedSignalPool>(
    "main_force_score", "主力阶段打分(接主链)", NodeType.ENRICHMENT
) {

    companion object {
        private const val TAG = "MainForceScore"
        /**
         * 与 Python 侧 MF_BASE_SCORE 一一对应（回测标定值）。
         * ⚠️ 2026-09-25 修订（`smalltools/_mf_dump_backtest.py`，近5年 39.9 万采样点）：
         *    DUMP 整体**并不预示下跌**——fwd5 均值 +0.81%、下跌概率 49.4%，
         *    反而优于全样本基线（+0.03% / 52.3%），其中「低位缓跌放量(祖训11)」更是
         *    fwd5 +1.08%、fwd10 +1.41%（超跌反弹前兆，抛了就卖飞）。
         *    → DUMP 一律 -100（一票否决）是错的，改为**普通扣分 -8**；
         *      只有真正危险的子集才硬剔除，见 [HARD_DUMP_CHG20] / [HARD_DUMP_CONF]。
         */
        private val DELTA = mapOf(
            "DUMP" to -8.0,
            "PULL" to 0.0,
            "WASH" to 9.0,
            "BUILD" to 5.0,
            "NONE" to 0.0
        )
        /**
         * 硬剔除（一票否决）判据：高位 + 放量滞涨。
         * 回测里唯一显著为负的 DUMP 子集：chg20>=20 且 conf>=0.8（Volume Climax）
         * n=105，下跌概率 68.6%，fwd3 -2.16% / fwd5 -3.12% / fwd10 -2.92%。
         */
        private const val HARD_DUMP_CHG20 = 20.0
        private const val HARD_DUMP_CONF = 0.8
        private const val CHASE_PENALTY = -3.0
        private val ENV_MULT = mapOf(
            "bullish" to mapOf("PULL" to 1.0, "WASH" to 0.9, "BUILD" to 0.8),
            "oscillation" to mapOf("PULL" to 1.0, "WASH" to 1.2, "BUILD" to 1.1),
            "bearish" to mapOf("PULL" to 1.0, "WASH" to 1.1, "BUILD" to 1.2)
        )
    }

    override suspend fun execute(context: PipelineContext, input: Any): MergedSignalPool {
        val pool: MergedSignalPool = when (input) {
            is MergedSignalPool -> input
            else -> context.getStageOutput<MergedSignalPool>("smart_money_filter")
                ?: context.getStageOutput<MergedSignalPool>("n_smart")
                ?: return MergedSignalPool(emptyMap(), emptyMap(), emptyList())
        }
        if (pool.boostedSignals.isEmpty()) return pool

        // ── 读取并行的 main_force_stage 结果（缺了就安全透传，绝不猜） ──
        val jo = context.stageOutputs["main_force_stage"] as? org.json.JSONObject
        val stages = HashMap<String, MfRow>()
        if (jo != null) {
            val rows = jo.optJSONArray("rows")
            if (rows != null) {
                for (i in 0 until rows.length()) {
                    val o = rows.optJSONObject(i) ?: continue
                    val code = o.optString("code", "")
                    if (code.isEmpty()) continue
                    val reasons = ArrayList<String>()
                    val arr = o.optJSONArray("mfReasons")
                    if (arr != null) for (k in 0 until arr.length()) reasons.add(arr.optString(k))
                    val conf = o.optDouble("mfConf", 0.0)
                    // 位置（20日涨幅）：区分「高位真出货」与「低位超跌」，来自上游 row
                    val chg20 = if (o.has("chg20")) o.optDouble("chg20", 0.0)
                    else o.optDouble("chg20d", 0.0)
                    stages[code] = MfRow(o.optString("mfStage", "NONE"), conf, chg20, reasons)
                }
            }
        }
        if (stages.isEmpty()) {
            context.log(nodeId, "📤 $nodeName: 无 main_force_stage 数据，透传不调分")
            return pool
        }

        val mults = ENV_MULT[env] ?: ENV_MULT.getValue("oscillation")
        var nDump = 0          // 硬剔除：高位放量滞涨
        var nDumpSoft = 0      // 其余 DUMP：只扣分不剔除
        var nAdj = 0
        val out = ArrayList<StrategySignal>()
        for (sig in pool.boostedSignals) {
            val tagged = stages[sig.stockCode]
            if (tagged == null) {
                out.add(sig)
                continue
            }
            val (stage, conf, chg20, reasons) = tagged
            // 祖训级风控收紧为「高位 + 放量滞涨」才一票否决（回测依据见 DELTA 注释）
            if (dropDump && stage == "DUMP" && conf >= HARD_DUMP_CONF && chg20 >= HARD_DUMP_CHG20) {
                nDump++
                continue
            }
            if (stage == "DUMP") nDumpSoft++
            val base = DELTA[stage] ?: 0.0
            // conf 过低时不给足分（与 Python 侧 max(conf, 0.35) 同口径）
            val delta = base * (mults[stage] ?: 1.0) * kotlin.math.max(conf, 0.35)
            val chase = reasons.any { it.contains("追高") || it.contains("涨幅过大") }
            val totalDelta = delta + (if (stage == "PULL" && chase) CHASE_PENALTY else 0.0)
            val newStrength = (sig.signalStrength + totalDelta.toInt()).coerceIn(0, 100)
            val cn = StageCn.cn(stage)
            val why = buildString {
                append("主力:")
                append(cn)
                if (stage == "PULL" && chase) append("(追高扣分)")
                if (reasons.isNotEmpty()) append("/").append(reasons.first())
            }
            nAdj++
            out.add(sig.copy(signalStrength = newStrength, reason = "${sig.reason} · $why"))
        }

        context.log(
            nodeId,
            "📤 $nodeName(env=$env): 候选 ${pool.boostedSignals.size}，" +
                "高位出货硬剔除 $nDump，其余DUMP扣分 $nDumpSoft，调分 $nAdj"
        )
        return pool.copy(boostedSignals = out)
    }

    /** main_force_stage 的一行标注（含位置 chg20，用于区分高位真出货/低位超跌） */
    private data class MfRow(
        val stage: String,
        val conf: Double,
        val chg20: Double,
        val reasons: List<String>
    )
}

/** 主力阶段中文名（避免与 MainForceStageNode 的 companion 形成循环依赖而重复定义） */
private object StageCn {
    fun cn(stage: String): String = when (stage) {
        "BUILD" -> "建仓吸货"
        "PULL" -> "拉升中"
        "WASH" -> "震仓洗盘"
        "DUMP" -> "主力出货"
        else -> "无明确信号"
    }
}
