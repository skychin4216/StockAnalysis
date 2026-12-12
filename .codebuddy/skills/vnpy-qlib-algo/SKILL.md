---
name: vnpy-qlib-algo
description: 引用 vnpy / qlib 算法前必读的两份文档与口径（BM+LGB Topk20、Alpha158/LGB 打分、TopkDropout、Black-Litterman 权重、vnpy 条件单 StopOrder/ArrayManager、_bt_2020 回测命令）。当用户提到 vnpy、qlib、LGB/LightGBM 选股、BM/Black-Litterman、Topk/TopkDropout、Alpha158、条件单/StopOrder/移动止损、或问"这个算法怎么接/回测命令怎么跑"时使用。强制第一步：先读 docs 的两份文档，不要凭记忆答。
---

# vnpy / qlib 算法（先读文档，再动手）

## 第 0 步（强制，不可跳过）

只要本次任务**涉及 vnpy 或 qlib 的任何算法/组件/口径**，先按顺序读这两份文档：

1. `docs/选股思路/02_量化模型与系统/vnpy_qlib算法手册.md`
   → **算法口径 / 公式 / 可复现命令**（BM+LGB Topk20 三段式、`_bt_2020` 参数逐项解释、条件单规则表）
2. `docs/选股思路/02_量化模型与系统/vnpy与qlib可挖掘清单.md`
   → **当前进度台账**（哪些 ✅ 已上生产、🟡 只研究未接、⬜ 待挖 / 🔜 计划中）

原因：这两份文档是「哪条已经落地、哪条只是方案、参数取多少」的唯一事实源。
凭记忆直接答＝大概率把"方案"说成"已实现"，或把 `--months` 语义说反（是"从 2020 起的前 N 个窗口"，不是"最近 N 个月"）。

## 一句话分工（读完文档后的心智模型）

| 来源 | 解决什么 | 落点 |
|---|---|---|
| **qlib** | 买什么、买多少、回测数字可不可信 | `_alpha158.py` / `_lgb_rank.py` / `_factor_ic.py` / `usecase_pipeline._hold_aware_trim` |
| **vnpy** | 怎么买、怎么卖、指标怎么算 | `_vnpy_broker.py`（网关）/ `_stop_order.py`（本地条件单）/ `_indicators.py` |

## 现状速查（详细以文档为准，此处仅供定位）

| 项 | 状态 | 文件 |
|---|---|---|
| Topk 滞回（掉榜才换） | ✅ 上生产 | `usecase_pipeline._hold_aware_trim`、`SimulatedPickEngine` |
| IC/ICIR 因子权重 | ✅ 上生产（APK 消费） | `_factor_ic.py` → `backtest_params.json.rank_factors` |
| Alpha158 特征 + LGB 打分 + TopkDropout 回测 | 🟡 仅研究，未进选股链 | `_alpha158.py`、`_lgb_rank.py`（booster 落 `data/ml_lgb_model.txt`） |
| **BM（Black-Litterman）权重分配** | ⬜ 方案已写进手册 §1，**未实现** | —— |
| qlib Exchange 可成交性建模（涨跌停/停牌/滑点/佣金） | 🔜 P0 | `_full_cycle_backtest.simulate_trade` |
| vnpy 本地条件单 | 🟡 清单+推送已落地，**不自动下单** | `_stop_order.py` → `data/_stop_orders.json` |
| vnpy `ArrayManager` 指标增量缓存 | ⬜ 每次全量重算 | `_indicators.py` |

## 硬约束（踩过的坑）

1. **vnpy 4.x 没有 `StopOrder`**（4.0 重构移除本地停止单，全包 grep 0 命中）。
   要条件单就按 3.x 语义自建（触发价/方向/状态），别去 `import StopOrder`。
2. **BM 权重不要塞进线性 `rank_factors`** —— GBDT 无线性权重，两者不是一层东西；BM 走"后验期望收益 + 二次规划"通道。
3. **改算法前先回测，且对照必须同参数**：
   `python smalltools/_bt_2020.py --types 短线,中线 --months 81 --sample 4 --per-signal`
   （`--months` 要覆盖到 2026 才是"测到最新"；`--sample` 抽稀后单票极端值影响会被放大）
4. **低胜率不是坏策略**：A 股 5 日方向近似随机（量价 AUC≈0.51），判策略看**均值 + 盈亏比**，别为抬胜率调参。
5. 算法结论有更新时，**回写这两份文档**（口径写手册、进度写清单），不要只留在对话里。

## 相关 skill

- `stock-algo-sync`（smalltools 单一事实源 / exe 直接 import / APK 需镜像）
- `stats-knowledge-base`（统计结论落 `docs/`，不要只留在日志）
