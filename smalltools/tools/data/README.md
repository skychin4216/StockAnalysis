# `smalltools/data` — 数据修补与宇宙

K线补全/清洗、股票池与板块映射维护

- 脚本数：**9**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `add_kline_codes.py` | 把指定个股/指数的日线补进 data/kline_store.json（2026-11-16）。 | `python smalltools/data/add_kline_codes.py` |
| `add_leaders.py` | 将 exe 龙头池（AutoQuant/ui/hot_sector_config）缺失的标的补入 | `python smalltools/data/add_leaders.py` |
| `add_rotation_sectors.py` | 补齐「轮动板块成分股」到 data/kline_store.json + 公共数据库。 | `python smalltools/data/add_rotation_sectors.py` |
| `dilution_feed.py` | dilution_feed.py - 拉取东财「全部增发(定向增发)」历史，筛出频繁定增的非银行票。 | `python smalltools/data/dilution_feed.py` |
| `div_market.py` | 全市场分红 / 股权融资明细抓取（2026-11-29，长线价值链的单一事实源）。 | `python smalltools/data/div_market.py` |
| `gen_candidate_universe.py` | 生成统一备选项池 candidate_universe.json（对齐 PC 口径，供 APK 备选池消费）。 | `python smalltools/data/gen_candidate_universe.py` |
| `hot_sector_pool.py` | 抄底扫描池：ETF持仓池 + 近一年热门板块成分（2026-10-14）。 | `python smalltools/data/hot_sector_pool.py` |
| `kline_sanitize.py` | K 线数据体检 + 修复（2026-11-04） | `python smalltools/data/kline_sanitize.py` |
| `open_lock_leader.py` | 「9:30 就封板」龙头 → 板块真龙头确认 → 跟踪清单（2026-11-16 用户口径）。 | `python smalltools/data/open_lock_leader.py` |
