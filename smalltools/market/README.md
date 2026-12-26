# `smalltools/market` — 大盘与指数

三态/regime 判定、指数闸门、指数图、实时报价、市场宽度

- 脚本数：**14**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `breadth_regime.py` | 市场宽度偏置单一事实源（冰点/偏冷→正T优先+卖出封顶0.4；其余无偏置；PC/APK 同口径） | —（库模块） |
| `volume_timing_stats.py` | 成交量×时段统计（默认 QMT datadir 5m/1m 聚合 30m；`--source sina` 仅研究对照） | `python smalltools/market/volume_timing_stats.py` |
| `board_peg_report.py` | 板块 PEG / 营收增速 早报（2026-09-16 用户需求，参考 选股思路/PEG_营收增速_超跌反转.txt）。 | `python smalltools/market/board_peg_report.py` |
| `build_board_index.py` | 板块/概念索引生成（2026-09-16 用户需求·Q1） | `python smalltools/market/build_board_index.py` |
| `index_market_chart.py` | 大盘5指数+黄金日K蜡烛同轴图（2026-10-13 四指数→五指数，开盘前/收盘后推送配图）。 | `python smalltools/market/index_market_chart.py` |
| `index_track.py` | index_track.py —— 大盘五指数起点归一化跟踪 + 偏离度 + 选股/做T/解套指导 | `python smalltools/market/index_track.py` |
| `market_context.py` | 盘中市场上下文聚合器：为四大周期选股提供「异动/资金/热度/持仓/exe」共振信号（只读、容错降级）。 | `python smalltools/market/market_context.py` |
| `market_db.py` | 公共市场数据库模块（SQLite）—— exe / smalltools / APK 统一数据源 | `python smalltools/market/market_db.py` |
| `market_env.py` | 大盘/环境层（2026-09-19 新增）——只做「环境判定」，不改原有选股规则。 | —（库模块） |
| `market_gate_prod.py` | 按市场匹配指数的生产闸门/加分（2026-11-23）。 | `python smalltools/market/market_gate_prod.py` |
| `market_scan.py` | 盘中情报扫描器：每 10 分钟收集 → 与上次快照对比 → 有变动才推送微信。 | `python smalltools/market/market_scan.py` |
| `market_snapshot.py` | 全市场市值快照 + 板块分层清单生成器 —— 【低频任务：每周/换池时运行一次】。 | `python smalltools/market/market_snapshot.py` |
| `market_support.py` | 大盘支撑位计算 + 对个股做T区间的市场偏向（2026-10-14）。 | `python smalltools/market/market_support.py` |
| `overseas_factor.py` | 隔夜外围因子：韩股/纳指前一日大跌时，A股开盘信号降权/禁开仓。 | `python smalltools/market/overseas_factor.py` |
| `regime_exit_monitor.py` | 大盘变盘「提前止损」自动判定（2026-09-29）。 | `python smalltools/market/regime_exit_monitor.py` |
| `rt_quote.py` | 实时行情（腾讯 qt.gtimg.cn）批量抓取 —— 永远取最新价，不读 kline 缓存昨收。 | `python smalltools/market/rt_quote.py` |

| `buy_point_signal.py` | 三类买点单一事实源（恐慌性/左侧共振/右侧确认，2026-12-26）；已替换抄底/回补/动态分仓旧闸（宽度冰点+四指数≥3UP） | `python smalltools/market/buy_point_signal.py` |
| `buy_point_stats.py` | 三类买点 2008-2026 回测（D+1~D+5 胜率/盈亏比/PF、分段、旧闸对照）→ `data/stats_archive/three_buy_points_2008.json` | `python smalltools/market/buy_point_stats.py` |
