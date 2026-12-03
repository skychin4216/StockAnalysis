# `smalltools/intraday` — 日内分时

实时分时、分段回测、日内做T 信号

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `intraday.py` | 分钟K数据源 + 「可成交最高价」计算（2026-09-19 用户需求）。 | `python smalltools/intraday/intraday.py` |
| `intraday_realtime_t.py` | 盘中实时动态做T（2026-11-27 用户定稿）：替代盘前静态挂单。 | `python smalltools/intraday/intraday_realtime_t.py` |
| `intraday_segment_backtest.py` | 日内分时时段 全量回测（历史 1 分钟 → 聚合 30 分钟 → 低点/高点段分布 + 低点回收 + 按控盘标签拆分）。 | `python smalltools/intraday/intraday_segment_backtest.py` |
| `intraday_t_signal.py` | 分时做T信号（2026-11-26）：用 QMT 实时1分钟K线做日内高抛低吸。 | `python smalltools/intraday/intraday_t_signal.py` |
