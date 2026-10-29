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

## 开发流程（用户 2026-10-14 明确约定）

1. **smalltool 回测验证**：在 `smalltools/` 写/改算法，先跑回测确认无误
   （如 `_bt_2020.py` / `_consensus_bt.py` / `_d5_isolation.py` / `_control_backtest.py`）。
2. **适配 APK**：把验证过的算法镜像到 Kotlin，保持参数/口径/列结构一致；
   `gradlew :app:compileDebugKotlin` 必须 BUILD SUCCESSFUL。
3. **exe 共用**：exe 直接 `import` smalltools 模块（无需重写）；确认 `build_exe.bat`
   已含该模块的 `--hidden-import`（已在 `_dip_confirm` / `_ssa` / `_dip_scan` 等加过）。

## 验证清单

- **APK**：`gradlew :app:compileDebugKotlin` → BUILD SUCCESSFUL（0 error）。
- **exe**：`python -m py_compile` 或 `python -c "import <module>"` 通过；确认改动是 **import** 而非复制，smalltools 改了 exe 自动吃到。
- **双端一致**：列结构 / 参数 / 公式 / 抄底口径等对齐（参考 AGENTS.md §3 与两端同名 tab）。
- **回测正确率（改了 XML/usecase 后）**：`python smalltools/_usecase_bt_accuracy.py --start 2020-01-01 --step 2`
  → 用生产同一份 `assets/usecases/*.xml` 跑三周期+基金；基线对比数据在 **`data/backtest_accuracy/`**
  （`history.jsonl` 每次一行、`latest.json`、`README.md` 口径说明），`--compare` 直接看历史。

## 回测基线在哪找（2026-10-25）

| 问题 | 去哪 |
|---|---|
| 「改了 usecase，正确率变好没？」 | `data/backtest_accuracy/history.jsonl`（usecase 口径主基线） |
| 只看历史对话对比 | `python smalltools/_usecase_bt_accuracy.py --compare` |
| legacy 粘合链旧数字 | `smalltools/_records/bt_2020_summary.json`（`_bt_2020.py`） |
| 单信号/闸门统计（不是整套正确率） | `data/_<signal>_bt.json`，如 `_nine_turn_market_bt.json` |

比对前先核对 `window`(start/end/step) 与 `engine_fp`：窗口/引擎不同只能看方向，不能比具体 pp。

## 踩坑备忘

- 本环境对 `.py` 写入偶有「假成功 / 跨进程回滚」：改完必须**另起进程**读回验证
  （`python -m py_compile` 或 grep），不要只信工具返回 success。
- 双仓库（**2026-10-29 改名**）：GitHub 仓库 = `skychin4216/AlphaQuantSystem`（私有；由 `alpha-system` 二次改名而来）。
  - `E:\Android\StockAnalysis` = 运行环境 + 实际开发仓（branch `dev`，remote `alpha` → **AlphaQuantSystem.git**）。
  - `E:\Android\AlphaQuantSystem`（原 `alpha-quant-trading-system`）= 另一 checkout，remote `origin` 也已指向新仓库。
  - 改动落在 SA、推送 **`git push alpha dev`**（网络常重置，需重试；大 pack 常报 `RPC failed / 408`，可重试或在低峰推）。
  - ⚠ **旧仓库 `alpha-quant-trading-system` 已废弃**：新代码一律推 AlphaQuantSystem，任何 remote/skill/文档都不要再指向旧名。
  - 旧仓库的全量镜像备份在本机 `E:\Android\_aqs_mirror.git`（含 dev/main/agent2-score-20261005 三分支），
    需要恢复某分支时从这里 `git push --mirror` 到 AlphaQuantSystem 即可。
- exe 新增 smalltools 依赖时，记得同步 `build_exe.bat` 的 `--hidden-import` 与 `--add-data`，
  否则打包后运行报 `ModuleNotFoundError`（曾因 `_dip_confirm` / `_ssa` 漏加导致）。
