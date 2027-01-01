---
name: stock-holding-t-playbook
description: StockAnalysis 任意股票/ETF 的「持仓管理 + 做T + 人工/自动订单协作」通用作战手册。当用户问「这只票怎么持仓管理/怎么定做T参数/用哪套方案/何时加仓减仓/人撤单机器怎么协作/如何把 588170 经验用到别的票」时使用。沉淀 588170 的 3m 实时分时、54 组 IS/OOS 组合回测、人工/自动订单契约与风控闸，全部泛化为按代码自适应的只读分析与过闸执行流程。
---

# 持仓管理 + 做T 通用作战手册

## 0. 分层原则（不可颠倒）
1. **总持仓管理**：以**大盘三态 + 板块趋势 + 个股趋势**为主（MA5/10/20/60、pos60、板块 `t_sector_gate.trend`）。板块 `down` 默认只许高抛减仓；仅 09:30~10:00 有 `t/early_absorb.py` 分时承接确认（A 低位放量拉起 / B 低开近 BOLL 下沿）且**上证当日>−0.5%** 时豁免正T低吸与选股排除（严格下一根 1m 入场 A/B：全样本 46.5%/PF0.87，加上证闸 60.7%/PF1.55；大盘20日<-8% 仍绝对停做）。
2. **3m 当日分时**：只作**个股加减仓、做T与脉冲的参考**，以及做T系统自算参数的输入；**不参与选股打分、不替代趋势主决策**。
3. **做T参数**：盘中每 3 分钟由当日 QMT 1m 聚合桶实时重算（`t_auto_params.compute_intraday`），昨收 `ref_prev_close` 仅参考；收盘后按日线 `as_of` 归档。
4. **方案执行**：仅在满足因果条件且通过全部生产闸时执行；不绕过 `t_order_gate`、统一在途限额池与人工接管抑制。

## 1. 一键入口
```bash
# 单票只读完整体检（趋势/3m 分时/做T实时参数/持仓参数/组合条件）
python .codebuddy/skills/stock-holding-t-playbook/scripts/run_playbook.py --code 588170

# 全持仓组合条件评估（默认 dry，不加 --place 不投递）
python smalltools/t/combo_t_engine.py --all

# 订单/撤单/人工接管冒烟 + exe 真实入口多场景模拟（非交易时段可跑，沙箱零生产写入）
python smalltools/qmt/order_smoke_test.py
python smalltools/qmt/exe_cancel_sim.py

# 通用 exe 页面切换自测（无交互桌面自动走进程内调试通道）
python smalltools/tools/exe_page_switch_probe.py --tabs "工作台,股池,自动交易,命令表"

# 人工暂时防守减仓意图查询/解除
python smalltools/t/manual_intent.py --code 588170
python smalltools/t/manual_intent.py --code 588170 --clear

# 统一做T模式自动推断 / 用户选择（AUTO/当日反T/当日正T/隔日反T/隔日正T/只观察）
python smalltools/t/t_mode.py --code 588170
python smalltools/t/t_mode.py --code 588170 --set OVERNIGHT_REVERSE

# 按持仓股数+股价自适应做T股数（稳妥13.5% / 强势25%持仓市值）
python smalltools/t/t_lot.py --code 588170
```

## 2. 做T参数与方案选择（全部按代码自适应，不照搬 588170 数值）
- **3m 实时参数**：`t_auto_params.compute_intraday(code, bar_min=3)`，用「当日命中桶均幅中位数」推导 `fwd_buy_below` / `fwd_sell_price` / `spread` / `rebuy_step`，夹目标 0.3%~0.8%、触发 0.2%~0.5%；`etf_forward_t.decide_entry` 优先消费。
- **时段窗**：`09:31~09:40` 低开窗（按实时价下浮 2~3 tick）、`11:10~11:30` 午前高胜率窗（买价下浮 2 tick、止盈 买价+0.004、止损 -0.5%，依据下午触 +0.5% 67.1%）；14:45 截止。
- **趋势闸 + 条件两档（通用最优，手册 §308）**：`smalltools/t/combo_t_engine.py` 对任意有当日 1m bar 的票评估：
  - `C1`：`vwap_dip`（当根低点≤截至当根累计 VWAP−4tick 且收出下影）+ **20 根斜率 ≥ −0.1%** → 两档 `VWAP+0.005` / `VWAP+0.010`，无硬止损；
  - `C2`：`11:10~11:30` 午前窗 + **20 根斜率 ≥ +0.2%** → 同两档 + −0.5% 止损；
  - `C3` **大盘弱势抢卖**：上证当日跌幅 ≤ −0.5%（`_index_day_chg()` 实时/日线因果）→ 改为单档 `VWAP+0.001` 全清。247 日 A/B：弱势日 n=61，原 C1 net −22940/PF 0.40/胜 39.3%，C3 降至 −9000/PF 0.63/胜 63.9%，全样本 net 4440→18380（PF 1.06→1.33）；
  - 两档各卖 1/2（C3 全清单档），逐档过 `t_order_gate.check()` 并经 `qmt_bridge_order` 投递；不满足条件或板块下行不动作。
- **统一做T模式（`smalltools/t/t_mode.py`）**：单状态机覆盖 `INTRADAY_REVERSE / INTRADAY_FORWARD / OVERNIGHT_REVERSE / OVERNIGHT_FORWARD / HOLD / AUTO`。`score = sign(20根斜率) + (≥14:30) + (尾盘量比方向) − (周五/|VWAP偏离|>2% 惩罚)`，`≤-1 → 隔日反T`、`≥+2 → 隔日正T`、中间按 VWAP 偏离与板块 trend 决定当日反T/正T/HOLD；每次 `effective()` 落 `data/records/t_mode.json` + history 留痕。「持仓管理」面板显示状态行并允许互斥单选覆盖（`AUTO` 恢复自动推断）、60s 自动刷新系统推荐，`holdings_flow_daemon._t_mode_once` 每轮重算；`combo_t_engine.plan()` 消费 `allows(code,'sell')`，`OVERNIGHT_REVERSE` 同步 `manual_intent`（次日价≤触发价才低点接回，当日不强平）。
- **按持仓股数+股价自适应股数（`smalltools/t/t_lot.py`）**：非全市场固定 20000；按「持仓市值 × 比例」换算（稳妥 13.5% / 趋势转强+放量 25%），单笔≤持仓 30% 且≤参考市值 2.8 万，100 股向下取整，现价取 QMT/腾讯实时（非成本价），附单次价差毛利估算；588170（212600股@0.70）稳妥≈28700 / 强势≈40000，50 元/1000 股→100 股。支持按票 `user_lot` 锁定，已接入 `combo_t_engine.plan` 与 `overnight_reverse_t.plan`。
- **可编辑共同参数（`t/t_mode_config.py`）**：早盘A/B thresholds、止盈0.8%/止损−0.5%、上证弱势闸−0.5%、隔日反T/正T分数阈值均落 `data/records/t_mode_config.json`，支持全局+按票覆盖，持仓管理面板可显示/编辑、APK `TCommon.kt` 镜像。
- **共振伏击（Resonance Ambush，原备选池埋伏）注入四周期**：`resonance/ambush_usecase_filter.py` 五年A/B显示中/长线硬过滤把收盘 PF 1.26/1.19 提至 1.74/1.91；**完全切换四周期输入到埋伏反而不如原链**（最高价 +12.5%→+5.8%），但叠加分板块质量后收盘 PF 1.18→1.37~1.39；`board_quality_usecase.py` 对四周期软加权。exe 提供「原选股链/备选池埋伏」一键互斥切换；候选不设额外日限。信号因收盘后确认统一打 `close_only=True / ⏱收盘`，真实可执行=次日开盘。核心口径=买共振≥3且卖=0（或净买≥3）+ 信号日涨幅≤3% + 趋势闸 + 有效性过滤。
- **四模式实证与三区间信号**：588170 248 日 1m（`bt/t_modes_multiyear_bt.py`）：当日反T 91.5%/+0.446%/PF4.23 > 隔日反T 42.9%/+0.215% > 当日正T 48.6%/−0.135% > 隔日正T 75.7%/−0.535%；`t_mode.infer()` 弱势默认当日反T（仅 score≤−3 极端弱势用隔日反T不强平），隔日正T 默认关闭。`t/regime_t_signals.py` 按文档落地 BB 带宽>8%且扩张=STOP、下跌区只反T+09:30~10:00 `early_absorb` 豁免（A|B+量能≥1.0+昨BOLL下沿+TP0.8%/SL−0.5%+上证>−0.5%，IS 91.7%/OOS 80.0%）、震荡区四维共振+量能、上涨区低吸为主。
- **五年备选池埋伏与分板块质量**（`bt/ambush_multiyear_bt.py`）：2022~2026 1651 条纯最高价口径 93.8%/+6.59%（次日开盘 97.8%/+6.61%），科创 +7.49%/创业 +7.72% 高于主板 +5.47%；`board_quality_filter.py` 分板块 PE 容忍（主板50/创业80/科创150，均要求不亏损）已接入 `resonance_ambush.py` 排序权重。
- **备选池埋伏分工与追踪**：APK 保留本机日线共振自算；PC 远程下载/exe 巡诊用 `resonance/ambush_minute_patrol.py` 的 1m 分时买点与 D+1~D+5 **纯最高价**口径（不含收盘价；展示信号价 84.0%/+2.45%，1m 分时成交 100%/+3.65%），独立追踪走 `resonance/ambush_track.py`（与三周期选股/震荡短线分开，1m VWAP+斜率+量比+上证+板块动态高抛）。
- **人工大额减仓的意图（不可猜，UI 显式选择）**：总持仓基准仍按 `holding_plan_stats`，下跌中人工净卖 ≥ 原持仓 20% 默认记 `temporary_defensive / auto_rebuy=False`；「持仓管理」面板提供「意图：暂不买回 / 隔日反T买回 + 买回价 + 股数 + 保存意图」控件，或 `python smalltools/t/overnight_reverse_t.py --code <6位> --suggest` 给触发价。选隔日反T后仅现价≤触发价才分批买回（≤40000/档、≤3档，不追高），板块仍 down 时仍被 `t_sector_gate` 拦；要永久降底仓在持仓管理保存新比例。
- **隔日反T网上依据**：A股隔夜负收益（上证58%低开均−0.37%、中证全指日内胜57% vs 隔夜42%），弱势期高抛→次日低开接回为顺风，绝不追高回补（同花顺 1m 回测显示「偏离均价强制回补」5只中4只亏）。
- **单档 vs 两档证据**：246 日 1m A/B 中多档阶梯+斜率撤单重挂跑输单档（§303）；但「**非下行两档 / 下行单档**」在 54 组 IS/OOS 网格中为唯一稳定正收益族（C1 n=46 net +15620 / PF 4.91，IS+OOS 双正；C2 n=23 +4349 / PF 2.54），触发日占比 18.6%/9.3%，样本小需滚动扩样验证。

## 3. 人工 / 自动订单协作契约（必须遵守）
1. **不可变归属**：每笔意图生成唯一 `request_id=REQ<yyMMddHHmmss><4hex>`（`smalltools/qmt/request_id.py`），编进 `qmt_bridge_order` 的 `id/tag` → WBO `user_order_id` → `fills.json.id` / `orders_export.json.remark`，**request 与 result 同号**；`trace(rid)` 可查 route（paper/qmt_live/local_only/dry_run/pending_gate/blocked）、`blocked_by`、`broker_order_id`、`result`。
2. **归属分离**：`owner_type=STRATEGY|MANUAL`（`qmt_order_monitor._is_strategy_order` 单一事实源）。机器**绝不自动撤改**无标记 MANUAL 单；人**可撤改任意 STRATEGY 单**。
3. **统一限额池**：`inflight_exposure.snapshot()` 以 `order_lifecycle.trace()` 为单一事实源，PENDING/INFLIGHT/SUBMITTED/UNCERTAIN 四段 + 人工/策略全部计入；`t_order_gate.check()` 强制执行：`UNCERTAIN>0` fail-closed、在途卖+本笔>持仓拦截、在途买+本笔>上限拦截。
4. **撤单同步**：`qmt/cancel_sync.py` 跨进程文件锁 + 撤单前复查最新 `orders_export.json`（fresh≤60s）；用户先撤/已成 → 跳过自动撤单；锁被占用 → 跳过本轮，不并发重复撤。
5. **人工撤策略单后加价重卖**：`qmt/manual_takeover.py` 检测策略单被撤 → 600s 抑制同票同向自动重挂；用户新挂高价单为独立 `request_id` + MANUAL 归属，不参与自动撤改但计入统一限额池；`request_id.trace` 标 `cancel_by=MANUAL`。

## 4. 风控闸与避坑
- **1m 量价方向分流 + 量能确认（2026-12-31，`t/t_timing_split.py`）**：不能只用「现价<静态触发价 且 斜率不再下行」就发低吸高抛——11:12 588170 在阳/阴量比0.88、VWAP上方+0.50%、相对量能−17.8% 的无量冲高段发「低吸0.698/卖0.704」，随后下探0.690。正T低吸必须同时过 `volume_confirm()`（近10根阳/阴均量比≥`fwd_up_down_vr_min=0.6` 或 近3/前10放量且斜率为正、3m量比≥0.90、VWAP偏离≤+0.20%）；3m斜率≥+0.25% 且 VWAP上方≥+0.15% 改 `ETF_REV` 高抛；无量且方向不明一律 HOLD。三处入口同源：`t_signal_push.collect()`、`rolling_t.plan_forward_t()`、`etf_forward_t._plan_rows()`；且 `collect()` 对持仓票放量上冲（vr≥1.2 或 阳/阴量比≥1.5）会独立发 `ETF_REV`（不依赖是否存在 ETF_FWD 计划行）。249日1m回放（20000股/10min节流/60min闭环）：OLD 净+18860/PF1.30 → NEW_BOTH（低吸+放量高抛）**净+19120/胜47.9%/PF1.59**。参数在「操作参数」面板（`t_mode_config`）可编辑。
- `t_sector_gate` / 选股 DAG `etfTrendGate` / APK `CandidatePool`：板块 `trend=down` 默认禁买单与排除候选，仅 09:30~10:00 `early_absorb.confirm()` 成立且上证当日>−0.5% 时豁免（双端经 `etf_sector_trend.json::early_absorb_exempt` 同步）；只放行高抛减仓。
- `t_order_gate`：大幅减仓≥30% 自动单拦截并通知人工；磨底脉冲闸（差价<0.8%、同票在挂卖≥1）；溢价>0.5% 禁追买；用户最低卖价/最高买价硬闸；人工接管抑制。
- 3m 分时无未来函数：只用当日已过 1m bar；日线分片 `load_store_for`，禁止全量 `load_store()`。
- **寻找机会卖出（`t/seek_sell.py` + APK `SeekSellGate.kt`，2026-12-31 / 2027-01-01 修订）**：持仓管理面板勾选该意图后，**不再以盈利≥2% 为前置硬闸**——盈利≥`min_gain_pct`（**可按每只持仓单独设置**，面板「最低浮盈」SpinBox / CLI `--set min_gain_pct=X`，默认2%，存 `data/records/seek_sell_intents.json`，经 `push_bundle.items.seek_sell_intents` 下发 APK `filesDir/seek_sell_intents.json`）且出现拐点=`寻高卖出`；未达该票阈值但出现明确走弱（MACD刚变绿/红柱收窄+量能转弱、KDJ K下穿D、OBV/BB自上向下穿均线、1m放量阳线尖峰后OBV/BB/斜率拐头）=`走弱离场`，同样输出 `SEEK_SELL` 推送；达标无拐点则继续寻高。只发信号不自动下 QMT 真单。
- **冲高回落提醒（`live/position_trail_alert.py` + APK `PositionTrailAlert.kt`，2026-12-31 重写）**：只认 PC 1m/3m/5m 分时因果——放量阳线拉升（3m斜率≥+0.6%、量比≥1.5）→ OBV自峰回落 + BOLL %b 自上轨区拐头 + 3m/5m斜率转负 + 自峰值回撤≥1%，且峰值相对成本浮盈≥+2%、**持有≥1交易日**（建仓当天不发）、**每票每日不限次**、按 600s 节流防刷屏；仅用建仓日之后的分时数据，绝不纳入买入前高点。只提醒不自动下单。
- **周期动态离场与优质基金池（`t/periodic_dynamic_exit.py`、`bt/quality_fund_pool_bt.py`、`bt/dividend_etf_collect.py`）**：高息中长线/ETF 入场后首次 MACD 红→绿或 OBV/BB 下穿均线即离场信号（2026 长线 −3.11%→−0.57%、基金 −2.73%→−0.82%）；旧基金回测池 22 只全为进攻型行业 ETF，缺低波红利。红利/高股息/低波 ETF 全集 100 只（93 只通过数据卫生）→ A股精选 10 只 `data/picks/etf_dividend_selection.json`（510880/515300/159207/510720/159307/159581/512890/515100/515180/515080，等权 +9.27%/回撤 −13.74%/波动 14.21%）；A/B（`bt/dividend_etf_source_ab.py`）三口径并集均优于基线、红利精选单跑更优（20日持有 +0.67%/PF1.59 vs 基线 −2.64%/PF0.55，动态离场 +0.52%/PF1.85 vs +0.10%/PF1.04，近10日3日 +0.05%/PF1.12 vs −1.83%/PF0.15）→ **已并入生产 `multi_source_usecase.SOURCES["基金"]`（32 只，默认 union）**；进攻 Top6 候选 `data/picks/etf_quality_pool.json` 仍待确认是否单独并入。2026 精选≠长期年化：历史长周期（QMT DAT 不复权 + 股息率估算）稳定且年化≥10% 仅 513530 港股通红利(价差10.66%/含息21.19%)、515450 红利低波50(含息12.64%)、515890 红利博时(11.81%，流动性弱)、515080 中证红利(11.43%)、515180 红利易方达(10.95%)；`bt/dividend_etf_history_bt.py`、`bt/cyclical_dividend_wave_scan.py`（周期高股息 Top20 wave+做T适配，**东财 RPT_SEO_DETAIL 2019起定增≥2次的 476 只频繁增发股（含兴发集团/云铝股份/中国神华/长江电力等）以 `dilution_flag` 标记不剔除，ETF 侧零命中**）。
- 统计类结论必须落盘 `data/stats_archive/*.json` + `docs/量化统计与算法手册.md` + 经验笔记（见 `stats-knowledge-base`）。

## 5. 参考与关联
- 建仓前分析：skill `pre-position-analysis`（趋势/预计价格区间/时段胜率/参数预置）。
- `references/params_and_schemes.md`：参数字段、C1/C2 条件、时段与季节统计、协作契约速查。
- 手册 §301/§302/§303/§305~§308、§322~§333；`smalltools/SCRIPTS.md` 脚本索引。
