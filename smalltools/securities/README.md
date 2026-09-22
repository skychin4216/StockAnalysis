# 证券接口层（`smalltools/securities/`）

> 2026-09-22 新建。把「行情」与「交易」收口成统一契约，
> 并在其上实现**实时虚拟交易**。

## 为什么要有这一层

现状是行情能力**散在各处**、交易能力**独此一家**：

| 位置 | 内容 |
|---|---|
| `_etf_holdings.tencent_quotes()` | 腾讯批量行情（本轮） |
| `_audit_leaders.fetch_quote()` | 另一套单票行情解析 |
| `_daily_intel` / `_cybc_pool` / `_daily_active_pool` | 东财 `push2delay` 各自调用 |
| `_trade_gateway.py` | 交易网关（paper / qmt）+ 风控 + 落盘 |

问题：**每接一个新数据源，所有消费方都要改一遍解析**；而想换行情源时，
交易代码也被牵连。

这一层把两件事拆开：

```
QuoteSource   只管「读行情」
TradeChannel  只管「下单/查持仓」
```

行情源可以多路并联（腾讯→新浪→东财自动回落），交易通道通常只有一个（你的账户）。

## 目录

| 文件 | 作用 |
|---|---|
| `models.py` | 统一模型：`Quote` / `Order` / `Fill` / `Position` / `Account` / `TradeRecord` |
| `interfaces.py` | 抽象协议 `QuoteSource` / `TradeChannel` / `MarketClock` + 能力标签 |
| `registry.py` | 声明式注册 + 工厂 + 能力总表 |
| `feeds.py` | 行情源实现 |
| `channels.py` | 交易通道实现 |
| `virtual_trading.py` | ★ 实时虚拟交易引擎 |

## 现在能用什么

```bash
python -c "from securities import render_table; print(render_table())"
```

| 类型 | 名称 | 状态 | 说明 |
|---|---|---|---|
| quote | `tencent` | ✅ | 腾讯 `qt.gtimg.cn` 批量，项目主力源 |
| quote | `sina` | ✅ | 新浪 `hq.sinajs.cn`，回落用（需 Referer）|
| quote | `eastmoney` | ✅ | 东财 `push2delay`，**延迟行情**（`stale=True`）|
| quote | `xtquant` | ⏳ | 迅投 QMT（真 tick + 五档）→ **实现在 alpha** |
| channel | `paper` | ✅ | 虚拟盘（适配 `_trade_gateway.PaperGateway`）|
| channel | `qmt` | ⏳ | 迅投 QMT 实盘 → **实现在 alpha** |
| channel | `live_broker` | ⏳ | 券商柜台直连（含撤单）→ **实现在 alpha** |

## 边界：本仓库只放框架

按用户 2026-09-22 决定：**真实券商接口的实现放在 alpha**。
`registry` 里 `tier="alpha"` / `ready=False` 的条目即占位，
`make()` 时会给出明确指引，而不是抛一个看不懂的 `ImportError`：

```python
>>> make_quote("xtquant")
NotImplementedError: xtquant 为**框架占位**，真实实现放在 alpha
（迅投 QMT xtdata（真 tick + 五档 + 历史K）—— 真实实现在 alpha）
```

**alpha 侧要做的**：实现 `QuoteSource.snapshot()` / `TradeChannel.submit()`，
然后 `@register_quote(..., ready=True)`，本仓库其余代码**无需改动**。

## 实时虚拟交易（`RealtimePaperTrader`）

### 与「模拟盘 paper」的区别

`_trade_gateway.PaperGateway` 是**记账本** —— 你给什么价它就按什么价记一笔，
它不知道"这个价现在到底买不买得到"。`RealtimePaperTrader` 补的是**撮合与盯市**。

| 能力 | PaperGateway | RealtimePaperTrader |
|---|---|---|
| 记账 | ✅ | ✅（复用）|
| 用**实时行情**判能否成交 | ❌ | ✅ |
| 限价单挂单等待穿越 | ❌ | ✅ |
| 持仓**实时盯市**（浮盈随行情跳）| ❌ | ✅ |
| T+1 可卖控制 | ❌ | ✅ |
| 涨跌停不可成交 | ❌ | ✅ |
| 佣金 / 印花税 / 过户费 / 滑点 | 部分 | ✅ |
| 拒绝**延迟行情**撮合 | — | ✅ |

一句话：**通道管账，模拟器管"能不能成交、成交在哪一价"。**

### 撮合规则（刻意保守）

宁可漏成交，也不虚增收益：

- **市价单**：以 `实时价 ± 滑点` 成交（买加、卖减）
- **限价单**：买单需 `市场价 ≤ 限价`；**成交价取市场价而非限价** ——
  取限价等于白拿了对手的让价，会系统性虚高收益
- **涨停不可买 / 跌停不可卖**（按板块取 10% / 20% / 30%）
- **T+1**：当日买入不计入可卖
- **`stale=True` 的行情一律不撮合** —— 用延迟价成交会算出"买到已经涨上去的价"
  这类假收益，是回测虚高最常见的来源

### 用法

```python
from securities import make_quote, Order, RealtimePaperTrader

tr = RealtimePaperTrader(make_quote("tencent").connect(), initial_cash=100000)
tr.submit([Order(code="600111", side="buy", qty=100, price=51.0,
                 reason="测试：北方稀土")])
tr.tick()                    # 拉行情 → 撮合挂单 → 盯市
print(tr.status_text())
```

长驻（盘段内每 5 秒）：

```python
tr.run_loop(interval=5, on_tick=lambda t: print(t.status_line()))
```

CLI：

```bash
python _vpaper.py --list                       # 看可用接口
python _vpaper.py --status                     # 看虚拟账户
python _vpaper.py --buy 600111:100@51.0        # 下单
python _vpaper.py --run --interval 5           # 盘段内循环
python _vpaper.py --reset
```

### 状态落盘

`data/_vpaper_state.json`（原子替换写入，避免写坏）。
含 `cash / positions / pending / buy_dates`。

## 扩展一个新行情源（三步）

```python
from securities import QuoteSource, Quote, register_quote, CAP_SNAPSHOT, CAP_REALTIME

@register_quote("myfeed", caps={CAP_SNAPSHOT, CAP_REALTIME}, note="我的行情源")
class MyFeed(QuoteSource):
    name = "myfeed"
    capabilities = {CAP_SNAPSHOT, CAP_REALTIME}

    def snapshot(self, codes):
        raw = ...                       # 调你的接口
        return {c: Quote(code=c, price=..., prev_close=..., ts=...) for c in codes}
```

**关键**：只有真·实时才声明 `CAP_REALTIME`。延迟源不声明，
虚拟交易会自动拒绝用它撮合 —— 这是**用类型系统挡住"回测虚高"**。

## 已知不足（诚实清单）

1. **没有撤单**：现有 paper/qmt 都不支持 `cancel()`；`live_broker` 占位里已声明该能力。
2. **PE/PB 不在行情源里**：腾讯/新浪的 PE/PB **字段下标在不同接口变体并不一致**
   （本仓库 `_parse_tencent` 就把 47/48 当 52 周高低用）。故**不猜下标**，
   基本面走既有 `_publish_candidates` 那条链路，或由 alpha 的真实源直接给全。
3. **交易日历未接入**：`MarketClock` 只判周末与时段，**不判节假日**。
   接真实源时应从 `data/` 的交易日历覆盖。
4. **分钟级 tick 而非逐笔**：`tencent` 是最新快照轮询，不是逐笔成交，
   无法复现"盘口瞬间穿越"。要精确撮合需 `xtquant` / Level-2（alpha）。
