# StockAnalysis Agent 工作约定

> 本文件供 CodeBuddy/Claude/Codex 等 IDE Agent 启动时自动加载，作为本项目 AI 协作的统一上下文。
> 目的：减少重复上下文加载、明确轻量任务路由、固化已确认的设计口径。
> 最近更新：2026-12-03

## 0. 目录约定（2026-12-03 定，改代码前先看）

| 内容 | 位置 | 说明 |
|---|---|---|
| 生产脚本（守护/选股/信号/交易） | `smalltools/<功能>/` | 按功能分层，每个目录有 `README.md`，总览见 `smalltools/README.md`、`smalltools/ARCHITECTURE.md` |
| **临时脚本 / 探针** | 仓库根 **`tmp/`** | 禁止再放 `smalltools/tmp/`（已删除）；用完转正进 `smalltools/<功能>/` 或删除 |
| **测试输出 / 跑批日志 / 图表** | 仓库根 **`output/`** | 图表落 `output/diagrams/`；禁止再写 `smalltools/output/`、`smalltools/test_output/` |
| 运行期记录（推送/扫描中间产物） | `smalltools/records/` | 历史资产，**保留参考不要删**；新代码不要再往这里加文件 |
| 守护运行态 | `smalltools/daemon/run/` | pid/meta/log/lock/deps/节奏，可清 |

**一次性调试产物（2026-12-07 用户要求）**：`*.err`、`*_run.log`、`*.bak_YYYYMMDD*`
这类**随时可删**的错误输出/旧备份统一写仓库根 `tmp/`（如 `tmp/legacy_artifacts_20261207/`），
不要散落在 `data/`、`AutoQuant/data/`、仓库根；`output/` 只放**正式**跑批结果与图表。
已把现存 60 个散落 `.err/.bak_20*/.log` 移入 `tmp/legacy_artifacts_20261207/`；
唯一保留 `data/kline_store.json.bak_20261130_023508`（行情库备份，遵守「最多 1 份」）。
`codebuddy_bridge/bridge.err` 是运行中网桥产物，不动。

**data/ 整洁规则（2026-12-03）**：`data/` 只放**生产数据**（行情库、推送包、台账、统计结论）。
一次性实验产物 / 备份 / 临时 json 一律写 `output/`，不要堆在 `data/` 根；
`*.bak_*`、`*.tmp`、`data/records/*.flag` 已加入 `.gitignore`。备份最多保留 1 份（kline_store 大文件尤其）。

**切分支/合并前的假冲突（2026-12-04）**：`secrets_util.py` 这类 `*.py` 被 `.gitattributes`
固定 `eol=crlf`，工具以 LF 重写后 git 恒判「有本地修改」；`data/trade_orders.jsonl` 等
git-crypt 文件则是明文/密文差异。统一处理：先跑
`python smalltools/tools/verify/git_prep_switch.py`（自动对齐索引，工作区内容不变），
再 checkout/merge。`.gitattributes` 已给加密文件加 `-text -merge -diff`，
新增加密文件时必须同样补一行（且写在文件末尾，否则被 `*.py text eol=crlf` 覆盖）。

**命名铁律（2026-12-03 用户要求）**：后期**新增的文件、文件夹一律不得以下划线 `_` 开头**。
2026-12-09 存量清理：`AutoQuant/` 根目录 25 个 `_*.py` + 6 个 `_wf_*.py` + 6 个 `_*.json` + `_legacy/`
已整体移入 `AutoQuant/archive/legacy_scripts_20261209/`（彼此 import 关系保留，不再维护）；
根目录**只保留 `AutoQuant/quant_secrets.py`**——它被 `smalltools/push/push_channel.py` `import quant_secrets`，
禁止改名/移动。同期删除 `AutoQuant/build_new/`（145MB 遗留）与 `AutoQuant/dist/data/`（386MB 冗余副本），
`build/`（146MB PyInstaller 缓存）保留以加速下次打包。
`records/`、`stats_archive/`、`_records_bak_*` 等是历史遗留（保留参考、不再扩写），
新脚本用 `probe_xxx.py` / `try_xxx.py` / 正式功能名，不要再用 `_tmp_`、`_probe_`、`_xxx` 这类前缀。

## 1. 项目一句话

A 股选股引擎（PC + Android APK 双端），数据单一事实源 = `app/src/main/assets/`。
XML DAG 是选股主线（`usecases/*.xml` + `usecase_pipeline.py`），
`smalltools/` 是 PC 侧守护与回溯拟合工具。事件库 = `app/src/main/assets/macro_events/event_library.json`。

## 2. 轻量任务路由（少用 AI，多用脚本）

下列请求**优先走 PowerShell/脚本**，不要先大段读代码再回答。脚本输出已足够用户决策：

| 用户问 | 直接执行（不调 AI） |
|--------|---------------------|
| 后台进程有没有在跑 | `powershell -File .codebuddy/skills/stock-daemon/daemon_status.ps1` |
| 守护日志尾巴 | `Get-Content smalltools\_daemon_publish.log -Tail 80` |
| 收件箱/outbox 清单 | `Get-ChildItem data\inbox, data\outbox` |
| 当日推送记录 | `Get-Content data\selection_records\引擎实盘\pick_ledger.jsonl -Tail 20` |
| 事件库活跃实例 | `python smalltools\event_kb.py 2026-09-17` |
| 非交易时段新闻池 | `python smalltools\offhour_watch.py --drain` |
| 六类权威新闻 | `Get-Content smalltools\news_authoritative.json \| ConvertFrom-Json` |
| 归档新闻网址清单 | `python smalltools\news_watch.py --links 20`（全源留档 `smalltools/records/_news_links.jsonl`） |
| 看看某只票（**永远实时**） | `python -c "from smalltools._rt_quote import rt_quote; import json; print(json.dumps(rt_quote(['sz002281']),ensure_ascii=False,indent=2))"`（腾讯 qt.gtimg 实时价，**禁止用 kline_store 昨收当现价**） |

对**已读取过的文件**（见 §4），用记忆中已有的摘要复用，不要重复 read_file。

**exe 打包（2026-12-01 踩坑）**：`AutoQuant/build_exe.bat` **不要在 Git Bash 里用管道或重定向执行**
（会把长命令行拆成多段，报一堆 `'xx' is not recognized`，且静默不产出），也不要用 shell 包装器去调它。
正确做法：按 bat 里那行 `python -m PyInstaller ...` 的参数列表直接 `subprocess.run(args, cwd=AutoQuant)`
（用 `re.findall(r'"([^"]*)"|(\S+)', line)` 拆 token），跳过末尾 `pause`。
实测 onedir 打包 563s，产物 `AutoQuant/dist/AutoQuant-GUI/AutoQuant-GUI.exe`（43MB；
整目录 1.2GB，含 kline_store.json 395MB + pklcache 250MB）。
**打包后要同步数据资产**：exe 内有一份 `_internal/app/src/main/assets/usecases/*.xml`，
改过 usecase XML 后必须 `cp app/src/main/assets/usecases/*.xml AutoQuant/dist/AutoQuant-GUI/_internal/app/src/main/assets/usecases/`
（否则 exe 内策略页/执行用的是旧 XML）。

**守护子进程 `exit=5`（2026-12-01 踩坑）**：从 IDE 会话里 `daemon_ctl.py restart all` 拉起的守护，
自身心跳正常，但它派生的子进程（`update_cache_inc.py` / `usecase_screen.py` / `cloud_download.py`）
会**秒退 exit=5 且没有任何输出** → 盘段首刷永远「下载K线缓存 失败」、当天不出票。
根因是宿主沙箱对「后台进程再派生进程」的限制（宿主会注入 `PYTHONPATH=...sandbox-center-runtime-kit\shim`；
`_daemon_ctl` 已剥离该目录，但实测剥离不足以恢复）。**处理**：在系统终端（非 IDE 沙箱）执行
`python smalltools/daemon/daemon_ctl.py restart all`；应急可手动 `python smalltools/ingest/update_cache_inc.py` 刷 K 线。

**Gradle `AAPT2 ... Daemon startup failed`（2026-12-01 同一类踩坑）**：`:app:processDebugResources`
报 `AAPT2 aapt2-8.13.2-…-windows Daemon #0: Daemon startup failed`，但源码/资源没问题。
根因同上——**当前那个 Gradle 守护进程也是在受限会话里起的**，它派生不出 aapt2 子进程。
处理：`.\gradlew.bat --stop`（杀掉被污染的守护）再重建即可；实测 `--stop` 后
`:app:processDebugResources --rerun-tasks` 与 `:app:assembleDebug` 均 BUILD SUCCESSFUL（1m36s）。
仍失败时加 `--no-daemon`（已验证可绕开，此时 AAPT2 由构建客户端进程拉起）。

## 3. 已确认的设计口径（不要质疑，直接遵守）

- **「四大指数」= 上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001**（2026-12-13 用户定）：
  用户说「四大指数」一律指这四个；选股/闸门必须四个一起看，不得只取上证。
  短线闸门已接：`smalltools/wbo/wbo_short.py::four_index_gate`（PC 单一事实源）
  ↔ `FourIndexGate.kt`（APK 镜像），开关 `SHORT_IDX_GATE=on|report|off`、`SHORT_IDX_GATE_UP=2`。
  实测 183 笔短线：**合格率（D+1~D+5 峰值 ≥ 买入+0.2%）96.2%**，四大指数走强只影响
  「峰值≥3% 兑现率」（UP4 55.9% vs UP0 69.3%），**不影响合格率** →
  历史默认 **`report` 只标注不拦截**（短线含龙头竞价追涨，不能一刀切空仓）；
  **2026-12-26 用户确认改为 `on`**（PC/APK 双端默认），使「三类买点豁免四指数闸、打底仓」
  真正改变短线选票；若需回退只标注/不干预，显式设 `SHORT_IDX_GATE=report|off`
  （APK `FourIndexGate.setMode`）。

- **选股主链**：XML DAG = 单一事实源；Kotlin/PC 双端读同一份 XML。
- **短线统一入口（2026-12-08，用户要求「APK 和 PC 才能更好地同步」）**：PC `AutoQuant/usecase_screen.py`
  的短线分支**不再** `from wbo import wbo_short; scan_short(...)` 直调，改
  `UseCaseRunner("wbo_short")` 跑 `wbo_short_usecase.xml`（`PERIOD_USECASE={"short":"wbo_short"}`），
  与 APK 共用同一份 XML + 同一组节点参数。配套：`_n_wbo_load/_n_wbo_scan` 把 `asof` 下发给
  `scan_short`（回测切历史锚点不得看未来 K 线），`_n_wbo_output` 透出 `limit_up`（LEADER_L3 写死 True，
  下游次日买入价假设依赖它）；APK `WboLoadNode/WboScanNode` 同步读 XML
  `lookbackDays/maxItems/mainBoardOnly` 并把 `context.tradeDate` 当 asof；
  **APK `AutoPickScheduler` 也改为跑 `UseCaseLoader.run("wbo_short")` 并从 `stageOutputs["wbo_picks"]` 取票**
  （保留 waveLevel/resonance 字段），DAG 无票才回退本机直扫 —— 两端真正同一入口（2026-12-08 补）。
  改短线算法/参数 → 只改 XML + `wbo_short.py` ↔ `WboShort.kt`，两端自动一致。
- **四相五层链（2026-11-01，两端已对齐）**：`assets/usecases/phase_a_prior / phase_b_screen /
  phase_c_score / phase_d_veto / phase_e_exec`（5 个层文件）+ 10 个 `phase_*_usecase.xml`，
  两端都注册了 `phase_prior / phase_screen / phase_score / phase_veto`
  （PC=`usecase_pipeline._register_phase_nodes`→`smalltools/phase/phase_core.py`；
  APK=`topology/nodes/PhaseNodes.kt` + 算法镜像 `PhaseAlgo.kt`）。
  三条铁律：①层 XML **不写**周期参数（minBars/c1MaxOut/chasePos/expScale/wLaunch/launchSign），
  走 `PERIOD_TUNE`/`PERIOD_DEF` 档位；②`launchSign` 三周期统一 **+1**，强度只调 `wLaunch`
  （"sign 取 −1"是覆盖率 30.8% 时代的假结论，已翻案，见 docs §30）；③5 层是 5 条独立 pipeline，
  层间靠 `stageOutputs`（`n_prior` / `phase_feats` / `phase_hard`）传参，E 相 `n_orders` 是根节点，
  必须用 `sourceNode` 取 `n_veto` 输出。
  **✅ 2026-11-01 已接入每日自动选股主链（PC + APK 两端）**：
  · PC：`AutoQuant/usecase_screen.py` 跑 `phase_{period}_{stake}`，stake 由 `_market_env.state3` 定；
    回退 `PHASE_CHAIN=0` → `short/mid/long` 三态链。
  · APK：`UseCaseLoader.resolvePhaseId()` 把旧 `*_period` id 自动解析成 `phase_{period}_{stake}`
    （stake 用 `PhaseAlgo.state3` 镜像判定，按天缓存）；XML 缺失时自动回退旧 id。
    `AutoPickScheduler` 显式传 `phase_*`；`AiSelectionQualityGate` 改为按周期前缀判到齐。
  · **三态验证节点未丢弃**：`phase_c_score_pipeline.xml` 的 C2 段之后接回
    `n_strict → n_ancestral → n_idiom → n_inst_tips → n_direction → n_news_str → n_rot_pen →
     n_finance → n_d5gate → n_ai → n_smart → n_candle → n_cyc_tag → n_mf_score → n_newsguard`
    （node id 与三态一致，参数走 `_xml_params` 按周期自动取，所以 9 个 usecase 共用一份结构）。
    删掉这一段 = 只跑四相原生打分（`phase_veto.srcNode` 会自动回落 `n_score2`）。
  · 对照回测：`smalltools/phase/phase_chain_bt.py`（四相 vs 三态，同锚点前向 5/10/20）。
- **四相轮次闸门（2026-11-01，用户口径「不是每天都买」）**：`_market_env.trend3`（科创50 趋势三档）
  + `_phase_core.gate_of(regime, kc, mode)`（stock/etf/dividend/dip 四套规则集中一处）
  + `phase_score.minScore`（短65/中60/长55）+ `phase_veto.gate`（不放行→整轮空仓）
  + 通用 `phase_gate` 节点（ETF/高息/抄底链前置 A 相后挂它）。
  实测（69 锚点）：**科创50 空头排列时个股 20日 −7.6%、胜率 16.7% → 一律不新开仓**；
  大盘中线+科创不下+分≥65 取 2~3 只：+6.3%/20日、胜率 60%、盈亏比 1.8、开仓率 35%。
  ⚠ 胜率天花板 60~66%（20日收盘口径），80% 只能靠小止盈/命中率口径凑，不要对外承诺。
  回测 `phase_gate_bt.py` / 网格 `phase_gate_grid.py`，结论见 docs §31。
- **⚠️ pipeline 就是函数调用，无 AI/prompt 参与**（2026-09-17 澄清）：
  `usecase_pipeline.py` 是普通 Python 模块，选股走 `run_pipeline(xml)` 之类的**直接函数调用**；
  `_market_scan` / `_offhour_watch` / `_daily_intel` / `_publish_candidates` 全部是**零 LLM 调用的规则脚本**。
  它们**不消耗 CodeBuddy 积分**。真正消耗积分的是 **IDE Agent（我）读文件/日志/分析**。
  → 不要再声称"pipeline 被灌进 system prompt"，那是错的。要省积分 = 降低喂给 Agent 的文本量
  （少读大文件、收敛新闻源、降推送频率、复用摘要）。
- **K 线数据**：唯一数据源 = `data/kline_store.json`（688 只全历史 2008 起），不再使用 smalltools/_kline_cache.json 等其他缓存。
- **回测取数必须走消毒 + 脏窗口剔除**（2026-11-29 定规）：`usecase_bt_accuracy.py` 已改
  `load_store_sanitized()`，并用 `dirty_dates()` 标记脏 K 线（close≤0 / OHLC 非正 / 相对上一有效收盘 |涨跌|>21%），
  **持仓窗口内含脏点的交易整笔剔除**。理由：坏点常在持仓期中间（招行 2015-03-18~20 三根 0.1~0.4 元，
  做T模型滚出 +107% 假收益），只过滤 `entry<1` 抓不到。中线 2008-2026 正式基线（2026-11-30 修看涨链后）
  = **n45 / 68.9% / +3.89% / PF2.99 / cum+175.13% / mdd−23.41%**（engine_fp 7c7e8875），
  见 `docs/量化统计与算法手册.md` §140.12 与 `data/stats/mid_fix_ai_fallback_20261130.json`；
  §140.9 的 n25/60.0%/+2.47% 是修前基线，旧 n26/61.5%/+6.52% 含假收益已作废。
  **看涨链 0 成交已修**：`_ai_predict` 兜底补 `n_finance/n_pe_peer/n_merge/n_base_guard`（防御池排在 `n_merge` 前）
  + 牛市链 `maxPos60` −8→0；D 臂相对旧基线是**纯增量**（25 笔原样保留 + 20 笔牛市），双端已同步、Kotlin 编译通过。
- **中线五种思路 A/B/C/D/E 全部保留 + 出票打标（2026-11-30）**：各思路只差两个标量
  （`n_ai` 兜底顺序 + 牛市链 `maxPos60`），上游共用 → **不跑 4 遍 DAG**，用
  `usecase_pipeline.eval_mid_arms(ctx)` 在同一 stage 输出上重算末两节点（毫秒级），
  `merge_arm_orders()` 合并打标（D 思路整臂保留、余额用其它思路补、单轮仍 5 只），
  每票带 `arm`（"B,C,D"）/`arm_agree`，推送备注写 `｜臂X`。臂定义单一事实源
  `usecase_pipeline.MID_ARMS`（PC/APK 同表）。开关 `MID_ARM_TAG=union|tag|off`。
  详见手册 §140.13；回测（2026-12-01 改名「中线选股回测」）`smalltools/term/mid_select_bt.py`，
  exe 入口 = 统计与信号 → 中线选股回测。
- **中线按行情状态选臂（2026-12-01，用户口径「牛市/震荡/熊市各选哪个」）**：单一事实源
  `usecase_pipeline.MID_STATE_ARMS` = `BULLISH→B / OSCILLATION→C / BEARISH→D / CRASH→D / 未知→D`。
  开关 `MID_ARM_MODE=state`（默认，主臂整臂保留 + 余额补）| `single`（回落固定 D）。
  依据：牛市 B 候选级 f20 80.0%/+7.34%（高位闸有效）；震荡 B≡C（高位闸只在牛市链切），C 覆盖最多；
  熊市**两口径相反**（候选级 merge 先亏少，逐笔靠防御池 +19.40% 且更适合做T）→ 取 D；CRASH D 唯一正。
  ⚠ 分状态每格仅 3~26 笔，属方向性结论，后续用推送 `｜臂X` 的真实前向收益替换。见手册 §140.13.2。
  APK `PipelineNodes.kt` 已镜像 `MID_STATE_ARMS/MID_ARM_PARAMS` + `armForState/fallbackForState/maxPos60ForState`。
- **长线分状态持仓数（2026-12-01）**：`phase_long_{bullish,oscillation,bearish}_usecase.xml` 的
  `maxHoldings` 由统一 1 改为 **牛市 3 / 震荡 1 / 熊市 5**（`positionCap` 未动）。
  依据 `smalltools/term/long_cycle_pos_bt.py`（114 隔月锚点 2008-01~2026-11，候选级 fwd60 逐锚点前 k 均值）：
  牛市 k3/k5 +8.39% vs k1 +6.82%；震荡 k1 +6.63% 最优、k5 +3.09% 且 f20 转负；熊市 k1 −0.28%、k5 +1.51%/胜率57.7%。
  ⚠ **「周期位置闸（只买三年区间低位）」已证伪**：牛市 pos750≤0.3 有效（+12.26%/72.7%），
  但震荡(≤0.5 胜率 30.5% vs 基线 45.1%)与熊市(≤0.3 −0.70%)都更差，`pos750>0.5` 反而更好 → 不加硬闸。
  净值口径 top3/f60 逐轮不重叠 = 2.241 vs 上证 3.939（18 年跑输，不含分红，勿当终论）。
  见手册 §148；产物 `data/stats/long_cycle_pos_bt.json`。
  ⚠ 上述 3/1/5 是**旧口径（只买周期行业）**下得出的；2026-12-01 晚已放开行业限定（见下条），
  新宇宙下 per-trade 均值 k1 最优，但因 `positionCap` 15/10/5% 会让资金闲置，**暂不改 3/1/5**，
  要动必须先做仓位-回撤联合 A/B。
- **长线价值闸不再限定「只买周期行业」（2026-12-01 晚，手册 §148.9）**：
  `phase_c_score_long_pipeline.xml` 的 `cyclicalOnly` 由 true 改 **false**，
  股息 4.0% / 分红融资比 1.0 / 建材黑名单**全未动**（用户两条硬约束不变）。
  根因：4% 股息 + 分红融资比>1 全市场仅 26 只、周期行业仅 5 只（过黑名单 4 只）→ 长线一直只押
  钢铁/化工/油气四个名字。放开后静态宇宙 4→24 只，114 隔月锚点 A/B：
  **净值 top3/f60 2.241→8.467**（上证 3.939）、全部 k1 f60 49.1%/+3.47%→67.0%/+8.13%、
  k1 f120 +8.61%→+15.39%、熊市 k1 −0.28%→+3.13%，**三状态 × f60/f120 × k1/k3/k5 无一变差**。
  且放开后 3.5% 仍更差（净值 3.324）→ 股息门槛维持 4.0%。
  APK 无需改码：`LongValueGateNode.kt`/`NodeRegistry.kt` 本来按 XML `cyclicalOnly` 读
  （2026-12-01 已把两处**默认值**由 true 改 false，避免 XML 缺参时回落旧行为）。
  单锚点 2026-11-30 候选 2→13 只；回退=改回 true。
  **全量 227 锚点改后实测（手册 §148.10）**：候选中位 4→7 只、k3 f120 +9.97%/55.6%/PF2.79/净值 5.552
  → **+11.69%/62.3%/PF3.63/净值 11.144**（上证 2.191），k1 f120 +14.92%/66.1%；
  2015 年 −12.88%→+0.25%、2024 年 −7.98%→−2.00%。`maxHoldings` 仍 3/1/5（per-trade 均值 k1 最优、
  但复利净值 k3 最优 + 回撤更小，改它需仓位-回撤联合 A/B）。
  产物 `data/stats/long_cycle_pos_bt_allind.json` / `..._allind_dy35.json`、
  `data/stats/long_full_bt_20261201_allind.json|.md`。
- **推送表 picks 段 = 本轮候选（2026-12-09 修「PC 精选没票」）**：`items.picks` 此前只由
  `push_bundle.pick_section()` 读 `pick_ledger.jsonl`（收盘 15:20 `self_review --record` 才写一条）
  → 盘中每轮 `publish_push_bundle("round_refresh")` 的 picks 段**恒为空**，APK「持仓→PC 精选
  (quant_auto)」一只都看不到；叠加 12-08 台账清空 + 15:20 自检漏跑，表现为「PC 选股了但手机没票」。
  现改为 `publish_candidates._push_latest_now(data=data)` → `_round_codes(data)` 把本轮
  `last_publish.json` 的 groups/prepared 转 codes 传给 `publish_push_bundle(codes=...)`，picks 段
  即时 = 本轮真实选股；无候选时回落账本。`_codes_to_picks` 同步去掉 sorted（保留档位顺序）。
  补录历史：`python -m smalltools.workbench.self_review --record --asof YYYY-MM-DD`。
- **股池板块取样 = 四类分区（2026-12-09 v4，PC 主算 + APK 兜底）**：
  单一规则表（`HotSectorStockPool` 与 `smalltools/sector/sector_pool.py` **一字不差**，改必须两处同改）：
  · **传统周期/价值**（煤炭/钢铁/房地产/银行/有色/电力/交运/化工/纺服/农业/食品/家电/汽车/机械/商贸，关键词表）→
    **龙头 + 弹性 1~3 只（≤4）**，龙头=板块内成交额最大，弹性=市值≥30亿且成交额≥0.5亿里近 20 日振幅最高；
  · **冷门板块**（成分当日成交额合计 < 20 亿）→ **只取龙头 1 只**（用户口径「很少有人炒的板块」）；
  · **暴涨后暴跌**（成长板块近 20 日等权 ≤ −8%，如锂电/光伏这类曾经暴涨过的）→ **龙头 + 弹性 ≤4**，
    不再 3大3中3小；
  · 其余**热门成长**（创新药/半导体/AI 等）→ **3 大 + 3 中 + 3 小（9 只）**。
  · 判定优先级：先看成长关键词（命中即不算传统），再看传统表；冷门/暴涨暴跌按成交额/动量动态判。
  · **PC 主算**：`python -m smalltools.sector.sector_pool` 生成 `data/sector_pool.json`
    （`{板块:{m:传统|冷门|暴涨后暴跌|热门, c:[codes]}}`，市值用「成交额/换手率」代理），
    `push_bundle` 挂顶层 `sector_pool` 下发 → APK 落 `filesDir/sector_pool.json`；
    APK `HotSectorStockPool.loadPcModes()` 只用其中的 `m` 决定取样（票码仍用本地更全的日线），
    文件缺失才用本地 Kotlin 现算（兜底允许轻微漂移）。
  · 共享构件 `HotSectorStockPool.buildBySector(ctx, sectors, perSize=3)`：板块成分优先
    `SectorMembersStore`（496 板块）→ Room `sector_stock` → 内置 `SectorSubDivision`；
    剔除 ST/退/面值<1 元；用 `cleanLatest()` 跳过「指数串码」脏行（见下条）。
  · 备选池 `CandidatePool.refreshPool`：板块 = AI 热门 ∪ **全板块**（不再 `take(12)`）。
  · 扫描池 `StockPoolAggregator.collect`：**默认不限制（`pool_max_size=0`）**，页面下拉 300/500/800/不限；
    有名额时**板块配额轮转优先**（每板块先保 1 只）。
  · 实测（设备 809 只日线）：板板块 465 个有票、板块取样并集 **491~546 只**（约占 60~67%），
    煤炭 8 只全在池（神华/兖矿/陕煤/淮北/潞安/山西焦煤/晋控/广汇）。PC 侧 kline 仅 858 只精选票、
    当日 503 只有行 → PC `sector_pool.json` 为 340 板块/400 只，故 APK 只取 `m` 不取 `c`。
  · 热门板块 9 只的 A/B：热门 9 只=546 / 龙头+3=494 / 只龙头=398（设备口径）——
    暂保持 9 只（热门是主要出票来源），需要更省可 `--hot-mode lead1|lead4` 重跑。
- **缩量低市值（§60）是独立候选腿，不是打分（2026-12-09 澄清）**：
  `ShrinkSmallCapGate.applyLocal()` 把命中票直接 `insertAll` 进 `ai_selected_stock`
  （source=`auto_local_shrink_smallcap`），只在 **APK 本地 DAG 兜底路径**（PC 主算缺失时）跑，
  受 prefs `shrink_smallcap_gate` 控制（默认 true）。此前设置页没有入口，2026-12-09 已补
  「⚙ 后台盘段守护 → 本地兜底启用缩量低市值（§60）」开关。
  对应 PC 脚本 `smalltools/_shrink_smallcap.py`，两端算法同式、source 分开记账。
- **竞价必须实时，禁止 offline 兜底（2026-12-09 用户硬口径）**：
  `core/preview.py` 的生产链（09:25 台账 / `_ensure_auction_ledger`）已把 `offline` 从
  `AuctionFeed.DEFAULT_CHAIN` 剔除（`AUCTION_ALLOW_OFFLINE=1` 才放开）；
  `publish_candidates.build_auction_925_ledger` 增加「source 为空/ offline → 拒绝生成台账」双保险。
  **session 仍严格只认 `AUCTION_OPEN`**（不放宽到 FORCED：FORCED 是窗口外演练导出，
  volume/amount 是全天累计量、五档可能全 0，拿它算竞价量比必错）。
  若 QMT 侧报 `session=FORCED`，正确做法是**更新 QMT 里加载的 `core/qmt/WBO.py`**
  （窗口判定 `9:15~9:25 → AUCTION_OPEN`），而不是在消费端放宽。
  2026-12-09 实测：`D:/QMT/python/WBO.py` 里 `AUCTION_OPEN/auction_snapshot` 出现 0 次
  → QMT 加载的不是仓库这版，竞价导出实际没跑，`auction_snapshot.json` 09:33 那份是旧版残留。
- **COS 流量费优化（2026-12-09 用户反馈「很费钱」）**：
  最大头是 APK 后台每 **15 秒**无条件全量 GET `push_latest.json`（约 1.2MB）
  ≈ 288MB/小时（全天开守护 ~6.9GB/天）。已改：
  · `AutoPickDaemon.startPushIngest` 轮询 15s → **60s**；
  · `CloudSyncManager.downloadJsonTo` 改为**先 HEAD 比 ETag**（无 body，几乎不计流量），
    未变化直接用本地文件内容，变化/无 ETag 才全量 GET（`cos_etag` prefs 存 etag）。
  · **静态包拆分（2026-12-09）**：`push_latest.json` 原 1243KB 里 long_value_table 343KB +
    board_members 165KB + candidate_universe 99KB 是**每天不变**的静态块，却跟着每轮推。
    现拆到 `data/push_static.json`（COS `stockanalysis/quant/push_static.json`），主包只留
    `static_asof`/`static_bytes` 标记 → **主包 62KB**（items 2KB + sector_pool 19KB + futures/wave_alerts）。
    静态包按内容 sha256 去重（`_load_push_state().static_hash`，**必须合并写 state**，覆盖写会把
    static_hash 冲掉导致每轮重传 608KB），且 `upload_static` **每天最多上传一次**
    （`static_upload_date` 节流，force=True 可当天强推）。APK `PushBundleIngest.ensureStaticBundle()`
    按 `static_asof` 变化才下载静态包（ETag 条件请求），旧包无该字段则回落主包。
  PC 侧上传点：`push_bundle.upload()`（每轮，62KB）、`upload_static()`（内容变了才传，约 609KB）、
  收盘一次 `review_bundle.upload()` 与 `sector_flow_strength.upload()`（小文件）；
  **170MB 行情库不走 COS**（USB push，守护不调用 `cloud_upload_db`）。
- **设备库「指数串码」脏点（2026-12-09 发现）**：sz000001 平安银行 12-07/12-08 被写成上证指数
  （close 3641 元、市值 63 万亿）。`DailySnapshotSanitizer` 只在内存消毒、不写库；股池用
  `cleanLatest()`（取最近 5 根、跳变 >21% 即跳过）绕开。根因待查（写入链路）→ 见 docs。
- **详情页 K 线窗口与联动（2026-12-09 用户口径）**：
  · 「指标信号」共振卡 K 线 = **125 根（≈半年）**（先改 250=1 年被否：太密不好操作）；
  · 顶部「K线走势」默认 = **250 根（1 年）**（原 90=3 月），范围 chip 6月=125；
  · 更早的共振圈按同一 `resonanceOf` 算法延展；末 80 根判定与共振埋伏列≥3 仍一致（指标均尾部窗口/EMA）。
  9 张卡片（K线 + 8 副图）改为**联动缩放**：`TechChartKit.linkZoom` 在 `OnChartGestureListener`
  的 `onChartTranslate/onChartScale` 里按可见索引区间同步其它卡片，再重跑各自的 `attachZoomReveal`
  apply（日期刻度密度 + Y 轴可见区间自适应），AtomicBoolean 守卫防递归。
  · **坑（已修，必读）**：`View.setTag(int, Object)` 的 key 必须是**本应用**资源 id
  （`key >>> 24 >= 2`）；用 `android.R.id.text1 / background` 会抛
  「The key must be an application-specific resource id」→ 详情页「K线走势」整块加载失败。
  现统一用 `res/values/ids.xml` 的 `R.id.tag_zoom_apply` / `R.id.tag_y_axis_anim`
  （后者原先也踩坑，Y 轴平滑动画其实一直没跑起来）。
  · 250 根首帧需 `chart.fitScreen()`：`setVisibleXRangeMaximum(n)` 只保证「从当前左边界起 n 根」，
  左边界非首根会把最新日期右截（实测只显示到 9-22）。
  · 共振圈价格文字加 `SafeCombinedChart.resPriceMaxVisible=90`：全图 250 根时不再叠字，放大后才有。
- **推送统一表**：`_TABLE_HEAD` 29 列主力成本后 PE静/PB/营收%/净利%/ROE%/PEG 成组；`_annotate_fundamentals` 导出前回填。
- **买入上限**：单轮 5 只（2026-09-17 调 3→5）。
- **机构保送**：东财十大流通股东披露≤35天 + 增持 + 机构身份（国家队 95/社保 90/大基金 88/公募 78/险资 76/QFII 74/北向 72）；机构最新披露 CHANGE≤0 不保送；最新报告期<票级最新报告期 = 已退出（旧增持作废仅曾增持过才提示）。
- **推送节奏**（2026-09-17 用户口径，降频省上下文）：
  - 盘前 **08:00（pre8）** 一次完整情报推送。
  - **交易时段**：`_market_scan` 每 **1 小时**（`DEFAULT_INTERVAL=3600`）采集+推送一次。
  - **非交易时段**：**不推送**，只采集 + 去重 + 存库（`_offhour_watch` 写 `records/_offhour_news_pool.jsonl`；
    `_market_scan` 走 `run_once(dry=True, push=False)` 30 分钟采集一次写 `last_scan.json` 去重基线）。
  - 非交易时段的新闻池由次日 08:00 pre8 / 盘中消费（消费即清空）。
- **新闻源收敛**（2026-09-17 用户口径）：只分析 **美国 1财经+1政治+1机构 / 中国 1财经+1政治+1机构**，
  实现见 `_news_watch.collect_authoritative()`（≤18 条，5 分钟复用缓存，定向源华尔街见闻/美联储RSS，
  不可达时东财+新浪关键词过滤兜底）。`_daily_intel.collect_news()` 默认走它。
- **日志轮转**：`daemon_start.ps1` 启动前把 `_daemon_*.log/.err.log` 归档为 `*.YYYYmmdd_HHMMSS.bak`，保留最近 7 份。
- **运行节奏**：用户任务没有次数/轮次上限；不要因担心 token 提前收尾；不可恢复硬错误才停下报告。
- **资金流 pipeline**（2026-09-18 新增；2026-12-20 独立 usecase 已删，算法仍在 `stock_picking_common_pipeline.xml` 的 `n_ff_*` 节点）：
  = 板块资金流榜 → 个股资金流 v2.1 双层评分（趋势分0-6 + 质量分0-4）→ 级别闸 → generate_orders。
  级别参数 `level`：1=strict(≥8) / 2=normal(≥6，默认) / 3=aggressive(≥5) / **4=direct（≥8 写 ffDirectHits 直达订单）**；
  generate_orders 新增 `directField` 参数（默认 instBuyHits，资金流传 ffDirectHits），直达票跳过趋势/形态/口诀三重拦截。
  数据源：板块=东财 push2delay（push2his/push2 本机不可达）；个股=新浪 MoneyFlow.ssl_qsfx_zjlrqs；
  工具 `smalltools/stock/stock_fundflow.py`（评分 + 缓存 data/_stock_fflow_YYYYMMDD.json）。
- **埋伏板块**（2026-09-18 用户需求）：sector_ambush `topSectors=10`（动量榜）+ `inflowSectors=10`
  （东财板块主力净流入>0 降序）并集去重；etf 版 topSectors 5→10。
- **短线 A 档 = 波浪（2026-12-14 用户拍板，手册 §181）**：不再是分形5。
  PC `smalltools/wave/elliott_wave.py` ↔ APK `strategy/techsignal/ElliotWave.kt` 同式：
  ZigZag 阈值按 ATR20 自适应（K3, clamp 3~12%），买点 **`C浪末端低吸 + 1/3浪突破追` 都用**，
  **一律用反转确认日买入**（用极值日/事后筛5浪会假高到 PF6~11，是未来函数，勿回退）。
  v3 回测 2012-2026 全池：都用·自适应K3 n=41461 fwd5 +1.38%/胜45.3%/PF1.67/兑现≥3% 45.5%，
  优于 A档分形5 同口径 PF1.49。回退开关 `WBO_WAVE_A=off`（PC）/ prefs `wbo_wave_a=off`（APK）；
  APK A 档取数已 120→250 根（自适应阈值+多段摆动需要更长历史）。
- **ETF 低吸必须过「前景闸」（2026-12-08 用户口径）**：`smalltools/screen/etf_holdings.prospect(snaps, mkt)`
  0~100 分（趋势结构 40 / 动量 30 / 相对强弱 15 / 位置 15），pass = 趋势向上 或 启动中；
  「ETF 全行业扫描」与「ETF top 5」**只推 pass 且分数前 `ETF_SCAN_TOP`（默认 3）**，其余只在标题计观察数。
  起因：旧实现只按 SAR 绿转红取前 10，推送常 6 只「跌得多」的票 —— 低吸不是买入理由。
- **选股统计基线（2026-12-08 下午起）**：用户口径「算法改了，清空以前的选股重新统计」。
  5 个台账（`pick_history_ledger` / `_pick_ledger` / `pick_round_ledger` / `ledger/records` /
  `apk_picks/orders`）+ `data/round_tables/*` 已清空，原件归档 `tmp/legacy_pick_stats_20261208/`，
  基线标记 `data/selection_records/BASELINE_20261208.json`。回测归档 `data/backtest/accuracy/` 不动（按 engine_fp 分）。
- **日期口径**：`asof` = **数据截止日(T-1 收盘)**，推送标题必须写「选股日=今天｜数据截止=asof」。
- **守护看门狗**：`smalltools/daemon/daemon_guard.py`（08:55 自检 6 守护含 watchdog、缺的 start，日志 run/daemon_guard.log），
  双击入口 `daemon_guard_0855.bat`；计划任务因沙箱黑名单需用户手动 `schtasks` 注册（命令见手册 §160.4）。
- **开机自启 vbs 曾双重失效（2026-12-14 实证并修复）**：14:29 Windows 自动更新重启后 5 个守护
  **全没起、停 7.4 小时**（下午盘段全废）。两个独立原因叠加：
  ① 启动文件夹 `StockAnalysis守护.vbs` 硬编码**旧仓库** `E:\Android\work\dev\StockAnalysis`（已不存在）
  → 调的 ps1 找不到，隐藏窗口静默失败；
  ② 仓库内 `smalltools/daemon/daemon_autostart.vbs` 只上溯 2 层，但文件实际在 `smalltools/daemon/` 下
  → root 被算成 `smalltools`，ps1 路径同样不存在。
  已改为上溯 3 层 + `FileExists` 校验 + 失败写事件日志；并用 GBK 编码（WScript 按 ANSI 读，UTF-8 中文注释会乱）
  覆盖到启动文件夹。⚠ 这是机器重启后**唯一**能拉起守护的路径（计划任务被 schtasks 黑名单挡），改动后必须实测。
- **开机自启 vbs 仍有第三层坑（2026-12-15 修复）**：12-14 那个「上溯 3 层」的修法只对
  **仓库内**那份 `smalltools/daemon/daemon_autostart.vbs` 成立；覆盖到**启动文件夹**的那份
  自己不在仓库里 → 上溯 3 层得到 `...\Windows\Start Menu` → ps1 路径不存在 → 又是隐藏窗口静默失败
  （即 12-14 的修复对「重启后拉起守护」这条唯一路径**实际无效**）。
  已改为**候选路径列表**：先按相对上溯 3 层，再依次试 `E:\Android\StockAnalysis` /
  `E:\Android\work\dev\StockAnalysis` / `E:\Android\AlphaQuantSystem`，取第一个 ps1 存在的；
  全不中则 `LogEvent` 写事件日志后退出。仓库版与启动文件夹版**同内容**（GBK/CRLF）。
  ⚠ 验收：改完要在**系统终端**跑一次 `cscript //nologo "<启动文件夹>\StockAnalysis守护.vbs"`，
  看 `_daemon_watchdog.log` 是否只有「启动」一行（不该出现「拉起 xxx」）。
- **publish 的「15:00 尾盘」会原地死循环（2026-12-15 根治）**：尾盘补 K 线走子进程，
  沙箱里 `update_cache_inc.py` 秒退 `exit=5` → `run_tail_kline()` 返回 False → **`tail` 标记不置位**
  → 主循环每轮都重进 15:00 分支且**不 sleep** → 实测 22:02~22:35 刷出 **16 万行日志 / 18MB**，
  且当日 K 线永远补不上。两处修复：
  ① `run_tail_kline()` 加**进程内**兜底 `_inproc_update_kline()`（同 §179.2 的 09:00/15:25 口径），
     成功后置 `tail` 标记 → 实测「[15:00 尾盘] K线拉取完成（进程内）」，`rhythm.tail/cfz` 均 True；
  ② 主循环失败分支加 `_interruptible_sleep(60, stop_check)` 退避 → 即使兜底也失败也只每分钟重试一次，
     不再原地打转。**凡是「置标记 + 不 sleep」的槽位都有同类风险，改动时一并检查。**
- **守护三病根治：统一健康模块 `smalltools/daemon/daemon_health.py`（2026-12-16）**：
  用户口径「如何从根源解决 守护自身在死循环 和 后台停止 和 心脏停止」。三个症状**同一根因**：
  没有一个可信的「真相源」。新模块提供四件事，**新代码一律走它，不要另写一套探活逻辑**：
  ① **存活真相源（三态）**：`probe_alive(tag)` → `ALIVE` / `DEAD` / `UNKNOWN`。
     以 **psutil cmdline 匹配为主、pid 文件为辅**；两者都拿不到时返回 `UNKNOWN`（**不是 False**）。
     ⚠ 把 UNKNOWN 当 DEAD 就是 2026-12-15 重复拉起事故的直接原因：
     IDE 沙箱内 `tasklist`/`psutil` 探测失效 → 误判全灭 → 每 60s 派生注定秒退的实例
     （scan/responder/qmt_heartbeat 各被拉起 27~33 次）。
  ② **探针自检**：`probe_self_test()` 先验证「探针能看到自己」，看得到才允许判断别人。
     失效时 watchdog **整轮跳过、不派生任何实例**，只写 `run/_daemon_ops.jsonl` 告警。
  ③ **独立心跳文件**：`write_heartbeat(tag)` → `run/heartbeat/<tag>.json`（原子写）。
     心跳**不再依赖日志 mtime**（日志不写 ≠ 进程没干活；这正是「心跳过期 529 分钟」误报源）。
     已接入 bridge / publish / scan / holdings_flow / qmt_heartbeat / responder / watchdog。
  ④ **退出码分类**：`classify_exit(rc)` → `5`=沙箱/权限拦截（**不是代码 bug**，要在系统终端启动）、
     `0`=正常、其它=真崩溃。让「后台停止」可归因。
  另配套：**失败退避表** `backoff_fail/backoff_hit/backoff_clear`（跨轮、跨日重置，
  60s→120s→240s…上限 15min），已接入 publish 的 tail/pool/pre/pre9/lunch/dw_lunch/learn/sum/etf 八个槽位
  —— 修掉 `pool` 槽位「失败不置标记且不 sleep = 原地死循环」与 `dw_lunch` 失败被永久静默跳过两个新病灶。
  **体检入口**：`python smalltools/daemon/daemon_ctl.py health`（探针自检 + 三态存活 + 心跳年龄 + 退避表 + 运维留痕）。
  **启动自验**：`daemon_ctl.start_one()` 拉起后等 ≤25s 确认「进程活着且心跳已建立」，
  秒退按退出码归因、未建心跳则终止（拦半死进程）；watchdog 自身在进循环前先写心跳以免被误判卡死。
  **运维手册**：`docs/background/守护健康运维.md`（故障处置 / 接入清单 / 退避表语义）。
  **ETF 发布进程内兜底（2026-12-16）**：`publish_candidates._inproc_etf_publish()` 直接
  `from fund_etf import etf_publish` 调 `ensure_fresh_cache()+run_live()`（不 spawn → 不被沙箱拦），
  消掉 `etf_publish_fail` exit=5 连环导致「当天 ETF 名单缺失」；adb 推手机留到下次正常子进程。
  **⚠ 2026-12-16 01:34 实测新坑（守护被「清扫」集体消失）**：4 个守护在 01:34:46~53
  **依次**（间隔 1~4 秒）停止写心跳，**无任何日志/退出记录、新进程也没起来**（心跳文件里还是原 pid），
  特征 = 外部强制结束整个进程组，不是自身崩溃。
  → 在 **IDE 会话里**用 `daemon_ctl.py restart/start` 拉起的守护，可能在几十秒后被宿主沙箱
  连坐清掉（**不是代码 bug**）。**拉起守护要用系统终端**，或用开机自启 vbs：
  `cscript //nologo "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\StockAnalysis守护.vbs"`。
  判断"是不是真死了"用 `daemon_ctl.py health`（看独立心跳年龄 + 探针三态），
  **别看日志 mtime**（日志不写 ≠ 进程没干活）。
- **QMT 日线新鲜度体检（2026-12-16）**：`python smalltools/qmt/qmt_dat_import.py --check`（只读）。
  回答「QMT 数据是 exe 补还是自动执行」：**两套数据、两套机制**——
  ① **PC 自己的 kline_store**（选股/回测的事实源）由守护**每天自动**补
  （腾讯源，`ingest/update_cache_inc.py`，09:00/15:25 槽位 + 进程内兜底）；
  ② **QMT 客户端本地 DAT**（`D:/QMT/datadir/{SH,SZ}/86400/*.DAT`）**只有 QMT 客户端自己能下载**
  （客户端「数据管理 → 历史数据下载」/ 自动更新开关），PC 代下需 `xtdata.download_history_data`
  → 要求 xtquant 独立服务端口，**本机 miniqmt 未开 → 代下不通**。
  实测（2026-12-16 01:40）：SH 2587 只里 **2578 只停在 2026-12-11**、SZ 542 只里 **478 只停在 12-09**
  → **没自动跟上**，必须去 QMT 客户端手动补到最新交易日。
  ⚠ `qmt_dat_import.py` 的方向是**反的**（把 QMT 的 DAT 补进 PC 库），别当成"给 QMT 下载"。
  影响面：只影响 **QMT 策略侧取数**（导出/回测信号），**不影响 PC 选股**（PC 用 kline_store）。
- **各周期峰值分档（2026-12-16，手册 §192）**：`usecase_bt_accuracy.aggregate()` 新增
  `peak0/peak1/peak2/peak5`（hi>0%/>1%/>2%/>5%）+ `med_hi`；样本 2008 全量 225 锚点/946 笔。
  **短线峰值 >1% 占 90.1%、>5% 占 46.3%、平均峰值 +6.97%、中位 +4.62%**，而收盘正确率只有 34.9%
  → **短线「收盘正确率低」不是选股差，是留不住**：短线按「当日高点卖/次日卖」（峰值口径）评估才对。
  中线 peak1 81.8%、长线 72.4%、基金 72.7% → 长线收盘正确率最高(76.7%)但兑现率最低(peak3 37.1%)。
  ⚠ 峰值是"事后最高价"= 上限，不是收益承诺（实盘要另跑组合级 A/B）。
- **exe 交易与运维新增两条命令（2026-12-16）**：`AutoQuant/ui/gui/trade_ops_tab.py`
  ① 日常巡检加「**守护健康体检**」(`daemon_ctl.py health`，新增解读分支 `analysis="daemon_health"`：
  探针自检/存活三态/退避表/最近 60 分钟运维留痕，**历史留痕不算当前故障**)；
  ② 异常处置加「**拉起 / 重启全部守护（含 watchdog 自愈）**」(`daemon_ctl.py restart all`)。
  ⚠ exe 要**重打包**才可见（`python AutoQuant/build.py --mode 1 --no-pause --kill`，会先关掉运行中的 exe）。
- **回测自分析 + 自动寻优引擎（2026-12-16）**：`smalltools/bt/self_optimizer.py`
  （入口 skill `.codebuddy/skills/bt-self-optimizer/`）。用户口径「回测时自我分析、自己搜索最优质算法、
  自我迭代优化、提高准确率、筛除噪点、提高盈亏比」。一次扫描采集候选+特征 → 离线网格搜索 →
  **组合级双口径 A/B** → 贪心迭代 → 落 `data/stats/` + `data/stats_archive/` + 手册（§190）。
  **六道门槛写死在代码里**：① **组合级**验证（信号级会骗人：剔票后由下一只补位）
  ② **双口径同向**（收盘 fwd5 与峰值 peak5/兑现≥3% 必须同时改善）
  ③ **不删票不加负增量**（组合口径用「每锚点 top5 收益**和**」，coverage 明显下降即否决）
  ④ **分段稳健**（前半/后半/近端三段都不得明显恶化）
  ⑤ **年度一致 + 单年主导否决**（≥60% 年份正向，且单年贡献占比 ≤50%）
  ⑥ **最小增量幅度**（组合 ≥0.20、峰值 ≥0.50，挡掉"全样本微正"的噪声）。
  **全量结论（2026-12-16）**：461 锚点 / 1945 候选 / 72 条假设**全部被否决 → 不新增闸门**。
  · drop 模式（贴顶硬否决）收盘 +0.62~+1.05 但峰值 −5.4~−6.0、coverage −0.7~−0.8 → **选择效应**，
    独立复现 §189.3「p60_on 负增量」；pen 模式（买入日贴顶标注扣分）收盘 +0.56~+0.76 但峰值仅 +0.06~0.18
    → 只改善收盘口径 = 脆弱，年度 13/19 正向但**单年（2021）贡献 32~36% 主导**。
  · 关键诊断：**候选层逐笔 PF 0.99（无正期望），组合层 +0.23% 全来自「取前 5」这一层**
    → 提升空间在**排序层**不在**筛除层**（与 §189.5「冷市场/冷板块只能靠选股池源头」一致）。
  · **引擎只输出建议不改生产**；采纳需另跑组合级 A/B 并经用户确认。
  · 离线复搜（改门槛不重采集，5 秒）：`python smalltools/bt/self_optimizer.py --from-json data/stats/self_optimizer.json`。
- **守护停机跨过 15:00/15:25 的补救（2026-12-14）**：当日尾盘选股与收盘补 K 线都不会跑。
  补 K 线必须在**进程内**跑（subprocess 会 exit=5）：
  `python -c "import sys;sys.path.insert(0,'smalltools');from ingest import update_cache_inc as u;u.main(['--force'])"`
  实测 711/861 成功后再拉剩余 305 只**全部 err**（晚间 WAF 限流），次日 09:00/15:25 守护会自然补齐。
- **休市不再退出守护（2026-12-14 根治，手册 §179.1）**：`publish/scan/holdings_flow` 休市日**不 `return`**，
  改调 `smalltools/daemon/rest_sleep.py::sleep_to_next_open()` 原地睡到下一交易日 08:00 再继续
  （每 5 分钟写心跳防 stale）。理由：休市退出后三条拉起路径全不成立（rest-wait 不常驻、
  08:55 计划任务因 `schtasks` 黑名单从未注册、watchdog 未常驻）→ 12-08/12-13/12-14 连续三次
  「周一 08:00 三守护全停」。`watchdog` 已纳入 `DAEMONS`（`always=True` 休市日免跳过）并随登录自启拉起；
  ⚠ watchdog 在 **IDE 沙箱内不work**（派生不出存活子进程 + `tasklist` 探测秒退 → 会误判全没在跑），
  必须在系统终端/登录自启里起，验收看 `_daemon_watchdog.log` 只应有「启动」一行。
  另 `stale_limit()` 午休（11:30-13:00）单列 120 分钟，否则空闲 publish 会被判 stale 反复重启。
- **K 线补齐不再静默失败（2026-12-14，手册 §179.2）**：`run_prep` 下载步遇 `exit=5`/超时不再只
  「降级沿用旧缓存」，改调 `publish_candidates._inproc_update_kline()` **进程内**跑
  `ingest.update_cache_inc.main()`（不 spawn，绕开沙箱限制）；15:25 收盘补 K 线同样兜底。
  补完必打 `[K线覆盖] 全池 N / 最新日 / 落后 M`，落后即 `ops_note` 留痕。
- **用户自选票必须能进 PC 库（2026-12-14，手册 §179.3）**：APK 自选上行改**黑名单**
  `SYSTEM_ONLY_SOURCES={auto,system,pc_push}`（原白名单把 `highdiv/resonance_ambush/shortterm`
  共 23 只挡掉）+ `StockApp` 冷启每日补传一次全量；PC `add_kline_codes._watch_codes()`
  读 `watch_pool.json` ∪ `picks/watchlist.json`（自选镜像）。
- **data_api :8888 已修（2026-12-14）**：`AutoQuant/ui/data_service.py` 的 ImportError 兜底
  需把 `AutoQuant/ui` 自身加入 `sys.path`（本仓库无 `autoquant` 包），否则 bridge 用
  `cwd=AutoQuant` 拉起必失败、`:8888` 不监听、APK 远程命令全废。
- **盘前情报板块动量（2026-12-08，双端）**：`smalltools/sector/sector_momentum.py`（本地日K等权，
  ret3/ret5/ret20+连涨）；`daily_intel.verdicts()` 第⑨条把「ret3≥1.5% 且 ret5>0 且连涨≥2」的板块
  列为利好（ret3≥3 记「强」），正文加「八、A股板块动量榜」，JSON 增 `momentum` 字段。
  APK `DailyRhythmEngine.boardMomentum()` 同口径镜像并在 `runSlot` 合并；两端 `BOARD_POOL` 同批补「白酒/消费」。
  起因：规则表只看宏观（油/加息/美元/CPI/港股），白酒这类无宏大叙事的板块启动时盘前永远漏报。
- **回测持仓天数（2026-12-08）**：`usecase_bt_accuracy` 每笔带 `days`，汇总表输出「均持日/中位日」；
  历史明细用 `--recompute-days` 复算（短2.7 / 中26.0 / 长168.6 / 基金30.5 交易日）。
- **短线持仓出场（2026-12-08，挂 holdings_flow 每 10 分钟）**：`smalltools/live/short_t_exit.py`
  `T_EXIT_MODE=hold5|partial|off`（默认 **hold5** = 持满 5 个交易日到点清仓 + −6% 灾难止损；
  `partial` = 旧 +1%/+3% 分档 + −3% 止损 + 1.5% 回撤）。两窗口 A/B（3968 / 3069 笔）PF 0.98/1.21 → **1.25/1.57**，
  均值 −0.02%/+0.22% → +0.63%/+1.08% → **「分档兑现」是负期望改造，不要再当默认**；止损从 −3% 放宽到 −6%
  只损失 0.1~0.2pp 但保留灾难保护。ETF/LOF/可转债（代码 5/1/9 开头）直接跳过：不做短T、趋势持有
  （用户原话「ETF 我们不是做超短线的」）。`T_EXIT_GUARD=report|on` 只标注强趋势/龙头，hold 模式下不叠加
  （延长到 10 日尚无独立 A/B）。守护入口 `daemon/holdings_flow_daemon.py::_short_t_exit_once`
  （`SHORT_T_EXIT_INTERVAL=600` 交易时段 10 分钟一次，`SHORT_T_EXIT_AUTO=on`，真卖出仍需 `TRADE_LIVE=1`）。
  回测 `smalltools/bt/t_exit_guard_bt.py`，手册 §156/§156.1。
- **做T低吸位置拐点闸**（2026-12-01）：`smalltools/t/t_position_gate.py`（PC 单一事实源）↔ APK  `strategy/trade/PositionGate.kt` 同式镜像；读数 BB%b/OBV5/SKDJ-J/RSI6/WR10，超买否决
  `%b>0.85 或 J>100 或 RSI6>80`，波谷确认 `%b≤0.30 且 J<20 且 RSI6<35 且 WR10>70`。
  开关 `POSITION_GATE=report(默认,只记读数)\|on(超买 T_BUY→HOLD,置信×0.5)\|off`。
  全量 A/B（603 笔）：超买组 fwd10 −2.38%/胜37% vs 放行 −0.73%/胜44%，方向支持减亏但幅度小，
  **保留 report 不切 on**，待真实推送前向收益复核。回测 `t_position_gate_bt.py`，复盘文档
  `docs/选股思路/03_技术形态与量价/低吸拐点闸_复盘与扳机清单.md`。
  **⚠ 订单层（建仓 `generate_orders`）超买否决已证伪，不要再接**：`order_pos_gate_bt.py` 全量
  126453 候选，超买组 fwd5 +0.52% 反而高于放行 +0.38%，剔超买整体 fwd5 0.42%→0.38%（负增量）。
  位置拐点闸只用于做T低吸腿；建仓择时仍由大盘闸/pos60/趋势/形态/口诀把关，APK `GenerateOrdersNode`
  不镜像此闸。汇总 `smalltools/records/order_pos_gate_bt.json`。
- **强势追涨/打板规则**（2026-12-01 骨架，默认 off）：`smalltools/screen/momentum_chase.py`，与低吸型
  首板闸 `first_limit_gate.py` 并列不混用；前置=大盘非 CRASH+板块净流入>0 且站上 MA20；否决=
  连板≥3 / %b>0.90 / J>100 / RSI6>80 / MA20下行 / 放量长上影；分 auction(高开2~5%回踩不破)/
  limit(1~2板回封+封单比+龙头)；试错仓≤10%、止损 Entry−2ATR 或破分时均线。**竞价回踩/封单比需
  日内分时盘口数据，本地日K无法复现，待 A/B 验证后再落生产；切 on 前 APK 必须同式镜像**（source
  与低吸链分开记账）。
- **模型锁定（仅限 CodeBuddy 对话）**：CodeBuddy 客户端的模型选择器锁定 DeepSeek 并取消 Auto
  （Auto 会路由到其它模型，是积分消耗过快的主因），详见 `skills/deepseek-enforcement.md` §5。
  ⚠️ **仅约束 IDE 里的 Agent 对话**：exe / smalltools / APK 内部的 AI 调用**可用任意厂商**
  （火山方舟 / 通义 / 硅基流动 / 智谱 / 讯飞等，见 `smalltools/ai_config.py`），
  禁止以"只用 DeepSeek"为由删改这些端点——2026-09-19 用户明确澄清。

## 3.2 APK 后台自动选股守护（2026-11-06 定稿）

- **PC = 主算（优先），APK = 同算法独立实现**（2026-11-10 用户口径澄清，覆盖此前「唯一主算 / 跟随者」表述）：
  PC 有 714 只全历史 K 线 / 拟合 / 宏观情报 / COS，是**最主要**的算者；APK **默认优先**消费
  `push_latest.json`（PC 已并入 9:25 竞价直达票），但**不是纯消费者** —— 文件缺失 / 非当日 / 解析失败时，
  APK 必须用本机 `daily_snapshot` 跑**完整同口径算法**本地 DAG 兜底，具备独立运行能力。
  ⚠ 四大功能（选股/做T/解套/回测）新增或修改算法，**必须双端镜像**：PC `smalltools/_*.py` ↔ APK Kotlin
  同名同式（参数/公式/列结构/判据一致），禁止以「APK 是跟随者」为由跳过 Kotlin 实现
  （2026-11-10 首板三闸曾踩此坑，当日补上 `FirstLimitGate.kt`）。
  source 标 `auto_pc_*` / `auto_auction_*` / `auto_local_*`（含 `auto_local_first_limit`）——
  两端各自算的结果用不同 source 前缀**分开记账**避免污染胜率台账，而不是禁止 APK 独立算。
- **竞价数据是单端例外（2026-12-07 用户确认）**：9:25 竞价快照（委托/量比/gap/封单）只有 PC 有数据源，
  APK **没有竞价行情通道**，故「集合竞价龙头 v3.0」算法只在 PC 实现
  （`core/auction_feed.py` + `smalltools/screen/auction_leader.py`），APK 只消费 `push_latest.json`
  里的竞价直达票并打 `auto_auction_*` 标记，**不本地镜像竞价算法、不自行补算 gap**；
  本地 DAG 兜底只跑日线同口径链（`auto_local_*`），不伪造竞价票。
  这是**数据层**单端例外，不是算法层例外；其它算法新增/修改仍按上条双端同式镜像执行。
  详见 `docs/architecture/双端总览.md`「2026-12-07 集合竞价龙头 v3.0 的双端分工」。
- **守护入口**：`StockApp`(Application) → `AutoPickDaemon`（应用级 scope，不绑 Activity lifecycleScope）
  + `AutoPickForegroundService`(START_STICKY + 常驻 WakeLock) + `BootReceiver` + `AutoPickWatchdogWorker`(15min 兜底)。
- **节奏规范**（移植 PC `publish_candidates.py`）：`AutoPickRhythm` 墙钟对齐 / 跨日重置 / 段首必跑 /
  唤醒补跑 `>= interval-30s` / **finally 必须 markRound（失败也标记）** / 推送指纹去重 + 空池节流 /
  COS 15min 限频 / 盘中只轻活，收盘后 `afterClose` 做参数回流 + 胜率回写 + 上传。
- **开关**：设置页「⚙ 后台盘段守护」面板（总开关 / PC 主算优先 / 自动做T / 本地兜底启用首板三闸 / 轮间隔 / 忽略电池优化 / 立即跑一轮）。
- **打分口径**：`PhaseScoreNode` 已接 `StockCheckPipeline.analyzeSnaps` 六项严选，与 PC
  `_phase_core.phase_score` 对齐；`scorePct` 与 `minScore` 串联；短线 minScore=15。改任一端必须同步另一端。
- 结论与统计见 `docs/量化统计与算法手册.md` §43。

---
## 4. 本会话已读取的「大文件」摘要（不要重复读）

读取过的文件如需再次引用，按下方摘要复用，**除非明确要求看新内容**：

| 文件 | 大小 | 已读摘要 |
|------|------|----------|
| `smalltools/offhour_watch.py` | 12KB | fed/cn/eu 分类 + ≥3 命中才 MAJOR；push=False 只采集存池；append/drain_news_pool |
| `smalltools/news/daily_intel.py` | 62KB | snapshot/run_slot 加 prefetched；collect_news 走权威源 + drain_pool；其余未读 |
| `smalltools/news_watch.py` | 14KB | collect_ext（气候/外媒/名人/研报）+ collect_authoritative（六类权威源）；源级 5min 缓存共享（同轮不重复抓同源）；全源留档 `records/_news_links.jsonl`（url/标题去重，上限 20000），`--links N` 查看 |
| `smalltools/market/market_scan.py` | 30KB | DEFAULT_INTERVAL=3600；run_once(push=)；非交易时段只采集 |
| `smalltools/event_kb.py` | 3KB | mtime cache 已实现；EVENT_JSON=app/.../event_library.json |
| `smalltools/publish_candidates.py` | ~400KB（分段读） | 2640 行 `_macro_events_lines`；4676 行 `_offhour_watch_until`；其余分段 |
| `.codebuddy/skills/stock-daemon/daemon_start.ps1` | 1.6KB | 启动前 Rotate-Log 归档，保留 7 份 |
| `app/src/main/assets/macro_events/event_library.json` | 12KB | 事件类型 + 实例；magnitude 0~2；窗口 start/end |

## 5. 推送/事件卡已知要点

- 美联储决议日自动追加 `rate_cycle_card`（深度利率卡，pre8/pre9/offhour 触发链），方向判定用关键词计数防多条快讯混合误判。
- 机构保送门禁（`InstBuyRecentNode.kt` / `_inst_buy_recent`）：香港中央结算（代理人）≠ 北向，双端排除。
- **持仓基线 2026-12-07**（用户口径「算法大改，从今天重新记」）：PC 侧
  `data/_holdings.json` / `holdings_accounts.json` / `quant_holdings.json` /
  `_auto_positions.json` / `AutoQuant/holdings.csv` / QMT 模拟持仓 / 手机云镜像
  `real_positions`+`holding_accounts` 全部清空，备份 `tmp/holdings_backup_20261207/`，
  基线标记 `data/holdings_baseline.json`。APK 本机 Room 需用户在「🧹 清空持仓」手动清（无 adb 设备）。
- **选股时刻+价格记录（2026-12-07）**：`smalltools/pick/pick_round_ledger.py` 在
  `push_bundle.publish_push_bundle()` 统一出口写
  `data/selection_records/engine_live/pick_round_ledger.jsonl`（ts/minute/picks[].price），
  并挂 `push_latest.json` 顶层 `pick_meta`；APK `PcCandidateBridge` 读它落
  `ai_selected_stock.created_at/buy_price`。旧的 `pick_ledger.jsonl` 仍是 15:00 自检日账本，
  两者不互相替代。

## 6. 用户工作习惯（用以判断响应方式）

- 中文交流，简洁回答优先；技术结论直接说，不绕弯。
- 用户每次"全部优化"代表**全部推进并验证**，不要只挑部分。
- 用户希望守护进程**始终在跑**——守护停掉后立刻重启。
- 表格化复盘（review slot）= PNG 文件 `data/review_tables/`。
- **选股/板块「思路」在哪查**：用户提到 思路 / 选股思路 / 板块思路 等，优先去 `docs/` 下找——
  `docs/选股思路/` 子目录（原始笔记归集，`README.md` 为索引，按 `01_板块与资金流 / 02_量化模型与系统 / 03_技术形态与量价 / 04_板块专题 / 05_风控与运维` 五类，已统一为 .md）；
  顶层综合文档已并入选股思路目录：`docs/选股思路/选股思路.md` / `docs/选股思路/板块分析思路.md` / `docs/选股思路/02_量化模型与系统/策略体系完整分析.md`（`docs/选股思路/选股口诀.md` 为口诀总集）；
  另：`docs/量化统计与算法手册.md`、`docs/战争油价黄金美元加息统计.md`、`docs/油价黄金每日复盘.md`、`docs/分红填权贴权统计.md`、`docs/复盘记录.md` 为统计/复盘脚本的**硬编码写入目标**，须留在 `docs/` 根目录（勿移走，否则脚本写不进）。
  相关 agent skill：`.codebuddy/skills/sector-picks`、`sector-hunter`。
- **APK 界面控件尺寸（2026-10-28 定规）**：一律「刚好覆盖文字」—— 按钮压掉默认 `minHeight/minWidth`，
  横向 padding ≤10dp、纵向 ≤4dp，参考 `EtfHoldingsFragment` 控制条；折叠区点标题即展开、**不加 ▶/▼ 三角**。
  详见 `.codebuddy/skills/apk-ui-style/SKILL.md`。

## 3.1 选股链路分工（2026-11-04 定稿，覆盖此前"全局开关"口径）

- **长线 → 四相五层链**：`phase_long_{bullish,oscillation,bearish}`（PC `usecase_screen.py` +
  APK `UseCaseLoader.resolvePhaseId` / `AutoPickScheduler` 均已硬切）。
  依据：长线四相净值 **1.06** vs 三态 **0.61**（三态长线 18 年负收益、胜率 47.1%）。
- **短线 / 中线 → 三态链**：`short/mid_term_{bullish,oscillation,bearish}_pipeline`。
  依据：短线三态 20 日净值 **4.27** vs 四相 2.85（5 日 7.70 vs 1.46）；中线打平（1.35 vs 1.24）。
- **已删除**：`long_term_pipeline.xml`、`long_term_{bullish,oscillation,bearish}_pipeline.xml`、
  `long_term_usecase.xml`、`long_term_period_usecase.xml`（备份 `data/_deleted_20261104/`）。
  连带清理：`complete_closed_loop_usecase.xml` / `direction_usecase.xml` 的长线步骤、
  `gen_env_pipelines.py` 的长线 spec、`phase_migration_map.py` / `generate_diagrams.py` 引用。
- **已移除**：选股页「四相/三态」胶囊开关 + prefs `strategy.phase_chain`（不再允许手动切）；
  PC `usecase_screen.py` 的 `PHASE_CHAIN` 环境变量同步废弃。
- **四相 C 相新增三态加权层**（2026-11-04）：`n_vp` 量价 → `n_boost` 板块 → `n_reversal` 反转 →
  `n_channel_weave` 通道软罚，D 相 `srcNode=n_channel_weave`。只加权/只罚分不剔除。
  节点取候选统一走 `_in_or(ctx, inputs, *keys)`（inputs 优先），否则四相没有 `n_merge` 会静默空转。
  A/B 开关：`PHASE_LEGACY_WEIGHT=0` = 退回纯四相（C2 原生分）；变量名沿用旧称，含义是「三态加权层」。


## 3.3 最近三个月回测拟合与结构化链路（2026-11-07）
- 回测/拟合主基线一律查 data/backtest_accuracy/；本次三个月窗口结论见 docs/量化统计与算法手册.md §48 与 data/stats/recent3_fit_20261107.json。
- 三个月只有 3 个月度锚点，候选门槛 applied_to_production=false；禁止把 usecase 正确率/盈亏比与台账合格率/盈亏比横向相减。
- PC 远程 candidates 推送前走 _push_bundle.publish_push_bundle 统一出口；APK 由 PushBundleIngest 统一消费 push_latest 并写 quant_auto（pc 精选），不再三处各自 refine。
- APK 后台自动选股结果写 ai_selected_stock + main（apk 精选），并上行 apk_picks_latest.json；PC cloud_download.sync_apk_picks_latest 每轮同步到 data/apk_picks/orders.jsonl。
- 架构地图：生成文档由 smalltools/arch/arch_map.py 刷新；链路说明见 docs/architecture/双端总览.md、docs/background/后台服务.md。

## 3.4 2026-11-07 口径修正、黄金图与 APK 悬浮提醒
- **「最近选了几只票」以实际推送表为准**：`usecase_bt_accuracy.py` 是月度锚点引擎回测（3 个月 3 锚点→2 笔），不代表实际选股数。统计真实推送票走 `smalltools/pick/pick_accuracy_real.py`（吃 `data/round_tables/*.csv` + APK 订单 + 2008 起历史台账），结论见 `docs/量化统计与算法手册.md §49`：最近 3 个月 366 只 D+5 合格率 34.5%/盈亏比 0.78，2008 全历史 26287 条 D+5 48.8%/1.48。
- **PC/APK 轮间隔已对齐 10 分钟**：`daemon_ctl.py` 的 publish 显式传 `--interval 600`，`publish_candidates.py` CLI 默认 300→600，与 `AutoPickRhythm.DEFAULT_INTERVAL_MS` 及 daemon 时刻表注释一致。`AutoPickRhythm.nextWakeAt()` 唤醒点补齐 09:00/15:00/15:10（对齐 PC `_next_slot_at()`），保留 APK 独有 15:20 afterClose。
- **maosheng 悬浮设计已移植**：`origin/maosheng` 的 `SsaAlertOverlayService/View` 骨架（授权自检 / 小浮窗 marquee / 展开表格 / 拖拽 / 前台服务 / 退后台才显示）落成 `service/PickAlertOverlay{Service,View}.kt` + `PickAlertStore.kt`；数据改为 PC 主算 `filesDir/push_latest.json` 的 picks/tplan（dev 端无 SSA 体系）。开关与授权按钮在 `SettingsFragment.setupDaemonControls()`，`MainActivity.onStop/onStart` 启停，`PushBundleIngest.ingest()` 成功后调 `render()` 即时重绘（只重绘不下载，避免递归）。
- **两张大盘图并入黄金**：`index_market_chart.py` 以 `AutoQuant/data/cache/macro_gold.csv`（COMEX GC，OHLC）为第 6 条序列，`_gold_series()` 按 A 股交易日 ffill 对齐（不缩短窗口）；归一化折线图与同轴真实点位日K蜡烛图都带黄金，量级 1000~4000 美元与指数点位接近故共用一根 Y 轴。缓存 `data/index_gold.json`。
- **盘前 pre_pick 空列已修**：根因是 `_daily_intel._save_json_intel()` 只落 5 个字段而候选表要 10 列，且 09:00 空 picks 覆盖 08:00 结果。现落 `PICK_FIELDS` 全字段 + `enrich_picks()` 用 kline_store 兜底 + 同日空池防覆盖；`_publish_candidates._pre_market_pick_table()` 再空池时回退渲染 `push_latest.json` 的 19 列主表。
- **四类推送演练**：`smalltools/push/push_drill.py --push`（盘前/盘中选股/盘中总结/收盘总结），非交易日靠 `PUSH_DEBUG=1` 放行门控，结果落 `data/stats/push_drill_YYYYMMDD.json`。
- **个股详情页导航（2026-12-01）**：详情走独立 `ui/StockDetailActivity` 承载 `StockDetailFragment`；各入口统一用
  `StockDetailFragment.buildIntent(ctx, code, name, ...)` 后 `startActivity`，**禁止**再用
  `replace(android.R.id.content, fragment).addToBackStack(...)` 顶掉主界面 ViewPager（那样返回键弹出详情后
  回退栈为空，MainActivity 直接 finish，表现为按 back 退出 App）。`StockDetailNavigator` 的两个方法、
  守护弹窗回调、`StockSearchCardUI.openDetail`、详情页内相似股自跳转均已改走 Activity。
- **守护候选列表结构化标注（2026-12-01，落库加列）**：`ai_selected_stock` 新增 `wave_level`（六维波谷
  级别 S/A/B，空=未达级）/ `dividend_tier`（股息档位，预留，暂空）/ `resonance`（0/1 共振标记）/
  `resonance_strength`（共振强度）四列；Room v34→v35 迁移（`MIGRATION_34_35`，ALTER ADD COLUMN +
  try/catch 防半迁移残留）。WBO 短线路径由 `WboShort.Pick` 带出 `WaveSixDimScore.evaluate().grade` 与
  `resStrongBuy` 的活跃/强度；PC 主算桥按 code 归一化关联 `readWaveAlerts()` 填 wave_level；其余落库路径
  （DAG 主链/首板/缩量反包等）列留默认空，弹窗空值不展示。`DaemonStatusDialog` 行尾拼 `（波谷S 共振×3）`。
  股息档位后续从 `dividend_local.json` 快照回填；新落库算法需双端镜像标量口径。