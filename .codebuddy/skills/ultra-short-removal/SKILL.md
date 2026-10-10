---
name: ultra-short-removal
description: 超短线(ultra_short)周期已彻底移除——记录相关 commit、清除范围与恢复(revert)方法。当用户提到「恢复超短」「超短 commit」「ultra 回退」「撤销超短清除」「超短线在哪删的」时使用。
---

# 超短线(ultra_short)移除记录

> 仓库：`E:\Android\StockAnalysis`，branch `dev`（远端 `alpha`）
> 执行日期：2026-10-10 ~ 2026-10-11

## 关键 commit

| SHA | 范围 | 说明 |
|---|---|---|
| **`b2407dd`** | APK Kotlin + AutoQuant + usecases XML（126 files） | **主清除**：删除 `HoldingPeriod.ULTRA_SHORT` 枚举、`UltraShortQuantFragment`、6 个 `ultra_short_*` usecase/pipeline 资产、`PERIOD_ULTRA_SHORT` 常量体系、全部字符串映射与注释；`ReversalPickNode`（反转形态）并入短线 |
| `6d3d4b4` | smalltools（79 files） | PC 守护/回测脚本：清除超短周期列表、参数定义、文案归一 |
| `3d1af87` | UI（5 files） | 回溯页面内联化 + 周期窗口选择器（**不含**超短清除，勿一起 revert） |

⚠️ `b2407dd` 是经多次 amend 后的最终 SHA（历史：`abc1074` → `834c0d5` → `b2407dd`），revert 请用 `b2407dd`。

## 恢复方法

```bash
# 恢复超短线主体（Kotlin / AutoQuant / usecases）
git revert b2407dd

# 恢复 smalltools 侧（PC 守护与回测脚本）
git revert 6d3d4b4
```

## 已清除内容

- `HoldingPeriod.ULTRA_SHORT` 枚举值（`SHORT` 吸收「持有1天」：`2..29` → `1..29`，同步修正 `classifyPeriod`）
- `UltraShortQuantFragment.kt`（已删除）
- 6 个资产已删除：`ultra_short_agent.json`、`ultra_short_{bullish,oscillation,bearish}_pipeline.xml`、`ultra_short_period_usecase.xml`、`ultra_short_usecase.xml`
- `PERIOD_ULTRA_SHORT` 常量体系（`UnifiedStockClassifier` / `AutoTradePortfolioEngine` / `QuantWorkbenchFragment`）
- 死方法：`StockCheckPipeline.ultraShortParams()`、`BacktestEngine.evaluateUltraShort()`、`StrategySignal.ULTRA_SHORT_MAX_AGE_MS`
- 分支清理：`OrderTypeUtils`、`StopLossVoteNode`（13 处）、`AncestralRulesNode`（13 处 `ULTRA_SHORT`）、`QuantTradingPipeline`、`EnhancedPoolFilter`、`UseCaseExecution`、`DagTradeExecutor`、`TTradeEngine`、`HardcodeCompatNodes`（T+1 超短过滤改早退）
- AutoQuant 36 文件改三周期 + 测试同步；`usecase_pipeline.py` 清死分支
- `complete_closed_loop_usecase.xml` 移除指向已删 pipeline 的悬空引用；`dip_buy` 落库周期改 `short`

## 残留（无害，不影响运行）

- `_publish_candidates.py` 展示映射层：`RATIO_THRESHOLD`、`_FLASH_PERIODS`、label 映射（超短周期已不再产生）
- `_tail_ultra.py` / `_tail_ultra_backtest.py`：文件名含 ultra（尾盘策略工具名），内容已清理
- `smalltools/_pool_filters.py` 等注释中仍有少量历史描述

## 验证状态

- `gradlew :app:compileDebugKotlin` → BUILD SUCCESSFUL（0 error）
- AutoQuant `compileall` 通过；`pytest` 仅既有快照过期失败（`test_walk_forward_bridge`，需 `AQ_BRIDGE_REGEN=1`）
- smalltools 全量 `py_compile` 通过

## 踩坑备忘

- 本环境对 `.py` 写入存在「假成功 / 跨进程回滚」：改 Python 后必须**另起进程**读回验证（`python -m py_compile` 或 grep）
- 批量正则清理时，`, ""` → `` 这类规则会误删正常空串参数（曾导致 `_publish_candidates.py` 等 3 个文件 SyntaxError），须用 git 原版对照修复
