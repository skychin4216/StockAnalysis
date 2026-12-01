# 架构重构方案草案（2026-12-01，第二轮修订）

> 三条主线：①交易开关重构；②`smalltools/` 分类；③`data/kline_store.json` 分片与内存评估。
> 本文件是方案与口径，未批量移动文件、未改交易链路。盘点产物：
> `data/_stats/smalltools_classify_20261201.json`（五类）、`data/_stats/smalltools_classify_v2_20261201.json`（二级）。

## 〇、概念先厘清：通道 / 真模拟 / 闸（当前代码把三者搅在一起）

| 层 | 含义 | 现状 |
|---|---|---|
| **通道** | 订单怎么到券商 | ① xtquant 直连（import SDK，**我们不用**）；② **文件桥接**：PC 写 `orders.json`，QMT 内置 `WBO.py` 每 10s 轮询后 `passorder` 发出。文件桥接只是通道，**本身不分真/模拟**。 |
| **真/模拟** | 这笔单是不是真钱 | 由 QMT 客户端登录的账号类型 + 是否停在模拟模式决定，**不由桥接文件决定**。 |
| **闸** | 我们自己的 fail-closed 保险 | 决定"哪一类策略允不允许出单"；任一闸不过 → 回落 paper/不写单。 |

> 纠正：`auto_trade_tab.py:976` 弹窗写"安装 xtquant + QMT 登录"是**错的**——我们走文件桥接，不需要 xtquant；切 qmt 通道只需 QMT 客户端已登录 + 总闸/对应子闸开。

## 一、交易开关重构

### 1.1 现状 5 个子闸职责（结合实际调用点核实）

| 现子闸 | 用途 | 实际接入点 |
|---|---|---|
| `LIVE_STOCK` | 三周期选股自动买入（短/中/长） | `core/algorithms/auto_trader.py:171` `should_live("stock", period=)` 已接 |
| `LIVE_FUND` | 基金/ETF 量化下单 | 预留，当前无调用点 |
| `LIVE_RESONANCE` | 共振信号买卖 | 文件桥接 `_qmt_inner_config.live_token()` 已接 |
| `LIVE_DIVIDEND` | 高息股 | 预留，无调用点 |
| `LIVE_DIP` | 抄底/事件 | 预留，无调用点 |

实际全仓只有两处 `should_live` 调用：`auto_trader`（stock+周期）、桥接 `live_token`（resonance）。

### 1.2 目标口径（按 2026-12-01 用户口径）

- **保留总闸 `TRADE_LIVE` + 现状 5 子闸的 fail-closed 设计**（stock/fund/resonance/dividend/dip）；底层约 20 处直读环境变量的兜底不动，变量名不删不改。
- **移除 `QMT_SIM_BRIDGE` 这个独立"模拟桥闸"开关**：文件桥接只是通道，**通道不标模拟、不作为一个开关**。
- 真/模拟不由本地开关判定：改由 QMT 客户端当前登录的账号类型 / 是否模拟模式决定；`sim` 标记从桥接配置或账号状态读取，不再靠 `QMT_SIM_BRIDGE` 环境变量/文件键放行。
- 弹窗/文案纠正：不再说"文件桥接=模拟盘""需装 xtquant"；切 qmt 通道只需客户端已登录 + 总闸/对应子闸开。

### 1.3 改造清单（落地时）
1. `_live_trade_switch.py`：5 子闸结构保留；删除 `ENV_QMT_SIM_BRIDGE` 开关读取与 `QMT_SIM_BRIDGE` 白名单；`should_live` 仍 = 总闸 AND 子闸。
2. `_qmt_inner_config.live_token()` / `write_orders()`：去掉 `sim_mode = (not ok) AND QMT_SIM_BRIDGE` 本地开关判定；sim 标记改读账号/客户端模式；闸关闭仍写撤单心跳 fail-closed。
3. GUI `resonance_trade_tab.py`：去掉"开启/关闭 QMT 模拟桥接"独立按钮组；勾选区保持总闸 + 5 子闸（或按实际接入收敛展示）；保留紧急停手。
4. GUI `auto_trade_tab.py:969 _switch_gateway()`：去掉 xtquant 要求文案；qmt 通道校验改为"客户端登录 + 闸开"。
5. 清理 `data/_live_trade_flags.json` 中遗留的 `QMT_SIM_BRIDGE` 键；不动 `core/broker_api`、`core/trading` 内 20 处 `TRADE_LIVE` 直读。

### 1.4 待决
- sim 标记在没有客户端模式回读接口时，过渡期从哪里取（配置项 `sim_mode` 手动标注，还是桥接账号类型推断）。
- 5 子闸中 `dividend/dip` 无调用点，是否在 UI 隐藏预留闸。

## 二、smalltools 目录分组（二级）

### 2.1 依赖解耦结论（真实 import 图，非文件名猜测）
- 内部依赖边共 **1660**；按文件名粗分组时跨组占 70%，但其中 **1103 条是业务组 → common 的单向依赖**（tools→common 648、backtest→common 420、period→common 19、fund→common 16）。
- **业务组之间横向边仅 16 条**（backtest↔tools 8+8，其余各组间 0~1）。即现状耦合本就集中在"业务依赖公共"，没有形成业务组网状互引。
- **56 个模块被 ≥3 个组引用**，必须留公共层，否则会制造跨组关联（Top：`_kline_store` 5 组、`backtest_guangmo`/`_full_cycle_backtest`/`_market_env`/`_dividend_watch` 4 组…）。
- 现状误归类：部分高出度业务/守护模块被文件名规则放进了 common（`_publish_candidates` 出度 68、`_resonance_executor` 27、`_daily_intel` 20…），形成 common→业务 38 条反向边，分层后应挪出。

### 2.2 目标：三层单向依赖（业务组只依赖公共层，组间不互引）
```
smalltools/
  common/            # 基础设施层：高入度、被多组共享；只依赖标准库/自身，不反向依赖业务
    store/ config/ indicators/ mapping/ market_env/ table/
  strategy/          # 业务层：高出度，单向 import common，不 import 其它业务组
    period/  short/ mid/ long/ shared/
    backtest/ generic/ ablation/ grid_fit/ accuracy/
    fund/ etf/ dividend/
    tools/ pool/ intel/ publish/ snapshot/ fundflow/ trade_t/
  (leaf/)            # 零入度独立脚本（513 个），可按职责散入上述组或单列
```
- 分组判据用依赖方向：**入度高 → common**；**出度高 → strategy 业务**；**零入度 → 叶子工具**。
- 解耦验收：① 业务组源码不 import 其它业务组（横向边清零，残留 16 条逐个归并或抽公共）；② common 不反向 import strategy（无环）；③ 改任一业务组不牵动其它业务组。

### 2.3 说明与风险
- 文件名规则只能自动分出约三分之一；`misc`（common 131 + tools 325 + backtest generic 172）需二轮按依赖 + 职责归。
- 兼容策略（不改 1660 处裸名 import）：入口把各子目录加入 `sys.path`；内部模块 path 注入改为"自身目录 + smalltools 根"；先搬零入度叶子，公共核心最后动。
- 风险：1660 处裸名跨目录解析；619 处 path 注入统一；PyInstaller 收集路径覆盖子目录；守护脚本 `ROOT=dirname(HERE)` 在子目录下复核。

### 2.4 待决
- B1 物理分组 + 扁平 path 兼容（推荐）／B2 只出清单不搬／B3 彻底包化重写 import。
- 叶子脚本（513 零入度）单列 `leaf/`，还是散入对应业务组。
- misc 二轮归类：人工逐文件，还是按入度/被调用关系再聚。

## 三、K 线存储与内存

### 3.1 内存实测（2026-12-01，Python tracemalloc）
- 全量加载峰值 **≈ 1.33 GB**：852 只 / 272.9 万根，平均每票 3202 根；每根 `snaps` 是 8 字段 dict（date/open/close/high/low/volume/changePct/turnover）。
- 源 JSON 394MB，pklcache 250MB。
- 现有优化：进程内 memo 复用 + pklcache 快路径（解析 ~11s vs JSON 26~39s）+ 清洗 memo；**但内存对象本身不省**。

### 3.2 关键结论：分片落盘 ≠ 降运行内存
- 分片（按板块/前缀/年）主要解决：磁盘碎片、单文件过大、增量更新与备份、按板块取数便利。
- 全量回测仍要把所有分片合并加载，**运行内存基本不变**；要降内存需另做：
  1. **懒加载/按需取片**：只加载当前策略用到的板块/周期票（改 442 处调用，或在 `_kline_store.py` 内做按需取数层）。
  2. **列式/紧凑存储**：`snaps` 从 dict 列表改为 numpy 数组或列式 list，内存预计降 60~80%（要改消费端取值口径，回归风险高）。
  3. 长驻进程（守护/GUI）内存压力最大；一次性回测脚本跑完即释放。

### 3.3 分片维度（待决）
- C1 板块大类分片（推荐，单片全历史连续；383 只无行业靠映射补，补不上进 misc）。
- C2 市场前缀 sh/sz/bj 分 3 片。
- C3 按年分片（破坏单票连续性，不推荐）。
- C4 本轮暂不拆主 store，仅归置 `_qmt_bridge/` 快照。

### 3.4 前置与基线
- 拆分/列式改造前先备份 `kline_store.json` + pklcache；以现有中线基线（n45 / 68.9% / +3.89% / PF2.99）A/B 比对，候选数/收益/回撤无变差才落地。
- QMT 自有快照（`_qmt_bridge/qmt_kline_store.json` 等）不进主 store 分片，保持独占写。

## 四、建议执行顺序
1. ✅ 开关重构（已落地 2026-12-01）：保留 `TRADE_LIVE` + 5 子闸；移除 `QMT_SIM_BRIDGE` 模拟开关，sim 改账号属性 `sim_account`；弹窗去 xtquant 文案；冒烟 + py_compile 通过。
2. 目录分组（暂缓物理搬迁，先备清单）：
   - 迁移依据清单：`data/_stats/smalltools_migration_map.json`（56 个公共核心 / 19 条业务横向边 / 513 个零入度叶子）。
   - **搬迁前置**：先统一 path 注入——在公共层放 path bootstrap，各入口把 `common/period/backtest/fund/tools` 全部加入 `sys.path`；619 处脚本自带 `HERE` 注入改为"自身目录 + smalltools 根 + 子目录"。未完成此步前不搬文件，否则裸名 import 断。
   - **批次**：① 搬 513 个零入度叶子 → ② 抽 56 个公共核心留 common → ③ 消化 19 条业务横向边（归并或抽公共）→ ④ misc 二轮按职责归。每批跑守护/回测导入冒烟。
3. K 线分片 + 内存优化分列：分片解决磁盘；懒加载/列式单独立项评估（分片不降运行内存，实测全量 1.33GB）。

### 4.1 本轮未做物理搬迁的原因
- 仓库 dev 分支已有未提交改动、无干净回退基线；797 文件一次性搬迁难以与现有改动分离回退。
- 物理搬迁前置（path bootstrap 统一）未完成，裸名 import 跨目录解析会断守护/CLI/exe。
- 394MB 主 store 拆分需先备份 + 中线基线 A/B 比对，不宜在一轮内硬切写端。

## 五、data 目录归置与统一 tmp（2026-12-01 盘点）

### 5.1 现状分类（清单：`data/_stats/data_dir_classify_20261201.json`）

| 类别 | 目录数 | 文件 | 体量 | 建议去向 |
|---|---|---|---|---|
| ledger 持久台账 | 7 | 105 | 34.0MB | 留 `data/`（`selection_records`/`apk_picks`/`combo_picks`/`sim_picks`/`t_plans`/`morph`/`_records`） |
| backtest 回测统计基线 | 7 | 465 | 18.9MB | 归 `data/backtest/`（`backtest_accuracy`/`wf_2008`/`cycle`/`stats`/`_stats`/`reports`/`review_history`） |
| review_chart 复盘/选股图表产物 | 4 | 1261 | 667.1MB | 可重建产物，归 `data/review/` 或 tmp 缓存（`review_tables`/`pick_charts`/`charts`/`control_charts`） |
| log 日志 | 3 | 214 | 174.4MB | 拟归统一 `tmp/logs/`（`_logs`/`logs`/`_apk_logs`） |
| cache_temp 缓存/中间态 | 16 | 276 | 20.8MB | 拟归 `tmp/`（`cache`/`_locks`/`_inbox`/`_outbox`/`_processed`/`intraday`/`minute_history`/`_auction*`/`board_peg`/`params` 等） |
| runtime QMT 桥接运行态 | 1 | 24 | 168.4MB | 已 gitignore，留 `data/_qmt_bridge/`，不入库 |

顶层另有 742 个散落文件（449 json / 103 log / 41 txt / 31 png / 30 jsonl / 14 err…），需二轮按归属归集。

### 5.2 统一 tmp 约定
- 仓库根仅设 **一个** `tmp/`（已建，已 gitignore）：放纯可重建的临时日志/缓存/导出，不入库、不进交付。
- **不能直接搬现有日志/缓存目录的原因**：目录名在 30+ 脚本里硬编码为写/读路径（`LOG_DIR`/`RECORD_DIR`/`OUT_DIR`/`LEDGER`/`TABLE_DIR`）。直接移动会导致脚本在原地重建目录，或读不到历史台账。
- **搬迁前置**：① 先把产物路径收口到统一 paths 常量（参照 `AutoQuant/autoquant/paths.py`）；② 批量改引用；③ 每批跑守护/回测导入冒烟；④ 持久台账（ledger）不进 tmp。

### 5.3 QMT 交互文件分布现状
- 运行态桥接：`data/_qmt_bridge/`（已单独，gitignore）。
- 代码层已分目录：`core/qmt/WBO.py`（QMT 内置策略）、`core/broker_api/`（qmt/qmt_quote/xtquant_full/l2）、`core/trading/`（broker_adapter/live_channel/security/instrument）。
- **未归并**：`smalltools/` 内 20+ 个 `_qmt_*.py` 及 `_auto_orders.py`/`_bridge_daemon.py`/`_live_trade_switch.py`/`_trade_gateway.py` 等交易脚本仍扁平散落，随 §二目录分组一并归到 `strategy/trade/`（或 `broker/`）。

### 5.4 AutoQuant/autoquant 包职能
PC 端 exe（PyInstaller 打包）主程序包：84 个 py，顶层 44 个引擎/服务模块 + `gui/` 40 个界面页签。
覆盖 AI 客户端/配置、回测、选股/板块/龙头池、做T引擎、仓位规划、风控、卖出引擎、COS 中继与远程控制、数据服务、宏观管线；`gui/` 为各功能界面。与 `core/`（算法/交易内核）、`smalltools/`（CLI 脚本/守护）并列。

### 5.5 路径收口进度（2026-12-01，第一批）
- **统一常量模块**：`smalltools/_prod_paths.py`（基于 `_data_root`）。集中目录名常量 + 命名目录函数（`records_dir/stats_dir/review_dir/logs_dir/cache_dir/bridge_dir/apk_picks_dir/t_plans_dir/reports_dir/apk_logs_dir`）+ `CATEGORY` 类别映射；`tmp_dir()` 指向仓库唯一 `tmp/`（env `STOCKANALYSIS_TMP_DIR` 可覆盖）。
- **已迁样板**（路径等价已冒烟）：
  - `_daily_intel.py`：`review_tables`→`review_dir()`、`selection_records/engine_live`→`records_dir(...)`。
  - `_apk_picks.py`：`apk_picks`→`apk_picks_dir()`、`review_tables`→`review_dir()`，移除冗余 `REPO_ROOT`。
- **存量迁移判据**：
  - 常驻守护/台账脚本优先迁；回测脚本写 `data/_stats/` 的输出快照本轮保留原样，待目录归集批次再改。
  - 拼接前缀有 `ROOT`（仓库根）与 `DATA`（data_dir()）两种，替换前先核对该脚本根目录解析方式，**不做无差别批量 sed**。
  - AutoQuant 侧后续在 `autoquant/paths.py` 增补同名转发，复用同一目录名口径；本轮未动。
- 扫描明细：`data/_stats/path_hardcode_scan_20261201.json`（目录 → 文件数/引用次数/清单）。
