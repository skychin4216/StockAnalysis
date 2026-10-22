---
name: stock-algo-sync
description: StockAnalysis 算法源码与双端同步架构（选股/做T/解套/回测 四大功能）。当用户提到 exe/apk 共用算法、smalltools 算法源、开发流程 smalltool回测→apk适配、或问"exe 能共用 smalltools 么"时使用。强调：exe 直接 import smalltools（不重写），只有 APK(Kotlin) 需镜像算法。
---

# 算法源码与双端同步架构（StockAnalysis）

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

## 踩坑备忘

- 本环境对 `.py` 写入偶有「假成功 / 跨进程回滚」：改完必须**另起进程**读回验证
  （`python -m py_compile` 或 grep），不要只信工具返回 success。
- 双仓库：`E:\Android\StockAnalysis` = 运行环境 + 实际开发仓（branch `dev`，remote `alpha`）；
  `e:\Android\alpha-quant-trading-system` 是另一 checkout。改动落在 SA、推送 `alpha dev`（网络常重置，需重试）。
- exe 新增 smalltools 依赖时，记得同步 `build_exe.bat` 的 `--hidden-import` 与 `--add-data`，
  否则打包后运行报 `ModuleNotFoundError`（曾因 `_dip_confirm` / `_ssa` 漏加导致）。
