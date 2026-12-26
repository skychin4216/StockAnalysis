---
name: t-patrol-backtest
description: 做T巡诊数据回测（为什么做T决策会错 + 配对口径修正前后对照）。当用户问「做T为什么老错」「巡诊盈亏对不对」「T_BUY/RT_SELL 胜率」「配对口径」「t_patrol_bt」「做T回测」或要每天收盘后台自动跑该回测时使用。核心：信号日只认可口径（卖=0且买>=3，或 卖>0且买-卖>=3；信号日后是后视镜不检查）+ APK 做T买入拒绝「趋势:下跌中」+ 巡诊配对改「同日优先+最近未配对(LIFO)」+ 每日 15:35 守护自动跑 `bt/t_patrol_bt.py`。
---

# 做T巡诊回测（t-patrol-backtest，2026-12-26 建立）

## 什么时候用
- 用户质疑做T推荐「为什么决策会错」「T_BUY 总是亏」「反T怎么判断对不对」。
- 改了做T信号/配对/巡诊代码后要回归。
- 需要在收盘后台例行刷新 `data/stats_archive/t_patrol_bt.json`。

## 数据与口径（单一来源 `smalltools/bt/t_patrol_bt.py`）
- 信号：`data/apk_picks/t_recs.jsonl`（APK/PC 做T推荐台账，`signal_type=T_BUY/RT_SELL`）。
- 价格：`data/kline_store.json` 分片（`load_store_for(codes, bars=400)`，不整库加载）。
- 清洗：剔除指数名/指数代码、`sz000001` 且 `suggested_price>100` 的指数误标。
- 前向：信号后第 3 个交易日收盘 / 信号价 − 1（`mean_cl3`/`median_cl3`）；
  方向胜 = T_BUY 涨/T_RS_SELL 跌占比；`hit1%` = 未来 3 日最高/最低相对信号价 ≥1%/≤−1%。
- 配对：同一票按日期顺序，旧口径 FIFO（先开先配）；新口径「同日反向优先，否则最近未配对(LIFO)」，
  数量取 min(买,卖)，盈亏=(卖价−买价)×数量。

## 实证结论（2026-12-26 首跑：n=85，2026-08-12 ~ 2026-12-21）
| 分桶 | n | 3日均% | 3日中位 | 方向胜% | hit1% |
|---|---:|---:|---:|---:|---:|
| T_BUY 全部 | 53 | -2.10 | -2.45 | 43.4 | 49.1 |
| T_BUY 含「趋势:下跌中」 | 17 | -6.37 | -8.59 | 17.6 | 23.5 |
| T_BUY 剔除「趋势:下跌中」 | 36 | -0.08 | +0.55 | 55.6 | 61.1 |
| T_BUY 支撑低吸 | 47 | -2.41 | -3.07 | 40.4 | 46.8 |
| T_BUY 低开缺口 | 6 | +0.30 | +1.78 | 66.7 | 66.7 |
| RT_SELL 全部 | 32 | -4.37 | -3.23 | 71.9 | 87.5 |
| RT_SELL 早盘冲高 | 12 | -8.92 | -7.95 | 100.0 | 100.0 |
| RT_SELL 高开缺口 | 12 | -6.81 | -5.54 | 91.7 | 91.7 |
| RT_SELL 阻力高抛 | 20 | -2.90 | -2.26 | 60.0 | 85.0 |
| RT_SELL 机构:拉升中 | 5 | -0.79 | +0.07 | 40.0 | 100.0 |

根因与修正：
1. **T_BUY 负期望主因 = 「趋势:下跌中」接飞刀**（-6.37%/胜17.6%）→ APK `TTradeEngine.kt` 给支撑低吸 T_BUY 与强共振 T_BUY 加 `trendDir != "下跌中"` 门槛（不改 RT_SELL 与低开缺口）。剔除后 3 日 -0.08%/胜 55.6%（接近打平，正T只宜小仓/选低开缺口或右侧确认）。
2. **RT_SELL 方向有效**（3日 -4.37%/胜 71.9%/hit1 87.5%），早盘冲高/高开最强；「阻力高抛」60%/85%；「机构:拉升中」小样本偏弱。
3. **巡诊配对旧 FIFO 失真**：按时间先开先配会把旧买单配到几天/几月后的卖单 → 旧 FIFO 20 对/胜15/+1138.79 元；改「同日优先+最近未配对(LIFO)」后 20 对/胜16/+1620.35 元（+481.56）。PC `AutoQuant/ui/gui/t_patrol_tab.py::pair_records` 已改，并过滤 `sz000001>100` 误标；PC 巡诊实测 36 只/23 对/+1467.39。
4. **信号日口径统一**：买入只在信号日当天判定「卖=0且买≥3，或 卖>0且买-卖≥3」（同日买卖可并存按净共振）；「信号日之后无卖共振」是后视镜，已从埋伏/共振闸/选股/做T全部移除（之后卖共振走退出/反T，不否决买入）。

## 每日收盘自动跑（已落地）
- `smalltools/publish_candidates.py::daemon_serve` 新增 15:35 槽位（rhythm flag `tpatrol`；
  排在 15:25 K线库更新 / 15:26 四周期刷新 / 15:32 龙头之后），进程内调用
  `bt.t_patrol_bt.run(quiet=True)`，失败按 `DH.backoff_fail("publish.tpatrol")` 退避重试，不阻塞后续；
  `dry` 模式跳过；`_load_rhythm()` 默认 `tpatrol=False`。
- 落盘：`data/stats_archive/t_patrol_bt.json`（字段 ts/name/cmd/n/window/detail/rows[]/pairing/pairing_delta/conclusion）。
- 依赖文件缺失/为空时脚本返回 n=0 空表不报错；不写 `smalltools/` 产物。

## 复现/回归
```bash
python smalltools/bt/t_patrol_bt.py
# 或进程内调用（守护/调试）：
python -c "import sys;sys.path.insert(0,'smalltools');from bt import t_patrol_bt as T;print(T.run(quiet=True)['conclusion'])"
```
- 改做T信号/巡诊配对后对比 `data/stats_archive/t_patrol_bt.json` 的 `pairing`/`pairing_delta` 与分桶表；
  注意样本只有 85 条（T_BUY 53），结论方向性参考、不能当硬阈值。
- 记录要求：新回测结果同时更新 `docs/量化统计与算法手册.md`（§251 或新节）+ `data/stats_archive/t_patrol_bt.json`。
