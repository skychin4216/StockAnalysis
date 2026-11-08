---
name: phase-winrate
description: 四相链「正确率/盈亏比」测量与「熊市超跌反弹」口径。当用户问「四相正确率多少」「为什么熊市空仓」「超跌反弹成功率」「弹了就跑 vs 死拿」「四相 vs 三态盈亏比」或要改四相闸门/打分时使用。
---

# phase-winrate：四相链正确率口径 + 熊市超跌反弹

## 核心口径（必须先分清，否则结论全错）

「成功」= 买入后 D+1~D+5 期间上涨 ≥0.2%（用户 2026-11-03 定）。两套口径：

| 口径 | 定义 | 正确率 | 90% 可达？ |
|---|---|---|---|
| **峰值（弹了就跑）** | D+1~D+5 任一日最高价 ≥ 买入×1.002 | 93~100% | ✅ |
| **收盘（死拿 5 日）** | D+5 收盘 ≥ 买入×1.002 | 45~71% | ❌（A股5日近随机，天花板~60%） |

**铁律**：用户要「正确率 >90%」只能指峰值口径；说「死拿 5 日 90%」是物理不可能，直接据实说明。

## 关键事实（已实证，别重新怀疑）

1. **熊市不能完全空仓**。深跌超跌（5日跌≥8% 且 pos60≤20）博 β 反弹：峰值 94.2% / 收盘 5 日 +3.44%/胜 58.5%；
   熊市追动量 20 日 −7.6%/胜 16.7%（这才是空仓原本要避的）。
2. **熊市超跌反弹 = 短跌长涨**。fwd5 常仍阴跌（−4.4%），fwd20 转正（+5.8%/+27%）。
   →「弹了就跑」是必须的退出纪律，不是可选项。
3. **四相 vs 三态中线**：震荡市 fwd20/60 四相碾压（+9~12pp）；熊市 fwd20/60 四相也领先（+2~23pp）；
   唯一弱点熊市 fwd5。收盘口径盈亏比当前三态领先（2.15 vs 1.20），靠「紧止损+峰值止盈」纪律反超，不靠换选股。

## 超跌反弹选哪些板块 / 下跌中β怎么操作（`_bear_sector_bt.py`，数据驱动）

**板块（20日收盘反弹，熊市+深跌超跌）**：
- 反弹最猛=高β成长：油服工程+19%、军工电子+13.4%、金属新材料+12.9%、航空机场+12.3%、通信设备+11%、航天航空+10%。
- 反弹最弱=防守/低弹性：黑色家电−1.1%、家电龙头+1.0%、电力设备+1.2%、证券+1.7%、中药+1.7%、银行+2.6%。
- 原因：前期跌得深（高β）→ 超跌后均值回归弹性大；防守板块抗跌→反弹也弱。**前期跌幅深 = 反弹弹性大**。

**下跌形态（20日收盘，决定该买该拦）**：
- 急跌(单日≤−5%) +9.97%/胜67.7% ✅买 ｜ 缓跌 +7.31% ｜ SELL_OFF深跌 +5.93% ｜ 一路拉低(阴跌连跌) +3.50%/胜56% ❌拦。

**超跌深度（乘数）**：跌≥20% → +14.18%/胜71.9% > 跌15-20% +10.53% > 跌12-15% +7.40% > 跌8-12% +4.14%。
**市值**：中盘≈小盘≈大盘（+7.6/+7.1/+7.1%），非主要因子。

> 规律一句话：**「高β成长板块 × 急跌恐慌抛售 × 深跌(≥15%)」该买；「防守板块 × 阴跌连跌」该拦。**

## 复现命令

```bash
# ① 熊市超跌反弹成功率（全池扫描，秒~分钟级）
python smalltools/_bear_rebound_bt.py

# ② 正确率两套口径（吃已有 _phase_chain_bt_*.json，秒级，不重跑慢链）
python smalltools/_phase_winrate_bt.py --in data/_phase_chain_bt_mid_main_v12.json --k 1,3,5

# ③ 四相 vs 三态 完整回测（慢，~6 分钟/周期）
python smalltools/_phase_chain_bt.py --period mid --recent 24 --k 1,3,5 --fwd 5,10,20,60 \
  --out data/_phase_chain_bt_mid_main_v12.json

# ④ A/B 回退「熊市空仓」旧口径
PHASE_BEAR_REBOUND=0 PHASE_BEAR_BIAS=0 python smalltools/_phase_chain_bt.py --period mid --recent 24 ...
```

## 已落地代码改动（三处，env 可控，位置见注释 2026-11-03）

| 文件/函数 | 改动 | 开关 |
|---|---|---|
| `smalltools/_phase_core.py` `gate_of` | 熊市 →「超跌反弹」档（allow，capScale 0.30），不再空仓 | `PHASE_BEAR_REBOUND` |
| `smalltools/_phase_core.py` `phase_score` | 熊市深跌票保底分 35（豁免六项严选）+ 深跌 +16 / 高位上涨 −12 | `PHASE_BEAR_BIAS` |
| `usecase_pipeline.py` `_intraday_exempt` + `generate_orders` | 熊市 intradayGate 强制 on：**急跌(单日≤−5%)/SELL_OFF深跌 豁免 trend 拦截，阴跌连跌仍拦** | 复用 `PHASE_BEAR_REBOUND` |

## 注意点

- `_market_env.state3()` / `trend3()` 返回 **dict**（`{"label": "跌透"/"下", ...}`），比较要 `.get("label")`，别拿字符串直接 ==。
- 熊市判定两信号：`state3(sh000001)="跌透"` 或 `trend3(sh000688)="下"`，两处（gate 与 generate_orders）必须同条件。
- 回测 `fwd_ret` 是「死拿」口径，天然低估盈亏比；要测真实盈亏比需加 stop/take-profit 模拟（待做，见 md §5）。
- 文档：`docs/选股思路/02_量化模型与系统/四相链熊市超跌反弹与正确率口径.md`。

## 已落地结论（2026-11-03 更新）

- **长线重跑**（v2）：四相全面领先三态（fwd20 +8.53pp / fwd60 +15.88pp），三态长线 fwd20/60 负收益；v1「落后」是 changePct 假象。
- **短线 state3_n=0**：非断裂，是 `vetoTopDiv`（MACD 顶背离否决）在牛市末期全拒（高位动量票顶背离）。三态短线真实行为。
- **「弹了就跑」sellPlan**：`_dynamic_sell.build_plan(bear_rebound=True)` → 熊市超跌反弹票强制「峰值止盈 +0.5~1% + 紧止损 −3%」；`generate_orders` 在 `_bear_mode` 时传 True。
- **APK 已镜像三处**（compileDebugKotlin 通过）：gateOf / PhaseScoreNode bias / TrendClassGate.intradayExempt + GenerateOrdersNode bearMode。

## 待办

1. **APK 打分口径对齐（重要）**：APK `PhaseScoreNode` 仍是旧 5 因子基础分，**未接 `StockCheckPipeline.analyzeSnaps`（六项严选/passCount）**，PC 已是 analyze_snaps 口径 → 两端四相打分本就不同，需把 APK 基础分换成 analyze_snaps 才能「两端选股一致」。
2. 短线三态的 vetoTopDiv 是否需要在回测里对齐（关掉或对比），让「四相 vs 三态短线」有公平基准。
3. 「弹了就跑」纪律接入历史财务数据后补做「亏损股 vs 绩优股」反弹差异（当前用市值/换手代理）。
