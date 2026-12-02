# exe / PC 与 QMT 交互架构（2026-11-28 整理）

> 单一事实源：`core/qmt/WBO.py`（QMT 内置策略，明文）+ `data/_qmt_bridge/`（文件桥接目录）。
> 数据主线：`DATA_SOURCE=QMT` 走 QMT 全历史 `qmt_kline_store.json`；`OFFLINE/AUTO` 走离线 `kline_store.json`（本地回测例外）。

## 一、整体拓扑

```
┌─────────────────────┐         文件桥（data/_qmt_bridge/*.json）         ┌──────────────────────┐
│  PC / exe (Python)  │  ───────────────────────────────────────────────▶ │  QMT 内置策略 WBO.py │
│  smalltools/        │  ◀─────────────────────────────────────────────── │  (D:\QMT\python)     │
└─────────────────────┘                                                   └──────────────────────┘
```

**QMT 每10秒 `resonance_poll()` 导出**：`market_snapshot.json` / `kline_export.json`（当日1根）/
`minute_export.json`（1m）/ `positions_export.json`（真实持仓）/ `extended_export.json` /
`financial_export.json` / **分批全历史 `qmt_kline_store.json`**（每轮50只，2008起）。
**PC 每轮 `_qmt_store_sync.sync()`** 把 QMT 当日根写回 `kline_store`（OFFLINE/AUTO 档）。

## 二、桥接文件清单（data/_qmt_bridge/）

| 文件 | 写端 | 读端 | 用途 |
|---|---|---|---|
| `orders.json` | PC `_qmt_live._publish` / `_AO.generate()` | QMT `resonance_poll()` | 下发订单（含 live/token/sim） |
| `fills.json` | QMT `_append_fill()` | PC `_qmt_fills_apply` / `_qmt_sim_audit` | 下单/成交回执（500条滚动） |
| `live_heartbeat.json` | PC `_AO.generate()` | QMT（30秒TTL校验） | 心跳，过期订单全 BLOCKED |
| `sim_mode.flag` | PC GUI | QMT | 模拟模式标记 |
| `qmt_hmac.key` | PC | QMT | token HMAC 密钥 |
| `kline_export.json` | QMT `_export_market_data()` | PC `_qmt_store_sync.sync()` | 当日K（volume>0过滤） |
| `qmt_kline_store.json` | QMT 历史导出段 | PC `_kline_store.load_store()`（QMT档） | **全历史 bars，2008起，独占写** |
| `minute_export.json` | QMT `_export_minute()` | APK 做T / PC | 1m K（volume>0过滤） |
| `positions_export.json` | QMT `_export_positions()` | PC `_qmt_live` | QMT 真实持仓 |
| `sim_positions.json` | QMT `deal_callback()` | PC `_qmt_sim_to_view` | 模拟成交台账（BS/SS 前缀） |
| `kline_history_request.json` | PC `_qmt_history_sync --request` | QMT 历史导出段 | 全池830只历史请求 |

## 三、主要接口函数（单一事实源）

### PC → QMT（下发）
| 函数 | 文件:行 | 作用 |
|---|---|---|
| `_AO.generate()` | `smalltools/_publish_candidates.py` | 每轮无条件生成 live token + heartbeat（30秒TTL） |
| `qmt_live_sync()` | `smalltools/qmt/_qmt_live.py` | 查 QMT 持仓 → 写 `data/_qmt_live_positions.json` → 推 APK |
| `_qmt_history_sync.request(all_)` | `smalltools/qmt/_qmt_history_sync.py` | 生成全池830只历史请求 |
| `_qmt_pool_export.export()` | `smalltools/qmt/_qmt_pool_export.py` | 导出订阅池（历史导出期间全板） |
| `_qmt_sim_to_view.bridge()` | `smalltools/qmt/_qmt_sim_to_view.py` | sim_positions → PC qmt_live 账户 + 推 APK |

### QMT → PC（回流）
| 函数 | 文件:行 | 作用 |
|---|---|---|
| `resonance_poll(ContextInfo)` | `core/qmt/WBO.py` | 每10秒主轮询：导出行情 + 读 orders + passorder 下单 |
| `_export_market_data()` | `core/qmt/WBO.py` | 当日K导出（双层 volume>0 过滤） |
| `_fetch_minute_history()` | `core/qmt/WBO.py` | 1m 历史补拉 |
| `_get_mdata_range()` | `core/qmt/WBO.py` | `get_market_data2` 拉 2008 起全历史（分批50只） |
| `deal_callback(ContextInfo, dealInfo)` | `core/qmt/WBO.py` | 成交回调：写 fills + sim_positions（BS/SS 前缀 + time.time()） |
| `_qmt_store_sync.sync()` | `smalltools/qmt/_qmt_store_sync.py` | QMT 当日根 → kline_store（脏根过滤） |
| `_qmt_fills_apply.apply()` | `smalltools/qmt/_qmt_fills_apply.py` | fills DEAL → qmt_live 事实源 → 推 APK |

### 统一数据源
| 函数 | 文件 | 作用 |
|---|---|---|
| `store_path()` | `smalltools/_kline_store.py` | `DATA_SOURCE=QMT` → qmt_kline_store；OFFLINE/AUTO → kline_store（frozen 也分流） |
| `load_store()` | `smalltools/_kline_store.py` | 加载 + QMT bars→snaps schema 适配（日期 YYYYMMDD→YYYY-MM-DD） |
| `save_store()` | `smalltools/_kline_store.py` | QMT 档禁止写回（保护 QMT 全历史导出） |
| `bars(code,n)` | `smalltools/qmt/_qmt_data_source.py` | QMT 档真读 kline_export；OFFLINE 读 kline_store |
| `get_bars_auto()` | `core/data_source.py` | 统一入口：QMT 断链 fail-closed，不静默回退 |

### 监控/可视化（exe）
| 函数 | 文件 | 作用 |
|---|---|---|
| `_qmt_status.collect()` | `smalltools/qmt/_qmt_status.py` | CLI/UI 单一事实源：版本/心跳/日志计数/历史进度/桥接文件新鲜度 |
| `QmtMonitorTab.refresh()` | `AutoQuant/autoquant/gui/qmt_monitor_tab.py` | exe「QMT监控」Tab，QThread 后台每15秒刷新 |
| `QmtMonitorTab.wbo_open/copy/save` | 同上 | 加载/复制/保存 `core/qmt/WBO.py`（多候选定位真实仓库） |

## 四、下单安全链（fail-closed）

```
PC orders.json(live=true,token) 
  → QMT 校验：live 标志 → 心跳<30s → token HMAC → account/strategy 匹配 → token<30s
  → passorder(op=23买/24卖, prType=11限价, quickTrade=2, user_order_id=BS|/SS|)
  → deal_callback → fills.json + sim_positions.json → PC 对账
```
任一校验失败写 `BLOCKED` 回执，绝不静默下单。

## 五、已知约束

- QMT 只返回**已订阅票**的历史：pool_export 必须在历史导出期间全板订阅（841只）。
- QMT 非交易时段返回 OHLC 全等/volume=0 占位根，导出端双层过滤。
- 历史导出每轮50只断点续传，请求 status 流转 pending→running→done（独立 `done` 字段）。
- 心跳30秒 TTL：PC 守护停 → QMT 全 BLOCKED（曾导致「QMT 没买入」）。
- 模拟单走真实资金账号 910900002205（用户确认：方便在 QMT 查看委托效果），用 BS|/SS| 前缀区分。
- exe frozen 下 `__file__` 指向打包目录，所有定位仓库路径的模块必须用 `STOCKANALYSIS_ROOT`/多候选。

## 六、复现命令

```
python smalltools/qmt/_qmt_status.py                    # 全景状态
python smalltools/qmt/_qmt_sim_audit.py                 # 三源对账
python smalltools/qmt/_qmt_history_sync.py --status     # 全历史进度
python smalltools/qmt/_qmt_sim_to_view.py               # 模拟持仓→PC银泰账户
python smalltools/_smoke_exe_ui.py                  # exe UI 冒烟测试
```
