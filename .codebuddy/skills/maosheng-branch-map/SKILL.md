---
name: maosheng-branch-map
description: maosheng(茂盛)分支代码索引 + SSA 奇异谱体系用法。当用户提到「maosheng 分支」「茂盛分支」「maosheng 里 X 在哪/怎么用」，或提到 SSA／奇异谱／SsaEngine／SsaT0Engine／三层做T／情景风控／相空间／ARMA谱／VCP 时使用。核心：本地 maosheng 是旧快照，最新代码在 origin/maosheng，用 git show/git grep 只读，禁止 checkout。
---

# maosheng 分支代码索引 & SSA 体系

## 0. 最高优先规则：读 `origin/maosheng`，不读本地 `maosheng`

| 引用 | 实际内容 | 结论 |
|---|---|---|
| 本地分支 `maosheng` | `f8a64af`（**2026-09-21**）旧快照，无 SSA 目录、无 techsignal | **不要用它判断"有没有/在哪"** |
| `origin/maosheng` | `3b630e0`（**2026-10-29**，含板块共振GSP/相空间/ARMA/VCP） | **唯一权威** |

```powershell
git fetch origin                      # 远端可能过期，先拉
git ls-tree -r --name-only origin/maosheng | Select-String "ssa|SSA|Ssa"
git grep -n  "\bSSA\b"  origin/maosheng           # 词边界！-i ssa 会命中 message
git show   origin/maosheng:app/src/main/java/com/chin/stockanalysis/strategy/ssa/SsaEngine.kt
```

- **禁止** `git checkout maosheng` / `git switch`：会污染 `dev` 工作区（几十万文件 + 构建缓存）。
  需要批量浏览/编译对照时用 `git worktree add E:\Android\_ms_wt origin/maosheng`，用完 `git worktree remove`。
- **禁止** 用 `git diff dev maosheng` 判断差异：本地 maosheng 是旧点，会得出"maosheng 删除了 xxx"的错误结论。
- git-crypt 只加密 `data/_trade_orders*`、`_auto_positions`、`_paper_account`、`_pick_codes` 等数据文件，**代码文件不受影响**，可正常 grep/show。
- 分支关系：`dev`（= 生产/运行仓）**没有** maosheng 的 SSA 全家桶；maosheng **没有** dev 的 `strategy/techsignal`（技术指标页，2026-10-30 才从 maosheng 版移植回 dev）。两边互为「部分功能源」，不要假设一边包含另一边。

## 1. SSA 体系地图（全部在 `origin/maosheng`）

### Kotlin 引擎 `app/src/main/java/com/chin/stockanalysis/strategy/ssa/`
| 文件 | 作用 |
|---|---|
| `SsaEngine.kt` | **核心**：标准 SSA 四步（Hankel 嵌入→SVD→分组→对角平均重构）拆 trend/cycle/noise；逐 K 滚动推断正常/极限波动区间；事后 A/B/C 情景分类 + 情景风控回测 |
| `SsaT0Engine.kt` | **三层周期稳态做T**（1H 三态机 UP/WINDOW/FLAT，中线=trend+cycle，±1.5σ/±2.0σ 触轨） |
| `SsaHybridEngine.kt` | trend 斜率定方向 + cycle 拐点做波段（低延迟折中版；含 A股 T+1 判定） |
| `SsaRangeTEngine.kt` | 区间做T / 海龟突破变体 |
| `SsaCycleForecast.kt` | 周期预测（相位/余弦拟合） |
| `SsaErLocal.kt` / `SsaErQuantile.kt` | Kaufman ER 效率比（W=60）及其自身时序分位 `erq` |
| `SsaBbiErEngine.kt` / `SsaBbiPivotEngine.kt` | BBI12 拐点 + 移动止盈 8% 双模式 |
| `SsaRecoPipeline.kt` / `SsaRecoStore.kt` / `SsaPoolStore.kt` / `SsaT0PoolStore.kt` / `PredictionLedger.kt` | 推荐/池/预测台账落库 |
| `SsaAlertEngine.kt` / `SsaAlertBatch.kt` / `SsaAlertStore.kt` | 短线技术指标预警（批量扫描 + 存储） |

### UI `app/src/main/java/com/chin/stockanalysis/ui/`
- 入口：**股票 Tab 5「🌊 SSA」** → `StockTabFragment.kt:116` → `SsaAnalysisFragment`
- `SsaAnalysisFragment` 内 9 个子 Tab（注册表 `strategyTabs`，id → Fragment）：
  `0 情景风控`（内置，SsaEngine）／`1 三层做T`→`SsaT0Fragment`／`2 混合策略`→`SsaHybridFragment`／
  `3 缠论`→`ChanlunFragment`／`4 大势分析`→`MacroTrendFragment`／`5 量价策略`→`VolumePriceFragment`／
  `8 板块共振`→`SectorResonanceFragment`／`6 相空间`→`PhaseSpaceFragment`／`7 ARMA谱`→`ArmaFragment`
- 悬浮窗预警：`service/SsaAlertOverlayService.kt` + `SsaAlertOverlayView.kt`

### Python（`smalltools/`，研究/回测侧）
| 文件 | 用途 / 命令 |
|---|---|
| `_ssa_tdx.py` | 通达信 `.day` 数据源复刻 SsaEngine：`python _ssa_tdx.py 600176 --L 30 --N 20 --cm 1.0 --nm 1.0 --bars 500 --png`（数据根默认 `D:\download\hsjday`） |
| `_ssa_t0_engine.py` | `SsaT0Engine.kt` 忠实移植，**变体回测主入口**：单票 `python _ssa_t0_engine.py 600176`，全池 `python _ssa_t0_engine.py --<flag>` |
| `_ssa_t0_regime.py` / `_ssa_t0_bands.py` / `_ssa_t0_diag.py` | 三态机状态划分 / 区间带 / 诊断 |
| `_ssa_cross.py` / `_ssa_slope.py` / `_ssa_hybrid.py` / `_ssa_two_layer.py` | 金叉(仿均线) / 斜率拐头 / 50 组穷尽混合 / 双层周期 |
| `_ssa_causal_check.py` | **因果性验证**（识别"全量 SVD = 未来函数"） |
| `_bbi_er_vs_ssa.py` / `_cmp_bbi_vs_ssa.py` / `_kf_ssa_bbi.py` | BBI12+ER、SSA、卡尔曼融合对照 |

### 文档 / 测试 / 报告
- `.trae/skills/ssa-t0-variant-backtest/SKILL.md` —— **改 T0 引擎前必读**（加参数开关→改 simulate 分支→加 CLI tag→单票验证→全池对比基线，5 步工作流）
- `docs/T0_ALERT_APK_DESIGN.md`、`docs/bbi12_trailing_strategy.md`、`.trae/documents/状态做T三模型改造方案.md`、`…周期预测与闸门扩展方案.md`
- 测试：`app/src/test/java/.../strategy/ssa/SsaT0PcBacktest.kt`（导出 CSV）、`SsaAlertPcTest.kt`、`SsaBbiPivotPcTest.kt`、`SsaCycleForecastTest.kt`
- 报告：`reports/t0_vs_bbi12.html`、`bbi_er_vs_ssa_pool.html`、`ssa_causal_check.html`、`kf_ssa_bbi_fuse.html`
- 数据：`smalltools/data/_kalman_1h_cache.json`（171 只 × 1023 根 1H，2025-09-19→2026-10-16）、基线 `smalltools/data/_t0_pool_results.json`

## 2. 怎么用 SSA

### A. APK 页面（最快）
股票 Tab →「🌊 SSA」→ 输入代码（支持名称）→「情景风控」出：K线+趋势/周期/噪声三联、逐 K 正常/极限区间、A/B/C 情景着色、交易标记、净值 vs 基准、回撤、情景绩效表。
切子 Tab 看 三层做T / 混合策略 / 相空间 / ARMA谱。

### B. Kotlin API
```kotlin
val res = SsaEngine.run(bars /*List<SsaEngine.Bar>, 升序*/, SsaEngine.Params())
// Params 默认: windowL=30, lookbackStd=20, cycleMult=1.0, noiseMult=1.0,
//              stopNormalPct=8.0(A止损), stopBPct=4.0(B收紧止损), 佣金2.5e-4, 印花税5e-4
// Result: trendFull/cycleFull/noiseFull + singularValues（仅可视化）
//         normalUp/Dn, extremeUp/Dn, midLine, scenario（逐K滚动，无未来）
//         trades, markers, riskEvents, equityCurve, benchmarkCurve, drawdownPct, eval, stats
```
情景定义：`SCN_A=1` 正常区间内／`SCN_B=2` 正常外-极限内（收紧止损）／`SCN_C=3` 击穿极限（结构突破→清仓）。

### C. Python 回测（生产口径入口）
```powershell
cd E:\Android\StockAnalysis\smalltools
python _ssa_tdx.py 600176 --png          # 单票复刻 SsaEngine（通达信日线）
python _ssa_t0_engine.py 600176          # 单票三层做T
python _ssa_t0_engine.py --new           # 全池 171 只 1H（新变体），与 _t0_pool_results.json 对比
python _ssa_causal_check.py              # 怀疑收益太美时先跑这个
```
基线（171 只 1H 池，费 0.13%/边）：收益 **-6.29%**、回撤 **-25.41%**、交易 107.2 笔、胜率 **54.3%**、盈利 50/171；
单票 600176 `+195.7% / -15.2% / 127 笔 / 69.3%`。

## 3. 铁律（写代码/回测必守，违反结果全废）
1. **禁止一次性全量 SVD** —— 必须固定长度滚动窗口逐 K 重算，取窗口末端值。`_ssa_causal_check.py` 已证明全量版 +471% 是未来函数造出来的。
2. 信号 t 收盘确认、**t+1 开盘成交**；1H 级别还要按**交易日**再判 T+1（当日买不能当日卖）。
3. **止损只保下轨**：上轨突破不强制平仓（主升让利润奔跑）。
4. A/B/C 是**已收盘 K** 的事后分类，下单只能用"已收盘那根"的情景。
5. SSA 是历史时序分解，**不预测精准价格**，区间只是短期波动概率范围；末尾 L 根有边缘效应。
6. 反T必须先有底仓，且仅在中周期趋势非上行时允许。

## 4. dev 侧现状（别把两边搞混）
- dev **只保留精简版** `smalltools/_ssa.py`：`ssa_trend(series, lag)` → `(trend, "上行/下行/震荡")`、`index_trend(snaps)` → `(direction, last, slope_pct)`（纯标准库、无 numpy）。
- 消费方：`_dip_confirm.py`（四大宽基 SSA 多数投票定档 + 情绪分 = 0.55 趋势 + 0.45 支撑偏向）、`_dip_scan.py`、`_launch_signal.py`（`SSA.ssa_trend(c[-120:], lag=20)` 作启动信号日线趋势闸门）。
- `usecase_pipeline.py` 有 `@register("ssa_trend")` 试验节点（默认 `sh000001,sh000688`），**未接任何 XML**。
- dev 的 APK **SSA 页已在 2026-10-29 彻底删除**（无按钮/无容器/无引擎）；`skills/data-sources/README.md` 里提到的 APK `SsaAnalyzer.kt` 是历史说法。
- **要把 maosheng 的 SSA 搬回 dev**：从 `origin/maosheng` 取 `strategy/ssa/*` + `ui/Ssa*Fragment` + `service/SsaAlert*`，再按 dev 现有工作台结构接入口（dev 的 mode 编号与 maosheng 的 `strategyTabs` 不同，别直接抄 id）。

## 5. 速查
```powershell
git grep -n "SsaT0Engine" origin/maosheng            # 谁在用
git show origin/maosheng:docs/strategy/strategy-architecture   # 目录（若需）
git log --oneline origin/maosheng -15               # 近期在做什么
```
