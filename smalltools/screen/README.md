# `smalltools/screen` — 选股池与闸门

池维护、热度榜、质量/趋势/轮次闸、策略路由（选股主干）

- 脚本数：**43**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `ambush_rank.py` | 📡 雷达 TOP10 —— 多路聚合打分（2026-11-05） | `python smalltools/screen/ambush_rank.py` |
| `auction.py` | 集合竞价 L1 因子（2026-10-28）—— 只用 Level-1 就能算的两件事 | `python smalltools/screen/auction.py` |
| `auction_leader.py` | 集合竞价龙头识别（smalltools 算法单一事实源，2026-11-05）。 | `python smalltools/screen/auction_leader.py` |
| `bench_gate.py` | 大盘闸（2026-11-16 用户口径，**双端统一单一事实源**）。 | `python smalltools/screen/bench_gate.py` |
| `big_yang_low_pos.py` | 低位埋伏识别：首根放量大阳线 + 板块共振 → 后续上涨概率（2026-10-25 新增） | `python smalltools/screen/big_yang_low_pos.py` |
| `bull_bear_anchor.py` | 牛熊转折闸门（2026-11-26）：参考 E:/Android/refer_docs/牛熊转折与选股防套框架.md。 | `python smalltools/screen/bull_bear_anchor.py` |
| `candidate_resonance_filter.py` | DAG 候选 → 共振+趋势二次过滤（2026-11-18 用户Q3）。 | `python smalltools/screen/candidate_resonance_filter.py` |
| `daily_active_pool.py` | 每日活跃池发现 —— 用「榜单 Top」替代「全市场 56 页快照」的开盘前轻量流程。 | `python smalltools/screen/daily_active_pool.py` |
| `dual_strategy_by_board.py` | 按板块类型分策略（2026-11-23 定案）—— 用户口径"不同票不同操作"。 | `python smalltools/screen/dual_strategy_by_board.py` |
| `etf_buy.py` | ETF 专买算法：2015-01-01 至今 全历史回溯拟合（首版 v0.1） | `python smalltools/screen/etf_buy.py` |
| `etf_holdings.py` | 核心指数 ETF 重仓股跟踪 → 「低位埋伏」候选池（原型）。 | `python smalltools/screen/etf_holdings.py` |
| `gate_cut_analysis.py` | 闸门砍掉的信号盈亏分析（2026-11-22）—— 回答"砍掉的是不是亏损的"。 | `python smalltools/screen/gate_cut_analysis.py` |
| `hk_sectors.py` | 港股各板块涨跌 -> A股影响（2026-10-07 新增）。 | `python smalltools/screen/hk_sectors.py` |
| `hold_age.py` | 持仓「年龄」闸门（2026-11-11）—— 防止 T+0 新仓被当成套牢盘。 | —（库模块） |
| `hot_focus.py` | 用户点名的「近期热点关注」清单（2026-10-25）。 | `python smalltools/screen/hot_focus.py` |
| `hot_stock_pool.py` | 累积股票池 hot_stock_pool.json（2026-11-11 新建，用户口径）。 | `python smalltools/screen/hot_stock_pool.py` |
| `inst_holdings.py` | 机构持续加仓 —— 季报数据抓取 + 机构/散户判定（规则出处《机构持续加仓自动选股池.txt》）。 | `python smalltools/screen/inst_holdings.py` |
| `kc_dump_sector.py` | 科创50「下杀」之后该切哪个板块 —— 事件研究（2026-10-30）。 | `python smalltools/screen/kc_dump_sector.py` |
| `kechuang_gate_verify.py` | 科创50闸门验证（2026-11-23）—— 回答用户疑问：大盘跌时个股跟跌，为何wave反而更好？ | `python smalltools/screen/kechuang_gate_verify.py` |
| `launch_signal.py` | 主力启动信号识别（参考 股票启动信号识别与案例复盘.md 四维共振框架）。 | `python smalltools/screen/launch_signal.py` |
| `momentum_chase.py` | 强势股「追涨/打板」规则骨架（2026-12-01，PC 单一事实源；APK 待同式镜像）。 | —（库模块） |
| `placement_gate.py` | 事件拦截闸（2026-10-31）：定增计划等「一票否决」事件，可扩展。 | `python smalltools/screen/placement_gate.py` |
| `pool_filters.py` | 股票池/信号硬过滤 —— 与 Kotlin common pipeline 过滤节点对齐 + 归因改进。 | —（库模块） |
| `pool_maintain.py` | 核心池维护：审计 + 剔除 ST/退市风险 + 补齐热点龙头。 | `python smalltools/screen/pool_maintain.py` |
| `pre_launch_scanner.py` | （无 docstring） | `python smalltools/screen/pre_launch_scanner.py` |
| `pullback_strategy.py` | 回踩低吸策略验证（短线专用买点重构候选）。 | `python smalltools/screen/pullback_strategy.py` |
| `quality_gate.py` | 选股质量闸门（2026-11-07 样本外正向规则落地，软降权不删票）。 | `python smalltools/screen/quality_gate.py` |
| `quant_positions.py` | 量化持仓（模拟盘）—— 精选池自动买卖（2026-09-23 用户需求 ②）。 | `python smalltools/screen/quant_positions.py` |
| `regime_gate.py` | 大盘 regime 闸门 + 高PE降权（2026-10-11）。 | —（库模块） |
| `regime_pick_rank.py` | 大盘下跌期的候选优先序（2026-11-27 用户定稿，通用规则）。 | `python smalltools/screen/regime_pick_rank.py` |
| `rotation_engine.py` | 板块动量轮动引擎 —— 捕捉「连续放量上涨」型轮动行情。 | `python smalltools/screen/rotation_engine.py` |
| `scan_week.py` | 临时：扫描本周(08-17~08-24)四个周期应选股票（复用 smalltools 引擎）。 | —（库模块） |
| `sel_top3_check.py` | 对照参考-非主线 精选≤3 的收益/正确率校验（2026-09-06）。 | `python smalltools/screen/sel_top3_check.py` |
| `shrink_smallcap.py` | 「资金缩量 → 低市值优先 + 超跌反包涨停」短线信号源（2026-11-12 用户口径）。 | `python smalltools/screen/shrink_smallcap.py` |
| `small_pool_trim.py` | 清理 _small_pool.json 冷门票（2026-11-11，用户口径）。 | `python smalltools/screen/small_pool_trim.py` |
| `strategy_router.py` | 走势 → 算法路由 + 仓位算法（2026-11-14）。 | `python smalltools/screen/strategy_router.py` |
| `strategy_router_v2.py` | 双策略路由（2026-11-22）—— wave(逆势低吸) 与 pullback(趋势回踩) 完全独立。 | `python smalltools/screen/strategy_router_v2.py` |
| `tail_ultra.py` | 尾盘战法（隔日短线）判定核心 —— 2026-09-20 用户需求。 | `python smalltools/screen/tail_ultra.py` |
| `theme_scan.py` | 题材板块扫描（2026-11-22 任务3）—— 找龙头带动连续涨≥5日的题材行情。 | `python smalltools/screen/theme_scan.py` |
| `trend_gate.py` | 趋势必要条件闸（2026-11-17）——APK smalltools/screen/trend_gate.py 镜像。 | —（库模块） |
| `trend_proto.py` | 趋势跟随策略原型：验证在 BULLISH 大盘下，短线趋势跟随能否选出股票。 | `python smalltools/screen/trend_proto.py` |
| `when_to_buy.py` | 回答用户核心质疑：什么时候抄？上周五瑞芯微为什么没触发？ | —（库模块） |
| `winrate_gate.py` | Win-Rate 元闸门（A 方案落地）：把上游候选池二次过滤，目标从「收益」改为「5日上涨概率」。 | `python smalltools/screen/winrate_gate.py` |
