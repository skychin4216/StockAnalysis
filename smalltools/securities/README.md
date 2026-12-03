# `smalltools/securities` — 证券基础数据

合约/通道/数据源/虚拟交易等底层接口

- 脚本数：**9**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `channels.py` | 证券接口 · 交易通道实现。 | —（库模块） |
| `contract.py` | 证券接口 · **契约导出**（三端共用的单一事实源）。 | `python smalltools/securities/contract.py` |
| `feeds.py` | 证券接口 · 行情源实现。 | —（库模块） |
| `interfaces.py` | 证券接口 · 抽象协议（框架层）。 | —（库模块） |
| `models.py` | 证券接口 · 统一数据模型（框架层）。 | —（库模块） |
| `national_flow.py` | 国家队（中央汇金/证金）与大基金（国家集成电路产业投资基金等）进出检测。 | `python smalltools/securities/national_flow.py` |
| `registry.py` | 证券接口 · 注册表与工厂（框架层）。 | —（库模块） |
| `tencent_q.py` | 腾讯 qt.gtimg 实时行情解析（含成交量），供 ETF/个股实时量能计算。 | `python smalltools/securities/tencent_q.py` |
| `virtual_trading.py` | 实时交易模拟 · 虚拟交易引擎（本次实现的核心）。 | —（库模块） |
