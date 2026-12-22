# `smalltools/live` — 实盘与模拟下单

QMT/vnpy 桥接、下单风控、模拟盘、交易自检

- 脚本数：**8**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `auto_orders.py` | 候选自动写 orders.json 给 QMT 模拟下单（2026-11-26 用户定稿）。 | `python smalltools/live/auto_orders.py` |
| `position_quota.py` | 账户级仓位额度（2026-12-23）：宽度分层总仓位上限（冰点80/偏冷65/中性50/偏热40/沸点30）+ 单票20%/前2大55%/可用现金/持仓只数，下单前统一校验；读 `data/qmt_bridge/account.json`（WBO 导出） | `python smalltools/live/position_quota.py` |
| `auto_sell.py` | T+1 自动止盈止损守护（2026-09-21 用户需求 · Q2） | `python smalltools/live/auto_sell.py` |
| `live_trade_switch.py` | 统一实盘交易开关（2026-11-18，券商 API 接入准备）——三周期选股 + 基金 + 共振买卖单一来源。 | `python smalltools/live/live_trade_switch.py` |
| `paper_sim.py` | 模拟交易引擎 —— 评估「T+1 止盈止损」策略（2026-09-21） | `python smalltools/live/paper_sim.py` |
| `stop_order.py` | 本地条件单引擎（2026-10-28）—— 思路来源：vnpy 本地停止单 + ATR 移动止损 | `python smalltools/live/stop_order.py` |
| `trading_api.py` | 统一交易接口（PC 侧唯一门面，2026-10-31 用户需求）。 | `python smalltools/live/trading_api.py` |
| `vnpy_broker.py` | vnpy 实盘/模拟交易通道（VnpyTrader）——出处：vnpy 4.4.0 | `python smalltools/live/vnpy_broker.py` |
| `order_dynamic_bt.py` | 生产订单「动态风控闸」阈值 A/B（2026-12-06）。 | `python smalltools/live/order_dynamic_bt.py` |
