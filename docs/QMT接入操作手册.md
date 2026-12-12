# QMT 接入操作手册（2026-11-18）

> 适用：把本项目「共振交易控制台（PC exe）」的挂单通过 **QMT 内置 Python 策略**真实报单。
> 参考文档：`docs/refer_docs/QMT内置Python接口使用指南.md`（迅投 QMT 内置 `ContextInfo`/`passorder` 体系）。
> ⚠️ 本项目当前另有外部 `xtquant` 网关（`core/broker_api/`），**那是另一条链**；本手册讲的是 QMT 客户端**内置策略文件桥接**，两者不要混用。

---

## 0. 先回答最常见的三个问题

**Q：必须下载 QMT 吗？**
A：**必须**。QMT 是券商提供的量化交易客户端，不是 pip 包，不能由本项目代为安装。需要向你的券商申请开通「QMT / 量化交易」权限后，由券商给安装包和资金账号。

**Q：账号密码存在哪里？**
A：**本项目不存密码**。你只在 QMT 客户端登录时输一次密码；我们只存资金账号 ID（QMT 客户端内可见）等非敏感项。

**Q：测试阶段会不会真的下单？**
A：默认不会。系统有三重保险（见 §6）：三闸全关 + GUI 二次确认 + QMT 桥接默认关。测试请先用券商给的**模拟账号**。

---

## 1. 前置条件（你这边要做的）

| 项 | 说明 | 状态 |
|---|---|---|
| 券商 QMT 权限 | 向券商申请「量化交易/QMT」，一般有资金门槛（各券商不同，常见 50 万） | 需你申请 |
| QMT 客户端 | 券商给的安装包，安装后**登录一次**（密码只在 QMT 输） | 需你安装 |
| 资金账号 | 券商给的账号，QMT 客户端里能看到 | 需你记录 |
| 模拟账号 | 大部分券商同时提供模拟盘，**先用它跑通链路** | 建议 |
| 数据下载 | QMT 里「数据管理」下载沪深 A 股日线/分钟线（内置策略取历史前必须） | 需你操作 |

---

## 2. 架构：为什么要文件桥接

QMT 内置策略跑在 **QMT 客户端自己的 Python 进程**里，只有 `ContextInfo` / `passorder` 等内置 API，
**无法 import 本项目的 smalltools 模块**。所以两边用文件交换：

```
PC exe「雷达 → 共振交易」点下单
   │
   ├─ 写 data/qmt_bridge/orders.json ──────────┐
   │   （多档挂单，code: sh603650 → 603650.SH）    │
   │                                              ▼
   │                         QMT 内置策略 run_time 每 N 秒轮询
   │                              │
   │                              ├─ passorder(23/24, 1101, accid, code, 11, price, qty,
   │                              │             strategyName, 2, tag, ContextInfo)
   │                              │   ★ prType=11 指定价；quickTrade=2（定时器回调必须）
   │                              └─ deal_callback / order_callback
   │                                              │
   └─ GUI「查看QMT成交回写」◀── fills.json ◀───────┘
```

**为什么 quickTrade 必须是 2**：QMT 文档明确——定时器/init/行情回调里下单传 0/1 信号会被丢弃，只有 2 是"立即下单+实时反馈"。

**为什么 prType=11**：我们要的是"低吸挂单价"，不是市价追高，所以用指定价。

---

## 3. 用户需要从 UI 输入的信息

打开 **PC exe → 雷达 → 共振交易**，页面底部「🔌 QMT 内置策略桥接」区：

| 字段 | 默认值 | 你要填什么 | 敏感性 |
|---|---|---|---|
| 启用开关 | 关 | 跑通链路后勾选 | — |
| **资金账号** | 空 | 券商给的账号（QMT 客户端可见） | 非敏感（**不存密码**） |
| 策略名 strategyName | StockAnalysisResonance | 可改，便于在 QMT 委托列表区分来源 | — |
| 轮询间隔(秒) | 10 | QMT 策略多久读一次 orders.json，默认够用 | — |
| 单笔上限(元) | 30000 | 与半仓 25000 呼应，超过拒单 | — |

保存后落 `data/qmt_inner_config.json`（原子写）。**密码绝不落盘**。

同时，页面上半部分的共振交易参数也要设好（这些与 QMT 无关但影响订单）：
- 仓位上限 50000、实际使用比例 0.5（半仓→可用 25000）
- 股价上限 50、最多持股 1、主板开关默认开

---

## 4. 部署步骤（按顺序做）

### 步骤 1：安装并登录 QMT
1. 安装券商给的 QMT 客户端。
2. 用券商账号登录（密码只在这里输）。
3. 记录资金账号（客户端账户栏可见）。
4. 数据管理 → 下载沪深 A 股日线数据（取历史 K 线前必须）。

### 步骤 2：在 PC exe 填配置
1. 打开本项目 exe → 雷达 → 共振交易。
2. 底部 QMT 桥接区：勾选启用、填资金账号、策略名保持默认、间隔 10、上限 30000 → **保存**。
3. 看到状态栏显示「桥接目录 …/data/qmt_bridge」即成功。

### 步骤 3：在 QMT 里新建内置策略
1. QMT 客户端 → **模型研究 → Python 模型 → 新建策略**。
2. 打开本项目文件 `core/qmt/WBO.py`（GBK 编码，QMT 编辑器默认 GBK），**全部复制**粘贴进去。
3. 找到文件顶部常量区，把 `ACCOUNT_ID = ''` 改成你的资金账号（与 exe 里填的保持一致）：
   ```python
   ACCOUNT_ID = '你的资金账号'       # 例：'12345678'
   STRATEGY_NAME = 'StockAnalysisResonance'
   CHECK_INTERVAL_SEC = 10
   MAX_ORDER_AMOUNT = 30000.0
   MAIN_BOARD_ONLY = True
   ```
4. 保存模型，命名为比如 `StockAnalysisResonance`。

### 步骤 4：先用券商模拟账号跑通 orders→fills 链路
> ⚠️ 2026-11-18 安全修复后口径已变（旧文档的"模拟下单写桥接"已作废）：
> **API_SIM 只走 paper 风控/审计，并清空 orders.json，绝不向 QMT 报单。**
> 要验证 QMT 桥接链路，必须用「真实下单」按钮 + 三闸全开 + **QMT 里登的是券商模拟账号**。

1. QMT 切到**模拟账号**（券商一般同时提供），启动刚建的模型。看到日志打印 `[StockAnalysis] init ok, bridge=...` 即策略在跑。
2. 本项目三闸全开（`TRADE_LIVE=1 + LIVE_TRADING=1 + LIVE_RESONANCE=1`，见 §6），GUI 勾选桥接启用并填好账号。
3. PC exe 共振交易页 → 点「🔴 真实下单」→ 二次确认。此时 PC 侧用 `live_token()`（含三闸状态）签发非空 token 写入 orders.json。
4. 等 10~30 秒 → 点「📥 查看QMT成交回写」，应看到 `SENT` / `DEAL` 状态，说明 token 校验 + orders→fills 链路通了。
5. 验证完成后，如需切回纯模拟：关闭三闸，并在 GUI 点「▶️ 模拟下单」（会清空 orders.json）。

### 步骤 5：确认无误后再切实盘
1. QMT 切回真实账号。
2. 本项目三闸全开（见 §6）。
3. exe 点「🔴 真实下单」→ 弹窗二次确认 → 报单。

---

## 5. 三种执行模式（log 一眼看清）

| 模式 | 数据来源 | 买卖 | log 前缀 | 何时用 |
|---|---|---|---|---|
| WEB_SIM | 抓网页 | 模拟 | `[MODE=WEB_SIM 📄网页+模拟]` | 零接口依赖的旧方式 |
| **API_SIM（默认）** | 真实行情接口 | 模拟 | `[MODE=API_SIM 🔌真实接口+模拟]` | 日常模拟：只走 paper 审计，**清空 orders.json，不向 QMT 报单**（token 为空，QMT 强制校验） |
| API_LIVE | 真实行情接口 | 真实 | `[MODE=API_LIVE 🔴真实接口+实盘]` | 三闸全开 + 二次确认后；PC 签发 token 写 orders.json，QMT 校验 token 后才 passorder（真实成交看 QMT fills） |

命令行也可指定：`python smalltools/_resonance_executor.py --mode API_SIM --check`（只看候选不下单）。

---

## 6. 安全检查清单（实盘前逐项确认）

- [ ] QMT 已登录**真实**账号且资金充足
- [ ] 本项目三闸全开：`TRADE_LIVE=1` + `LIVE_TRADING=1` + `LIVE_RESONANCE=1`
  - 查看当前状态：`python smalltools/_live_trade_switch.py`
- [ ] exe 里仓位参数正确（上限 50000、半仓 0.5 → 可用 25000）
- [ ] 股价上限 50、主板开关开、只做一只票
- [ ] GUI 点真实下单时**二次确认弹窗**已核对
- [ ] QMT 策略日志无报错，`fills.json` 能正常回写
- [ ] 先用**最小金额**（如单笔上限改 5000）试一单，确认成交再恢复正常额度

---

## 7. 常见问题

**Q1：点了下单，QMT 没反应？**
1. **先确认模式**：如果点的是「▶️ 模拟下单」(API_SIM)，QMT 没反应是**预期行为**——模拟模式会清空 orders.json（token 为空），QMT 强制校验后直接返回，绝不报单。要测桥接链路必须用「🔴 真实下单」+ 三闸全开 + QMT 登模拟账号。
2. 真实下单模式下看 exe 状态栏是否显示「已签发 N 档真单到 QMT 桥接」——没有说明三闸未开/桥接开关没勾/账号没填（token 不会签发）。
3. 看 `data/qmt_bridge/orders.json`：`meta.live=true`、`meta.token` 非空、`orders` 非空且 `consumed=false`——三项缺一 QMT 都不会报单。
4. QMT 策略是否在跑（日志有 `init ok`，且桥接目录存在——目录不存在的报错会明确打印）；
5. `run_time` 的间隔是否设太长。

**Q2：QMT 报"废单"（status 57）？**
- 看 `fills.json` 的 `reason`；常见原因：账号没绑定（`set_account` 没调）、代码格式错（应是 `603650.SH` 不是 `sh603650`）、数量不是 100 整数倍、超出涨跌停价。

**Q3：同一档被重复下单？**
- QMT 策略内 `ContextInfo.processed` 集合按 `id` 去重；如果模型重启，集合清空但 orders.json 里 `consumed` 仍是 false → 可能重复。解决：重启动模型前确认 fills 已回写，或手工把 orders.json 的 `consumed` 置 true。

**Q4：为什么不用外部 xtquant 网关？**
- 外部网关（`core/broker_api/qmt.py`）需要 QMT 开启"迅投量化服务端口"，与你文档里的**内置策略**是两条路。内置策略的优势：不用额外端口、回调推送实时；本手册走内置策略。

**Q5：密码会不会泄露？**
- 不会。配置文件 `data/qmt_inner_config.json` 只有 `account_id`/`strategy_name` 等非敏感字段，源码里也明确不采集密码。密码只在 QMT 客户端登录时输入。

---

## 8. 相关文件速查

| 文件 | 作用 |
|---|---|
| `smalltools/qmt/_qmt_inner_config.py` | 配置单一事实源 + orders/fills 读写 |
| `data/qmt_inner_config.json` | UI 保存的非敏感配置 |
| `data/qmt_bridge/orders.json` | PC → QMT 的挂单指令 |
| `data/qmt_bridge/fills.json` | QMT → PC 的成交/状态回写 |
| `core/qmt/WBO.py` | 要粘贴进 QMT 的内置策略（UTF-8） |
| `AutoQuant/autoquant/gui/resonance_trade_tab.py` | exe「共振交易」页（含 QMT 设置区） |
| `docs/refer_docs/QMT内置Python接口使用指南.md` | 迅投官方接口参考 |

---

> **最后提醒**：本手册只是技术接入说明，不构成投资建议。实盘前请先用模拟盘完整跑通至少 3 个交易日，确认订单/成交/风控都符合预期。


## 2026-11-19 安全加固补充（token 验签 + 闸心跳）

QMT 桥接安全从"非空 token"升级为四重校验，缺一拒绝报单：
1. `meta.live=true`
2. **三闸心跳** `data/qmt_bridge/live_heartbeat.json` 的 `live=true` 且 30 秒内 —— PC 关闸后立即写心跳，QMT 下轮即停（撤回旧指令）
3. **HMAC-SHA256 验签**：token = `时间戳|账号|策略名|签名`，密钥来自 `AutoQuant/.secret_pass`，三闸全开签发时自动落 `data/qmt_bridge/qmt_hmac.key`
4. 账号/策略名与 QMT 策略常量一致

**部署新增一步**：把 PC 上 `data/qmt_bridge/qmt_hmac.key` 复制到 QMT 模型能访问的同名路径；QMT 策略启动时读该文件验签，缺失则 fail-closed 不报单。

**单笔上限**：QMT 策略不再用硬编码 30000，改为从 orders.json 的 `meta.max_order_amount` 读（GUI 改限额即时生效）。
**失败重试**：`passorder` 返回非0（废单/资金不足）的档位保持 consumed=false，下轮可重试，不再"失败即永久跳过"。
**失败单不记成功**：交易网关逐笔判定 result.ok，只有真正成功的档位才标 FILLED。


---

## §7 2026-11-20 补充：分笔周期 / 模拟桥接 / 实时数据导出

### 7.1 ⚠️ 策略必须跑在「分笔线」周期，否则盘中完全不工作
用户实测+文档确认：QMT 策略周期选**日线**时，`handlebar` 只在**收盘后日线闭合那一刻**触发一次；
盘中 9:30–15:00 即使价格满足条件也不会跑。而本桥接策略在模拟模式下 `run_time` 定时器不触发，
**唯一驱动就是 handlebar** —— 所以日线周期 = 盘中永远不轮询 orders.json = 下单指令发不出去。

**正确做法**：QMT 策略运行界面把周期选成【分笔】(tick)，每来一笔成交就触发一次 handlebar，
盘中实时轮询桥接目录。新版策略 `init()` 会打印当前周期并提示，若日志见「若周期为日线,盘中不会轮询」
就是周期选错了，立即改成分笔线重跑。

### 7.2 QMT 模拟模式桥接开关（验证 passorder 链路，不碰真钱）
账号是实盘账号时，绝不直接开真闸测试。新增独立开关 **QMT_SIM_BRIDGE**：
- GUI「共振交易 → 实盘开关 → QMT模拟」区，点「🟡 开启QMT模拟桥接」，二次确认后开启；
- 它**独立于 TRADE_LIVE 总闸**（真闸优先，SIM 闸只在真闸关时生效），不会碰 paper/真 gateway；
- 开启后 `live_token()` 签发带 `sim:true` 的 token + 心跳 + `sim_mode.flag`，
  通过「真实下单」按钮发的测试单会被 QMT 策略 passorder；
- **前提：QMT 客户端必须停在「模拟模式」(编辑器模拟按钮)**，实盘账号+模拟模式 = QMT 内部模拟撮合，不真扣钱；
  若在实盘模式使用会真下单！用完务必点「关闭模拟桥接」撤回心跳。
- QMT 端新策略对 sim 单的 user_order_id 加 `BS|/SS|` 前缀，fills.json 可区分模拟成交。

### 7.3 HMAC 密钥兼容修复
旧版 QMT 端对 `qmt_hmac.key` 又做一次 sha256，但 PC 写的是已 hash 的 32 字节，导致验签必然失败。
新版 QMT 端改为两种 key 都尝试（文件字节直用 / 再 hash），兼容两种部署方式。

### 7.4 实时数据：QMT 内置策略导出快照（外部 xtquant 连不上）
实测外部 Python `xtquant` 报「无法连接xtquant服务」，即使 QMT 客户端在跑。
可行通道：QMT 内置策略（能取数）把指数实时价写到 `data/qmt_bridge/market_snapshot.json`，
PC 侧 `smalltools/qmt/_qmt_snapshot.py` 读取，`core/data_source.qmt_index_state()` 提供状态/闸门用。
- **限制**：快照只有指数收盘价，不是完整 K 线；完整回测 K 线仍走 kline_store / LIVE_QUOTE。
- **资金流**：QMT 无原生主力净流入接口，仍用新浪/东财联网源（`_stock_fundflow.py`）。
- 新版策略需重新粘贴到 QMT（旧的是加密编译产物，无法增量更新）。

**复现/自检**：`python smalltools/qmt/_qmt_probe.py`（链路探针）、`python smalltools/qmt/_qmt_snapshot.py`（快照自检）。


### 7.5 2026-11-20 实测更正：周期不必强行分笔，1分钟也行；模拟桥接链路已验证
**实测证据**（QMT 跑 `[1分钟]` 周期 + `start simulation mode`）：
- 开 QMT_SIM_BRIDGE 闸 → 17:13:21 写模拟单 → **17:13:24 (+4秒) fills.json 出现 `SENT/ret=0`**。
- 说明 handlebar 在**模拟/实盘运行态**下，未闭合 K 线**每个 tick 都触发**（文档 §2 第75行），
  不只是 K 线闭合那一刻。所以 **1分钟周期盘中也是持续轮询**，4 秒内响应，token 30秒 TTL 完全够用。
- 只有**回测模式**才是"一根 K 线跑一次 handlebar"。
- ⚠️ 7.1 节"必须分笔"的说法过于绝对：日线在模拟/实盘态下未闭合K线也每tick触发handlebar，
  理论上也能轮询；但日线主图可能受其他限制，稳妥仍推荐 1分钟或分笔。1分钟已实测可用。

**模拟桥接验证流程**（已跑通）：
1. QMT 客户端确认在模拟模式（运行模式开关=模拟/虚拟账户，日志 `start simulation mode`）；
2. exe「共振交易 → QMT模拟」点「开启QMT模拟桥接」（二次确认）；
3. 点「真实下单」发测试单（可先用小额）；
4. 看 `data/qmt_bridge/fills.json`：`SENT/ret=0` = passorder 链路通（收盘时段只有 SENT 无 DEAL 属正常）；
5. 用完点「关闭模拟桥接」撤回心跳。全程 QMT 虚拟账户，不碰真钱。

**数据导出实测**：新策略 `market_snapshot.json` 已生成；首次因用 `xtquant.xtdata` 取数失败只有时间戳，
已改用 `ContextInfo.get_full_tick` / `ContextInfo.get_market_data_ex`（内置策略正确接口），需重新粘贴策略生效。


---

## §8 QMT 接口体系说明 + 外部 API 连接方案（2026-11-20 实查）

### 8.1 QMT 有两套完全不同的 Python 接口（务必分清）
| 体系 | 运行位置 | 入口 | 能否取实时行情 | 本项目用途 |
|---|---|---|---|---|
| **内置策略** | QMT 客户端进程内 | `init(ContextInfo)` + `handlebar(ContextInfo)` | ✅ 能（`ContextInfo.get_full_tick` / `get_market_data_ex`） | 当前桥接 `WBO.py` 走这条 |
| **外部 xtquant** | 独立 Python 进程 | `from xtquant import xtdata/trader` | ⚠️ 需额外开启服务 | 想让 exe/回测直连走这条 |

### 8.2 实测：当前外部 xtquant 连不上
```
python -c "from xtquant import xtdata; xtdata.get_market_data_ex(...)"
→ Exception: 无法连接xtquant服务，请检查QMT-投研版或QMT-极简版是否开启
```
进程看：只有 `XtItClient.exe`（普通客户端），**没有** xtdata 服务进程。

### 8.3 关闭这个限制的关键文件（本机实查 D:\QMT）
- **`D:\QMT\bin.x64\XtMiniQmt.exe`** —— 极简/极速交易模式主程序，**必须启动它**外部 xtquant 才能连。
- `D:\QMT\bin.x64\miniquote.exe` —— 行情服务；`minibroker.exe` —— 交易服务。
- `D:\QMT\xtmodel\config\xtquantservice.lua` —— 配置 `server_xtquant` 地址 **`0.0.0.0:58610`**（quant服务监听端口）。
- `D:\QMT\bin.x64\Lib\site-packages\xtquant\` —— Python 包（当前 pip 环境能 import，只是连不上服务）。

### 8.4 要开外部 API，需要你做（我无法代劳）
1. 确认券商已开通 **QMT 极速交易/miniqmt 权限**（普通 QMT 权限不含外部 API）；
2. 启动 `D:\QMT\bin.x64\XtMiniQmt.exe`（极速模式），登录同一资金账号；
3. 我再跑 `python smalltools/qmt/_qmt_probe.py` 类似探针验证 `xtdata.get_market_data_ex` 能取到数；
4. 通了以后，exe 的 `REALTIME_BROKER=1`（`core/data_source.py`）就能走真 QMT 实时 K 线，回测也能切 QMT 源。

### 8.5 在没开 miniqmt 前的可用方案
- **实时价**：QMT 内置策略导出 `market_snapshot.json`（已实现，需重新粘贴策略生效）；
- **完整回测 K 线**：仍用 `data/kline_store.json`（全历史日K）+ 腾讯实时，口径与 QMT 一致但非 QMT 直连。

### 8.6 接口方法速查（内置策略，来自 refer_docs 指南）
- `ContextInfo.get_full_tick([codes])` → 实时快照（lastPrice/open/high/low/lastClose/volume/amount/十档）；
- `ContextInfo.get_market_data_ex(field_list, stock_list, period='1d/1m/5m/...tick', count=N, subscribe=True)` → 历史K线 DataFrame；
- `ContextInfo.run_time(callback, '{}nSecond', start, 'SH')` → 定时器（模拟模式不触发）；
- `passorder(opType, orderType, account, code, prType, price, qty, strategy, quickTrade, userOrderId, ContextInfo)` → 报单（`quickTrade=2` 定时器必须）。


---

## §9 修正：QMT 接口体系（依据《QMT 内置 Python 策略开发手册》2026-11-20）

> 来源：`E:\Android\refer_docs\QMT内置Python策略开发手册.md`（用户提供的权威文档）

### 9.1 ⚠️ 更正 §8.4 的错误结论
§8.4 说"要开 miniqmt 才能用 QMT API" —— **不准确**。文档 Q7 明确：
> 外部 IDE(PyCharm/VS Code) **不能**调用；外部调用依赖 xtquant 连 MiniQMT；**仅有 QMT 客户端时，所有代码必须在 QMT 内置策略编辑器中运行**。

也就是说：**只有 QMT 客户端也完全够用**，只是代码必须跑在内置策略里（`ContextInfo` 体系），不是外部 Python。
- 我实测"外部 xtquant 连不上"是对的，但推论"要开 miniqmt"错了——**正确做法是走内置策略**，这正是我们已经在做的桥接方案。
- 用户不需要去开 XtMiniQmt.exe / miniqmt 权限。

### 9.2 模拟/实盘是两层独立开关（解释了用户的疑问）
1. **底层登录通道**：模拟账号/仿真环境 vs 实盘资金账号（QMT 顶部「系统→交易环境切换」）；
2. **策略运行模式开关**：模型交易界面每条策略的"模拟/实盘"按钮——
   - 模拟模式：`passorder` **不发委托**，仅记录（这解释了为什么 17:13 测试只有 SENT 无成交？需再核对：SENT 说明发了，可能与模式判定有关）；
   - 实盘模式：真发委托；弹出"切换到实盘运行模式后会产生实盘交易，是否确认切换？"。
**两者配合**：底层模拟账号 + 策略实盘模式 = 仍不动真钱（最安全的验证组合）。

### 9.3 API 调用规范（内置策略）
- 接口是 `ContextInfo`(C) 的**成员方法**，必须写在 `init/after_init/handlebar/stop` 生命周期内，通过 C 访问；直接写 `get_full_tick(...)` 全局调用会报错。
- **`init` 里不能取实时数据**（只能读本地已下载），实时数据放 `after_init` 或 `handlebar`。
- `get_trading_dates` 也不能在 init 调。
- `stop(C)` 里交易连接已断开，不能报单/撤单。

### 9.4 实时数据三种方式（选用）
| 需求 | 接口 | 特点 |
|---|---|---|
| 快速拿最新价/盘口 | `C.get_full_tick(codes)` | 零配置、无订阅消耗、盘中约50ms更新；只能取最新值，不能回测 |
| 单票事件驱动 | `C.subscribe_quote(code, period, callback)` | 推送回调，有订阅上限且无法单独释放 |
| 全市场批量推送 | `C.subscribe_whole_quote(['SH','SZ'], callback)` | 增量推送，回调要轻量 |
| 最新一根K线 | `C.get_market_data_ex(..., subscribe=True, count=1)` | 占订阅名额 |

**关键**：handlebar 触发频率依赖**主图品种**数据流；设一只活跃股票为主图，在 handlebar 里 `get_full_tick` 取其他票快照即可。
**这正是我们快照导出的正确姿势**：主图 SH000300(指数)，handlebar 内 get_full_tick 取指数快照。

### 9.5 之前 market_snapshot 为空的根因与修复
旧策略在 `init()` 里调 `_export_market_data` —— 文档明确 init 取不到实时数据，且那次无效调用霸占 `_last_export` 时间戳导致 handlebar 60秒内跳过导出。
**已修复**：删除 init 里的调用（只由 handlebar 导出），节流 60s→10s，并加导出成功日志 `market_snapshot OK sh=xxx`（QMT 日志可直接看到）。需重新粘贴策略生效。

### 9.6 passorder 静默失败陷阱
`passorder` 在编辑器点"运行"不产生委托；必须在「模型交易」界面运行策略才真发往柜台。`RuntimeError: passorder is not available` = 代码没在正确策略上下文里跑。


---

## §10 QMT 执行器关键操作日志 + 撤单支持（2026-11-20）

### 10.1 日志（重新粘贴策略后，QMT 日志窗口可见）
策略 `WBO.py` 所有关键操作统一走 `_log(action, **kw)`：
- `INIT` 初始化 / `POLL_ORDERS` 每轮轮询读到订单数 / `SUBMIT` 报单参数 / `SUBMIT_RESULT` 报单返回 /
- `ORDER_STATUS` 委托状态回调(含 remark/order_id/status) / `DEAL` 成交回调 /
- `CANCEL_REQ` 撤单请求 / `CANCEL_RESULT` 撤单返回 / `market_snapshot OK` 实时数据导出。

### 10.2 撤单机制
- PC：`smalltools/_qmt_inner_config.write_cancels(remarks)` 写 `data/qmt_bridge/cancel_orders.json`；
- QMT：`process_cancels(ContextInfo)` 在每轮 `resonance_poll` 开头读它，按 remark 查 `ORDER_ID_MAP`(由委托回调填充)调 `cancel(order_id, ACCOUNT_ID, ContextInfo)`，结果写 fills(status=CANCELLED)；已处理的标 consumed 避免重复撤。
- 注意：`passorder` 不返回 order_id，必须靠 `order_callback` 的 `m_strRemark/m_strOrderSysID` 捕获映射；盘后或无委托回调时撤单会用 remark 直接尝试（可能失败，记 CANCEL_FAILED）。

### 10.3 完整链路演示
`python -u smalltools/qmt/_qmt_demo_flow.py --wait 2`：选股(生产 `_resonance_executor`)→开 QMT_SIM_BRIDGE 闸(不碰 TRADE_LIVE)→挂单→撤单→自动清理。
2026-11-20 19:55 PC 侧全流程验证通过（QMT 策略当时已停，fills 为空；需策略运行才看到 SENT/CANCELLED）。

### 10.4 重要概念澄清
`WBO.py` **不是选股策略**，是 QMT 内的**下单执行器**：只读 orders.json 报单。
选股在 PC 侧完成（共振 `_resonance_executor` 或四周期 `_quad_refresh`），选好后写 orders.json。
"用四周期选股"= PC 跑 `_quad_refresh` 产出候选 → 写 orders.json → QMT 执行器报单，执行器本身不改。


---

## §11 2026-11-20 全流程代码审查：发现并修复的 10 个问题

用独立 code review 审查今日全部改动，按严重度修复：
**P0（已修）**：
1. `sim_mode.flag` 无条件写 `sim=True` → 真单也被标模拟、且永不置False。改为 `{"sim": bool(sim_mode)}`，真单写False。
2. `CrashCircuit.kt` `val recover = ... > ma5; hasSignal` 分号使 hasSignal 失效 → 改 `; `。
3. APK `crashState(hasSignal=false)` 恒false + prevHalted持久化 → 熔断永久停买。改 `crashState(hasSignal)` 由 autoBuyNew 传 `cands.isNotEmpty()`。

**P1（已修）**：
4. `CrashCircuit.kt` 数据不足判 `; `（应为 `; `）+ 空ks时 `ks.last()` 崩溃 → 重建文件用 `; ` + 提前返回。
5. `_abc_wave.signal()` 恒看 `ws[-1]`（永远C浪）→ A/B浪CLEAR死代码。改基于最后摆动点判下跌通道优先CLEAR；新鲜度3日；A/B/CLEAR在crash_circuit里改"提示不硬拦"避免永久无法恢复。
6. `CRASH_AUTO_EXIT` 只能设环境变量、无处可开 → 接入 `_live_trade_switch` 统一开关体系（set_flags 可设），`enabled()` 改用 `_LTS._on()`。
7. QMT撤单：demo remark `BS|<code>|demo` 与订单 `user_order_id=BS|DEMO` 不匹配 → 统一为 `BS|DEMO`；`cancel()` 返回码不校验直接写CANCELLED → 改 ret!=0 标失败可重试。
8. `qmt/_qmt_fills_apply.py` 方向解析对 `BS|/SS|` 盲区 → 加 `_parse_side()` 兼容四种前缀。

**P2（已修/说明）**：
9. `weight=0.5` 未被消费 → 日志显示weight；实际仓位由全局预算池控制，不在熔断层重复缩放。
10. 模拟桥仍用真账号 passorder（靠QMT模拟模式隔离）→ 文档已强化警告；QMT内置策略的模拟模式是唯一安全边界。

**另修复**：今天 21 个文件被 here-string 写入时 CRLF→LF 转换导致整文件 diff（如 usecase_pipeline.py 10575行全变），已全部转回 CRLF，diff 从 38197/42592 降到 12326/16721。
**遗留限制（诚实标注）**：PC 熔断自动清仓只写 `_holdings.json` 账本、不下真卖单（APK 会真卖）；跨轮次 prev_halted PC 侧未持久化（无状态设计，每轮独立判当日指数）。


---

## §12 QMT 通信机制澄清 + 股池导出改造（2026-11-21）

### 12.1 通信机制（用户问：是不是注册QMT对象到策略？）
**不是。** 我们和 QMT 是**纯文件桥接**，没有任何对象注入/API直连：
```
PC smalltools → data/qmt_bridge/{orders,live_heartbeat,pool_export}.json → QMT内置策略(轮询读)
PC ← fills.json ← QMT策略(passorder结果/成交回调)
```
- 点「交易」按钮 = PC 写 orders.json + 心跳 + 验签 token；**不注册任何对象**。
- QMT 策略里的 `ContextInfo`/`passorder`/`get_full_tick` 是 **QMT 客户端在策略运行时自动注入**的，与我们桥接无关。
- 好处：解耦、跨进程、fail-closed；代价：10秒轮询非推送。

### 12.2 股池导出改造（硬编码10只 → 我们的备选池）
- PC：`smalltools/qmt/_qmt_pool_export.py` 把 `candidate_universe.json` 的 watch(备选7) + leaders(龙头20组) + holdings + `_watchlist.json` 导出到 `data/qmt_bridge/pool_export.json`（QMT格式 600000.SH）。实测 **66只**。
- 已挂进 `_publish_candidates._do_round()` 每轮导出（调 `export()` 无 argparse 副作用），保证 QMT 读到最新备选池。
- QMT 策略：`_export_market_data` 改为读 `pool_export.json`，**分批遍历**（每轮8只，`_kline_cursor` 轮询覆盖全池，避免66只×120根卡住QMT），结果**累积合并**到 `kline_export.json`（不再每轮覆盖只留一批）。日志打 `KLINE_EXPORT batch=N total=M cursor=K`。
- smalltools 读端 `qmt/_qmt_data_source.py` 不变（优先 QMT 新鲜K线，回退 kline_store）。
- **需重新粘贴策略**到 QMT 才生效；粘贴后看日志 `KLINE_EXPORT batch=8 total=8/16/...` 逐步增长。
- 要包含805只中盘股：`python smalltools/qmt/_qmt_pool_export.py --include-midcap`（但 QMT 全量拉取会慢，默认不含）。

---

## §13 QMT API 全景盘点（2026-12-06 实查 D:\QMT）

口径：直接读本机 QMT 安装目录的真实 SDK 源码，不是凭记忆列 API。
- `D:\QMT\bin.x64\Lib\site-packages\xtquant\xtdata.py` → 对外行情 API
- `D:\QMT\python\_PyContextInfo.py` → 内置策略 `ContextInfo` API
- `D:\QMT\bin.x64\Lib\site-packages\xtquant\xttrader.py` → 外部交易 API
- `core/qmt/WBO.py` → 本项目实际调到的 QMT 全局函数（`passorder` / `cancel` / `get_trade_detail_data` / `deal_callback` / `order_callback`）

### 13.1 全景计数

| 面 | 总接口 | 本仓引用 | 未用 |
|---|---|---|---|
| `xtdata`（外部行情，需 miniqmt） | 122 | 18 | 104 |
| `ContextInfo`（内置策略） | 117 | **44** | **73** |
| `xttrader`（外部交易，需 miniqmt） | 114 | 13 | 101 |
| `WBO.py` 实际调用 | — | 12 类 | — |

> 2026-12-06 §13.5：按用户「96 个没引用，看看哪些需要加」的要求，又接入 **23 个**
> `ContextInfo` 接口（21 → 44，未用 96 → 73）。全部集中在
> `core/qmt/WBO.py::_export_contract_meta()`，10 分钟节流 + fail-soft；
> 需重编译 WBO（banner `v20261207a`）后由 `qmt_contract_meta.py --check` 看哪些真的可用。
>
> 2026-12-06 §13.6：另有 **111 条高价值 API 探测**放在独立数据策略 `WBO_Meta.py`
> （`ContextInfo` 46 / `xtdata` 52 / `xttrader` 8 / QMT 全局 4，实调 108 条）。这是
> **探测覆盖**，不是「接口已可用」；上表「本仓引用」仍按生产/包装代码的引用口径统计，
> 实际可用性以 `meta_full_export.json` 的 `api_ok` 为准。

**`xtdata` 已用 18**：`connect/disconnect/get_client/hello/run/subscribe_quote`、
`get_market_data_ex/get_local_data/get_financial_data/get_full_tick/get_instrument_detail`、
`get_l2_order/get_l2_transaction`、`download_history_data`、
`get_sector_list/get_sector_info/add_sector/remove_sector/get_trading_dates`。
**`ContextInfo` 已用 21**（含属性字段）：`get_market_data2`（实际主力，走 `ContextInfo.context`）、
`get_full_tick`、`run_time`、`set_account`、`get_financial_data`、`get_sector_list`、
`set_slippage/set_commission`、`is_stock/is_fund`、`get_trading_dates` 等。
**`xttrader` 已用 13**（都集中在 `core/broker_api/xtquant_full.py` 包装层）：
`connect/subscribe/start/stop`、`order_stock/cancel_order_stock`、
`query_stock_asset/query_stock_orders/query_stock_trades/query_stock_positions`。
⚠ 这 13 个只是**写了包装代码**，因极简版没开 miniqmt 服务，运行时全部 `NotReadyError`，
生产链路完全走 §2 的文件桥接（`WBO.py` → `data/qmt_bridge/*.json`）。

### 13.2 可以引用（按价值排序，标注本轮是否落地）

| 场景 | 可用 API | 能补什么 | 状态 |
|---|---|---|---|
| **9:25 集合竞价找龙头** | 内置 `ContextInfo.get_full_tick(codes)`（L1 真值 + 五档，零订阅）；外部 `get_full_kline`、`get_market_data_ex(period='1m')` 取 9:25 首根 | 撮合价=当日 open、竞价涨幅 gap、累计量额、五档未匹配量 → 板块内横截面龙头 | ✅ 本轮落地：`WBO._export_auction()` → `auction_snapshot.json` → `core/auction_feed.QmtBridgeAuctionSource(qmt_l1)` → `screen/auction_leader.py` |
| 竞价 L2 微观量 | `xtdata.get_l2_order / get_l2_transaction / get_l2_quote / get_fullspeed_orderbook / get_transactioncount` | 09:20 前撤单率、竞价大单净额、09:24→25 价格跃迁 | ⬜ `core/broker_api/l2.py::QmtL2` 已写好字段映射，需券商 L2 权限 + miniqmt；别把 L1 快照冒充 L2 |
| 交易时段判定 | `xtdata.get_trading_period / get_kline_trading_period / get_all_trading_periods` | `status=2 盘前竞价 / 3 连续 / 8 尾盘竞价`、`type='auction'` 的 begin/end 时刻，替代硬编码 09:15~09:25 | ⬜ 需 miniqmt；当前用本地时钟 |
| 板块与成分 | `get_sector_list / get_stock_list_in_sector / get_index_weight / download_sector_data` | 板块联动、板块内 gap 排名、指数权重（比东财行业映射更权威） | ⬜ 已用 `get_sector_list`，成分/权重未用 |
| 合约基础信息 | `get_instrument_detail / get_instrument_detail_list / get_his_st_data / get_stock_type / get_instrument_type` | 涨跌停价、ST 名单、上市天数、板块归属 → 竞价一键排除 ST/次新/超涨跌停 | ⬜ `get_instrument_detail` 已用，ST/涨跌停未用 |
| 交易日历 | `get_trading_calendar / get_holidays / get_market_last_trade_date / compute_coming_trading_calendar` | 交易日/节假日精确判定，替代 `tm_wday>=5` 粗判 | ⬜ `get_trading_dates` 已用 |
| 财务与因子 | `get_financial_data_ori / download_financial_data2 / get_divid_factors / get_tabular_data / get_factor_data / gen_factor_index` | 真实财报/除权因子，修「加法复权导致 2016 前负收盘」 | ⬜ 财务导出已用，除权因子未用 |
| 账户/委托/成交 | `xttrader.query_account_infos / query_account_status / query_stock_order / cancel_order_stock_sysid / sync_transaction_from_external` | 不靠轮询文件也能查真实委托/成交/资产 | ⬜ 需 miniqmt；当前靠 `positions_export.json` + `fills.json` |
| 连接健康 | `get_quote_server_status / show_quote_server_status / watch_xtquant_status / get_current_connect_sub_info / get_all_sub_info` | 行情服务器/订阅数上限 500 的自查，避免 `subscribe=True` 占满名额 | ⬜ 订阅名额问题见 skill §3.1 |
| 自定义数据/公式 | `push_custom_data / subscribe_formula / call_formula / get_formula_result / get_tabular_formula` | 把 PC 打分直接推到 QMT 界面、复用 QMT 内置指标 | ⬜ 与本项目 XML DAG 口径重复，优先级低 |
| 新股/ETF/可转债 | `get_ipo_info / get_etf_info / download_etf_info / get_cb_info / download_cb_data / bnd_get_*` | 次新/ETF 申赎/转债溢价 | ⬜ 仅 ETF 持仓页用免费源 |

**不建议引用**：`get_market_data_ex`（策略内该 QMT build 的 `field_list=` 有 bug，见 skill §1）、
`get_market_data_ori/get_market_data_ex_ori`（旧版兼容层）、
`read_feather/write_feather/generate_index_data/import_formula`（与本项目数据层重复）、
期权/期货/港股/两融/算法单系列（当前账户与业务范围不覆盖）。

### 13.3 本轮落地的引用与「强制选择」

- 竞价源 `qmt_l1` 已排进 `core/auction_feed.DEFAULT_CHAIN` 首位，`screen/auction_leader.py` 的 CLI 不再硬编码旧链。
- `smalltools/qmt/qmt_force_select.py`：`--source AUTO|QMT|OFFLINE` 落盘档位（三处消费点同读）、
  `--leaders` 下发 500 只竞价请求 + 龙头榜、`--push` 绕开「非交易时段 / push 非当日」两闸写模拟单、
  `--clear` 清残留单；`live+token+30s心跳+HMAC+主板+单笔3万` 六道安全闸不绕。
- exe 运维页新增「QMT 强制选择」子页；`python smalltools/tools/gui_tab_smoke.py` 实测 77 页 / 失败 0。
- 修 12-04 目录改名遗留：QMT 旧策略仍写 `data/_qmt_bridge` 导致导出全失败 →
  `core/qmt/WBO.py::_bridge_dir()` 新目录优先 + banner `v20261206a`，并建 `data/_qmt_bridge` 目录联接兜底。

### 13.4 心跳续期与端到端实测（2026-12-06）

- **根因**：`WBO.resonance_poll` 每轮要导出全历史 K 线 / 分钟线 / 竞价全推，实测 **70~140s 一轮**；
  而 `live_heartbeat.json` 与 token 的 TTL 都是 **30s**，且 WBO 在 `resonance_poll` 里先判心跳
  （`>30s` 直接 `_block_alert` 返回），连 token 都不验。一次性 `write_orders()` 签发的 token
  必然在 QMT 下一轮读到之前过期 → 每轮写 `BLOCKED(>30s)`、`POLL_ORDERS/SUBMIT/PASSORDER` 全 0。
- **修法（PC 侧，WBO.py 无需重编译）**：`qmt_inner_config.refresh_orders_meta()` 只重签
  `orders.json.meta.token` + 刷新心跳，**二次读取 orders 保留 QMT 刚写的 `consumed=True`**；
  `qmt_force_select.py` 的 `--push/--all` 后自动跑 `keep_orders_alive()`（每 8s 一次、最长 300s，
  订单被消费即提前结束），`--keepalive 300` 可只对已有单续期，`--no-keepalive` 关闭。
  三道安全闸（总闸/子闸/账号、HMAC 验签、30s fail-closed）一个都没放宽。
- **实测**：`--clear` → `--push --keepalive 300`，8s 内 QMT 消费完 5 笔：
  `fills.json` 新增 5 条 `SENT`、QMT 日志 `PASSORDER 5 / SUBMIT 5`、未消费订单 0、
  无新增 `BLOCKED`；`qmt_sim_audit.py` 显示 5 笔「已报未成交」，
  `sim_positions.json` 仍空是因为 **2026-12-06 是周日**，模拟单只报出、要等下一交易日撮合。
- **竞价龙头**：499 只 `qmt_l1` 快照重算后 `auction_leaders.json` 的 `source=qmt_l1`（此前是 offline 回放）；
  非交易日的 FORCED 快照是上一交易日盘口的回放，不能当真实 09:25 竞价用。
- **运维提醒**：`status()` 里 `passorder` 计数读的是 `XtClient_FormulaOutput_*.log`，
  而真实 `PYTHON PASSORDER` 在 `XtClient_Formula_*.log`；判断有没有报单以
  `qmt_sim_audit.py` 或 `fills.json` 的 `SENT` 为准。日志里 14 次 `KLINE_EXPORT_OUTER_FAIL`
  是重编译前的历史记录，不是当前故障。

### 13.5 从 96 个未用 `ContextInfo` 接口里补的 23 个（2026-12-06）

用户口径：「还有 96 个 API 没有引用，看看哪些需要添加的请加上」。筛选原则：
① 能直接补现有数据缺口（ST/停牌/涨跌停/次新/除权因子/市值）；② 内置策略 `ContextInfo`
可直接调、不需要 miniqmt；③ 读多写少、可批量；④ **全 fail-soft**，失败不影响心跳/下单。

| 类别 | 新增 API | 用途 |
|---|---|---|
| 竞价排除 | `get_instrument_detail` / `get_his_st_data` / `is_suspended_stock` / `get_open_date` / `get_stock_type` / `get_stock_name` | 涨跌停价与合约详情、ST 历史、停牌、上市天数（次新）、证券类型、名称校验 |
| 市值/量能 | `get_float_caps` / `get_total_share` / `get_turnover_rate` / `get_last_close` / `get_last_volume` | 缩量低市值链改用 QMT 权威市值/换手，实时快照校验 |
| 复权/财务 | `get_divid_factors` / `get_finance` | 除权因子修 `kline_store` 加法复权导致的 2016 前负收盘 |
| 机构/情绪 | `get_holder_num` / `get_top10_share_holder` / `get_longhubang` / `get_north_finance_change` | 机构保送、股东户数、龙虎榜、北向 |
| 板块/指数 | `get_sector` / `get_industry` / `get_stock_list_in_sector` / `get_weight_in_index` / `get_his_index_data` | 板块联动、指数权重（比东财行业映射更权威） |
| 连接健康 | `get_all_subscription` | 订阅数自查（上限 500） |

落地：
- `core/qmt/WBO.py::_export_contract_meta()` 每 600s 导出 `data/qmt_bridge/contract_meta.json`
  （QMT 独占写），票池默认取 `pool_export.json` 前 40 只；PC 可写
  `meta_request.json = {"codes":[...], "limit":N}` 精确指定。挂在 `resonance_poll` 的
  `_export_extended` 之后，banner 升 `v20261206b`。
- 每次调用的可用/失败状态落在 `api_ok` / `api_fail`：极简版不同 build 未必实现全部接口，
  **不是「写了就算接上」，以 `qmt_contract_meta.py --check` 的实测为准**。
- PC 消费端 `smalltools/qmt/qmt_contract_meta.py`：`--check` / `--json` /
  `--request-codes ... --limit N` / `--clear-request`；`qmt_status.py` 关键字表加入 `META_EXPORT`。
- ⚠ 必须在 QMT 模型编辑器 Ctrl+A 粘贴新版 WBO 重新运行；只改 PC 源码不会生效。
- ⚠ `is_suspended_stock` 在**非交易日**常把全部票判为 `True`（实测 2026-12-06 周日
  40 只里 18 只被标停牌，含平安银行/万科 A）。`qmt_contract_meta.py::non_trading_asof()`
  会在周末把停牌标记从风险清单里剔除并打印提示，交易日复跑才可信。
- 计数更新：§13.1 的 `ContextInfo` 由 21/96 改为 **44 / 73**（21 + 23）。

**未接入且不建议接**：`get_market_data_ex`（`field_list=` bug）、`get_market_data_ori` 系列、
`barpos / paint / draw_*`（回测绘图）、`do_back_test / get_back_test_index`（回测）、
`bsm_iv / get_option_*`（期权）、`get_hkt_*`（港股）、`smt_*`（两融，属 xttrader 面）、
`set_universe / schedule_run`（与 `run_time` 心跳职责重复）。

### 13.6 全量高价值 API / 可转债 T+0 / 独立数据策略 `WBO_Meta.py`（2026-12-06）

用户口径：「未用的高价值 API 请全部用上，尤其是可转债（T+0）」＋「WBO 膨胀性增长，
是不是可以新增一个策略文件」。答案是**新增一个策略文件**，但不塞进下单策略。

**为什么必须拆**：`WBO.py` 一轮 `resonance_poll` 要跑全历史 K 线 / 分钟线 / 竞价全推 /
orders / HMAC / passorder，实测 70~140s，而心跳 + token TTL 只有 30s（§13.4 的
`BLOCKED(>30s)` 根因）。再挂几十个 API 会直接把下单链拖死。

| 文件 | 角色 | 周期 | 写的文件 |
|---|---|---|---|
| `core/qmt/WBO.py` | **唯一下单实例** + 核心导出 | `CHECK_INTERVAL_SEC` | `orders/fills/heartbeat/kline/minute/auction/extended/contract_meta` |
| `core/qmt/WBO_Meta.py` | 可选**纯数据实例**，不下单 | 600s | `meta_full_export.json` / `cb_export.json` |

`WBO_Meta.py` 明确不读写 `orders.json / fills.json / live_heartbeat.json /
sim_mode.flag / qmt_hmac.key`，不调 `passorder / cancel`，不注册订单回调，
`handlebar` 直接 return；两个策略各写各的文件，互不冲突。

**全部 API：111 条探测 / 108 条实调**。`API_PROBES` 逐项调用 §13.2 的 12 类接口
（名字已与三份 SDK 源码一一核对，无虚构符号）：`ContextInfo` 46、`xtdata` 52、
`xttrader` 8、QMT 全局 4。其中 3 条有写副作用（`download_index_weight` /
`download_cb_data` / `reset_market_trading_day_list`）只登记不调用。结果分四类落
`data/qmt_bridge/meta_full_export.json`：

- `api_ok`：真返回了值（按类别放 `groups`）；
- `api_fail`：`missing`（该 build 没实现）/ `err:...`（缺权限、缺 miniqmt、参数不匹配）/ `empty`；
- `api_stub`：`xttrader` 8 个是 `XtQuantTrader` **实例方法**，只确认模块里有符号，
  不实例化、不连账户、不算调用成功；
- `skipped_write` / `skipped_invoked`：下载、订阅、公式写入、重置日历等写副作用接口。

⚠ **「探测覆盖」≠「接口可用」**。当前极简版只跑 `XtItClient.exe`、没开 miniqmt，
`xtdata` / `xttrader` 系列大概率 `missing` 或 `err:无法连接xtquant服务`；
以 `python smalltools/qmt/qmt_contract_meta.py --full` 的实测为准，不要按名单假装已接上。

**可转债（T+0）只导数据，不下单**。`cb_export.json` = 可转债票池
（`cb_request.json` 指定 > 板块成分 > 空）逐只取 `get_cb_info` /
`bnd_get_conversion_price` / `bnd_get_call_info` / `bnd_get_put_info` /
`bnd_get_amount_change` + `get_full_tick` 盘口，并附 `t0_rule`。
`get_cb_info / bnd_*` 全属 `xtdata`（需 miniqmt），极简版上会进 `api_fail`；
因此另用内置 `ContextInfo.get_instrument_detail / get_last_close / get_last_volume`
兜底，让 `cb_export.json` 在没有 miniqmt 时仍有合约与量价真值。

沪深可转债确实实行 **T+0 回转交易**（当日买入可当日卖出），无涨跌幅限制，
但有 20% / 30% 临时停牌；申报单位=张（10 张起）、最小价格变动 0.001 元。
**当前 `trade_gate.enabled=False`**，六条硬约束见 `WBO_Meta.py::TRADE_BLOCKERS`：
主板代码闸只认 A 股代码、`passorder(23/24,1101,prType=11)` 参数不适配、
模拟账号 `910900002205` 可转债权限未确认、`sim_positions.json` 的 `available` 按 T+1、
六道安全闸没有临停/强赎/转股溢价风控、XML DAG 与 APK 选股链没有可转债候选与打分。
要开 T+0 必须先单独立账号 + 风控 + 双端口径并做 A/B，不能悄悄塞进现有模拟盘。

**部署与消费**：

1. exe 运维页「QMT 强制选择」→「📄 复制WBO_Meta源码」；QMT 里**新建第二个 Python 模型**
   （不是覆盖 WBO），Ctrl+A / Ctrl+V 保存为 `WBO_Meta.py`，点运行。
2. `XtClient_FormulaOutput_*.log` 出现 `WBO_META_BUILD v20261207a`、
   `META_FULL_EXPORT`、`CB_EXPORT` 即生效；主 WBO 仍须单独在「模型交易」界面运行。
   ⚠ 若只看到 `WBO_META_BUILD` 却没有 `META_FULL_EXPORT`，说明 QMT 里跑的还是
   `v20261206a`（`run_time` 在模拟模式不触发 + `handlebar` 直接 return），见 §13.8。
3. PC 消费：

```bash
python smalltools/qmt/qmt_contract_meta.py --full
python smalltools/qmt/qmt_contract_meta.py --cb
python smalltools/qmt/qmt_contract_meta.py --cb-codes 113050.SH 123138.SZ
```

`qmt_status.py` 关键字表已加 `META_FULL_EXPORT / CB_EXPORT / WBO_META_BUILD`；
`qmt_force_select.py` 无参数状态也会显示这三类日志计数。

### 13.7 「运行策略没有 log」的正确查法（2026-12-06）

现象：`[2026-12-06 14:12:15][WBO][SH000300][1分钟] 0D:\QMT\python\WBO.py_00030033: 策略停止`。
实测主日志 `D:\QMT\userdata\log\XtClient_20261206.log`：

- `14:11:55` `user click table btn start run` → reqid `_00030030`；
- `14:12:06` `user click btn stop` → `_00030030` stop success；
- `14:12:07` 再启动 `_00030033`；`14:12:15` 又 `user click btn stop`（只跑 8 秒）；
- `14:12:16` 启动 `_00030036`；当前在跑的是 `_00030046`，
  `XtClient_FormulaOutput_20261206.log` 里每轮都有 `KLINE_EXPORT / AUCTION_EXPORT / META_EXPORT`。

**结论**：不是崩溃、不是代码没生效，而是 ①**看错日志文件**：QMT 的 `print()` 全部写到
`XtClient_FormulaOutput_YYYYMMDD.log`，`XtClient_Formula_*.log` 只有订阅/调度；
②在 `init()` 之后、首个 70s 定时任务触发之前就点了停止，日志窗口自然空；
③编辑器实例与模型交易实例曾并存（`_SH00030019` 有 `KeyboardInterrupt:策略被手动停止`），
两个实例会抢 `orders.json`，**下单只在「模型交易」实例生效**。

自检：`python smalltools/qmt/qmt_force_select.py` 无参数状态现在会打印「策略 print 日志
绝对路径 / 当前活跃 reqid（按 doRun-doStop 配对）/ 最近 print 的 reqid / 最近启动与
手动停止时间」并给出单实例提示；`python smalltools/qmt/qmt_status.py --json` 看关键字计数。

### 13.8 僵死实例清理、模型周期设置与 WBO_Meta 驱动修复（2026-12-06）

#### 13.8.1 为什么 UI 点「停止」清不掉，运维命令为什么只能是「重启客户端」

`XtClient_Formula_20261206.log` 里反复出现
`subscribeQuote, formula instance not found, 0D:\QMT\python\WBO.py_SH00030050/51/54/55`
（4 个 reqid，27 次）。这些是反复启停后残留的僵尸订阅：策略对象已析构，
QMT 的公式调度器仍持有 reqid，UI 的「停止」对它们无效（日志里还有
`doStop ... stop error, m_qsRequestID:`）。

逐条排除后的结论：

- `xtquant` SDK 里没有 `stop/quit/terminate` 运行中策略的接口；
  `WBO_Meta.py` 的 111 条 `ContextInfo`/`xtdata`/`xttrader` API 探测同样没有；
- `D:\QMT\python\*.py` 是客户端**加密公式**（不是可直接改写的文本），PC 侧改它没用；
- 因此 **唯一不依赖 QMT UI 的清理方式 = 结束并重启 `XtItClient.exe`**。
  `D:\QMT\config\indexUserConfig.xml` 里 WBO / WBO_Meta 都是 `startupAutorun="1"`，
  重启后会自动各起一个干净实例。

```bash
# 只读盘点（进程 / 活跃 reqid / 僵死 reqid / 自启 / 周期 / 心跳）
python smalltools/qmt/qmt_instance_ctl.py --status
python smalltools/qmt/qmt_instance_ctl.py --status --json
# dry-run：只打印计划
python smalltools/qmt/qmt_instance_ctl.py --restart
python smalltools/qmt/qmt_instance_ctl.py --stop-only
# 真正执行（必须在系统终端；会断开交易连接并需重登）
python smalltools/qmt/qmt_instance_ctl.py --restart --apply --wait 90
```

⚠ IDE 沙箱会拦进程控制（子进程 `exit=5`），`--apply` 请在系统终端跑；
exe「QMT 强制选择 → ⑦ 实例运维与周期」里的执行项**只复制到剪贴板**。
交易日 09:15~15:05 拒绝执行，确认要动须加 `--force`。
执行前脚本会打印未消费订单数与心跳 age，避免盲重启。

`qmt_force_select.py` 已把 WBO / WBO_Meta 分开计数：模型交易里
**WBO 1 + WBO_Meta 1 是按设计各一个**，不是多实例冲突；只有 `WBO > 1` 才告警
（会重复消费 `orders.json`）。

#### 13.8.2 周期怎么设置比较科学（回答「目前都设为最小周期 1 分钟」）

配置位置：`D:\QMT\config\indexUserConfig.xml` → `<strategyTrade><item ... peroid="60" .../>`，
单位是**秒**：实测 `peroid="60"` 对应 `doRun m_period=60000`（ms）。
两个模型当前都是 60s，历史起始都是 `m_startTime=1104768000000` = **2005-01-04**，
主图 `SH000300`，启动时装载 34945 根 1m K（`XtClient_Formula` 日志实测），
`WBO_Meta` 的 `PythonFormula construct → init` 因此延迟约 3 分钟。

| 模型 | 职责 | 驱动 | 建议周期 | 理由 |
|---|---|---|---|---|
| `WBO.py` | **唯一下单实例** + 核心导出 | `handlebar → resonance_poll`（10s） | **保持 1 分钟** | 要读 `orders.json`、验 30s 心跳 TTL、报单；日线盘中不持续轮询，会整批 `BLOCKED`。§7.1/§7.5 已说明日线风险。 |
| `WBO_Meta.py` | 纯数据探测 / 可转债导出 | `handlebar → meta_poll`（600s 节流） | **改日线 86400s** | 不下单、不依赖逐笔；元数据/可转债本就 10 分钟级更新；启动装载从 34945 根 1m 降到约 5300 根日 K，省内存与启动时间。 |

不要两个都设成最小周期，也不要把下单模型改成日线。
**「日线」与「缩短历史起始时间」二选一即可**：改周期已能解决启动装载慢；
`m_startTime` 属 QMT 运行态配置（不在 `indexUserConfig.xml`，运行时文件被客户端独占锁），
要缩短请在「模型交易 → 模型设置 → 起始时间」改，例如改到 `2026-01-01`。

```bash
python smalltools/qmt/qmt_instance_ctl.py --show-period
python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1d          # 只预览
# 系统终端执行：清僵死实例 + 改日线 一次重启做完
python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1d --apply --wait 90
# 回滚
python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1m --apply --wait 90
```

`--set-period` 的 `--apply` 固定走「停 → 等进程退出（否则 QMT 退出会覆写配置）
→ 备份到 `D:\QMT\config\Temp\indexUserConfig.xml_before_period_*`
→ 只替换目标 `<item>` 的 `peroid`（保留原换行/编码，已验证字节级只动这一处）
→ 启 → 等 `WBO_BUILD` / `WBO_META_BUILD` banner → 核对 `doRun m_period`」。
周期档位：`1m=60 / 5m=300 / 15m=900 / 30m=1800 / 60m=3600 / 1d=86400 / 1w=604800` 或秒数。
⚠ `60→60000ms` 是实测；日/周档按同一「秒 ×1000」量纲**推算**（QMT 的文本配置里没有
日线样例），所以脚本执行后专门核对 `doRun m_period`：若不是 `86400000`，说明该 build
不认这个值，按打印出的备份路径还原，再在 QMT 模型交易界面手动选「日线」。

#### 13.8.3 真 bug：WBO_Meta 注册了定时器却一次都不跑

`XtClient_Formula_20261206.log` 里
`PyTimer init, reqId = ...WBO_META.py_00030065, Func = meta_poll,
execTime=2020-01-01 00:00:00, nextTime=1796550930782`（= 17:55:30，立刻启动）正常，
但到 18:49 都没有 `META_FULL_EXPORT` / `CB_EXPORT`，
`data/qmt_bridge/meta_full_export.json`、`cb_export.json` 也不存在。

**根因**：§8.6 已记「`run_time` 定时器在模拟模式不触发」。主 `WBO.py` 之所以正常，
是 `handlebar` 每根 K 都调 `resonance_poll`（内部节流），并不依赖定时器；
而 `WBO_Meta.handlebar` 旧版直接 `return`，于是只靠 600nSecond 定时器 = 零执行。

**二次实测（2026-12-06 21:02~22:02）**：`v20261206c` 重粘贴后已打印
`WBO_META_BUILD v20261206c` + `INIT`，但此后 1 小时 `meta_full_export.json` / `cb_export.json`
仍不存在、`META_FULL_EXPORT=0`；同期主 WBO 每 ~76s 有输出。结论：**本机 QMT 的第二个
独立模型既不触发 `run_time`，也不触发 `handlebar`**，只把导出挂在这两处永远不会执行。

**修复**（`core/qmt/WBO_Meta.py` → banner `v20261206d`）：
`init()` 末尾**直接同步调用一次 `meta_poll()`** → 只要 banner 出现，首轮
`meta_full_export.json` + `cb_export.json` 立即写盘，不再依赖任何定时器；
`handlebar` 保留 600s 节流续跑并新增 `[WBO_META][HANDLEBAR]` 心跳（便于判断是否被调用），
`run_time` 降 60s 只作实盘补充；全量探测包 fail-soft 并打 `META_POLL_FAIL` /
`META_INIT_FAIL`。这样即使周期切「日线」也能出数。
⚠ QMT 里的策略必须**重新粘贴并重新运行**才生效（exe「QMT 强制选择 → ⑥ 部署与源码」）。

#### 13.8.4 同批复核出的其它漏项

| 项 | 现状 | 处理 |
|---|---|---|
| `META_FULL_EXPORT / CB_EXPORT` | 0 / 0 | 上节修复 + 重粘贴；`qmt_force_select.py` 已有根因提示 |
| `QMT_HIST` | `running 810/830`，每轮 `got=0` | 剩余 20 只本地无数据；按 §4 用 `qmt_dat_import.py --all --apply` 从 DAT 补，补不到须在 QMT「数据管理」手动下载；不要直接 `--promote` |
| 心跳 | `age≈22000s`（周日休市） | 非交易日正常；开盘要推单需 `--push --keepalive 300` 续期，30s TTL 内才不 BLOCKED |
| `sim_positions.json` | `2026-12-04 01:00` 陈旧 | `qmt_sim_positions.py --rebuild` 从 fills 重建 |
| 僵死 reqid ×4 | UI 停不掉 | 13.8.1 的重启命令；属日志噪声，不影响当前两个活跃实例 |
| `parse error` | WBO 5 / WBO_Meta 4 等 | QMT 启动 / 保存设置常态噪声，两个模型都正常 init，不是故障 |
| 编辑器实例 + 模型交易实例 | 曾并存 | 只在「模型交易」保留唯一一个 WBO，编辑器点运行不产生委托 |
| `m_startTime` 缩短 | 2005-01-04，运行态配置被 QMT 独占锁 | `config/user/root/configFormula` 是 `XTF1` 二进制且运行时锁定，不做盲改；在「模型交易 → 模型设置 → 起始时间」改，或直接用日线周期达到同样减负效果 |
| 脚本台账漏登 | `smalltools/qmt/README.md` 少 `qmt_minute_history.py`，上级索引写 20 | 已补登记并校正为 24 个脚本（含新增 `qmt_instance_ctl.py`） |

## §13.9 中文日志（2026-12-07，banner v20261207a）

两个策略的日志统一为 `[StockAnalysis][英文TAG] [中文说明] ...`：TAG 保留给
`qmt_status.py` 计数，中文说明解释当前动作（如 `[INIT 初始化策略]`、
`[KLINE_EXPORT 导出当日K线]`、`[META_FULL_EXPORT 全量API探测导出完成]`）。
`WBO.py` 的 init 行此前因编码问题只剩 `WBO,WBO!WBOQMTWBO[WBO]WBO`，已重写为
「初始化完成 桥接目录/账号/周期 + 必须在模型交易界面运行」的中文提示。
改源码后必须在 QMT 编辑器 Ctrl+A 重新粘贴、重编译、重新运行，否则日志仍是旧版。

## §13.10 元数据续导出方案与 60 分钟新鲜度闸（2026-12-07）

**事实口径**（`qmt_status.py` 12-07 01:06 实测）：主 WBO 日志 0.5 分钟前仍在写
（`KLINE_EXPORT=806`、`POSITIONS_EXPORT=424`），但 `META_FULL_EXPORT` 只有 1 次、
`WBO_META_BUILD=4` 全是旧版；`meta_full_export.json` asof `2026-12-06 22:59:24`
已陈旧 127.6 分钟。即**第二个独立模型的 `handlebar` 在本机不触发**，`run_time`
在模拟模式也不触发（§8.6），只有 `init()` 首导出是可靠来源。

三层方案，按优先级执行：

1. **主链（唯一能刷新真实数据）**：QMT 编辑器分别 Ctrl+A 粘贴
   `core/qmt/WBO.py` 与 `core/qmt/WBO_Meta.py` 的 `v20261207a` → 重编译 →
   「模型交易」里只保留一个实例并运行。`init()` 会立即做一次全量 API 探测 +
   可转债导出；日志出现
   `[StockAnalysis][WBO_META_BUILD] v20261207a`、
   `[StockAnalysis][WBO_META][META_FULL_EXPORT] [全量API探测导出完成]`、
   `[CB_EXPORT] [可转债数据导出完成]` 即生效。实盘模式另有 60s `run_time`
   与 600s 节流 `handlebar` 续跑。
2. **PC 侧逻辑自检（不刷新真实桥接）**：
   `python smalltools/qmt/qmt_meta_sim.py --runs 2 --cb-codes 113050.SH 123138.SZ`。
   用 mock `ContextInfo` 强制驱动 init/handlebar，导出固定写
   `output/qmt_meta_sim/`（绝不覆盖 `data/qmt_bridge/`），验证中文日志、JSON 结构、
   600s 节流与 `run_time` 注册；其 ok/fail 是桩数据，不能与真实导出横比。
3. **复算已导出结果**：`python smalltools/qmt/qmt_contract_meta.py --full`
   （`--cb` 看可转债票池），只解析已有桥接文件，不会发起新探测。

**新鲜度闸**：`smalltools/qmt/qmt_status.py`（`--json` 同字段）新增
`meta_export`，含 `asof / age_min / probes / counts / cb_count / stale / recommend`，
阈值 60 分钟；CLI 直接打印
`WBO_Meta 元数据导出: asof=... (N分钟前) ... | 陈旧/新鲜` 与三步建议。
超过阈值说明续跑驱动失效，**不要**用模拟脚本覆盖真实桥接文件，按第 1 步重新部署。

**仍待用户操作**：本机 QMT 仍是 `v20261206b`、心跳 age 46583s（非交易时段订单
会 `BLOCKED`）、全历史 810/830；上述中文日志与新鲜度提示需重新粘贴后才在 QMT 侧生效。

## §13.11 心跳续期公共化：自动推单也保活（2026-12-07）

**根因**：QMT 内置 `resonance_poll` 实测 70~140s 一轮（全历史/分钟/竞价导出拖慢），
而 `live_heartbeat.json` 与 `orders.meta.token` 的 TTL 只有 30s。
一次性 `write_orders()` 签发的 token 在 QMT 下一轮读到前必然过期 → 整批
`BLOCKED(>30s)`、passorder 为 0。此前只有 `qmt_force_select.py --push/--keepalive`
会续期，`live/auto_orders.py` 自动推单没有 → 自动路径必然 BLOCKED。

**实现**：`smalltools/qmt/qmt_order_keepalive.py` 成为单一事实源：
- `keep_orders_alive(seconds=300, interval=8)`：只要 `orders.json` 还有未消费订单，
  每 8s 调 `qmt_inner_config.refresh_orders_meta()` 重签 token + 刷心跳；
  全部消费或超时即退出并打印回执核验。
- `start_keepalive_bg()`：后台线程版；同进程已有活线程时不重复启动。
- `qmt_force_select.py` 改为 import 公共实现，CLI 行为完全不变；
- `live/auto_orders.py` 写单成功后调用 `start_keepalive_bg()`。
  `AUTO_ORDERS_KEEPALIVE_SEC=0` 可关闭；独立 `python auto_orders.py` 会在 `__main__`
  join 等待，publish 常驻守护进程里线程随进程存活。

**安全闸不变**：只重签 meta/心跳，**不改 orders/consumed**、不放宽 live/HMAC/账号/总闸。
闸关时 `live_token()` 仍写 `live=False` 并拒绝续期（fail-closed）。

**实测**：mock `ContextInfo` 下 1.1s 内续签 6 次、心跳 age 保持 0.08s，
订单标记 consumed 后线程自动退出且不再续签；`qmt_force_select.py` 无参状态自检正常。

## §13.12 WBO_Meta 启动日志增强与 GMD2 空返回

用户已确认 WBO_Meta 在跑、且 `qmt_instance_ctl.py --show-period` 显示两实例都是 **1m**
（不是日线），但今日日志只有 `WBO_META.py` 手动停止时的 `KeyboardInterrupt`
（`meta_poll → get_l2_quote → xtquant 连接`，属正常停机栈），没有新实例任何 print。
为区分「文件已加载 / init 没被调用」，`WBO_Meta.py` 增加：
模块级 `[WBO_META_LOAD]`、init 入口(@时间/版本/周期/主图)、
`run_time` 注册结果、首导出开始/结束、`after_init` 生命周期日志。
**重新部署后日志必须出现** `[WBO_META_LOAD]` → `[WBO_META_BUILD] v20261207a`
→ `[INIT]` → `[META_FULL_EXPORT]`；若只有 LOAD 没有 BUILD，说明 QMT 跑的是旧缓存，
需在模型编辑器 Ctrl+A 重粘贴、重编译、重新运行。

`[MDATA] GMD2_AFTER_DL_EMPTY` 今日 54 次（1m 为主、2 次 1d），
但同期 `GMD2_OK` 有数据、`MINUTE_EXPORT n=2` 正常：这是 `get_market_data2`
对未订阅/盘后品种返回空后的正常降级路径，不是崩溃。日志已补 `codes=N first=CODE`
便于判定是指数还是个股缺数；无新增重试/订阅风暴。
