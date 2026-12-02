---
name: qmt-data-trading
description: QMT（迅投极简版 XtItClient）数据获取、历史补全、桥接与下单执行的总入口。当用户说「QMT 数据/拉数据/历史不全/卡在140/830/xtdata连不上/DAT怎么读」「QMT 状态/心跳/下单没反应/废单/撤单」「DATA_SOURCE 怎么切/only-QMT/周末backup」「QMT 桥接文件在哪/怎么导出K线/分钟线/财务/持仓」或要跑任何 smalltools/qmt/_qmt*.py 时使用。核心：区分「内置策略文件桥接（当前主线）」与「外部 xtquant 直连（当前不通）」两套通道，不要每次重新摸。
---

# QMT 数据与交易技能（StockAnalysis）

> 单一事实源。任何 QMT 相关问题先读本 skill，再按需查 `docs/architecture/exe_qmt_bridge_architecture.md`
> 与 `docs/QMT接入操作手册.md`。最后更新：2026-11-29。

## 0. 三十秒判断：你现在该走哪条路

| 你的问题 | 直接用 |
|---|---|
| QMT 在不在跑 / 什么版本 / 历史导出到哪了 | `python smalltools/qmt/_qmt_status.py` |
| 历史卡在 140/830，票的 K 线只有 2025 起 | **本 skill §4**：先 `_qmt_dat_import.py --all --apply` 从本地 DAT 补 |
| xtdata 报「无法连接xtquant服务」 | **本 skill §3.3**：极简版没开 xtdata 服务，走内置策略桥接或 DAT，不要死磕 |
| 今天 K 线 / 分钟线 / 指数快照 | `qmt/_qmt_store_sync.py` / `qmt/_qmt_minute_sync.py` / `qmt/_qmt_snapshot.py`（§5） |
| 下单没反应 / 全 BLOCKED / 废单 / 撤单失败 | **本 skill §6**（心跳 30s + HMAC + token 三闸，fail-closed） |
| 想跑 2008 起全池回测 | `DATA_SOURCE=OFFLINE` 用 `data/kline_store.json`（839 只）；QMT 档只有 140 只且断链即抛 |

## 1. 两套通道（最重要，别混）

| 体系 | 运行位置 | 入口 | 现状 |
|---|---|---|---|
| **内置策略文件桥接**（主线） | QMT 客户端进程内 `ContextInfo` | `core/qmt/WBO.py` → `data/_qmt_bridge/*.json` | ✅ 可用，心跳/下单/日线/分钟线/财务/持仓全走这里 |
| **外部 xtquant 直连** | 独立 Python 进程 | `from xtquant import xtdata, trader` | ❌ 当前不通（见 §3.3） |

- 客户端：`D:\QMT\bin.x64\XtItClient.exe`（**极简版**）。仓库有符号链接 `_qmt_readonly -> /d/QMT`。
- 仓库内策略单一事实源：`core/qmt/WBO.py`（1104 行）。QMT 编辑器必须 Ctrl+A 粘贴重编译；`init()` 打 banner `[StockAnalysis][WBO_BUILD] v20261128a`，日志里没有 = 跑的是旧代码。
- **WBO 是下单执行器 + 数据导出器，不是选股策略**（选股在 PC 侧 XML DAG）。
- ⚠ 策略内 **禁用** `get_market_data_ex`（该 QMT build 的 `field_list=` 有 bug，`WBO.py:114`）；只能用 `get_market_data2`。

## 2. 桥接文件地图（`data/_qmt_bridge/`）

**写权归属必须遵守**：QMT 独占 `qmt_kline_store.json` / `fills.json` / 各类 export；PC 独占 `orders.json` / 心跳 / 请求类文件。

| 文件 | 写→读 | 内容 / 格式 |
|---|---|---|
| `orders.json` | PC→QMT | `{updated,meta:{live,token,sim,...},orders:[{id,qmt_code,side,qty,price,consumed,...}]}` |
| `fills.json` | QMT→PC | `{fills:[...]}`，**滚动保留 500 条**；status=`BLOCKED/SENT/FAILED/DEAL/INVALID/...` |
| `live_heartbeat.json` | PC→QMT | `{live:true,ts:epoch,account,sim}`，**30s TTL**，过期全部拒单 |
| `sim_mode.flag` | PC→QMT | `{"sim":bool}`；真单写 false |
| `qmt_hmac.key` | PC→QMT | 32B sha256；QMT 端两种 key 都试（直用/再 hash） |
| `kline_export.json` | QMT→PC | `{ts,bars:{code:[{date:YYYYMMDD,close,open,high,low,volume},...]}}`，每票≤200 根，volume>0 |
| `qmt_kline_store.json` | QMT 独占 | 同上但 2008 起全历史（当前 140 只 / 20MB）；`load_store()` 适配成 `{secid:{name,src:'qmt',snaps}}` |
| `kline_history_request.json` | PC→QMT | `{status:pending/running/done,codes:[830],done,n,skipped,start:20080101}` |
| `kline_request.json` | PC→QMT | 单票即时 K 线请求，pending 超 600s 清理 |
| `minute_export.json` | QMT→PC | `{ts,bars:{code:[{t:"YYYYMMDDHHMMSS",c,o,h,l,v},...]}}`，240 根/票 |
| `minute_history_request.json` | PC→QMT | 1m 历史补拉请求 |
| `market_snapshot.json` | QMT→PC | 指数 + `get_full_tick` 快照，10s 节流 |
| `positions_export.json` | QMT→PC | **真实账户**持仓，60s 节流 |
| `sim_positions.json` | QMT→PC | 模拟单持久台账（fills 会滚丢） |
| `financial_export.json` | QMT→PC | ROE/NetProfit/PB/PE 等，每日一次，仅 QMT 进程内可取 |
| `extended_export.json` | QMT→PC | `{sectors,breadth:{up,down,total},account}`，120s 节流 |
| `pool_export.json` | PC→QMT | `{codes:[841只 QMT格式]}` |
| `sim_audit.json` | PC | 订单/成交/日志/台账四源对账 |

完整表见 `docs/architecture/exe_qmt_bridge_architecture.md:8-34`。

## 3. 数据接口清单（按可用性排序）

### 3.1 策略内 `get_market_data2`（可用，当前主线）
`core/qmt/WBO.py:112-223`：
```python
# 近 N 根（自动补救：空结果时 subscribe_quote 前 8 只再试）
ctx.get_market_data2(fields, codes, period, '', '', count, 'none', True, subscribe)
# 指定区间（全历史用）
ctx.get_market_data2(fields, codes, period, '20080101', today, -1, 'none', False, True)
```
- 9 个位置参数：`fields, codes, period, start, end, count, dividend_type, fill_data, subscribe`
  （源码 `:194` 注释与位置语义有歧义，以 `[KRANGE]` 日志实测为准）。
- **关键限制**：`fill_data` 只读**本地已下载**数据 → 没下载的票返回空（QMT_HIST 卡 140/830 的根因）。
- `subscribe=True` 占用订阅名额且**无法单独释放**，上限 500 只；`get_full_tick` 零订阅但只有最新值。
- `init()` 里不能取实时数据，放 `after_init`/`handlebar`；`handlebar` 依赖主图（本项目主图 `SH000300`）。
- 周期选「日线」时盘中一根 K 只触发一次 handlebar，实时轮询要用 1 分钟或分笔（实测 1m 约 4s）。

### 3.2 QMT 本地 DAT（不依赖任何服务，补历史首选）
路径：`D:\QMT\datadir\{SH|SZ}\86400\{6位代码}.DAT`（实测 846 个文件）。
格式（`smalltools/qmt/_qmt_dat_import.py` 已解析，401/401 收盘与 kline_store 吻合）：
- 8 字节头 + **定长 64 字节/记录**；
- `<5i` = `[t, open, high, low, close]`，OHLC 整数 ×0.001 元；
- 成交量 = 记录内 `off+24` 的 int（股）；
- 日期 = `1970-01-02 + t/86400` 天；
- 过滤 `close<=0 / volume<=0 / 日期>今天 / |日涨跌|>21%`。

```bash
python smalltools/qmt/_qmt_dat_import.py --probe 600127        # 探单只根数/范围
python smalltools/qmt/_qmt_dat_import.py --all                 # dry-run 看能补多少
python smalltools/qmt/_qmt_dat_import.py --all --apply         # 补进 data/kline_store.json（先备份！）
python smalltools/qmt/_qmt_dat_import.py --codes 300024 --apply --force
```
- 默认只补 kline_store 缺失的**更早**日期，`--force` 覆盖已有。
- 实测 2026-11-29：188 只可补；金健米业 sh600127 402→6788 根（1998 起）；机器人 sz300024 DAT 仅 1 天未补到。
- ⚠ `--apply` 前务必 `cp data/kline_store.json data/kline_store.json.bak_<date>`。

### 3.3 外部 xtdata（当前不通，知道何时能用）
`smalltools/qmt/_qmt_import.py:94-110,146-150`、`core/broker_api/qmt_quote.py`：
```python
xtdata.download_history_data(code, '1d', '20080101', '20261129')
xtdata.get_market_data_ex([], [code], period='1d', start_time=..., end_time=...)
xtdata.get_full_tick(codes)   # L2 五档
```
- **可用条件**：券商开 miniqmt 权限 + 启动 `D:\QMT\bin.x64\XtMiniQmt.exe` + quant 服务 `0.0.0.0:58610` 监听。
- 当前只跑 `XtItClient.exe` → 报 `无法连接xtquant服务，请检查QMT-投研版或QMT-极简版是否开启`。
- `qmt/_qmt_import.py` CLI：`--stat` 探针 / `--codes` / `--codes-file` / `--from-store --limit N` / `--period {1,5,15,30,60}` / `--start` / `--end` / `--force`；输出 `data/intraday_qmt/{secid}_{period}.json`。
- 不要为了取数去开 miniqmt：手册 §9.1 明确仅有客户端 + 内置策略足够。

## 4. 历史不全的解锁流程（QMT_HIST 卡 140/830）

**根因**：极简版策略内 `get_market_data2(fill_data=True)` 只能读本地已下载数据；830 只请求里只有 140 只本地有数据，创业板/科创票多为未订阅/未下载 → 返回空。

处理顺序：
1. `python smalltools/qmt/_qmt_status.py` 看版本 banner / `done` / `skipped`。
2. `python smalltools/qmt/_qmt_history_sync.py --status` 看导出进度。
3. **补数据**：`--all --apply` 从 DAT 补（§3.2）；补不到的票（DAT 只有几字节）必须在 QMT 客户端「数据管理」手动下载沪深日线。
4. 全池回测不要等 QMT：`DATA_SOURCE=OFFLINE python ...` 直接用 839 只离线库（§7）。
5. 请求文件卡死时 `qmt/_qmt_history_sync.py --request` 重新生成 830 只全池请求；`--promote` 在 QMT 全池完成后把 qmt_kline_store 转正为默认源。

## 5. 脚本路由表（20 个 `_qmt*.py`，按场景选）

**状态 / 诊断**
- `qmt/_qmt_status.py`：全景状态**第一命令**，`--json`。
- `qmt/_qmt_preflight.py`：开盘前 6 项预检（桥接文件/心跳/密钥/闸/残留单/选股）。
- `qmt/_qmt_probe.py` / `_qmt_history_probe.py`：对比本地 store 与桥接 K 线根数/起点。

**数据同步**
- `qmt/_qmt_store_sync.py`：当日根 → `kline_store.json`（占位根过滤 + 5 分钟新鲜度 + 文件锁）。
- `qmt/_qmt_history_sync.py`：`--request / --status / --promote`，全历史请求管理。
- `_qmt_dat_import.py`：DAT 补历史（§3.2）。
- `_qmt_request.py`：`sh600103` 单票即时请求 / `--list` / `--clear`。
- `qmt/_qmt_pool_export.py`：导出股池，`--include-midcap / --include-all`；历史导出期强制全板订阅。
- `qmt/_qmt_minute_sync.py`：`--request [limit] [start] [end]` / `--check`，1m 历史。
- `qmt/_qmt_snapshot.py`：`last_of / is_fresh / index_line`，指数闸门用。
- `qmt/_qmt_data_source.py`：`bars/source/is_fresh/minute_bars` 统一分流，QMT 档断链返回空绝不回退。

**交易闭环**
- `qmt/_qmt_inner_config.py`：配置 + orders/fills/cancel 读写 + `live_token()` HMAC 签发 + 心跳；`--set k=v`。
- `qmt/_qmt_fills_apply.py`：fills DEAL → `qmt_live` 事实源 → 推 APK；`--dry / --selftest`。
- `qmt/_qmt_live.py`：`--sync / --merge / --show / --selftest` 真实持仓。
- `qmt/_qmt_sim_positions.py --rebuild`、`qmt/_qmt_sim_to_view.py`、`qmt/_qmt_sim_audit.py`：模拟台账三源对账。
- `qmt/_qmt_demo_flow.py --wait 2`：选股→挂单→撤单全流程演练；真闸开时 fail-closed 拒绝。

**外部 xtquant**：`qmt/_qmt_import.py`（§3.3）、`core/broker_api/{qmt,qmt_quote,xtquant_full,l2}.py`。

## 6. 下单链与 fail-closed（不要绕过）

```
PC orders.json(live=true, token, 心跳新鲜)
 → QMT 校验：meta.live → 心跳<30s → HMAC(ts|account|strategy|sig)
 → account/strategy 匹配 → token<30s
 → passorder(op=23买/24卖, orderType=1101, prType=11限价, quickTrade=2)
 → deal_callback → fills.json + sim_positions.json → PC 对账
```
任一失败写 `BLOCKED`，绝不静默下单（`WBO.py:897-1023`）。
- 下单必须在「模型交易」界面运行；编辑器点"运行"不产生委托。
- 废单 status 57：未 `set_account` / 代码格式错（`603650.SH` 不是 `sh603650`）/ 数量非 100 倍 / 超涨跌停。
- 重复下单：模型重启后 `ContextInfo.processed` 清空但 orders 仍 `consumed=false` → 重启前确认 fills 已回写。
- QMT 点了没反应：检查 `meta.live=true`、token 非空、`consumed=false`，且**心跳在 30s 内**。

## 7. DATA_SOURCE 与 only-QMT 铁律（`smalltools/_kline_store.py:62-115`）

| DATA_SOURCE | store_path | bars 来源 | 断链行为 |
|---|---|---|---|
| `QMT` | `data/_qmt_bridge/qmt_kline_store.json` | 只读 `kline_export.json` | **fail-closed**：文件不存在抛 `FileNotFoundError`，不新鲜抛 `RuntimeError`，绝不回退 |
| `OFFLINE` | `data/kline_store.json` | 本地 | 回测/周末例外 |
| `AUTO` | `data/kline_store.json` | QMT 新鲜优先，否则本地 | 静默回退 |

- `QMT_WEEKEND_BACKUP=1`：仅当 `DATA_SOURCE=QMT` 且 qmt_kline_store 不存在时回退离线库；**生产守护不设**（仍 fail-closed）。`qmt/_qmt_status.py` 会标注 weekend_backup 防误判 QMT 在线。
- `save_store()` 在 QMT 档**禁止写回**（保护 QMT 独占写）；维护脚本必须用 `OFFLINE`。
- 全池历史回测一律 `DATA_SOURCE=OFFLINE`。

## 8. 已知坑速查

| 现象 | 根因 | 处理 |
|---|---|---|
| QMT_HIST 卡 140/830 | 极简版只读本地已下载数据 | §4：DAT 补 + 客户端数据管理下载 |
| xtdata 连不上 | 只跑 XtItClient，无 miniqmt 服务 | §3.3：走内置策略/DAT，不必开 miniqmt |
| 创业板/科创拉不到 | 只返回已订阅票历史；pool 默认仅主板 | 历史导出期强制全板订阅 / `--include-all` |
| DAT 只有 1 天 | 本地未下载该票 | 客户端数据管理补下载；否则用新浪/腾讯兜底 |
| 心跳过期全 BLOCKED | 30s TTL，PC 守护停 | 保持守护；查 `live_heartbeat.json` 的 ts |
| 非交易时段 OHLC 全等/volume=0 | QMT 占位根 | 导出端双层过滤 + `_qmt_store_sync` 不写回 |
| frozen exe 路径错 | `__file__` 指向 `_MEIPASS` | `STOCKANALYSIS_ROOT` / 多盘符候选定位 |
| 周期选日线盘中不动 | 回测模式一根 K 一次 handlebar | 选 1 分钟或分笔 |

## 9. 自检命令（可直接复制）

```bash
python smalltools/qmt/_qmt_status.py                    # 全景状态
python smalltools/qmt/_qmt_preflight.py                 # 开闸前预检
python smalltools/qmt/_qmt_history_sync.py --status     # 历史进度
python smalltools/qmt/_qmt_dat_import.py --all --apply  # DAT 补历史（先备份）
python smalltools/qmt/_qmt_probe.py                     # K线导出探针
python smalltools/qmt/_qmt_snapshot.py                  # 快照自检
python -u smalltools/qmt/_qmt_demo_flow.py --wait 2     # 挂单/撤单演练
```
