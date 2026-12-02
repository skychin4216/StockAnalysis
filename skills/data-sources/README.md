# Data Sources Skill — 行情数据源

## 模块职责
所有行情/交易数据的获取层，封装东方财富、腾讯、新浪、AKShare、聚宽等外部接口，
向上层（板块、选股、监测、UI）提供统一数据。

## 触发条件
用户提到以下关键词时，优先查阅本 Skill：
- 行情数据 / 数据源 / 数据没更新 / 拉不到数据
- 东方财富 / 腾讯 / 新浪接口 / 板块数据
- 换数据源 / 加新数据源

## 关键文件（stock/data/sources/）
| 文件 | 数据内容 |
|------|---------|
| `EastMoneyStockSource.kt` | 个股行情（东方财富 push2 接口） |
| `EastMoneySectorSource.kt` | 板块行情/板块成分 |
| `EastMoneyHotSectorSource.kt` | 热门板块 + 板块龙头（龙头异动用，详见 leader-monitor skill） |
| `EastMoneyBidAskSource.kt` | 买卖五档盘口 |
| `TencentStockSource.kt` | 腾讯行情 |
| `SinaStockSource.kt` | 新浪行情 |
| `AKShareSource.kt` | AKShare（Python 数据） |
| `JoinQuantsSource.kt` | 聚宽数据 |
| `EftMarketDataSource.kt` | ETF 市场数据 |
| `SectorSubDivision.kt` | 板块细分 |

## 🔎 找参数先看这里：板块 / 龙头 / 热力图 / 概念 / 行业 接口速查（2026-10-14）

> 用户要求：以后需要「热门板块」「龙头」「热力图」「概念」「行业」等参数时，
> **先在本 Skill 查接口**，不要重新找或自己造。下表 = 取数入口地图。

### 热门板块 & 板块龙头（最常用）
| 需求 | 入口 | 说明 |
|------|------|------|
| 热门板块榜 | `EastMoneyHotSectorSource.kt` | 东财热门板块 + **板块龙头股**（龙头异动主力源） |
| 板块行情/成分股 | `EastMoneySectorSource.kt` | 板块日线、成分股列表 |
| 热门板块成分池 | `HotSectorStockPool.kt` | 热门板块 → 个股池（选股候选） |
| 板块龙头分析(DAG节点) | `SectorLeaderAnalysisNode.kt` | XML DAG 里的龙头分析节点 |
| 大盘板块龙头 | `MarketSectorLeadersNode.kt` | 全市场板块龙头 |
| 龙头监控 | `SectorLeaderMonitor.kt` | 龙头持续跟踪 |
| 龙头图谱(UI) | `SectorLeaderMapFragment.kt` | 「股票 tab → 热门行情 → 龙头」 |
| 龙头抄底 | `DragonHeadDipStrategy.kt` | 龙头回踩策略 |

### 热力图 & 资金流
| 需求 | 入口 | 说明 |
|------|------|------|
| 板块资金流热力图(UI) | `SectorFlowHeatmapFragment.kt` | **「股票 → K线趋势 → 顶部『热力图』按钮」**（2026-10-25 由热门行情迁入，默认未选中；热门行情页已不再有此 Tab）。数据源 = 本机 Room `sector_daily_record`，断更时 `SectorRotationEngine.rebuildSectorDailyFromSnapshots()` 可从 `daily_snapshot` 反推 60 日 |
| 板块资金流(PC) | `smalltools/_sector_fundflow.py` | 东财板块主力净流入 |
| 资金流统计 | `smalltools/_sector_flow_stats.py` | 板块资金流统计口径 |
| 热力图数据(PC) | `smalltools/_sector_heatmap.py` | 板块热度图数据 |
| 个股资金流 | `smalltools/_stock_fundflow.py` | 双层评分(趋势分+质量分) |

### 概念 / 行业
| 需求 | 入口 | 说明 |
|------|------|------|
| 行业↔题材归类 | `IndustryThemeClassifier.kt` | 个股行业→题材映射 |
| 板块识别 | `SectorDetector.kt` | 个股所属板块判定 |
| 行业季节日历 | `IndustrySeasonalityCalendar.kt` | 行业季节性（年末/节日效应可参考） |
| 行业地图(PC) | `smalltools/_industry_map.py` | 行业全景 |
| 行业龙头图(PC) | `smalltools/_industry_leader_map.py` | 行业→龙头 |
| 板块扫描/动量 | `smalltools/_sector_scan.py` / `_sector_momentum_backtest.py` / `_sector_quote.py` | 板块动量榜（埋伏 topSectors 用） |
| 板块门控 | `smalltools/_sector_gate.py` | 板块级闸门 |

### 大盘 / 情绪 / SSA（趋势判定与抄底）
| 需求 | 入口 | 说明 |
|------|------|------|
| 指数偏离 | `smalltools/_index_track.py` + APK `IndexTrackEngine` | 五指数偏离（做T大盘闸来源） |
| 大盘 regime 统计 | `smalltools/_market_regime_stats.py` | 大盘档位统计 |
| 大盘变盘/背离 | `smalltools/_d5_isolation.py` / `smalltools/regime/_regime_exit_bt.py` | 变盘统计 |
| 情绪因子 | `smalltools/_sentiment_factor.py` | 财经新闻情绪分(-1~1)，可热插 BERT；**大盘级情绪需自行聚合** |
| SSA 趋势 | `smalltools/_ssa.py` | 奇异谱分析：重构趋势斜率判上行/下行/震荡（`ssa_trend`/`index_trend`），被 `_dip_confirm`/`_dip_scan`/`_launch_signal` 消费。⚠️ APK 端 SSA 页与 `SsaAnalyzer.kt` 已于 2026-10-29 删除；完整 SSA 体系（SsaEngine/三层做T/情景风控）只在 `origin/maosheng` 分支，见 skill `maosheng-branch-map` |
| 恐慌/连跌统计 | `backtest_logs/_dip_rebound_report.md` | 连跌反弹胜率（抄底链统计支撑） |

### 用法约定
- **双端同源**：APK(Kotlin) 与 PC(smalltools) 取数口径必须一致；改口径两端同步。
- 新增取数需求先在本表找；找不到再新建，并把新建的登记回本表。
| `StockNewsFetcher.kt` | 个股新闻 |

## 数据流
```
数据源 (sources/*) → StockDataCenter (缓存/分发) → 上层调用方
                          ├─> SectorLeaderMonitor（板块龙头）
                          ├─> QuantTradingPipeline（选股）
                          └─> UI Fragment（行情展示）
```

## 常见任务指引
### 1. 数据没更新
- 检查对应数据源 URL/接口是否正常（网络请求日志）
- 检查 `StockDataCenter` 缓存是否过期（TTL）
- 行情接口高峰期可能限流，**自动重试**（见 [NETWORK_RETRY.md](../NETWORK_RETRY.md)：重试3次+多源回退腾讯→东财→新浪）

### 2. 新增数据源
- 在 `sources/` 新建 `XxxSource.kt`，实现统一接口
- 在 `StockDataCenter` 注册/路由

### 3. 调整龙头监测数据源
- 改 `EastMoneyHotSectorSource.fetchSectorLeaders()` 的 `pz`（每板块龙头数量）、`fid`（排序字段，f3=涨幅）

## 文件清单
- `skills/data-sources/README.md` — 本文件（skill 定义）
