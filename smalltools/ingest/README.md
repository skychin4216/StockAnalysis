# `smalltools/ingest` — 数据接入层

行情拉取/导入/缓存/复权/全池宇宙构建，唯一取数入口的前置层

- 脚本数：**18**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `apk_log_fetch.py` | 拉取 APK「上传今日数据」里的日志（2026-09-21 转正） | `python smalltools/ingest/apk_log_fetch.py` |
| `ask_data.py` | 本地行情 / 选股数据查询 CLI —— 供 CodeBuddy 的 skill 与 MCP server 调用。 | `python smalltools/ingest/ask_data.py` |
| `baostock_import.py` | baostock 分钟线导入（免费 · 免装软件 · 2020 起 ≈6.7 年，2026-09-19 新增）。 | `python smalltools/ingest/baostock_import.py` |
| `cybc_cache.py` | 创业板+科创板全池日K缓存（2026-09-15 新增，超跌反抽策略数据底座）。 | `python smalltools/ingest/cybc_cache.py` |
| `cybc_pool.py` | 双创核心股票池（2026-09-16 用户需求：1705 只全池太多垃圾股， | `python smalltools/ingest/cybc_pool.py` |
| `data_mode.py` | 全局数据模式开关（2026-10-09）。 | —（库模块） |
| `data_root.py` | 统一数据根目录（2026-09-19：让 exe / smalltools / PC 守护共用同一份数据）。 | `python smalltools/ingest/data_root.py` |
| `dynamic_kline.py` | 短线专用 K 线宇宙：独立库 + 运行时按需拉取（2026-11-11）。 | —（库模块） |
| `expand_kstore.py` | 候选池缺 K 线时的扩池工具（2026-11-11，用户口径）。 | `python smalltools/ingest/expand_kstore.py` |
| `extend_cache.py` | 扩展 data/kline_store.json 历史到 2023-01-01（长线回溯需要 250 根日K计算 MA250/年线）。 | `python smalltools/ingest/extend_cache.py` |
| `extend_history_2008.py` | 把 data/kline_store.json 中 2015-06 前已上市的老票/指数补齐到 2008-01-02。 | `python smalltools/ingest/extend_history_2008.py` |
| `fetch_etf_history.py` | 抓取 27 只行业/主题 ETF 的日 K 历史（AKShare），写入 data/_etf_kline.json。 | `python smalltools/ingest/fetch_etf_history.py` |
| `fetch_leaders.py` | 拉取用户点名龙头票的日线进 kline_store（2026-11-26）。 | `python smalltools/ingest/fetch_leaders.py` |
| `multi_source.py` | 多源行情抓取层（2026-09-10） | `python smalltools/ingest/multi_source.py` |
| `overseas_fetch.py` | 外围市场历史日K采集（A股跨境 ETF 作为代理，腾讯接口稳定可用）。 | `python smalltools/ingest/overseas_fetch.py` |
| `sources.py` | 统一数据源入口（2026-09-19 用户需求：所有链接集中到 JSON，统一调用）。 | `python smalltools/ingest/sources.py` |
| `tv_dialectic.py` | DAG 打分用的 penalty/bonus（建仓视角：卖/禁买类重罚，观察类轻罚） | `python smalltools/ingest/tv_dialectic.py` |
| `update_cache_inc.py` | 增量更新 data/kline_store.json 到最新交易日（仅补缺失日期，保留原有数据）。 | `python smalltools/ingest/update_cache_inc.py` |
