# `smalltools/` 架构说明

> 面向「要改代码的人」：**分层、数据流、依赖方向、双端镜像、exe 界面 → 脚本映射、踩坑清单**。
> 目录用途速查见 [`README.md`](README.md)，单目录文件清单见各子目录 `README.md`。

---

## 1. 一句话架构

```
              ┌──────────────── 仓库根 data/（唯一事实源）────────────────┐
              │ kline_store.json · market_data.db · push_latest.json …   │
              └───────▲───────────────────────────────┬─────────────────┘
                      │ 读写                          │ 读
  ┌───────────────────┴──────────┐        ┌───────────▼───────────────┐
  │ ingest/  →  kline/           │        │ screen/ signals/ phase/   │
  │ 取数·装库·复权·全池宇宙        │───────▶│ term/ sector/ market/     │  ← 选股主干
  └───────────────────▲──────────┘        │ 「算分·过闸·出候选」        │
                      │                   └───────────┬───────────────┘
  外部行情（腾讯/东财/baostock/QMT）                    │ picks
                      │                   ┌───────────▼───────────────┐
                      └───────────────────│ pick/ → push/ → cloud/    │
                                          │ 台账·推送·COS·APK 上行      │
                                          └───────────┬───────────────┘
                                                      │
                          ┌───────────────────────────┴────────────┐
                          │ APK（Kotlin 同式镜像）· exe（PyQt5 UI）  │
                          └────────────────────────────────────────┘

  旁挂：bt/ backtest/ node/ dag/ stats/ report/（回测与结论，不参与每日出票）
        trade/ live/ qmt/ holding/（交易与持仓）· tools/ util/ workbench/（运维与界面）
```

**核心原则**：每日出票只走「取数 → 算分过闸 → 推送」这条主干；
其它目录要么给主干供数，要么只是离线结论工具，**不得反向被主干 import**。

---

## 2. 分层与依赖方向

| 层 | 目录 | 允许 import | 禁止 |
|---|---|---|---|
| L0 基础 | `util/` `securities/` `ingest/` `kline/` | 标准库、彼此 | 不得 import L2/L3 |
| L1 数据加工 | `market/` `sector/` `news/` `macro/` `flow/` | L0 | 不得 import L3 出票层 |
| L2 信号与策略 | `signals/` `screen/` `phase/` `term/` `resonance/` `wave/` `trend/` `t/` `dip/` `dividend/` `first_limit/` `dragon/` `leader/` `wbo/` `swing/` … | L0+L1 | 不得 import `push/` `cloud/` `workbench/` |
| L3 出票与分发 | `pick/` `push/` `cloud/` `publish_candidates.py` | 全部 | — |
| L4 执行 | `trade/` `live/` `qmt/` `holding/` | L0~L3 | — |
| L5 离线结论 | `bt/` `backtest/` `node/` `dag/` `stats/` `report/` `review/` `loss/` `trace/` `august/` | 全部 | **不得被 L1~L4 import** |
| L6 界面/运维 | `workbench/` `tools/` `daemon/` | 全部 | 不得被 L0~L5 import |

> 判据很简单：`grep -rn "from workbench" smalltools/screen` 应该**永远为空**。
> 界面只调用脚本，脚本不感知界面。

---

## 3. 每日数据流（盘段守护一轮）

```
09:00 起每 10 分钟：
  daemon/publish_candidates.py --daemon
    ├─ ingest/update_cache_inc.py        增量补 K 线（失败则本轮只跑旧数据）
    ├─ kline/kline_store.load_store()    读全历史（唯一取数入口）
    ├─ market/market_env.state3()        大盘三态/regime → 决定用哪条链、哪个臂
    ├─ phase/ 或 screen/                 跑 XML DAG（assets/usecases/*.xml）
    │    └─ 节点实现全部来自 signals/ screen/ phase/ sector/ news/ …
    ├─ 闸门串联：market_gate_prod → screen/quality_gate/trend_gate/regime_gate
    │            → first_limit 三闸 → resonance 共振闸 → t 位置拐点闸（report 模式）
    ├─ pick/pick_history.py              落台账（data/selection_records/）
    ├─ push/push_bundle.py               组装推送包 → push_latest.json
    └─ cloud/cloud_upload_*.py           COS 上传 + APK 下行
```

**空池/降级规则**：任一环节异常必须记日志并让本轮「空池通过」，**不允许**用异常数据硬出票。

---

## 4. 守护进程拓扑

```
daemon/daemon_ctl.py  （状态机：start/stop/restart/status/logs/send）
├── bridge      daemon/bridge_daemon.py         手机桥（含 data_api / relay 子进程）
├── scan        market/market_scan.py --daemon  盘中情报（1 小时一轮）
├── publish     publish_candidates.py --daemon  选股推送（10 分钟一轮，PUBLISH_INTERVAL 可改）
├── holdings    daemon/holdings_flow_daemon.py  持仓 + 板块资金流监控
└── responder   daemon/msg_responder.py         APK 消息秒级应答
```

- pid / log / state **统一落 `smalltools/` 根**（`daemon_ctl` 里 `HERE=_TOOLS`），不落 `daemon/`。
- 启动顺序有依赖：`bridge` 必须先起，`scan` 依赖它，`publish` 依赖 `scan` 产出的情报。
- 子进程 `exit=5` 且无输出 = 在 **IDE 沙箱**里拉起的守护派生不出子进程，改在系统终端执行。

---

## 5. 双端镜像（PC ↔ APK，改一端必须改另一端）

| PC（single source of truth） | APK（Kotlin 镜像） |
|---|---|
| `phase/phase_core.py` + `phase/phase_factors.py` | `strategy/topology/nodes/PhaseAlgo.kt`、`PhaseNodes.kt` |
| `first_limit/first_limit_gate.py` | `strategy/trade/FirstLimitGate.kt` |
| `t/t_position_gate.py` | `strategy/trade/PositionGate.kt` |
| `resonance/resonance_signals.py` / `resonance_gate.py` | `strategy/ResonanceAlgo.kt`、`strategy/trade/ui/ResonanceTradeAlgo.kt` |
| `dividend/dividend_watch.py` | `strategy/data/DividendScanner.kt`、`DividendWatchFragment.kt` |
| `dip/dip_scan.py` | `strategy/trade/QuantWorkbenchFragment.kt`、`DipPageFragment.kt` |
| `screen/ambush_rank.py` | `strategy/trade/AmbushRank.kt`、`AmbushFragment.kt` |
| `signals/divergence.py` | `strategy/DivergenceAlgo.kt` |
| `screen/bench_gate.py` / `screen/trend_gate.py` | `strategy/gate/BenchGate.kt`、`TrendGate.kt` |
| `kline/kline_store.py`（全历史） | Room `daily_snapshot`（本机日线） |

**口径一致性要求**：参数（阈值/权重/周期档位）与判据顺序必须一致；
改任一端都要在提交说明里写「已镜像」或「待镜像」。source 前缀分开记账：
`auto_pc_*` / `auto_auction_*` / `auto_local_*`。

---

## 6. exe 界面 → 脚本映射

入口：`AutoQuant/run_gui.py` → `autoquant.gui.app` → `AutoQuant/ui/gui/*_tab.py`
→ 每个 Tab 只做「参数收集 + `QProcess` 调 `smalltools/**.py`」，不实现算法。

| 一级导航 | 子页 | 后端脚本 |
|---|---|---|
| 对话 | AI 助手 | `ai/`（Agent 评分/复盘） |
| 远程 | 消息消费 / 守护总控 | `daemon/msg_responder.py`、`daemon/daemon_ctl.py` |
| 股票 | 精选股票 / 热门行情 / 热点新闻 | `pick/`、`sector/sector_quote.py`、`news/` |
| 量化选股 · 我的工作台 | 选股（四周期刷新 / 选股建仓） | `workbench/quad_refresh.py`、`publish_candidates.py` |
| | 持仓 | `holding/holdings_mgmt.py` |
| | 回溯（回测与拟合 / 工作台回测） | `bt/`、`t/t_trade_backtest.py` |
| | 统计（刷新 / 经验笔记 / 复盘） | `workbench/stats_workbench.py`、`report/`、`review/` |
| 量化选股 · 雷达 | 雷达TOP10 / 共振埋伏 / 共振交易 / 抄底 / ETF / 高息 / 强势 / 因子 | `screen/ambush_rank.py`、`resonance/`、`dip/dip_scan.py`、`fund_etf/`、`dividend/dividend_watch.py`、`wbo/wbo_short.py`、`ai/` |
| 量化选股 · 策略 | 策略列表（执行 XML 链） | `app/src/main/assets/usecases/*.xml` + `dag/` |
| 量化选股 · 技术扫描 | 扫描股票池 / 指标 | `stock/stock_diag.py`、`signals/technicals.py` |
| 自动交易 | 自动交易 / 实盘监控 / QMT 持仓委托成交 | `live/`、`qmt/qmt_sim_*` |
| 运维 | 运维命令（K线维护 / 云同步 / 事件与新闻） | `kline/`、`cloud/`、`news/`、`tools/` |
| 我的 | 设置 | `util/user_vault.py` 等 |

界面重排逻辑在 `AutoQuant/ui/gui/apk_layout.py` 的 `TREE`，与 APK 一一对应；找不到归属的页面进「我的 → 未归类」，不删除。

---

## 7. 数据落地位置（别放错）

| 内容 | 位置 | 说明 |
|---|---|---|
| 全历史 K 线 | `data/kline_store.json` | 唯一行情事实源，`kline/kline_store.py` 读写 |
| 行情 Room 库 | `data/market_data.db` | APK 端导入用 |
| 推送包 | `data/push_latest.json` | PC 主算 → APK 消费 |
| 选股台账 | `data/selection_records/` | `_pick_ledger.jsonl` 等 |
| 统计结论 | `data/stats/*.json` | 与 `docs/量化统计与算法手册.md` 一一对应 |
| 运行期记录 | `smalltools/_records/` | 推送/扫描中间产物，可清 |
| 守护运行态 | `smalltools/daemon/run/` | pid/meta/log/lock/deps/节奏，可清 |
| 临时脚本 / 测试输出 | 仓库根 `tmp/`、`output/` | 不允许再落 smalltools 下 |
| 快照缓存 | `data/`（仓库根） | `_etf_cache.json` 等中间缓存，与业务数据同目录，统一由 `ingest/data_root.py` 解析 |
| 图表产物 | `output/diagrams/`（仓库根） | `generate_diagrams.py` 输出 |

---

## 8. 加脚本 / 改脚本 checklist

1. **落位**：按 `README.md` §三 的表格选目录；临时试验一律 `tmp/`。
2. **引导块**：文件头写 `TOOLS / ROOT / HERE`，路径只用这两个常量。
3. **导入**：同组用包限定名（`from screen import quality_gate`），跨组同样包限定。
4. **命令**：需要外部运行的必须有 `if __name__ == "__main__":` + `argparse --help`。
5. **验证**：
   ```bash
   python -m compileall -q smalltools
   python -m pyflakes smalltools | grep "undefined name"     # 不应有新增
   python smalltools/<组>/<脚本>.py --help
   ```
6. **打包**：新模块要出现在 `AutoQuant/AutoQuant-GUI.spec` 和 `build.py`（FULL 参数）
   的 `hiddenimports` 里，且写**包限定名**；改过 XML 后还要同步
   `AutoQuant/dist/AutoQuant-GUI/_internal/app/src/main/assets/usecases/`。
7. **双端**：涉及算法/阈值 → 同步 APK Kotlin（见 §5），并在提交里注明。

---

## 9. 已知坑（都在本仓踩过，别重犯）

| 现象 | 根因 | 处理 |
|---|---|---|
| `NameError: name 'os' is not defined` | 头部只 `import os as _os` 却直接写 `os.path` | 统一写成 `import os, sys` + 引导块 |
| `SyntaxError: from __future__ imports must occur at the beginning` | 引导块插到了 `from __future__` 之前 | 引导块放 docstring / future / os,sys 之后 |
| `_records/` 或 `data/` 指到子目录里 | 用了 `os.path.dirname(__file__)`（下沉一层） | 改用 `TOOLS` / `ROOT` |
| `'select' is not a package` | 目录名撞标准库 `select` | 组名避开标准库（已改 `screen/`） |
| exe 报 `ModuleNotFoundError` | hiddenimports 还是裸名 | 改成 `kline.kline_store` 这种包限定名 |
| 守护日志「t_trade modules register skipped」 | import 顺序成环 | 先 import `usecase_pipeline`，或按注释把仓库根加入 `sys.path` |
| 守护子进程秒退 `exit=5` | 在 IDE 沙箱里拉起 | 系统终端执行 `daemon_ctl.py restart all` |
| Gradle `AAPT2 Daemon startup failed` | 同上，Gradle 守护被沙箱污染 | `.\gradlew.bat --stop` 后重建，必要时 `--no-daemon` |
| 整文件 diff 变红 | PowerShell/`io.open` 把 CRLF 转 LF | 读写用 `newline=''` |
