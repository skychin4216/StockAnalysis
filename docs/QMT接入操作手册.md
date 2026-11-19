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
