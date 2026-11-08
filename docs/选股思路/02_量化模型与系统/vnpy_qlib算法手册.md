# vnpy / qlib 算法手册

> 建立：2026-10-28 ｜ 触发：用户「BM+LGB Topk20 / _bt_2020 命令口径」要求写进 docs 专门记录 vnpy-qlib 算法的 md
> 分工：`vnpy与qlib可挖掘清单.md` = **待办与进度**；本手册 = **算法口径 / 公式 / 可复现命令**，两者互相链接。

## 0. 两条线的分工（先记住这个）

| 来源 | 解决什么 | 本项目落点 |
|---|---|---|
| **qlib**（微软） | 选什么、怎么排序、组合权重怎么分、回测数字可不可信 | `_alpha158.py` / `_lgb_rank.py` / `_factor_ic.py` / `usecase_pipeline._hold_aware_trim` |
| **vnpy** | 怎么执行、怎么止损、怎么管在途单、指标怎么增量算 | `_vnpy_broker.py`（网关）/ `_stop_order.py`（本地条件单）/ `_indicators.py`（ATR/RSI） |

一句话：**qlib 管「买什么、买多少」，vnpy 管「怎么买、怎么卖」。**

---

## 1. BM + LGB Topk20（qlib 口径的「选股 → 权重」两段式）

### 1.1 它到底是什么（三段流水线，别混成一个模型）

```
Alpha158 特征 (N×158)
      ↓  qlib/contrib/model/gbdt.py :: LGBModel       ← ① 打分
score_i = LightGBM.predict(前向5日收益)                 每票一个预期收益分
      ↓  qlib/contrib/strategy/signal_strategy.py
         TopkDropoutStrategy                          ← ② 选股
Top-20（每 rebalance 日取分数前 20，只丢掉最差 n_drop 只换新票）
      ↓  Black-Litterman + 均值方差求解               ← ③ 分权重
w_i（Top20 内不是等权，而是按后验期望收益/协方差给权重）
```

- **LGB**（LightGBM）= 非线性多因子打分器，替代线性加权。qlib 的 `LGBModel` 用 `loss=mse` 回归前向收益，`learning_rate≈0.2`、`num_leaves≈8` 起步（小样本要小树，否则过拟合）。
- **Topk20** = 组合只持 20 只。`TopkDropoutStrategy` 的关键不是"选前 20"，而是 **buffer 滞回**：只有当某票跌出榜单足够深（丢 `n_drop` 只）才换手，避免分数微小波动导致整仓翻转（换手率/成本失控）。
- **BM**（Black-Litterman）= 把「LGB 的预测」当成投资者主观观点 Q，与「市场均衡先验 Π」做贝叶斯合成，得到后验期望收益，再解均值-方差。作用：**抑制 LGB 高分票集中押注**（避免一锅煤炭/一锅光模块），并让权重随协方差自动降波动大的票。

### 1.2 公式（照抄即可实现）

**先验（市场均衡反推的隐含收益）**

```
Π = δ · Σ · w_mkt
```

- `Σ`：N×N 收益协方差（年化：日协方差 × 252）
- `w_mkt`：市场组合权重（没有市值权重时用全池等权近似）
- `δ`：风险厌恶系数（本项目建议 2.5）

**观点（LGB 给的 top20 预测）**

```
P μ = Q + ε,    ε ~ N(0, Ω)
```

- `P`：K×N 观点矩阵。最简用 **one-hot 绝对观点**：top20 每票一行，第 i 行只有第 i 列为 1
- `Q`：K×1 观点收益 = LGB 预测的前向收益（**单位必须与 Σ 一致**：Σ 年化则 Q 也要年化，或统一都用 5 日）
- `Ω`：观点不确定性。He-Litterman 默认 `Ω = diag(P · τΣ · Pᵀ)`，即"越不确定的票观点越弱"

**后验**

```
μ_BL = [ (τΣ)⁻¹ + Pᵀ Ω⁻¹ P ]⁻¹ · [ (τΣ)⁻¹ Π + Pᵀ Ω⁻¹ Q ]
Σ_BL = Σ + [ (τΣ)⁻¹ + Pᵀ Ω⁻¹ P ]⁻¹
```

- `τ`：先验不确定度缩放（0.01~0.1，本项目建议 0.05）

**权重求解**

```
w = argmax_w  wᵀ μ_BL − (δ/2) · wᵀ Σ_BL w
s.t.  w_i ≥ 0            （不做空）
      Σ w_i ≤ 1          （允许留现金）
      w_i ≤ 0.10         （单票上限 10%）
      Σ_{i∈板块k} w_i ≤ 0.30  （单板块上限 30%，对应清单里 EnhancedIndexing 那条）
```

> 长仓约束下是二次规划（可用 `scipy.optimize.minimize` / `cvxpy`）。没装求解器时降级：`w ∝ softmax(μ_BL / (δ·σ_i))` 再截断归一，效果打折但能跑。

### 1.3 本项目建议参数（第一版就照这个跑，别一次调太多）

| 参数 | 建议值 | 说明 |
|---|---|---|
| `Σ` 窗口 | 60 交易日 | 太短噪声大、太长反应慢 |
| `Σ` 年化 | ×252 | 与 `Q` 单位对齐 |
| `τ` | 0.05 | 先验置信度 |
| `δ` | 2.5 | 风险厌恶 |
| `P` | top20 one-hot | 绝对观点，实现最简 |
| `Q` | LGB `label=5` 预测 | 5 日期望收益 |
| `Ω` | `diag(P τΣ Pᵀ)` | He-Litterman 默认 |
| `topk` | 20 | 用户指定口径 |
| `n_drop` | 3 | 每次最多换 3 只 |
| `rebalance` | 5（或 10） | 与短线/中线对齐 |
| `refit` | 60 | 每 60 交易日重训（walk-forward） |

### 1.4 现状映射：哪些已经在本仓库里

| 环节 | 文件 | 状态 |
|---|---|---|
| Alpha158 特征 | `smalltools/_alpha158.py` | 🟡 有，仅研究调用 |
| LightGBM 打分 + TopkDropout 回测 | `smalltools/_lgb_rank.py` | 🟡 有，未进选股链；booster 落 `data/ml_lgb_model.txt` |
| Topk 滞回（掉榜才换） | `usecase_pipeline._hold_aware_trim`、`SimulatedPickEngine` | ✅ 已上生产 |
| IC/ICIR 因子权重 | `_factor_ic.py` → `backtest_params.json.rank_factors` → APK `UnifiedStockClassifier.icRank` | ✅ 已上生产 |
| **Black-Litterman 权重分配** | —— | ⬜ **未实现（本手册第 1.1~1.3 是实施方案）** |
| BM 权重消费端（PC 下单按权重分仓） | `usecase_pipeline.generate_orders` | ⬜ 未接 |

### 1.5 复现命令（已有部分）

```bash
# LGB 打分 + TopkDropout 回测（Topk20 口径）
python smalltools/_lgb_rank.py --sample 120 --label 5 --topk 20 --drop 3 --rebalance 5 --refit 60
```

输出：
- `data/ml_rank_result.json`（净值/夏普/回撤/换手）
- `data/ml_lgb_model.txt`（booster，供 `mlScore` 推理用）
- `docs/选股思路/02_量化模型与系统/LightGBM多因子TopkDropout回测.md`（自动生成报告）

> 上次结果（60 只样本）：累计 +87.2% / 年化 26.0% / 夏普 0.91 / 最大回撤 -23.7%。**样本仅 60~120 只、基准是全池等权而非沪深300**，当方向参考，别当业绩承诺。

### 1.6 上生产前的三步验证（顺序不能跳）

1. 跑基线（无 mlScore）：`python smalltools/_bt_2020.py --types 短线,中线 --months 81 --sample 4`（详见第 2 节）
2. 加权重跑：`ML_ORDER_BLEND=0.2` 再跑同一条命令，对比 **胜率 / 均值 / 盈亏比 / 最大回撤**
3. 只有「均值不降 且 回撤不变差」才写进 `app/src/main/assets/backtest_params.json`，并同步 APK（APK 点"下载最新拟合参数"即生效）

> 禁忌：直接把 BM 权重塞进线性 `rank_factors` —— GBDT 无线性权重可解释，两者不是一层东西。

---

## 2. `_bt_2020` 回测命令口径

```bash
python smalltools/_bt_2020.py --types 短线,中线 --months 81 --sample 4 --per-signal
```

### 2.1 每个参数到底是什么意思

| 参数 | 本例值 | 语义（容易看错的地方标 ⚠） |
|---|---|---|
| `--types` | `短线,中线` | 逗号分隔，只跑指定类型子集。可选：`短线/中线/长线`（4 周期，现无超短）+ `ETF全景/全行业ETF` + `埋伏热门/埋伏周期`。**不在列表里的名字会被静默丢弃**，全丢光则回退跑全部 |
| `--months` | `81` | ⚠ **是「从 2020-01 起的前 N 个月度窗口」，不是「最近 N 个月」**。月窗锚点取每月 15 日附近（`MONTH_DAY=15`）。2020-01 起 81 个月 ≈ 2026-09，正好顶到数据末端 `_END=2026-09-27` → 要测"到最新"，months 必须给到 81 |
| `--sample` | `4` | 每 4 个锚点取 1（月度锚点与周度/日度锚点都按此抽稀）。样本和耗时都降到约 1/4。全量跑去掉它 |
| `--per-signal` | 开 | 逐笔落盘：每票每笔信号的入场/出场/收益/原因 → `smalltools/_records/bt_2020_persignal.jsonl` |
| `--anchor` | 默认 `weekly` | 只影响 **ETF/埋伏** 类锚点粒度（`monthly/weekly/daily`）；4 周期恒用月度（信号频繁，月度代表性够） |
| `--caliber` | 关 | 短线改用「维持口径」判定成功：T+1~T+N 内 ≥1.02@10min 或符合维持条件即算命中 |
| `--start` | 默认 `2020-01-01` | 覆盖回测起点（如 `2008-01-01` 跑全历史） |
| `--relax` | 关 | 放宽埋伏硬闸（参考板块轮动/埋伏算法） |
| `--ambush-mode` | `prod` | `prod`=生产函数；`native`=实用化版（板块轮动/均值回归） |
| `--use-llm` | `off` | `off`=跳过；`stub`=确定性伪 LLM 精排（可比，不花钱）；`on`=真实端点（需 `BT_LLM=1` + hook） |

### 2.2 输出

| 产物 | 内容 |
|---|---|
| 控制台 | 每类型 × 三口径（`det`/`raw`/`llm`）的 n / 均值 / 胜率 / 累计 / 盈亏比 / 最大回撤 |
| `smalltools/_records/bt_2020_summary.json` | 同上，结构化 |
| `smalltools/_records/bt_2020_persignal.jsonl` | 仅 `--per-signal` 时产生，逐笔明细 |

口径含义：
- `det` = 经「持续失败硬拒 + 热点/资金流加权 + 精排」后的最终决策（**看这个判策略**）
- `raw` = 原始扫描信号（看筛选器本身的能力）
- `llm` = 伪/真 LLM 精排后（`--use-llm off` 时无样本）

### 2.3 卖出规则（含在脚本 `RULES` 里，回测收益强依赖它）

| 类型 | 出场方式 | 最长持有 | 止盈 | 止损 | 备注 |
|---|---|---|---|---|---|
| 短线 | `streak`（连续条件转弱 + 破 8 日均线） | 5 日 | —— | -5% | 跳空按开盘价成交，更保守 |
| 中线 | `hold` | 6 日 | +20% | -10% | `tRatio=0.4`：达止盈先减 40% |
| 长线 | `hold` | 25 日 | +30% | -12% | 中线/长线不截断（top5 截断会丢赢家） |
| ETF / 埋伏 | `hold` | 10 日 | +8% | -5% | 同一套 |

> 止损口径统一走 `_full_cycle_backtest.simulate_trade` 的纪律化止损：`sl<0` 时用当日最低价触发、跳空按开盘价，比"任意价成交"更悲观（对齐 qlib Exchange 的可成交性思想）。

### 2.4 读数注意（避免误判）

1. **低胜率是正常的**：A 股 5 日方向近似随机（量价 AUC ≈ 0.51），短线胜率 30~40% 不代表策略坏，看**均值 + 盈亏比**（紧止损把盈亏比从 0.26 拉到 1.0+ 才是关键）。
2. **`--months` 必须覆盖到 2026**：只给 12 就只测到 2021-01，会得出"错过最近两年"的假结论。
3. **`--sample 4` 是小样本**，单票极端值（除权/退市毛刺）影响被放大；结论看方向与相对比较，不看绝对值第三位小数。
4. **对照一定要同参数跑**：改一个变量（如 `ML_ORDER_BLEND`）时其余参数必须一字不差。

---

## 3. vnpy 侧：本地条件单（执行层）

### 3.1 为什么自己写

vnpy **4.x 已删除 `StopOrder`**（4.0 重构移除本地停止单，改由 gateway 原生支持 / `vnpy_algotrading` 承担；本项目全包 grep 0 命中）。所以按 vnpy 3.x `StopOrder` 的语义（触发价 / 方向 / 状态）自建一层「每日条件单清单」，供人工执行 + 推送提醒。

### 3.2 触发规则（`smalltools/_stop_order.py`）

| 规则 | 公式 | 用途 |
|---|---|---|
| 硬止损 | `max(成本×(1-8%), 现价 − 2.5×ATR14)` | 取更高者=更紧的线，避免 ATR 过大时止损形同虚设 |
| 移动止盈 | 峰值 = 近 20 日最高收盘；回撤 > `3×ATR14` 触发（**仅当峰值曾浮盈 ≥5% 才武装**） | 涨得越多止损线抬得越高（vnpy CtaTemplate 常见写法）；不武装可避免亏损票被 peak-3ATR 提前砍成"亏着卖" |
| 突破加仓提示 | 现价 ≥ 近 20 日高 ×1.005 且量比(5 日) > 1.2 | 只在放量突破时才提示加仓 |
| 单日暴跌预警 | 当日跌幅 ≤ -5% | 盘中人工决策用，不自动卖 |
| 除权保护 | 读 `data/_dividend_hold.json` 的未来除权日 | 机械跳空不算破位，止损线按除权参考价平移（当前为提示文案，未改算） |

指标口径与 vnpy `ArrayManager` 对齐：ATR(14)、RSI(6)、量比 = 当日量 / 前 5 日均量，复用 `_indicators.atr`、`_etf_buy.rsi`。

### 3.3 命令

```bash
python smalltools/_stop_order.py                # 生成清单（只读，不下单）
python smalltools/_stop_order.py --push         # 生成并推送到企微/APK 中继
python smalltools/_stop_order.py --code 600188  # 单票
python smalltools/_stop_order.py --json         # 只输出 JSON（给 exe/APK 消费）
```

产物：`data/_stop_orders.json` + 控制台中文表格。**只出清单，不自动下单**——真报单由 `core/algorithms/auto_trader.py --live` 走 `_trade_gateway`（默认 `--dry-run` 走 PaperGateway）。

### 3.4 vnpy 概念对照

| vnpy 概念 | 本项目对应 | 差异 |
|---|---|---|
| `StopOrder`（3.x 本地停止单） | `_stop_orders.json` 里的 `trigger_sell` / `breakout` | 触发后需人工/自动交易器执行，不是撮合引擎内挂单 |
| `MainEngine` + Gateway | `_vnpy_broker.py` + exe「📡 实盘监控」 | 保留网关生命周期抽象 |
| `ArrayManager` | `_indicators.py` + `_kline_store.load_store()` | 每次全量重算，未做增量缓存（P2 待挖） |
| `CtaTemplate`（`on_bar` 里改止损） | 每日收盘后重算条件单 | 无 tick 级事件引擎，日内不实时 |

---

## 4. 变更记录

| 日期 | 内容 |
|---|---|
| 2026-10-28 | 建立本手册：BM+LGB Topk20 三段式口径与公式、`_bt_2020` 命令参数逐项解释、vnpy 条件单规则表 |
| 2026-10-28 | P0 `_stop_order.py` 落地（清单+推送，未自动下单）；`_lgb_rank.py` 已支持 `--topk 20` 与 booster 落盘 |

## 5. 关联文档

- `docs/选股思路/02_量化模型与系统/vnpy与qlib可挖掘清单.md`（待办/进度）
- `docs/选股思路/02_量化模型与系统/LightGBM多因子TopkDropout回测.md`（`_lgb_rank.py` 自动生成的报告）
- `docs/选股思路/02_量化模型与系统/Alpha158因子体检.md`
- `docs/选股思路/选股口诀.md`（人工口诀层，与 ML 层互补）


## 6. 2026-11-07 最近三个月回测拟合补充
新增 smalltools/_recent3_fit.py 统一编排：_usecase_bt_accuracy.py --json-out、_param_stats.py 窗口统计、AutoQuant/_self_fit_pipeline.py 阶段拟合、台账止损/TopK 网格。命令：python smalltools/_recent3_fit.py --start 2026-08-07 --end 2026-11-07 --step 1 --iters 12 --workers 0。三个月只有 3 个 usecase 锚点，结论见 docs/大盘环境与节日统计手册.md §48；候选门槛 applied_to_production=false，不能当作生产参数。