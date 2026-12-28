# 选股与做T算法架构说明（中文注释索引 · 2026-12-28）

> 目的：回答「做T算法在哪个文件实现」，并给出选股/做T两条主线的**函数级中文地图**。
> 口径：只描述现状，算法细节以代码与 `docs/量化统计与算法手册.md` 各节为准。

## 一、做T算法：文件地图与调用链

做T主线分 6 层，全部以 `smalltools/t/` 为实现地，参数单一事实源 `smalltools/t/t_common.py`，单票档案 `data/t_stock_profiles.json`（`smalltools/t/stock_t_profile.py`）。

| 层 | 文件 | 核心函数 | 算法要点 |
|---|---|---|---|
| ① T-1 区间计划 | `smalltools/t/t_range.py` | `predict_range()` / `amp_regime()` / `build_plan()` / `live_levels()` / `live_tiers()` | 近20日中位振幅 + `up_share=(high-open)/(high-low)` 非对称分配；叠加 `market_bias/sentiment/capital_flow/macro_risk` 与 `gap_open`；`live_levels()` 用实时价+大盘三态做开盘后修正，档位由 `tiers()` 切成3档低吸/3档高抛（计划书与实盘挂单同一份） |
| ② 三情景预测 | `smalltools/t/t_scenario.py` | `predict()` / `refine_auction()` / `refine_open()` | T-1 开收量额/量能、MA5/MA10/MA20、大盘走势 → 低开/平开/高开三档区间与概率（Dirichlet平滑 + 特征倾斜）；9:25 竞价、9:30 开盘逐级优化；落 `data/t_scenarios_latest.json` |
| ③ 开盘方向决策 | `smalltools/t/t_decision.py` | `decide()` / `_match()` / `RULES` | 2020年起688只全池实证的「缺口×大盘状态」规则表：低开→正T（等回踩不扫开盘）；+0.5~3%高开→等早盘冲高卖；≥+5%高开→开盘卖；CRASH→只反T；叠加强共振闸、个股MA20趋势闸、基准指数闸 |
| ④ 盘中滚动计划 | `smalltools/t/rolling_t.py` | `plan_t()` / `plan_forward_t()` / `make_plan()` / `submit()` | 反T：`sell=现价+step/2` 对齐 live_tiers 卖档，`buy=sell-step`，差价须覆盖双边费+最低净利；仓位=min(动态档位, 持仓20%, 可卖)；正T：低开<`fwd_buy_below` 且2min斜率≥-0.30% → 买 `min(触发价,现价)-offset×tick`，按1m量比自适应下浮；**用户价格条件只附 `user_gate` 元数据，不覆盖模型价** |
| ⑤ 实盘闭环与监控 | `smalltools/t/etf_forward_t.py`、`smalltools/live/short_t_exit.py`、`smalltools/qmt/qmt_order_monitor.py` | `run_once()` / `decide_entry()` / `live_plan_rows()` | 低开正T WAIT_BUY→WAIT_SELL→DONE 状态机（09:31~09:40入场、2min未成撤单、-0.6%止损、14:45截止）；反T卖单带 REVT 标记由监控器做深回落回补/近价买回/超时撤单；QMT 5s 轮询 |
| ⑥ 下单前闸与推送 | `smalltools/t/t_order_gate.py`、`smalltools/live/qmt_bridge_order.py`、`smalltools/t/t_timing.py`、`smalltools/t/t_rel_volume.py`、`smalltools/t/t_signal_push.py` | `check()` / `filter_orders()` / `submit_sell_orders()` / `evaluate()` / `relative_volume()` / `push_signals()` | **信号照发、下单前拦截**：用户 `min_sell_price`/`max_buy_price` 仅在写 `orders.json` 前拦截并落 `data/records/t_order_gate.json`；`t_timing` 用1m量比+5/10min量能桶输出 DO_T/WATCH/WAIT（软决策）；`t_rel_volume` 输出个股相对大盘量能≥+10%与5日放量≥1.3x（软信号）；信号经中继箱 `signal` 通道推 APK |

**当日量能统计接入情况（§277）**：`t_volume_profile.py` 的 1m 量比/5·10min 历史量能桶、`vp_quadrant_gate.py` 的日线量价象限、`t_scenario.py` 的 `vol_ratio20` 此前已在做T链路中；「个股量能相对大盘≥+10%」与「5日最大量/20日中位≥1.3x」由 `t_rel_volume.py` 计算，以软信号接入 `t_timing.evaluate()`（展示）与 `t_scenario.predict()`（概率/振幅倾斜），**不做硬买卖闸**（§272 实证：放量硬闸伤收益）。

**共识纪律**：`qmt_bridge_order.py::submit_sell_orders()` 是唯一写 `data/qmt_bridge/orders.json` 的入口；按票独立状态机、单线程串行汇总写桥，不为每只持仓开并发线程。

## 二、选股算法：文件地图与调用链

选股主线 = **XML DAG**（单一事实源 `app/src/main/assets/usecases/*_pipeline.xml`），PC/exe/回测共用 Python 执行端，APK 用 Kotlin 镜像节点。

| 层 | 文件 | 核心函数/类 | 算法要点 |
|---|---|---|---|
| DAG 引擎 | `app/src/main/assets/usecases/usecase_pipeline.py` | `parse_pipeline()` / `Pipeline.build()` / `Ctx` / `UseCaseRunner.run()` | 解析 XML NodeList+Links → Kahn 拓扑排序 → 逐节点按 `module` 分派执行，`ctx.stageOutputs` 存每节点输出（`with_stages=True` 供逐节点归因），`DAG_LOG` 打节点进出日志 |
| 链定义 | `app/src/main/assets/usecases/*_pipeline.xml` | — | 三态链：`short/mid_term_{bullish,oscillation,bearish}_pipeline` + `market_rotation` + `stock_picking_common`；四相链：`phase_a_prior → phase_b_screen → phase_c_score → phase_d_veto → phase_e_exec` |
| 大盘/市场闸门 | `smalltools/screen/regime_gate.py`、`bench_gate.py`、`trend_gate.py` | `state_of()` / `bench_of()` | 四大指数（sh000001/sh000688/sz399006/sz399001）判三态与仓位档，科创50空头闸门、基准指数映射 |
| 股票池与过滤 | `smalltools/screen/pool_filters.py`、`quality_gate.py`、`hold_age.py` | `apply()` / `check()` / `t_signal_eligible()` | ST 全池排除、主板过滤、持仓 T+1 资格、锁仓/核心仓剔除、质量闸门 |
| 打分与轮动 | `smalltools/screen/rotation_engine.py`、`regime_pick_rank.py`、`ambush_rank.py`、`candidate_resonance_filter.py` | `score()` / `rank()` | 板块轮动位置、动量/反转排序、共振过滤；雷达 TOP10 趋势加分由 `smalltools/_ambush_rank.py::_trend_of()` 实现 |
| APK 镜像 | `app/src/main/java/com/chin/stockanalysis/strategy/topology/nodes/`、AutoTradeExecutor | `NodeRegistry` / `runOnce()` | 与 PC 同口径的 Kotlin 节点（含背离 `DivergenceAlgo.kt`、共振闸、MA20趋势闸），保持双端一致 |

## 三、核心算法中文解释（公式与决策逻辑）

**做T · T-1 区间（`t_range.predict_range`）**：取近 20 日 `(high-low)/prev_close` 中位数作基准振幅，按振幅体制缩放；用 `up_share=(high-open)/(high-low)` 把振幅非对称分配给开盘上方/下方，得到 `pred_low/pred_high`；再叠加大盘状态、情绪、连跌连涨偏移和除权提示。盘中 `live_tiers()` 用实时价 + 当日缺口 + 大盘三态重算三档低吸/高抛，计划书与实盘挂单共用同一份档位。

**做T · 三情景概率（`t_scenario.predict`）**：概率 = 近 180 日低开/平开/高开分桶频率（Dirichlet 平滑）× `exp(0.65·tilt·sgn)`；`tilt` 由大盘1/5日涨跌、昨日实体、收盘相对 MA5/MA10、量比×实体方向、MA5 斜率加权得到，并叠加 `t_rel_volume.rel_vol/80`（±0.2）。每档区间 = 昨收 × (1+典型缺口) 再按历史 `up_share` 与 `vol_k` 非对称展开。9:25 `refine_auction()` 与 9:30 `refine_open()` 逐级重算，概率和恒 100%。

**做T · 开盘方向（`t_decision.decide`）**：`gap=(open/prev_close-1)×100`，按RULES表自上而下匹配「缺口区间 × 大盘状态」。低开→正T（等回踩不扫开盘）；+0.5~3%高开→等早盘冲高反T；≥+5%高开→开盘直接卖；CRASH→只反T；连跌≥6且CRASH降级震荡允许低吸，连涨≥9且BULLISH降级防追高。买卖挂单价 = 开盘 ± 分桶估计上下影 `_shadow_est(gap) × 0.5`。最后依次过强共振闸、个股MA20不下行闸、基准指数闸。

**做T · 滚动计划与实盘闭环（`rolling_t.plan_t` / `etf_forward_t.run_once`）**：反T卖价对齐 `live_tiers` 卖档，`buy=sell-step`，要求 `step ≥ 双边费 + 最低净利`，仓位 = `min(动态档位, 持仓20%, 可卖)` 向下取整100股，单日最多3轮；正T要求低开 `< fwd_buy_below` 且2分钟斜率 ≥ -0.30%，按1m量比自适应下浮限价。用户 `min_sell_price/max_buy_price` 只写进 `user_gate` 元数据，**信号照发、下单前**由 `t_order_gate.filter_orders()` 拦截，拦截明细落 `data/records/t_order_gate.json`。

**选股 · XML DAG（`usecase_pipeline.Pipeline.build` / `UseCaseRunner.run`）**：解析 `NodeList` 与 `Links` → Kahn 拓扑排序（并行节点按 XML 顺序稳定排列，有环即报错）→ 按 `ctx.stage_outputs[node_id]` 传递各节点输出。`Ctx` 与 APK `PipelineContext.stageOutputs` 同口径；`with_stages=True` 记录每节点中间结果供归因诊断，`PHASE_DROP` 可无侵入消融节点。

**选股 · 量价因子与订单生成（`_volume_price_factor` / `_generate_orders`）**：量价因子比较个股相对基准（沪深300）的 n 日强弱与量能确认，牛市给「相对强+低价前排」加分，震荡/熊市只保留无量/缩量/弱相对惩罚；订单生成叠加看空K线形态否决（吞没/乌云盖顶/三乌鸦/黄昏之星）与个股三类趋势匹配，下跌趋势直接拦截，机构保送输入按实证跳过三重拦截。

**已补齐中文 docstring 的函数**（只增注释、不改行为）：`rolling_t._load/_dump/_snaps`、`etf_forward_t._new_order/_submit/_cancel`、`t_decision._match/_shadow_est/_pos_overbought_note`、`t_range._median/save_plan`、`t_scenario._gap_key/_gap_threshold/_one_scenario/to_text`、`regime_gate._state3/_pos60`、`rotation_engine.load_cache/board_of`、`usecase_pipeline.Node/Pipeline.build/register/_volume_price_factor/UseCaseRunner`。

## 四、常用复现命令

```bash
python smalltools/t/t_scenario.py 588170
python smalltools/t/t_timing.py --code 588170
python smalltools/t/t_rel_volume.py 588170 510500
python smalltools/t/etf_forward_t.py --sim
python smalltools/qmt/qmt_bridge_flow_sim.py
python smalltools/tools/exe_smoke_full.py
```
