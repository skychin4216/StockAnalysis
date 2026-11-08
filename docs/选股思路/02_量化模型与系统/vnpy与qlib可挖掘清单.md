# vnpy / qlib 可挖掘清单与实施计划

> 生成：2026-10-28 ｜ 触发：用户「你看，我们又参考到一个优秀的算法，再挖掘 vnpy 和 qlib」
> 状态图例：✅ 已吸收 ｜ 🟡 部分接上 ｜ ⬜ 待挖 ｜ 🔜 计划中
> **算法口径/公式/可复现命令见同目录 `vnpy_qlib算法手册.md`**（本文件只记待办与进度）

两个项目的定位差别先说清楚：

| | 强在哪 | 对本项目的价值 |
|---|---|---|
| **qlib**（微软） | 因子工程（Alpha158/360）、模型层（LGBModel/GBDT/DDG-DA）、策略层（TopkDropout/EnhancedIndexing）、**回测执行建模（Exchange/可成交性）** | 解决「选什么、怎么排序、回测数字可不可信」 |
| **vnpy** | 事件引擎、网关抽象（MainEngine）、**本地条件单 StopOrder**、指标缓存 ArrayManager、算法拆单（TWAP/冰山）、价差交易 | 解决「怎么执行、怎么止损、怎么管在途单」 |

## 一、已吸收（有代码落地）

| 来源 | 具体算法/组件 | 落地位置 | 状态 |
|---|---|---|---|
| qlib `contrib/strategy/signal_strategy.py::TopkDropoutStrategy` | TopK + 掉出榜单才换 + buffer 滞回 | `SimulatedPickEngine`（基金：Top3/20日/换仓需高出 30%）、`usecase_pipeline._hold_aware_trim`（选股落单） | ✅ |
| qlib `contrib/model/gbdt.py::LGBModel` | LightGBM 回归前向收益当打分器 | `smalltools/_lgb_rank.py` | 🟡 仅研究，未进选股 |
| qlib `Alpha158DL` | 158 因子特征工程 | `smalltools/_alpha158.py` | 🟡 仅研究 |
| qlib IC/ICIR 因子评价 | 月度 RankIC、ICIR、IC>0 占比 | `_factor_ic.py` → `_records/factor_ic.json` → `_export_params.load_rank_factors()` → `backtest_params.json.rank_factors` | ✅ APK `UnifiedStockClassifier.icRank` 消费 |
| vnpy `MainEngine` + Gateway 抽象 | 网关生命周期、连接/断开、快照 | `smalltools/_vnpy_broker.py` + exe「📡 实盘监控」 | ✅ |
| vnpy 事件解耦思想 | 采集/分析/推送分离 | 守护多进程结构（publish/scan/holdings_flow/bridge/responder） | ✅ 自然演化 |

## 二、待挖清单（按价值排序）

| 优先级 | 来源 | 内容 | 打算落点 | 状态 |
|---|---|---|---|---|
| **P0** | qlib `data/.../Exchange`（`exchange.py`） | 成交可行性建模：**涨跌停不能成交**、停牌不可交易、滑点、佣金/印花税、最小交易单位 | `_full_cycle_backtest.simulate_trade` —— 现在按"任意价能成交"算，回测收益偏乐观 | 🔜 下一轮 |
| **P0** | vnpy `trader/object.py::StopOrder` + `CtaTemplate` | **本地条件单**：价格触发/回撤触发/移动止盈，生成「今日条件单清单」而非只靠人盯 | 新 `smalltools/_stop_order.py` → 推送 + APK 提醒；规则/命令见 `vnpy_qlib算法手册.md` §3 | 🟡 已落地（清单+推送，未自动下单），vnpy 4.x 已无 StopOrder 故自建 |
| **P1** | qlib LGBM | 把 LGBM 排序分接进选股：离线训练→落盘 booster→选股时按 Alpha158 实时推理→作为 `mlScore` 一路信号（与 Agent 分同法融合）；不建议塞进线性 `rank_factors`（GBDT 无线性权重） | `_lgb_rank` 增 `--save-model`；`usecase_pipeline` 加 `mlScore` 融合档 | ⬜ 方案已定，未开工 |
| **P1** | qlib `EnhancedIndexingStrategy` | 指数增强：跟踪误差 + 行业/市值中性约束下最大化 alpha（现在的滞回只比分数，容易一锅煤炭） | 落单滞回下一版：加「单板块持仓上限」 | ⬜ |
| **P2** | qlib `DDG-DA`（概念漂移自适应） | 按近期表现动态调因子权重，替代固定"每周重拟合" | `_weekly_refit.py` 升级 | ⬜ |
| **P2** | vnpy `ArrayManager` / `BarGenerator` | 指标增量缓存（当前每次全量重算） | 性能优化，非功能 | ⬜ |
| **P3** | vnpy `vnpy_algotrading`（TWAP/冰山） | 大单拆单 | 散户体量用不上，暂不做 | ⬜ |
| **P3** | vnpy `SpreadTrading` | 价差交易（焦煤/动力煤、A/H 溢价） | 进阶玩法 | ⬜ |

## 三、158 因子 / LGBM 接线的三步方案（P1 详细）

现状断点（2026-10-28 核查）：

1. `_alpha158.py` + `_lgb_rank.py` 只被 GUI「🧪 因子」调用，**从不写进 `backtest_params.json`**；
2. PC `_ml_predict.IC_W` 曾是硬编码 10 因子，与包里 `rank_factors` 不一致 → **已修**（改为按周期读参数包，缺省回退）；
3. `backtest_params.json` 只存在于 `app/src/main/assets/`，`data/` 下没有（影响 PC 侧读取路径）。

接线方案：

```
_lgb_rank.run() → data/ml_rank_result.json（已有：60只/累计87.2%/年化26.0%/夏普0.91/回撤-23.7%）
      ↓ 新增 --save-model
data/ml_lgb_model.txt（booster）
      ↓ 选股时按 Alpha158 特征实时推理（逐票 ~158 列，需缓存 60 交易日面板）
mlScore[code] ∈ [0,1]
      ↓ 与 Agent 分同法融合（AGENT_ORDER_BLEND 已有先例）
generate_orders 排序分 = w_dag*sc + w_agent*agent + w_ml*mlScore
```

验证顺序（必须先回测再上生产）：
1. `_bt_2020.py --types 短线,中线 --months 81 --sample 4` 跑基线（无 mlScore）；
2. 打开 `ML_ORDER_BLEND=0.2` 再跑，比较胜率/均值/盈亏比/回撤；
3. 只有「均值不降、回撤不变差」才写进 `backtest_params.json` 并同步 APK。

## 四、本轮（2026-10-28）实际完成

- ✅ `_ml_predict.py` 的 IC 权重从硬编码改为读 `backtest_params.json.rank_factors`（按周期，缺省回退）；
- ✅ `_sector_season.py`（新）：板块季节性 + 分红频率，结论进 `docs/大盘环境与节日统计手册.md` 与 APK 经验笔记；
- ✅ `_dividend_hold.py`：分红次数/本金/每次股数/板块季节性提示；
- ✅ `_stop_order.py`（新）：本地条件单清单（硬止损 max(成本-8%, 现价-2.5ATR14) / 20日峰值-3ATR14 移动止盈 / 放量突破加仓提示 / 除权保护），落 `data/_stop_orders.json`，`--push` 走企微+APK 中继；口径见 `vnpy_qlib算法手册.md` §3；
- 🔜 剩 P0 Exchange 成本模型（涨跌停不可成交/停牌/滑点）、P1（LGBM 打分接进选股 + BM 权重分配）见上表，按优先级逐轮推进。


## 五、2026-11-07 拟合链路落地与修复
- smalltools/_recent3_fit.py：三个月回测/拟合正式脚本；输出 data/_stats/recent3_fit_20261107.json 与 data/_recent3_gate.json。
- smalltools/_usecase_bt_accuracy.py：新增 --json-out，供程序化统计；_param_stats.py 支持 --start/--end/--out。
- AutoQuant/_self_fit_pipeline.py：修复牛市阶段无提升时 tf=None 导致联合验证崩溃，strict/tf 参数按阶段语义保存。
- 阶段拟合与候选门槛均为样本内候选，未写 backtest_params.json；P1 LGBM/BM 上生产仍需样本外复验。