---
name: qmt-data-trading
description: QMT（迅投极简版 XtItClient）数据获取、按需分时下载、历史补全、桥接与下单执行的总入口。当用户说「QMT 数据/拉数据/下载分时/历史不全/卡在140/830/xtdata连不上/DAT怎么读」「QMT 状态/心跳/下单没反应/废单/撤单/真实成交无记录」「DATA_SOURCE 怎么切/only-QMT/周末backup」「QMT 桥接文件在哪/怎么导出K线/分钟线/财务/持仓」或要跑任何 smalltools/qmt/qmt_*.py 时使用。核心：**只用 QMT 内置策略文件桥接（ContextInfo / 全局内置 API / 本地 DAT）**；外部 xtquant / xtdata 已确认不可用，后续禁止再尝试。
---

# QMT 数据与交易技能（StockAnalysis）

> 单一事实源。任何 QMT 相关问题先读本 skill，再按需查 `docs/architecture/exeqmt_bridge_architecture.md`
> 与 `docs/QMT接入操作手册.md`。最后更新：2026-12-27（补按需分时下载/自然语言请求、ST 总闸、WBO 部署重载、真实成交恢复与桥接全链路模拟）。

## 0. 三十秒判断：你现在该走哪条路

| 你的问题 | 直接用 |
|---|---|
| QMT 在不在跑 / 什么版本 / 历史导出到哪了 | `python smalltools/qmt/qmt_status.py` |
| 历史卡在 140/830，票的 K 线只有 2025 起 | **本 skill §4**：先 `qmt_dat_import.py --all --apply` 从本地 DAT 补 |
| 想用 xtdata / xtquant 拉数据 | **禁止**（见 §3.3）：用 QMT 内置 `download_history_data` + `get_market_data2` 或本地 DAT；不要再去试外部 xtquant |
| 今天 K 线 / 分钟线 / 指数快照 | `qmt/qmt_store_sync.py` / `qmt/qmt_minute_sync.py` / `qmt/qmt_snapshot.py`（§5） |
| 下单没反应 / 全 BLOCKED / 废单 / 撤单失败 | **本 skill §6**（心跳 30s + HMAC + token 三闸，fail-closed） |
| QMT 开着但模拟盘没票 / 导出全 `No such file or directory` | **本 skill §10**（12-04 目录改名遗留，旧 WBO 写 `data/_qmt_bridge`） |
| 强制把选出的票推模拟盘 / 9:25 竞价找龙头 | `python smalltools/qmt/qmt_force_select.py --push` / `--leaders`（§10） |
| 模型交易里僵死实例 UI 停不掉 / 两个模型周期怎么设 | `python smalltools/qmt/qmt_instance_ctl.py --status` / `--show-period`（§13） |
| WBO_Meta 在跑但没有 `META_FULL_EXPORT` | 直接覆盖 `D://QMT//python//WBO_Meta.py`（明文，见上条部署方式）后重载策略 |
| 想跑 2008 起全池回测 | `DATA_SOURCE=OFFLINE` 用 `data/kline_store.json`（839 只）；QMT 档只有 140 只且断链即抛 |
| 下载某几只票 / 雷达 top10 / 竞价龙头的分时数据 | **本 skill §15.1**：`python smalltools/qmt/qmt_minute_backfill.py --codes/--text` |
| 备选池/分钟历史混入 ST、要清理 | `python smalltools/qmt/qmt_minute_backfill.py --purge-st`（§15.2） |
| 「真实成交」显示无记录但明明成交过 | **§15.3**：`qmt_deals_recover.py` 恢复 + QMT 重载新版 WBO |
| 验证下单/撤单/成交导出链路函数是否正常 | **§15.4**：`python smalltools/qmt/qmt_bridge_flow_sim.py`（13/13） |
| WBO 改完没生效 / 心跳看门狗代码陈旧要重启 | **§15.5**：覆盖 `D:/QMT/python/WBO.py` + 重载；`daemon_ctl.py restart`（沙箱会拦，需在系统终端跑） |

## 1. 两套通道（最重要，别混）

| 体系 | 运行位置 | 入口 | 现状 |
|---|---|---|---|
| **内置策略文件桥接**（主线） | QMT 客户端进程内 `ContextInfo` | `core/qmt/WBO.py` → `data/qmt_bridge/*.json` | ✅ 可用，心跳/下单/日线/分钟线/财务/持仓全走这里 |
| **外部 xtquant / xtdata 直连** | 独立 Python 进程 | `from xtquant import xtdata, trader` | ❌ 不可用且**已禁用**（见 §3.3），不要再尝试 |

- 客户端：`D:\QMT\bin.x64\XtItClient.exe`（**极简版**）。仓库有符号链接 `qmt_readonly -> /d/QMT`。
- 仓库内策略单一事实源：`core/qmt/WBO.py`。`init()` 打 banner `[StockAnalysis][WBO_BUILD] vYYYYMMDDx`，日志里没有 = 跑的是旧代码。
- **部署方式（2026-12-13 用户实测确认）：直接覆盖 `D://QMT//python//WBO.py` 即可，不用在 QMT 编辑器里粘贴。**
  QMT 编辑器「加密保存」会把文件写成单行 base64 密文，往那里面粘贴中文会乱码；
  直接写明文反而正常，重新加载策略后日志出现 `[WBO_BUILD] v…` 即生效。
  覆盖前先备份密文（本次备份在 `tmp/qmt_WBO_encrypted_backup_20261213.py`），万一 QMT 不认再放回。
- **WBO 是下单执行器 + 数据导出器，不是选股策略**（选股在 PC 侧 XML DAG）。
- ⚠ 策略内 **禁用** `get_market_data_ex`（该 QMT build 的 `field_list=` 有 bug，`WBO.py:114`）；只能用 `get_market_data2`。
- ⚠ 外部 `xtquant` / `xtdata` **不要再用**（极简版无 xtquant 服务，实测恒报「无法连接xtquant服务」）；历史/分钟 K 线走内置 `download_history_data`（§3.3）或本地 DAT（§3.2）。

## 2. 桥接文件地图（`data/qmt_bridge/`）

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

完整表见 `docs/architecture/exeqmt_bridge_architecture.md:8-34`。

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
- 补下载：在 QMT 策略内调用全局函数 `download_history_data(code, period, start, end)`（或批量 `download_history_data2(codes, period, start, end)`）把数据落到本地，再 `get_market_data2` 读取；周期 `1m/5m/15m/30m/1h/1d/1w/1mon`，无原生 `120m`（由 1h 两根合成）。**这是 QMT 自带 API，不是外部 xtquant**。
- `subscribe=True` 占用订阅名额且**无法单独释放**，上限 500 只；`get_full_tick` 零订阅但只有最新值。
- `init()` 里不能取实时数据，放 `after_init`/`handlebar`；`handlebar` 依赖主图（本项目主图 `SH000300`）。
- 周期选「日线」时盘中一根 K 只触发一次 handlebar，实时轮询要用 1 分钟或分笔（实测 1m 约 4s）。

### 3.2 QMT 本地 DAT（不依赖任何服务，补历史首选）
路径：`D:\QMT\datadir\{SH|SZ}\{周期}\{6位代码}.DAT`。周期目录实测（2026-12-21）：
- `86400` = 日线（SH 2608 / SZ 547 个文件；`qmt_dat_import.py` 已解析，401/401 收盘与 kline_store 吻合）；
- `300` = 5 分钟（SH 2585 / SZ 16）；
- `60` = 1 分钟（SH 2581 / SZ 62）；
- `0` = 分笔 tick（SH 2582 / SZ 1）。
本地分钟 DAT 只保留最近一段时间（实测 SH 000001 的 60 目录 3992 根 ≈ 2026-11-19~12-18；300 目录仅 60 根），**不能当多年 1h 回测源**；长历史必须用 §3.3 的内置 `download_history_data` 或 QMT 客户端「数据管理 → 历史数据下载」。
格式（`smalltools/qmt/qmt_dat_import.py` 已解析日线；分钟目录同构，时间戳为 epoch 秒）：
- 8 字节头 + **定长 64 字节/记录**；
- `<5i` = `[t, open, high, low, close]`，OHLC 整数 ×0.001 元；分钟线 `t` 为 epoch 秒，日线 `t` 为交易日 00:00 epoch 秒；
- 成交量 = 记录内 `off+24` 的 int（股）；
- 日线日期 = `1970-01-02 + t/86400` 天；
- 过滤 `close<=0 / volume<=0 / 日期>今天 / |日涨跌|>21%`。

```bash
python smalltools/qmt/qmt_dat_import.py --probe 600127        # 探单只根数/范围
python smalltools/qmt/qmt_dat_import.py --all                 # dry-run 看能补多少
python smalltools/qmt/qmt_dat_import.py --all --apply         # 补进 data/kline_store.json（先备份！）
python smalltools/qmt/qmt_dat_import.py --codes 300024 --apply --force
```
- 默认只补 kline_store 缺失的**更早**日期，`--force` 覆盖已有。
- 实测 2026-11-29：188 只可补；金健米业 sh600127 402→6788 根（1998 起）；机器人 sz300024 DAT 仅 1 天未补到。
- ⚠ `--apply` 前务必 `cp data/kline_store.json data/kline_store.json.bak_<date>`。

### 3.3 历史/分钟 K 线下载：只用 QMT 内置 API（禁用外部 xtquant/xtdata）

**硬规则（2026-12-21 用户口径）**：外部 `xtquant` / `xtdata`（独立 Python 进程直连、`xtdata.download_history_data`、`xtdata.get_market_data_ex`、`XtMiniQmt.exe` 58610 服务）**用不了，也不要再尝试**。后续任何新脚本/skill/排查都不得再走外部 xtquant；极简版只跑 `XtItClient.exe`，客户端 + 内置策略已足够。

QMT 策略运行环境自带全局函数（源码见 `D:\QMT\bin.x64\Lib\site-packages\xtquant\qmttools\functions.py`，`_PyContextInfo.py` 的提示也明确写「配合 download_history_data 补充昨日以前的历史数据」）：

```python
# 在 QMT 内置策略（WBO.py）里直接调用全局函数，不是 import xtquant：
download_history_data(stock_code, period, start_time='', end_time='', incrementally=None)
download_history_data2(stock_list, period, start_time='', end_time='', callback=None)
# 下载后再用 ContextInfo.context.get_market_data2 读本地：
ctx.get_market_data2(fields, [code], '1h', start, end, -1, 'none', False, True)
```

- 周期：`1m / 5m / 15m / 30m / 1h / 1d / 1w / 1mon`（无原生 `120m`，由 1h 合成）；`etfiopv1d/etfiopv1m` 另属 IOPV。
- 现有周期历史链路：`python smalltools/qmt/qmt_period_history.py --request --codes ... --period 1h --start 20240101` → 写 `period_history_request.json` → WBO `_fetch_period_history()` 调 `get_market_data2` → `period_history_export.json`。**若请求的周期本地未下载，需先在 `_fetch_period_history` 里调全局 `download_history_data(_c, _period, _start, _end)` 再取数**（`subscribe_quote` 只能补实时订阅，不能补历史）。
- 本地已有数据直接读 `D:\QMT\datadir\...`（§3.2），但本地分钟只覆盖最近 1 个月左右，长历史必须靠内置下载。
- 废弃/仅历史参考：`smalltools/qmt/qmt_import.py`、`core/broker_api/{qmt,qmt_quote,xtquant_full,l2}.py` 属外部 xtquant 路径，**不要再运行/扩展**；不要为了取数去开 miniqmt。

## 4. 历史不全的解锁流程（QMT_HIST 卡 140/830）

**根因**：极简版策略内 `get_market_data2(fill_data=True)` 只能读本地已下载数据；830 只请求里只有 140 只本地有数据，创业板/科创票多为未订阅/未下载 → 返回空。

处理顺序：
1. `python smalltools/qmt/qmt_status.py` 看版本 banner / `done` / `skipped`。
2. `python smalltools/qmt/qmt_history_sync.py --status` 看导出进度。
3. **补数据**：`--all --apply` 从 DAT 补（§3.2）；补不到的票（DAT 只有几字节）必须在 QMT 客户端「数据管理」手动下载沪深日线。
4. 全池回测不要等 QMT：`DATA_SOURCE=OFFLINE python ...` 直接用 839 只离线库（§7）。
5. 请求文件卡死时 `qmt/qmt_history_sync.py --request` 重新生成 830 只全池请求；`--promote` 在 QMT 全池完成后把 qmt_kline_store 转正为默认源。

## 5. 脚本路由表（20 个 `qmt_*.py`，按场景选）

**状态 / 诊断**
- `qmt/qmt_status.py`：全景状态**第一命令**，`--json`。
- `qmt/qmt_preflight.py`：开盘前 6 项预检（桥接文件/心跳/密钥/闸/残留单/选股）。
- `qmt/qmt_probe.py` / `qmt_history_probe.py`：对比本地 store 与桥接 K 线根数/起点。

**数据同步**
- `qmt/qmt_store_sync.py`：当日根 → `kline_store.json`（占位根过滤 + 5 分钟新鲜度 + 文件锁）。
- `qmt/qmt_history_sync.py`：`--request / --status / --promote`，全历史请求管理。
- `qmt_dat_import.py`：DAT 补历史（§3.2）。
- `qmt_request.py`：`sh600103` 单票即时请求 / `--list` / `--clear`。
- `qmt/qmt_pool_export.py`：导出股池，`--include-midcap / --include-all`；历史导出期强制全板订阅。
- `qmt/qmt_minute_sync.py`：`--request [limit] [start] [end]` / `--check`，1m 历史。
- `qmt/qmt_snapshot.py`：`last_of / is_fresh / index_line`，指数闸门用。
- `qmt/qmt_data_source.py`：`bars/source/is_fresh/minute_bars` 统一分流，QMT 档断链返回空绝不回退。

**交易闭环**
- `qmt/qmt_inner_config.py`：配置 + orders/fills/cancel 读写 + `live_token()` HMAC 签发 + 心跳；`--set k=v`。
- `qmt/qmt_fills_apply.py`：fills DEAL → `qmt_live` 事实源 → 推 APK；`--dry / --selftest`。
- `qmt/qmt_live.py`：`--sync / --merge / --show / --selftest` 真实持仓。
- `qmt/qmt_sim_positions.py --rebuild`、`qmt/qmt_sim_to_view.py`、`qmt/qmt_sim_audit.py`：模拟台账三源对账。
- `qmt/qmt_demo_flow.py --wait 2`：选股→挂单→撤单全流程演练；真闸开时 fail-closed 拒绝。
- `qmt/qmt_force_select.py`（2026-12-06）：**强制选择 + 模拟盘链路自检**。无参数=心跳/订单/成交/模拟持仓/竞价快照一屏诊断；
  `--source AUTO|QMT|OFFLINE` 落盘数据源档位；`--leaders` 下发竞价票池请求并出 9:25 龙头榜；
  `--push` 绕开非交易时段/非当日推送两闸写模拟单；`--all` / `--preview` / `--dry` / `--clear`。
  exe 运维页「QMT 强制选择」子页同命令。

**外部 xtquant（已废弃，禁止再用）**：`qmt/qmt_import.py`、`core/broker_api/{qmt,qmt_quote,xtquant_full,l2}.py`（§3.3）。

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
| `QMT` | `data/qmt_bridge/qmt_kline_store.json` | 只读 `kline_export.json` | **fail-closed**：文件不存在抛 `FileNotFoundError`，不新鲜抛 `RuntimeError`，绝不回退 |
| `OFFLINE` | `data/kline_store.json` | 本地 | 回测/周末例外 |
| `AUTO` | `data/kline_store.json` | QMT 新鲜优先，否则本地 | 静默回退 |

- `QMT_WEEKEND_BACKUP=1`：仅当 `DATA_SOURCE=QMT` 且 qmt_kline_store 不存在时回退离线库；**生产守护不设**（仍 fail-closed）。`qmt/qmt_status.py` 会标注 weekend_backup 防误判 QMT 在线。
- `save_store()` 在 QMT 档**禁止写回**（保护 QMT 独占写）；维护脚本必须用 `OFFLINE`。
- 全池历史回测一律 `DATA_SOURCE=OFFLINE`。

## 8. 已知坑速查

| 现象 | 根因 | 处理 |
|---|---|---|
| QMT_HIST 卡 140/830 | 极简版只读本地已下载数据 | §4：DAT 补 + 客户端数据管理下载 |
| xtdata 连不上 / 想用 xtquant | 只跑 XtItClient，无 miniqmt 服务 | **禁止再试**；用内置 `download_history_data` + `get_market_data2` 或本地 DAT（§3.3/§3.2） |
| 创业板/科创拉不到 | 只返回已订阅票历史；pool 默认仅主板 | 历史导出期强制全板订阅 / `--include-all` |
| DAT 只有 1 天 | 本地未下载该票 | 客户端数据管理补下载；否则用新浪/腾讯兜底 |
| 心跳过期全 BLOCKED | 30s TTL，PC 守护停 | 保持守护；查 `live_heartbeat.json` 的 ts |
| 导出全 `No such file or directory: ...data\_qmt_bridge\*.tmp` | 12-04 目录治理改成 `data/qmt_bridge`，QMT 里跑的旧 WBO 仍写旧目录 | §10：目录联接 + 粘贴新版 WBO 重编译 |
| 竞价龙头拿不到 QMT 源 | 旧 WBO 没有 `_export_auction` | §10：重编译后 09:15~09:25 或 `force` 请求导出 |
| 非交易时段 OHLC 全等/volume=0 | QMT 占位根 | 导出端双层过滤 + `qmt_store_sync` 不写回 |
| frozen exe 路径错 | `__file__` 指向 `_MEIPASS` | `STOCKANALYSIS_ROOT` / 多盘符候选定位 |
| 周期选日线盘中不动 | 回测模式一根 K 一次 handlebar | 选 1 分钟或分笔 |

## 9. 自检命令（可直接复制）

```bash
python smalltools/qmt/qmt_status.py                    # 全景状态
python smalltools/qmt/qmt_preflight.py                 # 开闸前预检
python smalltools/qmt/qmt_history_sync.py --status     # 历史进度
python smalltools/qmt/qmt_dat_import.py --all --apply  # DAT 补历史（先备份）
python smalltools/qmt/qmt_probe.py                     # K线导出探针
python smalltools/qmt/qmt_snapshot.py                  # 快照自检
python -u smalltools/qmt/qmt_demo_flow.py --wait 2     # 挂单/撤单演练
python smalltools/qmt/qmt_force_select.py              # 强制选择链路诊断
```

## 10. 强制选择 / 集合竞价 / 桥接路径修复（2026-12-06）

- **桥接目录**：12-04 把 `data/_qmt_bridge/` 统一改名 `data/qmt_bridge/`，PC 侧全改了，
  但 QMT 客户端里跑的旧 `WBO.py` 仍写 `_qmt_bridge` → 每 10s 报
  `KLINE_EXPORT_OUTER_FAIL / POSITIONS_SKIP ... No such file or directory`，
  订单/成交/快照/心跳全停在旧文件。处理二选一（建议都做）：
  1. 建目录联接 `New-Item -ItemType Junction -Path data\_qmt_bridge -Target data\qmt_bridge`
     （该路径已在 `.gitignore`），旧策略**不用重编译**就能立刻写进新目录；
  2. `core/qmt/WBO.py` 的 `_bridge_dir()` 已改「新目录优先、旧目录兜底」+ banner `v20261206a`，
     在 QMT 模型编辑器 Ctrl+A 粘贴重编译（exe 运维页有「复制WBO源码」按钮）。
- **集合竞价 API 落地路径**：QMT 内置策略 `ContextInfo.get_full_tick(codes)`（零订阅、L1 真值+五档）
  → `auction_snapshot.json` → `core/auction_feed.QmtBridgeAuctionSource`（`qmt_l1`，已排进
  `DEFAULT_CHAIN` 首位）→ `screen/auction_leader.score_quotes` 出龙头榜。
  ⚠ 不走 `xtdata`（极简版无 miniqmt 服务）；`get_l2_order/get_l2_transaction` 的撤单率/大单净额
  仍属 `broker_l2`，需 `AUCTION_USE_L2=1` + 券商 L2 权限，别把 L1 快照当 L2 用。
- **强制选择**：`qmt_force_select.py --push` 只绕开「非 09:25~15:05」和「push 非当日」两闸，
  过期候选用 `market.rt_quote` 重取价；**live+token+30s 心跳+HMAC+主板+单笔 3 万** 六道安全闸不绕。
  QMT 模拟盘有票的前提：模型交易界面点「运行」（编辑器点运行不产生委托）+ 守护持续续心跳。
- **数据源档位**：`--source QMT|OFFLINE|AUTO` 写 `data/qmt_bridge/data_source.flag`；
  `core/data_source.py`、`kline/kline_store.py::store_path()`、`AutoQuant/ui/gui/py_runner.py::make_env()`
  三处同读，显式环境变量 `DATA_SOURCE` 优先。QMT 档仍 fail-closed。

## 11. 合约/状态元数据导出（2026-12-06，手册 §13.5）

用户要求「96 个未用 ContextInfo API，看看哪些需要加」→ 新增 23 个（21→44，未用 96→73）：

- `core/qmt/WBO.py::_export_contract_meta()`：600s 节流、默认 `pool_export.json` 前 40 只、
  PC 可用 `data/qmt_bridge/meta_request.json` 指定票池 → `contract_meta.json`（QMT 独占写）。
  逐票 12 项（合约详情/ST 历史/停牌/上市日/证券类型/名称/流通市值/总股本/昨收/昨量/
  除权因子/财务）+ 批量 5 项（换手率/股东户数/十大流通股东/龙虎榜/北向）+ 全局 6 项
  （板块成分/行业/指数权重/指数历史/订阅数/板块信息）。
- **全 fail-soft**：`_ci_call` 吞掉所有异常，`api_ok` / `api_fail` 记录每个接口在此 build 上
  是否真的可用。QMT 模型交易必须重新粘贴 WBO 重编译，banner = `v20261207a`，日志看 `META_EXPORT`。
- PC 消费端（唯一）：`python smalltools/qmt/qmt_contract_meta.py --check`（新鲜度 + API 可用性 +
  ST/停牌/次新风险票）；`--json` / `--request-codes 600895.SH --limit 40` / `--clear-request`。
- `qmt_status.py` 关键字表已加 `META_EXPORT`；exe 运维页「终端命令」下拉里有对应命令。
- ⚠ 只是**数据导出**，未改任何选股打分口径；要把 ST/次新/停牌真正接成竞价硬闸，
  必须先做 A/B 并双端镜像，不要直接切生产。

## 12. 全量 API / 可转债 / 独立数据策略 + 日志排查（2026-12-06）

- 用户「未用高价值 API 全部用上」→ `core/qmt/WBO_Meta.py`：`API_PROBES` 111 条
  （`ContextInfo` 46 / `xtdata` 52 / `xttrader` 8 / QMT 全局 4，名字逐一对齐三份 SDK 源码），
  实调 108 条、3 条写副作用只登记。结果 `data/qmt_bridge/meta_full_export.json`
  的 `api_ok / api_fail / api_stub / skipped_invoked` —— **探测覆盖 ≠ 接口可用**，
  极简版没开 miniqmt 时 `xtdata` / `xttrader` 大多 `missing` 或 `err`。
- **第二个策略模型**：`WBO.py` = 唯一下单实例；`WBO_Meta.py` = 600s 纯数据实例，
  不碰 `orders/fills/heartbeat/passorder`，避免把 70~140s 的轮询继续拖长。
  部署：exe「QMT 强制选择」→「复制WBO_Meta源码」→ QMT 新建第二个模型 → 运行。
- **可转债 T+0**：`cb_export.json` 导合约 / 转股价 / 赎回 / 回售 / 余额 + tick；沪深可转债
  确实 T+0、无涨跌幅但有 20% / 30% 临停。**当前不下单**（`trade_gate.enabled=False`），
  六条硬约束见 `WBO_Meta.py::TRADE_BLOCKERS`；要开须先立账号 / 风控 / 双端口径 + A/B。
- PC 消费：`python smalltools/qmt/qmt_contract_meta.py --full`（或 `--cb` /
  `--cb-codes 113050.SH 123138.SZ`）；`qmt_status.py` 与 `qmt_force_select.py`
  已加 `META_FULL_EXPORT / CB_EXPORT / WBO_META_BUILD` 计数。
- **「运行策略没有 log」**：策略 `print` 只在 `D:\QMT\userdata\log\XtClient_FormulaOutput_*.log`，
  `XtClient_Formula_*.log` 只是订阅 / 调度。14:12:15 那条是 `user click btn stop`
  （`_00030033` 启动后 8 秒被手动停），不是崩溃；当前实例 `_00030046` 一直有 `META_EXPORT`。
  `qmt_force_select.py` 无参数状态现在显示 print 日志路径、doRun/doStop 配对后的活跃 reqid、
  最近 print reqid 与手动停止时间。⚠ 编辑器实例 + 模型交易实例会抢 `orders.json`，
  只在「模型交易」保留唯一一个 WBO。

## 13. 僵死实例清理 / 模型周期 / WBO_Meta 驱动修复（2026-12-06）

| 现象 | 直接用 |
|---|---|
| 模型交易里 UI 停不掉的僵死 reqid | `python smalltools/qmt/qmt_instance_ctl.py --status` → `--restart --apply --wait 90` |
| 两个模型周期怎么设 / 启动慢 | `python smalltools/qmt/qmt_instance_ctl.py --show-period` → `--set-period WBO_Meta 1d` |
| WBO_Meta 在跑但 `META_FULL_EXPORT=0` | 重粘贴 `core/qmt/WBO_Meta.py` banner `v20261207a` |

- **清理通道**：SDK 没有「PC 侧停止运行中策略」接口，QMT 的 `.py` 是客户端加密公式 →
  唯一不依赖 UI 的办法是重启 `XtItClient.exe`（`startupAutorun="1"` 自动各起一个干净
  WBO / WBO_Meta）。脚本默认只读；`--restart/--stop-only/--set-period` 都是 dry-run，
  `--apply` 才动进程；交易日 09:15~15:05 拒绝执行（除非 `--force`）。
  ⚠ 进程控制在 IDE 沙箱会拦（exit=5），`--apply` 必须在**系统终端**跑；
  exe「QMT 强制选择 → ⑦ 实例运维与周期」的执行项只复制到剪贴板。
- **周期口径**：配置在 `D:\QMT\config\indexUserConfig.xml` 的 `peroid`（秒），
  实测 `60` → `doRun m_period=60000`(ms)。`WBO` = 唯一下单实例，**必须 1 分钟**
  （30s 心跳 TTL + orders 轮询，日线会全 BLOCKED）；`WBO_Meta` = 纯数据实例，
  **改日线 86400s 最省**（启动装载 34945 根 1m K → 约 5300 根日 K）。
  历史起始 `m_startTime=1104768000000`(2005-01-04) 属 QMT 运行态配置、运行时被独占锁，
  要缩短在「模型交易 → 模型设置 → 起始时间」改；改周期与缩短起始**二选一即可**。
  `--set-period --apply` 走「停 → 备份 → 只改 peroid → 启 → 等 banner → 核对 m_period」。
- **真 bug（务必重粘贴）**：QMT 模拟模式 `run_time` 定时器不触发（手册 §8.6）。
  主 `WBO.py` 靠 `handlebar → resonance_poll` 才正常；旧 `WBO_Meta.handlebar` 直接
  `return` → `PyTimer init ... Func = meta_poll` 注册成功却零执行，
  `meta_full_export.json` / `cb_export.json` 永远不生成。
  `v20261206d` = **`init()` 内同步首导出**（banner 出现即写盘）+ handlebar 600s 续跑
  + `[WBO_META][HANDLEBAR]` 心跳；定时器 60s 只作实盘补充。
  二次实测发现第二个独立模型在本机 QMT 连 `handlebar` 都不触发，
  所以 `v20261206c` 的「handlebar 兜底」仍零执行 —— 不要再把首导出只挂在定时器/handlebar 上。
- **误报修正**：`qmt_force_select.py` 把 WBO / WBO_Meta 分开计数，
  「WBO 1 + WBO_Meta 1」属正常，只有 `WBO > 1` 才告警；并新增
  「WBO_Meta 在跑但 META_FULL_EXPORT/CB_EXPORT 都是 0」的根因提示。
- 其余复核漏项：`QMT_HIST` 卡 810/830 `got=0`（按 §4 DAT 补 / 客户端下载）、
  休市心跳过期（开盘推单要 `--keepalive 300`）、`sim_positions.json` 陈旧
  （`qmt_sim_positions.py --rebuild`）、`parse error` 是启动/保存设置噪声不是故障。
  详见 `docs/QMT接入操作手册.md` §13.8。

## 14. 中文日志与 PC 侧模拟自检（2026-12-07）

- `core/qmt/WBO.py` / `core/qmt/WBO_Meta.py` banner 升 **`v20261207a`**：
  所有 `_log` 走 `LOG_CN` / `LOG_CN_META` 映射，输出格式
  `[StockAnalysis][TAG] [中文说明] k=v`，**英文 TAG 保持不变**（`qmt_status.py`
  按 TAG 计数）。WBO.py 初始化日志里被历史编码问题吃掉的中文（曾显示
  `WBO,WBO!WBOQMTWBO[WBO]WBO`）已重写为可读说明。
- 改完这两个文件**必须重新粘贴到 QMT 并重编译**，否则 QMT 里仍跑旧版；
  banner 里出现「中文日志版」即表示已是新版。
- `python smalltools/qmt/qmt_meta_sim.py`：PC 侧用 mock `ContextInfo` 强制跑一遍
  `WBO_Meta.py` 的 init / handlebar / meta_poll，导出到 `output/qmt_meta_sim/`
  （**不覆盖 QMT 独占写的 data/qmt_bridge**），用于验证日志、导出结构与节流。
- ⚠ 实测第二个独立模型的 `handlebar` 只在启动后触发一次，之后不再调用
  （12-07 日志里该实例 print 为 0），与模型周期是 1m 还是日线**无关**。
  所以 `init()` 首导出是唯一稳定来源；要刷新就在 QMT「模型交易」重新运行该模型，
  或重启客户端让 startupAutorun 自启，不要等「明天」。

## 15. 按需分时下载 / ST 总闸 / 成交恢复 / 桥接自检（2026-12-27）

### 15.1 如何运行 QMT 下载分时数据（用户描述或个股代码）

单一入口 `smalltools/qmt/qmt_minute_backfill.py`，走 QMT 文件桥请求队列
（`minute_history_request.json` → WBO `_fetch_minute_history` 内置下载 → `minute_export.json`
→ `data/minute_history/YYYYMMDD.json`），**不是外部 xtquant**。

```bash
# 先看备选池覆盖状态（哪些已下载/缺哪些）
python smalltools/qmt/qmt_minute_backfill.py --pool-status

# 指定个股（逗号/空格/换行均可，支持 6 位码与 sh/sz/bj 前缀）
python smalltools/qmt/qmt_minute_backfill.py --codes "588170,002475"

# 自然语言描述：识别个股代码 + 来源 + 日期（今天/昨天/YYYYMMDD）
python smalltools/qmt/qmt_minute_backfill.py --text "帮忙下载今天 雷达top10 的分时数据"
python smalltools/qmt/qmt_minute_backfill.py --text "帮忙下载今天竞价龙头的分时数据" --dry

# 备选池全量补数 / 只下缺的
python smalltools/qmt/qmt_minute_backfill.py --pool --pool-only
```

- 来源解析：`雷达/top10` → `data/radar_top10_hist.jsonl` 最新或指定日 top10；
  `竞价龙头` → `data/auction_leaders/YYYY-MM-DD.jsonl` 按 `score` 降序取前 10（**不是全量 50 行快照**，且排除 `leaders_history.jsonl`）；
  另支持 高息 / 持仓 / 备选池 / 强势股 / 涨停回调 / 热门 / 全池。
- `--dry` 只打印解析结果（`codes`/`sources`/`day_hint`），不写请求队列，先 dry 再实跑。
- exe 命令表「做T复现 → 备选池分时图下载（可输入个股/描述）」把用户输入作为 `{args}` 传给 `--text`；
  留空默认「备选池」。命令中心同样支持条件搜索定位该命令。
- QMT 客户端手工补历史（内置下载 API 之外）：数据管理 → 历史数据下载；
  若 UI 找不到，用命令表搜索「历史数据下载」或在 WBO 内调 `download_history_data`（§3.3）。

### 15.2 ST 总闸（备选池与分时队列一律不过 ST）

- 唯一判定：`tools.name_filter.is_excluded_code()`；`pool_codes()` / `priority_pool()` /
  `request_codes()` 全部经此闸，ST 不进下载队列、不进备选池、不进选股。
- 清理历史残留：`python smalltools/qmt/qmt_minute_backfill.py --purge-st`
  （从 `data/minute_history/*.json`、state、request 删除 ST；实测清掉 600079/600265/300716）。

### 15.3 「真实成交 无记录」根因与恢复

- 根因：`WBO._export_deals()` 调 `get_trade_detail_data(ACCOUNT_ID,'stock','deal')` **只返回当日成交**，
  次日 `n=0` 覆盖 `deals_export.json`（12-25 `n=8` 含 588170，12-27 `n=0`）；
  `fills.json` 500 条环形又被 488 条 `CANCEL_FAILED` 冲掉 DEAL。
- 已落地：`core/qmt/WBO.py::_export_deals()` 在 rows 非空时按
  `(code,time,price,qty,side,order_id,remark)` 去重累积 `deals_history.json`（滚动 2000 条，日志 `[DEALS_HISTORY]`）；
  `AutoQuant/ui/gui/qmt_data_tab.py` 当日为空自动回退显示历史成交。
- **部署与重载（必须两步）**：
  1. 复制 `core/qmt/WBO.py` → `D:/QMT/python/WBO.py`（直接覆盖明文，覆盖前备份旧文件）；
  2. 在 QMT「模型交易」**重新运行/重载 WBO**，确认 `D:/QMT/userdata/log/XtClient_FormulaOutput_*.log`
     出现 `[DEALS_HISTORY]` 与 `[WBO_BUILD]`。仅覆盖磁盘文件不会改变已在内存中运行的策略。
- 恢复旧成交：`python smalltools/qmt/qmt_deals_recover.py [--dry]`
  从 `D:/QMT/userdata/users/<account>/XtTradeData/*.ldb` 的「账号[..] 限价买入/卖出成交 名称(代码) 价格元*数量份」
  日志还原（含 HH:MM:SS 与 Unix 秒戳），去重合并进 `deals_history.json`。
  已恢复 12-25 的 8 笔 588170（含 14:29:58 卖 0.714×23500），与日志 `n=8` 精确对应。手册 §267。

### 15.4 下单/撤单/成交导出全链路隔离模拟

```bash
python smalltools/qmt/qmt_bridge_flow_sim.py
```

- 在 `output/qmt_bridge_sim_root/data/qmt_bridge` 隔离跑：
  `build_order → submit_sell/buy_orders → B|/S| remark → WBO.resonance_poll → passorder(op=23/24)`
  → `SENT/DEAL → _export_deals / deals_history → submit_cancels → process_cancels → orders_export`，**13/13 通过**。
- ⚠ `_export_deals` 有 60 秒节流（`ContextInfo._last_deal`），模拟跨日连续调用前需 `ctx._last_deal = 0`；
  这是模拟侧重置，不是生产逻辑问题。

### 15.5 守护重启与沙箱限制

```bash
python smalltools/daemon/daemon_ctl.py status
python smalltools/daemon/daemon_ctl.py restart qmt_heartbeat
python smalltools/daemon/daemon_ctl.py restart watchdog
```

- 改了守护加载的代码后 `status` 会提示「代码陈旧」，需 restart 才生效。
- 2026-12-28 根治：新增 `daemon/daemon_shim.py` 协作式监督进程，`start_one` 经 shim 派生守护，
  `stop_one` 先写 `run/stop/stop_<tag>.flag` 让 shim 只终止自己派生的子进程（不调用 taskkill），
  沙箱内 `restart` 已实测成功；旧守护需在 shim 上线后再手动 restart 一次纳入监督。
- 沙箱内 `taskkill` 仍会被拒（`rc=255 Access is denied`），遇到旧进程停止失败请在**系统终端**执行。

### 15.6 一年 1m 历史定向补数（`download=true`）与导出设置默认路径

**补某只票一年 1m（QMT 内置下载 → 本地 DAT → minute_history）**：
```python
# 写 data/qmt_bridge/minute_history_request.json（status=pending, download=true）
{"status":"pending","codes":["002123.SZ"],"start":"20251225","end":"20261228",
 "limit":1,"period":"1m","download":true}
```
- WBO `_fetch_minute_history` 调内置 `download_history_data` 把 1m 写进 `D:/QMT/datadir/SZ/60/<code>.DAT`；
  `_fetch_minute_history` 的 `n_days` 可能为 0（极简版区间 `get_market_data2` 返回空），但 DAT 已落全量，
  随后执行 `python smalltools/qmt/qmt_minute_dat_import.py --codes 002123` 导入 `data/minute_history/`。
- 实测 002123 DAT 15KB→3.72MB，导入 242 日 / 57828 根；588170 已有 245 日 / 58889 根。

**QMT 导出设置默认路径（别混）**：
- `系统设置 → 导出设置` 默认导出目录 = `D:\QMT\export_data`（Stock/Credit/SGT/StockOption/HGT 子目录），
  例如 `D:\QMT\export_data\SGT\PositionStatics.csv`。
- `D:\QMT\datadir\{SH,SZ}\{86400,60,300}\*.DAT` 是 QMT 内部行情库，「数据管理 → 历史数据下载」自动写这里，
  与导出设置无关；StockAnalysis 的 `qmt_dat_import.py` / `qmt_minute_dat_import.py` 只读 datadir。
- 若误把 `ExportSetting` 默认路径改成工作区 `qmt_export`，配置在
  `D:/QMT/userdata/users/<acct>/Config.xml` 的 `<ExportSetting>`（`path_*` 全被填充 + `is_defaultpath="1"`），
  按全局模板 `D:/QMT/config/xtuserconfig.xml` 纯字节级清空 `path_*` / `defaultexportpath` 并置 `is_defaultpath="0"` 恢复默认，
  改前备份 `Config.xml.export_bak_*`；QMT 运行中需重启 QMT 让内存配置同步。
