---
name: t-preflight-stats
description: 个股/ETF 做T前预检与参数统计（StockAnalysis，2026-12-26）。当要给某只票做T、检查做T参数是否合理、或问「做T前要看哪些统计/哪些参数要UI设置/为什么反T胜率高还亏」时使用。核心：T-1板块×上证+MA5/10+当日开盘缺口→定正T/反T/不做与step范围；强次日必须当天买回(卖价+0.5%认错/截止市价)；输入只用T-1与开盘缺口、绝不用当日未来数据。
---

# 做T前预检与参数统计（t-preflight-stats）

## 0. 一句话口径
**做T前先跑预检：先判「能不能做、做正T还是反T」，再定 step/仓位/买回规则。**
单一事实源 = `smalltools/t/t_preflight.py`（PC）+ `app/.../strategy/trade/TPreflight.kt`（APK 镜像，常量/阈值必须一致）。

## 1. 何时使用
- 用户要新开/调整某只票的做T参数（如 588170、持仓做T池）；
- 复盘「为什么这笔反T卖飞/胜率高还亏」；
- 新增做T标的或更换指数/板块关联；
- 改任何做T准入/买回规则前后必须复算（stats-knowledge-base：结论落 `data/stats_archive/` + 手册 + 经验笔记）。

## 2. 分析流程（直接执行，无需反复询问）
1. **跑预检**：`python smalltools/t/t_preflight.py --code <6位> [--price P --open O --prev-close PC]` → 输出 `mode`（REVERSE_T / FORWARD_T / NO_T / WAIT）、`allow_reverse_t`、`strong_next`、`step_hint`、`reasons`。
2. **重跑统计（需要重新标定时）**：
   - `python smalltools/bt/t_micro_588170.py`（缺口/MA/双指数/高频step/时段，约15s）；
   - `python smalltools/bt/t_588170_strategy_opt.py`（T-1对齐×缺口、强次日买回规则、正T对照，约3s）。
   - 新标的需有 QMT 60s DAT（`D:/QMT/datadir/{SH,SZ}/60/{code}.DAT`）和解压后的 kline_store 日线。
3. **生成参数表**：填 §3 的 10 项统计/参数 → 写入 `data/t_stock_profiles.json`（票级）+ `data/qmt_order_monitor.json`（全局买回/纪律）+ 必要时 `trade_guard`。
4. **验证**：
   - PC：`python -m py_compile smalltools/t/t_preflight.py smalltools/t/rolling_t.py smalltools/qmt/qmt_order_monitor.py`；
   - APK：`./gradlew.bat :app:compileDebugKotlin --offline`；
   - 回归样例：见 §6。

## 3. 做T前必须统计/输出的参数（预检表）

| # | 参数 | 口径/来源 | 588170 实测依据 | 是否需要 UI |
|---|---|---|---|---|
| 1 | T-1 板块指数涨跌 | 科创50/创业/上证前收→收盘；关联：588/589/688/689→sh000688、300/301/159→sz399006、其余 sh000001 | K涨S跌/齐涨次日偏强；K跌S涨次日弱 | 否（自动算，可选显示） |
| 2 | T-1 上证涨跌 + regime | `K涨S跌/K跌S涨/KS齐涨/KS齐跌/其它`（阈值 ±0.3%） | 反T安全顺序：双跌(F0.98) > 双涨 > 其它 > 背离(0.19) | 否（自动） |
| 3 | T-1 该票 MA5/MA10 | 昨收<MA5、MA5<MA10；用于反T方向闸 | 昨收<MA5 反T -23,823→-4,203(PF0.75)；MA5<MA10→-7,272(PF0.64) | 否（自动） |
| 4 | 当日开盘缺口 | `(open/prev_close-1)*100`；高开≥+0.3%、低开≤-0.3%、其余平开 | 高开反T +1,829/PF1.26；低开反T -16,336；平开 -9,316 | 阈值可放高级设置（默认 0.3） |
| 5 | 决策 mode | 高开 &（regime≠其它 或 昨收<MA5 或 MA5<MA10）→ REVERSE_T；低开→FORWARD_T；平开/高开横盘→NO_T；缺数据→WAIT | 高开+R2 过滤 n=69 胜87.0% 净利+5,113 PF3.02（step0.01） | 否（自动，可关 `preflight_gate`） |
| 6 | 强次日标记 | T-1 板块涨>+0.3% 或 regime∈(K涨S跌,KS齐涨) | 齐涨日反T死等 -8,788 → 提前认错 +0.5% -4,313 | 否（自动） |
| 7 | 买回规则 | 强次日：卖价上方+0.5%认错买回 + 超时/14:40 当天市价买回（不延后到次日）；普通：近价 step/2 买回，超时按原逻辑可延后 | 强次日 stop_up 亏损减半 | `strong_next_stop_up_pct` 全局可配(默认0.5)；`rebuy`(auto/always/never) 票级 UI |
| 8 | step（差价） | 低价 ETF(<1元) 夹在 **0.01~0.02**；高价股按 `px*base/0.75` 取 tick；参考 `step_hint`：强次日反T 0.015、普通反T 0.01、正T 0.02 | 0.005 完成78.4%但胜率47.6%、净-26,267；0.01/0.015/0.02 过滤后均正 | `spread`/档位 UI（0.01/0.015/0.02 三档） |
| 9 | 仓位/轮次 | 单轮 `dynamic_position_lot` 5~20% 或静态 lot；单票每日 ≤2 轮；单笔/日单数 `trade_guard` | 放宽到 4/8/99 轮亏损扩大；1000份受最低费6元限制 | lotMode/dynamic_tier/上限 UI |
| 10 | 时段与收盘纪律 | 允许窗 `window`（默认 09:45~14:30，正T/反T按预检）；14:30 后不新开、14:40 截止；超时 90min | 高开反T宜早盘；低开正T全天；尾盘见低/冲高见 §14 | `window`/`reverse_t_cutoff_time`/`timeout` UI（高级） |

**正T 对照（低开日）**：588170 低开日 `开盘买→+step/2卖/14:40收盘卖` step0.01 n=120 胜83.3% 净利+7,206 PF5.81；step0.02 +13,346 PF3.10；高开日正T -10,693（禁止）；平开 -1,266（观望）。

## 4. 哪些参数需要 UI（推荐最小集）

**票级（读取/编辑 `data/t_stock_profiles.json`，建议放在「持仓编辑/做T参数」弹窗或「账户管理」票详情）**
- `enabled` 开关（该票是否允许做T）
- `spread` / 档位：0.01 / 0.015 / 0.02（低价 ETF；高价股按比例换算）
- 仓位：`lot` 或 `dynamic_tier`（动态 5~20%）或 `lotMode`（dynamic/static）
- `window` 允许做T时段（默认 09:45~14:30）
- `rebuy`：auto（默认）/ always（必买回）/ never（只减仓）
- `preflight_gate`：默认 on；关闭后不做 T-1/缺口预检（不推荐，仅调试）
- `rebuy=auto` 下 `strong_next` 自动强制 REVT（代码内部，不需 UI 开关）

**全局（`data/qmt_order_monitor.json` / 做T设置页「高级」折叠）**
- `strong_next_stop_up_pct`（默认 0.5%）、`strong_next` 是否强制当天买回（默认开）
- `t_max_per_stock_day`（2）、`reverse_t_timeout_min`（90）、`reverse_t_cutoff_time`（14:40）、`t_min_spread_pct`（1.5）
- `reverse_t_near_rebuy_min_profit_yuan`（50，按仓位应缩放：`max(2, lot×0.0025)` 仍建议保持可配）
- `reverse_t_defer_on_fly`（普通日超时是否延后到次日；强次日不受此项控制，一律当天买回）
- 阈值高级项：`GAP_HIGH_PCT=0.3 / GAP_LOW_PCT=-0.3 / T1_MOVE_PCT=0.3 / STRONG_NEXT_BENCH_PCT=0.3`

**不需要 UI（代码/预检自动计算）**：T-1 板块/上证涨跌与 regime、MA5/MA10 关系、gap kind、`allow_reverse_t`、`strong_next`、`step` 夹取、`stop_up` 是否启用、单位/费用换算。

## 5. 与现有做T算法接线（2026-12-26）
| 层 | 文件 | 行为 |
|---|---|---|
| 预检 | `smalltools/t/t_preflight.py` / APK `TPreflight.kt` | 输出 mode/allow_reverse_t/strong_next/stop_up_pct/step 范围 |
| 计划 | `smalltools/t/rolling_t.py::plan_t` | 预检不过 → 不产出反T卖单（`make_plan` 的 `preflight_skips` 记原因）；step 夹 0.01~0.02；强次日 `_rebuy_decision` 强制 REVT；plan 增加 `preflight/strong_next/stop_up_pct/no_defer` |
| 买回 | `smalltools/qmt/qmt_order_monitor.py::decide_reverse_t` | 登记成交时写 `strong_next/stop_up_pct`；强次日：涨破卖价+0.5% 提前买回、超时/截止当天市价买回不再延后；普通日保持原近价/亏损闸/延后逻辑 |
| APK | `TPreflight.kt` + `AutoTradeExecutor.runOnce` | 当日 K 线可得时镜像拦截（反T须 allowReverseT；低开/NO_T 拦高抛；预检不过跳过）；APK 取不到 open 时返回 null 不阻断（保守） |
| 展示 | `t_plan_text.py` / plan 的 `why` | 追加预检摘要行（T-1 regime/缺口/MA/强次日） |
| 满仓滚动（2026-12-26） | `stock_t_profile.py`（`default_roll_mode/roll_mode`）+ `rolling_t.py::plan_t` + `qmt_order_monitor.py::decide_reverse_t` + exe `holdings_merged_tab.py` + APK `AutoTradeExecutor.kt` | ETF/高息股默认 `lotMode=full_roll`：单次高抛=全部可卖持仓、有卖必买回、总股数不变；回落 step/2 买回，涨破+0.5% 认错买回，14:40 截止市价买回绝不 defer/expire；**必须保留 T-1 预检准入**（手册 §257 实测：无准入 n=266 净 -23823 元/PF0.52；带准入 n=69 净 +5112.6 元/PF3.02） |

## 6. 回归与样例
```bash
python smalltools/t/t_preflight.py --code 588170
python -m py_compile smalltools/t/t_preflight.py smalltools/t/rolling_t.py smalltools/qmt/qmt_order_monitor.py
./gradlew.bat :app:compileDebugKotlin --offline
```
关键单测样例（mock）：
- 588170 `gap=+0.6%`，T-1 `kc=+1.1% / sh=-0.4%`（K涨S跌）→ `mode=REVERSE_T, strong_next=True, stop_up_pct=0.5`；
- `gap=-1.2%` → `FORWARD_T, allow_reverse_t=False`；
- `gap=+0.5%`，T-1 `kc=+0.05% / sh=+0.05%` 且昨收≥MA5、MA5≥MA10 → `NO_T`；
- `decide_reverse_t`：`strong_next=True, cur=sell*1.006` → `action=buyback`（提前认错）；`now_hms=14:41, strong_next=True, cur=sell*1.1` → `action=buyback`（不再 defer）；`strong_next=False` 同样超时仍按原 `reverse_t_defer_on_fly`。

## 7. 关键避坑（写死，别再犯）
1. **严禁用当日收盘/当日板块涨跌做过滤**（未来函数）：所有 T-1 特征必须先排除 `date == today` 的 bar，再取最后两根/最后 5/10 根。
2. **胜率高≠赚钱**：反T 完成率 72.6%、胜率 75.6%，但完成平均 +133 元/笔、超时卖飞平均 -678 元/笔（盈亏比 0.17）→ 单笔期望 `0.726×133 + 0.274×(-678) ≈ -89 元`。提胜率要靠**压超时尾部**（强次日早买回/高开+空头准入），不是继续缩 step。
3. **提频 ≠ 提胜率**：step 0.005 完成率 78.4% 但胜率 47.6%、净利更差；588170 锁 0.01~0.02。
4. **盈亏比分布**：K涨S跌/齐涨/双跌 次日盈亏比与胜率>1；K跌S涨 是反向（板块次日偏弱 61.5% 下跌）→ 反T 顺势，不在多头/板块强于上证时逆势硬做。
5. 仓位 1000 份受 ETF 双边最低费 6 元制约（step0.01 完成仅净约 4 元/轮）→ 实盘滚动 ≥5000 份，UI 上低于 5000 份需提示；三类买点防卖飞封顶已改为 `dynamic_position_lot.adaptive_bp_cap()` 按价格/仓位/双边费自适应（5%~20%）。
6. **满仓滚动尾盘放弃买回默认关**（手册 §257.5 / §257.8）：588170 实测放弃当天买回转后续补回会把尾部亏损从 -644 放大到 -2000~-8000 元/笔，维持 +0.5% 认错买回；可选兜底阈值按 **tick/近20日振幅自适应**（`adaptive_abandon_threshold()`，≈amp20×12%，下限 2 tick、上限卖价 1%；588170 推荐 4 tick≈0.57%、补回上限 1 tick），支持 `full_roll_abandon_by_code` 按票覆盖与 exe 做T参数弹窗「满仓滚动·尾盘放弃买回」编辑（`off/auto/ticks/pct`），APK `full_roll_abandon.json.byCode` 同口径；登记 `FULL_ROLL_DEFER` 期间禁止同票新开卖单。
7. 预检/统计结论变更必须同步：`t_preflight.py` ↔ `TPreflight.kt` ↔ 手册 §253 ↔ 经验笔记第十四节。
