# `smalltools/screen` — 选股池与闸门

池维护、热度榜、质量/趋势/轮次闸、策略路由（选股主干）

- 脚本数：**33**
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
| `candidate_resonance_filter.py` | DAG 候选 → 共振+趋势二次过滤（2026-11-18 用户Q3）。 | `python smalltools/screen/candidate_resonance_filter.py` |
| `daily_active_pool.py` | 每日活跃池发现 —— 用「榜单 Top」替代「全市场 56 页快照」的开盘前轻量流程。 | `python smalltools/screen/daily_active_pool.py` |
| `etf_buy.py` | ETF 专买算法：2015-01-01 至今 全历史回溯拟合（首版 v0.1） | `python smalltools/screen/etf_buy.py` |
| `etf_holdings.py` | 核心指数 ETF 重仓股跟踪 → 「低位埋伏」候选池（原型）。 | `python smalltools/screen/etf_holdings.py` |
| `hk_sectors.py` | 港股各板块涨跌 -> A股影响（2026-10-07 新增）。 | `python smalltools/screen/hk_sectors.py` |
| `hold_age.py` | 持仓「年龄」闸门（2026-11-11）—— 防止 T+0 新仓被当成套牢盘。 | —（库模块） |
| `hot_stock_pool.py` | 累积股票池 hot_stock_pool.json（2026-11-11 新建，用户口径）。 | `python smalltools/screen/hot_stock_pool.py` |
| `inst_holdings.py` | 机构持续加仓 —— 季报数据抓取 + 机构/散户判定（规则出处《机构持续加仓自动选股池.txt》）。 | `python smalltools/screen/inst_holdings.py` |
| `kechuang_gate_verify.py` | 科创50闸门验证（2026-11-23）—— 回答用户疑问：大盘跌时个股跟跌，为何wave反而更好？ | `python smalltools/screen/kechuang_gate_verify.py` |
| `momentum_chase.py` | 强势股「追涨/打板」规则骨架（2026-12-01，PC 单一事实源；APK 待同式镜像）。 | —（库模块） |
| `placement_gate.py` | 事件拦截闸（2026-10-31）：定增计划等「一票否决」事件，可扩展。 | `python smalltools/screen/placement_gate.py` |
| `pool_filters.py` | 股票池/信号硬过滤 —— 与 Kotlin common pipeline 过滤节点对齐 + 归因改进。 | —（库模块） |
| `pre_launch_scanner.py` | （无 docstring） | `python smalltools/screen/pre_launch_scanner.py` |
| `quality_gate.py` | 选股质量闸门（2026-11-07 样本外正向规则落地，软降权不删票）。 | `python smalltools/screen/quality_gate.py` |
| `regime_gate.py` | 大盘 regime 闸门 + 高PE降权（2026-10-11）。 | —（库模块） |
| `regime_pick_rank.py` | 大盘下跌期的候选优先序（2026-11-27 用户定稿，通用规则）。 | `python smalltools/screen/regime_pick_rank.py` |
| `rotation_engine.py` | 板块动量轮动引擎 —— 捕捉「连续放量上涨」型轮动行情。 | `python smalltools/screen/rotation_engine.py` |
| `shrink_smallcap.py` | 「资金缩量 → 低市值优先 + 超跌反包涨停」短线信号源（2026-11-12 用户口径）。 | `python smalltools/screen/shrink_smallcap.py` |
| `strategy_router.py` | 走势 → 算法路由 + 仓位算法（2026-11-14）。 | `python smalltools/screen/strategy_router.py` |
| `trend_gate.py` | 趋势必要条件闸（2026-11-17）——APK smalltools/screen/trend_gate.py 镜像。 | —（库模块） |
| `trend_proto.py` | 趋势跟随策略原型：验证在 BULLISH 大盘下，短线趋势跟随能否选出股票。 | `python smalltools/screen/trend_proto.py` |
| `ambush_bt.py` | 埋伏效益回测（2026-12-05）：抄底 / 共振 / 两者叠加的前向收益。 | `python smalltools/screen/ambush_bt.py` |
| `ambush_pool.py` | 短线链「埋伏池前置」节点（2026-12-05）。 | `python smalltools/screen/ambush_pool.py` |
| `exit_atr_bt.py` | ATR 归一化止盈止损回测（2026-12-05，按机构思路）。 | `python smalltools/screen/exit_atr_bt.py` |
| `exit_rule_bt.py` | 卖点规则回测（2026-12-05）：雷达/抄底信号该在什么条件卖出。 | `python smalltools/screen/exit_rule_bt.py` |
| `low_rev_event_bt.py` | A 方案回测：低位反转 + 事件驱动三重过滤（2026-12-04）。 | `python smalltools/screen/low_rev_event_bt.py` |
| `midcap_dynamic.py` | 动态重建 midcap（2026-12-06）。 | `python smalltools/screen/midcap_dynamic.py` |
| `resonance_age_bt.py` | 共振信号「有效期」回测（2026-12-05）。 | `python smalltools/screen/resonance_age_bt.py` |
