# `smalltools/` — PC 侧算法与运维总目录

> A 股选股引擎的 PC 端实现：**865 个脚本 / 67 个子目录**，全部按功能分层归位。
> 选股口径的唯一事实源在这里（XML DAG 在 `app/src/main/assets/usecases/`），APK 用 Kotlin 同式镜像。
> 根目录只保留 `publish_candidates.py`（主推送入口）。

- 每个子目录都有 `README.md`（用途 + 文件清单），本文件是总索引。
- 分层与数据流见 [`ARCHITECTURE.md`](ARCHITECTURE.md)。
- 一次性/试验脚本**只允许**放 [`tmp/`](tmp/README.md)。
- `SCRIPTS.md` 是重构前的扁平索引（页面已保留，路径以各目录 README 为准）。

---

## 一、分层总索引

### 1. 入口与守护（改这里等于改生产节奏）

| 目录 | 脚本数 | 职责 |
|---|---|---|
| `publish_candidates.py`（根） | 1 | **主入口**：选股 → 通知 → COS，盘段每 10 分钟一轮 |
| `daemon/` | 5 | `daemon_ctl.py` 状态机 + bridge / market_scan / publish / holdings_flow / responder 五个守护 |
| `ingest/` | 18 | 取数与装库（全池宇宙、增量 K 线、复权、缓存） |
| `kline/` | 11 | 日线/分钟线重建清洗，`kline_store.py` 是全局取数入口 |
| `cloud/` | 10 | COS 上传下载、APK 上行包、远程指令 |

### 2. 选股主干（每日出票走的链路）

| 目录 | 脚本数 | 职责 |
|---|---|---|
| `phase/` | 14 | **四相五层链** A/B/C/D/E 的 PC 单一事实源（`phase_core` / `phase_factors` / 轮次闸门） |
| `screen/` | 43 | 选股池、热度榜、各类闸门（质量/趋势/轮次/大盘）、策略路由 |
| `signals/` | 35 | 技术信号与因子（形态、量价、OBV、背离、session、风格、信号台账） |
| `sector/` | 15 | 板块资金流、动量、生命周期、热力图、板块闸 |
| `term/` | 10 | 中线选股（`mid_*`）与长线价值（`long_*`） |
| `pick/` | 11 | 选股台账与质量（命中率、评级、归档、复盘卡） |

### 3. 专项策略

| 目录 | 脚本数 | 职责 |
|---|---|---|
| `t/` | 26 | 做T：区间、决策、仓位建议、计划文本、台账、做T 回测 |
| `unwind/` | 3 | 解套算法、回测、模拟 |
| `dip/` | 5 | 抄底（超跌/连跌/右侧）与反弹统计 |
| `dividend/` + `highyield_t/` | 7 + 5 | 高股息扫描/填权/防御，高股息做T |
| `first_limit/` | 8 | 首板三闸、涨停共振、连板梯队 |
| `dragon/` + `leader/` | 2 + 7 | 龙头识别与题材扩散 |
| `resonance/` | 19 | 信号共振（买卖点聚类、强度、闸门、执行） |
| `wave/` + `trend/` | 14 + 19 | Wave 洗盘/拉升形态体系与趋势组合 |
| `wbo/` | 9 | WBO 短线（突破/回踩/退出优化） |
| `swing/` `nine_turn/` `point6/` `tech/` | 4 / 2 / 2 / 4 | 波段、九转、0.6 分位、技术择时 |
| `intraday/` | 4 | 日内分时与日内做T |
| `fund_etf/` | 14 | ETF/基金份额、持仓穿透、净值、轮动 |
| `market/` | 24 | 大盘三态/regime、指数闸、指数图、实时报价 |
| `crash/` | 6 | 暴跌熔断清仓与恢复买入 |
| `regime/` | 3 | 市场状态系数与退出实验（三态归因 `state3_*` 在 `stats/`） |
| `macro/` | 4 | 宏观环境、商品链、油金比价 |
| `news/` | 8 | 权威六源新闻、事件库、盘前简报、非交易时段池 |
| `flow/` | 3 | 主力资金流口径对照 |

### 4. 回测与统计（结论落 docs，不参与每日出票）

| 目录 | 脚本数 | 职责 |
|---|---|---|
| `bt/` | 141 | 回测/拟合大本营：`ab/`(A/B) `fit/`(拟合寻优) `forward/`(前向/事件) `pattern/`(形态打板) `regime/`(大盘周期) `report/`(报告) + 根目录引擎与入口 |
| `backtest/` | 7 | 可复用回测引擎（抄底/主力/广莫） |
| `dag/` | 2 | 直接跑 XML DAG 或对链回测 |
| `node/` | 6 | 节点消融、权重拟合、全链回测 |
| `stats/` | 7 | 统计口径 + 三态归因（`state3_*`） |
| `report/` | 21 | 复盘报告与表格（Markdown/CSV/PNG/Excel） |
| `review/` | 6 | 历史巡检、节点复盘、复盘包 |
| `loss/` | 4 | 亏损归因与过滤 |
| `trace/` | 2 | 选股链路逐节点追踪 |

### 5. 交易与持仓

| 目录 | 脚本数 | 职责 |
|---|---|---|
| `trade/` | 6 | 交易日历、交易网关、风控、参数、工作台 |
| `live/` | 9 | QMT/vnpy 桥接、下单风控、模拟盘、交易自检 |
| `qmt/` | 24 | 迅投数据导入、历史补全、心跳、模拟持仓与成交回写、实例运维与模型周期 |
| `holding/` | 9 | 组合镜像、持仓同步、风险与信号、持仓日报 |
| `securities/` | 9 | 合约/通道/数据源/虚拟交易底层接口 |

### 6. 工具、界面与运维

| 目录 | 脚本数 | 职责 |
|---|---|---|
| `tools/` | 119 | 运维与工具：`data/`(数据修补/宇宙) `arch/`(架构图) `verify/`(E2E/审计) + 根目录密钥、参数导出、自检 |
| `workbench/` | 18 | GUI 动作、入库扫描、管线图、自评与调参 |
| `push/` | 9 | 推送包组装、通道、去重、演练、回放 |
| `util/` | 19 | 路径、密钥、标签、对比工具、行业映射 |
| `ai/` | 12 | 因子打分、LGB 排序、模型导出、多 Agent 复盘 |
| `august/` | 5 | 2026-08 单月历史专项（只读） |
| `tmp/` | 2 | **临时脚本唯一存放地** |

### 7. 数据目录（非代码）

| 目录 | 说明 |
|---|---|
| `_records/` | 运行期记录（推送/扫描/回测中间产物，可清） |
| `daemon/run/` | 守护 pid/meta/log/lock/deps、节奏与运维日志（可清） |
| `data/` | 运行期快照与缓存 JSON |
| `output/` `test_output/` | 导出报告、测试产物 |
| `tasks/` | Windows 计划任务 ps1 |
| `_records_2020/` `_records_bak_2008run/` `_records_bak_oldgrid/` `_ref/` | 历史备份（只追溯） |

临时脚本与测试输出统一放**仓库根** `tmp/`、`output/`（2026-12-03 起，不再放 smalltools 下）。

---

## 二、常用入口速查

```bash
# 守护（必须在系统终端；IDE 沙箱里拉起的子进程会 exit=5）
python smalltools/daemon/daemon_ctl.py restart all
python smalltools/daemon/daemon_ctl.py status

# 单轮选股推送（不常驻）
python smalltools/publish_candidates.py --once --no-push

# 盘中情报扫描（单次）
python smalltools/market/market_scan.py --once

# 事件库 / 非交易时段新闻池
python smalltools/news/event_kb.py 2026-12-03
python smalltools/news/offhour_watch.py --drain

# 实时价（永远实时；不要用 kline_store 昨收当现价）
python -c "from smalltools.market.rt_quote import rt_quote; print(rt_quote(['sz002281']))"

# 四相链回测 / 中线选股回测
python smalltools/phase/phase_chain_bt.py
python smalltools/term/mid_select_bt.py
```

---

## 三、新增脚本往哪放

| 你要做的事 | 放这里 |
|---|---|
| 改每日出票逻辑（DAG 节点/闸门/打分） | `phase/`（四相）、`screen/`、`signals/`，并同步 XML 与 APK Kotlin |
| 改取数/装库/复权 | `ingest/`、`kline/` |
| 做一次统计/AB/回测（一次性结论） | `bt/`（结论写进 `docs/量化统计与算法手册.md`） |
| 新增每日任务 | `daemon/` 注册 + `publish_candidates.py` 挂载 |
| 改推送格式/通道 | `push/` |
| 改界面行为 | `workbench/`（逻辑仍留在脚本里，GUI 只调用） |
| 试验、探针、临时 debug | **`tmp/`**，做完要么转正进对应目录、要么删 |

**硬约束**

1. 脚本必须能在 `smalltools/` 根被 import，头部引导块已在每个文件就位：
   ```python
   TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # smalltools/
   ROOT = os.path.dirname(TOOLS)                                        # 仓库根
   HERE = TOOLS
   sys.path.insert(0, TOOLS)
   ```
2. 引用同组脚本用**包限定名**：`from screen import quality_gate`，不要裸 `import quality_gate`。
3. 路径常量只用 `TOOLS` / `ROOT`，不要再写 `os.path.dirname(__file__)`（下沉一层就会指错）。
4. 输出 JSON 落仓库根 `data/`，快照/缓存落 `data/`。
5. 组名不能与标准库同名（`select/` → 已改 `screen/`；`signal_*` → 已改 `signals/`）。

---

## 四、改完必须过的三关

```bash
python -m compileall -q smalltools                        # 语法
python -m pyflakes smalltools | grep "undefined name"     # 未定义名（应无新增）
python smalltools/publish_candidates.py --help            # 主入口可加载
```

打包 exe 时同步：`AutoQuant/AutoQuant-GUI.spec` 与 `AutoQuant/build.py`(FULL 参数) 的
`hiddenimports` 必须是**包限定名**（如 `kline.kline_store`、`screen.quality_gate`）。

---

## 五、图表 / 架构图生成（原 README 保留内容）

```bash
python smalltools/tools/arch/generate_diagrams.py     # 生成全部 DAG/架构/四周期对比图
```

- 渲染引擎：`smalltools/workbench/pipeline_visualizer.py`（XML → SVG / Mermaid，纯标准库）
- 产物落仓库根 `output/diagrams/`
- 架构地图（本仓自动生成）：`python smalltools/tools/arch/arch_map.py` → `docs/architecture/`
