# 迅投 QMT 内置 Python 接口使用指南

> 适用对象：在 QMT 客户端「模型研究 → Python 模型」里写**内置策略**的用户（即 `ContextInfo` / innerApi 体系）。
> 说明：本指南整理自迅投知识库及公开资料，个别参数以你本地客户端内置的知识库文档为最终准绳。

---

## 目录

1. [运行机制：先搞懂代码什么时候被执行](#1-运行机制)
2. [策略骨架：init + handlebar](#2-策略骨架)
3. [行情数据接口](#3-行情数据接口)
4. [交易接口：passorder 下单](#4-交易接口passorder-下单)
5. [账户与持仓查询](#5-账户与持仓查询)
6. [回调推送：行情 / 委托 / 成交 / 账户](#6-回调推送)
7. [定时器与定时任务](#7-定时器与定时任务)
8. [时间函数详解：9 个可抄的场景](#8-时间函数详解)
9. [画图函数详解：paint / draw_text / draw_number](#9-画图函数详解)
10. [高频踩坑清单](#10-高频踩坑清单)
11. [完整示例：双均线策略](#11-完整示例双均线策略)

---

## 1. 运行机制

内置 Python 不是你自己写 `while` 循环，而是**由客户端在特定时机回调你的函数**。核心是 `ContextInfo`（惯例缩写 `C`）这个上下文对象。

有四种"驱动通道"，各管一件事：

| 通道 | 触发时机 | 适合场景 |
|---|---|---|
| `handlebar` | 每根 K 线（回测）/ 每 tick（实盘未闭合 K 线） | K 线指标策略（均线、趋势） |
| `subscribe_quote` | 订阅的行情推送到达即触发 | tick 级盯盘、条件单、止盈止损 |
| `run_time` / `schedule_run` | 固定时间点 / 固定间隔 | 每日定时调仓、定时扫板块 |
| `order/deal/account_callback` | 柜台状态变化主动推送 | 实盘对账、资金风控 |

> **选型建议**：策略想先回测验证再上实盘，优先用 `handlebar` 框架；纯盘中实时逻辑用 `subscribe_quote`。

---

## 2. 策略骨架

完整策略必须成对实现 `init` + `handlebar`：

```python
# coding:gbk

def init(ContextInfo):
    """策略启动只执行一次：初始化参数、股票池、账号、状态变量"""
    ContextInfo.set_universe(['000001.SZ', '600000.SH'])  # 设置股票池
    ContextInfo.accid = '你的资金账号'
    ContextInfo.set_account(ContextInfo.accid)            # 实盘/模拟必须绑定账号
    ContextInfo.has_bought = False                        # 自定义状态变量

def handlebar(ContextInfo):
    """回测：每根历史K线跑一次；实盘：盘中每tick跑，仅K线闭合那次有效"""
    if ContextInfo.do_back_test:
        # 回测模式逻辑
        pass
    else:
        # 实盘/模拟逻辑
        pass
```

**关键属性（handlebar 里常用）**

| 属性 | 含义 |
|---|---|
| `ContextInfo.barpos` | 当前 K 线索引（从 0 开始） |
| `ContextInfo.period` | 当前周期，如 `'1d'`、`'5m'` |
| `ContextInfo.do_back_test` | `True`=回测，`False`=模拟/实盘 |
| `ContextInfo.stock` | 主图代码；设了股票池后为股票池 |
| `ContextInfo.time_tick_size` | K 线总数 |

> `handlebar` 触发差异：**回测**一根 K 线只跑 1 次；**实盘**未闭合 K 线每个 tick 都跑一遍，中间 tick 的状态修改会回滚，只有 K 线闭合那次生效。

---

## 3. 行情数据接口

### 3.1 `get_market_data_ex` — 取 K 线 / 历史行情（首选）

```python
data = ContextInfo.get_market_data_ex(
    field_list=['close', 'open', 'high', 'low', 'volume'],  # 需要的字段，None=全部
    stock_list=['000001.SZ'],        # 股票列表
    period='1d',                     # '1d'/'1m'/'5m'/'15m'/'30m'/'1h'/'tick' 等
    start_time='',                   # 'YYYYMMDD' 或 'YYYYMMDDHHMMSS'
    end_time='',
    count=-1,                        # 取最近N条，-1=不限
    dividend_type='none',            # 'none'/'front'前复权/'back'后复权/'follow'
    fill_data=True,                  # 是否填充停牌/缺失数据
    subscribe=True                   # True=订阅模式(≤500只,含动态行情); False=本地模式(不限,需先下载)
)
# 返回：dict，key 为股票代码，value 为 DataFrame
close = data['000001.SZ']['close']
```

**要点**
- `subscribe=True` 受 **500 只**订阅上限约束，能拿动态行情；
- `subscribe=False` 读本地行情文件，不受限但**必须提前下载数据**（数据管理里补）；
- 分钟级数据由 1m 合成、日级以上由日线合成，取历史分钟数据前先下载。

### 3.2 `get_full_tick` — 实时行情快照

```python
ticks = ContextInfo.get_full_tick(['000001.SZ', '600000.SH'])
# 返回 dict[code -> {...}]，含：
# lastPrice 最新价 / open / high / low / lastClose 昨收 / volume / amount
# bidPrice[10档] / askPrice[10档] / bidVol / askVol / time / stime
up = [c for c in ticks if ticks[c]['lastPrice'] > ticks[c]['lastClose']]
```

> 整市场快照数据量大（5000+），注意超时。

### 3.3 `get_market_data`（旧版）

老接口，返回 DataFrame，参数含 `fields / period / count / start_time / end_time`。新策略建议直接用 `get_market_data_ex`。

### 3.4 财务与合约信息

```python
ContextInfo.get_financial_data(...)      # 财务数据：利润表/资产负债表/现金流/每股指标
ContextInfo.get_instrument_detail('000001.SZ')  # 合约详情：名称/涨跌停价/股本/上市日
ContextInfo.get_instrument_type('000001.SZ')    # 证券类型：股/指数/基金/债
ContextInfo.get_trading_dates(...)       # 交易日列表（建议在 after_init 里调）
ContextInfo.get_sector() / get_industry() / get_stock_list_in_sector()  # 板块/行业/成分股
```

### 3.5 数据下载

```python
ContextInfo.download_history_data('000001.SZ', '1m', start_date='20250101', end_date='')
# end_date 为空=增量下载；取历史分钟数据前先调用
```

---

## 4. 交易接口：passorder 下单

`passorder` 是下单核心函数，共 **11 个参数**：

```python
passorder(opType, orderType, accountID, orderCode,
          prType, modelprice, volume,
          strategyName, quickTrade, userOrderId, ContextInfo)
```

### 参数详解

| 参数 | 说明 | 常用值 |
|---|---|---|
| `opType` | 交易类型 | 股票 **23 买 / 24 卖**；两融 27~34；期权 48~51；申购 92 |
| `orderType` | 下单方式 | **1101** 按股/手；**1102** 按金额（期货不支持 1102） |
| `accountID` | 资金账号 | 真实账号字符串，或账号组名；组合交易填篮子名 |
| `orderCode` | 代码 | 带市场后缀 `600000.SH` / `000001.SZ` |
| `prType` | 报价类型 | **5** 最新价；**11** 指定价；14 对手价；42~48 市价 |
| `modelprice` | 价格 | 指定价填具体数值；用 prType 自动取价填 **-1** |
| `volume` | 数量 | 1101 时为股数（买入需 100 整数倍）；1102 时为金额 |
| `strategyName` | 策略名 | 不可省略，用于追踪来源 |
| `quickTrade` | 触发方式 | **0** 走完K线；**1** 立即下单；**2** 立即下单+实时反馈 |
| `userOrderId` | 投资备注 | 便于在委托列表区分，回调里可原样取回 |
| `ContextInfo` | 上下文 | 固定填自身 |

### 常用写法

```python
# 最新价买入 100 股（1手），立即下单
passorder(23, 1101, ContextInfo.accid, '000001.SZ', 5, -1, 100, 'my_strategy', 1, 'buy_01', ContextInfo)

# 指定价 7 元买入 100 股
passorder(23, 1101, ContextInfo.accid, '000001.SZ', 11, 7, 100, 'my_strategy', 1, 'buy_02', ContextInfo)

# 按金额买入 5 万元市值
passorder(23, 1102, ContextInfo.accid, '000001.SZ', 5, -1, 50000, 'my_strategy', 1, 'buy_amt', ContextInfo)

# 卖出 100 股
passorder(24, 1101, ContextInfo.accid, '000001.SZ', 5, -1, 100, 'my_strategy', 1, 'sell_01', ContextInfo)
```

### quickTrade 怎么选（重点）

| 场景 | quickTrade |
|---|---|
| 回测 | 0（回测下该参数基本无效，按 K 线收盘结算） |
| handlebar 盘中即时下单 | 1 |
| **定时器 / init / 行情回调里下单** | **必须 2**（不在 K 线节奏里，传 0/1 信号会被丢弃） |

- 返回值：`0` 表示成功，其他为错误码。
- 撤单：`cancel(order_id, account, ContextInfo)`。
- 目标持仓无直接函数，需自行算差额后下单。

---

## 5. 账户与持仓查询

```python
ContextInfo.get_account_info()   # 资金：可用金额、总资产、市值、冻结金额
# 回测设置
ContextInfo.set_slippage(...)    # 滑点
ContextInfo.set_commission(...)  # 手续费
```

> 持仓/委托/成交的实时变动，推荐用下面的**回调推送**获取，而不是每轮轮询。

---

## 6. 回调推送

所有主推函数**仅在实盘模式生效**，回测/模拟信号模式收不到，需在 `init` 里先 `set_account` 绑定账号。

### 6.1 行情订阅 `subscribe_quote`

```python
def init(ContextInfo):
    ContextInfo.accid = '你的资金账号'
    ContextInfo.set_account(ContextInfo.accid)

    def on_quote(data):          # 闭包直接使用外层 ContextInfo
        print(data)              # data 是 dict，键为股票代码
        # 回调里下单 quickTrade 必须传 2
        # passorder(23,1101,ContextInfo.accid,'600000.SH',5,-1,100,'t0',2,'r1',ContextInfo)

    ContextInfo.subID = ContextInfo.subscribe_quote(
        '600000.SH', period='5m', dividend_type='follow',
        result_type='dict', callback=on_quote)

def handlebar(ContextInfo):
    pass
```

- 返回订阅编号，用于 `unsubscribe_quote(subID)` 取消。
- `period` 支持 `l2transaction/l2order/l2quote` 等 L2 数据。
- 分工建议：`handlebar` 算历史指标（可回测），`subscribe_quote` 盘中实时盯盘。

### 6.2 委托 / 成交回调

```python
def order_callback(ContextInfo, orderInfo):
    # 委托状态变化（仅实盘）
    if orderInfo.m_nOrderStatus == 57:      # 57=废单
        print('废单', orderInfo.m_strInstrumentID, orderInfo.m_strErrorMsg)

def deal_callback(ContextInfo, dealInfo):
    # 成交时触发（仅实盘）
    code = dealInfo.m_strInstrumentID + '.' + dealInfo.m_strExchangeID
    print('成交', code, dealInfo.m_nVolume, '股 @', dealInfo.m_dPrice)
```

委托状态常用档位：**50 已报 / 55 部成 / 56 已成 / 57 废单**；`m_strRemark` 就是下单时的投资备注。

### 6.3 账户资金回调

```python
def account_callback(ContextInfo, accountInfo):
    print(accountInfo.m_dBalance,      # 总资产
          accountInfo.m_dAvailable,    # 可用资金
          accountInfo.m_dPositionProfit)  # 持仓盈亏
    if accountInfo.m_dAvailable < 10000:
        print('[风控] 可用资金不足')
```

---

## 7. 定时器与定时任务

### 7.1 `run_time`（经典）

```python
def init(ContextInfo):
    ContextInfo.run_time("daily_task", "1d", "2026-11-18 14:50:00")

def daily_task(ContextInfo):
    # 到点执行；设置时已过预定时间会立即执行一次，之后按间隔重复
    ticks = ContextInfo.get_full_tick(ContextInfo.get_stock_list_in_sector('沪深A股'))
    ...
```

### 7.2 `schedule_run`（新版，更灵活）

```python
ContextInfo.schedule_run(fn, time_point, repeat_times, interval, group_name)
# repeat_times=-1 无限次；正整数=跑N次后停
# 取消：ContextInfo.cancel_schedule_run('group_name')
```

> 定时器回调里下单 `quickTrade` **必须传 2**。

---

## 8. 时间函数详解

> **核心认知**：QMT 里所有时间都以 **13 位毫秒时间戳（timetag）** 流转。取时间只有一条正确路径 —— 从 K 线/tick 身上拿，而不是问操作系统。

### 8.1 函数清单

| 函数 / 属性 | 返回 | 说明 |
|---|---|---|
| `ContextInfo.barpos` | int | 当前 K 线索引，从 0 开始 |
| `ContextInfo.get_bar_timetag(index)` | int（毫秒） | 取**指定索引** K 线的时间戳，省略 index 即当前 bar |
| `ContextInfo.get_tick_timetag()` | int（毫秒） | 取**最新一分笔**的成交时间，实盘用 |
| `timetag_to_datetime(timetag, format)` | str | 毫秒时间戳 → 格式化字符串 |
| `ContextInfo.get_trading_dates(...)` | list | K 线周期/交易日列表 |
| `ContextInfo.is_last_bar()` / `is_new_bar()` | bool | 是否末 bar / 是否新 bar |

`format` 用 Python 标准格式符，常用的就三个：`'%Y%m%d'`（20261118）、`'%Y%m%d%H%M%S'`（20261118103000）、`'%Y-%m-%d %H:%M:%S'`（2026-11-18 10:30:00）。

### 8.2 最基础的取时写法（回测/实盘通用）

```python
# coding:gbk

def handlebar(ContextInfo):
    # 取当前K线时间戳 → 转可读字符串
    tag = ContextInfo.get_bar_timetag(ContextInfo.barpos)
    bar_time = timetag_to_datetime(tag, '%Y-%m-%d %H:%M:%S')
    print(u'当前K线时间:', bar_time)
```

> 用 `timetag_to_datetime` 就**不要再自己除以 1000**；若改用标准库 `datetime.fromtimestamp(tag / 1000)`，则必须除以 1000，且注意它按**本机时区**解析——服务器在 UTC 时区会整体偏移 8 小时。

### 8.3 取"前 N 根 K 线"的时间（含索引偏移）

```python
def handlebar(ContextInfo):
    i = ContextInfo.barpos
    if i < 5:
        return
    cur  = ContextInfo.get_bar_timetag(i)
    prev = ContextInfo.get_bar_timetag(i - 1)      # 上一根
    five = ContextInfo.get_bar_timetag(i - 5)      # 5根之前
    fmt = '%Y%m%d %H%M%S'
    print(timetag_to_datetime(cur, fmt),
          timetag_to_datetime(prev, fmt),
          timetag_to_datetime(five, fmt))
```

日线下相邻 bar 的时间戳差约 86400000 毫秒；分钟线相邻差 60000 毫秒。可用差值**判断数据是否有缺口**（跨节假日、停牌）。

### 8.4 只用"历史 K 线"时间做判断，别用 `datetime.now()`

```python
# ❌ 错误：回测时拿到的是你电脑的"今天"，不是K线所处的历史那天
import datetime
if datetime.datetime.now().hour >= 14:
    ...

# ✅ 正确：从K线时间里取时分
def handlebar(ContextInfo):
    tag = ContextInfo.get_bar_timetag(ContextInfo.barpos)
    hms = timetag_to_datetime(tag, '%H%M%S')      # 如 '143000'
    if hms >= '145500':                            # 字符串比较即可
        print(u'临近尾盘，不再开新仓')
        return
```

> `'%H%M%S'` 定长补零，直接字符串比较大小是安全的，不必转成 int。

### 8.5 判断"日线是否切换"／"是否当天第一根 bar"

分钟级策略最常见的需求：一天只做一次初始化、只在特定分钟动手。

```python
def handlebar(ContextInfo):
    i = ContextInfo.barpos
    cur  = timetag_to_datetime(ContextInfo.get_bar_timetag(i),   '%Y%m%d')
    prev = timetag_to_datetime(ContextInfo.get_bar_timetag(i-1), '%Y%m%d')
    if i > 0 and cur != prev:
        print(u'新的一天开始:', cur)          # 日切点，适合重置当日计数
        ContextInfo.day_trade_count = 0

    hms = timetag_to_datetime(ContextInfo.get_bar_timetag(i), '%H%M%S')
    if hms == '100000':                        # 只在 10:00 那根 bar 动手
        do_something(ContextInfo)
```

### 8.6 交易时段判断（可复用工具函数）

`ContextInfo` 没有内置的 `is_trading_time`，自己写一个，用 bar 时间判断，回测和实盘都成立：

```python
# coding:gbk

MORNING   = ('093000', '113000')
AFTERNOON = ('130000', '150000')

def in_trading_session(ContextInfo):
    """当前K线时间是否落在A股连续竞价时段"""
    hms = timetag_to_datetime(
        ContextInfo.get_bar_timetag(ContextInfo.barpos), '%H%M%S')
    return MORNING[0] <= hms <= MORNING[1] or AFTERNOON[0] <= hms <= AFTERNOON[1]

def is_auction(ContextInfo):
    """是否集合竞价时段（9:15-9:25 可撤 / 9:25-9:30 不可撤 / 14:57-15:00 收盘竞价）"""
    hms = timetag_to_datetime(
        ContextInfo.get_bar_timetag(ContextInfo.barpos), '%H%M%S')
    return '091500' <= hms < '093000' or '145700' <= hms <= '150000'

def handlebar(ContextInfo):
    if not in_trading_session(ContextInfo):
        return                      # 午休、盘后一律不产生信号
    ...
```

盘中实时逻辑（订阅回调里）改用 tick 时间：

```python
def on_quote(data):
    tick_time = timetag_to_datetime(ContextInfo.get_tick_timetag(), '%H%M%S')
    print(u'分笔时间:', tick_time)
```

> 订阅返回的 `data[code]['time']` 有时本身就是 `20250320135204` 这种紧凑字符串，直接切片比较即可，**不要再当时间戳去转换**。

### 8.7 `get_trading_dates` — 交易日历

```python
ContextInfo.get_trading_dates(stockcode, start_date, end_date, count, period='1d')
```

| 参数 | 说明 |
|---|---|
| `stockcode` | 代码，如 `'600000.SH'`；`''` = 当前主图代码 |
| `start_date` | `'20170101'` 或 `'20170101000000'`；`''` = 最小交易日 |
| `end_date` | 同上；`''` = 当前 bar 时间 |
| `count` | `>0` 取 end_date 往前 N 个；`-1` = 全部 |
| `period` | `1d`/`1m`/`5m`/`15m`/`30m`/`1h`/`1w`/`1mon` 等 |

返回 list：日线是 `['20170101', '20170102', ...]`；其它周期是 `['20170101010000', ...]`（分钟 bar 会带上 bar 序号段，非标准时分）。

```python
# 用法一：取最近 N 个交易日
days = ContextInfo.get_trading_dates('', '', '', 10, '1d')

# 用法二：判断"今天是不是交易日"（缓存日历，避免每轮都调）
def after_init(ContextInfo):
    cal = ContextInfo.get_trading_dates('', '', '', 400, '1d')
    ContextInfo.cal_set = set(cal)

def is_trading_day(ContextInfo, date_str):
    return date_str in ContextInfo.cal_set
```

**⚠️ 三条硬约束**

1. **`start_date` 与 `count` 互斥**：传了 `start_date` 就别同时传 `count`，期望"区间内再限条数"会得不到想要的结果。
2. **不能在 `init` 里调**：交易日历类接口在 `init` 执行完之前尚未就绪，要放到 `after_init` / `handlebar` / `run_time` 里。
3. **依赖客户端下载节假日数据**：菜单「数据管理 → 节假日数据」没更新，法定节假日会被误判为交易日，建议每年年初更新一次。

### 8.8 时区与安全转换模板

QMT 时间戳基于 **UTC+8（北京时间）**。若要把 timetag 变成 `datetime` 对象做加减运算，显式带时区最稳：

```python
import datetime as dt

def tag_to_dt(timetag):
    """毫秒时间戳 → 带 Asia/Shanghai 时区的 datetime"""
    return dt.datetime.fromtimestamp(timetag / 1000,
                                     tz=dt.timezone(dt.timedelta(hours=8)))

def handlebar(ContextInfo):
    d = tag_to_dt(ContextInfo.get_bar_timetag(ContextInfo.barpos))
    print(d.year, d.month, d.day, d.hour, d.minute)
    print(d.strftime('%Y-%m-%d %H:%M:%S'))
```

> 只做展示 → 用 `timetag_to_datetime`；要做时间差、跨日计算 → 用上面这个 `datetime` 版本。

### 8.9 时间相关的坑

- **回测里用 `time.sleep()`**：阻塞调度，回测时间轴错乱、实盘卡死。
- **盘中每 tick 调日历接口**：`get_trading_dates` 有开销，在 `init`/`after_init` 里取一次缓存起来。
- **分钟数据跨午休**：`113000` 与 `130000` 之间不是连续 1 分钟，做"连续N分钟"计数要按时间戳差值过滤，别只数 bar 个数。
- **变量回滚**：`ContextInfo` 上的自定义变量在实盘**同一根 K 线内的 tick 之间会回滚**，中间 tick 的修改不保留，只有 K 线闭合那次生效。跨 bar 要留的状态放**外部全局变量**或独立对象。

---

## 9. 画图函数详解

三个函数把策略内部的计算过程直接画到 K 线图上，是**调试策略最省事的工具**——不用打日志也能看出信号为什么没触发。全部无返回值，只在界面生效，不影响交易逻辑。

### 9.1 `paint` — 画指标线／柱

```python
ContextInfo.paint(name, value, index, line_style, color='white', limit='')
```

| 参数 | 类型 | 说明 |
|---|---|---|
| `name` | string | 指标名，显示在图表左上角数据区 |
| `value` | number | 当前 K 线上的**单个数值**（不是数组） |
| `index` | number | 绘制位置，`-1` = 按主图当前索引 |
| `line_style` | number | `0` 曲线；`42` 柱状线 |
| `color` | string | `blue`/`brown`/`cyan`/`green`/`magenta`/`red`/`white`/`yellow`，默认 white |
| `limit` | string | `''` 正常；`'noaxis'` 不影响坐标轴缩放；`'nodraw'` 只算不画 |

> 只有 **8 种内置颜色、2 种线型**，没有线宽参数——想要"粗细"效果用 `42` 柱状线代替。

**基本用法（每根 bar 喂一个值，连成线）**

```python
# coding:gbk

def init(ContextInfo):
    ContextInfo.set_universe(['000001.SZ'])
    ContextInfo.stock = '000001.SZ'

def handlebar(ContextInfo):
    data = ContextInfo.get_market_data(['close'],
                                       stock_code=[ContextInfo.stock],
                                       period=ContextInfo.period,
                                       count=25)
    close = data[ContextInfo.stock]['close']
    if len(close) < 20:
        return
    ma5  = close[-5:].mean()
    ma20 = close[-20:].mean()
    ContextInfo.paint('MA5',  ma5,  -1, 0, 'red')
    ContextInfo.paint('MA20', ma20, -1, 0, 'blue')
```

**柱状线 + 变色（MACD 红绿柱的标准写法）**

```python
    diff = ma5 - ma20
    color = 'red' if diff >= 0 else 'green'
    ContextInfo.paint('DIFF', diff, -1, 42, color)
```

每个 bar 用**同一个 name** 画，QMT 会自动把各 bar 的值串成一条完整曲线/柱序列；换个 name 就是另一条线。

**`noaxis` 的用途**：主图上画一个量级很小的值（比如 0/1 信号），不加 `noaxis` 会把 K 线价格轴压扁到看不清。

```python
ContextInfo.paint('多头排列', 1 if ma5 > ma20 else 0, -1, 0, 'cyan', 'noaxis')
```

**`nodraw` 的用途**：只想在左上角数据区看数值，不在图上留线。

```python
ContextInfo.paint('持仓天数', ContextInfo.hold_days, -1, 0, 'white', 'nodraw')
```

**在 `init` 里画固定元素**（官方示例的写法，画一条昨收基准线）：

```python
def init(ContextInfo):
    tag = ContextInfo.get_bar_timetag(ContextInfo.barpos)
    value = ContextInfo.get_close_price(ContextInfo.stock, '', tag)
    ContextInfo.paint('close', value, -1, 0, 'white', 'noaxis')
```

### 9.2 `draw_text` — 在图上标文字

```python
ContextInfo.draw_text(condition, position, text)
```

| 参数 | 类型 | 说明 |
|---|---|---|
| `condition` | bool | 为 True 才在当前 bar 绘制 |
| `position` | number | 文字的 Y 轴位置，通常给价格（`high`/`low`） |
| `text` | string | 要显示的文字 |

```python
def handlebar(ContextInfo):
    data = ContextInfo.get_market_data(['close', 'high', 'low'],
                                       stock_code=['000001.SZ'],
                                       period=ContextInfo.period, count=25)
    d = data['000001.SZ']
    if len(d) < 20:
        return
    ma5  = d['close'][-5:].mean()
    ma20 = d['close'][-20:].mean()
    prev5  = d['close'][-6:-1].mean()
    prev20 = d['close'][-21:-1].mean()

    high, low = d['high'][-1], d['low'][-1]
    if prev5 <= prev20 and ma5 > ma20:
        ContextInfo.draw_text(True, low * 0.99, u'金叉买入')   # 标在K线下方
    if prev5 >= prev20 and ma5 < ma20:
        ContextInfo.draw_text(True, high * 1.01, u'死叉卖出')  # 标在K线上方
```

> `draw_text` **没有颜色参数**，颜色跟随该指标线的配色；想区分买卖，靠位置（上方/下方）和文字本身。`position` 是价格坐标，所以要乘个 0.99/1.01 留出空隙，否则字会被 K 线盖住。

### 9.3 `draw_number` — 在图上标数字

```python
ContextInfo.draw_number(cond, height, number, precision)
```

| 参数 | 类型 | 说明 |
|---|---|---|
| `cond` | bool | 为 True 才绘制 |
| `height` | number | 数字显示的 Y 轴高度（价格） |
| `number` | number | 要显示的数字 |
| `precision` | number | 小数位数，**取值 0–7** |

```python
    # 在最高价上方标出当前的均线差值，保留2位
    ContextInfo.draw_number(True, high * 1.02, ma5 - ma20, 2)

    # 只在信号 bar 上标出 MA5 的值
    ContextInfo.draw_number(ma5 > ma20, low * 0.98, ma5, 3)
```

官方最简示例：`ContextInfo.draw_number(1 > 0, close, 66, 1)` —— 在当前收盘价位置画出数字 66，保留 1 位小数。

### 9.4 三件套组合：把调试信息全画到图上

```python
# coding:gbk

def init(ContextInfo):
    ContextInfo.set_universe(['000001.SZ'])
    ContextInfo.stock = '000001.SZ'
    ContextInfo.bar_count = 0

def handlebar(ContextInfo):
    code = ContextInfo.stock
    data = ContextInfo.get_market_data(['close', 'high', 'low'],
                                       stock_code=[code],
                                       period=ContextInfo.period,
                                       count=25)
    d = data[code]
    if len(d) < 20:
        return

    ma5, ma20 = d['close'][-5:].mean(), d['close'][-20:].mean()
    p5  = d['close'][-6:-1].mean()
    p20 = d['close'][-21:-1].mean()
    high, low, close = d['high'][-1], d['low'][-1], d['close'][-1]

    # 1) 线：主图叠加双均线
    ContextInfo.paint('MA5',  ma5,  -1, 0, 'red')
    ContextInfo.paint('MA20', ma20, -1, 0, 'blue')

    # 2) 柱：差值，正负变色（不挤压主图坐标）
    ContextInfo.paint('均线差', ma5 - ma20, -1, 42,
                      'red' if ma5 >= ma20 else 'green', 'noaxis')

    # 3) 文字：信号标记
    if p5 <= p20 and ma5 > ma20:
        ContextInfo.draw_text(True, low * 0.99, u'金叉')
    elif p5 >= p20 and ma5 < ma20:
        ContextInfo.draw_text(True, high * 1.01, u'死叉')

    # 4) 数字：只在最后一根bar显示当前值，避免图上数字糊成一片
    if ContextInfo.is_last_bar():
        ContextInfo.draw_number(True, close * 1.005, ma5, 2)
        ContextInfo.draw_number(True, close * 0.995, ma20, 2)
```

### 9.5 画图相关的坑

- **`value` 必须是单个数**：`paint` 每根 bar 只吃一个数值，传一整个 Series/数组会画不出来或报错——要画整条线，靠的是"每根 bar 各调一次同名 paint"。
- **指标名要固定**：动态拼 name（如 `'MA' + str(i)`）会生成一堆互不相连的线。
- **忘记 `noaxis`**：在小量级指标（0/1 信号、涨跌幅%）上极容易把主图价格轴压变形。
- **每根 bar 都 `draw_number`**：图上数字会叠成黑块，用 `is_last_bar()` 或信号条件限流。
- **画图只作用于界面**：回测报告、实盘成交与其无关，不要拿 paint 的值去做逻辑判断，用普通变量存一份。
- **颜色写错不报错**：只认那 8 个英文色名，写 `'#FF0000'` 或 `'r'` 会静默退成默认白色。

---

## 10. 高频踩坑清单

1. **中间 tick 写状态** → 同一 K 线内 tick 修改会回滚，计数器/持仓标记只在 K 线闭合后更新。
2. **混淆内置模型与 xtquant** → `handlebar` 只存在于客户端模型策略，外部 xtquant 脚本没有此回调，两套数据独立。
3. **handlebar 里做重网络 IO** → 盘中每 tick 重复调用会卡死，网络请求放 `init` 或加时间判断限频。
4. **忘记预热 K 线** → 算 N 日均线时起始几根数据不足，回测区间要预留前置数据。
5. **用 `time.sleep()`** → 阻塞整个策略调度，回测失效、实盘卡死。
6. **账号未绑定就下单** → `init` 里必须先 `set_account`，否则交易/回调不生效。
7. **回调/定时器里 quickTrade 传 0/1** → 信号被丢弃，必须传 2。
8. **历史K线上重复发实盘单** → 用 `is_last_bar()` / `do_back_test` 判断，避免在历史 bar 上触发委托。

---

## 11. 完整示例：双均线策略

```python
# coding:gbk

def init(ContextInfo):
    ContextInfo.set_universe(['000001.SZ'])
    ContextInfo.accid = '你的资金账号'
    ContextInfo.set_account(ContextInfo.accid)
    ContextInfo.fast = 5
    ContextInfo.slow = 20

def handlebar(ContextInfo):
    code = '000001.SZ'
    # 取慢线长度+若干根收盘价
    data = ContextInfo.get_market_data_ex(
        ['close'], [code], period=ContextInfo.period,
        count=ContextInfo.slow + 5, dividend_type='follow',
        subscribe=not ContextInfo.do_back_test)
    close = data[code]['close']
    if len(close) < ContextInfo.slow:
        return

    ma_fast = close[-ContextInfo.fast:].mean()
    ma_slow = close[-ContextInfo.slow:].mean()
    prev_fast = close[-ContextInfo.fast-1:-1].mean()
    prev_slow = close[-ContextInfo.slow-1:-1].mean()

    # 金叉买入
    if prev_fast <= prev_slow and ma_fast > ma_slow:
        passorder(23, 1101, ContextInfo.accid, code, 5, -1, 100,
                  'ma_strategy', 1, 'golden_cross', ContextInfo)
    # 死叉卖出
    elif prev_fast >= prev_slow and ma_fast < ma_slow:
        passorder(24, 1101, ContextInfo.accid, code, 5, -1, 100,
                  'ma_strategy', 1, 'dead_cross', ContextInfo)

    # 画图
    ContextInfo.paint('MA5', ma_fast, -1, 0, 'color=red')
    ContextInfo.paint('MA20', ma_slow, -1, 0, 'color=blue')
```

> 该示例 `handlebar` 逻辑回测/实盘通用；`subscribe` 按模式自动切换，实盘走订阅拿动态行情，回测走本地数据。上实盘前务必先用回测验证，并加上持仓判断避免重复下单。

---

### 参考资料
- 迅投官方知识库：dict.thinktrader.net（passorder、subscribe_quote、schedule_run、成交回报主推、枚举常量）
- QMT Python API 参考手册、聚宽迁移指南等公开资料

*具体参数可选值、券商权限与功能，以你本地 QMT 客户端内置知识库文档及开户券商实际配置为准。*
