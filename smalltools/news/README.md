# `smalltools/news` — 新闻与情报

权威六源、事件库、盘前简报、非交易时段新闻池

- 脚本数：**8**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `announce_fetch.py` | 东财个股历史公告抓取（《板块&舆情评分智能体》数据基础）。 | `python smalltools/news/announce_fetch.py` |
| `daily_intel.py` | 每日节奏情报引擎（PC 侧权威实现；APK 侧 DailyRhythmScheduler 同口径）。 | `python smalltools/news/daily_intel.py` |
| `event_kb.py` | 事件库共享读取（smalltools 选股 / AutoQuant screen 引擎共用）。 | `python smalltools/news/event_kb.py` |
| `macro_sentinel.py` | 四根宏观哨兵（2026-09-10 用户定规则）：美债 / 日元 / 油价 / 费半 → 定向风控建议。 | `python smalltools/news/macro_sentinel.py` |
| `news_fetch.py` | 东财个股历史新闻抓取（《板块&舆情评分智能体》的数据基础）。 | `python smalltools/news/news_fetch.py` |
| `news_watch.py` | 外媒·宏观·名人·券商宏观策略 新闻情报扩展（_market_scan 附加组数据源）。 | `python smalltools/news/news_watch.py` |
| `offhour_watch.py` | 非交易时间宏观哨兵（2026-09-17 用户需求）。 | `python smalltools/news/offhour_watch.py` |
| `premkt_brief.py` | 早盘策略简报（可复用脚本，2026-09-22）。 | `python smalltools/news/premkt_brief.py` |
