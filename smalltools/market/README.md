# `smalltools/market` — 大盘与指数

三态/regime 判定、指数闸门、指数图、实时报价、市场宽度

- 脚本数：**24**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `board_ab.py` | 板块 A/B 分析：**「只选主板」这个开关到底让我们错过了多少**。 | `python smalltools/market/board_ab.py` |
| `board_peg_report.py` | 板块 PEG / 营收增速 早报（2026-09-16 用户需求，参考 选股思路/PEG_营收增速_超跌反转.txt）。 | `python smalltools/market/board_peg_report.py` |
| `board_pos_coef_bt.py` | 板块位置 coef 闸门的**排序有效性**回测（2026-11-08）。 | `python smalltools/market/board_pos_coef_bt.py` |
| `build_board_index.py` | 板块/概念索引生成（2026-09-16 用户需求·Q1） | `python smalltools/market/build_board_index.py` |
| `index_chart.py` | 上证指数周K全景图(2012-2026):拉取缺失历史 + 拼接缓存,标注历次牛熊顶底 | `python smalltools/market/index_chart.py` |
| `index_crash_streak_stats.py` | 指数「连续大跌」后的反弹概率统计（2026-10-25 用户经验验证）。 | `python smalltools/market/index_crash_streak_stats.py` |
| `index_market_chart.py` | 大盘5指数+黄金日K蜡烛同轴图（2026-10-13 四指数→五指数，开盘前/收盘后推送配图）。 | `python smalltools/market/index_market_chart.py` |
| `index_track.py` | index_track.py —— 大盘五指数起点归一化跟踪 + 偏离度 + 选股/做T/解套指导 | `python smalltools/market/index_track.py` |
| `index_year_overlay.py` | 上证指数 2008→今「年度走势叠加」图 + 年内剩余时间下跌统计 + 相似年份匹配（2026-10-30 增强版）。 | `python smalltools/market/index_year_overlay.py` |
| `market_context.py` | 盘中市场上下文聚合器：为四大周期选股提供「异动/资金/热度/持仓/exe」共振信号（只读、容错降级）。 | `python smalltools/market/market_context.py` |
| `market_db.py` | 公共市场数据库模块（SQLite）—— exe / smalltools / APK 统一数据源 | `python smalltools/market/market_db.py` |
| `market_env.py` | 大盘/环境层（2026-09-19 新增）——只做「环境判定」，不改原有选股规则。 | —（库模块） |
| `market_gate_prod.py` | 按市场匹配指数的生产闸门/加分（2026-11-23）。 | `python smalltools/market/market_gate_prod.py` |
| `market_index_gate.py` | 按市场匹配指数的闸门（2026-11-23 用户纠错）—— 不同票看不同指数。 | `python smalltools/market/market_index_gate.py` |
| `market_regime.py` | 大盘 regime 四档判定（2026-10-14，PC/exe 侧，与 APK 共用口径）。 | `python smalltools/market/market_regime.py` |
| `market_reversal_live.py` | market_reversal_live.py - 放量反转实时检测（只读；只写 data/_stats/*.json） | `python smalltools/market/market_reversal_live.py` |
| `market_reversal_notify.py` | 大盘反转实时检测 + 微信通知（2026-11-29 用户任务2）。 | `python smalltools/market/market_reversal_notify.py` |
| `market_scan.py` | 盘中情报扫描器：每 10 分钟收集 → 与上次快照对比 → 有变动才推送微信。 | `python smalltools/market/market_scan.py` |
| `market_snapshot.py` | 全市场市值快照 + 板块分层清单生成器 —— 【低频任务：每周/换池时运行一次】。 | `python smalltools/market/market_snapshot.py` |
| `market_support.py` | 大盘支撑位计算 + 对个股做T区间的市场偏向（2026-10-14）。 | `python smalltools/market/market_support.py` |
| `national_flow_detail.py` | 国家队/大基金共振 —— 逐笔明细 + 见顶时间 + 峰值后回撤 + 分市场环境（探针）。 | `python smalltools/market/national_flow_detail.py` |
| `overseas_factor.py` | 隔夜外围因子：韩股/纳指前一日大跌时，A股开盘信号降权/禁开仓。 | `python smalltools/market/overseas_factor.py` |
| `regime_exit_monitor.py` | 大盘变盘「提前止损」自动判定（2026-09-29）。 | `python smalltools/market/regime_exit_monitor.py` |
| `rt_quote.py` | 实时行情（腾讯 qt.gtimg.cn）批量抓取 —— 永远取最新价，不读 kline 缓存昨收。 | `python smalltools/market/rt_quote.py` |
