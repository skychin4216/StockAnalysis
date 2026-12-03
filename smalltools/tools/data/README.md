# `smalltools/data` — 数据修补与宇宙

K线补全/清洗、股票池与板块映射维护

- 脚本数：**23**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `add_gold_pharma.py` | 临时脚本：把黄金/医药龙头补入 data/kline_store.json（腾讯日K，两段拼接 2022-08 起）。用完即删。 | `python smalltools/data/add_gold_pharma.py` |
| `add_kline_codes.py` | 把指定个股/指数的日线补进 data/kline_store.json（2026-11-16）。 | `python smalltools/data/add_kline_codes.py` |
| `add_leaders.py` | 将 exe 龙头池（AutoQuant/ui/hot_sector_config）缺失的标的补入 | `python smalltools/data/add_leaders.py` |
| `add_mlcc.py` | 将 MLCC 产业链标的补入 data/kline_store.json + 公共数据库（四年 K 线）。 | `python smalltools/data/add_mlcc.py` |
| `add_rotation_sectors.py` | 补齐「轮动板块成分股」到 data/kline_store.json + 公共数据库。 | `python smalltools/data/add_rotation_sectors.py` |
| `add_sector_cores.py` | 将 27 个行业/主题 ETF 的前五重仓股（板块核心股）补入 K 线池。 | `python smalltools/data/add_sector_cores.py` |
| `dilution_feed.py` | dilution_feed.py - 拉取东财「全部增发(定向增发)」历史，筛出频繁定增的非银行票。 | `python smalltools/data/dilution_feed.py` |
| `div_market.py` | 全市场分红 / 股权融资明细抓取（2026-11-29，长线价值链的单一事实源）。 | `python smalltools/data/div_market.py` |
| `factor_guard.py` | 技术因子闸门（用户 2026-09-24 ①+②，阈值来自 _factor_gate_backtest 实证，非通用文档拍脑袋）： | —（库模块） |
| `gen_candidate_universe.py` | 生成统一备选项池 candidate_universe.json（对齐 PC 口径，供 APK 备选池消费）。 | `python smalltools/data/gen_candidate_universe.py` |
| `hot_sector_pool.py` | 抄底扫描池：ETF持仓池 + 近一年热门板块成分（2026-10-14）。 | `python smalltools/data/hot_sector_pool.py` |
| `hot_universe.py` | 近 N 天热门股票宇宙（2026-11-11 新建，替代静态 midcap 2617 池）。 | `python smalltools/data/hot_universe.py` |
| `idx_trend.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `industry_leader_map.py` | 行业龙头图谱生成器 —— 「活跃行业赛道 → 核心龙头股(代码+名称)」结构化图谱。 | `python smalltools/data/industry_leader_map.py` |
| `init_pool_sectors.py` | 临时脚本：把 hot_sector_config 新增板块龙头加入 data/kline_store.json + 公共库 market_data.db。 | `python smalltools/data/init_pool_sectors.py` |
| `inject_channel_weave.py` | 批量把 channel_weave_filter 节点接入 live 选股 pipeline（短/中/长 × bullish/oscillation/bea | `python smalltools/data/inject_channel_weave.py` |
| `kline_sanitize.py` | K 线数据体检 + 修复（2026-11-04） | `python smalltools/data/kline_sanitize.py` |
| `kline_universe.py` | 从 data/kline_store.json 导出全样本代码清单（裸6位），供 APK 抄底扫描池直接读 kline_store 714 只全样本。 | `python smalltools/data/kline_universe.py` |
| `limit_streak_coverage.py` | §37 连板规则在**真实生产选股账本**上的覆盖率与边际收益（2026-11-05）。 | `python smalltools/data/limit_streak_coverage.py` |
| `limit_up_followup.py` | 涨停后 5 个工作日还有没有更高价？附带最大回撤/T+5 实际收益（2026-10-25 用户需求） | `python smalltools/data/limit_up_followup.py` |
| `longterm_universe.py` | A股长期存续标的池（2026-11-22）—— 从 refer_docs 手册解析，供长线(四相)链使用。 | `python smalltools/data/longterm_universe.py` |
| `mainforce_defense.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `open_lock_leader.py` | 「9:30 就封板」龙头 → 板块真龙头确认 → 跟踪清单（2026-11-16 用户口径）。 | `python smalltools/data/open_lock_leader.py` |
