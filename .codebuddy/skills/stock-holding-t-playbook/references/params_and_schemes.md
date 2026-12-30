# 参数、方案与订单协作速查

## 1. 做T参数字段（按票自适应）
| 字段 | 含义 | 来源 |
|---|---|---|
| `fwd_buy_below` | 低开正T触发价（现价低于此允许低吸） | `t_auto_params.compute_intraday` 当日 3m 桶实时价推导 |
| `fwd_sell_price` | 正T预期卖价 | 同上（目标 0.3%~0.8%） |
| `spread` / `rebuy_step` | 最小差价 / 买回差价 | 命中桶均幅中位数 |
| `price_anchor` / `price_src` | 实时锚点与来源（当日 QMT 1m@HHMM） | 当日 1m 最新 bar |
| `ref_prev_close` | 昨收（仅参考） | 日线 |
| `calc_mode` / `bar_min` / `window_hm` | `intraday_live` / 3 / 最优桶窗口 | 当日实时分时统计 |

持仓管理面板：`holding_plan_stats.compute`（日线量能/成交额/均线/上证情景 + 246日 1m 定稿回测）+ 只读 3m 分时参考行。
选股侧：`intraday_ref.selection_ref` 只读行，不改打分。

## 2. 组合方案 C1 / C2（通用，满足即执行）
- C1 `vwap_dip + not_down + two + stop=0`：当根 `low ≤ cum_vwap − 4tick` 且 `close > low`，20 根斜率 ≥ −0.1%；两档 `VWAP+0.005` / `VWAP+0.010` 各半，14:45 未成交收盘了结。回测 n=46 / net +15620 / PF 4.91（IS/OOS 双正）。
- C2 `mid_win + up + two + stop=-0.5%`：11:10~11:30 内同样 VWAP 下探 + 20 根斜率 ≥ +0.2%；两档同上，止损买价 −0.5%。回测 n=23 / +4349 / PF 2.54。
- 时段窗与午前统计：11:10~11:30 买入后下午最高 > 买价 85.9%、+0.5% 67.1%、先不破 −0.5% 再达 +0.5% 49.8%（§301）。
- 局限：触发日占比 18.6%/9.3%，OOS 无亏损日令 PF 虚高，未扣费滑点；需滚动扩样验证。

## 3. 人工 / 自动订单协作契约
1. `request_id` 同号贯通：`REQ<yyMMddHHmmss><4hex>` → `orders.json.id/tag` → WBO `user_order_id` → `fills.json.id` / `orders_export.json.remark` → `request_id.trace(rid)`。
2. 归属不可变：`STRATEGY` / `MANUAL`；机器不撤改 MANUAL，人可撤改 STRATEGY。
3. 统一限额池：PENDING/INFLIGHT/SUBMITTED/UNCERTAIN + 人工/策略全计入，`t_order_gate` 强制拦截。
4. 撤单同步：`cancel_sync` 跨进程锁 + 最新券商导出复查（fresh≤60s），终态/已成跳过自动撤单。
5. 人工撤策略单后加价重卖：`manual_takeover` 600s 抑制自动重挂；新单 MANUAL + 新 rid，共享限额池。

## 4. 常用命令
```bash
python smalltools/t/t_auto_params.py --intraday --force --bar-min 3
python smalltools/t/combo_t_engine.py --all
python smalltools/qmt/order_lifecycle.py --code 588170
python smalltools/qmt/request_id.py --recent 20
python smalltools/qmt/order_smoke_test.py
python smalltools/bt/t_588170_combo_grid.py
python smalltools/bt/new_year_eve_1231.py
```
