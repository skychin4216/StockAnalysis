package com.chin.stockanalysis.strategy.topology.xml

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.topology.core.*
import com.chin.stockanalysis.strategy.topology.nodes.*
import com.chin.stockanalysis.strategy.topology.pipelines.*

/**
 * ## Node 注册表
 *
 * 将 XML 中的 module 字符串映射到具体的 Node 实例。
 * XML 中 `<node module="market_context" />` → `NodeRegistry.createNode("market_context", config)`
 *
 * 全局单例，App 启动时注册，XML 解析时查找。
 */
object NodeRegistry {

    private const val TAG = "NodeRegistry"

    /** Node 工厂函数：module type + config Map → PipelineNode */
    private val factories = java.util.concurrent.ConcurrentHashMap<String, (Context, Map<String, String>) -> PipelineNode<*, *>>()

    /** 策略列表（由外部注入，XML 中 module="strategy:ma_golden_cross" 时使用） */
    private val strategyMap = java.util.concurrent.ConcurrentHashMap<String, Strategy>()

    /**
     * 注册内置 Node 工厂。
     */
    fun init(appContext: Context) {
        // 数据源
        register("market_context") { ctx, _ -> MarketContextNode() }
        register("stock_pool") { _, _ -> StockPoolNode() }

        // 过滤
        register("main_board_filter") { ctx, _ -> MainBoardFilterNode() }
        register("pool_filter") { ctx, _ -> StockPoolFilterNode() }

        // 聚合
        register("signal_merge") { ctx, _ -> SignalMergeNode() }

        // 增强
        register("sector_boost") { ctx, _ -> SectorBoostNode() }
        // 2026-09-05 宏观事件驱动（事件库节点，读 assets/macro_events/event_library.json）
        register("macro_event_bias") { ctx, config ->
            val scale = config["boostScale"]?.toDoubleOrNull() ?: 1.0
            MacroEventBiasNode(boostScale = scale)
        }
        register("bounce_reversal") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.BounceReversalNode() }
        register("reversal_pick") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.ReversalPickNode() }
        // 2026-09-07 量价因子（相对沪深300强度 + 缩量档位/无量扣分 + 低价龙头加分）
        // 参数与 pipeline XML config 严格一致（Python 端 usecase_pipeline 同构）
        register("volume_price_factor") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.VolumePriceFactorNode(
                mode = config["mode"] ?: "auto",
                benchmark = config["benchmark"] ?: "sh000300",
                relWinDays = config["relWinDays"]?.toIntOrNull() ?: 10,
                rsHi = config["rsHi"]?.toDoubleOrNull() ?: 3.0,
                rsBonus = config["rsBonus"]?.toDoubleOrNull() ?: 4.0,
                rsLo = config["rsLo"]?.toDoubleOrNull() ?: -2.0,
                rsPenalty = config["rsPenalty"]?.toDoubleOrNull() ?: -3.0,
                thinVr = config["thinVr"]?.toDoubleOrNull() ?: 0.5,
                thinPenalty = config["thinPenalty"]?.toDoubleOrNull() ?: -4.0,
                shrinkVr = config["shrinkVr"]?.toDoubleOrNull() ?: 0.8,
                shrinkPenalty = config["shrinkPenalty"]?.toDoubleOrNull() ?: -2.0,
                lowPriceMax = config["lowPriceMax"]?.toDoubleOrNull() ?: 10.0,
                leaderTopK = config["leaderTopK"]?.toIntOrNull() ?: 5,
                leaderBonus = config["leaderBonus"]?.toDoubleOrNull() ?: 3.0,
                deadCatEnabled = config["deadCatEnabled"]?.toBooleanStrictOrNull() ?: true,
                deadCatPenalty = config["deadCatPenalty"]?.toDoubleOrNull() ?: -8.0,
                deadCatWeakMax = config["deadCatWeakMax"]?.toDoubleOrNull() ?: 0.015,
                deadCatMaxGap = config["deadCatMaxGap"]?.toIntOrNull() ?: 5,
                applyResonance = config["applyResonance"]?.toBooleanStrictOrNull() ?: true,
                resonanceBuyBonus = config["resonanceBuyBonus"]?.toDoubleOrNull() ?: 3.0,
                resonanceSellPenalty = config["resonanceSellPenalty"]?.toDoubleOrNull() ?: -3.0
            )
        }
        register("ancestral_rules") { _, config ->
            val period = config["holdingPeriod"] ?: "SHORT"
            com.chin.stockanalysis.strategy.topology.nodes.AncestralRulesNode(holdingPeriod = period)
        }
        // 2026-09-27 短线买点质量闸门（d5_gate，即 D+5 数据修正版买点闸门；Python 端 usecase_pipeline._d5_gate 同构）
        //   ① 水下：现价 < 市场加权平均买入价(avg)/主力成本(main)  ← 实测期望 +1.34%→+2.25%
        //   ② 否决：低波动/无动量/缩量/深回调/20日大跌/高开过多
        //   ③ 加分：放量/强动量/贴新高/连涨/小幅低开
        register("d5_gate") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.D5GateNode(
                amp20Min = config["amp20Min"]?.toDoubleOrNull() ?: 2.46,
                gain5Min = config["gain5Min"]?.toDoubleOrNull() ?: 0.30,
                volrMin = config["volrMin"]?.toDoubleOrNull() ?: 1.00,
                pull20Max = config["pull20Max"]?.toDoubleOrNull() ?: 10.0,
                gain20Min = config["gain20Min"]?.toDoubleOrNull() ?: -11.0,
                gapMax = config["gapMax"]?.toDoubleOrNull() ?: 0.50,
                bonus = config["bonus"]?.toDoubleOrNull() ?: 12.0,
                // 2026-09-29：veto/penalty 必须透传，否则 XML 写 veto=false（只加分不硬否决）
                // 在 APK 端不生效 → 双端行为不一致（APK 仍是硬否决）。
                penalty = config["penalty"]?.toDoubleOrNull() ?: 0.0,
                veto = (config["veto"] ?: "true").lowercase() !in listOf("0", "false", "no", "off"),
                belowCost = config["belowCost"] ?: ""
            )
        }
        // 2026-10-11 上升通道破位(regime-conditional) + 日线织布机 软罚分（与 Python 端 usecase_pipeline._channel_weave_filter 同构）
        //   回测(smalltools/_channel_weave_bt.py)：织布机短/中线显著弱→软罚；通道破位在恐慌/科创50超卖 regime 反而最弱
        //   → 破位罚分在 buy_dip 时放大(非放宽)。
        register("channel_weave_filter") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.ChannelWeaveNode(
                enabled = (config["enabled"] ?: "true").lowercase() !in listOf("0", "false", "no", "off"),
                channelWin = config["channelWin"]?.toIntOrNull() ?: 120,
                channelPenalty = config["channelPenalty"]?.toDoubleOrNull() ?: 4.0,
                channelBuyDipMult = config["channelBuyDipMult"]?.toDoubleOrNull() ?: 1.5,
                weaveWin = config["weaveWin"]?.toIntOrNull() ?: 10,
                weaveAmpMax = config["weaveAmpMax"]?.toDoubleOrNull() ?: 2.5,
                weaveRevRatio = config["weaveRevRatio"]?.toDoubleOrNull() ?: 0.5,
                weavePenalty = config["weavePenalty"]?.toDoubleOrNull() ?: 5.0,
                weavePeriods = config["weavePeriods"] ?: "short,mid"
            )
        }
        // 2026-09-12 K 线口诀（《常见K线图.txt》口诀五条 + 经典/大型形态；Python 端 kline_idiom 同构）
        register("control_identify") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.ControlIdentifyNode(
                sourceNode = config["sourceNode"] ?: "n_pool",
                topN = config["topN"]?.toIntOrNull() ?: 0
            )
        }

        // ══════════ 四相选股链（2026-11-01，PC 侧 assets/usecases/phase_*.xml 的镜像）══════════
        // 5 个层 pipeline 是两端共用的一份 XML：A 先验 -> B 粗筛 -> C 打分(C1/C2) -> D 否决 -> E 执行。
        // E 相复用既有 generate_orders/position_merge/swap_weak/crosstab_publish，无需新节点。
        // 算法单一事实源仍是 smalltools/（_phase_core/_phase_factors/_sector_launch），
        // Kotlin 侧只在 PhaseAlgo.kt 做一比一镜像 —— 改算法请先改 Python 并跑回测。
        register("phase_prior") { _, config ->
            PhasePriorNode(
                maxBoards = config["maxBoards"]?.toIntOrNull() ?: 12,
                maxStocks = config["maxStocks"]?.toIntOrNull() ?: 30
            )
        }
        register("phase_screen") { _, config ->
            PhaseScreenNode(
                minPrice = config["minPrice"]?.toDoubleOrNull() ?: 2.0,
                period = config["period"] ?: ""
            )
        }
        register("phase_score") { _, config ->
            PhaseScoreNode(
                stage = config["stage"] ?: "all",
                srcNode = config["srcNode"] ?: "",
                priorNode = config["priorNode"] ?: "n_prior",
                useFactors = (config["useFactors"] ?: "true").lowercase() != "false",
                factorOff = (config["factorOff"] ?: "")
                    .split(",").map { it.trim() }.filter { it.isNotEmpty() }.toSet(),
                wLaunchCfg = config["wLaunch"]?.toDoubleOrNull(),
                wGspCfg = config["wGsp"]?.toDoubleOrNull(),
                expScaleCfg = config["expScale"]?.toDoubleOrNull(),
                launchSignCfg = config["launchSign"]?.toDoubleOrNull(),
                maxOutCfg = config["maxOut"]?.toIntOrNull(),
                periodCfg = config["period"] ?: "",
                minScoreCfg = config["minScore"]?.toDoubleOrNull(),
                scorePctCfg = config["scorePct"]?.toDoubleOrNull(),
                useAnalyze = (config["useAnalyze"] ?: "true").lowercase() != "false",
                momentumW = config["momentumW"]?.toDoubleOrNull() ?: 10.0
            )
        }
        register("phase_veto") { _, config ->
            PhaseVetoNode(
                srcNode = config["srcNode"] ?: "n_score2",
                priorNode = config["priorNode"] ?: "n_prior",
                dropDowntrend = (config["dropDowntrend"] ?: "true").lowercase() != "false",
                dropLoneLeader = (config["dropLoneLeader"] ?: "true").lowercase() != "false",
                dropChannelWeave = (config["dropChannelWeave"] ?: "true").lowercase() != "false",
                dropChaseLoose = (config["dropChaseLoose"] ?: "true").lowercase() != "false",
                dropInstitution = (config["dropInstitution"] ?: "true").lowercase() != "false",
                chasePosCfg = config["chasePos"]?.toDoubleOrNull(),
                chaseChgCfg = config["chaseChg"]?.toDoubleOrNull(),
                periodCfg = config["period"] ?: "",
                // 顶层轮次闸门：大盘 × 科创50 不满足 → 整轮空仓（不是每天都买）
                gate = (config["gate"] ?: "true").lowercase() != "false"
            )
        }
        // 通用轮次闸门：ETF / 高息 / 抄底 等非四相链复用同一份大盘×科创判定
        register("phase_gate") { _, config ->
            PhaseGateNode(
                priorNode = config["priorNode"] ?: "n_prior",
                modeCfg = config["mode"] ?: "",
                dropAll = (config["dropAll"] ?: "true").lowercase() != "false",
                emptyAsJson = (config["emptyAs"] ?: "").lowercase() == "json"
            )
        }
        // 2026-10-30 技术指标多信号打分（6 信号 x 20 分，移植 maosheng 分支 TechSignalEngine）
        // ⚠ 只扫描/展示，不含订单；回测结论见 docs/量化统计与算法手册.md §17
        register("tech_signal_score") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.TechSignalScoreNode(
                sourceNode = config["sourceNode"] ?: "n_pool",
                topN = config["topN"]?.toIntOrNull() ?: 50,
                minScore = config["minScore"]?.toIntOrNull() ?: 0
            )
        }
        register("quant_volume") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.QuantVolumeGateNode(
                sourceNode = config["sourceNode"] ?: "n_pool",
                dojiBody = config["dojiBody"]?.toDoubleOrNull() ?: 1.5,
                upDnVol = config["upDnVol"]?.toDoubleOrNull() ?: 1.4,
                minTurnover = config["minTurnover"]?.toDoubleOrNull() ?: 1.5,
                minAmount = config["minAmount"]?.toDoubleOrNull() ?: 8.0e7,
                maxAmount = config["maxAmount"]?.toDoubleOrNull() ?: 1.0e9,
                pullbackDd = config["pullbackDd"]?.toDoubleOrNull() ?: 0.04
            )
        }
        register("quant_flow") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.QuantFlowGateNode(
                sourceNode = config["sourceNode"] ?: "n_qp_vol",
                underwaterDip = (config["underwaterDip"] ?: "true") != "false"
            )
        }
        register("quant_herding") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.QuantHerdingNode(
                sourceNode = config["sourceNode"] ?: "n_qp_flow",
                speculativePenalty = config["speculativePenalty"]?.toDoubleOrNull() ?: 0.5
            )
        }
        register("quant_score") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.QuantScoreNode(
                sourceNode = config["sourceNode"] ?: "n_qp_herd",
                wEnv = config["wEnv"]?.toDoubleOrNull() ?: 0.20,
                wFlow = config["wFlow"]?.toDoubleOrNull() ?: 0.30,
                wVol = config["wVol"]?.toDoubleOrNull() ?: 0.20,
                wHerd = config["wHerd"]?.toDoubleOrNull() ?: 0.15,
                wEvt = config["wEvt"]?.toDoubleOrNull() ?: 0.10,
                wMom = config["wMom"]?.toDoubleOrNull() ?: 0.05,
                maxPerRound = config["maxPerRound"]?.toIntOrNull() ?: 1
            )
        }
        register("kline_idiom") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.KlineIdiomNode(
                bullBoost = config["bullBoost"]?.toDoubleOrNull() ?: 0.6,
                bearPenalty = config["bearPenalty"]?.toDoubleOrNull() ?: 1.2,
                veto = config["veto"]?.toBooleanStrictOrNull() ?: true,
                vetoStrength = config["vetoStrength"]?.toIntOrNull() ?: 4,
                maxBull = config["maxBull"]?.toDoubleOrNull() ?: 6.0,
                maxBear = config["maxBear"]?.toDoubleOrNull() ?: 6.0,
                minBars = config["minBars"]?.toIntOrNull() ?: 30
            )
        }
        // 2026-09-12 多理论投票止损（《设置止损线.txt》六理论；实仓/ETF 两用，Python 端 stop_loss_vote 同构）
        register("stop_loss_vote") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.StopLossVoteNode(
                target = config["target"] ?: "auto",
                period = config["period"] ?: "",
                marketState = config["marketState"] ?: "auto",
                trailUp = config["trailUp"]?.toBooleanStrictOrNull() ?: true,
                atrMult = config["atrMult"]?.toDoubleOrNull() ?: -1.0,
                trailPct = config["trailPct"]?.toDoubleOrNull() ?: -1.0,
                maWin = config["maWin"]?.toIntOrNull() ?: 0,
                fixedPct = config["fixedPct"]?.toDoubleOrNull() ?: -1.0,
                sourceNode = config["sourceNode"] ?: ""
            )
        }
        // ══════════ 机构持续加仓 usecase（2026-09-12；《机构持续加仓自动选股池.txt》） ══════════
        // 链：inst_pool_build（三大周期选股+ETF全行业扫描+ETF top5+实仓汇总）→ inst_holding_judge
        //     （贴 A 精选/B 观察/C 散户票，读 data/_inst_holdings.json）→ stop_loss_vote（多理论止损）。
        // 参数全部在 inst_holding_pipeline.xml（双端同源）；判定算法单一事实源 = smalltools/_inst_holdings.py。
        register("inst_pool_build") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.InstPoolBuildNode(
                includeHoldings = config["includeHoldings"]?.toBooleanStrictOrNull() ?: true,
                maxRows = config["maxRows"]?.toIntOrNull() ?: 200,
                embedBars = config["embedBars"]?.toBooleanStrictOrNull() ?: true,
                barsLimit = config["barsLimit"]?.toIntOrNull() ?: 140
            )
        }
        register("inst_holding_judge") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.InstHoldingJudgeNode(
                sourceNode = config["sourceNode"] ?: "n_inst_pool",
                gradeFilter = config["gradeFilter"] ?: "",
                maxRows = config["maxRows"]?.toIntOrNull() ?: 200
            )
        }
        // ══════════ 国家队 / 大基金持有进出（2026-09-13；国家队资金研究.md + 机构突破指南.md） ══════════
        // 数据资产 data/_national_flow_hist.json（smalltools/_national_flow.py --build 产出并同步 assets）。
        // 判定算法单一事实源 = smalltools/_national_flow.py；资产内 snap 已含结果，双端只读不算，避免口径漂移。
        // 已挂入：etf_holdings_top5_pipeline.xml（阶段2）/ etf_industry_scan_pipeline.xml（阶段3）/
        //         inst_holding_pipeline.xml（filter：三周期选股 + 两条 ETF 链 + 实仓汇总池）。
        // ★ 硬约束：身份只取法定披露（十大股东/十大流通股东/增减持·定增公告，ETF 申赎不计入）；
        //   NOTICE_DATE/公告日 ≤ 信号日无未来函数；季报滞后 1-3 月（公告通道 T+1）→ 中长线定性。
        // ★ 三条直接持股通道（2026-09-13 v2）：free 季报十大流通股东 / lock 十大股东锁定部分
        //   （限售=定增锁定，原口径硬缺口）/ ann 股东增减持+定增获配公告（T+1）。
        register("national_flow") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.NationalFlowNode(
                sourceNode = config["sourceNode"] ?: "n_holdings_top5",
                mode = config["mode"] ?: "annotate",
                requireNat = config["requireNat"]?.toBooleanStrictOrNull() ?: false,
                requireBig = config["requireBig"]?.toBooleanStrictOrNull() ?: false,
                minScore = config["minScore"]?.toDoubleOrNull() ?: 50.0,
                excludeOut = config["excludeOut"]?.toBooleanStrictOrNull() ?: false,
                requireLock = config["requireLock"]?.toBooleanStrictOrNull() ?: false,
                requireAnn = config["requireAnn"]?.toBooleanStrictOrNull() ?: false,
                annInWindow = config["annInWindow"]?.toBooleanStrictOrNull() ?: true,
                minDirect = config["minDirect"]?.toDoubleOrNull() ?: 0.0,
                maxRows = config["maxRows"]?.toIntOrNull() ?: 200
            )
        }
        // ══════════ 国家队（汇金）宽基 ETF 份额动向（2026-09-13；national_etf_share） ══════════
        // 数据资产 data/_etf_share_signal.json（当日信号）+ data/_etf_share_hist.json（逐只份额四象限）。
        // 与 national_flow 的分工：national_flow 读「十大流通股东」=个股级、季报滞后；
        // 本节点读「宽基 ETF 份额(申赎)」=市场/宽基级、每日可观测（汇金 2015 后主要借道宽基 ETF）。
        // 判定算法单一事实源 = smalltools/_etf_share_flow.py；资产内 judge 已含结论，双端只读不算。
        // 已挂入：etf_industry_scan_pipeline.xml（阶段3前）/ etf_holdings_top5_pipeline.xml /
        //         national_etf_share_pipeline.xml（独立 usecase，市场级横幅）。
        register("national_etf_share") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.NationalEtfShareNode(
                sourceNode = config["sourceNode"] ?: "",
                maxFunds = config["maxFunds"]?.toIntOrNull() ?: 10,
                emitFunds = config["emitFunds"]?.toBooleanStrictOrNull() ?: true
            )
        }
        // ══════════ 三个独立 ETF 选股 usecase（2026-09-12；《ETF选股思路.txt》拆分） ══════════
        // ① ETF 持股 top5（覆盖矩阵排行，规则/参数在 etf_holdings_top5_pipeline.xml，双端同源）
        register("etf_holdings_rank") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsRankNode(
                topN = config["topN"]?.toIntOrNull() ?: 10,
                minCoverage = config["minCoverage"]?.toIntOrNull() ?: 2,
                industryOnly = config["industryOnly"]?.toBooleanStrictOrNull() ?: true,
                baseThemes = config["baseThemes"] ?: "宽基",
                embedBars = config["embedBars"]?.toBooleanStrictOrNull() ?: true,
                barsLimit = config["barsLimit"]?.toIntOrNull() ?: 140,
                minBars = config["minBars"]?.toIntOrNull() ?: 60,
                strategyText = config["strategyText"] ?: ""
            )
        }
        // ② ETF 全行业扫描（行业ETF前五重仓个股低吸，规则/参数在 etf_industry_scan_pipeline.xml）
        register("etf_industry_scan") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfIndustryScanNode(
                topN = config["topN"]?.toIntOrNull() ?: 10,
                minScore = config["minScore"]?.toDoubleOrNull() ?: 5.0,
                minBars = config["minBars"]?.toIntOrNull() ?: 60,
                ddWin = config["ddWin"]?.toIntOrNull() ?: 60,
                minETF = config["minETF"]?.toIntOrNull() ?: 1,
                industryOnly = config["industryOnly"]?.toBooleanStrictOrNull() ?: true,
                baseThemes = config["baseThemes"] ?: "宽基",
                excludeStar = config["excludeStar"]?.toBooleanStrictOrNull() ?: true,
                barsLimit = config["barsLimit"]?.toIntOrNull() ?: 140,
                embedBars = config["embedBars"]?.toBooleanStrictOrNull() ?: true,
                marketAdapt = config["marketAdapt"]?.toBooleanStrictOrNull() ?: true,
                indexCode = config["indexCode"] ?: "sh000300",
                oscScoreAdd = config["oscScoreAdd"]?.toDoubleOrNull() ?: 1.0,
                oscPos60Max = config["oscPos60Max"]?.toDoubleOrNull() ?: -12.0,
                bearishPause = config["bearishPause"]?.toBooleanStrictOrNull() ?: true,
                trendGateMA = config["trendGateMA"]?.toIntOrNull() ?: 60,
                trendGateMinMom20 = config["trendGateMinMom20"]?.toDoubleOrNull() ?: -6.0,
                strategyText = config["strategyText"] ?: ""
            )
        }
        // ③ 纯 ETF 本体筛选（RS/MACD/OBV/RSI/回撤/流动性，规则/参数在 etf_pure_screen_pipeline.xml）
        register("etf_pure_screen") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfPureScreenNode(
                indexCode = config["indexCode"] ?: "sh000300",
                ddLo = config["ddLo"]?.toDoubleOrNull() ?: 0.40,
                ddHi = config["ddHi"]?.toDoubleOrNull() ?: 0.60,
                growthRelax = config["growthRelax"]?.toBooleanStrictOrNull() ?: true,
                relaxLo = config["relaxLo"]?.toDoubleOrNull() ?: 0.35,
                relaxHi = config["relaxHi"]?.toDoubleOrNull() ?: 0.65,
                ddWin = config["ddWin"]?.toIntOrNull() ?: 250,
                rsiLo = config["rsiLo"]?.toDoubleOrNull() ?: 30.0,
                rsiHi = config["rsiHi"]?.toDoubleOrNull() ?: 55.0,
                rsiSell = config["rsiSell"]?.toDoubleOrNull() ?: 70.0,
                rasWin = config["rasWin"]?.toIntOrNull() ?: 20,
                amountWin = config["amountWin"]?.toIntOrNull() ?: 20,
                volLot = config["volLot"]?.toDoubleOrNull() ?: 100.0,
                minAmountYi = config["minAmountYi"]?.toDoubleOrNull() ?: 0.5,
                topN = config["topN"]?.toIntOrNull() ?: 5,
                minBars = config["minBars"]?.toIntOrNull() ?: 0,
                requireRas = config["requireRas"]?.toBooleanStrictOrNull() ?: true,
                requireMacd = config["requireMacd"]?.toBooleanStrictOrNull() ?: true,
                requireObv = config["requireObv"]?.toBooleanStrictOrNull() ?: true,
                marketAdapt = config["marketAdapt"]?.toBooleanStrictOrNull() ?: true,
                bearishPause = config["bearishPause"]?.toBooleanStrictOrNull() ?: true,
                bullLo = config["bullLo"]?.toDoubleOrNull() ?: 0.45,
                bullHi = config["bullHi"]?.toDoubleOrNull() ?: 0.72,
                bullRsiHi = config["bullRsiHi"]?.toDoubleOrNull() ?: 60.0,
                excludeBroadBaseBuy = config["excludeBroadBaseBuy"]?.toBooleanStrictOrNull() ?: false,
                broadCodes = config["broadCodes"] ?: "",
                strategyText = config["strategyText"] ?: ""
            )
        }
        register("inst_tips") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.InstitutionalTipsNode() }
        register("ma_convergence") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.MaConvergenceNode() }
        register("market_ma_check") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.MarketMaConvergenceCheckNode() }
        register("market_ma_unified") { _, config ->
            val threshold = config["threshold"]?.toDoubleOrNull() ?: 0.02
            val mode = config["checkMode"] ?: "full"
            com.chin.stockanalysis.strategy.topology.nodes.MarketMaUnifiedNode(threshold = threshold, checkMode = mode)
        }
        register("strict_selection") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.StockEvaluationNode(
                convergenceThreshold = config["convergenceThreshold"]?.toDoubleOrNull() ?: 2.5,
                useMA60 = config["useMA60"]?.toBooleanStrictOrNull() ?: true,
                convergenceDurationDays = config["convergenceDurationDays"]?.toIntOrNull() ?: 15,
                convergenceDurationRatio = config["convergenceDurationRatio"]?.toDoubleOrNull() ?: 0.8,
                volumeBreakoutRatio = config["volumeBreakoutRatio"]?.toDoubleOrNull() ?: 1.5,
                minChangePct = config["minChangePct"]?.toDoubleOrNull() ?: 0.0,
                requireChangePct = config["requireChangePct"]?.toBooleanStrictOrNull() ?: false,
                minDrawdownPct = config["minDrawdownPct"]?.toDoubleOrNull() ?: 30.0,
                requireMA60Rising = config["requireMA60Rising"]?.toBooleanStrictOrNull() ?: true,
                maRisingDays = config["maRisingDays"]?.toIntOrNull() ?: 5,
                requireMA250Rising = config["requireMA250Rising"]?.toBooleanStrictOrNull() ?: false,
                useMA250InBullish = config["useMA250InBullish"]?.toBooleanStrictOrNull() ?: false,
                requireCloseAboveConvergenceTop = config["requireCloseAboveConvergenceTop"]?.toBooleanStrictOrNull() ?: false,
                requireOpenBelowMAs = config["requireOpenBelowMAs"]?.toBooleanStrictOrNull() ?: false,
                requireVolumeShrink = config["requireVolumeShrink"]?.toBooleanStrictOrNull() ?: false,
                requireAboveYearLine = config["requireAboveYearLine"]?.toBooleanStrictOrNull() ?: false,
                requireAboveAllMAs = config["requireAboveAllMAs"]?.toBooleanStrictOrNull() ?: true,
                moderateVolumeLower = config["moderateVolumeLower"]?.toDoubleOrNull() ?: 1.2,
                moderateVolumeUpper = config["moderateVolumeUpper"]?.toDoubleOrNull() ?: 1.8,
                lookbackDays = config["lookbackDays"]?.toIntOrNull() ?: 120,
                minPassCount = config["minPassCount"]?.toIntOrNull() ?: 7,
                allowLowAmbush = config["allowLowAmbush"]?.toBooleanStrictOrNull() ?: false,
                allowQuietRise = config["allowQuietRise"]?.toBooleanStrictOrNull() ?: false,
                quietVolumeRatio = config["quietVolumeRatio"]?.toDoubleOrNull() ?: 1.0,
                macroSectorKeywords = config["macroSectorKeywords"]
                    ?.split(",")?.map { it.trim() }?.filter { it.isNotEmpty() } ?: emptyList(),
                allowStableDip = config["allowStableDip"]?.toBooleanStrictOrNull() ?: false,
                // v12 强势延续旁路（2026-09-10）：XML 参数名 strongEnable（与 Python 同键）
                allowStrongContinuation = config["strongEnable"]?.toBooleanStrictOrNull()
                    ?: (config["allowStrongContinuation"]?.toBooleanStrictOrNull() ?: false),
                strongNearHigh = config["strongNearHigh"]?.toDoubleOrNull() ?: 3.0,
                strongVolRatio = config["strongVolRatio"]?.toDoubleOrNull() ?: 1.5,
                strongRsiLo = config["strongRsiLo"]?.toDoubleOrNull() ?: 55.0,
                strongRsiHi = config["strongRsiHi"]?.toDoubleOrNull() ?: 70.0,
                period = config["period"] ?: ""
            )
        }
        register("base_position_guard") { _, config ->
            val period = config["holdingPeriod"] ?: "MID"
            com.chin.stockanalysis.strategy.topology.nodes.BasePositionGuardNode(holdingPeriod = period)
        }

        // 过滤（主力资金）
        register("smart_money_filter") { ctx, config ->
            // 2026-09-29 修（死键）：XML 里写的键名是 minScore，而这里只读 minSignalStrength，
            // 导致所有周期的 minScore 从未生效、实际阈值恒为 55 —— 想放宽到 30、
            // 中线/长线想收紧到 60 全部落空（配置意图 ≠ 实际行为）。现两个键名都认。
            val minSignalStrength = (config["minSignalStrength"] ?: config["minScore"])?.toIntOrNull() ?: 55
            SmartMoneyFilterNode(
                minSignalStrength = minSignalStrength,
                penalty = config["penalty"]?.toDoubleOrNull() ?: 0.0,
                veto = (config["veto"] ?: "true").lowercase() !in listOf("0", "false", "no", "off")
            )
        }

        // K线形态侦测（非关键，透传输入）
        register("candle_pattern") { _, _ ->
            CandlePatternNode()
        }

        // AI
        // 2026-11-30 中线四臂：fallbackOrder 决定 n_ai 兜底顺序（def_first/merge_first/legacy），
        // 与 PC `usecase_pipeline._AI_FALLBACK_ORDERS` 同表；XML 不写时默认 def_first（生产口径）。
        register("ai_predict") { _, config ->
            AIPredictNode(fallbackOrder = config["fallbackOrder"] ?: "def_first")
        }
        // 2026-10-13 Agent 打分节点（题材维度 5 维 = 深度/专家/智能体 multi-agent）。
        // 与 Python usecase_pipeline._agent_score 同构、双端同读 usecases/agent_score_*.xml（单一事实源）。
        register("agent_score") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.AgentScoreNode(
                mode = config["mode"] ?: "expert",
                topK = config["top_k"]?.toIntOrNull() ?: 20,
                useLlm = config["use_llm"] ?: "auto"
            )
        }

        // ══════════ 财务健康筛选（第五部分：排雷 + 优选） ══════════
        register("financial_health") { _, config ->
            val minScore = config["minScore"]?.toIntOrNull() ?: 60
            val maxDebt = config["maxDebtRatio"]?.toDoubleOrNull() ?: 70.0
            // 2026-09-29：透传 veto/penalty，否则 XML 写 veto=false（短线放宽到45且不剔除）不生效
            com.chin.stockanalysis.strategy.topology.nodes.FinancialHealthNode(
                minScore = minScore, maxDebtRatio = maxDebt,
                penalty = config["penalty"]?.toDoubleOrNull() ?: 0.0,
                veto = (config["veto"] ?: "true").lowercase() !in listOf("0", "false", "no", "off")
            )
        }

        // ══════════ 中线量化独有 Node ══════════

        // 中线数据源
        register("adaptive_params") { ctx, _ -> AdaptiveParamsNode() }
        register("multi_period_hot") { ctx, config ->
            val onlyMain = config["onlyMainBoard"]?.toBooleanStrictOrNull() ?: true
            MultiPeriodHotNode(onlyMainBoard = onlyMain)
        }

        // 中线聚合
        register("cross_day_aggregation") { ctx, config ->
            val window = config["windowDays"]?.toIntOrNull() ?: 5
            val topN = config["topN"]?.toIntOrNull() ?: 20
            CrossDayAggregationNode(windowDays = window, topN = topN)
        }

        // 行业相对估值（2026-09-04 新增：科技成长按科技同侪/行业 PE 中位比较，传统行业按行业中位；
        // 只做加权不剔除，供中/长线增强层使用）
        register("sector_relative_pe") { ctx, config ->
            val topRatio = config["topRatio"]?.toDoubleOrNull() ?: 0.75
            val highRatio = config["highRatio"]?.toDoubleOrNull() ?: 2.0
            com.chin.stockanalysis.strategy.topology.nodes.SectorRelativePeNode(
                topRatio = topRatio, highRatio = highRatio)
        }

        // 中线增强
        register("news_strength") { ctx, config ->
            val days = config["lookbackDays"]?.toIntOrNull() ?: 3
            NewsStrengthNode(lookbackDays = days)
        }
        register("rotation_penalty") { ctx, config ->
            // v3：maxCountPerSector 为正名（语义=同板块命中只数阈值），兼容旧名 thresholdDays；
            // leaderExempt=板块内强度前 N 只惩罚减半（默认 2，0=关闭）
            val threshold = config["maxCountPerSector"]?.toIntOrNull()
                ?: config["thresholdDays"]?.toIntOrNull() ?: 3
            val penalty = config["penaltyPerExcess"]?.toIntOrNull() ?: 10
            val leaderExempt = config["leaderExempt"]?.toIntOrNull() ?: 2
            RotationPenaltyNode(
                maxCountPerSector = threshold, penaltyPerExcess = penalty,
                leaderExempt = leaderExempt)
        }

        // 中线过滤
        register("news_guard") { ctx, config ->
            val impact = config["impactThreshold"]?.toIntOrNull() ?: 75
            val sentiment = config["sentimentThreshold"]?.toIntOrNull() ?: -30
            NewsGuardNode(
                impactThreshold = impact, sentimentThreshold = sentiment)
        }

        // 中线交易动作
        register("swap_weak") { ctx, config ->
            val maxH = config["maxHoldings"]?.toIntOrNull() ?: 5
            SwapWeakNode(maxHoldings = maxH)
        }
        register("holding_guard") { ctx, _ -> HoldingGuardNode() }

        // ══════════ 中线补齐 Node ══════════

        register("heat_score") { ctx, _ -> HeatScoreNode() }
        // §37 B 连板闸门（2026-11-05）：config 必须显式逐个透传，否则 XML 参数在 APK 静默失效。
        register("streak_gate") { _, config ->
            StreakGateNode(
                mode = config["mode"] ?: "on",
                sourceNode = config["sourceNode"] ?: "n_ai",
                allowN3 = (config["allowN3"] ?: "true").lowercase() !in listOf("0", "false", "no", "off"),
                hardFilter = (config["hardFilter"] ?: "true").lowercase() !in listOf("0", "false", "no", "off")
            )
        }
        // 个股买共振闸（2026-11-17）：PC smalltools/_resonance_gate(.py)/_resonance_gate_run.py 镜像。
        // 用户口径「买共振出现后还没出现卖点共振」；mode 默认 report（XML 内定）。
        register("resonance_gate") { _, config ->
            ResonanceGateNode(
                mode = config["mode"] ?: "report",
                sourceNode = config["sourceNode"] ?: "n_d5gate",
                minStrong = config["minStrong"]?.toIntOrNull() ?: 3,
                fresh = config["fresh"]?.toIntOrNull() ?: 10,
                resBuyBonus = config["resBuyBonus"]?.toDoubleOrNull() ?: 3.0,
                resPenalty = config["resPenalty"]?.toDoubleOrNull() ?: 0.0
            )
        }
        // 2026-11-18 审查修 P0：leader_concept_boost 此前 APK 未注册 → 三条短线链解析时
        // 跳过节点但保留 Link → 幽灵入度 → 拓扑排序失败 → 整链 0 订单。
        // APK 暂用透传节点保链路可跑（PC 端仍有完整加分逻辑），将来可镜像真实加分。
        register("leader_concept_boost") { _, config ->
            LeaderConceptBoostNode(
                sourceNode = config["sourceNode"] ?: "n_resgate",
                enabled = (config["enabled"] ?: "true").lowercase() !in listOf("0", "false", "no", "off"),
                mode = config["mode"] ?: "priority"
            )
        }
        // 板块位置闸（2026-11-08）：PC `smalltools/_board_pos_gate.py` 的 APK 镜像。
        // mode 默认 report（只记命中量）；切 bonus = 低位+8 / 中位−4 / 高位−12 的独立因子加减分，
        // 只改排序不删票（coef 乘系数为旧口径，仅对照）。
        register("board_pos_gate") { _, config ->
            BoardPosGateNode(
                mode = config["mode"] ?: "report",
                sourceNode = config["sourceNode"] ?: "n_pool"
            )
        }
        // 绿盘强势筛选（2026-11-08）：PC `_green_strong_screen` 的 APK 镜像；
        // config 必须显式逐个透传，否则 XML 参数在 APK 静默失效。
        register("green_strong_screen") { _, config ->
            GreenStrongScreenNode(
                sourceNode = config["sourceNode"] ?: "n_pool",
                maxChg = config["maxChg"]?.toDoubleOrNull() ?: 0.5,
                maTol = config["maTol"]?.toDoubleOrNull() ?: 0.98,
                requireMa60Up = (config["requireMa60Up"] ?: "true").lowercase() !in listOf("0", "false", "no", "off"),
                requireFundamental = (config["requireFundamental"] ?: "false").lowercase() in listOf("1", "true", "yes", "on"),
                bonus = config["bonus"]?.toDoubleOrNull() ?: 0.0,
                dropUnhit = (config["dropUnhit"] ?: "false").lowercase() in listOf("1", "true", "yes", "on")
            )
        }
        register("generate_orders") { ctx, config ->
            val maxH = config["maxHoldings"]?.toIntOrNull() ?: 5
            val orderType = config["orderType"] ?: "MidTermQuant"
            // 体系四周期差异化仓位（账户%）：15/3、短波25/6、中线40/10、长线50/15
            val totalRatio = config["totalCapRatio"]?.toDoubleOrNull() ?: 12.5
            val singleRatio = config["singlePositionRatio"]?.toDoubleOrNull() ?: 5.0
            GenerateOrdersNode(
                maxHoldings = maxH,
                orderType = orderType,
                totalCapRatio = totalRatio,
                singlePositionRatio = singleRatio,
                // 2026-09-18：直达订单字段可配（默认机构保送 instBuyHits；资金流 DAG 传 ffDirectHits）
                directField = config["directField"] ?: "instBuyHits",
                // 2026-09-19：bypass（可跳过 trend/pattern/idiom 拦截）+ maxPos60（高位追高闸）
                bypass = (config["bypass"] ?: "").split(",")
                    .map { it.trim().lowercase() }.filter { it.isNotBlank() }.toSet(),
                maxPos60 = config["maxPos60"]?.toDoubleOrNull(),
                // 2026-11-01 四相链：E 相是根节点（无入边），必须按 sourceNode 取上游；
                // orderType 未显式给出时回落到 usecase 声明（9 个 usecase 各不同）
                sourceNode = config["sourceNode"] ?: "",
                orderTypeExplicit = config["orderType"]
            )
        }
        register("position_merge") { ctx, _ -> PositionMergeNode() }
        register("bg_manager") { ctx, _ -> BackgroundManagerNode() }
        register("fitting_save") { ctx, _ -> FittingSaveNode() }

        // ══════════ 月内机构买入检测（2026-09-17 用户需求） ══════════
        // 对全池（三周期+ETF全行业扫描+ETFtop5+实仓）检测近35天披露的十大流通股东
        // 主力行为分阶段识别（建仓/拉升/洗盘/出货，2026-09-19 用户需求）：
        // 补齐此前只有「主力建仓」的缺口；与 PC 侧 smalltools/_main_force.py::detect() 同口径同阈值，
        // 也与做T侧 InstIntent 枚举语义一致，但面向**全市场选股**。
        register("main_force_stage") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.MainForceStageNode(
                sourceNode = config["sourceNode"] ?: "n_direction",
                topN = config["topN"]?.toIntOrNull() ?: 120,
                withFlow = (config["withFlow"] ?: "1") != "0"
            )
        }

        // 主力连续性二次过滤（2026-10-12 用户需求）：PC 引擎执行真实过滤，APK 端为安全透传桥节点
        register("main_force_continuity") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.MainForceContinuityNode(
                sourceNode = config["sourceNode"] ?: "n_smart"
            )
        }

        // ══════════ 复盘沉淀节点 A/D（2026-09-25 用户需求） ══════════
        // A cyclical_tag：周期股标记。**回测已证：周期反转判据能预测业绩反转，
        //   但预测不了股价收益**（TURN 组中位 +16.59% vs 基准 +15.23%，胜率还更低）
        //   → 本节点恪守结论：只打标签、不改分数、不剔除。
        //   与 PC 侧 smalltools/_review_nodes.py::cyclical_turn() 同口径。
        register("cyclical_tag") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.CyclicalTagNode(
                roeLow = config["roeLow"]?.toDoubleOrNull() ?: 8.0
            )
        }
        // D pick_reason：选中理由汇总（主力阶段/财务/周期标签 → 结构化可读理由），
        //   与 PC 侧 _review_nodes.py::explain_pick() 同口径。
        register("pick_reason") { _, _ ->
            com.chin.stockanalysis.strategy.topology.nodes.PickReasonNode()
        }

        // B main_force_score：主力阶段接**主链**的桥。
        //   MainForceStageNode 输出 JSONObject(rows)，而 12 条主链走 MergedSignalPool，
        //   两者类型不通、不能直接 Link 串接 —— 本节点消费 stageOutputs["main_force_stage"]
        //   后调整 StrategySignal.strength 并把理由写进 reason。
        //   分数为回测标定值（2026-09-25 修订：DUMP -8 只扣分，
        //   仅「高位 chg20>=20 + 放量滞涨 conf>=0.8」才硬剔除；WASH +9 / BUILD +5 / PULL 0 且追高 -3）。
        //   依据 smalltools/_mf_dump_backtest.py：DUMP 整体 fwd5 +0.81%（优于基线），
        //   只有高位放量滞涨子集 fwd5 -3.12%、下跌概率 68.6%。
        register("main_force_score") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.MainForceScoreNode(
                env = config["env"] ?: "oscillation",
                dropDump = (config["dropDump"] ?: "1") != "0"
            )
        }

        // 机构增持；命中票保送 generate_orders（JSONObject 输入分支），命中即 view log
        // 红色标注（🚨）。与 Python usecase_pipeline.py inst_buy_recent 同口径。
        register("inst_buy_recent") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.InstBuyRecentNode(
                sourceNode = config["sourceNode"] ?: "n_inst_pool",
                topN = config["topN"]?.toIntOrNull() ?: 80,
                noticeDays = config["noticeDays"]?.toLongOrNull() ?: 35L,
                endDays = config["endDays"]?.toLongOrNull() ?: 130L
            )
        }

        // ★ 超级权限闸（priority level = 0，2026-09-19 用户需求）：
        // 国家队(汇金/证金/国新/梧桐树) + 社保养老 **同时** 在近 7 天披露买入 → 直达订单
        // （跳过趋势/形态/口诀三重拦截）。与 Python usecase_pipeline.py super_holder_gate 同口径。
        register("super_holder_gate") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.SuperHolderGateNode(
                sourceNode = config["sourceNode"] ?: "n_inst_buy",
                noticeDays = config["noticeDays"]?.toIntOrNull() ?: 7,
                requireBoth = (config["requireBoth"] ?: "true").lowercase() != "false",
                level = config["level"]?.toIntOrNull() ?: 0,
                mode = config["mode"] ?: "recent"
            )
        }

        // ETF 资金流共振（priority level = 1，2026-09-19 用户需求）：
        // ETF 净流入方向 + 板块放量大阳线（主力建仓）→ 直达订单；
        // 权限低于三机构同时持有(level=0)，高于通用资金流直达(level=4)。
        // 与 Python usecase_pipeline.py:etf_flow_leader 同口径。
        register("etf_flow_leader") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfFlowLeaderNode(
                topN = config["topN"]?.toIntOrNull() ?: 10,
                bigYangPct = config["bigYangPct"]?.toDoubleOrNull() ?: 5.0,
                volRatio = config["volRatio"]?.toDoubleOrNull() ?: 1.8,
                lowPos = config["lowPos"]?.toDoubleOrNull() ?: 10.0,
                level = config["level"]?.toIntOrNull() ?: 1
            )
        }

        // 新闻情报上下文（2026-09-19 用户需求）：当日累积快讯 → 板块关键词 + 多空情绪。
        register("news_context") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.NewsContextNode(
                topN = config["topN"]?.toIntOrNull() ?: 12
            )
        }

        // 背离确认 + 趋势K线法则（2026-09-19 用户需求①，标注/增强节点，只标注不否决）。
        register("reversal_confirm") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.ReversalConfirmNode(
                lookback = config["lookback"]?.toIntOrNull() ?: 60
            )
        }

        // ══════════ 资金流选股（2026-09-18 用户需求） ══════════
        // 板块资金流榜 → 个股资金流 v2.1 双层评分 → 级别闸（level 1~4，4=直达生成订单）。
        // 规则/参数在 assets/usecases/fund_flow_pipeline.xml（双端同源）；与 Python
        // usecase_pipeline.py 的 fund_flow_* 节点同口径（见 FundFlowNodes.kt）。
        register("fund_flow_sector") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.FundFlowSectorNode(
                topN = config["topN"]?.toIntOrNull() ?: 15
            )
        }
        register("fund_flow_screen") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.FundFlowScreenNode(
                topN = config["topN"]?.toIntOrNull() ?: 20,
                minScore = config["minScore"]?.toDoubleOrNull() ?: 4.0,
                scanCap = config["scanCap"]?.toIntOrNull() ?: 600
            )
        }
        register("fund_flow_level") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.FundFlowLevelNode(
                level = config["level"]?.toIntOrNull() ?: 2
            )
        }

        // 主力建仓 + 机构资金 直达命中 精选（2026-09-27 用户需求）：
        // 聚合 instBuyHits/superDirectHits/ffDirectHits/efDirectHits，按 fwd5>0 概率重排，掐 ≤maxHoldings。
        // 与 Python usecase_pipeline.py:mf_focus_consolidate 同口径（main_force_focus_pipeline.xml 的 n_mf_consol）。
        register("mf_focus_consolidate") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.MfFocusConsolidateNode(
                maxHoldings = config["maxHoldings"]?.toIntOrNull() ?: 3,
                lambda = config["lambda"]?.toDoubleOrNull() ?: 20.0,
                sourceNode = config["sourceNode"] ?: "n_merge"
            )
        }

        // ══════════ Hardcode 补齐 Node（HardcodeCompatNodes.kt） ══════════

        // 候选池过滤（所有周期共用）
        register("candidate_pool") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.CandidatePoolNode() }

        // Zipline 因子预计算（短线专用）
        register("zipline_factor") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.ZiplineFactorNode() }

        // 板块精选池（中线专用）
        register("sector_stock_pool") { _, config ->
            val dims = (config["hotDims"] ?: "today")
                .split(",").map { it.trim() }.filter { it.isNotEmpty() }
            com.chin.stockanalysis.strategy.topology.nodes.SectorStockPoolNode(hotDims = dims)
        }

        // 防守高息（中线/长线，熊市/震荡时启动）
        register("defensive_dividend") { _, config ->
            val maxPb = config["maxPb"]?.toDoubleOrNull() ?: 1.5
            val maxDebt = config["maxDebt"]?.toDoubleOrNull() ?: 70.0
            val maxCand = config["maxCandidates"]?.toIntOrNull() ?: 5
            val maxPerSec = config["maxPerSector"]?.toIntOrNull() ?: 2
            com.chin.stockanalysis.strategy.topology.nodes.DefensiveDividendNode(
                maxPb = maxPb, maxDebt = maxDebt, maxCandidates = maxCand, maxPerSector = maxPerSec)
        }

        // 数据导入检查（所有周期，Layer 0 首节点）
        register("data_import") { _, config ->
            val days = config["days"]?.toIntOrNull() ?: 60
            val minSnaps = config["minSnapshots"]?.toIntOrNull() ?: 100
            com.chin.stockanalysis.strategy.topology.nodes.DataImportNode(days = days, minSnapshots = minSnaps)
        }

        // 盘中 K 线分析（交易时段自动获取分钟线，计算 VWAP/均线/量能指标）
        register("intraday_analysis") { _, config ->
            val interval = config["intervalMin"]?.toIntOrNull() ?: 5
            val minBars = config["minBars"]?.toIntOrNull() ?: 5
            com.chin.stockanalysis.strategy.topology.nodes.IntradayAnalysisNode(
                intervalMin = interval, minBars = minBars
            )
        }

        // T+1 自动卖出（短线专用）
        register("t1_auto_sell") { _, config ->
            val stopLoss = config["stopLossPct"]?.toDoubleOrNull() ?: -2.0
            val takeProfit = config["takeProfitPct"]?.toDoubleOrNull() ?: 3.0
            com.chin.stockanalysis.strategy.topology.nodes.T1AutoSellNode(
                stopLossPct = stopLoss, takeProfitPct = takeProfit
            )
        }

        // 跨 Tab 发布（短线/中线共用）
        register("crosstab_publish") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.CrossTabPublishNode() }

        // ══════════ 做T Pipeline Node（TTradePipelineNodes.kt） ══════════

        register("t_trade_import") { _, _ -> TTradeImportNode() }
        register("t_holdings_load") { _, config ->
            val pt = config["periodType"] ?: ""
            THoldingsLoadNode(periodType = pt)
        }
        register("t_inst_intent") { _, _ -> TInstIntentNode() }
        register("t_signal_synthesize") { _, config ->
            val minConf = config["minConfidence"]?.toDoubleOrNull() ?: 0.3
            TSignalSynthesizeNode(minConfidence = minConf)
        }
        register("t_recommend_save") { _, _ -> TRecommendSaveNode() }

        // ══════════ v6：先判方向再定周期 + 行业季节日历 + 龙头跟踪 ══════════
        register("direction_label") { _, config ->
            val exclude = config["exclude"] ?: "DOWNTREND,OSCILLATION"
            val penalty = config["penalty"]?.toIntOrNull() ?: 25
            com.chin.stockanalysis.strategy.topology.nodes.DirectionLabelNode(
                exclude = exclude.split(",").map { it.trim() }.filter { it.isNotEmpty() },
                penalty = penalty
            )
        }
        register("seasonality_boost") { _, config ->
            val mult = config["multiplier"]?.toDoubleOrNull() ?: 1.0
            com.chin.stockanalysis.strategy.topology.nodes.SeasonalityBoostNode(multiplier = mult)
        }
        register("leader_track") { _, config ->
            val bonus = config["bonus"]?.toIntOrNull() ?: 8
            val onlyMain = config["onlyMainline"]?.toBooleanStrictOrNull() ?: true
            com.chin.stockanalysis.strategy.topology.nodes.LeaderTrackNode(
                bonus = bonus, onlyMainline = onlyMain)
        }

        // ══════════ 实仓分析 Pipeline Node ══════════
        register("real_holding_eval") { _, _ -> RealHoldingAnalysisNode() }
        register("a_market_analysis") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.AMarketAnalysisNode() }

        // ══════════ 市场公共研判 Pipeline（大盘多周期研判→风格轮动→板块强弱） ══════════
        register("style_rotation") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.StyleRotationNode() }
        register("sector_strength") { _, _ ->
            com.chin.stockanalysis.strategy.topology.nodes.SectorStrengthNode()
        }
        register("market_direction") { _, _ ->
            com.chin.stockanalysis.strategy.topology.nodes.MarketDirectionNode()
        }
        // 2026-09-29 四指数起点归一化偏离检测（Python 端 usecase_pipeline._index_deviation 同构）
        //   科创50/创业板 相对上证累计偏离 → 科技仓位倾斜（REDUCE 降仓 / ADD 加仓 / NEUTRAL）
        //   APK 本地无指数日K时该节点优雅降级返回 NEUTRAL，不阻塞主链。
        register("index_deviation") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.IndexDeviationNode(
                base = config["base"] ?: "sh000001",
                tech = config["tech"] ?: "sh000688,sz399006",
                thrHot = config["thrHot"]?.toDoubleOrNull() ?: 10.0,
                thrCold = config["thrCold"]?.toDoubleOrNull() ?: -8.0,
                slopeDays = config["slopeDays"]?.toIntOrNull() ?: 20
            )
        }
        // 2026-11-15 三维背离检测（Python 端 smalltools/_divergence.py 同构）
        //   价格↔MACD(DIF)/OBV/RSI(6) 三维顶/底背离；输出 stageOutputs["n_divergence"]，供选股打分节点消费。
        //   code 留空则从 input（候选代码）取；缺日K/不足 40 根优雅降级。
        register("divergence") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.DivergenceNode(
                code = config["code"] ?: "",
                maxBars = config["maxBars"]?.toIntOrNull() ?: 260
            )
        }
        // 2026-11-20 拉高出货风险识别（Python _distribution_risk.py 镜像，供多 usecase 共用）
        register("distribution_risk") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.DistributionRiskNode(
                mode = config["mode"] ?: "report",
                sourceNode = config["sourceNode"] ?: "",
                highCut = config["highCut"]?.toDoubleOrNull() ?: 5.0,
                midCut = config["midCut"]?.toDoubleOrNull() ?: 2.5
            )
        }
        register("stock_deep_analysis") { _, _ ->
            com.chin.stockanalysis.strategy.topology.nodes.StockDeepAnalysisNode()
        }
        register("t_trade_eval") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.TTradeEvalNode() }

        // ══════════ 持仓管理最大闭环（holdings_management usecase · 2026-10-11） ══════════
        // 与 PC 端 smalltools/_holdings_mgmt.py 同源（同一份 usecases/holdings_management_usecase.xml）。
        // 做T信号由 t_trade_pipeline 步骤（TTradeEngine/DagTradeExecutor）产出，已在后台常驻；
        // 以下覆盖持仓侧节点：载入/阈值/减仓/解套/加仓/板块/主力/加息闸/变盘闸/出口管制闸/清仓闸/同步/推送。
        register("hm_load_holdings") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmLoadHoldingsNode() }
        register("hm_holding_check") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmHoldingCheckNode() }
        register("hm_mainforce_check") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmMainforceCheckNode() }
        register("hm_trim_check") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmTrimCheckNode() }
        register("hm_unwind_check") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmUnwindCheckNode() }
        register("hm_add_signal") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmAddSignalNode() }
        register("hm_sector_check") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmSectorCheckNode() }
        register("hm_fedhike_gate") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmFedhikeGateNode() }
        register("hm_regime_gate") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmRegimeGateNode() }
        register("hm_export_gate") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmExportGateNode() }
        register("hm_force_clear") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmForceClearNode() }
        register("hm_sync") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmSyncNode() }
        register("hm_publish") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HmPublishNode() }

        // ══════════ 持仓信号三合一（signal_*_pipeline.xml，2026-10-11，exe/apk 通用） ══════════
        register("signal_load") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalLoadNode() }
        register("signal_sel_compute") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalSelComputeNode() }
        register("signal_sel_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalSelOutputNode() }
        register("signal_tt_compute") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalTtComputeNode() }
        register("signal_tt_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalTtOutputNode() }
        register("signal_un_compute") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalUnComputeNode() }
        register("signal_un_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SignalUnOutputNode() }

        // ══════════ 开盘跳空缺口做T信号（tt_gap_pipeline.xml，2026-10-21；exe/apk 共用）═══════════
        // C(缺口规则 gapTDecision) 为核心 + A(技术面快照) 反向否决，与 PC smalltools/_tt_gap.py 同一公式（回测最优 ENS_CA）。
        // 三节点：载入(复用 signal_load 同口径) → 计算 → 输出(落库 source=TT_GAP)，APK 端可独立生成信号。
        register("tt_gap_load") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.TtGapLoadNode() }
        register("tt_gap_compute") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.TtGapComputeNode() }
        register("tt_gap_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.TtGapOutputNode() }

        // ══════════ 波段底线扫描（swing_bottom_pipeline.xml，2026-10-22；exe/apk 共用）═══════════
        register("swing_bottom_load") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SwingBottomLoadNode() }
        register("swing_bottom_compute") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SwingBottomComputeNode() }
        register("swing_bottom_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SwingBottomOutputNode() }

        // ══════════ WBO 短线主战场（wbo_short_pipeline.xml，2026-11-26；exe/apk 共用）═══════════
        // 2026-12-08：PC 短线也改走 UseCaseRunner("wbo_short") → XML 参数成为两端唯一事实源，
        // 这里必须把 config 透传给节点（旧版 `{ _, _ -> WboLoadNode() }` 丢弃参数）。
        register("wbo_load") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.WboLoadNode(
                lookbackDays = config["lookbackDays"]?.toIntOrNull() ?: 3,
                maxItems = config["maxItems"]?.toIntOrNull() ?: 5,
                mainBoardOnly = (config["mainBoardOnly"] ?: "true").lowercase() != "false"
            )
        }
        register("wbo_scan") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.WboScanNode() }
        register("wbo_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.WboOutputNode() }
        // 2026-12-06 P0：三条 short_term_*_pipeline.xml 的 wbo_load→n_ambush_pool→wbo_scan
        // 之前在 APK 没有注册 → createNode 返回 null、短线链断链。PC 同式镜像见 AmbushPoolNode。
        register("ambush_pool") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.AmbushPoolNode(
                minPool = config["minPool"]?.toIntOrNull() ?: 3,
                requireResonance = (config["requireResonance"] ?: "true").lowercase() != "false",
                enabled = (config["enabled"] ?: "true").lowercase() != "false"
            )
        }
    // 高股息周期股埋伏（2026-10-27）：读 PC 同步的 data/_dividend_watch.json 缓存展示
    register("dividend_scan") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.DividendScanNode() }
    register("dividend_output") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.DividendOutputNode() }
    // 长线价值闸（2026-11-29）：PC _long_value_gate.py 的 Kotlin 镜像，phase_c_score_long_pipeline.xml 使用
    register("long_value_gate") { _, config ->
        com.chin.stockanalysis.strategy.topology.nodes.LongValueGateNode(
            sourceNode = config["sourceNode"] ?: "n_screen",
            minDivYield = config["minDivYield"]?.toDoubleOrNull() ?: 4.0,
            minDivFinRatio = config["minDivFinRatio"]?.toDoubleOrNull() ?: 1.0,
            // 2026-12-01 起缺参默认 false（生产已放开行业限定，手册 §148.9）
            cyclicalOnly = (config["cyclicalOnly"] ?: "false").lowercase() != "false",
            sectorBlacklist = (config["sectorBlacklist"] ?: "").split(",")
                .map { it.trim() }.filter { it.isNotEmpty() }.toSet()
        )
    }

        // ══════════ 九转 + 大盘闸（nine_turn_pipeline.xml，2026-10-25；exe/apk 共用）═══════════
        // 统计依据：TD9 基础 T+5 胜率 53.1%，但指数 MA20 上方 44.6%/-0.41%（负期望）→
        // requireBelowMa20=true 硬拦；当日跌>2% 盈亏比仅 0.75 → maxDayDrop 排除自由落体。
        // 详见 docs/经验笔记.md 第七节 / smalltools/_nine_turn.py。
        register("nine_turn_scan") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.NineTurnScanNode(
                minTd = config["minTd"]?.toIntOrNull() ?: 9,
                topN = config["topN"]?.toIntOrNull() ?: 6,
                indexCode = config["indexCode"] ?: "sh000001",
                requireBelowMa20 = (config["requireBelowMa20"] ?: "true").lowercase() != "false",
                maxDayDrop = config["maxDayDrop"]?.toDoubleOrNull() ?: -3.5,
                indexTdBonus = config["indexTdBonus"]?.toIntOrNull() ?: 7
            )
        }

        // ══════════ 启动前扫描 + 暴跌后龙头恢复（pre_launch/crash_recovery；PC 预计算 JSON 镜像，APK 展示）═══════════
        register("pre_launch_load") { _, _ -> PreLaunchLoadNode() }
        register("pre_launch_compute") { _, _ -> PreLaunchComputeNode() }
        register("pre_launch_output") { _, _ -> PreLaunchOutputNode() }
        register("crash_recovery_load") { _, _ -> CrashRecoveryLoadNode() }
        register("crash_recovery_compute") { _, _ -> CrashRecoveryComputeNode() }
        register("crash_recovery_output") { _, _ -> CrashRecoveryOutputNode() }

        register("holding_diagnostic") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HoldingDiagnosticNode() }
        register("holding_prediction") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.HoldingPredictionNode() }
        register("sector_leader_analysis") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.SectorLeaderAnalysisNode() }
        register("market_sector_leaders") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.MarketSectorLeadersNode() }

        // ══════════ 涨停/跌停密度变盘信号（2026-09-28；与 Python usecase_pipeline._limit_stats_node 同构）══════════
        // 运行期用 Room daily_snapshot 算 tradeDate 当日涨跌停占比 → regime/bias/adjust；
        // 同时由 UseCaseLoader.run() eager 注入，保证每个 usecase 都吃到（无需逐个 XML 加节点）。
        register("limit_stats") { _, _ -> com.chin.stockanalysis.strategy.topology.nodes.LimitStatsNode() }

        // ══════════ ETF 低位低吸（etf_dip usecase · 与三周期同构的 XML 单一源） ══════════
        // 规则/参数在 assets/usecases/etf_dip_pipeline.xml，APK 与 AutoQuant Python 引擎共用同一 XML
        register("etf_gate") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfGateNode(
                indexCode = config["indexCode"] ?: "sh000300",
                maFast = config["maFast"]?.toIntOrNull() ?: 20,
                maSlow = config["maSlow"]?.toIntOrNull() ?: 60,
                minSnapshots = config["minSnapshots"]?.toIntOrNull() ?: 60
            )
        }
        register("etf_dip_signal") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfDipSignalNode(
                ddLo = config["ddLo"]?.toDoubleOrNull() ?: -25.0,
                ddHi = config["ddHi"]?.toDoubleOrNull() ?: -12.0,
                rsiMax = config["rsiMax"]?.toDoubleOrNull() ?: 30.0,
                requireAbove250 = config["above250"]?.toBooleanStrictOrNull() ?: true,
                upCloseOrRsiTurn = config["upCloseOrRsiTurn"]?.toBooleanStrictOrNull() ?: true,
                notNew5 = config["notNew5"]?.toBooleanStrictOrNull() ?: true,
                ddWin = config["ddWin"]?.toIntOrNull() ?: 60,
                maYear = config["maYear"]?.toIntOrNull() ?: 250,
                minSnapshots = config["minSnapshots"]?.toIntOrNull() ?: 900,
                watchDdMax = config["watchDdMax"]?.toDoubleOrNull() ?: -8.0,
                watchRsiMax = config["watchRsiMax"]?.toDoubleOrNull() ?: 45.0
            )
        }
        // 恐慌日抄底 dip_buy（规则/参数在 assets/usecases/dip_buy_pipeline.xml，双端同源）
        register("dip_market_gate") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.DipMarketGateNode(
                streakReq = config["streakDown"]?.toIntOrNull() ?: 3,
                p5Drop = config["p5Drop"]?.toDoubleOrNull() ?: -6.0,
                dayDrop = config["dayDrop"]?.toDoubleOrNull() ?: -1.5
            )
        }
        register("dip_stock_signal") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.DipStockSignalNode(
                hotDays = config["ret60Days"]?.toIntOrNull() ?: 60,
                hotRatio = config["hotRatio"]?.toDoubleOrNull() ?: 0.35,
                streakReq = config["streakDown"]?.toIntOrNull() ?: 3,
                deepDrop = config["deepDrop"]?.toDoubleOrNull() ?: -6.0,
                volShrink = config["volShrink"]?.toDoubleOrNull() ?: 0.9,
                streakNoShrink = config["streakNoShrink"]?.toIntOrNull() ?: 0,
                altStreak = config["altStreak"]?.toIntOrNull() ?: 0,
                altDrop = config["altDrop"]?.toDoubleOrNull() ?: 12.0,
                altRsiMax = config["altRsiMax"]?.toDoubleOrNull() ?: 25.0,
                altWrMin = config["altWrMin"]?.toDoubleOrNull() ?: 80.0,
                topN = config["topN"]?.toIntOrNull() ?: 6
            )
        }
        register("dip_exit_policy") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.DipExitPolicyNode(
                tp = config["tp"]?.toDoubleOrNull() ?: 4.0,
                sl = config["sl"]?.toDoubleOrNull() ?: -2.5,
                hold = config["hold"]?.toIntOrNull() ?: 3
            )
        }
        // 热门板块埋伏 sector_ambush（规则/参数在 assets/usecases/sector_ambush_pipeline.xml，双端同源）
        register("sector_ambush_signal") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.SectorAmbushSignalNode(
                topSectors = config["topSectors"]?.toIntOrNull() ?: 10,
                inflowSectors = config["inflowSectors"]?.toIntOrNull() ?: 10,
                bullMin = config["bullMin"]?.toIntOrNull() ?: 2,
                bullMax = config["bullMax"]?.toIntOrNull() ?: 3,
                maShort = config["maShort"]?.toIntOrNull() ?: 5,
                maMid = config["maMid"]?.toIntOrNull() ?: 10,
                maLong = config["maLong"]?.toIntOrNull() ?: 20,
                volExpand = config["volExpand"]?.toDoubleOrNull() ?: 1.2,
                volExpandMax = config["volExpandMax"]?.toDoubleOrNull() ?: 3.0,
                requireObvUp = config["requireObvUp"]?.toBoolean() ?: true,
                requireWash = config["requireWash"]?.toBoolean() ?: true,
                ddWin = config["ddWin"]?.toIntOrNull() ?: 60,
                dd60Lo = config["dd60Lo"]?.toDoubleOrNull() ?: -25.0,
                dd60Hi = config["dd60Hi"]?.toDoubleOrNull() ?: -1.0,
                minSnapshots = config["minSnapshots"]?.toIntOrNull() ?: 60,
                scanCap = config["scanCap"]?.toIntOrNull() ?: 400,
                topN = config["topN"]?.toIntOrNull() ?: 10,
                lookbackDays = config["lookbackDays"]?.toIntOrNull() ?: 20,
                universe = config["universe"] ?: "hot_sector",
                industryOnly = config["industryOnly"]?.toBoolean() ?: true,
                baseThemes = config["baseThemes"] ?: "宽基",
                excludeStar = config["excludeStar"]?.toBoolean() ?: true,
                minETF = config["minETF"]?.toIntOrNull() ?: 1,
                trendGateMA = config["trendGateMA"]?.toIntOrNull() ?: 60,
                trendGateMinMom20 = config["trendGateMinMom20"]?.toDoubleOrNull() ?: -6.0
            )
        }
        register("etf_exit_policy") { _, config ->
            com.chin.stockanalysis.strategy.topology.nodes.EtfExitPolicyNode(
                tp = config["tp"]?.toDoubleOrNull() ?: 6.0,
                sl = config["sl"]?.toDoubleOrNull() ?: -3.0,
                hold = config["hold"]?.toIntOrNull() ?: 30,
                topApproach = config["topApproach"]?.toIntOrNull() ?: 3,
                topWatch = config["topWatch"]?.toIntOrNull() ?: 5,
                // 2026-10-27：minScore 必须显式透传，否则 XML 里的质量分门槛在 APK 端静默失效
                minScore = config["minScore"]?.toDoubleOrNull() ?: 55.0,
                strategyText = config["strategyText"] ?: ""
            )
        }

        Log.i(TAG, "Node 注册完成: ${factories.keys}")
    }

    /**
     * 注册自定义 Node 工厂。
     */
    fun register(moduleType: String, factory: (Context, Map<String, String>) -> PipelineNode<*, *>) {
        factories[moduleType] = factory
    }

    /**
     * 注入策略列表（供 strategy:xxx 类型的 Node 使用）。
     */
    fun registerStrategies(strategies: List<Strategy>) {
        for (s in strategies) {
            strategyMap[s.id] = s
        }
        Log.i(TAG, "策略注册完成: ${strategyMap.keys}")
    }

    /**
     * 创建 Node 实例。
     *
     * @param moduleType XML 中的 module 属性值
     * @param config XML 中的 <param> 配置
     * @param context Android Context
     * @return Node 实例，失败返回 null
     */
    fun createNode(moduleType: String, config: Map<String, String>, context: Context): PipelineNode<*, *>? {
        // 策略 Node: module="strategy:ma_golden_cross"
        if (moduleType.startsWith("strategy:")) {
            val strategyId = moduleType.removePrefix("strategy:")
            val strategy = strategyMap[strategyId]
            if (strategy != null) {
                return StrategyNode(strategy)
            } else {
                Log.e(TAG, "未找到策略: $strategyId (可用: ${strategyMap.keys})")
                return null
            }
        }

        // 内置 Node
        val factory = factories[moduleType]
        if (factory != null) {
            return try {
                factory.invoke(context, config)
            } catch (e: Exception) {
                Log.e(TAG, "创建 Node 失败: $moduleType — ${e.message}")
                null
            }
        }

        Log.e(TAG, "未知的 module 类型: $moduleType")
        return null
    }

    /**
     * 列出所有已注册的 module 类型。
     */
    fun listModules(): Set<String> = factories.keys + strategyMap.keys.map { "strategy:$it" }
}
