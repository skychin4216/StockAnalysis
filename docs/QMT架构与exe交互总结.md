# QMT 与 exe 交互架构总结（2026-11-22 定稿）

## 一、为什么不能把 QMT Context 注册到 exe？

**结论:技术上不可能"注册对象",这是 QMT 的产品架构限制,不是我们没实现。**

QMT 的 `ContextInfo`/`passorder`/`get_market_data_ex` 是 **QMT 客户端进程内注入的对象**,
只存在于 QMT 内置策略解释器的 Python 运行环境里。外部 Python(exe/PyQt)是**独立进程**,
跨进程传递 Python 对象需要:
1. 共享内存/pickle 序列化 → ContextInfo 持有 C++ 指针和交易连接句柄,**不可序列化**
2. RPC/IPC → QMT 没有开放这种接口
3. 外部 xtquant → 实测连不上(需 MiniQMT,且券商权限另开)

所以唯一可行的桥接方式就是**文件**:QMT 内置策略 ↔ 共享目录 JSON 文件 ↔ exe。

## 二、当前架构（文件桥接,fail-closed）

```
exe / PC smalltools              共享目录 data/_qmt_bridge/          QMT 内置策略
─────────────────────            ────────────────────────────       ─────────────────
写 orders.json (订单+meta)
写 live_heartbeat.json (心跳30s)  ──────────────→                  resonance_poll 每10秒轮询
写 qmt_hmac.key (验签密钥)                                        四重校验(live+心跳+HMAC+账号)
                                                                  → passorder (economical)
                                  ←──────────────                  写 fills.json (SENT/DEAL/BLOCKED)
读 fills.json → 回写持仓/成交                                      deal_callback/order_callback

辅助通道(QMT→PC,单向文件):
  market_snapshot.json  实时指数/快照 (get_full_tick)
  kline_export.json     日K (get_market_data_ex,分批)
  minute_export.json    1分钟K (新增,需重新粘贴策略)
  pool_export.json      PC→QMT 股池代码列表
  cancel_orders.json    PC→QMT 撤单请求
```

## 三、四重安全校验（全部在 QMT 策略内,fail-closed）
1. `meta.live=True` + 心跳 `live=True` 且未过期(30s)
2. HMAC 验签 token(ts|account|strategy|sig,密钥文件独立)
3. 账号/策略名匹配
4. 单笔金额上限(meta 传入,GUI 可调)
模拟模式(QMT运行模式开关)是 QMT 侧第二层隔离,虚拟账户不碰真钱。

## 四、"一次性完善策略,后期只改 core" 的方案

QMT 策略做成**稳定薄桥接**,职责固定为三件事:
1. 读 orders.json + 四重校验(安全逻辑固定,不再改)
2. passorder 报单 + cancel 撤单(QMT API 固定)
3. 写 fills.json + 导出行情(snapshot/kline/minute,接口固定)

**所有可变业务逻辑都在 PC core 侧**(`core/`, `smalltools/`):
- 选股/打分/闸/wave/板块 → PC 算好后写 orders.json
- 风控/仓位/清仓 → PC 决策后写 orders.json
- 数据源切换(DATA_SOURCE=AUTO/QMT/OFFLINE) → PC core
- 参数模板/回测 → PC core

**约定**:桥接协议(orders.json/fills.json 的字段)一旦定稿就不再改;
QMT 策略只认这套协议,以后新增功能只需在 PC core 里产出符合协议的订单。
这就是"一次粘贴、长期不改 QMT 策略"的目标。

## 五、相关文档索引
- 基础操作:docs/QMT接入操作手册.md §7(桥接)/§8(接口体系)/§9(修正)/§10(日志撤单)/§11(审查)/§12(通信机制)
- 内置策略接口:docs/refer_docs/QMT内置Python接口使用指南.md
- 开发手册:E:\Android\refer_docs\QMT内置Python策略开发手册.md
- 本文:架构定稿与"薄桥接"约定
