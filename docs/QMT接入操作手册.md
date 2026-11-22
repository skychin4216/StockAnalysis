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
   ├─ 写 data/_qmt_bridge/orders.json ──────────┐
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

保存后落 `data/_qmt_inner_config.json`（原子写）。**密码绝不落盘**。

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
3. 看到状态栏显示「桥接目录 …/data/_qmt_bridge」即成功。

### 步骤 3：在 QMT 里新建内置策略
1. QMT 客户端 → **模型研究 → Python 模型 → 新建策略**。
2. 打开本项目文件 `AutoQuant/qmt_inner/stockanalysis_resonance_qmt.py`（UTF-8 编码），**全部复制**粘贴进去。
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
3. 看 `data/_qmt_bridge/orders.json`：`meta.live=true`、`meta.token` 非空、`orders` 非空且 `consumed=false`——三项缺一 QMT 都不会报单。
4. QMT 策略是否在跑（日志有 `init ok`，且桥接目录存在——目录不存在的报错会明确打印）；
5. `run_time` 的间隔是否设太长。

**Q2：QMT 报"废单"（status 57）？**
- 看 `fills.json` 的 `reason`；常见原因：账号没绑定（`set_account` 没调）、代码格式错（应是 `603650.SH` 不是 `sh603650`）、数量不是 100 整数倍、超出涨跌停价。

**Q3：同一档被重复下单？**
- QMT 策略内 `ContextInfo.processed` 集合按 `id` 去重；如果模型重启，集合清空但 orders.json 里 `consumed` 仍是 false → 可能重复。解决：重启动模型前确认 fills 已回写，或手工把 orders.json 的 `consumed` 置 true。

**Q4：为什么不用外部 xtquant 网关？**
- 外部网关（`core/broker_api/qmt.py`）需要 QMT 开启"迅投量化服务端口"，与你文档里的**内置策略**是两条路。内置策略的优势：不用额外端口、回调推送实时；本手册走内置策略。

**Q5：密码会不会泄露？**
- 不会。配置文件 `data/_qmt_inner_config.json` 只有 `account_id`/`strategy_name` 等非敏感字段，源码里也明确不采集密码。密码只在 QMT 客户端登录时输入。

---

## 8. 相关文件速查

| 文件 | 作用 |
|---|---|
| `smalltools/_qmt_inner_config.py` | 配置单一事实源 + orders/fills 读写 |
| `data/_qmt_inner_config.json` | UI 保存的非敏感配置 |
| `data/_qmt_bridge/orders.json` | PC → QMT 的挂单指令 |
| `data/_qmt_bridge/fills.json` | QMT → PC 的成交/状态回写 |
| `AutoQuant/qmt_inner/stockanalysis_resonance_qmt.py` | 要粘贴进 QMT 的内置策略（UTF-8） |
| `AutoQuant/autoquant/gui/resonance_trade_tab.py` | exe「共振交易」页（含 QMT 设置区） |
| `docs/refer_docs/QMT内置Python接口使用指南.md` | 迅投官方接口参考 |

---

> **最后提醒**：本手册只是技术接入说明，不构成投资建议。实盘前请先用模拟盘完整跑通至少 3 个交易日，确认订单/成交/风控都符合预期。


## 2026-11-19 安全加固补充（token 验签 + 闸心跳）

QMT 桥接安全从"非空 token"升级为四重校验，缺一拒绝报单：
1. `meta.live=true`
2. **三闸心跳** `data/_qmt_bridge/live_heartbeat.json` 的 `live=true` 且 30 秒内 —— PC 关闸后立即写心跳，QMT 下轮即停（撤回旧指令）
3. **HMAC-SHA256 验签**：token = `时间戳|账号|策略名|签名`，密钥来自 `AutoQuant/.secret_pass`，三闸全开签发时自动落 `data/_qmt_bridge/qmt_hmac.key`
4. 账号/策略名与 QMT 策略常量一致

**部署新增一步**：把 PC 上 `data/_qmt_bridge/qmt_hmac.key` 复制到 QMT 模型能访问的同名路径；QMT 策略启动时读该文件验签，缺失则 fail-closed 不报单。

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
可行通道：QMT 内置策略（能取数）把指数实时价写到 `data/_qmt_bridge/market_snapshot.json`，
PC 侧 `smalltools/_qmt_snapshot.py` 读取，`core/data_source.qmt_index_state()` 提供状态/闸门用。
- **限制**：快照只有指数收盘价，不是完整 K 线；完整回测 K 线仍走 kline_store / LIVE_QUOTE。
- **资金流**：QMT 无原生主力净流入接口，仍用新浪/东财联网源（`_stock_fundflow.py`）。
- 新版策略需重新粘贴到 QMT（旧的是加密编译产物，无法增量更新）。

**复现/自检**：`python smalltools/_qmt_probe.py`（链路探针）、`python smalltools/_qmt_snapshot.py`（快照自检）。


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
4. 看 `data/_qmt_bridge/fills.json`：`SENT/ret=0` = passorder 链路通（收盘时段只有 SENT 无 DEAL 属正常）；
5. 用完点「关闭模拟桥接」撤回心跳。全程 QMT 虚拟账户，不碰真钱。

**数据导出实测**：新策略 `market_snapshot.json` 已生成；首次因用 `xtquant.xtdata` 取数失败只有时间戳，
已改用 `ContextInfo.get_full_tick` / `ContextInfo.get_market_data_ex`（内置策略正确接口），需重新粘贴策略生效。


---

## §8 QMT 接口体系说明 + 外部 API 连接方案（2026-11-20 实查）

### 8.1 QMT 有两套完全不同的 Python 接口（务必分清）
| 体系 | 运行位置 | 入口 | 能否取实时行情 | 本项目用途 |
|---|---|---|---|---|
| **内置策略** | QMT 客户端进程内 | `init(ContextInfo)` + `handlebar(ContextInfo)` | ✅ 能（`ContextInfo.get_full_tick` / `get_market_data_ex`） | 当前桥接 `stockanalysis_resonance_qmt.py` 走这条 |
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
3. 我再跑 `python smalltools/_qmt_probe.py` 类似探针验证 `xtdata.get_market_data_ex` 能取到数；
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
策略 `stockanalysis_resonance_qmt.py` 所有关键操作统一走 `_log(action, **kw)`：
- `INIT` 初始化 / `POLL_ORDERS` 每轮轮询读到订单数 / `SUBMIT` 报单参数 / `SUBMIT_RESULT` 报单返回 /
- `ORDER_STATUS` 委托状态回调(含 remark/order_id/status) / `DEAL` 成交回调 /
- `CANCEL_REQ` 撤单请求 / `CANCEL_RESULT` 撤单返回 / `market_snapshot OK` 实时数据导出。

### 10.2 撤单机制
- PC：`smalltools/_qmt_inner_config.write_cancels(remarks)` 写 `data/_qmt_bridge/cancel_orders.json`；
- QMT：`process_cancels(ContextInfo)` 在每轮 `resonance_poll` 开头读它，按 remark 查 `ORDER_ID_MAP`(由委托回调填充)调 `cancel(order_id, ACCOUNT_ID, ContextInfo)`，结果写 fills(status=CANCELLED)；已处理的标 consumed 避免重复撤。
- 注意：`passorder` 不返回 order_id，必须靠 `order_callback` 的 `m_strRemark/m_strOrderSysID` 捕获映射；盘后或无委托回调时撤单会用 remark 直接尝试（可能失败，记 CANCEL_FAILED）。

### 10.3 完整链路演示
`python -u smalltools/_qmt_demo_flow.py --wait 2`：选股(生产 `_resonance_executor`)→开 QMT_SIM_BRIDGE 闸(不碰 TRADE_LIVE)→挂单→撤单→自动清理。
2026-11-20 19:55 PC 侧全流程验证通过（QMT 策略当时已停，fills 为空；需策略运行才看到 SENT/CANCELLED）。

### 10.4 重要概念澄清
`stockanalysis_resonance_qmt.py` **不是选股策略**，是 QMT 内的**下单执行器**：只读 orders.json 报单。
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
8. `_qmt_fills_apply.py` 方向解析对 `BS|/SS|` 盲区 → 加 `_parse_side()` 兼容四种前缀。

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
PC smalltools → data/_qmt_bridge/{orders,live_heartbeat,pool_export}.json → QMT内置策略(轮询读)
PC ← fills.json ← QMT策略(passorder结果/成交回调)
```
- 点「交易」按钮 = PC 写 orders.json + 心跳 + 验签 token；**不注册任何对象**。
- QMT 策略里的 `ContextInfo`/`passorder`/`get_full_tick` 是 **QMT 客户端在策略运行时自动注入**的，与我们桥接无关。
- 好处：解耦、跨进程、fail-closed；代价：10秒轮询非推送。

### 12.2 股池导出改造（硬编码10只 → 我们的备选池）
- PC：`smalltools/_qmt_pool_export.py` 把 `candidate_universe.json` 的 watch(备选7) + leaders(龙头20组) + holdings + `_watchlist.json` 导出到 `data/_qmt_bridge/pool_export.json`（QMT格式 600000.SH）。实测 **66只**。
- 已挂进 `_publish_candidates._do_round()` 每轮导出（调 `export()` 无 argparse 副作用），保证 QMT 读到最新备选池。
- QMT 策略：`_export_market_data` 改为读 `pool_export.json`，**分批遍历**（每轮8只，`_kline_cursor` 轮询覆盖全池，避免66只×120根卡住QMT），结果**累积合并**到 `kline_export.json`（不再每轮覆盖只留一批）。日志打 `KLINE_EXPORT batch=N total=M cursor=K`。
- smalltools 读端 `_qmt_data_source.py` 不变（优先 QMT 新鲜K线，回退 kline_store）。
- **需重新粘贴策略**到 QMT 才生效；粘贴后看日志 `KLINE_EXPORT batch=8 total=8/16/...` 逐步增长。
- 要包含805只中盘股：`python smalltools/_qmt_pool_export.py --include-midcap`（但 QMT 全量拉取会慢，默认不含）。
