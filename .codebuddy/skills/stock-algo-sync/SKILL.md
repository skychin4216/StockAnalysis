---
name: stock-algo-sync
description: StockAnalysis 算法源码与双端同步架构（选股/做T/解套/回测 四大功能）。当用户提到 exe/apk 共用算法、smalltools 算法源、开发流程 smalltool回测→apk适配、或问"exe 能共用 smalltools 么"时使用。强调：exe 直接 import smalltools（不重写），只有 APK(Kotlin) 需镜像算法。
---

# 算法源码与双端同步架构（StockAnalysis）

## 第 0 步：引用 vnpy / qlib 之前必读

涉及 vnpy / qlib 的任何算法（LGB/LightGBM、Alpha158、Topk/TopkDropout、BM/Black-Litterman、
条件单/StopOrder/移动止损、`_bt_2020` 回测口径）时，**先读**：

1. `docs/选股思路/02_量化模型与系统/vnpy_qlib算法手册.md`（口径/公式/命令）
2. `docs/选股思路/02_量化模型与系统/vnpy与qlib可挖掘清单.md`（哪条✅已上生产 / 🟡只研究 / ⬜待挖）

两份文档是「已落地 vs 仅方案」的唯一事实源，不要凭记忆答成"已实现"。
配套 skill：`vnpy-qlib-algo`。

## 要找 maosheng 分支的代码？

**先加载 skill `maosheng-branch-map`**（`.codebuddy/skills/maosheng-branch-map/SKILL.md`）。
要点：本地 `maosheng` 是 2026-09-21 旧快照，**最新代码在 `origin/maosheng`**，
只读用 `git show/git grep origin/maosheng`，禁止 checkout（会污染 dev 工作区）。
SSA / 三层做T / 情景风控 / 相空间 / ARMA / VCP 全部只在 maosheng，dev 只有精简版 `smalltools/_ssa.py`。

## 单一事实源（务必遵守）

| 端 | 角色 | 算法来源 |
|---|---|---|
| **smalltools/（Python）** | **四大功能算法单一事实源** | 选股 / 做T / 解套 / 回测 的唯一实现处 |
| **exe（AutoQuant / PyQt GUI）** | 直接 import smalltools | **四大功能编排逻辑不重写**；把 `smalltools` 加进 `sys.path`（`run_gui.py` / `app.py`），各 tab `import _xxx` |
| **APK（Kotlin）** | 唯一需镜像算法的端 | 跨语言无法 import Python，在 `app/src/main/java/.../strategy/...` 重写等价逻辑（`MarketSupport` / 各 `*WorkbenchFragment` / `NodeRegistry`） |

> 结论：**exe 天然共用 smalltools**（同进程 Python）。只有 APK 因为跨语言才重写。
> 不要在 exe 里另写一套「选股/做T/解套/回测」编排逻辑——改 smalltools，exe 自动受益。
> **例外（允许）**：极小的纯数学/指标辅助（如 `autoquant/technicals.py` 由 `smalltools/_technicals.py` 移植）可能为打包便利在 exe 包内镜像一份，但**必须保持口径与 PC/推送一致**，且不得承载四大功能的编排。

## 四大功能共享纪律

选股 / 做T / 解套 / 回测 的 exe 与 smalltools **共用同一份算法**：

- 新增/修改算法 → 先改 `smalltools/`，exe 直接 import 即生效。
- 需两端都生效时：
  ① **Python 端** = `smalltools/` 模块（exe 自动共用，无需改 exe 逻辑）
  ② **Kotlin 端** = APK 镜像实现（保持参数、公式、列结构、口径与 PC 一致）
  ③ **exe 打包** = `AutoQuant/build_exe.bat` 必须 `--add-data` 打包 `smalltools/`（含 usecases），且 `--hidden-import` 所有被 GUI import 的模块，否则 frozen 态 import 失败（`ModuleNotFoundError`）。

## 四周期选股映射：唯一事实源（2026-12-20，防再次漂移）

**事故**：`AutoQuant/usecase_screen.py`（PC 生产）、`smalltools/bt/usecase_bt_accuracy.py`（回测）、
`smalltools/workbench/quad_refresh.py`（exe 四周期刷新页）曾各自手抄周期→usecase 表。
PC 生产 12-08 已切 WBO，quad_refresh 到 12-20 仍跑 `short_term_period`/`mid_term_period`，
导致 exe 展示与 APK/生产/回测口径不一致；同型 bug 已在长线回测上发生过一次（写死 oscillation）。

**唯一事实源**：`app/src/main/assets/usecases/usecase_period_map.py`

| 周期 | usecase | 说明 |
|---|---|---|
| short | `wbo_short` | WBO 主战场，生产短线不再走三态路由 |
| mid | `mid` | 中线三态（bullish/oscillation/bearish 由 XML `if` 路由） |
| long | `phase_long_{stake}` | 四相五层，stake 由大盘 regime 动态选 |
| fund | `etf_five_condition` | 基金/ETF 同一页；period 参数仍走 `mid` |

三入口一律调用 `resolve_usecase()` / `stake_of()` / `period_param_of()`，**禁止再写本地
`PERIOD_USECASE` 表**。A/B 回退开关（`BT_SHORT_USECASE=legacy` 等）只允许显式指向旧链做同窗口对照，
不得成为默认口径。

**改完必跑（强制）**：
```bash
python app/src/main/assets/usecases/usecase_period_map.py --check
```
该自检同时验证：三入口都引用唯一映射且无本地副本；映射指向的 XML 全在；
已删老 usecase 未复活；APK `UseCaseLoader.kt` 的长线四相别名、三态 period 别名、
`FundQuantFragment` 默认 `etf_five_condition` 都与映射一致。
Selftest 失败必须修到通过，再做 `py_compile` / `compileDebugKotlin` / 回测 / exe 冒烟。

> 不要为了“统一”把 `usecase_screen.py` 和 `quad_refresh.py` 合并成一个文件：
> 前者产 `dag_screen_latest.json` 供 PC 推送，后者产 `data/quad_refresh/<asof>.json` 供 exe UI；
> 缓存/短宇宙/网络预算/调用方都不同。统一的是**会漂移的那张映射表**，不是整个文件。

## 四相选股链：两端共用同一份 5 层 XML（2026-11-01）

`assets/usecases/phase_a_prior / phase_b_screen / phase_c_score / phase_d_veto / phase_e_exec`
+ 10 个 `phase_*_usecase.xml` 是**两端共用**的（PC 与 APK 读同一份 assets）。

| 位置 | PC（单一事实源） | APK（镜像） |
|---|---|---|
| 节点实现 | `usecase_pipeline.py` 的 `_register_phase_nodes()` → `smalltools/_phase_core.py` | `topology/nodes/PhaseNodes.kt`（4 个 Node 类） |
| 算法 | `_phase_core` / `_phase_factors` / `_sector_launch` / `_gsp_diffusion` / `_market_env.state3` | `topology/nodes/PhaseAlgo.kt`（一比一镜像） |
| 板块扩散 | `_gsp_diffusion.board_features` | `strategy/gsp/SectorResonanceEngine.analyze`（同源） |
| 周期档位 | `_phase_core.PERIOD_TUNE` / `PERIOD_DEF` | `PhaseAlgo.PERIOD_TUNE` / `PERIOD_DEF` |

**改算法顺序**：先改 `smalltools/` 并跑 `_phase_factor_bt.py` / `_bt_2020.py` 验证 → 再改 `PhaseAlgo.kt`
→ `gradlew :app:compileDebugKotlin`。APK 没有回测能力，反着改必然两端分叉。

⚠ **两端都不能"想当然"的三点**：
1. **层 XML 里不要写周期参数**（minBars/maxDrop20/c1MaxOut/chasePos/expScale/wLaunch/launchSign），
   写了就永远用 XML 值、`PERIOD_TUNE` 档位失效。要改就写进 usecase 的 `<config>`。
2. **`launchSign` 三周期统一 +1**，强度只调 `wLaunch`。历史上"sign 取 −1"的结论产自行业映射覆盖率
   仅 30.8% 的时期，已翻案（见 `docs/量化统计与算法手册.md` §30 复核定案）。
3. **E 相 `n_orders` 是根节点**（5 层是 5 条独立 pipeline），必须靠 `sourceNode="n_veto"` 从
   stageOutputs 取上游 —— APK 的 `GenerateOrdersNode` 已为此新增 `sourceNode` / `orderTypeExplicit`。

## 开发流程（用户 2026-10-14 明确约定）

1. **smalltool 回测验证**：在 `smalltools/` 写/改算法，先跑回测确认无误
   （如 `bt/bt_2020.py` / `bt/ab/consensus_bt.py` / `bt/forward/bt_d5.py`）。
2. **适配 APK**：把验证过的算法镜像到 Kotlin，保持参数/口径/列结构一致；
   `gradlew :app:compileDebugKotlin` 必须 BUILD SUCCESSFUL。
3. **exe 共用**：exe 直接 `import` smalltools 模块（无需重写）；确认 `build_exe.bat`
   已含该模块的 `--hidden-import`（**必须包限定名**，如 `screen.quality_gate`）。

### 新增文件放哪 / 怎么命名（2026-12-03 用户要求）

- 算法脚本 → `smalltools/<功能>/`（如 `signals/` `screen/` `phase/` `t/`），每个目录有 `README.md`。
- **新增文件、文件夹、变量、函数、类、字段、参数一律不得以下划线 `_` 开头**（2026-12-24 扩展到代码标识符，详见 `tmp-file-hygiene`）。历史遗留（旧 `_xxx` 文件名与标识符、`records/`、`data/stats_archive/` 等）保留兼容、不主动全仓改名。
- 临时脚本 → 仓库根 `tmp/`；测试输出/日志/图表 → 仓库根 `output/`（图落 `output/diagrams/`）；**禁止**再写进 `smalltools/`。
- 路径常量只用 `TOOLS`（smalltools 根）/ `ROOT`（仓库根），不要写 `os.path.dirname(__file__)`。


## 🔒 凭据/密钥纪律（2026-12-13 阿里云 AccessKey 泄露后用户明确要求，最高优先级）

**任何密码、AccessKey、Token、密钥、账户信息，必须先加密/外置，再提交 git。禁止明文进仓库。**

- 明文凭据（AccessKeyId/Secret、密码、token）一律**不写进任何被 git 跟踪的文件**
  （`.py`/`.json`/`.txt`/`.md`/`.properties`/`.kt`/`.xml`/`.bat`/`.ps1` 都不行）。
- 正确做法（按优先级）：
  1. **环境变量**：`ALIBABA_CLOUD_ACCESS_KEY_ID` / `COS_SECRET_KEY` 等，代码里只读 `os.environ`；
  2. **仓库外凭据文件**：如 `~/.alibabacloud/credentials`、`AutoQuant/quant_secrets.py`（已被 git-crypt 或 ignore 保护）；
  3. **git-crypt 加密**：仓库已有机制（`.gitattributes` + `git-crypt`，密钥在 `.git/git-crypt/keys/default`，
     备份 `C:\Users\sky1c\git-crypt-key-stockanalysis`）。新增敏感文件必须：
     - 在 `.gitattributes` 加 `<path> filter=git-crypt diff=git-crypt -text -merge`（末尾一行，避免被 `*.py eol=crlf` 覆盖）；
     - 提交前用 `git check-attr filter -- <path>` 确认输出是 `git-crypt`；
     - 用 `git crypt status` 确认该文件已加密。
- **提交前自检**（每次 commit 都做，尤其是整合外部目录时）：
  ```bash
  git grep -n -iE "LTAI[A-Za-z0-9]{12,}|accessKeySecret[[:space:]]+[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}| sk-[A-Za-z0-9]{20,}|password[[:space:]]*[:=][[:space:]]*['\"][^'\"]{8,}"
  ```
  有命中就先移除/外置再提交。整合 `external/` 等第三方目录时**必须**先扫一遍。
- **历史已泄露的处理顺序**：① 去服务商控制台**吊销/轮换**密钥（最紧急，删文件不等于吊销）
  → ② 工作区移除明文 → ③ 再决定是否重写历史（破坏性，需用户确认）。
- 2026-12-13 事故：`external/ai_backend/阿里云百炼.txt` 把阿里云 AK+Secret 明文提交进 git 并推两仓，
  触发阿里云安全告警。根因是整合 external 时只排除了 `node_modules/密钥/日志` 却漏了这个 txt。

## 验证清单

- **APK**：`gradlew :app:compileDebugKotlin` → BUILD SUCCESSFUL（0 error）。
- **exe**：`python -m py_compile` 或 `python -c "import <module>"` 通过；确认改动是 **import** 而非复制，smalltools 改了 exe 自动吃到。
- **双端一致**：列结构 / 参数 / 公式 / 抄底口径等对齐（参考 AGENTS.md §3 与两端同名 tab）。
- **四周期映射**：`python app/src/main/assets/usecases/usecase_period_map.py --check`（改 usecase/映射/APK 路由后必跑）。
- **回测正确率（改了 XML/usecase 后）**：`python smalltools/_usecase_bt_accuracy.py --start 2020-01-01 --step 2`
  → 用生产同一份 `assets/usecases/*.xml` 跑三周期+基金；基线对比数据在 **`data/backtest_accuracy/`**
  （`history.jsonl` 每次一行、`latest.json`、`README.md` 口径说明），`--compare` 直接看历史。

## 回测基线在哪找（2026-10-25）

| 问题 | 去哪 |
|---|---|
| 「改了 usecase，正确率变好没？」 | `data/backtest_accuracy/history.jsonl`（usecase 口径主基线） |
| 只看历史对话对比 | `python smalltools/_usecase_bt_accuracy.py --compare` |
| legacy 粘合链旧数字 | `smalltools/records/bt_2020_summary.json`（`_bt_2020.py`） |
| 单信号/闸门统计（不是整套正确率） | `data/_<signal>_bt.json`，如 `nine_turn_market_bt.json` |

比对前先核对 `window`(start/end/step) 与 `engine_fp`：窗口/引擎不同只能看方向，不能比具体 pp。

## 踩坑备忘

- 本环境对 `.py` 写入偶有「假成功 / 跨进程回滚」：改完必须**另起进程**读回验证
  （`python -m py_compile` 或 grep），不要只信工具返回 success。
## 双仓推送策略（2026-12-13 用户明确口径，必须照做）

`E:\Android\StockAnalysis`（branch `dev`）有两个 remote，分工不同：

| remote | 仓库 | 角色 | 推什么 |
|---|---|---|---|
| **`alpha`** | `skychin4216/AlphaQuantSystem.git`（私有） | **主线仓** | 本地 dev **全部代码，含 `core/`** → `git push alpha dev` |
| **`origin`** | `skychin4216/StockAnalysis.git` | 镜像仓 | 本地 dev **全部代码，但排除 `core/`**（core 是 alpha 独有） |

**每次改完代码，两个仓都要推**（用户 2026-12-13：「肯定要推啊，一直都要推」）：

1. **先推 alpha（主线）**：
   ```bash
   cd E:/Android/StockAnalysis
   git push alpha dev
   ```
   网络常重置，失败就重试（大 pack 报 `RPC failed / 408` 可重试或低峰推）。

2. **再推 origin（镜像，排除 core）**：因为一个 commit 里混着 core 变更，不能直接 `git push origin dev`
   （pre-push hook 会拦）。用 `sync-origin` 分支构造「dev 全量代码 + origin/dev 的 core」：
   ```bash
   # ⚠ 2026-12-16 实测事故：下面第 2/3 步会**换掉工作区文件版本**，
   #   运行中的守护每轮动态 `from live import short_t_exit` / `from push import push_channel`
   #   → 撞上文件被换写就 ImportError **直接退出守护进程**（实测一次 sync 打死
   #   holdings_flow / responder / watchdog 三个守护，表现为「心跳陈旧 + pid 还在」）。
   #   ⇒ 同步前必须先停守护，同步后再拉起（见下方步骤 0 与 4）。
   git stash push -u -m "sync-origin: $(date +%H%M%S)"   # 隔离运行时数据改动
   git checkout -B sync-origin origin/dev
   git checkout dev -- .                    # 用 dev 覆盖全部文件
   git restore --source=HEAD --staged --worktree core/   # core 还原为 origin/dev 版本
   # 检查：git diff --cached --name-only | grep '^core/' 必须为 0
   git -c user.name="CodeBuddy" -c user.email="agent@local" commit -m "sync: 同步 dev 到 StockAnalysis（排除 core）"
   git push origin sync-origin:dev
   git checkout -f dev                      # 切回（core 常有 CRLF 假冲突，用 -f）
   # 本次新建的 stash 若为纯 CRLF（增=删）可 drop；历史 stash 不要动
   ```
   **步骤 0（同步前）**：`python smalltools/daemon/daemon_ctl.py stop all`
   **步骤 4（同步后）**：`python smalltools/daemon/daemon_ctl.py start all`（并 `status` 确认 7 个全 running）
   GitHub 保护分支可能提示 `Bypassed rule violations`，实际推送成功。
   `core/` 的 CRLF 假冲突（`.gitattributes` 固定 `eol=crlf`）用 `git reset HEAD -- core/` 从暂存区移除。

3. **验证**：`git rev-parse dev alpha/dev` 应相同；`origin/dev` 最新 commit 是 sync 提交，
   且 `git diff origin/dev..dev -- core/` 无输出（core 保持 StockAnalysis 自己版本）。

⚠ **旧仓库 `alpha-quant-trading-system` 已废弃**：任何 remote/skill/文档都不要再指向旧名。
⚠ `E:\Android\AlphaQuantSystem` 是另一个 checkout（remote `origin` 指向 AlphaQuantSystem.git），
   **不是**本仓的 StockAnalysis 镜像，别在那里找 origin/dev。
- exe 新增 smalltools 依赖时，记得同步 `build_exe.bat` 的 `--hidden-import` 与 `--add-data`，
  否则打包后运行报 `ModuleNotFoundError`（曾因 `_dip_confirm` / `_ssa` 漏加导致）。
