---
name: stock-holding-t-playbook
description: StockAnalysis 任意股票/ETF 的「持仓管理 + 做T + 人工/自动订单协作」通用作战手册。当用户问「这只票怎么持仓管理/怎么定做T参数/用哪套方案/何时加仓减仓/人撤单机器怎么协作/如何把 588170 经验用到别的票」时使用。沉淀 588170 的 3m 实时分时、54 组 IS/OOS 组合回测、人工/自动订单契约与风控闸，全部泛化为按代码自适应的只读分析与过闸执行流程。
---

# 持仓管理 + 做T 通用作战手册

## 0. 分层原则（不可颠倒）
1. **总持仓管理**：以**大盘三态 + 板块趋势 + 个股趋势**为主（MA5/10/20/60、pos60、板块 `t_sector_gate.trend`）。板块 `down` 只许高抛减仓，禁低吸回补。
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
```

## 2. 做T参数与方案选择（全部按代码自适应，不照搬 588170 数值）
- **3m 实时参数**：`t_auto_params.compute_intraday(code, bar_min=3)`，用「当日命中桶均幅中位数」推导 `fwd_buy_below` / `fwd_sell_price` / `spread` / `rebuy_step`，夹目标 0.3%~0.8%、触发 0.2%~0.5%；`etf_forward_t.decide_entry` 优先消费。
- **时段窗**：`09:31~09:40` 低开窗（按实时价下浮 2~3 tick）、`11:10~11:30` 午前高胜率窗（买价下浮 2 tick、止盈 买价+0.004、止损 -0.5%，依据下午触 +0.5% 67.1%）；14:45 截止。
- **趋势闸 + 条件两档（通用最优，手册 §308）**：`smalltools/t/combo_t_engine.py` 对任意有当日 1m bar 的票评估：
  - `C1`：`vwap_dip`（当根低点≤截至当根累计 VWAP−4tick 且收出下影）+ **20 根斜率 ≥ −0.1%** → 两档 `VWAP+0.005` / `VWAP+0.010`，无硬止损；
  - `C2`：`11:10~11:30` 午前窗 + **20 根斜率 ≥ +0.2%** → 同两档 + −0.5% 止损；
  - `C3` **大盘弱势抢卖**：上证当日跌幅 ≤ −0.5%（`_index_day_chg()` 实时/日线因果）→ 改为单档 `VWAP+0.001` 全清。247 日 A/B：弱势日 n=61，原 C1 net −22940/PF 0.40/胜 39.3%，C3 降至 −9000/PF 0.63/胜 63.9%，全样本 net 4440→18380（PF 1.06→1.33）；
  - 两档各卖 1/2（C3 全清单档），逐档过 `t_order_gate.check()` 并经 `qmt_bridge_order` 投递；不满足条件或板块下行不动作。
- **人工大额减仓的意图（不可猜）**：总持仓基准仍按 `holding_plan_stats`，下跌中人工净卖 ≥ 原持仓 20% 由 `t/manual_intent.py` 记为 `temporary_defensive / auto_rebuy=False`，`t_order_gate` 禁自动买回；要永久降底仓在「持仓管理」保存新比例，要恢复自动低吸须 `--code <6位> --clear` 显式解除。
- **单档 vs 两档证据**：246 日 1m A/B 中多档阶梯+斜率撤单重挂跑输单档（§303）；但「**非下行两档 / 下行单档**」在 54 组 IS/OOS 网格中为唯一稳定正收益族（C1 n=46 net +15620 / PF 4.91，IS+OOS 双正；C2 n=23 +4349 / PF 2.54），触发日占比 18.6%/9.3%，样本小需滚动扩样验证。

## 3. 人工 / 自动订单协作契约（必须遵守）
1. **不可变归属**：每笔意图生成唯一 `request_id=REQ<yyMMddHHmmss><4hex>`（`smalltools/qmt/request_id.py`），编进 `qmt_bridge_order` 的 `id/tag` → WBO `user_order_id` → `fills.json.id` / `orders_export.json.remark`，**request 与 result 同号**；`trace(rid)` 可查 route（paper/qmt_live/local_only/dry_run/pending_gate/blocked）、`blocked_by`、`broker_order_id`、`result`。
2. **归属分离**：`owner_type=STRATEGY|MANUAL`（`qmt_order_monitor._is_strategy_order` 单一事实源）。机器**绝不自动撤改**无标记 MANUAL 单；人**可撤改任意 STRATEGY 单**。
3. **统一限额池**：`inflight_exposure.snapshot()` 以 `order_lifecycle.trace()` 为单一事实源，PENDING/INFLIGHT/SUBMITTED/UNCERTAIN 四段 + 人工/策略全部计入；`t_order_gate.check()` 强制执行：`UNCERTAIN>0` fail-closed、在途卖+本笔>持仓拦截、在途买+本笔>上限拦截。
4. **撤单同步**：`qmt/cancel_sync.py` 跨进程文件锁 + 撤单前复查最新 `orders_export.json`（fresh≤60s）；用户先撤/已成 → 跳过自动撤单；锁被占用 → 跳过本轮，不并发重复撤。
5. **人工撤策略单后加价重卖**：`qmt/manual_takeover.py` 检测策略单被撤 → 600s 抑制同票同向自动重挂；用户新挂高价单为独立 `request_id` + MANUAL 归属，不参与自动撤改但计入统一限额池；`request_id.trace` 标 `cancel_by=MANUAL`。

## 4. 风控闸与避坑
- `t_sector_gate`：板块 `trend=down` 禁买单（正T低吸/反T买回），只放行高抛减仓。
- `t_order_gate`：大幅减仓≥30% 自动单拦截并通知人工；磨底脉冲闸（差价<0.8%、同票在挂卖≥1）；溢价>0.5% 禁追买；用户最低卖价/最高买价硬闸；人工接管抑制。
- 3m 分时无未来函数：只用当日已过 1m bar；日线分片 `load_store_for`，禁止全量 `load_store()`。
- 统计类结论必须落盘 `data/stats_archive/*.json` + `docs/量化统计与算法手册.md` + 经验笔记（见 `stats-knowledge-base`）。

## 5. 参考与关联
- 建仓前分析：skill `pre-position-analysis`（趋势/预计价格区间/时段胜率/参数预置）。
- `references/params_and_schemes.md`：参数字段、C1/C2 条件、时段与季节统计、协作契约速查。
- 手册 §301/§302/§303/§305~§308；`smalltools/SCRIPTS.md` 脚本索引。
