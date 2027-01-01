# smalltools 脚本全量分类索引

> ⚠️ **本文件是 2026-12 目录重构前的扁平索引，路径已失效**。
> 现在按功能分层：`smalltools/<功能>/`，权威索引见 [`README.md`](README.md) 与各子目录的 `README.md`；
> 本文件仅保留历史分类说明，新脚本请勿在此登记。
>

> 本文件为 `smalltools/` 下所有 Python 脚本的分类索引。脚本大体分为
> **回测/拟合**、**数据抓取/网络诊断**、**当日分析**、**调试工具**、**可视化** 五类。
>
> 所有回测脚本的选股口径与 `Kotlin StockCheckPipeline.analyzeSnaps` 完全一致，
> 参数（超短/短/中/长）与 Kotlin companion 对齐，K线来自腾讯/东财真实数据。

---

## 1. 核心库（被其他脚本 import，不直接运行）

| 文件 | 说明 |
|------|------|
| `backtest_guangmo.py` | **唯一核心库**。复刻 `analyze_snaps` 均线粘合选股逻辑、四周期 `PARAMS`、指数方向 `get_index_dir`/`triple_vote`、K线抓取 `fetch_tencent`/`fetch_east`/`fetch_kline`。其他回测脚本均以 `from backtest_guangmo import ...` 引入。 |
| `market_db.py` | **市场库（`data/market_data.db`）读写核心库**：K线/参数/新闻/公告/大盘状态 + 每日节奏留痕 `intel_report`（08:00/09:00/复盘情报）与 `push_record`（推送账本）。被守护、选股、复盘链路 import，不直接运行。新增 API：`save_intel_report`/`query_intel_report`/`latest_intel`、`save_push_record`/`query_push_records`。 | 不直接运行 |
| `table_csv.py` | **分段表格 → 单文件 CSV → 统一长截图（2026-09-12 新增核心库，被 `_publish_candidates` / `_daily_intel` import）**：把推送/复盘的各段表（`{"title","rows"}` 或 `{"title","header","body"}`，可混用）先「填充到一份 CSV」（首列『分段』标段、各段保留自己的表头 → Excel 直接按分段筛选），再由这份 CSV 统一渲染成一张长图 —— **图与 CSV 内容严格一致**，原始 CSV 可直接经 `push_channel.send_file` 推送（企微 file 消息）。`export()` 一步出 CSV+PNG；PNG 超 2MB 自动逐档降 dpi（配套 `_table_img.render_multi_table(dpi=)`）。CSV 写盘前统一过 `_table_img._clean`（emoji → 「新·/封板·/流出·」等效文字），保证 CSV 与长图逐格严格一致。 | `python table_csv.py`（自检样例） |
| `table_xlsx.py` | **同口径 XLSX 导出（2026-09-12 新增，配套 CSV）**：把推送/复盘的各段表用 `openpyxl` 写出 Excel 工作簿，**所有单元格统一左对齐 + 全部按文本写入**（股票代码 `000960` 前导 0 不会被 Excel 吃掉）；与 `_table_csv.normalize` 同一入参 → 三份产物（PNG 长图 / XLSX 对齐 / CSV 原始）内容严格一致。被 `_publish_candidates.send_wechat_round` 与 `_daily_intel.push_review` 在生成 CSV/PNG 时同步调用。 | `python table_xlsx.py`（自检样例） |
| `trade_calendar.py` | **A 股交易日历核心库（2026-09-15 新增）**：`is_trading_day` / `next_trading_day` / `next_trading_at`，数据源 akshare `tool_trade_date_hist_sina`（新浪，覆盖至当年 12-31），本地缓存 `records/trade_calendar.json`（跨年时每天最多自动刷新一次）。守护据此实现「非交易日（周末+节假日）全天睡眠」——`_publish_candidates.daemon_serve` 与 `_market_scan` 已接入。判定原则：拿不到日历时宁可当交易日（空转无害、漏选有害）。 | `python trade_calendar.py [YYYY-MM-DD ...]`（自检） |
| `sources.py` | **统一数据源配置中心（2026-09-19 新增核心库）**：全项目 HTTP 数据源（东财/腾讯/新浪/基金/上交所/FRED/推送/COS/AI 端点等 47 个）集中登记于 `data/datasources.json`（`url`/`alt_hosts`/`headers`/`encoding`/`desc`/`limits`），提供 `url(name, **fmt)` / `host(name)` / `headers(name)` / `alt_hosts(name)` / `norm(url)`；已接入 17 个模块（行情抓取/推送/情报/宏观/ETF/公告/审计/AI），**配置缺失自动回退各文件原硬编码** → 换源/换主机只改一处 JSON、不必动代码。`--sync-apk` 除同步 assets 副本外，还会**生成 Kotlin 常量表** `app/src/main/java/com/chin/stockanalysis/strategy/data/DataSourceConfig.kt`（编译期固化、零运行时依赖；APK 可用 `app_config.json` 的 `ds.<name>` 运行时覆盖）。 | `python sources.py --check`（连通性自检）/ `--sync-apk`（同步 assets + 生成 Kotlin 表） |
| `inbox_analyze.py` | **CS ↔ PC 后台进程互通：Inbox 自动分析（2026-09-15 新增）**：用户上传素材到 `data/inbox/`（CS 网页与 PC 本地共享同一仓库根），PC 后台 daemon 每 60 秒扫描一次 → 按扩展名分类（文本/日志/CSV）→ 启发式提取关键指标（行数/数字/关键词/堆栈/列统计）→ 写 `data/outbox/<原名>.{json,md}` → 原文件归档 `data/_processed/YYYY-MM-DD/` → 推送微信群概要（推送失败走 `_push_queue` 自动重发兜底）。codebuddy agent 通过 `data/INBOX.md` 与持久 memory 知晓工作流，在 CS chat 里可直接读 outbox 做深度解读。 | `python inbox_analyze.py [filename ...]`（手动触发 / 自检） |

---

## 2. 回测 / 拟合（策略验证）

| 文件 | 说明 | 典型用法 |
|------|------|---------|
| `bt/pattern/strong_pattern.py` | **强势票启动扫描（2026-12-02 新增，exe 雷达→强势 / APK 埋伏「强势」列同一算法）**：不是筛「已 10 日≥5 板」，而是找**启动前形态相似**的票——首板（今日首板，8 特征朴素贝叶斯强分≥40）、断板回踩（1~3 日未板、守 MA5、回撤≥-15%，强分+35≥55）、2~4 连板；输出强分/板数/回撤/信号价/D+1~D+5。权重来自 18804 个首板/403 个强票（2008-2026），2020-2026 校验：强分≥40 → 强票率 4.6%（基率 2.1%）、20 日 +6.5%；≥55 → 7.7%/+9.7%。★ 双端：改权重必须同步 `LimitLeaderRank.kt`。 | `python bt/pattern/strong_pattern.py --top 60` / `--main --json` → `data/_strong_pattern.json` |
| `usecase_bt_accuracy.py` | **最新 usecase 回测（三周期 + 基金）→ 正确率归档 + 与历史对比（2026-10-25 新增）**：直接用生产同一份 `assets/usecases/*.xml`（`UseCaseRunner`）跑月度锚点历史回测（次日开盘买入、`sell_rule_for` 生产 9 格卖出），产出各周期/基金 `n / 正确率 / 均收益 / 盈亏比 / 累计 / 回撤`，并**归档到 `data/backtest_accuracy/`（`history.jsonl` 为对比主基线）**。默认不跑 common（其 fund_flow 走网络且是当日数据=未来泄漏）、关 Agent 打分层（LLM 重试会把单锚点拖到 10+ 分钟）；`--with-common` 可完全复刻生产。**2026-11-29 数据卫生**：取数改走 `load_store_sanitized()`（单日 >21% 压回前收），并用新增 `dirty_dates()` 标记脏 K 线（close≤0 / OHLC 非正 / \|日涨跌\|>21%），**持仓窗口内含脏点的交易整笔剔除**——`entry<1` 之类的成交价过滤抓不到「坏点在持仓期中间」（招行 2015-03-18~20 曾做出 +107% 假收益）。 | `python usecase_bt_accuracy.py --start 2020-01-01 --step 2` / `--compare` / `--reuse-partial`（只重聚合，秒级） |
| `mid_six_screen_bt.py` | **中线「六项严选」参数集 A/B（2026-11-30 新增）**：同一份生产中线链 `mid_term_period` 的 `n_merge` 池，三组对照——A 原始排序前 k / B `analyze_snaps(PARAMS['中线'])` 过滤后前 k / C `analyze_snaps(PARAMS['长线'])` 过滤后前 k，输出 f5/f20/f60 的 n/胜率/均值/盈亏比 + 逐票四象限（中线过×长线过）。★ 结论：**长线参数套到中线更差**（f20 +3.93%/51.8% → −1.28%/40.6%；覆盖从 126/174 掉到 53/174），通过长线条件的票 f20 仅 +0.68%，被它挡掉但中线过的 74 只 +5.33%/PF4.79 → 长线条件是中线池的反向指标。见手册 §140.10。 | `python mid_six_screen_bt.py --run --report --start 2008-01-01 --end 2026-11-27 --step 4` → `data/stats/mid_six_screen_paramset.json` |
| `stock_brief.py` | **批量个股快照表（2026-10-26 转正）**：一次输出 现价/日涨/5·20·60 日涨幅/距60高(pos60)/距250高(dd250)/MA20·MA60 上下/量比/换手/PE_TTM/PB/市值/净利增速/ROE/主力阶段(mf.stage) + 筹码均成本与获利盘，落 `data/stock_brief.json`。分析个股组合时先跑这个再谈结论。 | `python stock_brief.py sz002050 sh603893 ...` |
| `big_yang_low_pos.py` | **低位埋伏识别：低位大阳线的后续上涨概率（2026-10-25 新增）**：2015 起 714 只 47144 个「涨≥7% 阳线」事件，按 位置(pos60) × 量比 × 涨停/首板/连板 × 深跌档 × 板块共振(行业映射) × 大盘三态 分桶，输出 f1/f3/f5/f10/f20 涨率、均值、10日内≥5% 概率、盈亏比；可选 `--etf` 加 ETF(板块代理)层。★ 结论：低位大阳线**缩量**才强（量比<1.0 → f5 60.0%/+5.54%），放量>3 掉到 46%；板块共振无增益；深跌+缩量+非涨停最稳（60.6%/盈亏比1.79），深跌+涨停高赔率低胜率（50.9%/+8.44%）。业绩/题材维度无历史序列不可回溯。 | `python big_yang_low_pos.py --etf` → `data/big_yang_low_pos.json` |
| `left_low_bt.py` | **左侧抄底：买在当日最低价的利差/胜率统计（2026-10-29 新增）**：全池 708 只 / 164.7 万股票-日（2015 起），口径「买入价=t 日 low」分三套：A 日内利差（到 t+1..N 最高价）、B 可执行（持到 t+N 收盘）、MAE（未来 N 日最大浮亏）；按 冰点(指数当日≤-1.5%) / 双杀 / 个股≤-5% / 低位pos60≤0.2 / 连跌≥3 / 弱势期(指数5日≤-4%) / 本月 分桶。★ 结论：A 口径「5 日内有 +0.5% 高点」97.8% 无区分度；B 口径 1日 68.2%→5日 59.2%（天数越长越差）；冰点当天抢只有 57.2%、破低 81.7%、MAE -3.2%；**弱势期(跌透) 5日 65.4%/中位+4.9% 才是最优**；2026-10 月 5 日仅 36.2% → 本月只能做当日/隔日 T。落 `data/stats/left_low_bt.json`，结论见 `docs/量化统计与算法手册.md` §16。 | `python left_low_bt.py --start 2015-01-01` / `--json` |
| `dip_rebound_pick.py` | **跌透反弹候选（1~3 日超短，2026-10-29 新增）**：先判大盘是否「跌透」（四大指数近 5 日 ≤-4%，含今日实时），再从全池筛个股跌透（5日跌幅≤-8%、pos60≤0.30、连跌、20日均量≥5万手、今日仍在跌），实时价补今日涨跌并给 低吸价(-1.5%) / +1% / +2% 目标。依据 §16 实测：弱势期 5 日胜率 65.4%，本月只能 T+1~T+3。落 `data/dip_rebound_pick.json`。 | `python dip_rebound_pick.py --top 15` / `--drop5 -10 --pos 0.25` |
| `left_low_bt.py` | **左侧低点买入概率统计**：超短/短/中/长线各自独立回测，无未来函数（t 选股 → t+1 开盘买入），含止盈/止损/到期三种退出。 | `python profit_backtest.py > out_profit.txt` |
| `year_backtest.py` | **一年回溯 + 参数拟合**：中线（选股日 2025-08-15~2026-05-15）与长线（2025-08-15~2026-02-15）窗口回溯营收率，并对持有天数×止盈×止损做网格拟合。 | `python year_backtest.py > out_year.txt` |
| `multiday_backtest.py` | **多日逐日扫描回测**：对核心股票池在最近几个交易日逐日扫描，输出每天每个周期应选到的股票（含大盘方向判断）。 | `python multiday_backtest.py > out_multiday.txt 2> err_multiday.txt` |
| `optimize_short.py` | **短线参数拟合**：对短线的持有天数/止盈/止损做网格搜索，找最优参数组合。 | `python optimize_short.py > out_short.txt` |
| `portfolio_sim.py` | **组合模拟**：AutoTradePortfolioEngine 原型验证，100 万资金模拟选股→建仓→做T→止盈止损→腾笼换鸟全流程。 | `python portfolio_sim.py > out_portfolio.txt` |
| `bt/t_exit_portfolio_bt.py` | **短T出场「四层递进」第2/3层（2026-12-16 新增，手册 §193）**：组合级 A/B（真实资金 100 万 / 最多 5 只 / 单只 30% / 逐日盯市净值曲线 + 一字板卖不掉 + 成交额×5% 卖出上限）+ 分层选参（大盘三态×β档×龙头强趋势，样本内选参→样本外检验）+ 持仓巡诊（卖太早/拿太久）。双口径输出：受约束（真实组合，会挤掉信号）/ 无约束（所有信号都成交，臂之间可比）。★ 结论：组合约束降回撤（样本外 25.45%→11.95%）但带来信号挤出效应；**分层选参=过拟合不可用**；P5_hold_guard15（强趋势票→止损放宽−9%+持有15日）受约束样本外组合收益最高(+43.70%)。⚠ 入场口径 2026-12-13 由 chan3 改 fractal5，§156 旧结论已作废（详见手册 §193.0）。 | `python bt/t_exit_portfolio_bt.py --days 500 --offset 0` → `data/stats/t_exit_portfolio_bt.json` |
| `trend_proto.py` | **趋势跟随原型**：复刻 `trend_follow_scan`（超短/短线在牛市大盘下的趋势跟随选股）。 | `python trend_proto.py` |
| `profit_analyze.py` | **回测补充诊断**：信号时间分布、基准对比（超额 alpha）、周期交叉验证。 | `python profit_analyze.py` |
| `extend_cache.py` | **缓存扩展**：把 `data/kline_store.json` 的历史K线扩展到 2022-08-01 起（三年 walk-forward 需要 MA250）。腾讯单次 640 根上限，按 2022-08~2024-06 / 2024-06~2026-08 两段拉取拼接；东财接口可用时优先。 | `python extend_cache.py` |
| `update_cache_inc.py` | **日线缓存增量更新（守护盘段首刷 / 收盘后补当日根，核心数据链路）**：v3 起收盘后日常补「当日根」走**批量实时快路径**（腾讯 qt.gtimg.cn 30只/请求，224只全池 8 请求 ≈20s；对比逐只日K `--force` 1058s）；缺口>1日 / 历史回填 / `--force` 走并发日K（workers=30，多源分组 `_multi_source` 轮换，单源熔断迁移）。同步写 `market_data.db` 保持 exe/smalltools 单源。**v5（2026-09-10）决策：废弃「ETA>5min → T-1 预筛只拉幸存池」降级** —— 全史回放 4514 交易日实测漏杀 41.3%（详见 `history_dag_run.py`），预筛判死与「低位埋伏/深跌」买点天然冲突；盘段任何时候都拉全池，宁可本轮晚、不可丢票，`_maybe_restrict_codes` 现仅做 ETA 观测告警。**v6（2026-09-12）逐只缺口自愈（危险信号修复）**：旧逻辑只看「全池最大日期」——整体已是最新就直接 `return 无需更新`，个股缺口永远不会自愈。实测 2026-09-12 全池 243 只里 sh600011 停在 9/8、sh600105/sh600111 停在 9/10，每天跑增量都报「已是最新」被静默吞掉。现改为 `_stale_codes()` 逐只比对目标交易日，落后即 `_backfill_stale()` 并发补拉（批量快路径后也追加一次补漏），并打印「仍落后」清单待人工确认。配套修 `_multi_source.fetch_one_qfq` 默认 `max_attempts=None`（遍历全部健康源）——旧默认 4 < 源总数 5，东财全挂时静态分组排末位的腾讯源永远轮不到。 | `python update_cache_inc.py` / `--force`(修正盘中污染当日K) / `--no-batch` / `--workers N` |
| `walk_forward.py` | **三年期 walk-forward 月度滚动回溯+拟合（2023-08-15~2026-08-15，核心架构）**：36 个月度窗口逐月推进，每月「用上月拟合参数回溯本月（样本外）+ 用本月信号拟合下月（样本内）」，无未来函数；四周期均用**全部至今信号**拟合（由 `refit_experiment.py` 对比实验确定全量最优）；增量续跑（`records/selected_YYYY-MM.json` 持久化，已跑窗口自动跳过）；`--fit-lookback` 可覆盖拟合窗口。 | `python walk_forward.py` / `python walk_forward.py --months 3` |
| `refit_experiment.py` | **拟合窗口对比实验**：复用 `records` 已持久化信号，不重跑回溯扫描，对比「当前1/3月 vs 扩展3/6月 vs 全量三年」三种拟合窗口的样本外收益与参数抖动率（结果落盘 `records/refit_fitted_cache.json`，中断可续跑）。结论：**全量三年拟合最优**（短线 +295% vs +254%、胜率 42.9% vs 39.9%、抖动 36.6% vs 38.4%）。 | `python refit_experiment.py` / `--months 12` |
| `factor_ic.py` | **选中信号因子 IC/ICIR 检验（Spearman）**：对四周期已选中信号提取粘合度/量比/跌幅/换手/近5日动量/MA乖离等因子，按月滚动算与未来收益的秩相关 IC → ICIR/IC>0占比，找最优排序因子（输出 `records/factor_ic.json`）。结论：中线/长线反转效应（动量负 IC、跌幅正 IC），超短追涨（当日涨幅正 IC）。 | `python factor_ic.py` / `--periods 中线,长线` |
| `hindsight_report.py` | **事后诸葛亮分析**：每季度对中/长线输出「实际(walk-forward) vs 事后最优」收益差距，并对季度末交易日做全池漏选归因（事后牛股被哪些检查项挡掉），输出 `records/hindsight_Q*.json`。 | `python hindsight_report.py` |
| `export_params.py` | **固化参数导出**：从 36 个月拟合历史提取各周期×各状态规则的**众数**（稳健优先），连同选股参数导出为 `app/src/main/assets/backtest_params.json`，APK 启动即代入，新用户无需导入多年K线；`--fit-cache` 从 `refit_experiment.py` 全量拟合缓存导出（推荐，免重跑）。 | `python export_params.py --fit-cache` |
| `gap_t_study.py` | **开盘缺口 × 做T方向 实证（2026-09-25 新增，正式工具；回答「低开先买还是观察 / 高开先卖对不对」）**：对全池逐日算 缺口 `open/前收-1`、正T上限 `(high-open)/open`、反T上限 `(open-low)/open`、日内方向 `(close-open)/open`、**上影/下影**（刻画日内路径：上影>下影=冲高回落→反T友好，下影>上影=探底回升→正T友好），按 11 档缺口 × 四大盘状态统计收阳率/可执行率/平均空间。★ 核心结论：①低开 -1~-5% 收阳率 53.5~54.3% **方向对**，但下影 1.08~1.58% 说明开盘后还会再探约 1% → **等回踩企稳再买，不是开盘无脑接**；②+0.5~3% 高开 open→close **仍为正**（+0.06~0.16%），开盘直接卖会卖飞，应等早盘冲高（上影 1.1~1.7%）卖；③**≥+5% 大幅高开才该开盘就卖**（收阳率仅 35.9%、下影 2.42 > 上影 2.04 = 高开即最高）；④**大盘 CRASH 推翻一切低开逻辑**（收阳率掉到 30.5~41.7%、open→close 全负 -0.68~-1.53%）→ 暴跌日一律只做反T。产物 `data/_gap_t_study.json`。 | `python gap_t_study.py` / `--start 2015-01-01` / `--cost 0.5` / `--markdown` |
| `t_decision.py` | **做T开盘决策引擎（2026-09-25 新增，实证驱动，非口诀）**：把 `_gap_t_study` 的结论固化成可查表/可回测/可推送的规则表（缺口档 × 大盘状态 × 时段），输入 (昨收, 今开, 大盘状态, 时段, 振幅是否够) → 输出 `T_BUY(正T)/RT_SELL(反T)/HOLD(观察)` + 建议买卖价（买点=开盘再回踩下影×0.5、卖点=开盘再冲高上影×0.5）+ 置信度 + 依据。时段修正沿用 APK `TTimeSlotStrategy` 七段口訣（早盘冲高→反T +20/正T -25；垃圾时间→置信度 ×0.6）。`--validate` 按**限价单口径**回放 2020 起全池：挂单未触发即不成交（不送收益），实测 正T 单笔 +0.270%（成交率 77%）、反T +0.149%（75.7%），对照组「无脑天天做」分别为 -0.136% / -0.464%。 | `python t_decision.py --selftest` / `python t_decision.py --validate` |
| `tasks/wf_2020_fit.bat` | **2020 起点全量 walk-forward 回溯拟合（2026-09-25 新增后台任务）**：`WF_START=2020-01-15 WF_END=2026-09-15 python -u walk_forward.py`，81 个月度窗口增量跑（已跑窗口自动跳过），日志 `smalltools/_wf_2020.log`。比 2008 起点（216 窗口）少 135 个窗口、且 2008-08~2019-06 那 131 个窗口的成果已落 `records/` 会被拟合直接复用。配套提速：`_full_cycle_backtest.get_day` 由 O(n) 线性扫描改为**日期二分索引**（`_snap_dates`/`_days_before`，非升序自动回退线性）——单窗口拟合 2500s → 62s，整体 66h → 约 5h；一致性已校验（get_day 3000 例、_days_before 2000 例、simulate_trade 240 例全等）。 | `tasks\wf_2020_fit.bat`（后台） | 
| `cos_utils.py` | **COS 签名库（纯标准库）**：HMAC-SHA1 V5 签名 + 签名 GET/PUT 请求（禁用系统代理直连），与 App 端 `CosSigner.kt` 算法一致；配置加载顺序：AutoQuant `cloud_config.json`（支持 `secret_enc` 解密，主密钥来自 `ai_keys.properties`）→ 环境变量 `COS_*` → `app_config.json` 的 `cloud_sync`。被 cloud_download / cloud_upload_params / cloud_upload_market_db 复用。 | 不直接运行 |
| `cloud_download.py` | **COS 数据下载**：列出手机会话上传的 `phone_*.zip`，下载最近 N 个（`--all` 全下），解压 `data.json` 到 `records/cloud/`，打印各表行数摘要；`--merge` 汇总为 `cloud_export.json`；`--params` 顺带把 COS 上的 `backtest_params.json` 拉回 assets；`--list-all` 列出桶上全部对象并核对参数/市场库是否已上传；`--focus` 下载用户关注板块。**`sync_holdings_if_changed()`（2026-09-18）**：轻量探测 COS 最新 phone 包 vs 本地镜像，有新包（手机端改仓后「云同步→立即上传」force 产生）即下载落镜像并对比 real_positions 增/删/改，返回 (synced/same/skip/fail, 摘要)，绝不抛异常——被 `_publish_candidates._do_round` 每轮盘中推送前调用（先同步再分析）。 | `python cloud_download.py --max 7` / `python cloud_download.py --list-all` |
| `cloud_upload_params.py` | **参数回流上传**：把 PC 拟合好的 `backtest_params.json` 签名 PUT 到 COS `params_key`，手机端「设置→云端数据同步→下载最新拟合参数」导入立即生效；`--public-read` 可选设公有读。 | `python cloud_upload_params.py --file xxx.json` |
| `cloud_upload_market_db.py` | **市场库上传**：把 PC 端公共市场库 `data/market_data.db`（K线+公告）签名 PUT 到 COS `stockanalysis/db/market_data.db`，供 APK「设置→下载云端行情库」导入 Room（免逐日联网拉取）；默认保留时间戳副本，`--no-timestamp` 关闭。 | `python cloud_upload_market_db.py` |
| `push_bigfile.py` | **命名 push（2026-11-15，>1MB 大文件走 USB 直连、免 COS 流量）**：`python push_bigfile.py db` 把 `data/market_data.db`（170MB 行情库）经 adb push 到手机固定目录 `/sdcard/Android/data/com.chin.stockanalysis/files/push/market_data.db`；APK「远程→下载→行情库」点击时优先读此文件导入 Room，无文件才回落 COS。`list` 列可 push 项/设备/已 push 文件，`clear` 清手机 .db 使其回落 COS。Source 可覆盖：`push_bigfile.py db <path>`。 | `python push_bigfile.py db` / `list` / `clear` |
| `verify_cos_sign.py` | **COS 签名回归校验**：用腾讯云官方文档完整示例值离线校准 HMAC-SHA1 V5 签名，并自检配置读取 / ZIP 解包 / ListObjectsV2 XML 解析。改动签名相关代码后建议重跑。 | `python verify_cos_sign.py` |
| `dip_rebound_stat.py` | **大盘抄底信号统计**：连跌 D 天后反弹概率、下跌中十字星(分歧)→大阴线(恐慌)信号后指数反弹、恐慌日个股回弹（热门前30% vs 冷门 vs 自身连跌），输出 `AutoQuant/backtest_logs/_dip_rebound_report.md`。 | `python dip_rebound_stat.py` |
| `dip_crossstar_stat.py` | **十字星分歧四形态短线统计（2008-01 起）**：把 18 年来每次「星→大阴/小阴/大阳/小阳」（星后 1..7 日最先形态）固化到 market_data.db `star_form_events` 表（每次运行按指数幂等重建），再做选股层统计：收盘持有(对照) + 盘中逃顶速查(核心口径) + 止盈纪律模拟(冲高≥+2%即卖否则第H日收盘)。输出 `AutoQuant/backtest_logs/_dip_crossstar_report.md`。 | `python dip_crossstar_stat.py` |
| `history_dag_run.py` | **全史逐日真实 XML DAG 跑单 + T-1 单调判死预筛覆盖验证（2026-09-10, 主线口径）**：market_data.db 2008-01-02 起 4543 交易日逐日真实跑 XML DAG 主线(四周期) 出历史每日订单；同日用 T-1 数据跑预筛，全史验证「下载 >5min 降级只拉幸存池」不漏杀（漏杀=0 是硬指标）并统计每日幸存/压缩率。正确性：实测引擎部分节点不按 asof 过滤(喂全史缓存会泄漏未来) → 采用逐日增量生长截断缓存(每票指针推进 append, 内容恒=截至该日真值)，`--verify` 抽样日 vs 独立重建全等 PASS。断点续跑 `AutoQuant/data/history_dag_run.jsonl`+.meta。**❌ 结论（2026-09-10 全史 4514 日跑完实测）**：漏杀票 **20689 / 50126 单 = 41.3%**，漏杀日 2560/4514(57%)，平均压缩仅 59.9% → **「下载>5min 降级只拉幸存池」方案不成立**。TOP 原因全为深跌型（`MA20<MA250*0.95 且收于年线下`×1615、`均线深度空头 ma5<ma20*0.95` 系等），即 T-1 单调判死会杀掉「低位埋伏/深跌」通道本来要买的票；四周期均匀中招（超短3690/短线5692/中线5665/长线5642）。**决策（2026-09-10 用户拍板）：彻底放弃该降级方案** —— `update_cache_inc.py` 的预筛缩池逻辑已移除，改走「当日根批量快路径全池(≈20s) + 历史缺口留到非盘段」。 | `python history_dag_run.py --verify` / 挂机直跑 / `--limit 20` / `--summarize` |
| `stabilize_dip_stat.py` | **连跌后企稳低吸统计（2026-09-08 新增, 正式工具）**：晋控能源型「连跌多天后 3 日不新低+低点连续上浮 但不满均线粘合」候选 → 信号日收盘买入 H=1/2/3/5/10 日胜率/均值；企稳判定 = `usecase_pipeline._is_stabilize` 同口径；粘合 = analyze_snaps ①（短/超短 MA5/10/20≤3% 牛×1.5 熊×0.8 下限1.0，另含 MA60 中长参考口径）；大盘牛/震荡/熊三分、分年度、含数据守卫(剔除>25%跳变/长停牌)。结论: 企稳非粘合相对任意日基准无显著胜率优势(H1 48% vs 48%, H3 49% vs 49%)，不建议放宽粘合硬门槛，低吸应走有资金/板块共振的专用通道。输出 `AutoQuant/backtest_logs/_stabilize_dip_report.md`。 | `python stabilize_dip_stat.py` |

---

## 3. 数据抓取 / 网络诊断

| 文件 | 说明 |
|------|------|
| `chip_dist.py` | **移动筹码分布（2026-09-16 用户需求）**。`summary(secid)` / `fmt_chip(s)` 单只分析；`--all` 批量落 `data/chip_dist/<secid>.json`。算法：按日换手率衰减权重（half_life=60）的加权平均成本 + 90% 集中区间（5/25/50/75/95 分位）+ 主力成本估算（取前 30% 大成交日按金额加权）+ 套牢/获利比例 + 套牢深度。日线无法精确反映大单，给出**近似估算**。同花顺"筹码分布"思想。 | `python chip_dist.py --code sz002281` / `--all` |
| `review_tools.py` | **复盘工具台 CLI（2026-09-18 新增+收盘复盘升级；AutoQuant GUI「📝 复盘」页与命令行同一入口）**。五个子命令一键出表格+PNG（`data/review_tables/`，涨红#C62828/跌绿#1B7A3D）：`pick` 近N日选股复盘（台账 → T+1/T+3 胜率/超额 vs 上证 + 高PE占比 A2 口径）；`signal` **信号票巡诊**（近N日逐票：主力成本/PE静/PB/营收%/净利%/ROE%/PEG/距60高/周期/入选日/入选价/1~5日/至今/来源，同票取最早入选日，20列涨红跌绿）；`holdings` 实仓扫描（同基本面8列+主力成本+浮盈+风险级）；`fedhike` 美联储加息影响表（结论+时间轴矩阵+实仓动态）；`ambush` 埋伏扫描（XML DAG `etf_dip` 的 `n_sector_ambush`/`n_etf_ambush`/`n_cyclical_ambush` 三节点 + KDJ/BOLL/均线粘合/换手/量比/VOL/PE静/PB 展示列）。行情 = kline_store + 新浪日K兜底**新鲜度合并**（volume 股→手 /100 统一量纲）；基本面 = `_sector_quote.quotes`（PE静/PB/换手/量比一批拉齐）+ `_board_peg_report.em_perf_map`（营收/净利/ROE 当日缓存）；主力成本 = `_chip_dist.compute(snaps[-120:])` 直接吃合并后 snaps。`--json` 输出 `__JSON__`+color_cols 元数据（GUI 涨红跌绿）、`--push` 同步企微。 | `python review_tools.py signal --days 5` / `pick` / `holdings` / `fedhike` / `ambush --universe etf`，均可加 `--push` |
| `oversold_alert.py` | **超跌预警池（2026-09-16 漏选补救）**。扫全池找"60 日回撤≥25% + 现价≤MA60×1.05 + 振幅收敛 + RSI14≤35 + 量比≤0.9 + 当日仍阴跌"的票——传统企稳低吸通道对"连跌后还在新低"抓不到，本工具补这一层"反共识接飞刀"参考。 | `python oversold_alert.py --top 20` |
| `build_board_index.py` | **板块/概念索引生成（2026-09-16）**。`data/board_index.json`：industry（申万行业 102 类）+ concept（18 概念板块）+ subindustry（20 子板块）。**不拆存储**（data/kline_store.json 单一存储 208MB 写锁/同步最简），仅建轻量索引方便按板块快速过滤。光迅属"通信-光模块"/"CPO光模块"/"光通信"三个索引。 | `python build_board_index.py` |
| `board_peg_report.py` | **板块 PEG/营收增速 早报（2026-09-16 用户需求，参考 选股思路/PEG_营收增速_超跌反转.txt）**。board_index 每板块前10大市值 → 腾讯行情（现价/市值/PE静/PB）+ 东财 RPT_LICO_FN_CPD 业绩（营收/净利同比/加权ROE，全市场 11k+ 只当日缓存 `data/_em_perf_YYYYMMDD.json`，缺票自动回落上一报告期）+ kline_store 距60日高 → PEG=静态PE/营收增速%（>50 视为微利无效）。产出：`data/board_peg/板块PEG早报_YYYYMMDD.xlsx`（一张表 140 板块 × 前10，板块名在首列可筛选，~583 行）+ 微信摘要（PEG<1 统计 / 全池 PEG 最低 TOP10 / 低估+高增清单，同股跨板块去重）。**daemon 已接入：08:00 pre8 盘前情报完成后自动跑**。 | `python board_peg_report.py` / `--dry` / `--kinds industry,concept` / `--top 5` |
| `netdiag.py` | 数据源网络诊断（**2026-09-19 改造：按源名读 `data/datasources.json` 统一配置**，旧 `_netdiag2/3/4` 一次性探针已删除合并至此）：打印各源响应前 600 字，用于排查"状态码正常但返回体异常"（反爬页/空数据/字段变更）；与生产链路同一份主机配置，换源后诊断结果即真实链路。批量探活见 `sources.py --check`。 | `python netdiag.py`（默认 K 线四源）/ `python netdiag.py --all` / `python netdiag.py east_kline east_delay_fflow` |
| `multi_source.py` | **多源分组行情抓取层（2026-09-10, 下载核心）**：股票按 secid 哈希分 ABC 组静态绑定健康 qfq 源（东财多 host + 腾讯 ifzq），单源连续失败熔断冷却 + 故障组自动迁移到健康源——单域名全挂只影响该组数秒。口径：历史缺口只准 qfq 源（复权序列一致），未复权实时(qtg批量/sina)仅收盘后兜底当日根（XD/prev_close 校验由 `_update_cache_inc` 落盘侧把关）。被 `_update_cache_inc` v4 与 `usecase_screen.py --snapshot` 复用。 | `python multi_source.py`（6只自检+源健康报告） |
| `idx_trend.py` | 主要指数趋势方向（上证/深成/创业板/中证1000 等 MA 排列）。 |
| `microcap_today.py` | 微盘/小盘指数 + 今日涨跌家数（确认微盘跳水）。 |
| `intraday_tencent.py` | 腾讯分时(5分钟)K线，确认当日跳水时点。 |
| `intraday_today.py` | 东财分时(5分钟)K线，确认当日跳水时点。 |
| `fix_cache_names.py` | 用腾讯实时接口批量解析股票名称，修复 `data/kline_store.json` 的 `name` 字段（无需重拉K线）。 |
| `overseas_fetch.py` | **外围历史日K采集**（A股跨境 ETF 代理：纳指100/中韩半导体/标普500，腾讯 fqkline 稳定返回 800 根；东财/雅虎/stooq 均被断或反爬故走代理路线），产出 `overseas_cache.json`，供隔夜外围因子回测/选股。`--check` 仅查状态。 |
| `overseas_factor.py` | **隔夜外围因子**（韩股/纳指前一日大跌 → A股开盘降权/禁开仓）：双代理加权（纳指0.6+韩股0.4），soft/hard 双阈值，默认只影响超短/短线。回测结论：全局禁开仓误杀长线（-1898pp），仅禁短周期胜率+5.2pp。2026-09-10 增 `live_dual()/check_live_dual()`：日元+费半双定向（实时读 `_macro_sentinel`），历史 asof 口径不变。 |
| `macro_sentinel.py` | **四根宏观哨兵**（2026-09-10）：①10Y美债>5%或30Y>5.5% → 全球成长降权、A股科技进攻仓位收敛；②USDJPY<148 → carry unwind、当日科技风险仓降配；③WTI 站稳$100 达 5 交易日 → 油链/油服加配、科技减配；④费半隔夜≤-3% → A股第一层供应链(光模块/PCB/半导体设备)开盘不追高、等恐慌低吸。源：FRED DGS10/DGS30 + 东财 119.USDJPY + 新浪 hf_CL + 新浪 gb_$sox；缓存 `_macro_sentinel_cache.json`（含 WTI 每日收盘自积累判「站稳一周」）。内嵌晨报/午间/收盘总结，盘中新越阈随 `_market_scan` 推送一次（持续越阈不刷屏）。`--check` 输出状态 json。 | `python macro_sentinel.py` |
| `session_factor.py` | **时段因子**（盘中实时，需当日分时）：早盘 9:30~10:00 下杀≥-1.5% 且 10:00~10:30 企稳回升≥+0.5% → 可介入；14:30 后 14:00 起拉升≥+1.0% → 尾盘勿追高。腾讯当日分时接口，历史分钟线受限故仅实时过滤。 |
| `daily_active_pool.py` | **每日活跃池发现（开盘前轻量流程，替代每天全市场 56 页快照）**：用 6 个 1 页榜单请求（成交额/换手/涨幅 Top100 + 近20日板块榜）捕获当日市场焦点；产出 `data/daily_hot.json` + `data/daily_hot_history.json`（多日上榜累计=市场焦点股）；与核心池对比输出"池外新晋活跃候选"，并标注小市值炒作焦点（≤150亿且高换手，震荡期炒的永远是榜前排）；`--fetch-candidates` 可把候选 K 线补入 market_data.db（每日只几只，轻量）。 | `python daily_active_pool.py` |
| `market/market_snapshot.py` | **全市场市值快照 + 板块分层清单（低频：每周校准/换池时运行）**：抓全市场 4600+ 只（56 页）→ 分层清单按行业板块输出龙头/大票/小票；`--export-small` 导出 20~120亿+低价小市值分析池（轮动规律统计的候选层）。市值几天不变，勿每日运行。 | `python market/market_snapshot.py --skip-snapshot --export-small ..\data\picks\small_pool.json` |
| `sector_fundflow.py` | **板块资金流实时数据源（东财 push2delay 当日实时）**：全行业板块主力净流入 Top/净流出排行；设计为轮动引擎的"当日候选验证层"——板块动量候选出来后用资金流二次过滤/排序（资金流无法历史回放）。 | `python sector_fundflow.py --names 半导体,通信设备` |
| `stock_fundflow.py` | **个股资金流数据源 + v2.1 双层评分（2026-09-19 新增）**：主源新浪历史资金流（`MoneyFlow.ssl_qsfx_zjlrqs`，30~60 日逐日净额/超大单/换手，实测稳定；东财 push2his 在本机被断）+ 东财 push2delay 当日 4 档明细增强；评分 = 趋势分 0-6（20D>10D>5D，距均线过远扣分抑制追高）+ 质量分 0-4（超大单占比/流入加速/无背离）= 0~10 → STRONG_BUY(≥8)/BUY(≥6)/WATCH(≥4)/SKIP。被资金流 DAG（`fund_flow_pipeline.xml` 的 `fund_flow_screen` 节点）调用，输出供 `fund_flow_level` 分级闸（level4 可直达 `generate_orders`）。 | `python stock_fundflow.py 300308 600188`（单票详情）/ `--top 20`（全池 Top） |
| `intraday.py` | **分钟K数据源 + 「可成交最高价」计算（2026-09-19 新增）**：新浪 `scale=5`（300 根 ≈ 6 交易日）为主源、腾讯 proxy `mkline?m5` 为备源；`tradable_highs(code)` 每日输出 `{hi, hi_vol, tx, n, kept, med}`——**`tx`（主口径）= 连续 2 根有量 5 分钟K（≈10 分钟窗口）都达到过的最高价**，天然剔除"人手速来不及卖"的瞬时波峰（开盘/尾盘一笔拉高）；另带量能过滤（成交量 < 当日分钟量中位数×0.5 视为无量尖刺）。被 `_daily_intel.push_review` d 段（近5日信号票巡诊）消费：卖出价用 `tx` 算「5日最高可成交收益」。缓存 `data/_intraday_YYYYMMDD.json`。 | `python intraday.py 300308`（三口径对照）/ `--check`（两源自检） |
| `super_holder_backtest.py` | **★超级权限(level=0) 两档口径对比回测（2026-09-19 用户需求）**：对比「A 严格=近 7 天国家队+社保**双买入**」与「B 宽松=**没卖出就能买**（最新一期仍持有且未减持）」。数据：`data/national_flow_hist.json`（88 票持仓史，含 end/notice/state）+ `kline_store.json`；严格无未来函数（notice ≤ 信号日），买入价 = 信号日后首个交易日收盘。⚠️ 历史无分钟K → 日K近似（成功=某日 low ≥ 买入价×1.05）。**结论（2019 起）：A 档 9 笔 T+5 胜率 66.7%/均 +1.26%；B 档 1147 笔 T+5 胜率 53.6%/均 +0.75% —— 宽松档并未提高胜率与盈利，且 32.3% 的信号在下一期显示机构「已退出/减持」（披露滞后风险，印证用户担忧）**，故默认仍用严格档。 | `python super_holder_backtest.py` / `--since 2021-01-01` |
| `review_backtest.py` | **选股信号回测（2026-09-19 新增，用户判定口径）**：读选股账本 `data/selection_records/engine_live/pick_ledger.jsonl` → 逐条算「✅成功(>+5%维持1h)／◐尚可(+1~5%站稳30m)／⚠未站稳／❌失败(≤+1%)」，输出分布 + 成功率 + 平均最高涨幅 + 最强/最弱明细。价格优先用 `_intraday` 5 分钟K（精确算维持时长），分钟K覆盖不到的日期回退日K近似（标注 `approx`）。⚠️ 账本仅保留约 10 个交易日 → 属「近期滚动」口径。**实测（199 条信号）：✅18.1% / ◐31.7% / ⚠21.1% / ❌29.1%，✅+◐ = 49.7%，平均最高 +4.51%**。 | `python review_backtest.py` / `--days 5` / `--top 15` |
| `pick_attribution.py` | **选股归因：选到的怎么样 + 涨的为什么没选中（2026-09-22 新增）**：数据源与 `patrol_recent.py` **不同** —— 后者读结算账本 `records/pick_reviews.json`（只含已结算的），本脚本直接读 `data/market_data.db` 的 **`push_record`（实盘推送账本，正文解析「名称(6位代码)」）+ `kline`（97万行日K）**，覆盖全部实盘轮次。输出三段：① 选到股票的 T+1/T+3/T+5 前向收益（均值/胜率/最好/最差）+ 逐日明细；② 同期涨幅榜前 N 与选股名单的交集，并做**板块分布对比**；③ 漏选股画像（起点前 20 日涨跌幅中位数，结论随数据自适应）。⚠️ 已知限制：推送正文自带 `⚠归档非当前引擎(fp≠)`，即名单由**旧版引擎**产出，不能直接用来评价当前引擎；且 asof 滞后一天、日K 不含当日，故用**已实现**窗口而非"未来 N 日"。**实测（asof 2026-09-15~09-21，5 个交易日）**：T+1 86 样本 均值+1.24% 胜率 68.6%；T+3 30 样本 均值+1.65% 胜率 60.0%。**涨幅榜前 18 只 100% 漏选**，板块对比：选股 76% 来自 10% 涨跌幅的主板（沪50/深26），而涨幅榜 **94% 来自 20% 涨跌幅的创业板(61%)+科创板(33%)**；漏选股起点前 20 日中位数 **-9.4%**（超跌反弹型）。 | `python pick_attribution.py --days 5 --top 18` / `--json data/_attrib.json` |

| `vpaper.py` | **实时虚拟交易 CLI（2026-09-22 新增）**：`securities/` 框架的入口。把「行情」与「交易」收口成统一契约（`QuoteSource` / `TradeChannel` + 能力标签），并在其上实现**实时虚拟交易引擎** `RealtimePaperTrader` —— 与 `_trade_gateway.PaperGateway`（只是记账本）的区别是：它用**实时行情判能否成交**、限价单挂单等穿越、持仓**实时盯市**、T+1 可卖控制、涨跌停不可成交、佣金/印花税/过户费/滑点。★ 两条防"回测虚高"的设计：① 限价单成交价取**市场价**而非限价（取限价 = 白拿对手让价）；② `stale=True` 的**延迟行情一律拒绝撮合**（用延迟价成交会算出"买到已涨上去的价"的假收益）。状态落盘 `data/_vpaper_state.json`（原子替换）。**边界（用户 2026-09-22 决定）：本仓库只放框架，真实券商接口实现在 alpha** —— `registry` 中 `tier=alpha` 的条目（xtquant / qmt / live_broker）为占位，`make()` 时给明确指引。⚠️ 已知不足：无撤单；PE/PB 不在行情源（腾讯/新浪下标变体不一致，不猜）；`MarketClock` 不判节假日；为快照轮询非逐笔。 | `python vpaper.py --list`（看可用源）/ `--quote "600111,000001"` / `--buy 600111:100@51.0`（@省略=市价）/ `--tick` / `--run --interval 5 [--force]` / `--status` / `--reset --cash 200000` |

| `macro_env_score.py` | **大环境多因子打分（2026-09-19 用户需求②）**：把"网上推演的黄金逻辑链"改造成**可量化打分**（而非单链推导）——权重直接取自 `macro_gold_chain.py` 实测相关系数（**10Y TIPS 实际利率变化→黄金 r=-0.24 / 美元→黄金 -0.23 / 油价→次月CPI +0.38 仅作预警**；而 CPI→加息 -0.03、加息→黄金 -0.01 **不成立故不参与**）。输出三资产倾向（-2~+2）：`黄金=-1.2z(TIPS)-1.2z(美元)`、`能源=+z(油价)+0.5高位分`、`科技=-0.8z(TIPS)-0.8z(油价)`，并给 **CPI 预警**（WTI≥100 连续≥20 交易日 → 下月 CPI 上行风险）。已被 `_publish_candidates` 的 ②.65 段接入早盘/收盘推送。 | `python macro_env_score.py` / `--line`（单行推送文本） |
| `macro_gold_chain.py` | **宏观逻辑链验证器（2026-09-19）**：用 FRED 月度数据（2015 起）检验"油价→CPI→加息→黄金"各环——H1b 油价→次月CPI变化 r=+0.38✅、H5 美元→黄金 -0.23△、H7 10Y实际利率→黄金 -0.24△，其余不成立。黄金用 **A股黄金股等权**代理（FRED 黄金序列已停更 / stooq 反爬 / 腾讯无外盘历史，逐个实测）。 | `python macro_gold_chain.py` / `--since 2020-01-01` |
| `war_oil_rate_stats.py` | **战争/油价/黄金/美元/加息 对 A 股影响的实证统计（2026-09-29）**：① 美元加息(开启/见顶)、俄乌(2022-02-24)、美伊(2025-06-13) 前后 A 股主要指数 pre20/post5/20/60/120 收益（上证/创业板 kline_store 全历史，科创50 自2019，沪深300 仅近1.7年→只美伊齐）；② 油价→美元 月度相关（FRED DCOILWTICO/DTWEXBGS，r=-0.36，新算）。结论沉淀 `docs/战争油价黄金美元加息统计.md`。 | `python war_oil_rate_stats.py --write` |
| `wf_2008_report.py` | **回溯结果 → xlsx + 表格PNG + 微信群推送（2026-09-20）**：读 `records/selected_*.json` 汇总**样本外交易口径**（口径A：tp/sl/maxHold 结算），并**口径分流**展示——超短/短线用口径B（读 `data/maintain_caliber.json`），中线/长线用口径A。`--wait` 会等回溯跑完，并**自动续跑**「导出参数 → 上传 COS」（把断掉的手动环节接上）。 | `python wf_2008_report.py --wait --push` |\n| `maintain_caliber.py` | **口径B「维持」胜率统计（2026-09-20）**：T+1~T+N 内是否存在「连续 6 根 5 分钟K 的 high ≥ 买入价×1.05」（= 该价位 **30 分钟** 可成交）。数据源 baostock（**2020 起**）。性能：只拉信号日 ±3~10 天小窗口（**1.5 秒/票**，比全量快 100 倍）。产出 `data/maintain_caliber.json`。 | `python maintain_caliber.py [--stat/--limit N]` |\n| `patrol_recent.py` | **最近选股巡诊（口径B，2026-09-20）**：读 `records/pick_reviews.json`（自检结算账本，含 entry 买入价），对最近 N 天选出的票按口径B统计 T+1 / T+1~3 / T+1~5 命中率，并与口径A（`ret`）对照 —— 输出「**选对没卖好**」名单（命中但实际亏损）。 | `python patrol_recent.py --days 30 --push` |\n| `weekly_refit.py` | **每周参数保鲜（2026-09-20）**：增量回溯（`_walk_forward`，已跑过的窗口自动跳过）→ 导出参数（`_export_params`）→ 上传 COS（`cloud_upload_params`）→ 推送简报。因回溯是离线批量、守护管盘中节奏，**拆成独立计划任务**（每周一 16:00）避免拖死盘中推送。 | `python weekly_refit.py [--dry/--install-task/--status/--remove-task]` |\n| `baostock_import.py` | **baostock 分钟线导入（2026-09-20）**：免费、纯 Python、免装软件，实测覆盖 **2020-01-02 起 ≈6.7 年**（5分钟 78,192 根/票），是目前最优分钟源（新浪仅 21 交易日、腾讯 320 根、东财被断、通达信软件跑不起来）。输出 `data/intraday/{secid}_{period}.json`。 | `python baostock_import.py --stat/--codes .../--from-store --limit N` |\n| `qmt/qmt_import.py` | **QMT（迅投 xtquant）分钟线导入（2026-09-20 预置）**：**备用通道**，券商开户（门槛 10 万起，国金/华鑫等）后填 `QMT_PATH`/`QMT_ACCOUNT` 即可用；同一个 `xtquant` 包**既能取分钟数据又能实盘下单**。输出格式与 `baostock_import.py` 一致。 | `python qmt/qmt_import.py --stat/--codes-file _codes_2020.txt` |\n| `trade_gateway.py` | **统一交易网关（exe 实时交易接口，2026-09-20）**：抽象层 + 风控前置 + 多券商适配。`PaperGateway`（模拟盘，立即可用）/ `QmtGateway`（实盘，开户后启用）。**默认 `dry_run=True` 不真实报单**（需 `TRADE_LIVE=1`）；风控与项目组合纪律同阈值（单票≤30%、前2大≤55%、浮亏≤-8% 禁开仓）；全指令落盘 `data/trade_orders.jsonl` 可审计。 | `python trade_gateway.py --check/--paper-demo/--positions` |\n| `market_context.py` | **盘中市场上下文聚合（`publish_candidates.py` 的共振数据层，15 分钟守护用）**：东财实时板块资金流 + ETF 资金走向 + 日/周/月热门榜单 + Android 实仓镜像 + exe screen_report；`resonance_for()` 给候选算多因子共振分(资金/轮动/热度/ETF/连续上榜)，全部 TTL 缓存+容错降级。 | `python market_context.py` / `python market_context.py --flow 半导体` |
| `industry_leader_map.py` | **行业龙头图谱生成器（活跃赛道→核心龙头, 可每日跑）**：精选 45 个赛道目录(半导体产业链/PCB/MLCC/光通信/新能源/有色贵金属/创新药等, 脚本内 TRACK_GROUPS 可增删) → 东财行业板块全量榜(496个)匹配当日行情 → blend 活跃度(近20日动量50%+当日30%+主力资金20%)动态圈定 Top20 → 每赛道成分按总市值取龙头 Top3 + 人气领涨(代码+名称+市值+涨幅)。产出 `data/industry_leader_map.json` + `.md` 表格。`--mode day/flow/momentum` 换口径, `--all` 全赛道取龙头。 | `python industry_leader_map.py` |
| `etf_holdings.py` | **核心 ETF 重仓股跟踪 →「低位埋伏」候选池（2026-09-06 新增, 重仓季报级低频/行情实时）**：27 只核心指数 ETF 白名单(6宽基+21行业, 脚本 THEME_RULES 板块关键词↔ETF 可增删) → 东财基金移动端 F10 前十大重仓(实测可用, fundf10 HTML 版 404 弃用) → 落盘 `data/etf_holdings.json`(funds 明细 + stocks 覆盖矩阵: 每只股票被哪些 ETF 持有/n/合计暴露 sum_ratio/距60日高点回撤 pos60)。行情源腾讯(东财 push2 被断)。`--low-buy 半导体,券商` 读缓存+实时行情出低吸观察；被 `_publish_candidates` 每轮推送 ③④ 段与 candidates.json 顶层 `etf_holdings` 摘要调用。**2026-09-12 统一表格改版新增三个推送端 API**：`low_buy_picks()` / `fresh_up_picks()` 返回原始 `[(ETF短名, pk)]`（取代原 `low_buy_rows`/`fresh_up_rows` 的「预格式化表行」，口径复用 `_lowbuy_split` 不变，行格式化交推送端统一成 16 列）、`_pk_tech_cells(pk)`（7 格技术列单一实现，文本表与统一表共用）、`_snaps_live(code)`（与 `_meta_live` 同一次拉取的日K，供趋势图谱/星后形态/趋势图/距60日高/今日）、`etf_tag_map()`（`{6位代码: 所属ETF}` 公共列，行业ETF优先/宽基垫底、30 分钟缓存）+ **`industry_to_etf(industry)`**（板块关键词回填：股票不在 ETF 覆盖矩阵时按东财行业名匹配 THEME_RULES 回填对应 ETF）。 | `python etf_holdings.py` / `python etf_holdings.py --no-kline` / `python etf_holdings.py --low-buy 半导体,券商` |
| `_etf_publish.py` | **ETF 低位 usecase 发布 + 手机行情推送（2026-09-07 新增, 正式工具）**：执行 XML 单一源 `app/src/main/assets/usecases/etf_dip_usecase.xml`（Python 引擎 `app/src/main/assets/usecases/usecase_pipeline.py`，XML DAG 主线、与 XML 同居单一事实源，= APK UseCaseLoader 同 XML）→ 发布 `data/picks/etf_live_picks.json` → adb 把 `_etf_cache.json` 推送手机（App 本地跑同一 usecase，彻底不依赖 PC）。盘段守护 15:12 自动执行一次；`--all` 含行情刷新(腾讯 qfq)。 | `python _etf_publish.py` / `--push`(发布+推手机) / `--all`(刷新行情+发布+推送) / `--fetch`(仅刷新行情) | 
| `_ambush_publish.py` | ⚠️ **2026-10-11 已删除**：板块埋伏独立发布链路（含 `sector_ambush_usecase.xml` / 「埋伏」Tab）已移除，埋伏扫描并入 `etf_dip` pipeline 的 `n_sector_ambush`/`n_etf_ambush`/`n_cyclical_ambush` 节点。 | — | 
| `etf_buy.py` | **ETF 专买择时算法 v0.3（2015→今 全历史回溯拟合, 2026-09-06）**：拉 2015 前成立的 13 只宽基/行业 ETF 全历史 qfq 日K(腾讯 fqkline 翻页) → `_etf_cache.json`。信号体系(突破/低吸/反转/均线) + **单仓状态机(同标的单笔)+信号冷却30天+大盘结构多头门控(沪深300 MA20>MA60)**。v0.3 dip_buy 低吸 = 回撤-25~-12% + RSI6<30 + 年线上方 + **收阳/RSI6拐头 + 非5日新低(止跌确认, 失败单9/9为下跌中继→排除)**；冷门/热门分层与右侧企稳确认经 v95 系列实验证伪(左侧先手最优)。离场发布默认 止盈+2%/止损-6%/30日。**实测: IS 44笔 81.8%+66.7% / OOS 11笔 100%+37.1% 回撤0 / FULL 55笔 85.5%+128.5%(仅2021抱团瓦解年75%)**。拟合=信号 maxmin(IS前/后段) 稳健选择，OOS 切片+分标的落 `data/etf_fit_result.json`。**`--live` 输出 `data/picks/etf_live_picks.json`(今日可低吸/接近观察池/大盘门控)。诚实声明: 规则已达 5~6 个过滤器后的过拟合边缘(v9/v10 实验证伪继续加规则), OOS 100% 样本仍小。**2026-09-07 起发布口径改由 XML 单一源驱动：规则/参数见 `app/src/main/assets/usecases/etf_dip_pipeline.xml`（门控→信号→离场），exe/APK 双端读同一 XML 执行——APK 本地跑（行情用推送的 etf_cache.json），PC 桥仅作回退；本文件退为“规则定义源 + 行情抓取(ensure_data)”。 | `python etf_buy.py` (自动断点续拉) / `--fetch-only` / `--live` 实盘名单 / `--codes sh510300,sz159915` / `--no-gate` 对照 |
| `_holder_signals.py` | **社保/国家队/北向(中央结算) 持仓信号采集 + 全史披露日历（2026-09-06 新增, 正式工具）**：东财 `RPT_F10_EH_FREEHOLDERS` 十大流通股东历史（可回溯 2008, 季度粒度）→ 按股东名筛 社保/养老、中央汇金/证金、香港中央结算(北向口径；2024-08 后港交所停发北向逐股日频, 故用季度口径保证历史一致)。`--build-hist` 产出 `data/holder_hist.json`（社保/北向逐季 {end,notice,ratio,state}，按 NOTICE_DATE≤信号日 过滤可做无未来函数共振层拟合；2026-09-06 全窗口定稿见 `data/etf_top5_fit_resonance.json`，结论: ds∩北向增持 56.7%/PF1.67 为最高但样本仅 411、无层达 80%）。摘要=最新季社保新进/加仓、北向连续两季增持 TOP+行业分布、最早建仓时点。落盘 `data/holder_signals.json`。 | `python _holder_signals.py`（断点续跑）/ `--build-hist` |
| `national_flow.py` | **国家队(中央汇金/证金)/大基金(国家集成电路产业投资基金等)/社保 持有进出检测（2026-09-13 新增, 正式工具；规则出处《国家队资金研究.md》《机构突破指南.md》§8 FundFlowAnalyzer）**：复用 `_holder_signals.fetch_f10_history` 的东财 `RPT_F10_EH_FREEHOLDERS` 十大流通股东全史（可回溯 2008, 季度粒度）→ 按股东名归类 nat/big/ss → 产出 `data/national_flow_hist.json`（逐季 {end,notice,name,ratio,state} + 当前时点 `snap` 状态表；镜像 `app/src/main/assets/data/national_flow_hist.json`）—— 该 json 是 usecase 节点 `national_flow`（PC `usecase_pipeline.py` / APK `NationalFlowNodes.kt`）的**单一事实源**，双端只读不算。★ 三条硬约束：①身份只取十大流通股东法定披露（ETF 申赎不计入国家队口径）；②NOTICE_DATE≤信号日无未来函数；③季度披露滞后 1-3 月, 只做中长线定性、非实时信号。★ 关键口径「退出」= 曾进前十大、现**连续≥2期缺席**（每季披露, 连续缺席即已退出）—— 否则会把 2015 年一次新进一路带到 2026 年（实测 002371 国家队披露停在 2021Q1、300308 停在 2020Q2, 与「汇金 2015 后转向 ETF」一致）。计分 flowScore = 50 + Σ(渠道权重×方向), 流入按连续确认期数 ×1.35（国家队≥3期/大基金·社保≥2期）。 | `python national_flow.py --build`(断点续跑) / `--show` 进出榜 / `--pool 002371` / `--check` |
| `national_flow_fit.py` | **国家队/大基金思路回溯拟合（2026-09-13 新增；回答「按这个思路选到的股票后期起飞概率」）**：逐日（默认 2008-01-01 起, step5 采样）用 `_etf_holdings.screen_picks_asof` 取低吸候选（T+1 开盘买入）, 按 `_national_flow.flow_bundle` 分层（all/nat/big/natbig/natbig_ss/ss/nb/none, 全部 NOTICE_DATE≤信号日 无未来函数）→ 统计未来 20/60/120 日**最高价**相对买入价涨幅 ≥+20%/+30%/+50% 的比例（**起飞率**）+ 平均/中位最高涨幅、最大回撤、10日胜率。两个 usecase 口径：industry(全行业扫描) / top5(覆盖≥2)。★ 窗口不完整（未满 120 日）一律丢弃, 避免尾部系统性低估。产物 `data/national_flow_fit.json`。 | `python national_flow_fit.py` / `--usecase top5｜industry｜both` / `--step 5` / `--start 2008-01-01` |
| `national_flow_detail.py` | **国家队/大基金共振 逐笔明细 + 见顶时间 + 峰后回撤 + 分市场环境（2026-09-13 新增, 正式工具；回答「具体买到什么/多久见顶/顶后回落多少/分环境胜率/宽基口径」）**：复用 `_national_flow_fit` 的全部口径函数（直接 import，不与 `_fit` 分叉）逐笔多记几列 —— 买入日/买入价、20/60/120 日最高涨幅、**峰值出现在第几个交易日**、**峰后最大回撤**、120 日末收益、最低点是否早于最高点。市场环境按 `backtest_guangmo.get_index_dir`+`triple_vote` 原规则用三大指数日线自算（★ `market_state` 表只覆盖 2024 起，不可用于全窗口）。三池 industry / top5 / wide(宽基ETF前五重仓)。★ 核心风险提示：industry 共振层 174 笔只来自 **10 只股票**，涨幅前列由紫金矿业/厦门钨业/北方华创 3 个事件主导；top5 的 big 层 18 笔**全是北方华创**（2019-11~2020-04 同一轮行情反复触发）→ 高胜率属事件级样本，不可外推为策略期望。产物 `data/national_flow_detail.csv`(逐笔明细, utf-8-sig) / `national_flow_detail.json`(分层+分环境+样例)。 | `python national_flow_detail.py`（全量 step5 约 9 分钟）/ `--step 40` 快速试跑 / `--start --end` |
| `national_flow_event.py` | **国家队/大基金信号的「去重后真实期望」（2026-09-13 新增，正式工具）**：解决信号级胜率被单只股票绑架（industry 池共振层 174 笔只来自 **10 只股票**）。成功定义 = 买入后 120 交易日内最高价 ≥ 买入价 × 1.2。两个口径：**A 非重叠入场**（每股相邻入场间隔 ≥ 120 交易日，收益窗口不重叠）；**B 每股首次入场**（最保守）。★ 关键方法论：入场点**必须在「池内全部信号」上取、再按该入场点自身所属层打标**，否则各层切片不同（抽稀会拉大间隔、把 1 个事件裂成 2 个，实测各层自切会让 `ss` 事件数 132 > `all` 的 96）→ 层间差异全是切分伪影。★ 结论（与信号级的"虚高"担心相反）：去重后共振优势**没有消失** —— industry 口径A：natbig_ss **90.0%**（10 个入场点/9 只股票，均最高 77.3%、末收益中位 +22.1%）vs 基线 61.4%（均最高 50.0%、末收益中位 +7.8%）；口径B：有机构 **88.5%** vs 无机构(none) **42.4%**（末收益中位 +19.8% vs **-19.9%**）。→ 真正的分水岭是「**有没有机构**」（nat 72.9%/big 87.5%/ss 71.9%/nb 68.3% vs none 55.0%），而不是「哪一路机构」。分环境（口径A）：BEARISH 有机构 64.7% vs 无机构 46.4%；CRASH 有机构 76.9% vs 无机构 41.9% —— **下跌趋势里跟机构买并不比牛市差，但「下跌+无机构」是最差组合**。 | `python national_flow_event.py` / `--gap 12` / `--tag 半导体` / `--pool wide` |
| `_etf_share_flow.py` | **宽基 ETF 份额观测 —— 用「份额」日频跟踪国家队（汇金/证金）（2026-09-13 新增，正式工具）**：国家队 2015 年后主要买宽基 ETF，而 **ETF 份额 = 累计(申购−赎回)** 是资金进出 ETF 的直接计量。数据源：① 天天基金 F10 规模变动 gmbd（期间申购/赎回/期末总份额/期末净资产；★ 响应**没有 arryear 字段**，须按 `content:"` → 最后一个 `</table>` 截取，用旧正则会静默返回空）② 东财 push2delay `api/qt/stock/get` 的 **f84 = 当日总份额(份)**、f116 = 总规模(元)（自检 f116/f84 ≈ 单位净值）；`--snap` 每交易日追加 `data/etf_share_daily.json` **自建日频序列**（免费源无日频历史份额，只能从此往前积累）。四象限：份额↑价↓=低位承接★ / 份额↑价↑=追涨申购 / 份额↓价↑=高位派发★ / 份额↓价↓=赎回杀跌。★ 实测验证：准确复现 2023Q3-Q4、2024Q1、2024Q3 的国家队入场潮（2024-03 净 +1256 亿份、2024-09 净 +1566 亿份），并抓到 **2026H1 史上最大赎回（2026-03 净 −2068 亿份、2026-06 净 −1264 亿份；10 只宽基份额变化中位 −50.5%/−57.8%，无一只例外）** → 当前国家队在**撤**，不是买。**2026-09-13 补三项**：①新增 ③ 持有人结构 cyrjg 归因（机构 vs 个人，把净赎回归因到机构）与 ④ **年报 §9.2「期末上市基金前十名持有人」逐名点名**（半年报**无**此子项，故只有年报能确认汇金；PDF 必须 `http://`），汇总进 `etf_share_hist.json`；②`judge()` 合成「买入/承接 vs 卖出/派发」判断 → `data/etf_share_signal.json`，守护 15:12 `--snap --sync-apk` 顺带追加日频并把三份资产同步进 APK assets（`_publish_candidates._etf_share_snap`），拐点/机构主导赎回当日再单独推一条微信（`_etf_share_alert`，按日幂等）；③§9.2 行解析改「strict→loose→关键词兜底」**三级回退**（原只有一档正则，失配会**静默返回 0 行** —— 该缺陷由转正工具 `_fund_holder_top10.py` 实测暴露）。**2026-09-13 再补：数据源 ⑤「交易所日频份额」（★可回溯历史）** —— 上交所 `query.sse.com.cn/commonQuery.do` sqlId `COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L` **带 `STAT_DATE` 可取任意历史交易日**的 8 只沪市宽基份额（TOT_VOL 单位万份）→ `--backfill N` 一次补齐最近 N 个交易日（实测一次回补 20 日：588000 9.10=547.59 亿份 → 9.11=560.73 亿份，**直接定位「9.11 那天科创50 被净申购 +13.14 亿份」**）；★ 深交所 `fund.szse.cn/api/report/ShowReport(CATALOGID=1000_lf)` **实测忽略一切日期参数**、只返回「当前规模(份)」→ 深市 159915/159919 **无历史**，故回补行只含 5 开头标的，跨日比较改按「共有标的交集」口径（`_common_total`）以免口径不一致；同时 `--snap` 打标改用 `last_trade_day()`（周末跑不再把周五值记成周日）并清理历史周末误标行；回补遇已有快照日用交易所份额覆盖滞后的 f84、保留深市标的与净值（幂等）。 | `python _etf_share_flow.py`（份额历史+四象限+快照）/ `--snap`（只做当日快照，适合每日定时）/ `--backfill 40`（★ 回补最近 40 个交易日沪市宽基份额）/ `--holder`（只刷持有人结构+年报前十名）/ `--no-pdf` / `--sync-apk`（同步 APK assets）|
| `inst_holdings.py` | **机构持续加仓判定数据层（2026-09-12 新增, 正式工具；规则出处《机构持续加仓自动选股池.txt》）**：东财 `RPT_MAIN_ORGHOLD`（机构持股一览表, 含 HOLDCHA 增减仓 + HOLDCHA_RATIO 环比）+ `RPT_HOLDERNUMLATEST`（股东户数）→ 分页全量抓取（gzip 原始缓存 `data/_inst_raw.json.gz` + `--reuse` 免重复联网）→ `judge_series()` 纯函数判定：口径A(连续≥2期环比增持>0.5pp)/口径B(全程净增持>1pp)、ins 机构加仓分 + conc 集中度分 → score=0.6ins+0.4conc → **A 精选**(口径A且≥75) / **B 观察**((A或B)且≥50) / **C 散户票**(其余)。产物 `data/institutional_cache.csv`(code,name,period,hold_ratio,hold_ratio_change,n_funds) + `data/inst_holdings.json`(全市场 stocks 摘要 + A/B 明细 pool；镜像 `app/src/main/assets/data/inst_holdings.json`) —— 该 json 是 usecase `inst_holding`（PC `usecase_pipeline.py` / APK `InstHoldingNodes.kt`）判定的**单一事实源**，双端只读不算。★ 机构季报滞后 1-3 月，只做中长线定性、非实时信号。 | `python inst_holdings.py --periods 3`（真实抓取）/ `--mock`（自检）/ `--reuse`（复用 raw 缓存）/ `--csv-only` / `--update-pool "600519,300308"` |
| `trade_workbench.py` | **《交易决策工作台》Excel —— 三系统合并（2026-09-12 新增, 正式工具）**：跑 XML 单一源 `app/src/main/assets/usecases/inst_holding_pipeline.xml`（`inst_pool_build` 汇总 三大周期选股 + ETF全行业扫描 + ETF top5 + 实仓 → `inst_holding_judge` 机构定性 → `stop_loss_vote` 六理论投票止损）→ 直接拉 stageOutputs 排版落 Excel，**不另起算法**。趋势规律列复用 `usecase_pipeline._trend_match_3way/_etf_macd_text/_etf_sar_text/_etf_obv_text`（与 APK TrendClassGate 同口径），止损理论列标出六路赢家。产出 `data/交易决策工作台_<asof>.xlsx`（多 sheet：交易决策工作台 / A级精选 / B级观察 / 机构明细AB池 / 汇总统计 / 使用说明）+ `_latest.xlsx`。`inst_pool_build` 无推送落盘时自动兜底读 `AutoQuant/data/dag_screen_latest.json` + `data/picks/etf_ds_picks.json`。 | `python trade_workbench.py` / `--asof 2026-09-11` / `--period LONG` / `--grade A` / `--no-holdings` |

---

## 4. 当日盘面分析

| 文件 | 说明 | 典型用法 |
|------|------|----------|
| `analysis_today.py` | 当日大盘/微盘跳水诊断 + 回测验证（指数、涨跌家数、核心票）。 | `python analysis_today.py` |
| `publish_close_round.py` | **收盘选股整轮推送（强制完整版，2026-09-08 由 `_probe_push_round.py` 转正）**：读取最新候选清单，强制推送候选表格（含趋势图谱/星后形态/趋势图三列）+ 可选实仓段；用于收盘后手动补推或盘外静态数据复核。**2026-09-12 起候选表经 `_table_csv` 先落一份 CSV 再出统一长图，并同步产出一份全左对齐 XLSX；2026-09-15 起 XLSX 与 CSV 内容一致，只随消息发「长图 + XLSX」两份，CSV 仅落盘不推送**（`imgs` 按 .xlsx/.png 后缀分派 `send_file`/`send_image`）。本脚本同时是 APK 工作台「推送」按钮经 COS 中继提交的 `push.round` 任务入口（remote_control.py TASK_TYPES）。 | `python publish_close_round.py` / `--dry` / `--no-pos` |
| `push_text_cli.py` | **微信文本推送 CLI（2026-09-09 新增，供 CodeBuddy automation/每日三次板块挖掘调用）**：把 UTF-8 文本（--file）或 --content 经 `push_channel`（企微机器人>pushplus>serverchan）发送，规避命令行转义地狱。返回码 0=成功/2=失败/3=参数错。 | `python push_text_cli.py --title 板块晨报 --file data/_sector_push.txt` |
| `sector_quote.py` | **板块候选行情扫描（2026-09-09 由 `_tmp_probe_sector.py` 转正，正式工具）**：默认厄尔尼诺农业主线池，腾讯 `q=` 批量实时估值字段(总市值/静态PE/PB/换手/量比) + `fetch_tencent` 日K(5/10/20日涨幅/MA20/60形态/距60日高)。被 sector-hunter/sector-picks skill 引用；东财 push2 被断时的最稳链路。 | `python sector_quote.py` / `--codes sz000998,sh600141` / `--kw 化肥` |
| `daily_intel.py` | **每日节奏情报引擎（2026-09-11 新增，正式工具，守护 v4 核心）**：三时段 `--slot pre8`(08:00 宏观+美股收盘) / `pre9`(09:00 亚太:日经/KOSPI/恒生/台湾/新加坡/澳洲+韩国权重股) / `review`(15:20 表格化复盘)。链路：全球快照(东财 push2delay 重试3次+新浪兜底) → 规则化「利好/利空板块」(强度+逻辑+触发+证伪) → 六维过滤+追高闸门选候选 → 企微推送 + 落库 `market_data.db` 的 `intel_report`/`push_record`。复盘四组表（**2026-09-12 改版**，与盘中同口径、经 `_table_csv` 统一「填充一份 CSV → 一张长图」并**同步产出一份全左对齐 XLSX**（`table_xlsx.py`），推送「正文 + 长图 + XLSX」；2026-09-15 起 CSV 与 XLSX 内容一致，只发 XLSX、CSV 仅落盘）：a 当日选股（复用 `_publish_candidates._build_candidate_sections` 的 5 段 / 17 列统一表） / b 实仓镜像（同 17 列，建议/盈亏并入备注格） / c 板块判定对错核对 / d 近5日信号票巡诊。**规则表/候选池与 APK `DailyRhythmEngine.kt` 同口径**。 | `python daily_intel.py --slot pre8` / `--slot pre9` / `--slot review` / 加 `--dry` 只渲染不推送 |
| `index_track.py` | **大盘五指数起点归一化跟踪 + 偏离度 + 选股/做T/解套指导（2026-10-12 用户需求：把更多精力放大盘研究；国家队托底后低位买入者砸盘→反T难拉）**。目标指数：上证(sh000001)/中证A500(sh000510)/科创50(sh000688)/创业板(sz399006)/沪深300(sh000300)。各指数按共同交易日对齐、起点归一化（norm=close/close0-1）；偏离度=各指数norm-上证norm；tech_dev=(科创50+创业板偏离)/2、broad_dev=(沪深300+中证A500偏离)/2；tech_dev>+10%→REDUCE科技(超买)/<-8%→ADD科技(超卖)；情绪代理=上证近20日收益+振幅+tech_dev(存量博弈强度)。输出 `data/index_track.json`（regime/偏离/三段指导）+ `data/review_tables/index_track_归一化.png`（五指数起点归一化折线图）。**数据现状**：上证/科创50/创业板在 kline_store 全量；沪深300/中证A500 本地暂无（腾讯/新浪历史接口对指数均不可达），代码自动纳入二者（数据齐即生效）。APK 侧 `IndexTrackEngine.kt` 已**本地自算**同算法（取 dailySnapshotDao + 联网补充，无需云同步），解套/做T tab「大盘偏离」卡 + 趋势图 tab 五指数叠加图均手机端直接渲染。 | `python index_track.py --win 120` / `--no-chart` |

---

## 5. 调试工具

| 文件 | 说明 |
|------|------|
| `debug_verify.py` | 打印个股最近 K 线明细与 MA5/10/20/60，验证复刻逻辑与实盘一致。 |
| `inspect_market_db.py` | **市场库结构检查**（由 `_tmp_dbschema.py` 转正）：打印 `data/market_data.db` 的表结构、行数、索引与 K线/公告概览；`--path` 指定其他库，`--full` 打印样例数据。 | `python inspect_market_db.py` |
| `verify_market_db.py` | **市场库端到端验证**（由 `_tmp_dbverify.py` 转正）：K线 vs `data/kline_store.json` 一致性抽检、参数 save/get 往返、新闻导入、公告抽样、库统计。云端同步 DB 前后各跑一遍。 | `python verify_market_db.py` |
| `verify_9grid.py` | **12 格 usecase 矩阵三端一致性校验（engine-sync 链路正式工具）**：`usecase_matrix.json` 12 格 sell（PC 扫描拟合产物）↔ `backtest_params.json` sell_rules（APK 读取源）↔ `sell_rule_for()`（exe walk-forward 状态路由）必须一致，防矩阵/参数改版漂移。 | `python verify_9grid.py` |
| `verify_regex.py` | **模板表达式解析正则镜像校验**：Pipeline XML `if` 条件 `${nodeId}.fieldName` 解析复刻 APK `UseCaseLoader.evalStepIf` 正则（兼容花括号内/外两种写法），改条件解析后重跑。 | `python verify_regex.py` |
| `verify_parity.py` | **app(Kotlin) vs PC(python) 推理一致性验证**（KNN `ml_knn_long.json`、icRank 排序、特征口径）——已迁移转正 → `AutoQuant/verify_parity.py`（数据源改 AutoQuant `data/cache` CSV），本文件保留留档。 |（迁移至 AutoQuant/verify_parity.py） |
| `verify_layers.py` | **一次性验证归档**（2026-09-03 用户确认留档，勿当正式流程运行）：缓存池 vs 全市场快照 vs 分层清单一致性；分层清单正式产出在 `market/market_snapshot.py`。 |（归档，勿运行） |
| `nodes_exec_report.py` | **节点执行核对 / bypass 审计（内部自检，2026-09-12 转正）**：自动扫描全部 `*_usecase.xml`（新增 usecase 免改脚本）→ 逐个 usecase 汇总每个 node 是「执行 / 透传 / bypass / 静默未跑」，并按 `未实现 module / 降级为透传 / 执行失败` 分类计数。**定位：exe / apk / codebuddy 跑完一轮后自我检测、自我调试用，绝不推客户、不进企微群（原 `_tmp_push_911.py` 推送变体已删除）。** `--selfcheck` 走基线回归判定（`data/nodes_exec_baseline.json`，`--update-baseline` 落基线）：退出码 `0` 无回归 / `1` 相比基线新增 bypass / `3` 有用例抛异常，并打印单行 `SELFCHECK code=… new=… fixed=…` 供程序抓取。 | `python nodes_exec_report.py --selfcheck` |
| `etf_national_report.py` | **国家队（汇金）ETF 观测报告（2026-09-13 新增，正式工具）**：把 `_etf_share_flow.py` 的三份资产（`etf_share_hist.json` / `etf_share_daily.json` / `etf_share_signal.json`）合成一页「结论 + 简明表 + 推送文案」，回答 ① 国家队在**买还是在卖**（宽基合计净申赎 + 季度拐点 + 日频漂移 + ★ 日频与季度方向背离提示）② **是谁在动**（机构/个人持有份额拆分 + 「机构占净流动」）③ **是不是汇金**（年报 §9.2 前十名持有人点名，含中央汇金双主体）。逐只基金一行：份额(亿)、份额%、净值%、四象限、汇金占比、机构占比、机构占净流动。★ 只读资产、不重算判定口径（判定单一事实源仍是 `_etf_share_flow.py`），供守护 `--push` 出推送文案与人工复盘。 | `python etf_national_report.py` / `--push`（输出推送文案）/ `--top 5`（只列前 N 只，按金额）|
| `_fund_holder_top10.py` | **基金年报 §9.2「期末上市基金前十名持有人」抽取诊断（2026-09-13 由 `_probe_fund_holders.py` 转正）**：①逐名复核 ETF/基金持有人名册（直接看汇金/证金等国家队主体在不在、多少份、占比）；②`--raw` 逐页 dump 原文 = **§9.2 抽取失配时的显微镜**（各家年报排版差异大，三档正则全失配时只看结果无法判断「是没这页还是正则不够宽」）。解析**复用**正式链路 `_etf_share_flow.fetch_holder_list`（strict→loose→关键词兜底），**不另写解析**。注意：§9.2 只存在于**年度报告**（中期报告无此子项，§11.1 不点名）；PDF 必须 `http://`。 | `python _fund_holder_top10.py 510050 159919` / `--raw 510300` / `--json` |
| `probe_indices.py` | **[参考归档] 海外指数日K数据源探针（2026-09-03 用户确认留档，勿删/勿当正式流程运行）**：测试雅虎 / stooq 免费美股指数（^NDX/^IXIC/^INX/^DJI）历史日K连通性。结论：两源均可取，但腾讯/东财已满足现有指数需求，此探针仅作**海外扩展备选**。 | （归档，勿运行） |
| `two_engine_diff.py` | **两套选股系统「同 asof」名单对比（2026-09-14 转正；研究用，不改推送口径）**。背景：推送表里 📋SmallTool 段会剔除「⭐DAG 已命中」的票（`_build_candidate_sections` 里 `if sid in dag_all: continue`）——那只是**展示层去重**，避免同一只票两段重复，**不代表两套引擎本身互斥**。想看清「同一交易日两套引擎各自选了什么、差在哪」，必须各自还原完整名单再对齐比较。A = XML DAG 主线（`AutoQuant/usecase_screen.py` → `data/dag_screen_latest.json`，按超短/短线/中线/长线分组）；B = SmallTool 引擎（`data/candidates_quant.json`，按短线/中线/长线/板块轮动分组，项内 `signal_period` 标明实际周期）。两套 period 命名映射内置。 | `python two_engine_diff.py` |

---

## 6. 可视化（另见 README.md）

| 文件 | 说明 |
|------|------|
| `pipeline_visualizer.py` | DAG Pipeline XML 可视化。 |
| `generate_diagrams.py` | 架构/四周期对比流程图生成。 |


---

## 6.5 双创超跌反抽工具链（2026-09-15 新增）

> 用户思路：科创板/创业板震荡下行期，找「板块内地位高 + 跌透 + 已企稳」的票，
> 当天买次日卖（不格局），缩量市场不追大市值冷门。近一年全池回测
> （206 交易日、1707 只）已拟合出口径，详见 `backtest_dip_rebound.py` 输出。

| 脚本 | 说明 |
|------|------|
| `cybc_cache.py` | 双创全池日K缓存维护（创业板/科创板非ST + 3 指数，腾讯 qfq，首次全量 400 自然日 ~22s，盘后 `--update` 增量）。产出 `data/_kline_cybc.json`，探针与回测共用的数据底座。 |
| `backtest_dip_rebound.py` | 近一年回溯拟合：v1（小市值+低PE+深跌+量比）证伪 → v2 口径 = **主线行业（行业 chg20 中位动量榜前30%）× 板内市值前3龙头 × 距60日高≤-20% × 近20日≥-5%（企稳）**，隔日收盘卖 52.3% 胜率/净+0.13%，**+2% 条件单卖出 61.9% 胜率/净+0.62%/笔**；量比>1.5 与指数收涨日出手均为负贡献（确认日=买贵）。已知偏差：市值/行业地位用当前快照近似、幸存者偏差。 |
| `cybc_pool.py` | 双创核心股票池（2026-09-16 用户需求）：东财全A清单（push2delay）→ 剔 ST/亏损 → 行业内综合评分（市值地位0.30+PE合理0.30+20日动量0.20+换手0.20，非纯市值）+ 板内市值前3地位保送 + ETF前五重仓保送 → 每行业取前N（≥20成员→10，≥10→5，<10→3）≈433只 → `data/picks/cybc_pool.json`。`--history` 拉 2008 起全历史（腾讯 fqkline 640根/段倒推，16线程90s）→ `data/kline_store.json`。每月 1 日 daemon 15:30 自动重算+增量（`_publish_candidates._monthly_pool_refresh`，月度flag幂等补跑）。 |
| `backtest_dip_v3.py` | v3 全历史回测+自动拟合（用户四点反馈）：2008 起 429 只池股，483 组网格（dd60×chg20×当日跌×十字星×缩量×卖出策略S1/S2/S3）。**结论：用户三直觉全验证**——当日收跌+缩量≤0.7×5日均量+S3 智能持有（t+1冲高≥2%落袋/回本卖/否则延t+2）→ 722笔 72.6%胜率 净+1.43%/笔 15-17年里15年正收益；十字星单独不加分（缩量才是关键）；2017/2023（蓝筹结构牛）亏损。落盘 `data/dip_v3_summary.json`。 |
| `AutoQuant/autoquant/pool_source.py` | 股票池来源统一入口（2026-09-16 用户反馈"exe 回测只有146只"）：`resolve_pool('leaders'/'cybc'/'union')` → secid 统一（sh601969/sz300773），leaders=旧 hot_sector_config 146 只 / cybc=cybc_pool.json 432 只 / union=563 只并集。`backtest_selection.run_backtest(pool_source=)` + exe GUI「回测与拟合→参数评估」页新增「股票池」下拉。缺 cybc_pool.json 自动降级 leaders。 |
| `kline_store.py` | **K 线统一存储入口（2026-09-16 用户决策：删除 `smalltools/_kline_cache.json`，全链路单一数据源）**。`store_path()`/`load_store()`/`save_store()`：源码态=仓库 `data/kline_store.json`（688 只全历史 2008 起，208MB）；frozen=exe 同级 `data/`（与 `_market_db` 同模式，首次运行自动从包内种子落盘，退出不丢）。**全部 72 个曾引用 `_kline_cache.json`/`_kline_pool_hist.json` 的文件已迁移**：`_full_cycle_backtest.load_cache`（exe 桥接主线）、`_update_cache_inc`（保鲜写端）、`_cybc_pool --history`（月度池 merge 写端）、`_publish_candidates`（盘段守护）、`usecase_pipeline`/`usecase_screen`/`screen_smalltools`（DAG 选股）、`_market_db`（公共库）等。**新增数据文件统一放 `data/`，禁止再在 smalltools/ 下建缓存**。 |
| `kline_store.py` 按票分片（2026-12-12） | **`load_store_for(codes, bars, src, allow_full=False)`**：合并持仓/做T页只取自己那几只票+指数，读 `data/kline_shards/<code>.pkl`（每票 ≤350 根）+ `_meta.json`（含源文件内容指纹 `_src_sig`=size+首尾64KB sha1）→ **毫秒级 / 几 MB**（全量 `load_store()` 是 413MB JSON，26~39s + 峰值 +1.5GB）。**分片缺失/过期时默认不回退全量**（`allow_full=False`）→ 直接返回空/部分，指纹过期时仍可用旧分片（最多差一天）；`build_shards()` 全量建、`refresh_shards(store)` 增量刷新（只重写末根日期变化的票）。**⚠ 2026-12-12 血泪**：exe 旁 `data/kline_shards/` 缺失 + `except Exception: pass` 静默吞异常 → 回退全量 → 启动卡 30 秒 + RSS 1.1GB。冻结包另有一坑：`from kline import kline_clean` 在 PYZ 里因 `smalltools.kline` 双份而 ImportError（包 origin 决定子模块前缀）→ 已内联 `_local_clean_snaps()` 兜底（与 kline_clean 同式同参，随机 300 组等价性验证 0 不一致）。打包需 `build.py::_sync_kline_assets` 同步两处（`_internal/data/kline_shards` 包内播种源 + `dist/<n>/data/kline_shards` exe 旁持久位）。详见手册 §165.4 / §166。 | `python -m kline.kline_store --build-shards` |
| `probe_dip_rebound.py` | 当日候选探针 **v3**（同 v3 回测定稿口径）：核心池×主线行业×板内前3龙头×距60高≤-25%×近20日≥0×**当日收跌×缩量≤0.7** → ★v3 严格信号；v2 口径（dd≤-20 chg≥-5）作对照；输出指数环境/主线行业榜/S3 执行提示，落盘 `data/probe_dip_rebound.json`。 |
| `contract_scan.py` | 个股重大合同/负债扫描：东财公告列表→正文→金额正则（亿美元/亿元/万元归一），近90天 订单类/借款类 ÷ 总市值 → cell（订+12%/借3%）。正文按 art_code 永久缓存 `data/cache/_contract_cache.json`。已接入统一推送表格「合同/市值」列（`_publish_candidates._annotate_contracts`，盘中选股 + 收盘复盘 a/b 段共用；实仓/自定义表段不补列）。 |
| `publish_candidates.py` 统一表（2026-09-17 更新） | **推送统一表 29 列（27 cells）**：主力成本 + **基本面 6 列成组（PE静/PB/营收%/净利%/ROE%/PEG，紧跟主力成本）** + 距60日高/今日/所属ETF + 10 技术列 + 趋势图/机构股/国家队/合同市值/备注。基本面由 `_annotate_fundamentals` 在导出前统一回填：PE静/PB ← 腾讯 qt.gtimg（`_sector_quote.quotes`）；营收%/净利%/ROE% ← 东财 RPT_LICO_FN_CPD（`_board_peg_report.em_perf_map`，当日缓存 `data/_em_perf_YYYYMMDD.json`）；PEG=静态PE/营收增速%（PE≤0/增速≤0/微利>50 → —）。ETF 行与缺数据自然 —，失败整块 — 不阻塞推送。下标全部 `_TABLE_HEAD.index()` 动态取（`_I_FUND0`）。 | （随守护自动） |
| `offhour_watch.py` | **非交易时间宏观哨兵（2026-09-17 用户需求，同日口径修正）**：daemon 非交易时段（收盘后→次日08:00 / 早间 00:00→08:00 / 周末节假日全天）每小时 `run_hourly()`：权威快讯（`_daily_intel.collect_news` → `_news_watch.collect_authoritative` 美/中各 1财经+1政治+1机构）标题指纹比对上一轮只判「新增」+ 美股盘中/收盘 + 原油/黄金/人民币 + 事件库。**口径修正（同日）**：非交易时间**只采集 + 去重 + 写新闻池**（`records/_offhour_news_pool.jsonl`，`append_news_pool`/`drain_news_pool`），**不再推送、不再自动选股**（昨晚凌晨每小时推送太频繁）——`push=False` 为 daemon 默认；推送统一交给 08:00 pre8 与盘中 1h 节奏消费新闻池。MAJOR 判定仍保留（供 `--push` 手动排查）：关键词命中数 ≥3 且至少 1 条属 fed/cn/eu 区域，或量化阈值（美股≥2%/油≥4%/汇≥1%）中 ≥2 项同现。状态 `records/_offhour_state.json`（55 分钟节流、标题指纹≤240）。daemon 接入点×3：非交易日 / 早间空档 / 当日流程完毕后（`_offhour_watch_until` 内固定 push=False）。 | `python offhour_watch.py [--dry] [--force] [--push] [--drain]` |
| usecase DAG 变更（2026-09-17 用户需求批次） | ① **月内机构买入检测 + 保送订单**：新节点 `inst_buy_recent`（Kotlin `InstBuyRecentNode.kt` + Python `usecase_pipeline.py` 同口径；数据源东财 F10 十大流通股东 RPT_F10_EH_FREEHOLDERS / PageAjax sdltgd），判定=披露日≤35天 + HOLD_NUM_CHANGE>0 + 机构身份（国家队95/社保90/大基金88/公募78/险资76/QFII74/北向72 分值权重）。挂入 `inst_holding_pipeline.xml` 阶段5（n_inst_pool 全池=三周期+ETF全行业扫描+ETFtop5+实仓 → n_inst_buy → n_orders 保送链），`generate_orders` 新增 JSONObject 输入分支（scored 保送），是否买入/拦截仍由订单 node 最终操作决定（趋势门控/评分阈值/同日重复全走）；命中即 view log 红色标注（🚨 前缀，QuantFragmentBase 两处 onNodeDone 读 instBuyHits）。Python 端当日缓存 `data/_inst_buy_recent_YYYYMMDD.json`。② **最终买入上限 3→5**：`MarketAdaptiveStrategy`（OSC 3→5、BULL 4→5）+ `AutoTradePortfolioEngine.MAX_OPEN_PER_ROUND` 3→5 + ultra_short/dip_buy 各 usecase XML maxHoldings 3→5。③ **利率决议深度分析卡**：`_daily_intel.rate_cycle_card()`（历史加息案例库 + 「加一次还是继续加」路径预期规则 + 三情景规划 + 验证清单），pre8 板块情报与 pre9/offhour 情报正文自动追加（快讯命中 加息/降息/FOMC/议息 触发）。 | （随守护/APK 自动） |
| 买入上限 3→5 **补漏**（2026-09-18 用户反馈"今天还是3只"） | 09-17 改动漏了三处，全补齐：① **超短三态自适应 pipeline** `ultra_short_{oscillation,bullish,bearish}_pipeline.xml` n_orders/n_swap maxHoldings 3→5（当时只改了 ultra_short 主 usecase/pipeline XML，而震荡市实际生效的是 oscillation 版——这就是"还是3只"的根因）；② **推送统一表展示截断** `publish_candidates.py` 三处 `[:3]`→`[:5]`（DAG 当日选股段 keeps、smalltool 对照段 keep、每周期候选展示 show）；③ **参数镜像** `dag_node_params.py` 超短 2 处 3→5 并重跑 `export_dag_params.py` 回写 backtest_params.json（7 处全 5）、对照模拟 `portfolio_sim.py` MAX_OPEN 3→5。守护已重启生效；**APK 端需重新打包安装**才吃到三态 XML（Kotlin 侧 09-17 已是 5）。 | （随守护/APK 自动） |
| 盘中推送前持仓变更同步（2026-09-18 用户需求） | `_publish_candidates._do_round` 每轮盘中推送（10分钟一轮）前调用 `cloud_download.sync_holdings_if_changed()`：ListObjectsV2 轻量探测 COS 最新 `phone_*.zip` vs 本地镜像 `records/cloud/`，有新包（手机端改仓后「设置→云同步→立即上传」force 产生；注意手机默认同日只自动上传一次）即下载落镜像并对比 real_positions 新买/清仓/调仓，日志+ops_note 留痕，然后才进入本轮实仓评估/推送（先同步再分析）；skip/fail 绝不阻塞推送。ETF top5/全行业扫描 maxHoldings 本就是 10（展示级）无 3 残留。 | （随守护自动） |
| usecase DAG 变更·回测修订（2026-09-17 凌晨三批） | 用户质疑「机构增持被拦截是不是不对」→ 回测验证后**保送票跳过三重拦截**：① **`inst_buy_backtest.py`（转正）**：688 只池全历史十大流通股东机构增持披露事件（2022-01~2026-06，缓存 `data/cache/_ibr_hist_cache.json`），用生产同口径三重门控（`_trend_match_3way`/`_candle_veto_bearish`/`_idiom_buy_veto`）分组对比前向收益。结论：拦截组（n=3466，若放开）fwd10 胜率57%/均+2.2%、fwd20 胜率54%/均+3.2%，**全面优于放行组**（n=2932：55%/+1.8%、48%/+2.4%）——机构在下跌中接货后反弹概率更高。② 据此 `generate_orders`（Kotlin `instBuyCodes` 集合 + Python `inst_buy` 分支）对保送票**跳过趋势/形态/口诀三重拦截**直接生成订单（评分阈值/同日重复/仓位预算仍走，日志 🚨 标注回测依据）。③ 修「香港中央结算(代理人)」误判 bug（两端 `_ibr_holder_kind`/`holderKind`：代理人=H股登记处≠北向，直接排除）。 | `python inst_buy_backtest.py` |
| 机构保送·退出检查（2026-09-17 需求①）+ UI 文案 | 用户需求「机构加仓保送前，看看当天选股前是否已退出」→ 双端 `_ibr_check`（Python）/`InstBuyRecentNode`（Kotlin）改为**按 HOLDER_NAME 只看该机构最新一条记录**（END_DATE/NOTICE_DATE 最大）判定：机构最新报告期 < 票级最新报告期（从最新一期十大流通股东消失）→ 已退出，旧增持作废不保送（⚠ 日志标注，仅曾增持过的才提示）；最新披露 HOLD_NUM_CHANGE≤0 → 减持/持平不保送；其余走原窗口判定。实测兖矿：4 家最新期（2026-06-30）增持机构正常保送，5 家 2025 年已退出十大的公募被正确拦下。UI：`MidTermQuantFragment.PERIOD_LABELS` 中线周期选项去掉「近」字（近3日→3日 等，用户需求②）。 | （随守护/APK 自动） |

---

## 7. 数据文件（非脚本）

| 文件 | 说明 |
|------|------|
| `data/kline_store.json` | 核心股票池日K缓存（腾讯/东财抓取，2023 年起），回测脚本的数据源。 |
| `_kline_cybc.json` | 双创全池日K缓存（`cybc_cache.py`，2026-09-15 起，1707 只+3 指数，超跌反抽策略底座）。 |
| `_contract_cache.json` | 重大合同公告正文金额提取缓存（`contract_scan.py`，按 art_code 永久缓存）。 |

---

## 8. 输出文件（非脚本）

- `out_*.txt` / `err_*.txt` / `o*.txt` / `e*.txt`：各脚本 stdout/stderr 重定向结果，可随时删除。

---

## 快速上手

```bash
# 1. 先确保缓存有足够历史（长线需要 250 根）
python extend_cache.py

# 2. 四周期盈利回测（近期）
python profit_backtest.py > out_profit.txt

# 3. 一年中线/长线回溯 + 参数拟合
python year_backtest.py > out_year.txt
```

## 选股子编码 + 并排图 + 自动交易（2026-09-21）
- \stock_chart.py\  个股「日K(60日)+当天分时」并排 PNG（matplotlib，红涨绿跌，超2MB自动降dpi）
- \pick_codes.py\   选股子编码分配/解析：11/12/21…（十位=组别 1短线 2中线 3长线 4板块轮动），落盘 data/_pick_codes.json
- \pick_card.py\    选股→子编码清单卡片 + 并排图 + 微信群推送（--no-push 只出图）
- \_remote_cmd.py\   APK 指令消费：买 11 / 买 11 12 21 / 卖出 11 → _trade_gateway 下单（默认 dry_run，TRADE_LIVE=1 实盘）
- \auto_sell.py\    T+1 自动止盈止损守护：>=买入价x1.03 止盈、<=x0.95 止损（--take-profit/--stop-loss 可调；--daemon 常驻 30s）

## 模拟交易引擎（2026-09-21，参考幻方量化/聚宽的实盘贴近做法）
- \paper_sim.py\  18年样本外模拟交易：显式交易成本(佣金万2.5双边最低5元+印花税千1卖出+过户费万0.2+滑点0.1%双边)、T+1约束、日内触价成交(同日双触按止损悲观)、样本外信号(selected_*.json)
  - \--compare\  出场规则横评（固定止盈止损 / 移动止盈 / ATR止损 / 固定持有）
  - \--sweep\    参数敏感性扫描（防过拟合：好策略应在邻域稳定）
  - **实测结论**：固定+3%/-5% 为**负期望**(PF 0.61~0.97)；ATR止损2x(PF 1.49~1.65) 与 持有10日(PF 1.64~1.75) 显著更优，且跨周期一致

## 板块闸门 / 热力图 / 模拟交易（2026-09-21）
- \paper_sim.py\    模拟交易引擎（18年样本外，显式交易成本，--compare 出场规则横评，--sweep 参数扫描）
- \sector_gate.py\  板块闸门：冷板块(20日动量<+3%且资金<5亿)须连涨≥3天才放行；长线豁免；成分<3只不误杀
- \sector_heatmap.py\ 板块资金活跃度热力图（板块x日期 imshow，0轴上红=活跃/下绿=冷清；--save-flow 每日落盘真资金流）
- \pool_filters.py\ 新增 SECTOR_GATE 开关（默认关，SECTOR_GATE=1 开启板块闸门）

## 宏观复盘 / 守护任务（2026-09-21）
- \macro_oil_gold_review.py\ 油价/黄金事件复盘 → A股利好利空板块 + 趋势校验（内盘SC0/AU0 + 池内20日动量 + 东财当日/主力双源）；`--push` 推微信群；产出 `docs/油价黄金复盘.md`
- \tasks/rc_daemon.bat\ / \auto_sell_daemon.bat\ / \flow_save.bat\ 守护启动器
- 计划任务：`StockAnalysis_FlowSave`（工作日 15:10）；两个常驻守护走**启动文件夹**（onlogon 需管理员权限，实测 Access denied 后改用 Startup）

## 自动化层诊断 / 消息应答（2026-09-22）
- `msg_responder.py`  APK 消息**常驻应答器**（无 GUI，注册为 `_daemon_ctl` 的 responder 守护）：
  秒级 ACK + `agent_loop` 真 AI 分析 + 结论/过程分流 + 单实例锁。
  实测：收到消息 **6 秒**回 ACK、**26 秒**出 AI 结论且成功调用工具。
  取代了原先只在 GUI 面板里工作的 `gui/msg_consumer_tab.py`（exe 一关就无人应答）。
- `automations_ctl.py`  自动化运行库管理（`%APPDATA%\CodeBuddy CN\automations\automations.db`）：
  ```python smalltools/automations_ctl.py```            查看全部自动化状态
  ```python smalltools/automations_ctl.py --apply```    备份后暂停全部 ACTIVE（保留 automation-8 诊断）
  ```python smalltools/automations_ctl.py --restore <备份>```  从备份恢复
  - **背景**：自动化层累计 **200 次运行、0 次成功**，190/200 次耗满 90 分钟上限报 `Run timed out`，
    且**产出为零**（agent 被启动后从不结束）。18 天无一成功 → 判定运行时层面不可用。
  - 已暂停 7 个 recurring 自动化，**仅留 automation-8**（07:00 单命令鉴别诊断）。
  - 注：`automation_update` 工具不暴露 `mode`（权限模式）与 `modelId`，无法从 API 侧修复；
    这两个开关只能在 IDE 自动化界面改。详见 `docs/` 相关记录。
- ★ 修复 `AutoQuant/autoquant/agent_tools.py` 的 `get_tools_schema()`：原返回**扁平**结构，
  而兼容接口要求 **OpenAI 嵌套**结构 `{type:function,function:{...}}`，导致所有 AI 调用报
  `MissingParameter: missing tools.function` —— 即 GUI 的「AI 自动回复」**从未真正工作过**。
  同时新增 4 个执行类工具（7→11）：run_pc_task / trade_order / query_account / push_notify。

## 定时通道迁出自动化层（2026-09-22）
- `premkt_brief.py`  早盘策略简报（**可复用**）：宏观哨兵 + WTI 日线 + 隔夜美股 → 规则式利好/利空映射
  → 微信推送 + 归档 `docs/premkt/<日期>.md`。`--dry` 只生成不推送，`--no-archive` 不归档。
  （取代原先手工写死的 `data/_premkt_brief_<日期>.md`，那样计划任务无法复用）
- `tasks\premkt_brief.bat` / `tasks\weekly_refit.bat`  计划任务包装（照 `tasks\flow_save.bat` 写法）
- **Windows 计划任务（已实测 Last Result=0）**：
  - `StockAnalysis_PremktBrief`  工作日 08:00  → `tasks\premkt_brief.bat`
  - `StockAnalysis_WeeklyRefit`  每周一 16:00  → `tasks\weekly_refit.bat`
    ★ **修复**：原任务定义是坏的 —— `<Command>` 为空串 `""`、整条命令塞进 `<Arguments>`，
      导致 `Last Result = -2147024809`（0x80070057 参数错误），**从未真正执行过**。
      2026-09-22 用 `/F` 重建为调用 bat，实测通过。
  - 为什么迁出自动化：IDE 自动化层累计 200 次运行 **0 次成功**（含"只执行 1 条命令"的最小
    诊断任务也耗满 90 分钟上限），运行时在本机无法完成任何 run；计划任务不依赖 IDE、无审批弹窗。

## 守护心跳修正（2026-09-22）
- `bridge_daemon.py`  补 600 秒周期心跳（`[bridge][心跳] 监管中 · datasvc=UP relay=UP`）。
  该守护是**监管进程**，原先只在子进程崩溃/重启时写日志 → 手机端不轮询时长时间无输出，
  被 `daemon_ctl.py status` 按日志心跳**误判为 stale**（实测进程健康）。
- `msg_responder.py`  同样补 600 秒心跳（`[心跳] 运行中 · 连续空转 n 次`）。
- ⚠️ 遗留：`holdings_flow_daemon.py` 仍会在"静默无触发"时被判 stale（同类误报），待同样处理。

## 选股成败统一判定（2026-10-12 新增）
- `pick_eval.py`  **选股成败唯一判定源**（用户指令：无论短线/中线/长线/ETF，入选后 5 交易日内
  最高价未触及「买入价×(1+0.1%费)」即判 `选股失败`）。`PICK_FEE_RATE=0.001`。
  - `pick_failure(cache, code, asof, entry)` / `reached_breakeven(snaps, idx, entry, n=5, fee)`。
  - **apk/exe/smalltool 共用同一口径**：Python 调 `from _pick_eval import ...`；APK 调
    `com.chin.stockanalysis.strategy.backtest.PickEval`。已接入 `pick_history.py`(good/bad 账本)、
    `pick_archive.py`、`apk_picks.py`(reached5)、`bt_2020.py`(维持口径阈值 2%→0.1%)、
    `maintain_caliber.py`(双档阈值对齐)；APK 接入 `PipelineBacktestEngine`/`SimulatedPickEngine`/
    `FullCycleBacktestEngine`(均报告「5日未保本」失败率)。

## Agent 打分统一接口 + LLM/无LLM 回测（2026-10-12 新增）
- **统一接口（PC/APK 同名）**：两端都把「候选喂给 Agent pipeline 排分、再按分数生成订单」。
  - APK：`com.chin.stockanalysis.agent.pipeline.AgentScoreLayer.scoreBatch(context, candidates) -> Map<code, score>`（包装 `Agent2ScoreBridge`）。
  - PC：`smalltools/ai/agent_score_layer.py::score_batch(theme, candidates) -> Dict[code, score]`（包装 `enrich_candidates`）。
  - 旧 `hook_enrich`（PC）/ `Agent2ScoreBridge.scoreBatch`（APK）保留为底层实现；命名分歧已消除。
  - **PC（真实下单，优先级最高）**：`usecase_pipeline.py::_generate_orders`（底层 `QmtGateway` 接券商）在订单循环前把候选 DAG 复合分(sc) 与 Agent 分(total, enrich_candidates 题材5维=深度/专家multi-agent) 批次内归一化后按 `AGENT_ORDER_BLEND`（默认0.25）合并重排，再进闸门生成订单（max_hold 截断即取 Agent 高分票）。
    - 闸门：`AGENT_ORDER_SCORE=on`(默认,重排)/`report`(仅标注)/`off`(关闭)；`AGENT_ORDER_TOPK`(默认20,限LLM候选数)；`AGENT_SCORE_LLM`(默认auto,无key回退heuristic)；`enrich_candidates` 自带3日缓存。
  - **APK（仅模拟）**：`QuantTradingPipeline` 在 `finalCandidates` 排序处把 Agent 分(0-100)归一化后按 `agentBlend=0.25` 并入 `compositeScore` 重排再生成模拟订单；LLM 超时/不可用优雅退回纯 DAG 排序。
  - **深度/专家智能体统一**：PC `enrich_candidates` 本就是「5 个维度专家 agent」打分（卖水人/隐形冠军/BOM/产能/业绩/控盘时机），即深度/专家 multi-agent 本体；APK `AgentScoreLayer.scoreBatch`（卖水人单分）为模拟端实现，结构上可被同一深度/专家 pipeline 替换（待办）。
  - **统一 XML pipeline（2026-10-13）**：三档 Agent 打分建模为 XML，与选股 pipeline 同目录 `usecases/`，exe/apk/smalltool 三端同读（单一事实源）：
    - `agent_score_expert_pipeline.xml`(mode=expert) / `agent_score_deep_pipeline.xml`(mode=deep) / `agent_score_agent_pipeline.xml`(mode=agent)
    - 节点 module=`agent_score`：Python 端 `usecase_pipeline._agent_score`（底层 enrich_candidates）、Kotlin 端 `AgentScoreNode`（已注册 NodeRegistry，BUILD SUCCESSFUL）；两端同签名同语义。
    - mode 语义：expert=6 维度专家打分加权 0-10（默认）；deep=同 6 维度深度推理(更强证据链)；agent=单次整体 LLM 0-100 归一化（便宜，1 次调用/票）。
    - PC `_generate_orders` 真实下单前按 `AGENT_ORDER_MODE`（默认 expert）调 enrich_candidates 重排；切换档位改 env 或对应 XML 的 mode 即可。
- `agent_score_backtest.py`  **回测 有LLM/无LLM 选股效果差异**：`--theme/--codes/--asof/--topk/--fwd`，分别用 `use_llm=true/false` 打 Agent 分取 top-K，对比前向胜率与 5 日保本失败率。用法见文件头。

## 实盘选股归档（2026-09-25 新增）
- `pick_archive.py`  把**每天真正选了什么票**完整落盘，供复盘。
  背景（实测缺口）：`records/selected_YYYY-MM.json` 是 walk-forward **回溯**产出，不是实盘；
  实盘只落在 `data/selection_records/engine_live/pick_ledger.jsonl`，且入选价 `picks[].close` 约 70% 为 null、
  实盘 picks **从未进入** `data/selection_records/engine_live/pick_history_ledger.jsonl` 台账。
  子命令：
  - `sync`  实盘 picks 补入选价 + 算 T+5 + 写台账（`src="live_pick"` 与回溯 `src="auto"` 区分），
    去重键 (date, code, period)，幂等；同步生成 `data/pick_history/daily/YYYY-MM-DD.json` 快照。
  - `fill`  只把缺失的入选价回填进 `pick_ledger.jsonl`（实测补齐 332 处）。
  - `logs`  守护日志按日**增量**归档到 `data/logs/YYYY-MM-DD/`（偏移记在 `data/logs/_offset.json`）。
  - `show --days N`  最近 N 天实盘选股 + 入选价 + T+5% + 判定 + 当日胜率/均值。
  数据源：kline_store（key 形如 sh600188）优先，池外票走腾讯 qfq 日线兜底。
  实测：448 条实盘入库，已到期 286 条 → **胜率 41%、均值 +0.51%**（与"低胜率正期望"口径一致）。
- ⚠️ 已知：百润股份 002568 / 宁波银行 002142 不在 688 只 kline_store 池内，靠腾讯兜底取数。

## APK 选股同步 + 做T 体系（2026-09-25 新增）

**背景**：手机端 `CloudSyncManager.buildDataPackage()` 早已上传 `strategy_trade_orders` /
`t_trade_records` / `t_trade_recommendations` 三张表，但 PC 侧此前**零消费**（只在
`cloud_download.TABLE_KEYS` 里列了个名字）→「手机选出来的票」永远进不了 PC 复盘。
与 `pick_archive.py`（PC 守护实盘选股）互补：一个管手机选的，一个管 PC 选的。

- `apk_picks.py`  APK 选股/做T记录 → PC 台账。
`ambush_rank.py`  **雷达 TOP5 聚合打分（2026-11-05）**：抄底(dip_rebound_pick.json)/ETF持仓低位(etf_holdings.json pos60<=-25)/高息(dividend_watch.json S/A 或入场区)/ETF低吸(etf_live_picks.json) 四路去重合并 → 统一打分（基础 50，加分规则集中在 score_of()，多路共振每路 +8）→ Top5 → data/picks/ambush_top5.json。**纯展示层排序，不改任何选股链**；技术指标(6信号x20分)是单票工具、不做全池扫描，故不并入排行。
- `ambush_rank.py --upload`：PUT 到 COS stockanalysis/quant/ambush_top5.json → 手机「远程 → 下载 → 雷达TOP5」落 filesDir/ambush_top5.json → 策略页「雷达」首屏展示（PC GUI「雷达」页读同一份文件，同口径）。
  镜像 `records/cloud/phone_*/data.json` → 增量归档 `data/apk_picks/{orders,t_trades,t_recs}.jsonl`
  （按 DEDUP_KEYS 去重，幂等），复盘时回填 T+1/3/5 收益（池外票走 `_Bars` 新浪兜底）。
  已挂进 `cloud_download.sync_holdings_if_changed()`：每轮新包下载后自动归档。
  子命令：`sync` / `picks --days N` / `ttrades` / `recs` / `stat`。
  实测：首次归档 72 条选股（含用户说的宁波银行 sz002142）+ 7 条做T推荐。

- `t_range.py`  做T **次日交易范围预测** + 早盘情绪修正（补齐用户需求
  「前一日预测范围，次日按大盘高开低开和情绪决定」）。
  `predict_range()` 用近 20 日真实振幅中位数 + 振幅上行占比，非对称分配高低点（无未来函数）；
  `mood_of()` 把 大盘缺口/板块涨跌/涨跌家数比 归成 PANIC→EUPHORIA 五档，
  `apply_mood()` 做重心平移 + 宽度缩放；方向交 `_t_decision.decide()` 定。
  分档：低吸档落区间下半部、高抛档落上半部（互不重叠）。`--save` 落 `data/t_plans/YYYY-MM-DD.json`。

- `t/t_ledger.py`  做T **买卖点台账 + XY 点状态图**。
  `record/list/pairs/plot` 子命令。图：X=交易日 Y=价格，▲红买点 ▼绿卖点（点大小∝数量），
  黄虚线连配对（标差价%），灰带=当日最高~最低（看买卖点落在日内什么位置），
  蓝虚线=T-1 预测区间（读 `data/t_plans`）。`--with-apk` 可并上 APK 做T记录。
  落 `data/t_ledger/trades.jsonl` + `data/review_tables/t_chart_<code>_<ts>.png`。

- `t_trade_usecase.py`  **PC 端做T定性引擎（2026-10-07 新增，与 APK 同一份 `t_trade_pipeline.xml`）**。
  把 APK `TTradePipelineNodes.kt` 的 `t_inst_intent` / `t_signal_synthesize` 移植到 Python，
  并补齐 APK 做T链里**实际空转**的 `candle_pattern` / `news_strength` / `news_guard`
  （APK 因 `t_hold` 输出 `THoldingsData` 不匹配 `MergedSignalPool`，三节点从不调用 detector）。
  合成口径与 APK 逐条对齐：基准 50 分 + 8 项加减（机构意图 +20/-30/-15、K线形态 +15/-10、
  外盘 +10/-5/-15、新闻 +5 或黑名单 -20、技术 +10/-10、日内(PC 无分时记 0)、大盘 -10、时段系数），
  confidence = score/100 乘时段系数，`minConfidence=0.3`，priority HIGH>=0.7 / MEDIUM>=0.5 / LOW。
  双入口：`run_t_trade()` 直算、`run_t_trade_dag()` 走 `UseCaseRunner('t_trade')`
  （已实测两模式 13 只逐票形态与分数完全一致）。
  注意双端执行器差异：`UseCaseRunner.run()` 会用节点**返回值**覆盖 `ctx.stage[node_id]`，
  故 PC 节点必须返回要 stage 的值；APK 是节点自写 stageOutput、执行器不覆盖，
  所以不能照抄 APK 的 `return input`（曾因此导致 K线形态列恒为空）。
  非做T链（选股主线）自动回退 `_passthrough`，主线行为不变。
  推送节奏：盘中随选股轮（节流 60 分钟 + 建议变化才推）/ 15:20 收盘必推次日计划 / 非交易日 20:00 一次。
  落 `data/t_trade_recommendations.json`。
- `macro_futures.py`  **期货与库存速览**（2026-09-08 建，2026-10-07 扩品种）。
  数据源：新浪国内期货主连 `hq.sinajs.cn/list=nf_XXX0`（需 Referer）。
  2026-10-07 扩展：`UNIVERSE` 由 7 个品种扩到 **31 个**（沪铜/铝/锌/镍/锡/金/银、螺纹/热卷/铁矿/焦炭/焦煤/动力煤、
  原油/燃油/沥青、PTA/甲醇/乙二醇/聚丙烯/塑料/橡胶/PVC、棕榈油/菜油/豆粕/豆油/豆一/玉米/白糖/棉花/鸡蛋），实测可取到 31 个。
  新增 `futures_snapshot(ttl=300)` 结构化快照（**给程序消费**，带缓存），与 `render_futures()`（给人看的文本行）分离。
  库存 / 消息面线索在 `data/macro_topics.json`（人工维护：主题 → evidence / 日期 / A股映射）。
  `python macro_futures.py`。

- `commodity_chain.py`  **商品链：期货 / 库存 → A股板块（2026-10-07 新增）**。
  板块关键词 → 期货品种映射（煤炭 → 动力煤/焦煤/焦炭；铜/铝/锌/镍/锡 → 对应金属；石油/化工/钢铁/农业…）。
  `chain_boost()` 给相关期货等权均值，`t_adjust(signal_type, ...)` 给做T加减分（正T望涨、反T望跌）。
  阈值：绝对值 < 0.8% 不计，0.8~2 → 正负 3，2~4 → 正负 6，>4 → 正负 8；**只加减分，不硬否决**。
  已接入：做T合成、情报板块判定（即选股链路）。`python commodity_chain.py`。

- `hk_sectors.py`  **港股各板块涨跌 → A股影响（2026-10-07 新增）**。
  背景：此前盘前情报只参考美股 + 韩国股市，**漏了港股**。东财 `push2delay` 本机实测 ConnectionError、
  新浪无恒生科技（`int_hstech` 空），故改用**腾讯 `qt.gtimg.cn/q=hkXXXXX` 的港股权重股等权聚合**
  代表 9 个板块（科技互联网 / 半导体 / 金融 / 汽车 / 医药 / 能源资源 / 消费 / 地产 / 电讯公用）→ 映射到 A股板块。
  港股与 A股同源（南向资金 / 中概 / AH 同标的），指示性通常强于美股。
  `hk_sector_snapshot()` / `hk_boost()` / `hk_t_adjust()` / `render_lines()`。
  已接入：做T合成、09:00 亚太情报正文、情报板块判定（即选股链路）。`python hk_sectors.py`。
## 控盘识别与主力画像 + 前向回测（2026-10-01 新增）

**背景**：用户提供 `如何识别高控盘.txt` + 4 张 K 线截图（花博财经），要求识别「高控盘(单主力) /
机构票 / 游资 / 多主力纠缠」并据此分操作，且能回溯拟合提胜率盈亏比。详见 `docs/选股思路/如何识别高控盘.md`。

- `control_identify.py`  控盘性质分类（据 txt）：小盘<150亿 + 控盘度(0~6)→ 高控盘(单主力)；
  市值>=1000亿 → 机构票(多资金分散)；小市+高换手/涨停/宽振幅 → 游资主导；高换手对峙+套牢重 →
  多主力博弈(非控盘)。输出 `data/control_identify.jsonl`。`--small` 扫全小盘猎高控盘。
  注：其 score_delta(高控盘+3/游资-2/机构票+1) 已被回测证伪（见下），主链未提权故影响~0。
- `control_chart.py`   高控盘态对比图（K线+主力成本线+控盘度标注）→ `data/control_charts/<code>.png`。
- `main_force.py`      主力行为分阶段 BUILD/PULL/WASH/DUMP（量价+筹码+资金流，带 conf）。
- `main_force_profile.py`  合成每票主力画像 → `data/main_force_profile.jsonl`（供 profile_adjust）。
- `control_backtest.py`  **【前向回测·本次新增】** 无未来函数：逐历史交易日 t 只用 snaps[t-119..t]
  复刻 classify + MF.detect，取前向 5/10/20/60 日收益 + 前向20日平均振幅，按 标签x阶段x价位 聚合。
  用法 `python control_backtest.py --start 2021-01-01 --step 5`；结果 `data/stats/control_backtest.json`。
  结论：高控盘无前向超额（2022-24 连续三年均5负）、游资最稳（2021-2026 六年均5全正）、机构票最弱、
  多主力博弈低胜率->回避；高控盘价值在振幅(做T)非方向。据此已校正 `classify_mainforce_phase` 文案。

## 控盘形态量化 + 失败剔除（2026-10-01 新增）

- `morph_chart.py`  **【形态量化+画线·本次新增】** 把图片 4 种主观形态(硬吃货/边吃边洗/趁清淡进攻/出货尾声)量化为 OHLC+量 特征(不硬编码)；`--rule` 全池扫描交叉统计 形态x控盘标签x前向收益(落 data/morph_raw.jsonl)；`--label X --out D` 渲染该标签各形态代表日K蜡烛图(已出 18 张在 data/morph/)。关键结论：硬吃货=胜率最低(43%)但振幅最高(6.2%)忌追高；边吃边洗+高控盘=均20最高(7.52)好做T形态；机构票全形态最弱。
- `failure_mine.py`  **【失败挖掘·本次新增】** 读 data/morph_raw.jsonl，挖 f20<-2 失败窗口(占43.8%)，验证剔除规则。结论：失败不可由 振幅/量比/价位 通用阈值区分(中位数几乎无差)；唯一稳健剔除=机构票标签(剩余均60 5.54→6.14)；amp20>=8/pos60<=-15 类剔除反而损害(砍掉游资+低位alpha)；胜率近随机不可靠剔除提升，须靠赔率纪律。


## 日内形态 + 拦截隔离（2026-10-25 新增）

- intraday_pull_backtest.py  **【统计·本次新增】** 日内「低点被拉高 vs 一路拉低」超跌反弹概率回溯。
  --rp 切收盘位置分桶。全池 2015 起 173 万交易日快照 / 52 万超跌事件，落 data/stats/intraday_pull_stats.json。
  结论：PULL_BACK(rp>=0.6) 当日 T0 均 +6.22%（深跌 +9.19%）但次日收阳仅 48%；SELL_OFF(rp<=0.33) 当日
  几乎无反弹但次日收阳 52.9%（深跌 53.1%）、盈亏比 0.93 -> 只做隔日小仓。详见 docs/量化统计与算法手册.md §7。
- gate_isolation_intraday.py  **【回测·本次新增】** 检验 generate_orders 的「趋势=下跌直接拦截」是否拦错：
  2019 起全池 65,991 个「下跌+超跌」事件分形态对比前向收益。结论：被拦组 fwd 均值全正（在丢好票），
  最优被误杀 = SELL_OFF + pos60<=-35（fwd5 +3.60%/胜率 57.2%），唯一该拦 = PULL_BACK + (-35~-20)（fwd5 -0.01%/46.8%）。
  据此 generate_orders 加 intradayGate（off/report/on，默认 report）。详见手册 §8。

## 架构地图生成器（2026-10-25 新增）

- `arch_map.py`  **【文档生成·本次新增】** 扫描 `app/src/main/assets/usecases/*.xml` + Kotlin + `AutoQuant/**/*.py`，
  生成 `.codebuddy/skills/stock-arch-map/reference/` 下的 `PIPELINES.md`（usecase 入口表 / pipeline 节点边数 / 被哪些 usecase 引用 / 未引用标记）
  与 `UI_MAP.md`（APK 的 UseCaseLoader.run 调用点 / exe 复用的 smalltools 模块）。
  兼容 XML 双方言：大写 `<Node>`+`<Link>` 与小写 `<nodes><node>`+`<linkList><link from= to=>`；
  `0（运行时注入）` = 该 pipeline 节点由 UseCaseLoader/NodeRegistry 运行时注入（如 strategy_screening），非畸形。
  改 XML / 新增 usecase / 新增 exe Tab 后重跑即可刷新文档。
  用法 `python arch_map.py`（写盘并打印 CHANGED/same）/ `python arch_map.py --check`（只比对不写盘，CI 自检）。

## 行情库补票（2026-10-25 新增）

- `_kline_add_codes.py`  **【数据·本次新增】** 把指定代码补进统一行情库 `data/kline_store.json`（只增不删，merge 同日覆盖）。
  背景：kline_store 是全样本宇宙，历史只覆盖 714 只 → 用户点名关注的热门票（如 影石创新 sh688775 / 税友股份 sh603171）
  不在库里时**算法从宇宙层就不可能选到**。已补：sh688775（333根，2025-06 上市全历史）、sh603171（1288根，2021-06 起），
  库变 716 只；同时用 `kline_universe.py` 刷新了 APK 宇宙清单 `data/kline_universe.txt`。
  用法 `python _kline_add_codes.py 688775 603171` / `--file codes.txt` / `--dry-run`；内部 `fetch_one_qfq` 自动翻页补全历史（单源约 640 根上限）。

## 热点关注清单（2026-10-25 新增）

- `hot_focus.py`  **【用户口述热点落库】** 把「用户在对话里点名的近期热点」（题材/个股）写进 `data/hot_focus.json`，
  按 `until` 自动到期失效。解决长期问题：选股链只读 kline_store + 板块动量 + 事件库，**口述热点没有任何落库通道**
  → 物理AI/SoC/端侧AI 这类重点永远进不了候选。
  已录入（2026-10-25）：sh688775 影石创新 / sh603171 税友股份 / sz300378 鼎捷数智，题材「物理AI/SoC/端侧AI·AI应用」，至 2026-12-31。
  列表里 `in_kline_store` 字段标注该票是否已在统一行情库（不在就先 `_kline_add_codes.py` 补票，否则算法永远看不到）。
  用法 `python hot_focus.py list` / `add 688775 603171 --theme X --until 2026-12-31` / `expire`。
  注：目前是「关注清单 + APK 自选入口」，尚未并入三周期候选池（避免污染防守高息分支）；接入需单独确认。

## 涨停 / 大盘连跌 / 九转 统计三件套（2026-10-25 新增）

- `limit_up_followup.py`  **【统计】** 涨停后 5 个工作日是否还有更高价（ex/dd/r5 三指标），按板块/年份/连板/四指数当日与5日分层。
  实测 8,544 事件（2015-2026，719 只池）：有更高价 **93.9%**、最高价均值 +12.99%，但回撤中位 -5.99%、T+5 中位仅 +0.43%/收涨 51.5%。
  落 `data/limit_up_followup.json`。用法 `python limit_up_followup.py --start 2015-01-01`。
- `index_crash_streak_stats.py`  **【统计】** 指数连续大跌（单日 ≤ -drop，默认 -1.5%）后次日/3日/5日反弹概率，按连跌天数与 MA20/MA60 分层；
  `--broker` 额外验证「大跌先拉证券」（券商ETF sh512880 vs 上证）。
  实测合并 1,845 事件（连跌2/3/4档合计 2,248 观察点）：次日收涨 54.5%/57.8%/56.9%，次日盘中触及 86.9%/92.0%/86.2%；
  唯一正期望=连跌第2天（T+3 59.3%/+0.57%）；「先拉证券」次日超额 0.00% 不成立。落 `data/index_crash_streak.json`。
- `nine_turn_market_bt.py`  **【统计】** 九转（TD9）/ 8连跌+红十字星 × 大盘条件（当日涨跌档/5日/MA20/指数连跌/指数TD）→ 个股短线 T+1/3/5 正确率；
  `--combo` 输出 TD9 联合档。实测 TD9 n=10,387：基础 T+5 53.1%/+1.14%；**MA20 上方 44.6%/-0.41%（负期望）**；
  MA20下+指数TD≥7 → 59.1%；MA20下+当日跌1~2% → +2.79%/盈亏比1.78；跌>2% 盈亏比仅 0.75。
  「8连跌+红十字星」伪信号（n=48，T+1 45.8%）。落 `data/stats/nine_turn_market_bt.json`。
- `nine_turn.py`  **【信号库/Pipeline】** 九转抄底信号源 + `market_gate()` 大盘闸（MA20 下方 + 当日跌幅 > -3.5%），
  供 `nine_turn_scan` DAG 节点（usecase id=`nine_turn`）与 CLI 复用。CLI `python nine_turn.py --asof 2026-10-23 [--gate]`。
  结论已沉淀 `docs/经验笔记.md` 五/六/七节 + `docs/量化统计与算法手册.md` §10/§11。
- `dividend_cycle_bt.py`  **【回测/高股息】** 高股息周期股「低位埋伏 + 做T」回测（2026-10-26，落地 PDF《高股息周期股埋伏策略》）。
  池 = PDF 白名单 8 只（神华/陕煤/兖矿/中煤/海油/中石油/中石化/长电；宝钢、海螺缺数据）。
  口径：2015 起（kline_store 未复权，2008~2014 除权假跳空多）+ 跳空异常日过滤（< -25% / > +40%）+ 中位数统计（均值/累计易被极端笔拉飞）。
  实测：距 52 周高 ≤-40% 时 60 日胜率 77.9%、250 日 +75.4%（84.3%）；pos60≤0.20 时 250 日 +38.5%。
  最优交易 = 入场 `pos60≤0.45 且 距52周高≤-25%`、出场 `pos60≥0.85` → 中位 +11.49% / 胜率 82.9% / 62 日；
  出场降到 `≥0.65` → 38 日 / +8.78%（单利年化 58.35% > 46.68%，**周转率比长持更赚**）。
  **埋伏段做T是负贡献**（均线偏离 -0.24%~-1.03%，位置型 T 约 0）→ 底仓不动吃趋势，pos60≥0.8 才分批减、≤0.4 再接回。
  `--now` 看当前是否在埋伏区 / `--since` 改起点 / `--md` 落文档。结论表：`docs/选股思路/高股息周期股低位埋伏回测.md`。
- `dividend_watch.py`  **【扫描/Pipeline/PC→APK】** 高股息周期股埋伏每日扫描（2026-10-27）。
  池 = 银行/煤炭/石油/钢铁/电力/高速/港口/建材/化工 + 消费高股息（56 只）；分红=东财 datacenter（12h 缓存）+ 现价=腾讯 + 位置=kline_store
  → score/等级 S·A·B/建议买入金额/预期收益/做T提示。落盘 `data/picks/dividend_watch.json`（实测池56→命中24，取 Top20）。
  **执行路径 = DAG**：`usecases/dividend_watch_pipeline.xml`（dw_scan→dw_output）由 `run_dag()` 跑，
  `python dividend_watch.py --dag` 或 `run_daily()`；DAG 挂掉自动回退直接 `scan()`。
  **PC→APK**：`upload()` PUT 到 COS `stockanalysis/quant/dividend_watch.json`（`--upload`），
  手机「📊 量化选股 → 股息」页「☁ 拉取」（`CloudSyncManager.downloadDividend`）。
  **已挂 15:20 复盘成功分支**（`publish_candidates.py`）：`run_daily(upload_file=True)`，失败不阻塞。
  原先缺的同步/自动/孤儿三处 2026-10-27 已补齐。另有 `--auto-buy`（S/A 级生成模拟盘任务）/`--install-task`（08:10 计划任务）。

## 复盘结果打包 PC→APK（2026-10-27 新增）

- `review_bundle.py` **【PC→APK 通道】** exe「📝 复盘」页 5 个按钮的结果原先只落 `data/review_tables/*.png`，
  手机看不到。本脚本逐个调 `review_tools.py <cmd>`（pick/signal/holdings/fedhike/ambush，同一份实现），
  解析其 `__JSON__` 输出 → 合并写 `data/stats/review_latest.json`（items.header/rows/note/png/generated_at）
  → `--upload` PUT 到 COS `stockanalysis/quant/review_latest.json`。
  手机端：**复盘页已于 2026-11-08 删除**（`ReviewFragment` / `CloudSyncManager.downloadReview` / 远程面板下载行一并清理）；本脚本产物现仅供 PC / exe 复盘页使用。
  用法 `python review_bundle.py [--keys pick,holdings] [--days 5] [--with-ambush] [--upload] [--only-upload]`。
  实测：fedhike 4.7s/22 行、holdings 27.1s/7 行×18 列。
  **已挂自动（2026-10-27）**：`publish_candidates.py` 15:20 复盘推送成功分支末尾自动 `build(DEFAULT_KEYS)` + `upload()`，
  约 3 分钟、失败不阻塞后续（15:25 K线增量照常）。云端未配置时只生成不上传 —— `upload()` 改用 `cos_utils.configured()`
  预判，避免 `require_config()` 的 `sys.exit(2)` 把守护进程打死（SystemExit 不被 except Exception 捕获）。
  日志关键字：`✓ 复盘包已上传 COS`。

## 板块代理过滤隔离审计（2026-10-27 新增）

- `sector_filter_audit.py` **【隔离回测】** 验证 `_pool_filters.SECTOR_FILTER`（行业近20日均涨 < -3% → 整行业拒绝）
  到底有益还是有害。近 120 交易日、前向 5 日、721 只池，两种映射口径对比：
  · 名字猜桶（现状 `sector_of` 按名称关键词）：「其他」兜底桶 **545/721 = 75.6%**，
    被拒组 n=22713 均 **+0.69%**/胜率 50.3% vs 放行组 n=58976 均 **-0.79%**/40.7% → **完全反向**；
  · 真实行业（取 `data/market_snapshot.json` 的 industry，覆盖 700/721）：被拒 -0.22%/45.2% vs 放行 -0.49%/42.2%
    → 仍**无正贡献**。结论：该过滤器要**关掉或重设计**（只修映射只把伤害从 -1.48pp 缩到 -0.27pp）。
- `probe_last_week_funnel.py` **【节点漏斗探针】** 对指定 5 个交易日逐日跑 common + short_term_period，
  打印每日订单 + 全节点输出计数 + 目标票「最深到达节点」，用来定位某段行情选股链在哪一刀砍光。
  上周（2026-10-19~23）实测：三花智控/拓普集团/鸣志电器 止于 `n_pool_filter`（被「其他」桶拦），
  放宽 `SECTOR_THRESHOLD=-99` 后 n_cand 6→231、目标票可走到 `n_d5gate`；再放开 `MAIN_BOARD_ONLY=0`
  则 n_cand=713，但 `n_smart:99→2`，且 `n_d5gate` 因 `sourceNode=n_finance` 返回 None 而**静默回退吃 n_smart**，
  最终 `n_ai` 只见 2 只、`n_orders=0`。相关开关（`MAIN_BOARD_ONLY` / `SECTOR_THRESHOLD` / `SECTOR_GATE`）见 `pool_filters.py` 头部注释。

## 每日自动化流水线（2026-11-07 已删除）

- 用户口径：与 15:11 收盘总结 / 持仓综合日报内容重叠，「免得一堆垃圾」→ **整条链路删除**。
  已移除 ① 脚本 `smalltools/_daily_auto_pipeline.py`；② Windows 计划任务 `StockAnalysis_DailyAuto`
  （原周一~周五 15:35 全量重跑四周期选股，白跑 40s+）；③ 历史产物 `data/reports/daily_auto_*.md`（11 个）。
- **保留且不要顺手删**：`quad_refresh.py`（工作台「⟳ 四周期刷新」=`strategy_list_tab.py` 仍调用，
  产物 `data/quad_refresh/<asof>.json` 供 GUI 消费）、`pick_ledger.jsonl`、
  `_t_range.build_plan`（`_publish_candidates._t_plan_push` 做T计划主链仍用它）。
- `RemoteControlPanel.kt` 里 `daily_auto` 只是精选页过滤非股票行的关键字，保留无害。
- 历史踩坑存档（防止以后重接）：`new_job()` 默认 `enabled=False`；`autoquant.paths.app_path()`
  源码模式根 = `AutoQuant/`，而 exe 读 exe 同级 `AutoQuant/dist/data/auto_jobs.json`；
  `_control_identify.classify` 需 `(code, store, snap, inst)` 四参。


---

## 2026-10-27 新增/变更（ETF 低吸收紧 + 基金 Top3 + 复盘历史 + 手机自算股息）

- **_etf_fund_stat.py（新）**：ETF 低吸信号准确率 + 基金选股策略对比。
  python smalltools/_etf_fund_stat.py --extra --doc
  · A 段：dip_buy v0.3 信号分档（强/弱/观察 + score 桶）的 fwd5/10/20 与「规则交易」胜率；
    --extra 并入 data/etf_holdings.json 的 22 只行业 ETF（缓存 data/picks/etf_stat_pool.json）。
  · 出场扫描：tp∈{2,3,4,6}% × sl∈{-2,-3,-4,-6}%。
  · B 段：Top5全换 / Top3全换 / Top3+滞回 三策略的累计·年化·回撤·换手。
  **结论（36 只 ETF / 131 信号 / 2018~2026）**：
  ① 原出场 +2%/-6% 胜率 68.3% 但均值 **-0.53%**（赔率 1:3 负期望）→ 改 +6%/-3% 后
     胜率 40.0%、均值 **+0.60%**（全信号由 -0.50% 转 +0.19%）；
  ② 观察档(原 -8/45) 与强信号几乎无差异 → 已收紧到 -15/40 且只留 3 强 + 5 观察；
  ③ 基金 Top3 集中度更高：Top5全换 累计89.5%/回撤-43%、Top3全换 50.7%/-52%、
     **Top3+滞回 79.3%/换手446（比全换少66次）** → 滞回有效但仍不如 5 只分散。
- **review_bundle.py（改）**：新增近 10 天历史包 data/stats/review_history.json
  （按日归档 data/review_history/YYYY-MM-DD.json），--upload 一并上传
  stockanalysis/quant/review_history.json；--no-history 可只传 latest。
- **dividend_watch.py（改）**：新增 pull_apk()，取手机「💰 股息 → ☁ 云同步」上传的
  stockanalysis/quant/dividend_apk.json（落 data/_dividend_watch_apk.json）。


---

## 2026-10-28 新增（持仓后操盘 + 落单滞回）

- **dividend_hold.py（新）**：持仓分红操盘卡 —— 回答「选出来之后怎么把钱拿到手」。
  python smalltools/dividend/dividend_hold.py [--code 600188] [--weak] [--upload] [--json]
  · 分红日程：东财 RPT_SHAREBONUS_DET 的**未来**除权日 + 每股派息 → 按持仓股数算税前/税后到手；
  · 红利税差别化：持股 <1月 20% / 1月~1年 10% / ≥1年 0（买入日取 holdings.buy_date，缺失则从 note 里的日期近似）；
  · 除权参考价 = 现价 − 派息 → 那天账面跌是机械除权，别当破位砍；
  · 填权概率引用 docs/分红填权贴权统计.md（全样本 43.2/44.6/45.0%，弱市 48.4/51.6/60.6%）；
  · 做T摊薄：近20日振幅中位数 → 单次 T 降本金额 + 「摊到成本价约需几次 T」。
  --upload 传 COS stockanalysis/quant/dividend_hold.json，手机「💰 股息 → 🧧 分红操盘」读。
- **usecase_pipeline.generate_orders（改）**：新增 TopK+buffer 滞回 _hold_aware_trim
  （新 param：holdAware(默认 true) / holdBuffer(默认 maxHoldings*2) / swapMargin(默认15分) / minHoldDays(默认5)）。
  已持仓票留在候选前 buffer 名内就保留；满仓时新票须超出最弱持仓 swapMargin 分才换；掉出 buffer 只提示不自动卖。
- **APK 新增「🧪 因子」页（mode 11，FactorInsightFragment）**：单票 12 因子当前值 + 近250日分位
  （动量5/20/60、反转20、波动20、量比5/20、RSI6、MA20乖离、距60/250日高、振幅20、换手均值），
  离线可算。PC 端「🧪 因子」才是 158 因子 IC/ICIR + LGBM（手机算不动）。
- **auction.py（新）**：集合竞价 L1 因子 —— 只用 Level-1 就能算的两件事。
  `python smalltools/screen/auction.py [--live] [--bt] [--probe] [--record] [--codes 600188,002142] [--json]`
  · `gap% = 今开/昨收−1`（09:25 撮合价）：**历史可回算**，`--bt` 全池分桶（33.4 万采样，基准=开盘价买入）：
    低开越多越好 —— `gap<=-5` T+5 **+4.57%**/胜率50.6%、`-5~-3` +1.02%、`-1~0` +0.45%；
    高开 `>=+5` 当日 T+1 **-0.84%**、`+3~+5` 胜率仅 46.8% → **追高开是亏的**，与「低开高走」一致。
  · `竞价量% = 首分钟累计量 / 近5日日均量`：腾讯分时首行 `0930` 累计量（从 09:25 起算，含竞价+首分钟，为上界近似）；
    **历史日不可回补**，只能每天 `--record` 攒 `data/auction/YYYYMMDD.jsonl` 台账后再验证。
  · `--probe` 原始字段全量 dump（9:15–9:25 跑，用于实测沪深 L1 是否推虚拟开盘参考价）。
  · **不实现**（需 L2，券商多数只给终端不给 API）：竞价大单净额、09:20 前撤单率、09:24–09:25 价格跃迁。
- **exchange.py（新）**：成交可行性 + 交易成本模型（qlib `backtest/exchange.py::Exchange` 精简版）。
  `BT_EXCHANGE=0` 关闭（复现旧"任意价成交+无成本"口径），默认开启。
  · 买入日开盘涨停/停牌 → 不成交（该笔作废，`_SKIP` 计数）；卖出日开盘跌停/停牌 → 顺延下一可成交日按收盘卖（≤20 日）；
  · 成本 = 滑点 0.1%/边 + 佣金万2.5(低5元) + 印花税 0.05% + 过户费 0.001% ≈ **0.35%/笔**；
  · 已包进 `_full_cycle_backtest.simulate_trade`（所有 `_bt_2020`/`_walk_forward`/`_usecase_bt_accuracy` 等 25 处调用同时生效）。
  · 实测（81 窗口 sample4）：短线 det 1.50→1.16%、短线 raw +0.17→**-0.17%（转负）**、中线 det 1.51→1.13%。
  · ⚠ 坑：中/长线 `ret` 含做T收益，成本必须**在毛收益上减百分点**，不能用 (exit/entry-1) 重算（会丢做T利润）。
- **core/broker_api/l2.py（新）**：Level-2 行情框架（先把架子搭好，拿到授权即插即用）。
  `python -m core.broker_api.l2 --status` / `--selftest`
  · 标准结构 `L2Order / L2Trade / L2Tick` + 抽象源 `L2Source` + 注册表（`qmt`/`tora` 骨架）；
  · 三个 L2 因子纯函数：`auction_big_net_amount`（竞价大单净额）/ `cancel_rate`（09:20 前撤单率）/ `tail_jump`（09:24–09:25 价格跃迁）；
  · 需申请：券商 **L2 逐笔委托+逐笔成交 API 权限** + QMT/TORA 登录 + 资金账号（部分券商另需行情授权码）。
    ⚠ `available=True` 只代表 SDK 已装（本机 xtquant 已装），仍需 QMT 登录才有数据。
- **securities/interfaces.py::MarketClock（修）**：原实现把 09:15–09:25 当「不可交易」直接跳过。
  新增 `AUCTION_OPEN(09:15–09:25)` / `AUCTION_CLOSE(14:57–15:00)` / `is_auction()` /
  `auction_cancelable()`（09:20 后不可撤）/ `can_submit()`；`session()` 增加 `auction_am` / `auction_pm`；
  `AFTERNOON` 连续竞价收窄到 14:57（之后归收盘集合竞价）。
  ⚠ `is_trading_time()` 仍是「连续竞价」语义（撮合循环节流用），报单判断改走 `can_submit()`。

- **index_year_overlay.py（新）**：上证 2008→今 **年度走势叠加图** + 「10 月末锚点 → 11~12 月」统计（回答「今年还有没有下跌空间」）。
  每年一条线（x=年内第 N 个交易日，y=相对上年末 %）叠一张图，当年高亮；右图散点 = 10 月末「距年内高点回撤」→ 之后最深回撤。
  输出 data/reports/index_year_overlay_YYYYMMDD.{png,md}。实测（2026-10-29）：2026 YTD -7.2%、距年内高 -13.2%，
  历史回撤相近的 2009/2012/2013/2019/2023 五年里 4 个在最后两个月仍见 3~5% 新低；全样本 18 年中 8 年（44%）年末两月出现 >3% 下跌，最深回撤中位数 -1.9%。
- **sector_crash_rotation.py（新）**：**板块暴跌 → 谁接力** + 板块 20 日收益横截面预测（121 个等权合成板块，2016 起 4526 个「20 日跌 ≤ -12%」事件）。
  ⚠ 必须用「收益合成法」（个股日收益中位数 → cumprod），**不能用价格平均**：成分滚动变化会在新股上市日跳变，实测把半导体合出 20 日 -75% 的假暴跌。
  输出接力榜（暴跌后 20 日谁最常跑赢）、条件轮动矩阵（某板块暴跌后谁接力，带中位数/2016-2020 vs 2021-2026 两段一致性）、
  横截面 OLS 预测（动量20/动量60/250日位置/20日波动；样本外 IC +0.028、Q5-Q1 +1.81pp）。
  自建组 地产-开发（board_index 缺房地产开发）与 白酒-龙头。输出 data/reports/sector_rotation_YYYYMMDD.{png,md}。
- **tech_signal.py（新）**：技术指标多信号打分引擎（Python 镜像 APK `strategy/techsignal/TechSignalEngine.kt`，来自 maosheng 分支）。
  6 信号（MACD(6,13,9) / WR1+WR2 / RSI6 / OBV+MAOBV30 / SKDJ(9,3) / BIAS-QL）各 20 分、满分 120，交叉类信号允许近 3 根确认。
  纯计算无 IO：`evaluate(bars, enabled)` → total / hit_count / evals / plots；`to_bars()` 适配 kline_store 的 snaps 结构；`python smalltools/tech/tech_signal.py` 可自检。
- **tech_signal_bt.py（新）**：全池前向回测（按总分 / 命中数 / 单信号分桶，看 fwd5/10/20 均值·胜率·盈亏比）。
  实测 105,323 样本：满分 120 的 fwd20 +1.78% **低于**基线 2.28%，0 分反而 +2.19% → 评分本身无正向 alpha。输出 data/stats/tech_signal_bt_legacy.json。
- **tech_signal_pos.py（新）**：评分 × pos60 交叉 + 分年度（`--forwards 1,2,3` 切做 T 口径）。
  实测最强格 = 20 分 + 低位 fwd20 +3.30%/胜53.9%；最差格 = 120 分 + 高位 +1.30%/胜44.8%；T+1~T+3 近随机 → **alpha 来自位置不是评分**。输出 data/tech_signal_pos.json。
- **limit_streak_bt.py（新，2026-11-05）**：**几个连板之后不能再入**。按连板高度 N 分层，买入用「次日开盘价」（开盘一字/高开板记不可成交，不计收益），统计 f1/f3/f5/f10、胜率、PF、dd5、次日再板/跌停率，并用 pos60/累计涨幅/量比/封板下影/换手/大盘三态做 N>=3 归因与条件组合对照。用法 `python smalltools/limit_streak_bt.py --start 2008-01-01`；输出 `data/stats/limit_streak_bt.json`，结论见 `docs/量化统计与算法手册.md` §37。实测 10,568 个涨停事件：**2 板风险首次抬升、4 板是硬拐点、6+ 板可买率仅 26.8%**；「一直涨」的是一字硬板+低换手（可买率仅 21.5%）→ 幸存者偏差。
- **rebound_chase_bt.py（新，2026-11-05）**：普涨大反弹次日「追高开」的代价（上证单日≥2% / 创业板单日≥5% 事件，次日开盘买入指数，按高开>0.5% 分组）。用法 `python smalltools/rebound_chase_bt.py`；输出 `data/stats/rebound_chase_bt.json`，结论见手册 §37.6。**反直觉**：高开组反而更强（上证 n=248 高开组 f5 +1.03%/胜 65.2% vs 平低开 -0.09%/49%），指数层面动量延续成立，别机械「大反弹次日一律不追」。
- **limit_streak_coverage.py（新，2026-11-05）**：§37 连板规则在**真实生产选股账本**上的覆盖率（只读，不改选股）。用法 `python data/limit_streak_coverage.py`；输出 `data/stats/limit_streak_live_coverage.json`，结论见手册 §37.7。实测短线 109 条完整日期实盘候选里涨停/连板票仅 3 条（2.8%）→ **硬闸门命中率极低，不建议接成自动选股个股硬闸门**，改作人工打板纪律/推送风险标注。⚠ 账本 7,993 条短线记录的 date 是 `YYYY-MM` 月度锚点（历史回补）必须跳过，否则会误判为「零命中」。
- **limit_streak_hint.py（新，2026-11-05）**：§37 连板高度的**单一事实源**，A 软标注与 B 硬闸门共用。`lu_flags / streak_of / hint_of / hints_for / features / gate_keep / norm_code`，涨停判据与 `limit_streak_bt.py` 一致，store 按 mtime+size 缓存、逐票查询。自检 `python smalltools/limit_streak_hint.py sh600141`。
- **streak_gate.py（新，2026-11-05）**：DAG 节点 `streak_gate`，按 §37.4 过滤短线候选池（N=2 / N≥4 剔除、N=3 仅组合 A 放行、四个硬剔除条件）。`mode=on|report|off`、`allowN3`、`hardFilter` 由 XML `<config>` 传入；`usecase_pipeline.py` 末尾用 `@register("streak_gate")` 注册，三条三态短线 XML 接 `n_ai → n_streak_gate → n_orders`。⚠ 覆盖率实测命中率仅 2.8%，先跑 `report` 观察。
- **pick_history.py（改，2026-11-05）**：新增公共 `is_full_date()` / `resolve_month_anchor()` / `load_ledger(daily_only=False, resolve_month=False)`，修 `YYYY-MM` 月度锚点接线陷阱；`feature_mining.py` / `bt_d5.py` 已改用 `resolve_month=True`，`limit_streak_coverage.py` 改用 `is_full_date()`。详见手册 §37.7/§37.8。
- **ambush_forward_bt.py（新，2026-11-05）**：雷达四路（抄底/ETF持仓低位/高息/ETF低吸）**逐日重放**的共振前向收益回测。用法 `python smalltools/ambush_forward_bt.py --start 2018-01-01`；输出 `data/stats/ambush_forward_bt.json`，结论见手册 §38。实测 21,946 个共振样本：**共振路数越多越强**（5日胜率 2路52.0%→3路54.6%→4路60.9%；4路 5日均 +3.60%、60日 +12.59%/胜61.3%）。⚠ ETF成分/高息名单为当前快照，含幸存者偏差。
- **dragon_head.py（新，2026-11-05）**：**龙头节点选股**（依据 `E:\Android\思路\龙头节点选股方案.md`）。四步全函数化：`emotion_series()` 情绪六阶段（冰点/修复/主升/高潮/分歧/退潮，用池内涨停占比换算）+ `can_attack()` 出手闸门；`sector_series()`/`main_lines()` 板块三条硬标准；`score_at()` 龙头打分 10 分（技术3+情绪4+板块3 + 一字板否决）；`bad_node()` 三条离场；**`true_dragon` 真龙头判定**（剔除滞涨老龙头：市值≥1200亿且 20 日跑输板块中位）；`short_plan()` 短线候选（粘合≥2分、真龙头+1.5、连板≥2 扣1.5，回测驱动）。板块归属走东财 `f100` 行业（`refresh_meta()` 一次拿全 A 5500 只的名称/行业/市值，`data/dragon_meta.json` 当日缓存，断点续传）。用法 `python smalltools/dragon/dragon_head.py [--json] [--push] [--date YYYY-MM-DD]`；输出 `data/dragon_head.json`。结论见手册 §39。
- **dragon_head_bt.py（新，2026-11-05）**：龙头打分 × 短线回测（买 T+1 开盘、卖 T+N 收盘，**当日涨停买不到**）。用法 `python smalltools/dragon/dragon_head_bt.py --start 2019-01-01`；输出 `data/stats/dragon_head_bt.json`。实测 69,829 事件：**情绪主升 T+5 +5.87%/胜58.6%/PF2.34** 碾压其它阶段；**打分≥8 因次日溢价 +2.73% 而实际只有 +0.28%/胜45%**（高分不能追）；**均线粘合≤4% +2.03%/胜51.3%/PF1.69/回撤-5.04% 是最优可执行买点**；连板 2 板 **-0.31%/胜41.6%**、3 板+ 回撤 -11.1%；**情绪主升 × (粘合|真龙头) = +9.2%/+9.1%、胜 62~63%、PF 4+**。⚠ 宇宙仅 725 只，小盘妖股覆盖不足。
- **DragonHeadEngine.kt（新，2026-11-05，APK）**：上述打分的 Kotlin 镜像（`strategy/dragon/`），数据用东财板块成分 Top20 + 本机 daily_snapshot，供「热门行情 → 🐉龙头」页使用；`planOf()` 输出「低吸/放弃/轻仓打板」执行建议。

- **core/auction_feed.py（新，2026-11-05）**：集合竞价数据**中间层 wrapper**。`AuctionQuote`/`AuctionSnapshot` 统一契约 + `capabilities` 能力位（区分 L2 真值 / L1 / proxy / offline）+ 降级链 `broker_l2 → eastmoney → tencent_l1 → offline`；`AuctionFeed(chain).fetch()/status()`。⚠ `broker_l2` 默认禁用，需 `AUCTION_USE_L2=1`（装了 xtquant ≠ 有 L2 权限/QMT 登录）。解决「券商源与免费源不可无感互换」。见手册 §40.1。
- **core/preview.py（新，2026-11-05）**：`core` 层**只读预览门面**，`from core import preview_auction_leaders, preview_auction_feed`。`preview_auction_leaders(codes=, top=, asof=, offline=, save=, min_gap=, include_direct=)`；绝不写生产状态/不生成订单，`save=True` 只落 `data/auction_leaders/YYYY-MM-DD.jsonl`。`direct_preview` 与生产 `direct_hits()` 同口径（stable 默认放行 / leader 默认关闭）。`core/_init__.py` 用 `__getattr__` 惰性导出，避免 `import core` 拉起全部依赖。
- **auction_leader.py（新，2026-11-05）**：**9:25 竞价龙头**算法单一事实源。无未来函数：只用撮合价(=当日 `open`)、竞价横截面、t-1 及以前日线（`enrich_with_history()` 补 glue/c20/prev_limit_days/sector_med_c20）。`score_quotes()` 六维打分 → `is_true_dragon()` 真龙头 → **`is_stable_entry()` 唯一默认自动进订单层**（仅「竞价涨幅≥2% + 均线粘合≤4%」）→ `direct_hits(mode=on/report/off, leader_boost=)` → `record()/load_daily()` 台账。阈值由 `data/stats/auction_leader_reference.json` 覆盖 `DEFAULT_REF`。CLI `python smalltools/screen/auction_leader.py --direct --asof YYYY-MM-DD`。见手册 §40。
- **auction_leader_bt.py（新，2026-11-05）**：严格竞价回测。买=当日 `open`(9:25 撮合价)、卖最早 T+1 收盘（A股 T+1）、情绪用 `emos[t-1]`；⚠ **板块横截面必须喂全池有效 gap**，过滤候选只能在打分之后（否则 `sector_breadth` 恒 100% 是伪特征）。分三段 `2019-2026 / 2019-2023 / 2024-2026` 防 regime 过拟合。用法 `python smalltools/bt/pattern/auction_leader_bt.py --start 2019-01-01`；输出 `data/stats/auction_leader_bt.json`（分桶）、`data/stats/auction_leader_reference.json`（生产读）、`data/auction_leaders/leaders_history.jsonl`（5,638 行前向收益）。实测全量直达 T+5 +3.28%/胜50.2%/回撤 -5.82% vs 基线 +1.25%/48.2%/-7.66%。★ 被数据推翻、不得上线的假设见手册 §40.4：板块共振≥70%、情绪阶段屏蔽、Top3/Top5 精选、粘合+高开≥7%（全量 +19.87% 但近端仅 +1.52%）。
- **_publish_candidates.apply_auction_direct()（改，2026-11-05）**：9:25~9:45 幂等生成当日竞价台账，把 stable 层并入 `groups["短线"]` 最前 → 推送 / COS / APK「PC候选」同步消费；`AutoQuant/usecase_screen.py` 把同一份 `direct_hits()` 并入 `result["短线"]` → `dag_screen_latest.json` 的**当日生成订单**。两处按 code 去重，台账缺失（历史 asof / 非交易日）零影响、不破坏既有 DAG 回测。开关 `AUCTION_DIRECT=on/report/off`、`AUCTION_DIRECT_LEADER=1`。见手册 §40.5。

- **tech_signal_weight_fit.py（新，2026-11-06）**：「指标」页 7 信号权重三段防过拟合回测 + 参数下发。`kline_store` 全池 714 只 / 64 锚点 / 35,519 事件，只用截至 t 的 120 根算 7 信号（6 个吃 `_tech_signal.evaluate`，BOLL 为 `TechSignalEngine.kt` 镜像），Top30 的 fwd20 相对全池等权超额，分全量/早期/近端三段。66 组候选（等权/IC 加权/留一/单信号/随机）。用法 `python smalltools/tech_signal_weight_fit.py --start 2019-01-01 --step 30`；输出 `data/stats/tech_signal_weights.json` + 写 `backtest_params.json` 的 `tech_signal_weights`/`tech_extras` 两节。★ **负结论**：任何权重 Top30 都跑输全池等权（等权 -4.50pp，最好 IC 强加权 -1.65pp），与 `tech_signal_bt.py`「打分无 alpha、alpha 来自位置」一致；采纳权重只是「相对不那么差」，不得当买入信号。见手册 §41。
- **util/FuzzySearch.kt（新，2026-11-06）**：雷达 6 子页共用「本地智能模糊搜索」。不调云端 LLM（输入即出 + 离线可用），用相关度打分替代布尔过滤：精确/前缀/包含 > 拼音首字母/全拼（复用 `PinyinUtils`） > 中文简写子序列 > 板块标签 > 编辑距离 1/2 错字容错；`rank()` 按分排序 = 直接给相关结果。修「黑底黑字」用 `QuantUiKit.searchEditText()`（深底#1B2430 + 浅字#E0E0E0 + 可见 hint），抄底/ETF/高息/因子/指标 5 页统一接入，高息页新增搜索框。
- **SectorFlowHeatmapFragment.kt / MarketHotFragment.kt（改，2026-11-06）**：资金流热力图**没有删、是入口被迁走 + 空表全黑**。① 热门行情恢复第 5 个 Tab「🔥热力」（`SectorTabAdapter.getItemCount()` 4→5）；② `buildPayload()` 在 `sector_daily_record` 空表时自动调 `SectorRotationEngine.rebuildSectorDailyFromSnapshots(DAYS)` 反推再重读；③ 修正 `skills/data-sources/README.md` 里指向旧入口的过期说明。

- **tech_lowpos_bt.py（新，2026-11-06）**：验证「低分 + 低位 pos60≤0.3 + 均线粘合」能否当**做T观察清单**。全池 714 只 / 64 锚点 / 35,503 事件，只用截至 t 的 120 根算 pos60 / glue（与 `auction_leader.py` 同口径）/ amp20 / 7 信号加权分（锚点内横截面分位），做T口径 `hit1`=未来5日最高价≥t收盘×1.01 的命中率 + mfe5 / mae5。64 组规则 × 三段。用法 `python smalltools/tech/tech_lowpos_bt.py --start 2019-01-01 --step 30`；`--from-events` 复用 `data/stats/tech_lowpos_events.jsonl` 秒级重算网格。★ **负结论**：没有任何规则三段同时把 hit1 抬过全池基线 85.32%，低位+粘合反而把 hit1 压到 83.7~84.1%；真决定做T空间的是 **amp20**（<2.5% 档 70.78% → ≥8% 档 91.76%），而低位+粘合恰好在压振幅。**未采纳、未写 tech_extras、未改生产口径**。见手册 §42。
- **holdings_mirror_apply.py（新，2026-11-06）**：轻量「手机镜像 → PC 持仓」重建。背景：cloud_download.sync_holdings_if_changed() 只解包镜像，从不写 data/_holdings.json；holdings_sync.py --apply 没有自动调用点 → APK 清空 ID1/ID2 后 PC 仍按 11-02 旧持仓出做T建议。本模块由每轮拉到新包时自动调用，用复合键 (account, code6) 防多账户同票串数据；镜像明确带 real_positions 空数组时允许写空，缺该字段仍拒写防误清；账户标签读 APK 上行的 holding_accounts（含删除墓碑）。实测重建 10 只 / 4 账户（镜像 phone_20261106_122905）。
- **account_labels.py（新，2026-11-06）**：PC 账户显示名单事实源，读 data/holdings_accounts.json，供 _publish_candidates._account_label() / _t_plan_text.render() / _t_trade_usecase._tt_render() 按 APK 账户分组出做T与实仓定性建议，取代写死的 ACCOUNT_LABEL。
- **push_bundle.py（新，2026-11-06）**：把「选股 / 做T / 账户」推送旁路导出成 header/rows JSON（data/push_latest.json → COS stockanalysis/quant/push_latest.json），不解析已发文本、不改任何推送正文；由 _review_bundle.upload() 顺带触发。用法 python smalltools/push/push_bundle.py --upload（实测 HTTP 200 / 5KB）。APK 侧走 远程→📥下载→「选股/做T推送表」→ DownloadResultView 表格 + JsonChartView 图表；通知详情 PushDetailActivity 加「📊 表格/图表」按钮。
- **FundQuantFragment / QuantFragmentBase（改，2026-11-06）**：修「当日选股有票、基金量化持仓空白」——基金链 etf_pure_screen 无 generate_orders，refine 只写 real_positions(accountId=FundQuant)，而持仓区读 strategy_trade_order 必然空。基类加 loadAccountRows() 钩子 + renderAccountPositionTable()，基金页覆写读 real_positions；hash 纳入 accountRows 防跳过渲染；修 getWatchlistSource() 的 FundQuant 与 useCaseId 不一致。见手册 §44。



## 2026-11-06 推送/展示链路
- `push_channel.py`: `push_html_mail` / `parts_to_html` / `tplan_time_ok` — HTML 表格邮件、盘前合集图表内嵌、做T推送时段闸。
- `_holdings_mgmt.py`: `hm_publish` 账户分组 + HTML 表格 + `data/hm_monitor_latest.json`。
- `review_bundle.py`: `pick_detail_section()` 逐票复盘（3 位小数前向收益）。
- `push_bundle.py`: `items.monitor` / `items.risk`，picks 补板块/买卖区间/入选理由。
- `stats_workbench.py`: `reliable` / `hint` 小样本标注。
- `_daemon_log_relay.py`: 交易时段闸 + 整段合并推送。

## 2026-11-06 第二轮 · 邮件去重 / 表格正文
- `_holdings_daily_mail.py`（新）：`write_part()` / `build_rows()` / `build_html()` / `push_once()` — 持仓综合日报单一出口；按账户+6位码合并监控/做T定性/做T计划/解套，签名（取表格数据，不含时间戳）+ 60 分钟节流，只发一封 HTML 表格邮件；落 `data/holdings_daily_latest.json` → `push_latest.json items.daily`。`--dry` / `--force` 可离线验证。
- `_holdings_mgmt.py`: `_monitor_rows()` 按 (账户,代码) 合并同票多闸消息；`hm_publish` 删纯文本 CLI + HTML 双发，改写出片段。
- `publish_candidates.py`: `_t_plan_push` / `_t_unwind_round` 删 `push()`+`push_email_mirror()` 双通道；`send_wechat_round` 邮件侧合并为一封正文表格邮件；`_push_pre_market` 不发盘外选股 PNG；`rev` 分支删除 `push_review()` 调用；`_t_trade_push_once` 停用保护。
- `daily_intel.py`: `REVIEW_MAIL` 默认关（复盘邮件停用）、删「· xxx：N 行」摘要。
- ~~`_daily_auto_pipeline.py`~~：整条链路已于 11-07 删除（见上「每日自动化流水线」），不要重新接线。
- `publish_close_round.py`: 非交易时段跳过（`--force` 例外）、`table_img_dir=None`、选股表格进邮件正文，不再发截图附件。
- `push_channel.py`: `send_image` / `send_file_mail` 对「盘外选股」补非交易时段硬门控。
- `push_bundle.py`: `daily_section()` → `items.daily`。见手册 §46。


## 2026-11-07 即时同步与通知可视化脚本
- smalltools/util/useful_cols.py：19 列主表单一事实源；project(picks_doc) 输出邮件/CSV/COS/APK 共用列。
- smalltools/push/push_bundle.py：build_and_upload / update_picks_from_codes；每次远程 candidates 推送前立即上传 push_latest.json。
- smalltools/cloud_download.py --apk-picks：手动同步 apk_picks_latest.json；sync_holdings_if_changed 每轮自动调用。
- app/.../AutoPickScheduler.kt：交易时段后台自动选股、写 APK 精选、上行 COS。
- app/.../DownloadResultView.kt：buildInline / buildInlineFromRoot，通知页图→表→原文横滑展示。
- AutoQuant/build_exe.bat：补 hidden-import。

## 2026-11-07 独立后台轮询补充
- app/.../AutoPickDaemon.kt：startPushIngest / pushSigOf；应用级 15 秒轮询 push_latest.json，独立于远程面板写 pc 精选。

## 2026-11-07 三个月拟合脚本与重构登记
- smalltools/bt/fit/recent3_fit.py（新）：三个月 usecase 回测 + _param_stats 窗口统计 + legacy 阶段拟合 + 台账止损/TopK 网格，输出 data/stats/recent3_fit_YYYYMMDD.json 与 data/recent3_gate.json。候选门槛默认不写生产参数。
- smalltools/bt/usecase_bt_accuracy.py：新增 --json-out，--no-save 也能输出结构化结果供拟合脚本消费。
- smalltools/stats/param_stats.py：新增 --start/--end/--out，支持窗口化合格率/盈亏比统计。
- AutoQuant/self_fit_pipeline.py：修复牛市阶段无提升时 tf=None 导致联合验证 AttributeError；保存最优参数时按 strict/tf 语义分离。
- smalltools/push/push_bundle.py：新增 publish_push_bundle 统一发布入口、稳定内容指纹、跨进程去重；update_picks_from_codes 跳过重复账本主表投影；13 列兼容表头抽为常量。
- APK：PushBundleIngest.kt 统一 push_latest 下载/指纹/写 pc 精选；SimulatedPickEngine.cell 支持备用列名；DownloadResultView.renderSections 统一图表表格渲染；修正 UnwindWorkbenchFragment / SignalWorkbenchFragment 的 dp 公式。
- 复现：python smalltools/bt/fit/recent3_fit.py --start 2026-08-07 --end 2026-11-07 --step 1 --iters 12 --workers 0。

## 2026-11-07 第二批：实际推送口径 / 黄金图 / 盘前表 / 四类推送演练
- `smalltools/pick/pick_accuracy_real.py`（新）：吃 `data/round_tables/*.csv` 真实推送主表（只保留选股段、按日期+代码去重）+ `data/apk_picks/orders.jsonl` + `pick_history_ledger.jsonl`，算 D+1/3/5/10 合格率与盈亏比。`--start/--end/--all-history/--out/--no-store`。复现见 `docs/量化统计与算法手册.md §49`。
- `smalltools/push/push_drill.py`（新）：四类推送链路演练（盘前 / 盘中选股 / 盘中总结 / 收盘总结），`--dry` 预演、`--push` 实发（进程内设 `PUSH_DEBUG=1` 放行非交易日门控）、`--no-round` 跳过整轮选股；失败降级发同类摘要。
- `smalltools/market/index_market_chart.py`：新增 `load_gold_snaps()`（读 `AutoQuant/data/cache/macro_gold.csv`，缓存 `data/index_gold.json`）与 `_gold_series()`（按 A 股交易日 ffill 对齐），归一化折线图 / 同轴日K蜡烛图都并入 COMEX 黄金。验证：`render_png(data=...)` / `render_pct_png(data=...)` 的 series 应含 6 条。
- `smalltools/news/daily_intel.py`：`PICK_FIELDS` 全字段落盘 + `enrich_picks()` 用 kline_store 补 price/chg5/chg20/dd60/shape + 同日空池防覆盖；`render_pick_table()` 渲染前统一兜底。
- `smalltools/publish_candidates.py`：`_render_pre_pick_from_bundle()` 盘前空池回退 19 列主表出图；盘前/指数图文案加黄金；`--interval` 默认 600。
- `smalltools/daemon/daemon_ctl.py`：publish 守护显式 `--interval 600`（与 APK 一致）。
- APK：`service/PickAlert{Store,OverlayView,OverlayService}.kt`（maosheng 悬浮设计移植）、Manifest 权限/服务、`SettingsFragment` 开关+授权、`MainActivity` 前后台启停、`PushBundleIngest.render()` 实时重绘、`AutoPickRhythm` 唤醒点补 09:00/15:00/15:10。

## 2026-11-07 第三批：区间命中合格率 / alpha 诊断 / 质量闸门

- `smalltools/pick/pick_hit_rate.py`（新）：**用户定稿口径「D+1~D+5 内任一日达标即算合格」**。三种判定并列（D+5 时点 / 区间任一日收盘 / 区间任一日盘中最高），四档阈值 0.1/1/3/5%，并给 `exit_at_target_mean`（挂止盈单命中按阈值成交、未命中 D+5 平仓的期望收益）。四路信号 = 实际推送 `round_tables/*.csv` + 龙头节点战法（`_dragon_head.score_at` 重放，T+1 开盘买）+ 连板战法（`_limit_streak_bt` 同规则）+ 高股息埋伏（历史 TTM 股息率 + pos60 + 20 日冷却）。**必须配全池等权基准**：`baseline` 与 `matched_rows`（只保留实际推送发生过的交易日）用于消除口径红利与时间窗口红利。`--start/--end/--only/--skip-dragon/--out`。复现：`python smalltools/pick/pick_hit_rate.py --start 2025-01-01 --out data/stats/pick_hit_rate.json`。结论见 `docs/量化统计与算法手册.md §50`。
- `smalltools/pick/pick_alpha_diag.py`（新）：绝对 / 横截面 alpha（个股 − 同日全池 725 只等权）/ 相对上证 excess 三口径并列，回答「选股眼光是不是差」；`bisect` 索引 O(log n) 取前向收益，按来源 / 段内 rank / 月份分桶。输出 `data/stats/pick_alpha_diag_20261107.json`，结论已补写进手册 §51.1。
- `smalltools/pick/pick_quality_gate.py`（新）：从真实推送归档表提可观测特征 → 分桶 → train(2026-09)/valid(2026-10 起) 严格时间切分的样本外验证，规则 `all / drop_bad_src / only_etf_scan / drop_top3 / deep_dd60 / bb_oversold / low_pe`。输出 `data/stats/pick_quality_gate.json`（分桶+规则增益）与 `data/pick_quality_gate.json`（候选闸门配置，`status=candidate`、`applied_to_production=false`，默认 report 只记录不拦截）。结论见手册 §51.2/§51.3。
- ⚠ 已知数据缺口：`round_tables/*.csv` 混用 **17 列旧版 / 36 列新版**表头，`BOLL/PE静/PB/机构股/振幅体制/所属ETF` 在旧版取不到 → `bb_oversold` 规则 0 样本、`bb`/`amp` 分桶全 NA。19 列展示统一须同时保留 36 列归档双轨，不能直接砍归档表（它是 `_useful_cols.csv_meta()` 的数据源）。

## 2026-11-07 第四批：万1免五四档 / 高息长周期 / 闸门接生产

- `smalltools/pick/pick_grade.py`（新，**单一事实源**）：万1免五成本模型 → 保本倍数精确解 `x = 1.00011/0.99939 ≈ 1.0007205`（+0.072%），实盘取整 **1.001 倍（+0.1%）**；四档 `亏损<0.1% / 合格0.1~1% / 良好1~3% / 优秀≥3%`。提供 `fee_breakdown / breakeven_ratio / net_return / grade / grade_dist`。收敛了此前散在 `pick_eval.py`(`PICK_FEE_RATE`)、`stats_workbench.py`、`param_stats.py`、`pick_accuracy_real.py`、`signal_ledger.py` 的重复阈值。⚠ `exchange.py` 的 0.35%/笔是回测净值仿真口径，不是实盘费率。
- `smalltools/pick/pick_hit_rate.py`（增）：`agg()` 新增 `grade_close`（区间最佳收盘）/ `grade_high`（可挂止盈单）/ `grade_f5`（时点对照）四档分布，JSON 带 `grade_caliber`，终端多打一段四档表 + 全池基准行。手册 §53。
- `smalltools/dividend/dividend_long_bt.py`（新）：高股息「至少一年」布局回测。池=`POOL_GROUPS`，入场=历史 TTM 股息率≥5%（无未来函数）+pos60≤35+60日冷却，持有 H=20/60/120/250/500 交易日；双基准（上证 + 全池等权抽样）；`plus_div` 为含分红上界（前复权会重复计，只作参考）；按持有期/年/行业汇总。结论见手册 §54，机器可读 `data/stats/dividend_long_bt.json`。
- `smalltools/screen/quality_gate.py`（新，**已接生产**）：读 `data/pick_quality_gate.json`（`status=applied` / `applied_to_production=true` / `mode=coef`），对 `scored` 做 PE 软降权（≤50 ×1.10 / >50 或亏损 ×0.85 / 缺失 ×1.00），只改排序不删票。接在 `app/src/main/assets/usecases/usecase_pipeline.py` 的 `_generate_orders`（regime 闸门之后）；env `QUALITY_GATE=off|report|coef` 可回退。手册 §55。
- `smalltools/screen/regime_gate.py`（修真 bug）：`_load_pe_map()` 此前恒返回空（选错 `_em_perf_hist.json` + 该类文件根本没有 pe 字段）→ regime 高 PE 降权从未生效。改读 `round_tables/*.csv` 的「PE静」列（最近 14 份、裸码+前缀全码键），与质量闸门验证特征同源。
- `smalltools/publish_candidates.py`（增）：`_new_strategy_section()` 生成 19 列「🐉 龙头/连板战法」展示段（当日 `data/dragon_head.json` 优先，非当日离线重放 `_dragon_head.pick(with_quote=False)` 并落盘，同日内存缓存）；`_build_candidate_sections` 默认隐藏 `恐慌日抄底 / ETF top 5 / ETF 当日选股` 三段（env `SHOW_WEAK_SECTIONS=1` 恢复），新段 env `NEW_STRATEGY_SECTION=0` 可关。
- APK 体验修复（任务 4/5）：`StockEntityExtractor.resolveSync()` 加 `normalizeForLookup/lookupOne`（剥离动词+周期词、按空格分词、最长优先），`ChatTabFragment.resolveTarget()` 改为**本地名称解析优先于 parseFocus 与 LLM 兜底**（修「分析瑞芯微短线中线产线→0分 / 分析闽发→长文 / 分析闽发铝业→环境研判」三态抖动）；`PeriodDeepAnalysisRunner` 把「无日线导致的 0 分」改成明确数据缺失提示；`runGeneralChat` 回答约束加「300 字 / 5 要点」；`StockDeepAnalysisNode` 报告头「豆包体系环境研判」→「🧭 大盘环境」。菜单：`fragment_chat.xml` / `activity_chat.xml` 删右上角 `btnMenu`，`ChatTabFragment` / `ChatActivity` 把「修改标题 / 清空对话 / 历史对话」并入左侧 `btnDrawer` 两条杠菜单，删「已记忆的偏好 / 清除偏好记忆 / 数据源诊断」三个入口（数据源诊断只把多源行情健康状态打 logcat，后台 `healthCheck` 照常跑）。
- ⚠ 未改：`rank>5` 排序修正（rank 是归档表跨段累加行序，不是段内分数排名，直接反转截断会搞错口径，需先做段内隔离实验）。
## 2026-11-08：板块资金流强度三条腿（强度/持续性/背离）

- `smalltools/qmt/qmt_wbo_version.py`（新，2026-12-09）：**QMT WBO 双策略版本台账**。
  `D:/QMT/python/WBO.py`、`D:/QMT/python/WBO_Meta.py` 都是单行 base64 密文（QMT 加密，磁盘名 `WBO_META.py`），
  **不能加注释**；本脚本把版本信息写到伴随文件：每个目标一套
  `<名>.version.json`（密文 sha256/字节/mtime/来源 commit + 最近 20 条历史）、
  `<名>.sha256`（可 `sha256sum -c`）、`WBO_versions/`（每次部署前密文副本，文件名 `<名>_时间_sha8.py`）。
  默认只打印比对；`--write` 落盘 + 备份；`--only WBO_Meta` 只处理单个目标。
  明文 `core/qmt/WBO.py` / `core/qmt/WBO_Meta.py` 行头各有「版本台账」注释块（尾部带 END 标记）。
  当前指纹：WBO 密文 `a16d726c…`/86446B/2026-12-07 23:21 ↔ 明文 `97b38117…`（1426 行/24 函数）；
  WBO_Meta 密文 `1f156d42…`/39006B/2026-12-07 23:22 ↔ 明文（578 行/14 函数）。
  2026-12-09 实测：D 盘密文 sha256 a16d726c… / mtime 12-07 23:21，明文 1427 行 / 24 函数 → **D 盘是旧版**
  （缺 `_export_auction`/`_export_contract_meta`/`_block_alert`/`_brief`/`_ci_call`）。
- `smalltools/sector/sector_pool.py`（新，2026-12-09）：**板块池构建（PC 主算）**，与 APK
  `HotSectorStockPool.buildBySector` 同口径——传统周期/价值板块 ≤4（龙头+弹性1~3）、冷门板块
  （成分成交额合计<20亿）只龙头 1 只、暴涨后暴跌（成长板块近20日等权≤−8%）≤4、其余热门 3大3中3小。
  产物 `data/sector_pool.json`（`{板块:{m,c}}`，市值用「成交额/换手率」代理）→ `push_bundle` 顶层
  `sector_pool` 下发 APK（APK 只取 `m` 决定取样，票码用本地日线）。`--hot-mode keep|lead4|lead1` 做 A/B；
  `ensure()` 每日一次（asof 已是最新交易日则复用）。实测 2026-12-08：340 板块 / 400 只（PC kline 503 只）。
- `smalltools/sector/sector_flow_strength.py`（新）：板块资金流强度单一事实源。① `--fetch` 用东财 **push2his**（`fflow/daykline`，8 线程并发，496 板块约 9s）抓每板块最近 **120 个交易日**，merge 落 `data/sector_flow_hist.json`（只增不删，日后再跑即补新日）；② 三条腿特征：强度 A 口径 `a_yi`（主力净流入亿元）/ B 口径 `b_pct`（净占比%，跨板块可比）；持续性 `p3`/`p5`（3/5 日累计）、`b_slope5`（净占比 5 日斜率）、`in_streak`（连续流入天数）；背离 `diverge`（chg3≤−2% 且 p3>0 = 吸筹 / chg3≥+2% 且 p3<0 = 派发）；③ 横截面 z 分合成 `score`（只排序，**不做硬闸**），落 `data/sector_flow_strength.json`（含 `top`/`bottom`/每板块 `mark` 短标记）。对外接口 `load_strength()` / `strength_of_sector()`。
- `smalltools/sector_flow_bt.py`（新）：横截面回测 59024 个「板块×交易日」样本。① 各口径按**当日分位**分 5 档看 fwd 1/5/10/20；② 每日去均值的**相对超额**分档（排除单边市污染）；③ 按日横截面 **Spearman IC/ICIR**（主判据，不受板块重叠膨胀）；④ 背离 × 板块位置 `pos120` 细分；⑤ 净占比转正事件后 T+1..T+10 累计曲线（检验领先性）。落 `data/stats/sector_flow_bt.json`，结论见手册 §56。
- **实测结论（重要）**：单日强度 `b_pct`/`a_yi` **无预测力**（Q5−Q1 超额 +0.06%/+0.26%，IC 0.009~0.030、ICIR≤0.17）；持续性同样无效；背离方向对但被「位置」解释（低位组吸筹 +0.19%、**派发 +0.56%** 反而更好）；**唯一有效的是板块位置 `pos120`**（fwd20 IC −0.159 / ICIR −0.66，低位组胜率 47.0% vs 中位 35.2%）；**净占比转正无领先性**（T+5 −0.75% ≈ 基线 −0.77%）。→ 定位为「情报/观察」，不进选股打分、不进巡诊（无历史 + 前视偏差）、不进股池加列。
- smalltools/sector/sector_flow_reverse.py（新）：板块资金流「反向排除」评估。不看 IC，看「剔除后剩余池」相对全样本的 lift 与被剔除组亏损率。逐日横截面分位切档（low= 剔除最低 pct% / high= 剔除最高 pct%），并做多规则 OR/AND 组合；--fwd 1|5|10|20、--pct、--min-excl-loss（默认 60）。结论：单日强度/持续性均不过反向及格线，只有「板块位置 pos120 上半部」能当反向硬剔，见手册 §56.3。
- smalltools/board_pos_gate.py（新）：板块位置闸实现。读 data/board_pos_map.json（由 sector_flow_strength.py --export 产出），apply(scored, mode) 返回 (kept, note)，无映射的票一律**放行**不误杀。
  **2026-11-08 改口径（用户：「不要做硬剔」）**：`report` 只记命中量（默认档），`veto` 硬剔仅留作对照，`off` 跳过。
  **★2026-11-08 定稿（用户：「在个股排序上乘一个窄幅系数，本身不是有效手段」）**：
  `coef`（×0.85/×0.70）降级为对照口径，新增 **`bonus` 模式 = 独立因子加减分**：
  低位(≤0.20) **+8** / 中位(≤0.50) **−4** / 高位(>0.50) **−12**，分数相加后重排、**一票不删**；
  分值可用 env `BOARD_POS_BONUS="8,-4,-12"` 覆盖。另新增 `filter_high(codes)` 供股池硬筛（剔除高位）。
  env `BOARD_POS_GATE=report(默认)/bonus/coef/veto/off`；`BOARD_POS_STRICT=0` 仅影响 veto 口径。
  选股链**继续 report**（不切 bonus/coef）；股池（APK 备选池）开关打开时走 `filterOutHigh` 直接筛掉高位。
  CLI `--codes/--report/--refresh`。
  **已接入**：① PC `usecase_pipeline` 的 `board_pos_gate` 节点 + `generate_orders` 内联闸门（默认 report）；
  ② APK `strategy/gate/BoardPosGate.kt`（`bonusOf` / `filterOutHigh`）+ `BoardPosGateNode.kt` + `board_pos_gate_pipeline.xml`；
  ③ APK 六个页面的「板块位置」胶囊（雷达/抄底/ETF/高息/因子/备选池，默认关；关闭态透明+淡边框）。见手册 §56.4 / §57。
- `smalltools/market/board_pos_coef_bt.py`（新，2026-11-08）：**板块位置 coef 的排序有效性回测**。
  81 个月末锚点 + `_bt_2020.collect_four` 生产链候选，固定 top-k 比「原始分排序」vs「分×系数排序」的前向 5/10/20。
  `--types 短线,中线 --sample 1 --k 1,2,3,5`；结果 `data/stats/board_pos_coef_bt.json`，结论见手册 §57。
  **结论：增益在噪声内且方向不稳（短线 k=1 换个采样就从 +0.43pp 翻成 −0.44pp），
  且 81 锚点里短线只有 21/62 轮、中线 5/29 轮排序真正被改变 → 选股链保持 `mode=report`，不要切 coef。**
- ⚠ 更正旧认知：`sector_heatmap.py` / `sector_fundflow.py` 里「push2his 本机长期不可达、资金流只能靠每日快照累积」已过期 —— 2026-11-08 实测可达，lmt 封顶 120 交易日。`data/sector_flow_daily.json`（守护 15:20 固化）继续保留作备份/APK 同步源。

## 2026-11-09：高息精选跟踪 + 雷达 TOP10 走势（APK 统计页 #1/#2）

- `smalltools/dividend/dividend_watch.py`（增）：**高息精选 ≤5 只**（TOP_SELECT，S/A 优先组内按分）+
  **每 10 个交易日价格快照**（`data/dividend_track.json`，永久保留 → 一年 ≈25 次，满足「至少观察一年」）+
  **换仓写记录**（`data/_dividend_replacements.jsonl`；新候选得分须高出现任最低 ≥ REPLACE_MARGIN=1.5 才换，防抖）。
  `update_selection_and_track()` 已挂 `run_daily()`（守护 15:20 复盘分支）。
- `smalltools/screen/ambush_rank.py`（增）：`record_history()` 每日 TOP10 快照（`data/radar_top10_hist.jsonl`，同日覆盖）
  + `track_stats()` 当前 TOP10 逐票「首次入榜日/入榜价/现价/入榜后 D+1~D+5」。
  `--save/--upload` 时自动记快照；守护 15:20 也兜底调用。
- `smalltools/workbench/stats_workbench.py`（增）：`dividend.{top,picks,track,replacements,track_interval}`
  （top=命中名单前 10，回应「命中 20 只具体是哪些」）+ 新 `radar` 段（TOP10 + 榜后 5 日走势）。
- `smalltools/publish_candidates.py`（增）：15:20 复盘分支追加 雷达快照 + 后台子进程重跑
  `stats_workbench.py --upload`（APK 统计页自动拿到新字段）。
- `smalltools/signals/signal_ledger.py`（修）：`_agg` 的 `round((mean/abs,2))` 括号错位把元组丢给 round
  → 信号类型统计一直崩溃（「信号账本统计跳过: type tuple doesn't define __round__」），
  修正后 `workbench_stats.signal_types` 恢复。
- APK `StrategyImportFragment` 统计页：三、高股息段加 命中名单/精选5只(入选日·入选价·至今%)/
  跟踪快照表(行=快照日期,列=5票价格+累计%)/换仓记录；新增 七、📡 雷达 TOP10
  （入榜日/入榜价/现价/至今/榜后5日）。compileDebugKotlin BUILD SUCCESSFUL。
- `smalltools/first_limit_bt.py`（新）：**首板（第一次涨停）后 D+1~D+5 实绩**。
  涨停=主板9.8%/创业科创19.8%；首板=当日涨停且前W日(5/10)无涨停；双买入口径
  （E1=触发日收盘≈涨停价 / E2=D+1开盘）；盈利=d1胜/5日最高≥+1%/d5胜；连板=d1再板/d1&d2连板。
  样本=全池716只×近250交易日（W5 n=740, W10 n=580）。结果 `data/stats/first_limit_bt.json`，
  结论见手册 §58：连2板 11~13%、连3板 1.6~2%、5日内最高≥+1% 约92%、D5收盘胜约50%、
  次日开盘追买中位数为负 → **低吸>打板**。

## 2026-11-09 晚：冷门板块闸门 + 推送表精简 + 下载弹窗修复 + 高息排序 + 统计页下拉刷新

- \smalltools/publish_candidates.py\（增）：**冷门板块闸门** \pply_cold_sector_gate()\——短线订单剔除
  房地产/银行/保险/电力/公用事业等无题材防御板块（保利发展 11-06 纯技术分入选引出）；
  行业=AutoQuant CSV 映射优先 + 东财 f127 兜底（\data/records/industry_em.json\ 日缓存）；
  名单 \data/selection_cold_sectors.json\ 可编辑，开关 COLD_GATE。中线/长线/埋伏/高息不受影响。
- \smalltools/push/push_bundle.py\（重构，重大）：items 只保留 **picks（当日选股主表）+ tplan（持仓做T计划）**；
  tplan 只列 PC 精选（main=APK精选 不混入），**风险级**列由复盘包 holdings 合并进做T计划；
  accounts/monitor/daily/risk 四段全部下线。
- APK \DownloadResultView\：① \widths()\ 由固定 74dp 改为**按内容自适应**（40~170dp，CJK≈1单位）——
  修「下载弹窗表格挤在一起」；② 新增 \workbenchSections()\：workbench_stats 多段聚合 JSON 显式拆段
  （各周期/账户/信号类型/巡诊/高息名单+精选/雷达/首板），修「工作台统计数据压缩成一坨」。
- APK \DividendScanner\：分红窗口 1500→4500 天（修「年≥5 恒 ✗」），缓存换名 v2 强制重拉；
  行 JSON 加 \state_score\（深度埋伏5/埋伏区4/可小仓3/等回落2/高位1/数据不足0）。
- APK \DividendWatchFragment\：**点表头排序**（首点降序→再点升序→三点取消；排序时平铺不分组），
  支持 股息率/pos60/得分/状态分/建议买入/派息率/距高 等全部 19+2 列。
- APK \StrategyImportFragment\ 统计页：**切页不再自动更新**，外层套 SwipeRefreshLayout **下拉刷新**；
  扫把旁显示数据最新时间（workbench_stats.json mtime）；巡诊三表列宽再加大（96/116/110+）。
- APK 持仓（adb 实测）：real_positions 已全是 2026-11-09 买入的 4 笔（中国核电/广核/510500）；
  PC \data/_holdings.json\ 清仓非今日选中（保留今日 ETF 五条件 3 只 + 上证指数防守底仓），
  备份 \data/records/holdings_before_clear_20261109.json\。
- adb 实机验证：新版 push 弹窗只剩两段（选股 3 只 + 做T 仅PC精选 3 行）✓。
- 首板分桶统计（近3日~近半年，手册§58 增补 + \first_limit_bins.py\ + \data/stats/first_limit_bins.json  + 经验笔记）：近1个月触发首板/大涨 5日实绩全负（-2~-7%）、连板率腰斩 → 打板 regime 恶劣，等修复再恢复。

## 2026-11-09 深夜批次：冷门闸门软模式 + 首板全历史 + 下拉刷新推广 + 盈亏比 + 成交额口径 + 删候选通道 + 换鸟

- publish_candidates.py：①冷门板块闸门 apply_cold_sector_gate 改 soft/veto 双模式（默认 soft：
  短线 ratio×0.55 降权不剔除；房地产按用户口径移出名单——政策题材脉冲可做短线；中线/长线不动）；
  ②「PC 选股候选」独立 COS 通道下线：upload_candidates 只保留资金流时序上传副作用（candidates.json 不再写 COS）。
- first_limit_bt.py：新增 --since 2008-01-01 全历史模式（last_lu 索引法 O(天数)）+ W5 E1 分年表。
  实测 n=8938：E1 D+5 均 +4.86%/胜54.1%/连2板14.4%；2014 牛市年 +19.4%/连2板23.3%，
  2023 最弱 +1.58%/8.2% → 连板率=情绪温度计。手册 §58.1 + APK 经验笔记已更。
- APK QuantFragmentBase：①周期页头部 总持仓 后新增「盈亏比 x.xx」（盈利单均/|亏损单均|，无亏损=∞），
  删「清空」控件（clearAction 参数保留兼容）；②createContentScrollArea 包 SwipeRefreshLayout
  → 股池5页（短/中/长/基金/实仓）统一下拉刷新（触发 refreshPositions，1.5s 收起）。
- APK QuantUiKit.swipeWrap() 公共构件 + 接线：雷达(AmbushFragment→refreshRadar)、抄底(DipPageFragment→refresh)、
  ETF(EtfHoldingsFragment→reload)、高息(DividendWatchFragment→scanLocal)、因子(FactorInsightFragment→scanUniverse quiet)、
  指标(TechIndicatorQuantFragment→startScan) —— 2026-11-09 用户需求③全页面下拉刷新。
- APK MarketTurnover：修「成交 7912 亿」统计错误——深证成指 sz399001 是 500 只成分不是深市全量；
  新口径=个股求和（单行脏数据 >5e12 过滤）优先，指数和兜底改为 sh000001+sz399106（深证综指）且两指都在场才用。
- APK 删「PC 选股候选」通道（用户需求⑥）：PcCandidatesDialog.kt 删除；downloadCandidates/
  lastCandidatesFetchedAt/RemoteControlPanel 下载行/StrategyImportFragment「📋 PC 候选」按钮/
  AutoPickScheduler·AutoPickDaemon 下载调用/SimulatedPickEngine.consumePcCandidatesFile 全删。
  PcCandidateBridge 改读 push_latest.json items.picks（PC 主算跟随一条通道：推送表=精选=候选）。
- APK SimulatedPickEngine.refine：股票类账户满仓不再跳过 → 腾笼换鸟（新票 ≥ 最弱+15 且最弱已持≥1日，
  换 1 只，exitOne 记「腾笼换鸟」）；基金滞回换仓口径不变。选到即入精选，放不进的留候选下轮再比。
- compileDebugKotlin + assembleDebug BUILD SUCCESSFUL；守护 8/8 重启加载新代码。

## 2026-11-10 凌晨：下载弹窗通用化（用户需求⑦，实机待验）

- DownloadResultView.extract() 原来只认 items 对象 + rows/cards/picks/list/funds 五个数组键，
  其它下载 JSON 数据整段被吞：雷达 ambush_top5.json 的 items 是数组 → 10 只票全不显示；
  board_pos_map.json / sector_flow_strength.json 的 ambush_boards/top/bottom/sectors/codes
  非白名单 → 弹窗只剩 3 行时间戳。
- 通用化：① items 对象或数组 ② 顶层任意 JSONArray（键名作标题）③ 顶层 map-of-object
  出表（前 200 行防卡）④ 文件信息摘要（标量 + 嵌套 N 条）。
  ⚠ push_latest 有标准两段时**不追加摘要**，保持用户「推送表只保留两段」口径。
- 静态模拟：雷达→清单10；板块位置→ambush20/avoid11/codes200；资金流→top15/bottom15/ambush20/avoid11/sectors200；
  高息→rows20；ETF持仓→funds27/stocks193；push_latest→仍只两段。compileDebugKotlin + assembleDebug 通过。

## 2026-11-10：首板年度温度计 + 三思路组合回测（统计沉淀 §58.2/§58.3）

- smalltools/first_limit_bt.py：stats_archive() 增加 合格率/良率/优秀率/出色率（沿用 _pick_grade 四档
  0.1/1/3/5%，判定=D+1~D+5 区间最高价）+ 持有口径三率（D+5 收盘）+ 盈亏比；
  --since 2008-01-01 全历史 + rows_by_year_W5 分年表；JSON 补 n/conclusion 规范字段。
- smalltools/workbench/stats_workbench.py：_first_limit_section() 透传 by_year/since/stocks → workbench_stats.json（--upload 已上传 COS）。
- APK StrategyImportFragment：新增「九、🌡 首板年度温度计（2008~今）」表（年份/n/合格率/良率/优秀率/优(持有)/连2板/连3板/D5胜/均D5）；
  DownloadResultView.workbenchSections 同款年度表。
- smalltools/first_limit_combo_bt.py（新，正式脚本）：首板 × 新龙头(_dragon_head.score_at confirm=False) ×
  滚动60日连板温度计(热≥12%/冷<10%) × 板块扩散代理(sector_series) × 不追高开，11 组对照；
  2008~今 + 2021~今 双窗口，n=11664 → data/stats/first_limit_combo_bt.json（含 rows[]/conclusion）。
- 结论：三思路叠加在「首板次日开盘买」均不提效；唯一稳定改善=冷+不追高开（近5年均+0.46→+1.66%、盈亏比1.31→1.46）；
  连板率=反向择时（热=高开接盘，冷=低吸窗口），修正 §58.1 操作措辞。手册 §58.2/§58.3 + 经验笔记已同步。

## 2026-11-10 追加：统计页「只有前三段」回归修复（实机 adb 验证）

- 根因：上一轮给统计页加下拉刷新时，SwipeRefreshLayout 直接包 LinearLayout（不可滚动），
  SwipeRefreshLayout 自身不提供垂直滚动 → 第一屏之后的段（信号巡诊/雷达/首板/年度温度计）
  全部渲染了但滚不到，用户看到「只有工作台各周期/ETF/高股息」。
- 修：swipe 与 content 之间补 ScrollView（MATCH×MATCH，content MATCH×WRAP）。
  实机（R5CX73TA50W）装新包后下拉刷新 → 六、七、九段全部可见 ✓。
- 同步修正第九段文案：连板率=【反向择时】（热追板亏、冷+不追高开才买），删掉错误的「≥15%才允许追板」。
- 手机 filesDir/workbench_stats.json 已推入新版（含 by_year 19 年）。

## 2026-11-10：首板间隔×连板概率 + 盈亏比对比（统计沉淀 §58.4）

- smalltools/first_limit_gap_bt.py（新，正式脚本）：用户放宽口径「连板=未来 5 个交易日内任一日再封板」；
  17241 个涨停事件 / 11664 个 W5 首板（2008-01~2026-11，720 只）。输出
  `data/stats/first_limit_gap_bt.json`（rows[] / data 12 个视图 / vs_shortline 统一口径对比 / conclusion）。
- 五个视角：A·A2 全部涨停按 gap 粗桶与逐日（1~15 日）；B·B2 W5 首板按 gap；C 首板后首次再板日
  k=1~5 分布；D 按 k 分组收益（含前视，仅描述）；E 可事前闸门对照
  （gap × 滚动 60 日连板温度计 × 开盘溢价，逐交易日推进严格无前视）。全历史 + 2021~今 双窗口。
- 修两处口径坑：① last_lu 从面板首根起累计（原从 t=70 起会把 2008 年涨停误判成「首秀」）；
  ② `pl`(平均盈/平均亏) 与生产 `pf`(总盈/总亏) 分开输出，避免与 `data/backtest_accuracy/` 误比
  （关系 pf = pl × 胜率/(1−胜率)）。
- 结论：放宽后连板率 25.8%（严格 D+1 仅 12.2%；近5年 22.6%）；首次再板日 D+1 最高且随 k 单调下降；
  距上一涨停 gap 6~10 日峰值 37.9%（近5年 10 日 36.3%），长期沉寂 >120 日仅 19.4%；
  收益分水岭是「有没有再板」（再板组 pf 3.77~10.39，未再板 0.61），但 k 事后不可作信号。
- 可落地三闸（全部事前、未改生产链）：gap∈[6,20] + 连板率<10% + 开盘溢价≤1% →
  全历史 n=759 胜53.5%/均+3.80%/pf1.72，近5年 n=215 胜53.0%/均+3.70%/pf2.07
  （基线 1.11 / §58.3 的 F=1.57）；热期追板（J 组）连板率最高但全历史 pf 仅 1.06。
- 盈亏比对比（统一 pf 口径）：当前生产短线 0.62（usecase 57 锚点 n=32） < 首板基线 1.11~1.30
  < §58.3 F 1.57 < §58.4 G 2.07；但样本量差 2 个数量级、无资金约束，只能看方向。
- 手册 §58.4 + APK 经验笔记已同步。复现：`python smalltools/first_limit_gap_bt.py`（约 15 秒）。

## 2026-11-10：首板三闸接到「短线」（用户确认落地，统计沉淀 §58.5）

- `smalltools/first_limit_gate.py`（新，**三闸单一事实源**）：
  `lu_flags/gap_of/thermo_rate/check_premium/scan/apply_first_limit/_in_auction_window`。
  判据与 §58.4 回测同源（`_dragon_head.limit_thr`，CHG≥阈值−0.3，剔除 close≤0 与 |CHG|>21%）；
  按 `(数据末根日期, kline_store mtime)` 缓存，守护每 10 分钟一轮不重扫全池。
  asof 取**数据末根交易日**而非系统今天（盘前/非交易日不会算错）。
- 分层：T-1 选股层 = W5首板 + gap∈[6,20] + 滚动60日连板率<10%（冷期）；
  T 日 09:25~09:45 = `auction.gap_batch()` 今开/昨收−1 ≤1% 才放行（溢价闸）。
  `FIRST_LIMIT_GATE` = report(默认，只写 `data['first_limit_gate']`+日志，零改池) / on / off；
  **on 只在竞价窗口并入 `groups['短线']`**，避免 EOD 推送绕过成本闸被 APK 建仓。
- 接线：`_publish_candidates.build_candidates()` 在 `apply_auction_direct` 之后调
  `apply_first_limit(data, cache)` + 日志；`AutoQuant/build_exe.bat` 加
  `--hidden-import _first_limit_gate`（exe 直接 import，不重写）。
  **XML 有意不改**（新增信号源不是过滤既有池；挂 XML 需 APK NodeRegistry 同名注册，且溢价闸需当日开盘价）。
  **Kotlin 必须改**：按 AGENTS.md §3.2「PC 主算优先、APK 同算法独立实现」，新增
  `app/.../strategy/trade/FirstLimitGate.kt`（涨停判据/W5首板/gap/60日温度计/开盘溢价逐式镜像，
  source=`auto_local_first_limit`），接 `AutoPickScheduler.runRound()` 的本地 DAG 兜底分支，
  加 `AutoPickDaemon.isFirstLimitGateEnabled` + 设置页开关；两端结果用不同 source 前缀分开记账。
- `smalltools/first_limit_gate_bt.py`（新，正式脚本）→ `data/stats/first_limit_gate_bt.json`：
  复用 `_first_limit_gap_bt.scan/optimize_gate`，统计按交易日命中频率、收益复核、
  与生产短线台账（`pick_history_ledger.jsonl`，清洗 |fwd5|>100 毛刺）重合度。
- 实测：3299 个有首板交易日里仅 543 天(16.5%)命中、日均 1.40 只、平均空窗 5.1 日/最长 170 日
  → 低频补充源而非每日主链；命中票 pf 1.72(全)/1.98(近5年)；
  与生产短线池重合仅 32.9%（**67.1% 是增量票**）。当日 08:47 实测温度计 7.37% 冷期、命中 0；
  09:00 盘前轮保鲜补齐 11-09 全池日线后，09:13 复算命中 4 只 → 仍是低频来源。
- 验证：3 个 py 文件 py_compile 通过；离线模拟 report 不改池 / on 命中 2 只池 1→3 /
  高开 +3.5% 全被溢价闸拦截；守护 dry 轮报 `mode=report 冷期=True(7.4% n=217) 命中=0`；
  `gradlew :app:compileDebugKotlin --offline` **BUILD SUCCESSFUL**（Kotlin 镜像已编译）。
  ⚠ APK 必须重新打包安装才吃到 `FirstLimitGate.kt` 与设置页开关。
- 观察：`Get-Content smalltools\_daemon_publish.log -Tail 80 | Select-String first_limit_gate`；
  手动 `python smalltools/first_limit_gate.py [--all]`；切 on 需设环境变量并重启守护。
- 手册 §58.5 + §5 命令已同步。

## 2026-11-10：开盘封板「没炸板 vs 炸板」合格/盈利率（用户需求③④，统计沉淀 §58.6）

- `smalltools/first_limit_open_bt.py`（新，正式脚本）→ `data/stats/first_limit_open_bt.json`：
  全历史 715 只 / 3389 个「开盘立刻封板」事件，按「全天没炸板(A) / 当天炸板(B，含回封·未回封)」分组；
  买点 = T+1 9:30 open（判定 T+2）/ T 日 close 或 `(low+close)/2` 炸板均价（判定 T+1）；
  合格 ≥+0.1%（`_pick_grade.QUA_T`）/ 盈利 ≥+0.5%（2026-11-10 用户口径，1 万赚 50；
  旧 `_stats_workbench.WIN_T=1.0%` 保留一列对照，**全局常量未改**），
  同时给收盘时点、当日最高价、裸胜率、同交易日全池等权基准与**超额 pp**；含 6 个视图 + 分年表。
- 实测（0.5% 口径）：A 1261 次 合格66.1%/盈利64.9%（旧口径63.8%，超额+16.7/+19.3pp），
  但 T+1 可买进率仅 38.0% —— 可执行子集 479 次降到 47.4%/45.7%（超额 **−3.6pp**）
  → 高合格率主要是买不到的一字板贡献；B 2128 次 40.9%/39.6%（超额−1.1/+0.5pp）。
  炸板当日按区间均价买、T+1 判定：回封 66.4%/64.8%（超额 **+8.0/+10.3pp**）
  显著优于未回封 39.4%/38.3%（超额 **−8.4/−5.6pp**）。降到 0.5% 只抬高 1.1~1.6pp，结论不变。
- 关键教训：2024 年 B 组绝对合格率仅 12.9%，但同口径全池基准 13.1% → 超额 −0.2pp，
  是市场性下跌不是策略失效，再次印证 §50「必须减同口径基准」。
- 本脚本是**离线统计**，未改任何生产链/参数；首板在生产里不是单一 pipeline
  （只有 3 条短线三态链的 `n_streak_gate` 连板高度过滤节点 + PC/APK 钩子 + 离线脚本，
  详见手册 §58.6 末段），本次新增统计不接线。
- 复现：`python smalltools/first_limit_open_bt.py`；手册 §58.6 + §5 命令已同步。

## 2026-11-10：「不做腾笼换鸟」容量对照评估（用户需求③，手册 §58.7，仅评估未改生产）

- `smalltools/swap_gate_bt.py`（新，正式脚本）→ `data/stats/swap_gate_bt.json`：
  读 `pick_history_ledger.jsonl`，过滤已删除的「超短」，按 (date, period) 分组，
  对比「全量订单 / TopK 保留 / 随机 K 只 / 第 K 名之后被丢弃」的前向 5 日收益、
  胜率、好票率(≥3%)、盈亏比；台账顺序代理 DAG 分数降序。
- 实测 513 组 / 13434 笔：全量(按票等权) 0.79%/胜49.4%；
  Top6(按组等权) 0.08% vs 随机6只 −0.05%（差 +0.13pp）→ 分数排序几乎无提纯能力；
  第6名之后被丢弃 0.98%/胜50.3% **不比保留的差**；组内候选>6只占 76.0%(390组)。
  三周期 TopK 全不优于全量。⚠ 全量按票等权、TopK 按组等权，+0.7pp 不是净收益承诺。
- 结论：腾笼换鸟不产生选股 alpha，只减少样本、放大方差；其价值在仓位/风控（本回测未度量）。
  用户「选股全量记账 + 账户与精选分开 + 收盘转信号巡诊」方向合理；
  收盘链路已存在（`self_review.py` → `_stats_workbench.patrol` → APK 第五段信号巡诊）。
- 缺口与建议：现有台账**无「被换出」标记**，无法逐笔定论；先在 `refine()` 换鸟/到期分支
  落旁路台账（weakest/best/swap_margin/reason），观察 2~4 周再决定是否切生产。
- 复现：`python smalltools/swap_gate_bt.py`；手册 §58.7 + §5 命令已同步。

## 2026-11-10：2008 年起全历史信号巡诊回溯（用户需求①，手册 §58.8）

- `smalltools/review/patrol_history_bt.py`（新，正式脚本）→ `data/stats/patrol_history_bt.json`：
  读 `pick_history_ledger.jsonl`（26449 条，2008-08~2026-09）+ `kline_store` 全历史，
  按 (date, period) 分组模拟账户上限 K=3/5/6，统计「被腾笼换鸟挡掉」的票里的好票数、
  占比与收益；另按 `_stats_workbench._patrol_rows` 口径复算 D+1~D+5 巡诊 judge。
  含分年表、分周期表、漏掉好票 Top80 清单。
  **复权二次消毒**：台账 fwd5 自身未消毒（sh600809 2012-02 =95.07% 是加法复权毛刺），
  用 kline_store 复算 D+1~D+5 时把坏点剔除 676 笔，主分析只用干净样本。
- 实测台账有效 13434 笔 → 干净 **508 组 / 12758 笔**：全量均 fwd5 0.78%/胜49.4%；
  K=5 挡掉 10453 笔(81.9%)，其中 fwd5≥3% 好票 **3287 只（占全部好票 84.6%）**、好票均 +10.00%；
  保留组好票率 25.9% < 被挡掉组 31.4%；巡诊 judge 成功率 50.4%，
  被挡掉好票 **57.4% 判成功**。17 个年份逐年都有漏票，不是某年特例。
  阈值敏感性：好票阈值 1/3/5/8% 四档下被挡掉组好票率全部高于保留组，
  「全部好票中被挡掉占比」稳定 83.6~84.6%，结论不依赖阈值。
- 结论：容量/换鸟把大量好票挡在巡诊之外且被挡掉组不差（保留组好票率 26.1% < 被挡掉组 32.0%），
  支持「选股全量记账 + 账户与精选分开 + 收盘转全量信号巡诊」。
  ⚠ 被挡掉好票收益合计是等权累加，不是可实现收益。
- 口径限制：月度记录用「该月首个交易日」作代理信号日；台账无换出标记与分数；非样本外。
- 复现：`python smalltools/review/patrol_history_bt.py`；手册 §58.8 + §5 命令已同步。

## 2026-11-12：真实名单回测 + 数据新鲜度闸门 + 悬浮框/指标图（用户需求 1~5）

- `smalltools/signals/signal_list_bt.py`（新，正式脚本）→ `data/stats/signal_list_bt.json`：
  严格区分「真实名单 / PC 同口径重建 / 旧代理」三种来源，按 D+1/2/3/5/10/20 前向收益统计。
  组 = 雷达 TOP10 真实快照、指标页设备台账（`--tech`，adb 无设备时为空）、
  指标页同式历史月末 Top30（47 锚点，2023-01~2026-11）、旧代理等权 total>=100、
  同锚点全池等权基线、随机 10 只 ×200 次 bootstrap。路径含复权毛刺的样本剔除。
  实测：历史 Top30 D+5 +0.13%/46.6%/1.19、D+20 +1.83%/45.3%/1.64；
  全池基线 D+5 +0.14%/47.4%/1.17、D+20 +1.75%/47.8%/1.51；
  旧代理 D+5 **-0.19%**/44.7%/1.16、D+20 +1.13%/43.0%/1.60 →
  **代理会低估指标页，但真实 Top30 相对全池仍无稳健 alpha**。
  近期雷达 TOP10 只有 D+1 9 笔（+0.41%/55.6%/1.20），随机对照落 11 分位，样本极小仅记录。
- 结论：不把 6/7 信号打分接进 `n_orders`、不重调 `tech_signal_weights`、BOLL 触轨不进自动买卖；
  只做展示层赔率标签。口径纠错：「52.6% / +4.75%」来自 `80-100|2019` 分桶而非 MACD 单信号。
  见 `docs/经验笔记.md` 第八节 + 手册 §59。
- 复现：`python smalltools/signals/signal_list_bt.py --topk 30 --trials 200 --since 2023-01-01`
  （补设备台账：`adb pull` → `data/pick_signals.jsonl` → 加 `--tech data/pick_signals.jsonl`）。
- 同批 APK 改动（`gradlew :app:compileDebugKotlin` BUILD SUCCESSFUL）：
  · `PickAlertOverlayView.kt`：缩放倍率落 SharedPreferences、收缩态不再被撑成固定宽高、
    缩小下限从 210×170dp 放开到 120×96dp、边缘缩放移到 `onSingleTapConfirmed`
    （双击任意区域含右上角 -/▢ 都只打开 App，不误触发缩放）。
  · `DataFreshness.kt`（新）：统一日线新鲜度判定 = 全表 MAX(date) ≥ 最近交易日；
    `TrendChartTabFragment.restoreScanCache` 改「缓存日期 + 日线日期」双闸门，落后即强制重扫；
    `AutoPickScheduler.runRound` 的数据就绪判定由 `LocalDate.now()` 改 `recentTradingDay()`
    （修周末/节假日/盘前恒判未同步而跳过选股）。
  · `StockDetailFragment.kt`：「指标信号」tab 补副图标题 + 数据截至；主 K 线标题补数据截至；
    深度分析新增「📊 指标已入选」并列行（读 `pick_signals.jsonl` 真实台账，与 AI 精选行拆开）；
    顺带修今晚遗留的 `aiSelectedStockDao().getRecentDays(8)` 编译错（参数应为日期字符串、字段 `stockCode`）。
  · `TechChartKit.kt`：指标图顶部补「数据截至 + 共几张卡片」提示（用户反馈找不到图）。
  · `PipelineFlowChart.kt`：CSS 字号 12/9→14/11px + WebView textZoom 110 + 节点两行中文；
    JS 缩放设 0.72 下限（再窄改横滑）；多段文字版补 `<style>` 包裹（修 CSS 裸文本「乱码」）。

## 2026-11-12 第二轮：详情页直出指标图 / 趋势状态机纠错 / 远程暂停取消 / 缩量低市值（需求 1~9）

- 【1】`StockDetailFragment.kt` K 线子页签顺序改为「指标信号 / 量 / MACD / RSI / OBV / BB·WR /
  匹配趋势 / SAR主图」，默认 `klineSubMode=0` 进页直接显示 7 张信号副图，不再跳指标页。
  `TechChartKit.kt` / `TechIndicatorQuantFragment.kt`：关 `chart.legend`（多色 `BarDataSet`
  自动图例正是「卖」字右侧一堆红绿小方块的根因）、买卖点 `arrowSet()` 由 `▲/▼` 改红绿圆点
  （系统字体缺三角形字形→豆腐块）、`setDrawValues(false)`、禁缩放/拖拽避免与 ScrollView 抢 touch。
- 【2】`TrendPatternEngine.kt` 整文件重写：`stateOf(ascCandles)` 成为 `match()`/`isBullish()`
  单一事实源；输入必须时间正序；MA 窗口不足返回 `NaN`，不再用累计均值冒充 MA20；
  **最新一根跌破 MA5 一律看空**。修保利发展「这两天跌却绿转红且得分最高」（旧状态机
  「近 3 根任意一次上穿」优先级压过最新 K 线）。`TrendChartTabFragment.kt`：方向小图
  30×20→24×16dp、行内补「数据截至/最新涨跌/MA5·MA20/量能/状态判据」；`ScanHit.score()`
  加单票新鲜度 -150 与最新跌幅扣分；缓存需重扫时不再先铺旧行；内存池加 10 分钟 TTL；
  `saveScanCache()` 写 `asof_date`。`MiniTrendView.kt` 箭头缩小、线宽 3→2f。
- 【3】`DataFreshness.kt` 新增 `checkCode(ctx, code)` 单票判定；
  `HistoricalDataFetcher.fetchStockLatest()` 验收 `actualMax >= expectedDay` 才写 `sync_upto`
  （原来 records 非空就假同步成功）。`PcCandidateBridge.kt` 新鲜度改 `recentTradingDay()`、
  逐行读「周期」列、`auction` 改判「来源/信号来源」；`AutoPickScheduler.kt` 整轮统一交易日口径；
  `AiSelectionQualityGate.kt` 加 `periodOf()`/`seen`/`untouched` 支持四相+三态混合链，
  避免 `deleteByDate()` 误清空 PC 主算/手动/竞价候选。`HoldingsManagementNodes.kt`：
  加仓候选先过基本面风险闸（破净/亏损/高PE），发布出口按票码抑制同票 `💡` 建议
  （修「亏损/破净 + 加仓候选」矛盾通知）。
- 【4】`smalltools/screen/shrink_smallcap.py`（新，正式脚本）：缩量（上证当日量/前5日均量 <0.95）时
  扫「当日涨停 + 近 10 日内有过 ≤-8% 大跌」超跌反包票，按腾讯**实时**总市值升序给分
  并并入短线候选。`fund_guard.py` 加 `volume_shrink()` / `regime_params(shrink=)` /
  `apply_fund_guards(small_cap_boost=)`：缩量档 `min_cap` 100/120→30 亿、关龙头加权、
  市值分位最低 35% +0.08；正常量能零影响。`_publish_candidates.apply_fund_gate()` 传 cache
  + ③a 接 `merge_into()`。**顺带修真 bug**：`load_market_cap_map()` 缓存无限期复用
  （东山 3427 亿 vs 实时 1791 亿、剑桥 769 亿 vs 实时 452 亿）→ 加 6 小时 TTL。
  当日实测全池 726 只命中 9 只：剑桥科技 452 亿（第 2，87.5 分）、东山精密 1791 亿
  （第 8，72.5 分），已追加 `data/push_latest.json` 19 列主表（共 14 行，原有 5 只保留）
  并上传 COS。机器可读 `data/stats/shrink_smallcap_scan.json`；手册 §60 + 经验笔记第九节。
  **双端镜像（AGENTS.md §3.2）**：APK 新增 `ShrinkSmallCapGate.kt`（一比一同式，读本机
  `daily_snapshot.marketCap` / `sh000001` 量能，source=`auto_local_shrink_smallcap`），
  接 `AutoPickScheduler.runRound()` 本地 DAG 兜底分支 + `AutoPickDaemon.isShrinkSmallCapEnabled()`
  开关（默认开）。改任一端必须同步另一端。
  ⚠ 未做样本外回测、不承诺胜率；全部命中票当日涨停，按 §58 不追次日高开。
- 【5】`PickAlertOverlayView.kt`：删「⚠ 选股 / 做T 悬浮提醒」标题与「收起」按钮
  （已有 -/▢ 缩放）、「数据生成 …」去掉 `.本机选股` 后缀、主表标题简化、底部提示更新。
  `PickAlertStore.kt`：按 `auto_pc_*`/`auto_auction_*` 前缀写 `origin` 与真实 `localLabel`
  （`PC 主算 / 本机兜底 / PC主算+本机兜底`），修「本机选股」与「APK 自动选股」同内容的
  误导标签 —— 用户口径「本机选股应该是 PC 端」。
- 【6】`RemoteControlPanel.kt`：默认停在「📥 下载」；点击任一任务后出现「⏸ 暂停 / ✕ 取消」，
  暂停 = 中断本次传输并保留「▶ 继续」重跑，取消 = 清状态并恢复按钮。
  **不是 OkHttp 级真正挂起**。`CloudSyncManager.downloadJsonTo()`：加 `isActive` 检查
  + `.tmp` 原子替换 `renameTo()`（失败回落 `copyTo`），取消/异常删 tmp，避免写坏 JSON。
- 【7】`AutoQuant/autoquant/remote_control.py`：修 adb 广播与 APK `CommandReceiver` 对齐
  （action `com.chin.stockanalysis.CMD`、`--es command`，`force`/`kline` 附加参数），
  此前 action / `-e cmd` 不匹配导致 PC 远程命令长期空转。
- 【8】数据新鲜度「现成工具」核实确实存在且已执行：
  `smalltools/ingest/update_cache_inc.py --force --workers 30`（725/726 成功，`sz000831` 单票失败，
  kline_store 最新仍 2026-11-11）、`cloud_upload_db.py` / `push_bundle.py` /
  `verify_market_db.py` / `AutoQuant/autoquant/data_freshness.py` / `remote_runner.py`。
  `smalltools/first_limit_gate.py` 顺带修：北交所涨停毛刺阈值 `max(21, th+1)`、
  竞价窗口拿不到溢价时 `on` 档标 `premium_pending` 并跳过（不再无条件放行）。
- 【9】设备已连（adb 有设备）：`adb exec-out run-as com.chin.stockanalysis cat
  files/pick_signals.jsonl` → `data/pick_signals.jsonl`（2366 行）→ 重跑
  `python smalltools/signals/signal_list_bt.py --tech data/pick_signals.jsonl --topk 30 --trials 200
  --since 2023-01-01`。指标页真实名单 531 行：D+1 +0.46%/46.5%/1.78、
  D+2 +0.62%/52.9%、**D+5 +1.06%/58.1%/1.48 (n=105)**；历史同口径 Top30
  D+5 +0.13%/46.6%/1.19、全池基线 +0.14%/47.4%/1.17。
  ⚠ 设备台账只覆盖 2026-10-31~11-09 单段反弹行情、D+5 仅 105 笔已走完样本，
  **不推翻「无稳健 alpha」结论**。`signal_list_bt.py` 结论改为按台账是否存在动态生成，
  并修掉硬编码「adb 无设备」文案；`docs/经验笔记.md` 第八节 / 手册 §59 同步刷新。
- 验证：`gradlew :app:compileDebugKotlin` BUILD SUCCESSFUL（24s）；`py_compile` 覆盖
  `_shrink_smallcap/_fund_guard/_publish_candidates/_first_limit_gate/_signal_list_bt/_sector_quote`。
  ⚠ APK 所有 UI/Kotlin 改动需**重新打包安装**才在设备上生效。

## 2026-11-12 第三轮：仅主板全局开关 / 板块搜索 / 雷达刷新闪烁 / exe 同步（需求 1~4）

- 【1】「仅主板 开/关」全局唯一状态源：`QuantWorkbenchState.mainBoardOnly` 升级为带广播的
  共享属性（`observeMainBoard` / `bindMainBoardSwitch`）；公共 `QuantUiKit.radarBar` 胶囊
  与 `topBar`/`controlBar` 的 Switch 全部读写它；六个雷达子页（雷达TOP10/ETF/高息/抄底/
  因子/指标）的私有 `onlyMain`/`dipOnlyMain` 改成计算属性；工作台、周期页、自选、备选池、
  策略列表、AI 分析各自建的 Switch 统一 `bindMainBoardSwitch`，过滤口径全部读共享值。
  任一切换即时广播给所有已建页面（WeakReference + detach 注销）。
  ⚠ 用户强调「只是这个开关哈」：`pos120`/`BoardPosGate` 完全未动；
  `PipelineConfig.onlyMainBoard` / `DataFeedConfig.onlyMainBoard` 是 DAG 节点与单次查询参数，
  由 XML/调用点显式指定，不属这个 UI 开关，保持原样。
- 【2】板块搜索 + 搜索跳 AI 的 bug：
  · 根因：`FuzzySearch.score` 早预留 `vararg tags`（板块标签 480 分），但六页 `fields`
    只给 `[code,name]`；雷达页甚至只做 `String.contains` → 输入「消费」「消费电子」
    「光」「光通信」必然无结果。ETF 页 `onSubmitText` 绑了 `submitSearch()` →
    `MainActivity.switchToChatAndSend()`，点搜索就跳 AI 对话框。
  · 单一事实源：PC `data/board_index.json`（102 行业 + 18 概念 + 20 子行业）→
    `smalltools/sync_board_index.py` 同步精简副本到 `app/src/main/assets/data/board_index.json`；
    APK `util/BoardIndex.kt` + `util/StockSearch.kt`，exe `autoquant/board_search.py`。
    两端都把个股所属板块名作为 tags 交给搜索，并显式显示「板块：消费电子(10) · …」。
  · 公共 `QuantUiKit.radarBar` 加板块提示行（六页统一），`BoardIndex.ensure()` 在控制条
    构造时加载一次；六页 `FuzzySearch.*` 统一换成 `StockSearch.*`。
  · ETF 页删掉 `switchToChatAndSend`，搜索只在本页筛选/展示；需要问 AI 请去聊天页。
- 【3】雷达 TOP10 刷新「中间闪一下」：`AmbushFragment.loadTop5` 协程里仍有
  `body.removeAllViews()`（注释说不再清空但代码没删），之后还有 suspend 的 `applyFilters`
  （内部切 IO 查实仓）才重绘，且 `renderRows` 二次清空逐行 add → 空白中间帧。
  修：删掉异步前清空；`renderRows` 先在**离屏容器**构造完整表格，再一次性替换内容区
  （同帧、无挂起点）；空结果也走 `renderRows(emptyList())`，不留旧表。
  页面结构（控制条/状态行/tab/搜索）仍只在 `onCreateView` 建一次，不复建。
- 【4】同步 apk 与 exe 的功能（按 `apk-ui-style` §6 功能对齐口径）：
  · exe `gui_kit.py` 加 `main_board_only/set_main_board_only/observe_main_board` 全局状态，
    `control_bar`/`radar_top_bar` 的「仅主板」接入广播（pos120 保持独立）。
  · `ambush_tab.py`（雷达TOP10）与 `factor_tab.py` 补上 §9 公共控制条
    （时间/仅主板/pos120/搜索/刷新），此前这两页没套模板；雷达表新增
    仅主板 + pos120 + 板块搜索过滤与状态行板块提示。
  · `dip_tab.py`/`etf_tab.py`/`dividend_tab.py` 的 `_filter` 由
    `q not in (name+code)` 换成 `board_search.matches(q, code, name)`，exe 也能搜板块。
  · 关于另一种解读「两端数据同步功能」：入口仍在 `app.py:_sync_now()`（状态栏云端同步）、
    `autoquant/remote_control.py`（PC 服务端，无对应 GUI Tab）、
    `msg_consumer_tab.py`（APK↔PC 消息消费）；本轮按功能对齐执行，未改同步链路。
- 验证：`gradlew :app:compileDebugKotlin` + `assembleDebug` BUILD SUCCESSFUL；
  `py_compile` 覆盖 exe 7 个改动文件；离屏构造 `AmbushTab()`/`FactorTab()` 成功，
  雷达表 5 行、仅主板广播（雷达页关 → 因子页同步关）通过；
  `board_search.sector_hint('消费')` = 消费电子(10)·消费-家电(3)·消费-白酒(2)，
  `'光'` = 光伏设备/光学光电子/CPO光模块/光伏/光通信/新能源-光伏。
  ⚠ APK 需重新安装 `app-debug.apk` 才生效。

## postmortem_agents.py（2026-11-13 新增）

多 Agent 深度复盘（`refer_docs/quant-agent-deep-postmortem-framework.md` v3 的 MVP 落地）。
数值全部由代码计算，LLM 只做语义归因（假设/质量评估/链路自检/进化提案）。

- 输入：`data/selection_records/engine_live/pick_ledger.jsonl`（PC 守护批次）+ `data/apk_picks/orders.jsonl`（APK 选股归档）
- 快照：kline_store 前向 1/3/5/10 日收益 + 超额（vs sh000001）+ 带 -5% 硬止损的路径收益
- 状态：确定性 regime（20 日趋势 / 20 日年化波动率的滚动分位 / 成交额偏离），逐 asof 取最近交易日，无未来函数
- 预归因：周期 x 趋势 x 波动 分桶（n / 均值 / 胜率 / 盈亏比）
- 反事实（代码重算）：跳过「下行+高波」/ 只做最强周期 / 紧止损 -5% / 只买距 60 日高 -20%~0
- 多 Agent：择时 / 选股 / 风控 / 反事实 归因官 -> AQA 置信度+打回 -> SCL 链路自检 -> 进化提案（白名单参数单变量）
- 产出：`data/postmortem/ledger.jsonl`（证据账本，可回填实验结果）+ `docs/refer_docs/postmortem_YYYYMMDD.md`
- 用法：`python smalltools/ai/postmortem_agents.py --days 120`（纯规则，零 LLM）
  `python smalltools/ai/postmortem_agents.py --days 120 --llm auto`（走 AutoQuant/autoquant/ai_config 的 provider）
  ⚠ ai_config 的模型字段是 `default_model`（不是 `model`），key 不全时脚本会自动退化为规则归因并打印原因。

## ma_stack_bt.py（2026-11-14 新增）

均线多头排列（MA5>MA10>MA20>MA60）前向收益回测，回答「选股是否该全部改成多头排列」。
- 全池 726 只 / 每 5 个交易日采样 / 前向 5·10·20 日 / 剔除负价与 |日涨跌|>21% 坏点 / 无未来函数
- 分组：多头 vs 非多头、pos60 位置档、排列x位置、按年、按年x排列x位置
- 产出：`data/stats/ma_stack_bt.json`；结论写 `docs/量化统计与算法手册.md §61`
- 结论：多头排列只抬均值不抬胜率（47.1% vs 49.4%），2022/2023/2026 反而更差；2026 最差格=多头+中位(f20 -2.31%)，最好格=非多头+低位(+0.30%)。不要当硬门槛。
- 用法：`python smalltools/ma_stack_bt.py --step 5 --start 2015-01-01`（`--since 2021-01-01` 只看近年）


## dip_right_side_bt.py（2026-11-14 新增）

抄底「右侧确认」对照回测：左侧(不确认) vs 今日翻红 / 收盘>MA5且涨 / >MA10且涨 / 加放量，前向 5·10·20 日 + 5日破低率。
- 语料：kline_store 720 只 × 2018 起，超跌事件 = 截至昨日连跌≥4 且连跌段跌幅≤-10%（25909 个）
- 产出：`data/stats/dip_right_side_bt.json`；结论写 `docs/量化统计与算法手册.md §62`
- 结论：右侧确认硬剔除**不如保留左侧**（5日 +1.16%/50.8% vs +1.58%/52.7%），只能做软标记；
  同时定位并修掉 PC `dip_stock_signal` 的 `rightSide 恒 False` bug（连跌含今日 vs 要求今日涨 互斥）。
- 用法：`python smalltools/dip/dip_right_side_bt.py --start 2018-01-01 --step 1`

## slope_position_bt.py（2026-11-14 新增）

做T 仓位口径回测：个股 MA20 斜率档（加速/衰减/走平/下行/破位）× 所属板块基准指数三态 × 放量，
前向 5/10 日均值·胜率·盈亏比 + 未来 5 日 MAE 与「跌≥5% 概率」。
- 产出：`data/stats/slope_position_bt.json`；结论写 `docs/量化统计与算法手册.md §64`
- 结论：①「上涨但斜率衰减」均值最差 / MAE 最差 / 破5%率最高 → 走平该降仓（非清仓）；
  ②「破位→只留1~2成」不成立（破MA60+放量 +1.46%）；真正危险 = MA60 上方 + 板块指数下行 + 放量滞涨；
  ③ 基准指数必须按板块（创业板下行时个股加速上涨也是 -0.61%/胜41%）。
- 用法：`python smalltools/bt/slope_position_bt.py --start 2018-01-01 --step 3`

## strategy_router.py（2026-11-14 新增）

走势 → 算法路由 + 仓位算法（1/4 凯利 / 固定风险 / 正金字塔加仓 / 倒金字塔减仓）。
- 依赖 `_t_position`（趋势/斜率档/板块基准指数/量比），输出 {algo, keep_pct, cap_pct, add_plan, line}
- 六种算法：TREND_FOLLOW / SCALE_OUT / INTRA_T / PANIC_REBOUND / LEFT_DIP_WAIT / STAND_ASIDE
- 已接入 `_t_range.build_plan` → `data/t_plans/<date>.json` 的 `algo` 字段；APK 镜像 `PositionAdvice.route()`
- 结论表写 `docs/量化统计与算法手册.md §65`
- 用法：`python smalltools/screen/strategy_router.py 600141 300750`（不带参数=全部持仓）

## algo_ab_bt.py（2026-11-14 新增）

算法级 A/B：同一批走势样本，分别跑 持有(HOLD5) / 趋势跟随(TREND) / 倒金字塔减仓(SCALE_OUT) /
只做T(T25、T10) / 恐慌隔日卖(PANIC_T1) / **路由当前会做的(ROUTER)** / 空仓(CASH)，
用实测收益校验 `_strategy_router` 的「走势 → 算法」映射是否真选对，并把每格期望补进路由表 `EXPECT`。
- 语料：kline_store 717 只 × 2018 起 × 每 3 日采样（≈60 万样本），5 日前向，扣 0.16% 双边成本（按暴露摊销）
- 分组：走势档（`_t_position.slope_stage`）× 板块指数三态（`_market_env.state3`，按代码前缀映射）
- 同源保证：走势分档/板块映射逐样本与生产函数对比（启动自检 `stage_drift` 必须 = 0）；
  路由决策直接调 `_strategy_router.pick_algo`（从 route() 抽出的纯函数）
- 产出：`data/stats/algo_ab_bt.json`（rows / summary / rules）；结论写 `docs/量化统计与算法手册.md §66`
- 结论：①指数强势格 TREND 全胜、跌透格 TREND 全输（拿住更肥）；②破位+跌透 HOLD5 +1.03% 是全表最肥格，
  破位不该一律减仓；③走平前兆减仓只降波动不变正期望（ratio 与 HOLD5 完全相同）；④只做T 在 15 格 ratio 全最高，
  平衡点只需捕获 2.8~4.6% 日均振幅；⑤破位放量后「机械 T+1 出」最差（+0.10% vs 拿5日 +0.95%）。
- 用法：`python smalltools/bt/ab/algo_ab_bt.py --start 2018-01-01 --step 3`

## watchlist.py（2026-11-14 新增）

观察池：**看好但还没买、等时机**的票单独放一处（与持仓分开，不混）。

- 数据 `data/picks/watchlist.json`（[{code,name,note,target_low,target_high,source,added}]）
- 档位与做T计划**同源**：直接调 `_t_range.predict_range`（20日振幅中位 + 上行占比），
  所以观察池显示的「低吸区」= 做T计划里的低吸区，不会两套数。
- 结论分档：`到手价`（到你设的目标价）/ `低吸区`（≤pred_low）/ `接近`（≤pred_low×1.02）/
  `中位` / `高抛区`（≥pred_high，别追）/ `无现价`（取不到实时价，**不回落昨收**）。
- CLI：`add <代码> --name 名称 --note 备注 --low 目标买入价` / `list` / `check` / `rm <代码>` / `path`
- 入口：exe「我的工作台 → 持仓 → 观察池」tab（`WatchlistTab`），与 CLI 共用本模块。
- 配套「锁定」：持仓 `data/_holdings.json` 的 `core`/`locked`（exe「🔒 锁定/解锁」按钮）＝
  程序完全不碰（`_t_range.batch` 跳过、APK `is_core` 跳过做T/止损/削仓）。

## qmt/qmt_live.py（2026-11-19 新增）

QMT 实盘持仓（`qmt_live` 账户，银泰证券）独立事实源 + 边界转换：
- 事实源 `data/_qmt_live_positions.json`（**不被 APK 镜像全量重建覆盖**）；
  `_holdings_mirror_apply.apply()` 末尾调 `merge_into_view()` 把它并回 `_holdings.json` +
  `holdings_accounts.json`（单向 QMT→PC，账户标签 `QMT实盘·银泰证券`）。
- 代码格式：xtquant 返回 600000.SH → 统一经 `core.trading.instrument.to_secid` 转内部 sh600000
  （`_trade_gateway.QmtGateway._do_query_positions` / `QmtAdapter.positions()` 已修，
  此前直接塞 QMT 码导致下游取不到数据）。
- APK 端 `HoldingsAccountStore.ID_QMT_LIVE` 注册为只读固定账户。
- **PC→APK 下发（2026-11-19 补）**：`_push_bundle.build()` 加 `items.qmt_holdings` 段（读事实源），
  `--sync`/`--merge` 成功后 `publish_push_bundle("qmt_live_sync", force=True)` 立即推；
  APK `PushBundleIngest.signatureOf()` 纳入该段指纹、`consumePushQmtHoldings()` 按
  (accountId=qmt_live) 全量覆盖写 real_positions（**不走 refine() 模拟建仓**，卖出票不残留）。
- CLI：`--sync`(查QMT写事实源+推APK) / `--merge`(并回视图) / `--show` / `--selftest`(mock 测试)。

## qmt/qmt_fills_apply.py（2026-11-19 新增）

完整版 QMT 成交回报 → qmt_live 持仓闭环（补上此前 fills.json 只显示不回写的缺口）：
- QMT 内置策略 `passorder` 时把买卖方向编码进 userOrderId(`B|`/`S|`)，`deal_callback` 带 side 写 fills.json；
- 本模块读 DEAL 回报（已挂 `_holdings_flow_daemon.run_once()` 每轮自动跑）：买加权成本/卖减仓，
  更新 `data/_qmt_live_positions.json` → merge 进 PC 视图 → 推 APK；按订单 id 去重(`_qmt_fills_applied.json`)。
- CLI：`--dry`(只看不写) / `--selftest`(mock 买卖+去重，已隔离不污染生产COS)。
- ⚠ 部署：QMT 内置策略脚本须用最新版 `core/qmt/WBO.py`（带 side 编码）。

## _watchlist_sync.py（2026-11-19 新增）

APK 用户备选池 → PC 备选池**单向**同步：APK 用户新增股票（手动/搜索添加）后
`CloudSyncManager.autoSyncWatchlistFromUi()` 立即把 user_watchlist 用户主动票 PUT 到 COS
固定键 `stockanalysis/quant/watchlist_latest.json`；PC `cloud_download.sync_holdings_if_changed()`
每轮守护（10分钟）读固定键 → 本模块 `apply()` 按代码合并进 `data/picks/watchlist.json`（source=apk）。
- 只同步用户主动 source（manual/search_add/sector_search/apk），程序选股(midterm/shortterm)不进；
- 只增不删、PC 手工票保留；绝不回写 APK（防环路）。
- CLI：`python smalltools/_watchlist_sync.py`（COS 拉取合并）/ `--file X`（本地 JSON 离线测试）。
- APK key 可在 `cloud_sync.watchlist_key` 覆盖。

## _watch_resonance_buy.py（2026-11-16）

关注池「低位强共振」建仓 + APK 通知。读 `data/picks/watch_pool.json`（明日关注池，7 只票）。

判据（全满足）：个股买点共振 >=3（7 信号 ±2 日扩散、末根/近端直接数、不压缩） + pos60 <=55% + 现价 <= 当日均价
+ **大盘闸**（传统/高息看上证、688 看科创50、300/301 看创业板；大盘跌破 MA20 且无买点共振则跳过）
+ 未在模拟盘持仓 + 今日未建仓（状态 `data/_watch_pool_state.json`）+ 单日 <=3 只。

动作：PaperGateway 模拟盘买入（`data/_paper_account.json`）+ push_channel 推送（微信群 + APK 中继）。
真单需 `--live` 且 `TRADE_LIVE=1`（默认不开）。

用法：`--check` 只检测 / `--run` 执行（自动限交易时段，`--force` 强制）/ `--status` / `--install-task` / `--remove-task`。
计划任务名 `StockAnalysis_WatchPoolBuy`（交易日 09:35-14:55 每 10 分钟）。


### bench_gate.py  大盘闸（双端统一，2026-11-16）
基准：688→科创50 / 300·301→创业板 / 其余→上证（缺日线回落上证）；放行 = 基准买点共振≥2 档 **或** 站上 MA20。
共振口径不压缩（idx∈[n-1-2, n-1] 直接数信号），窗口 120 根（与 APK 一致）。
调用：usecase_pipeline.generate_orders（benchGate=on/report/off）、_watch_resonance_buy。
用法：python smalltools/screen/bench_gate.py sh600141 sz300750 → 打印每只票的基准判定。

### add_kline_codes.py  池外票补日线（2026-11-16）
python data/add_kline_codes.py --from-watch --from-holdings / 直接给代码。
把关注池/持仓里不在 kline_store 的票（如伊利 sh600887）抓全历史 merge 进 store（按 date 去重、只增不删）。
⚠ 守护在跑时会用内存旧 store 覆盖 → 先 daemon_ctl.py restart all 再补，补完再重启。

### open_lock_leader.py  9:30 封板龙头 / 板块真龙头确认（2026-11-16）
读东财涨停池（含首次封板时间 fbt），筛「开盘即封」（fbt≤09:30:59），按行业聚合成梯队：
涨停家数≥3 + 开盘即封≥1 + 最高连板≥1 + 炸板率≤50% → 判为「真龙头板块」，给龙头/跟随票/对应 ETF。
输出 data/open_lock_leader.json。用法 python data/open_lock_leader.py [--date 20261114]。

### resonance_hold_vs_t.py  共振「做T vs 持有」回测（2026-11-16）
8.3 万事件的结论见 docs/量化统计与算法手册.md §65。状态机记账（含卖飞/被套），叠加对应基准指数同期收益。
用法 python smalltools/resonance_hold_vs_t.py [--since 2019-01-01] [--min-strong 3] [--t-ratio 0.3]；
结果 data/stats/resonance_hold_vs_t.json。
### resonance_gate.py / resonance_gate_run.py / ResonanceGateNode.kt  个股买共振闸（2026-11-17）
用户口径：短线只在「有买点共振、且买共振后还没出现卖点共振」的票里选。
PC 算法单一事实源 = resonance_gate.py（state_of_snaps/res_maps，7 信号 ±2 日扩散、
min_strong=3 / fresh=10 / lookback=120，与 APK TechSignalEngine 同判据）；
DAG 适配 = resonance_gate_run.py（resonance_gate 节点，mode=report/boost/filter，env RESONANCE_GATE 覆盖）；
APK 镜像 = strategy/topology/nodes/ResonanceGateNode.kt + NodeRegistry 注册。
接线：三条三态短线链 n_d5gate -> n_resgate -> n_lc_boost（默认 report 只记录）。
2026-12-26 信号日口径统一（二次细化）：`signal_day_ok`（**信号日当天 买>=min 且 当天卖=0**；同日出现卖点→买点失效），`next_day_invalid`（次日出现卖点且收盘下跌<信号日收盘→前日买点失效）；卖侧对称（卖>=min且当天买=0；次日买点+上涨失效）。只看信号日当天，信号日之后不做「无卖共振」后视过滤。state_of_snaps 用原始逐日计数（_res_maps(min_cnt=1)）判 active_buy 并返回 signal_buy/signal_sell；APK ResonanceAlgo/ResonanceGate/ResonanceGateNode/WboShort/ResonanceAmbushKit/ResonanceTradeAlgo/TTradeEngine/AutoPickScheduler 同口径（gradlew compileDebugKotlin 通过）。
2026-12-26 三次修正（时间差 Δ，覆盖「整天反向=0」）：不是整天买/卖=0，而是**出现共振时刻 T±Δ 分钟内反向=0**；同日 Δ 外的反向信号允许（不同时刻、另一段日内节奏，不否决先前共振）。`TIME_DELTA_MIN=10`（≈2×5min K 周期，env `RES_TIME_DELTA_MIN` 覆盖），PC `resonance_gate.signal_ok_timed` + `resonance/resonance_time_gate.py`（QMT 60s DAT 重采样 5min K，同 7 信号），APK `ResonanceAlgo.TIME_DELTA_MIN/signalOkTimed` 镜像；日线无时间戳时保守退回当天反向=0。标定产物 `data/stats_archive/resonance_time_delta_588170.json`，手册 §252 第1条。

### resonance_timing_bt.py  共振买入时效 x 保鲜期全市场回测（2026-11-17）
回答「买共振出现后多少天内买入最优」「未卖共振过滤是否有增益」。全池 95 万事件，
结论见 docs/量化统计与算法手册.md §64。用法 python smalltools/resonance_timing_bt.py；
输出 data/stats/resonance_timing.json。

### resonance_pipeline_bt.py  共振闸位置 x regime A/B（2026-11-17）
对比 screen（闸在 n_d5gate->n_lc_boost）vs order（闸只作用于最终订单）两位置，
按牛市/熊市/震荡分桶。用法 python smalltools/resonance/resonance_pipeline_bt.py --count 40；
输出 data/stats/resonance_pipeline_bt.json。

### resonance_range.py / resonance_order.py / resonance_executor.py  共振动态挂单→真实下单（2026-11-18）
用户口径：卖共振前不卖；买价按实时趋势两手准备（向下挂低吸档、向上挂中档、尾盘上调抢成交）。
- resonance_range.py：低吸区间预测（复用做T振幅中位+up_share，上界锁MA10/MA20更低者下方，绝不追高）。用法 python smalltools/resonance/resonance_range.py sh600188 [--idx 62] [--strength 4]。
- resonance_order.py：动态挂单决策（实时价≤下沿 BUY_NOW / 趋势向下 ORDER_LOW / 向上 ORDER_MID / 尾盘≥14:30 ORDER_TAIL）。用法 python smalltools/resonance/resonance_order.py sh600188 [--price 17.5] [--hm 10:30]。
- resonance_executor.py：真实下单执行器（候选有效性过滤→动态挂单→_live_trade_switch三闸→_trade_gateway qmt/paper；卖共振→次日开盘卖）。用法 --check（只看候选）/ --dry（paper记账）/ 默认走闸；--sell（卖信号）。台账 data/resonance_orders.jsonl。已挂 publish 守护每轮（默认 paper，三闸全开才真单）。
- 全池实证 data/stats/resonance_order_bt.json：动态挂单胜率54.2%/+1.71%（vs 收盘买39.4%/+0.50%），有效性过滤后+1.85%；成交率30%。口径对比 data/stats/resonance_pnl_method.json。

### resonance_config.py / resonance_quality.py / resonance_trade_tab.py  共振交易控制台（2026-11-18）
PC exe 专属（APK 不真实下单）。配置单一源 data/resonance_config.json（GUI 可改：仓位上限50000/半仓0.5/股价≤50/只做1只）；
resonance_quality.py 候选评分 = 0.35趋势+0.35有效性+0.20基本面代理+0.10共振强度，只选最优一只；
resonance_trade_tab.py = 雷达→共振交易 tab（仓位/持仓显示+可改参数+候选质量+三模式 WEB_SIM/API_SIM/API_LIVE）。
用法 python smalltools/resonance/resonance_config.py [--set capital_limit=30000 position_ratio=0.6]；默认可用=50000×0.5=25000。

### bt_regression_select.py  选股链路回溯验证（2026-11-19）
删除板块轮动/预备队/关注池脚本后的回归自检：core模块import、8信号(含TREND)、埋伏近5日、候选评分、
groups结构、push_latest无rotation/prepared，6项全PASS。
用法 python smalltools/bt_regression_select.py。

### bugfix_ab_bt.py  串码脏数据收益对照（2026-11-20）
在干净 kline_store 人工注入 11-13 平安银行串码脏点(×300)，对比消毒前后共振买点/ATR。
结论：199只中57只(28.6%)共振买点被脏点吞掉，消毒后恢复；ATR 中位膨胀 922.9 倍。
用法 python smalltools/bt/ab/bugfix_ab_bt.py；输出 data/stats/bugfix_ab_bt.json。

### resonance_dedupe_ab.py  同族摆动指标去重 A/B（2026-11-20）
参考外部文档「多指标共振买卖点体系」的同族去重(WR/RSI/SKDJ取max)+RSI6>80否决，
全池700只 A/B 对照（信号预计算5变体共享）。结论：两改动均无提升——
baseline(现状阈值3) 均+1.021%/稳健+0.607%/盈亏比1.84 全面优于去重变体(1.72~1.81)，
RSI6>80否决与baseline完全一致(买点天然不在超买区)。按「有提升才改」约定不改生产。
用法 python smalltools/resonance/resonance_dedupe_ab.py [--max-codes 700]；输出 data/stats/resonance_dedupe_ab.json。
分析全文 docs/refer_docs/20261120_多指标共振买卖点体系.md。

### reversal_signal_bt.py  底部反转形态收益回测+接选股链（2026-11-20）
验证用户「下跌中继 vs 触底反弹」疑问。_reversal_patterns.detect(R1双锤子/R2早晨之星/R3吞没/R4岛形/R5V形/R6圆弧底)。
全池400只/7.9万采样结论：**纯形态 T+10 +1.879%/胜51.1%/PF1.47**（有alpha）；
加趋势闸反而毁信号(T+10 +0.375%)；高分形态(≥4)最差(T+10 -0.158%)——形态是超跌左侧信号，不叠右侧趋势确认。
据此把形态信号接进 usecase_pipeline._reversal_score（≥250根时detect命中加REVERSAL_BONUS，不硬闸不加权）。
用法 python -u smalltools/bt/reversal_signal_bt.py [--max-codes 150] [--step 3]；输出 data/stats/reversal_signal_bt.json。

### _wave_allow_ab.py / resonance_trend_filter_ab.py  下跌趋势买点过滤A/B（2026-11-20）
用户质疑下跌票(江化微/剑桥科技)为何出买点。根因：PC wave_allow=True(_resonance_executor:227-237)放行
下跌趋势+共振≥3+折价≥1.5%；APK共振=数信号≥2/3无趋势判断。
A/B结论：共振≥4无提升(均+0.994%→+0.961%)；一刀切排除下跌误杀跌透反弹(均+0.982%→+0.894%)；
trend_gate通过最优(盈亏比1.84)但样本砍58%。按「有提升才改」未动选股口径。
用法 python -u smalltools/_wave_allow_ab.py / resonance_trend_filter_ab.py。

### _trend_pattern_signal_bt.py  匹配趋势图作为共振信号有效性回测（2026-11-20）
复刻 APK TrendPatternEngine.match（三白兵/看涨吞没/锤子线/上升趋势）逐日扫描。400只/7.9万采样：
纯形态T+10 +0.967%/稳健+0.532%；形态+共振双确认稳健+0.566% 不如现有共振基线+0.577%；
空头状态（下跌图）买入T+10仍+0.790%——不能当卖点。结论：不加入共振（与TREND信号重复，无增益）。
用法 python -u smalltools/_trend_pattern_signal_bt.py；输出 data/stats/trend_pattern_signal_bt.json。

### 形态接选股链A/B结论（2026-11-20）
_phase_chain_bt 三态链16锚点：形态加分ON(15) fwd10 -2.48% vs OFF -1.69%，bonus=5也无改善，候选重合率0%。
形态票单独有效但塞进DAG排序会挤掉更好的票。usecase_pipeline 形态分支加 REVERSAL_PATTERN 开关默认off
（原连跌/急跌加分15不变）。A/B: REVERSAL_BONUS=0/15 关全部；REVERSAL_PATTERN=on 单开形态。
- \_wave_priority_bt.py\：wave_allow 特征票主动优先验证（下跌+深折价+共振 vs 普通共振买点，2024起全池）。\--max-codes 500\ → \data/stats/wave_priority_bt.json\。实测 wave 均+1.66%/胜53.2% vs normal +1.02%/42.7%，支持主动优先找 wave 特征票；结论见 docs/量化统计与算法手册.md §44。
- \qmt/qmt_probe.py\：QMT 共振策略链路自检（写探针单到 orders.json，看 60s 内是否生成 fills.json）。7.5s 内出 BLOCKED 回执=策略在轮询、链路通；不出=策略未运行。自动备份/恢复 orders.json，探针单必被安全闸门拦、不真下单。
- `qmt/qmt_snapshot.py`：读 QMT 内置策略导出的 market_snapshot.json（指数实时价），is_fresh/last_of/index_line；外部xtquant连不上时的间接实时通道。
- `sort_policy_bt.py`：排序策略A/B/C回测(纯质量/质量+wave/wave优先档)，每日候选选top1对比前向5/10日；结论纯质量分胜，见手册§45。
- `limit_up_resonance_bt.py`：超跌+涨停+共振5+次日低吸挂单回测，回答「挂树上」概率；2022起。
- `distribution_risk_bt.py`：拉高出货识别判据统计（急拉后上影/放量/高位/RSI分组对比后10日收益），8266事件证明区分度有限→降权非否决；结论见手册§46。
- `select_t_combo_bt.py`：共振选股+持仓做T组合回测（每日选1/最多持3/最长10日，T按T-1预测区间双边界触达计）；2022起300只纯持有+0.425% vs 叠加T+1.10%。
- `qmt/qmt_demo_flow.py`：QMT完整链路演示(选股→挂单→撤单)，开QMT_SIM_BRIDGE不碰TRADE_LIVE；需QMT策略运行。
- `july2026_abc_bt.py`：2026年7月暴跌ABC浪闸门回测（科创50-29.7%/创业板-24.5%），A浪-5.52%/B浪20日+8.82%/C浪+4.58%胜73%；发现gate_of全程放行形同虚设，见手册§48。
- `crash_circuit.py`：暴跌熔断清仓算法(单日-3%/3日-6%清仓,站上MA5+共振恢复)；R2回撤-20.8%→-2.3%，见手册§49。
- `abc_wave.py`：ABC浪ZigZag识别(摆动点构成A/B/C调整浪+买卖点信号)；7月创业板A浪-21.6%/C浪-12%验证，见手册§49。
- `crash_circuit_bt.py`：熔断清仓三规则回测(R1现状/R2大阴线/R3严格)，2026年7月暴跌验证。
- `crash_auto_exit.py`：PC熔断自动清仓(CRASH_AUTO_EXIT=1才启用,默认关)，备份后写回_holdings.json，已接daemon；见手册§49.3。
- `user_timing_combo_bt.py`：综合择时验证；卖出=触上轨后破中轨+OBV空头(10日-0.23%/胜44.6%)。
- `qmt/qmt_data_source.py`：QMT反转桥接数据源，优先读QMT导出kline_export.json，回退kline_store；见手册§52。
- `qmt/qmt_pool_export.py`：导出我们的备选池/龙头/持仓到pool_export.json供QMT取K线(66只)；已挂守护每轮；--include-midcap含805中盘。
- `huabao_bb.py`：华宝BB=BIAS(6)乖离率拐头信号(用户MA19.56时BB=-3鉴别)，超卖<-6拐头向上最强买点+1.36%/5d，见手册§54。
- `huabao_bb_bt.py`：华宝BB(BIAS6)规律验证；超卖拐头向上+3.15%/20日胜52.2%，死叉最弱，见手册§54。
- `bb_family.py`：BB家族三信号(%B布林极限/BBW带宽/BBIBOLL多空线/背离)，依BB指标全解手册；变盘识别见手册§55。
- `bb_family_bt.py`：BB家族三信号统计；%B超卖+1.17%/5日胜52.5%，BBIBOLL变盘启动+0.59%，见手册§55。
- `bb_pick_boost.py`：BB家族选股加分(bonus按bb_family_bt统计标定)，已接_resonance_executor。
- `swing_indicators.py`：波段指标(BB% B/BIAS1-3/WR1-2/RSI1-3/OBV+MAOBV/MACD)，瑞芯微关键日验证见手册§56。
- `swing_signal.py`：用户波段组合买卖点(OBV峰+WR粘合+BIAS空排+BB峰+MACD平缓+RSI1最高)，SELL_TRADE做T/SELL_CLEAR清仓，见§56。
- `swing_signal_bt.py`：波段信号回测；卖点后仍涨(SELL_TRADE 5日-0.39%)→定位为做T信号非清仓，见§56。
- `t/t_manual_gate.py`：做T作战手册口径闸(VWAP20/KDJ5-3-3/WR10/RSI6/量比/BIAS6/MA20-60)，正T6条件/反T≥4项；接_t_trade_usecase，见§57。
- `style_profile.py`：走势类型参数模板系统(特征匹配+真实回测拟合)，瑞芯微首套模板得分1.052；已接_t_trade_usecase自动套用，见手册§58。
- `lowvol_obv_study.py`：低波动股OBV特征研究(银行股vs科技股)，发现银行股OBV信噪比低因量噪音，见手册§59。
- `stock_archetype.py`：股票原型分类+主力操盘足迹挖掘(吸筹/拉升/出货/洗盘频率)，按代码段/股息/ATR形态/趋势分类，见手册§61。
- `archetype_signal.py`：分类专属信号引擎；回测定案仅WEAVE织布机专属胜出(+1.644/5日)，其它回退默认；auto_signal生产入口。
- `archetype_bt.py`：分类专属vs默认回测；WEAVE全样本29只+1.333/胜53.7% vs 默认+0.756/胜50.2%。
- `archetype_fetch.py`：补拉94只高股息主板票K线到data/params/archetype_klines.json(补kline_store偏差)。
- `sector_regime_study.py`：板块行情启动特征研究(24科技vs26银行)，找超跌/带宽/OBV/RSI共同规律，见手册§62。
- `sector_entry.py`：板块启动识别器(TECH_CONFIRM追涨/BANK_VALUE潜伏)，20日+2.53%/+1.46%，见§62。
- `_wave_history_stats.py`：396只wave特性历史统计(有效wave比例排名)，见手册§63。
- `theme_scan.py`：15题材板块连续涨≥5日行情扫描+龙头识别，见§63。

## qmt/qmt_minute_sync.py（QMT 历史分时补拉，2026-11-27）

- --request [limit] [start] [end]：生成 data/qmt_bridge/minute_history_request.json，代码优先级=实仓持仓→龙头→备选池（347 只），QMT v20261127d+ 策略自动拉 1m 写 data/minute_history/YYYYMMDD.json。
- --check：对导出分时执行严格校验（时间 0930~1500 + 价格中位数与当日 kline_store 收盘价相差≤50% + ≥100 根），脏票日删除、整日全脏删文件。
- 依赖 QMT 内置 core/qmt/WBO.py 的 _fetch_minute_history()（已同步到 D:/QMT/python/WBO.py，策略统一事实源=core/qmt/WBO.py）。

## engulf_bull.py（看涨吞没形态，2026-11-27）

- 形态：昨阴今阳+实体完全吞没+放量确认，无未来函数。detect()/scan_today()/backtest()。
- --bt 回溯全池前向收益；--asof 2026-11-27 扫描当日命中。
- 统计结论见手册§109 + data/stats/yang_bao_yin_bt.json：整体跑输基线，只有「低位+涨停」子集有超额（买不到），实操取「低位+3~9.5%+缩量vr<1.5」。
- 已接入 _phase_core.phase_veto 下跌趋势豁免（PHASE_ENGULF_EXEMPT=0 关闭，降权6分保留）。

## qmt/qmt_sim_audit.py（QMT 模拟盘对账，2026-11-27）

- 三源合并：orders.json（下发）+ fills.json（回执）+ QMT XtClient_Formula_*.log（passorder 实际执行，不滚动）+ sim_positions.json（deal_callback 持久台账）。
- 输出每笔订单的 下发→执行→成交 三段状态，落 data/qmt_bridge/sim_audit.json。
- 关键事实：QMT 日志历史 passorder 5 次、DEAL 回调 0 次 → 模拟单全部「已报未成交」，持仓台账为空是正常的（不是 bug）。
- deal_callback 的 sim_positions 写入已修 now 未定义 bug（改 time.time()），QMT 重新编译后成交会落台账。

## qmt/qmt_force_select.py（QMT 强制选择 + 模拟盘链路自检，2026-12-06）

- `--source AUTO|QMT|OFFLINE` 落盘 `data/qmt_bridge/data_source.flag`；`core/data_source.py`、
  `kline/kline_store.py::store_path()`、`AutoQuant/ui/gui/py_runner.py::make_env()` 三处同读该档位
  （显式环境变量优先）。QMT 档仍 fail-closed，断链抛错不静默回退。
- `--leaders` 下发 `auction_request.json`（500 只，非竞价窗口 force=true）→ `core/auction_feed.QmtBridgeAuctionSource`
  读 QMT 策略导出的 `auction_snapshot.json`（`ContextInfo.get_full_tick`，L1 真值 + 五档，不依赖 miniqmt），
  再走 `screen/auction_leader.score_quotes` 出龙头榜，落 `auction_leaders.json`。
- `--push` 绕开「非 09:25~15:05 / push 非当日」两闸；过期候选自动用 `market.rt_quote` 重取价；
  经 `qmt_inner_config.write_orders(live=True)` 签发 token + 30s 心跳。主板 / 价格>0 / 单笔 3 万 / HMAC 闸不绕。
- **2026-12-06 心跳续期（默认开）**：`WBO.resonance_poll` 每轮被全历史/竞价导出拖到 70~140s，
  而心跳/token TTL 只有 30s → 一次性签发的 token 必然在 QMT 读到之前过期，实测每轮写
  `BLOCKED(>30s)`、`passorder=0`。`--push`/`--all` 后自动跑 `keep_orders_alive()`（每 8s 调
  `qmt_inner_config.refresh_orders_meta()` 重签 token + 刷心跳，最长 300s，订单被消费即提前结束并回显
  `SENT/DEAL`）；`--keepalive 300` 可只对已有单续期，`--no-keepalive` 关闭。续期只改 meta，
  二次读取 `orders` 保留 QMT 写的 `consumed=True`，三道安全闸一个都没放宽。
  实测：5 笔全部 `SENT` / QMT 日志 5 次 `PASSORDER` / 0 新增 `BLOCKED`，对账脚本显示「已报未成交」。
- 无参数 = 链路状态（QMT 日志 banner 与导出失败次数、心跳 age、未消费订单、fills 状态分布、模拟持仓、竞价快照）。
- exe 运维页「QMT 强制选择」子页新增「🔄 心跳续期」按钮（`--keepalive 300`）；`python smalltools/tools/gui_tab_smoke.py`
  实测 77 页 / 失败 0。

## qmt/qmt_history_sync.py（QMT 全历史 qmt_kline_store，2026-11-28）

- --request/--all：生成 QMT 全池 830 只历史请求(start=20080101)写 kline_history_request.json（含创业板/科创，不再仅主板）。
- --status：查 qmt_kline_store.json 导出进度（>=100根视为完成）。
- --promote：提示设 DATA_SOURCE=QMT 启用（无需额外转正步骤）。
- 配套 WBO.py 每轮拉50只累积写 data/qmt_bridge/qmt_kline_store.json（QMT唯一历史写端）；PC _kline_store.store_path() 按 DATA_SOURCE 分流 QMT/OFFLINE。

## qmt/qmt_kline_merge.py + qmt/qmt_minute_reader.py（QMT 融合方案，2026-12-28）

- 融合口径：腾讯 `data/kline_store.json` 是唯一长历史基座（2008 起），QMT `data/qmt_bridge/qmt_kline_store.json` 末 N 日（默认 20，`--overwrite-days` / `QMT_MERGE_OVERWRITE_DAYS`）同日覆盖、更早只在主库缺日时补入；复权跳变 >21% 的票整只跳过覆盖，防止前复权/不复权拼接污染。
- `--check`（是否落后于 QMT 下载）/ `--dry`（只统计）/ 默认执行：先备份 `kline_store.json.bak_merge_*`，`save_store()` 原子写回并自动刷新 `data/kline_shards` + `.pklcache`，同时预建 `data/qmt_bridge/kline_shards/`（日后设 `DATA_SOURCE=QMT` 即硬切），写标记 `data/records/qmt_kline_merge.flag`。
- `qmt_minute_reader.load_day_bars(code, day=None)`：QMT 1m 统一入口，`data/minute_history/YYYYMMDD.json` → `data/qmt_bridge/minute_export.json`（300s）→ 空，不拿腾讯 5m 冒充；已接入 `intraday_realtime_t.analyze()` 并把分钟传给 `t_direction_gate.direction(minute_bars=...)` 做分时扣扳机（`QMT_MINUTE_GATE=off` 可回退旧口径）。

## push/push_t_workbench.py（做T/解套/波段文本推送，2026-12-28）

- `--mode tt|un|swing|all` / `--dry`：复用 `trade_params.build_rows` 生成逐只定性操作建议，经 `push_channel._record_notify` 写 `data/notify_history.jsonl`（kind=tt/un/swing）。
- exe「持仓 → 通知」页加分类筛选（做T/解套/波段/普通通知）、搜索、按日期分组、条数统计与「🗑 删除筛选」（只删当前筛选命中的本机历史，不动待补发队列）。

## qmt/qmt_minute_dat_import.py --period 5m + bt/t_588170_1m5m_ab.py（2026-12-28 新增）

- `--period 1m|5m`：1m 读 QMT `60` DAT → `data/minute_history/`（默认 min_bars=100），5m 读 `300` DAT → `data/minute_history_5m/`（默认 min_bars=30）；588170 实测 5m 导入 242 天 / 11568 根。
- `t_588170_1m5m_ab.py`：按 `bar.t[:8]` 真实日期归并并去重（修复 1m 归档 197 根重复时间戳与 `20261228.json` 混入 249 根 `20261225` bar）；A=单档固定双向低开正T/高开反T，B=2/3 档阶梯 + 斜率撤单重挂 + IS 机会成本；归档 `data/stats_archive/t_588170_1m5m_ladder_ab.json`，结论见手册 §279（单档最优、多档全部跑输，不接生产）。**2026-12-29 定稿**：默认 `--period 1m --scheme A`（只跑 QMT 1m A 单档固定，写 `data/stats_archive/t_588170_1m_A_track.json`），需 A/B 全表时显式 `--period all --scheme all`；推荐参数 `--entry 0.003 --tgt 0.006 --qty 40000`，决策落 `data/records/t_588170_scheme.json`。
- `bt/sa588170_hold_plan_stats.py`：588170 持仓管理与滚动仓位统计支持；单键流式提取 `data/kline_store.json`（不整库加载）+ QMT 1m/5m；含 32 组 A 单档参数扫描与前后半段样本外验证、地量/地价、上证 3200~3400 情景（2005 起去重事件）、科创50/588170 长持路径；归档 `data/stats_archive/sa588170_hold_plan_stats.json`，结论与仓位规划见手册 §280。命令：`python smalltools/bt/sa588170_hold_plan_stats.py`。

## long_node_ablation.py（长线四相链节点消融，2026-11-29）

- `--run` 跑 10 组（baseline / no_vp / no_boost / no_reversal / no_channel / no_softall / legacy_w0 / wlaunch0 / momw0 / bear_rebound0），`--report` 汇总；`--groups` 可只跑指定组。
- 复用 `phase_chain_bt.py --period long --only phase`，`PHASE_DROP` 在 DAG 层删节点透传上游；进程内自动设 `PHASE_BT_MAXHOLD=6`（**必需**，否则线上 maxHoldings=1 使 top1/3/5 退化成同一票）。
- 输出 `data/_long_abl_<组>_<start>_<end>.json/.log` + `data/stats/long_node_ablation_<start>_<end>.json`（n/胜率/均收益/PF）。
- 实测样本 n=4~32，只作方向参考；结论见手册 §139。

## dividend_long_bt.py 新增 A/B 开关（2026-11-29）

- `--sector-mode all|cyclical|noncyclical|defensive`：周期=煤炭/石油/钢铁/有色/化工资源/建材；防守=银行/电力/高速/港口/铁路/水务燃气/通信运营。
- `--min-div-years N`：信号日前有分红的年份数下限（「基本面不恶化」离线代理）。
- `--exclude-sectors 建材,白酒`：从分组结果再剔除行业，做「删节点」式 A/B。
- 实测 1 年持有最优 = `--sector-mode cyclical --exclude-sectors 建材`：n=102 / 75.5% / PF3.49 / +29.32% / 超额+19.54pp；见手册 §139 + `data/stats/long_value_selection_20261129.json`。

## mid_node_ablation.py（中线三态链节点消融，2026-11-29）

- `--run` 跑 16 组，`--report` 汇总，`--groups` 只跑指定组；复用 `phase_chain_bt.py --period mid --only state3 --recent 0 --picks-from cand --cand-node n_smart`（终局 orders 12 锚点仅 1 出票，样本不足，故取候选阶段）。
- 底座固定关 `n_crossday`（~20s/锚点死端空转）+ `n_mf_cont`（~4s veto=false penalty=0），全组同口径。
- 输出 `data/_mid_abl_<组>_<start>_<end>.json/.log` + `data/stats/mid_node_ablation_<start>_<end>.json`（n/胜率/均收益/PF/逐锚点 rets）。
- 实测 top3/fwd20：baseline 42/57.1%/+1.76%/PF1.70；no_strict 50/62.0%/+2.73%/PF1.92（唯一正贡献删除）；9 节点选票差异 0/21（PC 无效）；no_smart/no_idiom/no_ancestral/no_softall 级联失败 n=0；结论见手册 §140。
- `phase_chain_bt.py` 本轮新增 `--end`/`--picks-from cand`/`--cand-node`/`--recent 0` 与 `state3_rets_raw` 原始收益字段（不改原三元组结构）。
- `_phase_chain_bt.fwd_ret` 增加复权坏点过滤：`close<=0` 或窗口内单日 `|涨跌|>21%` 丢弃（否则 sh601288 2013 收 0.004 产生 +528% 假收益、PF 虚高到 32）。
- 2026-11-29 已从 4 个中线 XML 删除空转节点 `n_crossday`/`n_mf_cont`（32→30 节点，重连 `n_channel_weave→n_newsguard`），回测等价、APK 编译通过。
- 全窗口复验：2008-01~2026-06 step4 共 56 锚点，top3/f20 PF 2.11→2.98、f60 PF 3.01→4.60（no_strict），落 `data/_mid_full_{baseline,no_strict}_clean.json`。
- 2026-11-29 当前 K 线库重跑（`data/_mid_full_{baseline,no_strict}_current.json`）：top3/f20 baseline n111/33.3%/+1.01%/PF2.88 → no_strict n126/35.7%/+3.10%/PF4.08；f60 PF3.17→4.77。`--strict-override` 松弛/降 minPassCount 均无效（`_mid_strict_{relax,pass5}.json` 与当前 baseline 完全一致），故按用户口径删除 `n_strict`。
- 2026-11-29 真实删除 4 组失败节点（`n_strict` + `n_smart/n_idiom/n_ancestral` + 软加权组，保留 `n_defensive`）：4 个中线 XML 32→18 节点/16 边，重连 `n_merge→n_base_guard→n_inst_tips→n_pe_peer`、`n_heat→{n_news_str,n_candle,n_newsguard}→n_finance→n_ai`；PC/APK 下游兜底同步补 `n_heat/n_defensive` 裸池归一化（`_as_score_pairs_loose` / Kotlin `getStageOutput`）。`compileDebugKotlin` 通过。删后候选节点改为 `n_ai`（`data/mid_after_delete_full.json`）：top3/f20 n95/28.4%/−0.12%/PF2.40、f60 n90/31.1%/+1.10%/PF2.98；与 `n_smart` 样本非配对，只作回归观察，见手册 §140.8。

## _midcore_{index,detect,profile,report}.py（中军识别与归因，2026-11-29）

- 四阶段流水线：`midcore_index.py`（496板块从 kline_store 等权合成指数，2024起702日）→ `midcore_detect.py`（830启动段 + 段内持续领涨票，剔一日游/脉冲崩塌）→ `midcore_profile.py`（启动前行为+财务特征归因）→ `midcore_report.py`（落手册 §141）。
- 判据：段内收益前3 + 上涨天数≥55% + 最大单日涨幅≤总涨幅50% + 段内最大回撤<15%；**不设市值/机构门槛**，段后收益只做验证标签。
- 产出：`data/midcore_board_index.json` / `data/midcore_leaders.jsonl` / `data/midcore_features.jsonl` / `data/stats/midcore_attribution.json`。
- 实测：3139 候选 / 1461 中军；核心结论=启动前特征无区分度（机构共识事后确认），启动前20日涨幅低档段后+0.29%/胜51% vs 高档−3.96%/胜41% → 不追高。

## qmt_dat_import.py / midcore_history_scan.py（2026-11-29）

- `qmt_dat_import.py`：从 QMT 本地 `D:/QMT/datadir/{{SH,SZ}}/86400/*.DAT` 补 kline_store 历史（xtdata 服务未开时的备用通道）。`--probe 600127` 探单只、`--all --apply` 全池补；DAT 64 字节/记录，日期=1970-01-02+t/86400 天；已补 188 只（金健米业 402→6788 根 1998 起），备份 kline_store.json.bak_20261129。机器人 300024 DAT 仅 1 天未补到。
- `midcore_history_scan.py`：2008 起全市场扫描"持续上涨段"（60日≥50% + 上涨天数≥60% + 回撤<20% + 单日脉冲≤45% + 段末新高），段后收益只做标签；落 `data/midcore_history.jsonl` + `data/stats/midcore_history_bt.json`；结论见手册 §142。
- 核心：可追涨强子集 = 回撤<10.8% + 上涨天数≥62.7% + 启动前20日<-7.6% → n=101 / fwd20 +6.41% / 胜63.4%；涨最猛的 fwd60 −10%。




## _kline_clean.py（K 线复权口径脏段清洗，2026-11-29）

- **核心库**（被回测脚本 import）：`clean_snaps(snaps)` / `load_clean_store()`。
- 起因：`data/kline_store.json` 有**两套复权口径交错**脏段（347/839 只票，如兴业银行 2013-12 收 0.157↔10.85 交替），
  `_kline_store.sanitize_snaps` 对此**无效**（压回前一根 close 反而制造锯齿），实测产生 ±6800% 假收益。
- 口径：脏根 = close < 该票正常量级（后 25% 中位价）的 1/5 → **直接剔除**（不缩放）。
  效果：2008 起可用票 176→162，2016 年后保留率 ≥98%。⚠ 副作用：真实低价股（ST 股）早期段会被误剔。
- 已接入：`wbo_short_bt2008.py`（§143）、`wbo_managed_bt.py`（§145）。

## docsec.py（手册章节幂等写入工具，2026-11-29）

- `replace_section(doc, header, body)`：把手册里以 header 开头的一整节（到下一个 `## ` 之前）**整体替换**，
  不存在则追加 → 报告脚本重跑**不会**产生重复章节。
- `replace_block(path, marker, body)`：SCRIPTS.md 条目幂等替换；`next_section_no(doc)`：查下一个可用章节号
  （手册 §144 已被「长线价值链」占用，故事件驱动回测定为 §145）。
- `set_doc_head(doc, old, new)`：更新手册头部「最近更新」标记（幂等）。




## wbo_short_bt2008.py（生产短线链 2008 起完整回测，2026-11-29）

- 测当前生产 WBO 链（`_wbo_short.scan_short`），非历史三态链；月锚点 2008 起，逐锚点 asof 扫描。
- 无未来函数 + `sanitize_snaps` 消毒 + **`_kline_clean.clean_snaps` 剔复权脏段** + 次开买/持有N日收盘 + 单边0.2%成本。
- 净值按锚点等权组合（非逐笔全仓滚），故净值高于事件驱动口径（§145），两者只比方向。
- 报告脚本 `short_bt2008_report.py` 幂等写 §143（重跑替换不追加）。

## div_market.py / long_value_table.py / long_value_gate.py（长线价值链，2026-11-29）

- `div_market.py`：抓**全市场**分红与股权融资明细（东财 datacenter）。
  分红 RPT_SHAREBONUS_DET → 5424 只 / 54588 条（每股税前派息 + 当期总股本）；
  融资 RPTA_APP_IPOAPPLY(IPO)+RPT_SEO_DETAIL(定增)+RPT_IPO_ALLOTMENT(配股)+RPT_BOND_CB_LIST(可转债) → 5674 只。
  落 `data/cache/_div_market_cache.json`（2MB）/ `data/cache/_fin_market_cache.json`（0.5MB），TTL 12h；`--refresh/--check`。
- `long_value_table.py`：算「长线价值宇宙表」→ `data/long_value_table.json`（**3738 只 / 330KB**，2026-11-30 修 TTM 窗口后）。
  字段 n=名称 s=行业 d=TTM每股派息 **dy=TTM股息率%(PC 按真实价算)** r=分红融资比 c=周期 b=建材黑名单 t=ST；
  3738 只中周期 496 只。经 push_latest 顶层 `long_value_table` 段下发 APK。
  - **dy 下发的动因（2026-11-30）**：APK 的 `daily_snapshot` 是**按需增量**（`DynamicKline` 按需拉），
    不是全池预同步 → 只靠本机价算股息率会把「本机无日线的高息票」误剔（fail-closed），
    APK 与 PC 就会选出不同的票。改为 APK **优先用表内 dy**（PC 用不复权真实价算，与闸门同口径），
    dy 缺失才回退本机价自算。
  - `_real_prices()` 取价口径与 `_long_value_gate._price_at` 一致（raw 真实价 → 前复权价÷因子 → 前复权价兜底）。
    实测：store 内有票的全部有 dy（711 只）；store 未收录的 3027 只 dy=0（PC 闸门同样剔它们 → 口径一致）。
- `long_value_gate.py`：长线价值闸（高息×周期×分红融资比>1×不ST），PC 单一计算端。
  TTM 股息率与分红融资比均支持按 asof 重放（回测无未来函数）；APK 镜像 `LongValueGateNode.kt`。
  实测（asof=2026-11-27）：442 只候选 → 出 4 只（瑞丰新材/宝钢股份/润丰股份/中国海油），主板 2 只。
- 长线链改造：`phase_c_score_long_pipeline.xml` / `phase_d_veto_long_pipeline.xml`（仅 phase_long_* 用，mid/short 不受影响）。
  闸门前移到 C 相首位 → C1/C2 在小宇宙里排序；删 n_boost/n_reversal/n_channel_weave；
  C2 取消 scorePct 分位截断；长线价值票豁免六项严选与 E 相「趋势=下跌」闸（`PHASE_RELAX_VALUE=0` 可关）。

## long_chain_ab.py（长线价值链 A/B 编排，2026-11-30）

- 用途：新长线链（`phase_c_score_long_pipeline.xml` + 价值豁免开）vs 旧链基线
  （共享 `phase_c_score_pipeline.xml` + `PHASE_RELAX_VALUE=0`）同锚点前向收益对比。
- **零生产改动（v2，2026-11-30 改）**：v1 靠临时改写 `phase_long_*_usecase.xml` 的 C/D 引用跑旧链，
  跑完还原 —— 期间守护进程（publish 每 10 分钟一轮）会读到**旧链**，进程被 kill 时 `finally`
  不执行 → XML 永久停在旧链（2026-11-30 实际发生，需手工恢复 3 个文件）。
  v2 改用**内存 usecase dict**（`run_chain(usecase=...)` 直接吃 dict，同 `state3_usecase` 用法），
  只把 C/D 相的 ref 指向共享文件，其余 steps/config 原样复制 → 生产 XML 一个字节不动。
- `phase_chain_bt.py` 加了钩子 `PHASE_USECASE_FACTORY(period, stake) -> usecase dict`（外部注入四相链 usecase）。
- 报告 `data/_long_chain_ab_{tag}.md` + `.json`：主表（全量锚点）+ 隔月口径（每 2 取 1，与 11-29 版可比）
  + 市场状态分档 + **配对 t 检验** + PF + 候选重合率。
  ⚠ `_paired_t` 取值必须用 `rows[i]['phase'][str(k)][str(n)][0]`（**JSON 落盘后 key 是字符串**），
  不是 `r.get("fwd%d")`（结构不匹配，取不到值）。














## wbo_managed_bt.py / wbo_managed_report.py（短线事件驱动回测，2026-11-29）

- 替代"死拿 N 日"：每日收盘判定卖出（波峰+BB/OBV峰拐 / KDJ高位 / RSI超买回落 / 放量大跌 / 止损 / 大盘急跌-3%事件 / 兜底30日），次日开盘执行。
- 六组对照：A=技术卖出无闸；B=大盘弱时只留个股20日涨幅跑赢大盘的票；C=大盘弱整轮不开仓；
  **H=死拿20日（同资金模型基线）**；D=只留波峰拐卖点（去止损/去大盘保护）；E=波峰拐+止损-12%。
- 资金模型：单票上限 20% 总资产、剩余现金均分、单边成本 0.2%；锚点选票缓存 `data/cache/_wbo_anchor_picks_cache.json`（带**数据指纹**，store 一变自动重建）。
- 卖出规则抽成 `rules_of(mode)` 规则集（maxhold/bench/stop/wave/kdj/rsi/vol），A/B/C/H/D/E 与旧结果逐项一致。
- 输出 `data/stats/wbo_managed_bt.json/.jsonl` + `data/stats/short_managed_bt.json`；结论见手册 §145。
- **配套网格** `wbo_ddgate_grid.py`：A 组卖点逐条消融（去止损/去大盘保护/去放量大跌/去KDJ+RSI）、
  止损档位（-5/-8/-10/-15/无）、D 组总仓位回撤闸（回撤≥10~30% 停开仓 或 新仓减半，含 D+止损档），
  输出 `data/stats/wbo_ddgate_grid.json`，结论见 §145.8。

## wbo/wbo_sell_cooldown_bt.py（WBO 卖出信号冷却 / 连涨追高闸门 A/B，2026-12-06）

- 触发：张江高科 sh600895 在 12-01/12-02 `sell_check()` 明确给出清仓卖点，12-04 连涨后创 60 日新高仍可能被推为候选。
- `--start 2025-01-01 --step 10`：47 个交易日锚点、全池固定股池、按锚点截断 260 根 K 线（无未来函数）、
  两个闸门置 off 保留全部候选并输出诊断；前向 fwd5/fwd10 按 AGENTS.md 脏窗口规则剔除。
- `--reuse`：复用 `data/stats_archive/wbo_sell_cooldown_bt.json` 里的 `samples` 只重算聚合/结论，不重新扫描。
- 结论（n=1210）：只硬否决卖点冲突 top5 fwd5 0.165%→0.195%（正增量）；连涨追高硬否决 0.165%→0.072%
  且 n=5 → 生产默认 `WBO_SELL_COOLDOWN=on` / `WBO_CHASE_GATE=report`。
- 产物 `data/stats_archive/wbo_sell_cooldown_bt.json`（`ts/name/cmd/n/rows[]/top5_split/policy/conclusion/samples`）；
  人读结论见 `docs/量化统计与算法手册.md` 附·2026-12-06。PC/APK 双端实现：
  `wbo/wbo_short.py` ↔ `strategy/techsignal/WboShort.kt`。

## _kline_rebuild.py / _kline_clean.py / docsec.py（K 线脏数据根治，2026-11-30）

- `_kline_rebuild.py`：**价格事实源重建**（根治脏数据的主工具）。
  根因：腾讯/东财 **qfq 接口自带假跳变**（兖矿 sh600188 3613 根里 306 根假跳变、
  出现 -0.16 元负价），而 store 是**分段拼接**的（7 段）→ 拼接点即假跳变源。
  修法：拉**不复权 raw** 全历史 + 东财送转记录自算前复权因子 → 全程连续。
  已全池重建 834 只（src=tencent_raw_qcf）：极端跳变 19→1（唯一一处是真实重组复牌）、
  负收盘 0、high<low 0、2008 起可用票 162→223、**历史根数完全不变**。
  ⚠ 本轮修掉两个真 bug：①`verify_raw` 阈值 10.5% 把双创正常大涨当脏点（337 票被永久跳过）
  → 改为「除权日白名单 + 向下跳空 ratio≥0.5 视为年度分红除权」；②`rebuild_code` **high/low 写反**
  → 全池 high<low → 振幅为负 → `_amp_ge3` 全 False → **生产短线链选不出票**。
- `_kline_clean.py`：消费端清洗（判据 2026-11-30 重写）。首版口径「close < 后25%中位价/5」
  **误剔 323879 根**（前复权后历史价天然低于现价，不是脏点）→ 已废弃；
  新口径＝「极端倍数跳变 + 紧邻回归」才剔（复权口径交错的插针）。
  新增 `audit_store()` 体检（不改数据）。
- `_kline_store.load_store()`：**公共入口收口**（2026-11-30）。全仓 450+ 处调用此前各自拿原始数据，
  现**默认返回清洗后数据**（零改动全仓受益）；`load_store(raw=True)` 供写盘路径
  （`_kline_sanitize`/`_kline_repair_adj`/`_expand_kstore`/`_add_kline_codes`/`_kline_add_codes`）。
  清洗结果单独 memo + 先体检后清洗（源数据干净时零拷贝，冷启 13.34s→6.11s）；`KLINE_CLEAN=0` 可关。
- `_update_cache_inc._merge_check()`：**写盘口防复发守卫**。qfq 数据 append 到 raw 序列前
  校验拼接点，>5 倍或 <0.2 倍错位 → **拒绝写入**并打 `[口径守卫]` 告警。
- `docsec.py`：**手册章节幂等写入工具**（`replace_section`/`replace_block`/`next_section_no`/`set_doc_head`）。
  报告脚本重跑不再产生重复章节；章节号自动避让（§144 已被长线价值链占用 → 事件驱动回测定 §145）。
- 结论落盘：手册 §146；机器可读 `data/stats/kline_rootcause.json`。

## mid_select_bt.py（中线选股回测：A/B/C/D/E 五种思路同锚点对照，2026-12-01 改名）

- 原名 `_mid_arms_bt.py`（2026-12-01 用户口径：「五臂」这个名字没有存在意义 → 改名「中线选股回测」）。
- 用途：验证「五种思路全部保留 + 出票打标」时各思路的真实强弱；每个锚点**只跑一次** `UseCaseRunner('mid')`，
  再用 `usecase_pipeline.eval_mid_arms(ctx)` 在同一份 stage 输出上重算五种思路（只重跑 n_ai→n_orders）。
- 思路定义单一事实源 = `app/src/main/assets/usecases/usecase_pipeline.MID_ARMS`（PC/APK 同表）：
  A 修前基线 / B merge先+闸-8 / C merge先+闸0 / **D 防御先+闸0（生产）** / E 防御先+闸-3。
- 口径：锚点 = 每月 15 日窗口末交易日（`_usecase_bt_accuracy.month_anchors` 同源）；收益 = 收盘→收盘
  fwd5/20/60；持仓窗口含脏 K 线（close≤0 或单日 |涨跌|>21%）整笔剔除。
- ⚠ **不可与 §140.12「次开买入+做T」逐笔口径横减**，只用于思路间相对排序。
- 输出 `data/stats/mid_select_bt.json`（`arms[*].stat` + 逐笔 `rows` + **`by_state`** 牛/震荡/熊/崩跌分组），
  逐锚点增量落 `mid_select_bt.jsonl`；旧产物 `mid_arms_bt.json` 保留为历史（`renamed_from` 字段可追溯）。
- exe 入口：**统计与信号 → 中线选股回测**（按钮跑本脚本 + 总表 + 分状态表）。
- 例：`python smalltools/term/mid_select_bt.py --start 2008-01-01 --end 2026-11-27 --step 4 --k 3`

## long_full_bt.py（长线链完整回测：净值/回撤/分状态，2026-11-30）

- 用途：长线链**自身**的历史表现（不是 A/B 差）：227 个月末锚点（2008-01~今），
  样本 = `n_vp` 候选层，fwd20/60/120，k=1/3/5；含**逐轮不重叠**净值、最大回撤、上证同期基准、
  按市场状态分档（牛/震荡/熊）、逐年表现、空仓率。
- 口径要点：净值按「每轮全仓 top-k 等权持有 n 日后空仓到下一可用锚点」复利
  （相邻窗口重叠会让净值虚增几十万倍，已规避）。
- 输出 `data/_long_full_bt_<out-tag>.json` + `.md`（默认 tag=当天，如 `long_full_bt_20261201.md`）。
- 例：`python smalltools/long_full_bt.py --start 2008-01-01`

## long_cycle_pos_bt.py（长线周期位置闸实证，2026-12-01）

- 用途：验证 §144.3 的推断「长线价值链在**震荡市最弱**，应加周期位置闸」。
  对每个候选票在锚点日算 `pos750=(close-min750)/(max750-min750)`（**只用锚点及之前数据，无未来函数**），
  逐票等权池化，比较 8 种过滤档位（全部基线 / pos750≤0.3~0.6 / pos750>0.5 反向 / pos250≤0.5 / 组合）
  在牛市、震荡市、熊市三档的 fwd20/60/120 胜率·均值·PF。
- 输出 `data/stats/long_cycle_pos_bt.json`（逐票明细 + `by_state` / `overall`）。
- 例：`python smalltools/term/long_cycle_pos_bt.py --start 2008-01-01`（全量）/ `--step 2`（隔月，快一倍）
- **门槛/行业 A/B 参数**（2026-12-01 加，均通过 `overrides={"long_value_gate":{...}}` 覆盖生产 XML，零改动）：
  `--min-div-yield 3.5`（股息门槛，§148.7）、`--min-div-fin-ratio`、
  `--cyclical-only on|off`（off = 不限行业，只要高息 + 分红融资比>1）、
  `--sector-blacklist none|"水泥,玻璃玻纤"`（默认砍建材系 4 行业）、
  `--out-tag _suffix`（产物后缀，A/B 变体必传，避免覆盖基线）。
  例：`python smalltools/term/long_cycle_pos_bt.py --step 2 --cyclical-only off --out-tag _allind`

## 2026-12-06 补：QMT 合约元数据 / 运维终端命令下拉页 / 张江高科复盘

- `smalltools/qmt/qmt_contract_meta.py`（新）：`core/qmt/WBO.py::_export_contract_meta()`
  导出的 `data/qmt_bridge/contract_meta.json` 的 PC 唯一消费端。
  `python smalltools/qmt/qmt_contract_meta.py --check` 看新鲜度 + 新增 23 个
  ContextInfo 接口在此 QMT build 的 `api_ok/api_fail` + ST/停牌/次新风险票；
  `--json` / `--request-codes 600895.SH --limit 40` / `--clear-request`。
  详见 `docs/QMT接入操作手册.md` §13.5。
- `core/qmt/WBO.py`：banner `v20261207a`，`resonance_poll` 增加 600s 节流的
  `_export_contract_meta`（全 fail-soft，失败只记 `api_fail`，不影响心跳/下单）；
  `qmt_status.py` 关键字表加 `META_EXPORT`。**改完必须 QMT 模型编辑器重编译才生效**。
- `AutoQuant/ui/gui/ops_tab.py::TerminalPanel`：exe 运维页第 6 个子页「终端命令」，
  「类别 → 命令 → 功能」三级下拉，选中命令即列出全部功能、参数可编辑、可复制；
  命令表 `TERMINAL_COMMANDS` 是单一事实源（守护总控 / QMT 状态诊断 / 数据同步 /
  交易闭环 / 编译自检共 21 条命令）。Gradle / py_compile 类只复制到剪贴板
  （IDE 沙箱派生子进程 exit=5，须系统终端执行）。
- `smalltools/wbo/wbo_short.py` 复核命令（张江高科 12.02 卖点）：
  `DATA_SOURCE=OFFLINE python -c "import sys;sys.path.insert(0,'smalltools');from kline.kline_store import load_store;from wbo.wbo_short import sell_check;s=load_store();print([(d,sell_check(s,'sh600895',asof=d)) for d in ('2026-12-01','2026-12-02','2026-12-03','2026-12-04')])"`。
  设备链路定位：`adb exec-out run-as com.chin.stockanalysis cat databases/stock_analysis.db`
  → python sqlite3 查 `ai_selected_stock`。产物 `data/stats_archive/zhangjiang_sell_replay_20261206.json`，
  结论见 `docs/量化统计与算法手册.md` 末尾「附·2026-12-06 张江高科 12.02 卖点复盘」。

## 2026-12-06 补：WBO_Meta 全量 API / 可转债 / 策略日志自检

- `core/qmt/WBO_Meta.py`（新，QMT **第二个模型**）：600s 纯数据策略，111 条 API 探测
  （实调 108），写 `data/qmt_bridge/meta_full_export.json` + `cb_export.json`；
  不碰 `orders/fills/heartbeat/passorder`。可转债 T+0 只导数据、不下单，
  六条硬约束在 `TRADE_BLOCKERS`。详见 `docs/QMT接入操作手册.md` §13.6 / §13.7。
- `smalltools/qmt/qmt_contract_meta.py`：新增 `--full`（全量 API 报告）/ `--cb`
  （可转债 T+0 数据）/ `--cb-codes`（写 `cb_request.json` 指定票池）三个入口。
- `smalltools/qmt/qmt_force_select.py`：无参数状态新增 print 日志绝对路径、
  doRun/doStop 配对后的活跃 reqid、最近 print reqid、最近启动 / 手动停止时间、多实例告警。
- `AutoQuant/ui/gui/ops_tab.py`：QMT 子页加「📄 复制WBO_Meta源码」；终端命令下拉
  `qmt_contract_meta` 增 `--full / --cb / --cb-codes` 三个功能。
- `smalltools/qmt/qmt_status.py`：关键字表加 `META_FULL_EXPORT / CB_EXPORT / WBO_META_BUILD`。

## 2026-12-06 补：主升浪事件研究 / 卖点冷却闸豁免 A/B / exe 下拉与流程图

- `smalltools/wbo/breakout_launch_bt.py`（新）：事件 = `close[t] > max(high[t-20:t])`
  且 `volume[t] >= 2 × mean(volume[t-5:t])`；14 个前置特征只用 t-1 及之前算，输出
  fwd5/10/20、max20、`launch=fwd20≥10%` 与 4 组描述性交叉。同票 10 日去重，
  `load_store_sanitized()` + 持仓窗口脏点整笔剔除。产物 `data/stats_archive/breakout_launch_bt.json`。
  - `DATA_SOURCE=OFFLINE python smalltools/wbo/breakout_launch_bt.py --start 2015-01-01`
  - `... --reuse`（复用已落样本重聚合/改结论，秒级）/ `--launch-thr 15` / `--min-vol-ratio 2.5`
  - ⚠️ `paired_control_fwd20` 不是反事实对照（窗口含突破前拉升），禁止拿来算超额。
- `smalltools/wbo/wbo_sell_cooldown_bt.py`：新增 `enrich_breakout()` + 豁免档 A/B，
  判据 = 收盘破卖点前 20 日高 + 量≥2×前 5 日均量；`--reuse` 即在原 46 锚点 / 1210 笔
  样本上重算 `breakout_exemption` 与 `top5_split.sell_exempt_breakout`。
  产物 `data/stats_archive/wbo_sell_cooldown_bt.json`，结论见手册 §150。
- `AutoQuant/ui/gui/ops_tab.py`：新增共享 `_DropdownPanel`，「QMT 强制选择」由单按钮
  组合改为 6 组下拉（①数据源档位 ②集合竞价 ③强制推单 ④保活与清理 ⑤诊断与对账
  ⑥部署与源码，12 条命令 / 33 个功能）；`TerminalPanel` 复用同一构件，
  `refresh_source` 改为启动时自动 `--source-show`。`QMT_COMMANDS` /
  `TERMINAL_COMMANDS` 为单一事实源。
- `AutoQuant/ui/gui/pipeline_flow.py` + APK
  `app/src/main/java/com/chin/stockanalysis/strategy/topology/ui/PipelineFlowChart.kt`：
  中线/长线/基金长链流程图默认缩放加可读下限（PC `MIN_INIT=0.85` + 横向滚动，
  APK `MIN_INIT=1.0`），新增 `+ / − / 复位 / 全览` 按钮；PC 顺带修 legend 色块
  误用 `background:%s` 的 bug。生成产物 `output/diagrams/flow_*.html`。

## 2026-12-06 补：QMT 僵死实例清理 + 模型周期配置 + WBO_Meta 驱动修复

- `smalltools/qmt/qmt_instance_ctl.py`（新）：QMT 客户端 / 策略实例运维单一事实源。
  - 背景：「模型交易」里反复启停会留下 `subscribeQuote, formula instance not found` 的
    僵死 reqid，UI 点停止对它们无效；`xtquant` SDK 与 `WBO_Meta.py` 的 111 条 API 探测里
    都没有「PC 侧停止运行中策略」接口，QMT 的 `.py` 又是客户端加密公式 →
    **唯一不依赖 UI 的清理方式 = 重启 `XtItClient.exe`**，`startupAutorun="1"` 会自动
    各起一个干净 WBO / WBO_Meta。
  - 只读：`--status` / `--status --json` / `--show-period`（配置 `peroid` 秒数 +
    `doRun m_period` 实际周期 + `m_startTime` 历史起始）。
  - dry-run：`--restart` / `--stop-only` / `--set-period WBO_Meta 1d`（只打印计划，不改文件）。
  - `--apply` 才动进程：普通重启走一条 PowerShell；改周期固定走
    「停 → 等进程退出 → 备份到 `D:\QMT\config\Temp\indexUserConfig.xml_before_period_*`
    → 只改目标 `<item>` 的 `peroid`（保留原换行/编码）→ 启 → 等 banner →
    核对 `doRun m_period`」。周期档位 `1m/5m/15m/30m/60m/1d/1w` 或秒数；
    下单模型 `WBO` 改成非 60s 需 `--force`。交易日 09:15~15:05 拒绝执行（除非 `--force`）。
    ⚠ 进程控制在 IDE 沙箱会被拦（exit=5），必须在**系统终端**执行。
- `core/qmt/WBO_Meta.py` → banner `v20261206d`：修真 bug。QMT 模拟模式 `run_time`
  定时器不触发（手册 §8.6），主 `WBO.py` 靠 `handlebar` 每根 K 调 `resonance_poll` 才正常；
  而 `WBO_Meta.handlebar` 旧版直接 `return`，`PyTimer init ... Func = meta_poll` 注册成功却
  一次都没执行 → 22 分钟 `META_FULL_EXPORT=0 / CB_EXPORT=0`、
  `meta_full_export.json` / `cb_export.json` 始终不存在。现改为 **handlebar 兜底驱动 +
  600s 节流**，定时器降 60s 只作实盘模式补充，两者共用节流；`meta_poll` 包 fail-soft
  并打 `META_POLL_FAIL`。**必须重新粘贴并重新运行**，否则仍不出数。
- `smalltools/qmt/qmt_force_select.py`：`qmt_log_diag()` 认 `WBO_META.py`、
  把 WBO / WBO_Meta 分开计数（消除「2 个实例=冲突」误报），状态新增
  「WBO_Meta 在跑但 META_FULL_EXPORT/CB_EXPORT 都是 0」的根因提示。
- `AutoQuant/ui/gui/ops_tab.py`：「QMT 强制选择」新增 ⑦ 实例运维与周期（只读盘点 /
  预览 + `script=None` 的执行项只复制到剪贴板），`TERMINAL_COMMANDS` 的
  「QMT 状态与诊断」同步加只读盘点；`copy_wbo_meta` banner 更新为 `v20261207a`。
- 文档：`docs/QMT接入操作手册.md` §13.8；`.codebuddy/skills/qmt-data-trading/SKILL.md` §13。
- 周期口径（回答「怎么设置比较科学」）：`WBO` = 唯一下单实例，**必须 1 分钟**
  （`resonance_poll` 要读 orders/心跳 30s TTL，日线盘中不轮询会全 BLOCKED）；
  `WBO_Meta` = 纯数据实例，不下单、不依赖逐笔，**改日线最省**，启动装载从
  34945 根 1m K 降到约 5300 根日 K，且元数据/可转债本来就 10 分钟级更新。
  两个模型的历史起始当前都是 `2005-01-04`（`m_startTime=1104768000000`），
  属 QMT 运行态配置（不在 `indexUserConfig.xml`），缩短请在「模型交易 → 模型设置 →
  起始时间」改；改周期已能解决启动慢，不必两个都动。

## 2026-12-06 集合竞价 / 三周期回测 / 动态风控 / 双端镜像复核

**新增（可复用 A/B 脚本）**
- `smalltools/bt/pattern/auction_strict_ab.py`：同一面板跑两次 `auction_leader_bt.py --no-save --json`
  （`AUCTION_STRICT=0/1`），对比 11 个关键分桶的 T+1/T+5，落 `data/stats_archive/auction_strict_ab.json`。
  ```
  DATA_SOURCE=OFFLINE python smalltools/bt/pattern/auction_strict_ab.py --start 2019-01-01
  ```
- `smalltools/live/order_dynamic_bt.py`：用 `sh000001` 日线按当日涨跌分桶，检验
  `auto_orders.dynamic_gate()` 三条阈值（≤-2% 停买 / -2~-1% 减半 / ≥+2% 不追）的方向，
  落 `data/stats_archive/order_dynamic_bt.json`。
  ```
  python smalltools/live/order_dynamic_bt.py --start 2008-01-01
  ```

**改动**
- `smalltools/bt/pattern/auction_leader_bt.py`：`--no-save --json` 现在也会输出完整机器可读 payload
  （旧版 `--no-save` 提前 return 导致 `--json` 静默）；新增三组 DIAG
  （gap≥7 当日封板/未封板、稳定层 gap<5 闸后保留 / gap≥5 闸后剔除）。
- `smalltools/bt/usecase_bt_accuracy.py`：长线回测按 `state3` 三态路由
  `phase_long_{bullish,oscillation,bearish}`（原来 2008 以来所有锚点写死 `phase_long_oscillation`）；
  `BT_LONG_USECASE=fixed` 可回落旧口径做同窗口 A/B。
  ```
  DATA_SOURCE=OFFLINE python smalltools/bt/usecase_bt_accuracy.py --start 2008-01-01 --step 12 --types 长线 --no-save
  BT_LONG_USECASE=fixed DATA_SOURCE=OFFLINE python smalltools/bt/usecase_bt_accuracy.py --start 2008-01-01 --step 12 --types 长线 --no-save
  ```
- `smalltools/live/auto_orders.py`：新增默认关闭的 `dynamic_gate()`（指数快照 / MAJOR 新闻 /
  `crash_guard`），`AUTO_ORDERS_DYNAMIC=1` 才启用；`risk_scale` 真正作用到 `qty_for()` 结果。
  **A/B 已证伪三条指数阈值，保持默认 off**（`data/stats_archive/order_dynamic_bt.json`）。
- `core/auction_feed.py`：`QmtBridgeAuctionSource.available()` 拒收 `session != AUCTION_OPEN`
  或非当日的 FORCED 快照；`AUCTION_QMT_FORCE=1` 仅作诊断覆盖。
- `smalltools/publish_candidates.py`：竞价窗口排除周末；`apply_auction_direct()` 复用
  `screen.auction.gap_decision()`，不再把 `apply_auction_gate` 刚拦掉的 gap≥5% 票插回队首，
  并记 `gap_blocked`。
- `smalltools/screen/auction_leader.py`：新增 `strict_mode()`（`AUCTION_STRICT=1`，默认 off），
  修 4 处口径（缺连板数据不再白送 +1、gap 加分下限读 ref、粘合阈值读 ref、直达上限）。
- `smalltools/qmt/qmt_force_select.py`：`--leaders` 诊断快照设 `AUCTION_QMT_FORCE=1`。
- `smalltools/qmt/qmt_instance_ctl.py`：WBO / WBO_Meta 缺席时给状态告警。
- `AutoQuant/ui/gui/strong_tab.py` + `AutoQuant/build_exe.bat`：强势页改
  `from bt.pattern import strong_pattern`（旧裸导入在目录重构后必报 ModuleNotFoundError），
  打包补 `--hidden-import bt.pattern.strong_pattern`。
- `app/.../topology/nodes/AmbushPoolNode.kt` + `xml/NodeRegistry.kt`：补齐 APK 端
  `ambush_pool` 镜像（本机 `AmbushRank` + `ResonanceGate`，不引用 PC 推送包），
  修三条 `short_term_*_pipeline.xml` 在 APK 断链的 P0。
- `docs/四相链节点手册.md` 由 `smalltools/tools/xml_node_doc.py` 重新生成
  （41 pipeline / 39 usecase，清掉已删除的 `long_term_pipeline.xml` 僵尸引用）；
  `docs/架构总览.md` 目录树同步为当前三态/四相真实结构。
- `core/qmt/WBO_Meta.py` → banner **`v20261206d`**：二次实测发现第二个独立模型在本机 QMT
  **连 `handlebar` 都不触发**（`v20261206c` 只打印 INIT、1 小时无导出），
  改为 `init()` 内直接同步调用一次 `meta_poll()`，banner 出现即写
  `meta_full_export.json` / `cb_export.json`；`handlebar` 保留 600s 续跑并加
  `[WBO_META][HANDLEBAR]` 心跳。同步更新 `ops_tab.py` / `qmt_instance_ctl.py` /
  `qmt_force_select.py` / `docs/QMT接入操作手册.md` §13.8 / qmt skill 的版本号与说明。
  **QMT 里必须重新粘贴并重新运行**（PC 改源码不会自动生效）。
- `smalltools/bt/usecase_bt_accuracy.py`：逐锚点明细由「同一天所有跑批共用
  `_partial_<date>.jsonl`（`w` 模式互相清空）」改为按 `types+step` 分文件；
  同参数 `--reuse-partial` 仍命中同一文件。并发跑批必须传 `--partial <自定义路径>` 或用新命名。

## 2026-12-06 exe 性能与保鲜并发度（§154 配套）

- `AutoQuant/ui/data_freshness.py`：frozen 模式 GUI 启动即跑全池 K 线增量保鲜。
  并发度改为 `_default_workers()` 读 `AQ_REFRESH_WORKERS`（1~16，默认 **4**，
  原硬编码 10）；`AQ_NO_AUTO_REFRESH=1` 或 `--no-refresh` 可完全关闭。
  源码模式仍默认跳过（PC 守护维护缓存，`refresh_once(force_source=True)` 手动跑）。
- `smalltools/tools/gui_tab_smoke.py --click`：源码 GUI 全页冒烟（78 页 / 失败 0），
  产物 `data/stats/gui_verify.json` + `output/gui_tab_smoke_*_20261206.log`。
- exe 离屏性能采样脚本（一次性，未转正）输出
  `output/exe_perf_long_20261206.log`（workers=10 基线）与
  `output/exe_perf_workers4_20261206.log`（优化后），
  数据落 `data/stats_archive/exe_perf_20261206.json`、结论见手册 §154。

## 2026-12-07 QMT 中文日志与 WBO_Meta 模拟自检

- `core/qmt/WBO.py` / `core/qmt/WBO_Meta.py`：banner `v20261207a`，新增
  `LOG_CN` / `LOG_CN_META` 中文动作映射，`_log` 输出 `[TAG] [中文说明] k=v`；
  WBO init 乱码日志重写。英文 TAG 不变（`qmt_status.py` 关键字计数依赖）。
  部署口径：exe「QMT 强制选择 → ⑥ 部署与源码」复制后，QMT 编辑器 Ctrl+A 粘贴重编译。
- `smalltools/qmt/qmt_meta_sim.py`（新）：PC 侧 mock `ContextInfo` 强制运行
  `WBO_Meta.py`，`--bridge-dir` 默认 `output/qmt_meta_sim/`（不碰 QMT 桥接文件），
  `--runs N` 模拟多轮 600s 节流，`--cb-codes` 写 `cb_request.json` 验证可转债票池。
  用途：不依赖 QMT 客户端即可验证 init 首导出、中文日志、JSON 结构与续跑节流。

## 2026-12-07 不可达脚本清理 + QMT 元数据新鲜度

- `smalltools/tools/verify/deadcode_cleanup.py`（新）：配合 `script_usage_audit.py` 的
  不可达清单做二次过滤（外部真实引用 / 手册台账裸名引用 / 近 2 日改动 / `records` /
  依赖闭包 / 工具链自身），`--check` 出带理由清单 `--apply` 备份+`git rm`
  `--verify` 回补悬挂引用至 0（含 AST import 检查）。
  固定四步见 `docs/量化统计与算法手册.md` §155.1；备份 `output/deadcode_backup_20261207.zip`，
  单文件还原 `git checkout b18a29dd^ -- smalltools/<功能>/<脚本>.py`（不要用 HEAD）。
- `smalltools/qmt/qmt_status.py`：`bridge_files` 增 `meta_full_export.json` / `cb_export.json`，
  新增 `meta_export` 字段与 CLI 行（asof / age_min / probes / counts / cb 数 / 陈旧与否 + 三步建议），
  60 分钟无新导出即判定 WBO_Meta 续跑失效；`--json` 同步输出，exe QMT 页可直接消费。
- 三处结论与复现命令落手册 §155（含 §155.3 exe 重打包/冻结冒烟/APK 编译回归）；
  机器可读副本 `data/stats_archive/deadcode_cleanup_20261207.json`、
  `data/stats_archive/qmt_meta_20261207.json`、`data/stats_archive/exe_rebuild_20261207.json`。

## 2026-12-07 心跳续期公共化 / 临时产物收敛 / WBO 日志

- `smalltools/qmt/qmt_order_keepalive.py`（新）：从 `qmt_force_select.py` 抽出的
  心跳续期单一事实源（`keep_orders_alive` / `verify_outcome` / `start_keepalive_bg`），
  默认 300s / 8s；`qmt_force_select.py` 保持原 CLI 行为，
  `live/auto_orders.py` 写单成功后后台拉起（`AUTO_ORDERS_KEEPALIVE_SEC=0` 可关）。
- `core/qmt/WBO_Meta.py`：模块级 `[WBO_META_LOAD]` + init 入口/周期/run_time/首导出
  中文日志 + `after_init` 生命周期日志；用于区分「文件已加载」与「init 没被调用」。
- `core/qmt/WBO.py`：`GMD2_AFTER_DL_EMPTY` 补 codes 数量与首个代码（盘后空返回属常态）。
- `AutoQuant/ui/remote_runner.py`：exe 任务前保鲜不再硬编码 `workers=10`，
  沿用 `data_freshness` 默认 4（`AQ_REFRESH_WORKERS` 可配，§154 A/B）。
- 一次性 `.err`/`*_run.log`/`*.bak_YYYYMMDD*` 已统一移到 `tmp/legacy_artifacts_20261207/`，
  60 个；保留 `data/kline_store.json.bak_20261130_023508` 唯一行情库备份。
- 运维判定结论落手册 §155.4，机器可读副本 `data/stats_archive/qmt_ops_20261207.json`。

## 2026-12-07 持仓清空基线 + 每轮选股时刻/价格

- `smalltools/pick/pick_round_ledger.py`（新）：每轮 `publish_push_bundle()` 写
  `data/selection_records/engine_live/pick_round_ledger.jsonl`
  （ts/minute/asof/reason/picks[].price+picked_at），并挂 `push_latest.json.pick_meta`；
  APK `PcCandidateBridge` + `AutoPickScheduler` 据此落 `created_at/buy_price`（双端口径）。
- 持仓记录清空基线 `data/holdings_baseline.json`=2026-12-07；备份
  `tmp/holdings_backup_20261207/`（12 个 PC 文件 + 40 份手机云镜像）。
- 结论与复现见手册 §155.5，机器副本 `data/stats_archive/holdings_reset_20261207.json`。
- `smalltools/qmt/qmt_live.py`：新增 `--sync-export`（只读 `data/qmt_bridge/positions_export.json`
  回退同步）、`sync_from_export()` 与 `publish_to_apk()`；`--sync` 在 QMT API 不可用时
  自动回退策略导出。`holdings_flow_daemon.run_once()` 每轮同步，有变化才合并
  `_holdings.json` 并推 APK（qmt_live=银泰证券只读账户）。
- `smalltools/daemon/holdings_flow_daemon.py`：`_check_unwind` 导入改为
  `from unwind import unwind as uw`，修复解套节点 ImportError。
- `smalltools/qmt/qmt_order_watch.py`（新）：QMT 订单生成监控，`--minutes/--interval/--log`，
  轮询 orders.json（新增/未消费）、fills.json 新回执、心跳 age，以及 QMT
  FormulaOutput/Formula 两类日志的 POLL_ORDERS→SUBMIT→PASSORDER→DEAL 计数，
  变化即输出并落 `output/qmt_order_watch_YYYYMMDD.log`。用法：
  `python smalltools/qmt/qmt_order_watch.py --minutes 80 --interval 20`。
- `smalltools/push/push_bundle.py`：`publish_push_bundle()` 挂钩 `_maybe_auto_orders()`，
  候选包更新即自动生成 QMT 模拟订单（`AUTO_ORDERS_ON_PUSH=0` 可关；`qmt_live_sync` 不触发）。
- `smalltools/live/auto_orders.py`：fills 去重改为**仅当日**回执，修复跨日环形缓冲
  导致同代码永久跳过的问题。
- `smalltools/qmt/qmt_inner_config.py` / `qmt_order_keepalive.py`：原子写对 WinError 5
  重试 6 次；keepalive 连续失败 5 次才停，避免 QMT 同时写 orders.json 时误停保活。
- 结论与复现见手册 §155.7，机器副本 `data/stats_archive/auto_order_hook_20261207.json`。

## 2026-12-07（下午）跨日旧单 / 9:25 竞价调度 / 双实例防护 / 单票推单

- `smalltools/live/auto_orders.py`：
  · `purge_stale_orders()` 主动清空「整份都属于上一交易日」的未消费订单
    （`write_orders([])` + `write_cancels`），由 `generate()` 非 dry 入口无条件调用，
    `daemon_serve()` 启动时再调一次，CLI `python smalltools/live/auto_orders.py --purge-stale`。
    QMT 侧 `core/qmt/WBO.py:1262` 的 `ts[:10] != today → EXPIRED` 是被动闸，两者双保险。
  · `configured_max_orders()`：单轮上限读 `data/qmt_bridge/auto_orders_config.json`
    的 `max_orders` > `AUTO_ORDERS_MAX_ORDERS` > 默认 5；`generate(max_orders=None)` 每次重读。
    `picks.rows` 本身按优先级排序，取前 1 行即「最好的一只」。本次临时设为 1 看效果，
    改回 5 或删掉配置即可恢复，无需重启守护。CLI 另加 `--dry`。
- `smalltools/publish_candidates.py`：
  · 新增 `prepare_auction_request()`（09:15 写 `auction_request.json`，force 恒 False）与
    `build_auction_925_ledger()`（09:25 只认 `session=AUCTION_OPEN` 且当日快照 →
    `preview_auction_leaders(save=True)` 生成台账 + 直达名单落 `data/_auction_direct.json`）。
  · 守护 `pre` 段新增 09:15 / 09:25 两个动作点（rhythm flag 幂等），`am` 段 09:30~09:45
    抢跑首轮不等 `run_prep`。此前 pre 段 09:00 合集后直接睡到 09:30，9:25 窗口内
    无任何代码执行 → 台账停在 11-25、竞价链从未在真实时段跑过。
  · `run_prep()` / `_run_script()` 的无超时 `for line in proc.stdout` 改为
    `communicate(timeout=...)`（默认 180s，`PUBLISH_PREP_TIMEOUT` / `PUBLISH_SCRIPT_TIMEOUT`
    可调；云同步 30s）。子进程 exit=5 或超时 → 标记 prep 降级放行盘中轮次，
    不再无限重试首刷（今天 `rounds={}` 的直接原因）。`_do_round()` 的 `finally`
    兜底再调一次 `auto_orders.generate()`，选股轮异常也不停自动推单。
- `core/qmt/WBO.py` v20261207b：`resonance_poll()` 报单前二次读盘做 CAS 前置确认，
  另一实例已 `_mark_consumed` 则静默跳过，缓解双 WBO 下单实例重复消费
  （⚠ 需在 QMT 编辑器重新粘贴 + 重编译 + 模型交易重跑才生效）。
- `smalltools/qmt/qmt_force_select.py`：双实例告警补活跃 reqid 与两条处置路径。
  PC 侧无 SDK 可停运行中模型实例，仍需在 QMT「模型交易」UI 停一个，或在系统终端
  `python smalltools/qmt/qmt_instance_ctl.py --restart --apply --wait 90`。
- `smalltools/daemon/holdings_flow_daemon.py` 等同批守护需在系统终端重启，
  否则 IDE 沙箱派生的 `usecase_screen.py` 仍会 exit=5（降级后盘中轮次照跑，但 DAG 选股缺一轮）。
- `smalltools/qmt/qmt_force_select.py::qmt_log_diag()` 修「重启后仍报双 WBO」误报：
  `Stop-Process -Force` 不会写 doStop，旧 reqid 永远卡在「doRun 未配对」里。
  改为以**最后一批 doRun**（相邻间隔 ≤10s = startupAutorun 同一次启动）为界重建
  active，该批之前的实例一律视为已随旧进程退出。实测 13:38 重启后主日志只新起
  `WBO.py_0003003` + `WBO_META.py_0003004` 两个 reqid，盘点由「WBO 2 + WBO_Meta 2」
  正确变为「WBO 1 + WBO_Meta 1」。`qmt_instance_ctl.py --status` 复用同一事实源。
  重启命令：`python smalltools/qmt/qmt_instance_ctl.py --restart --apply --force --wait 90`
  （交易时段须 `--force`；实测本会话可直接执行，不必强依赖系统终端）。

## 2026-12-07（晚）买点共振改为充要条件 / exe 导出 QMT 日志

- **用户口径纠正**：买点共振是**充要条件**，不是加分项。旧实现（2026-11-29 §126）
  两端都写「不删票、只 +8 加分」，导致无共振票照样入选（当天 APK 选出招商轮船/江淮汽车/
  九阳股份/中国船舶，只有保利发展有共振）。
- `smalltools/wbo/wbo_short.py`：`_res_bonus` 之后新增硬闸——`WBO_RES_REQUIRE`（默认 **1**）
  为真时，`_res_bonus<=0 且 _bonus<=0`（无 active_buy 且无共振埋伏）直接 `continue`。
  回退对照 `WBO_RES_REQUIRE=0`。实测 12-04 数据：原 5 只候选 → 硬闸后只剩
  金健米业 sh600127（`res_strong=True`，+共振4）。
- `app/.../techsignal/WboShort.kt`：加 `private const val RES_REQUIRE = true`，
  `if (RES_REQUIRE && resActive == 0 && ambushBonus == 0) continue`，与 PC 同口径。
  `compileDebugKotlin` BUILD SUCCESSFUL。
- `AutoQuant/ui/gui/ops_tab.py`：QMT 页「⑥ 部署与源码」新增「导出 QMT 日志+源码」，
  action=`export_qmt_logs`：打包 QMT 三类日志（尾部 8000 行）+ `core/qmt/WBO.py`、
  `WBO_Meta.py` + 8 个桥接快照 → `output/qmt_export_<ts>.zip`，路径自动复制到剪贴板，
  直接发 deepseek 定位「策略没信号 / 多标的没独立运行 / 委托被拒」。
- **多标的结论**：不需要开多个 QMT 实例。单实例 + `pool_export.json` 票池 + 逐票独立
  try/except 才是正确形态；开多实例会让 `orders.json` 被重复消费（当天刚踩过 2 个 WBO）。
- **可转债 T+0**：`data/qmt_bridge/cb_export.json` 的 `trade_gate.enabled=False`，
  blockers 6 条（主板闸会 REJECT 110/111/113/118/123/127/128；passorder 参数/数量单位/
  价格精度不同；账号权限未确认；sim 持仓按 T+1；缺临停/强赎/溢价风控；选股链无转债口径）。
  用户「尾盘买入+次日分档止盈/10点≥昨收清仓/跌1.5点止损」逻辑可行，但需改下单参数、
  新增分钟级时段风控模块，并先攒够分钟数据做回测。

## 2026-12-07（夜）竞价直达豁免 / 持仓成本 / QMT 并发修复

- **竞价直达不会被 WBO 共振硬闸误杀**：`apply_auction_direct()` 直接插 `groups["短线"]`，
  不走 `wbo_short.scan_short`，所以 `WBO_RES_REQUIRE` 与它无关；`scan_short` 里的
  「🐲龙头 L3」段也是独立 append，不受硬闸影响。
- **但会被 `candidate_resonance_filter` 误杀（已修）**：`_push_main_candidates` 把
  `groups` 全部送进 `_CRF.filter_items`，旧版只认「共振≥3+趋势」，不认 `auction_direct`
  标记 → 9:25 龙头可能被「DAG 降噪闸」剔除。现在 `items` 透传 `auction_direct`，
  `filter_items` 对该标记**直接放行**（reason=`竞价直达豁免`）。
- **持仓成本恒空（已修）**：`qmt_live.merge_into_view` 只写 `avg`，而下游
  `position_diag`/`holdings_mgmt`/`stop_order` 读 `cost`、`holdings_daily_mail` 读 `avg`。
  现在同时写 `cost`/`avg`/`avg_buy_price`；`sync_from_export` 对 `qty|volume|m_nVolume`、
  `avg|avg_price|avg_cost|open_price|cost_price` 多键兼容，`volume=None` 时用 `can_use` 兜底。
  实测回填：588170 @0.799 / 000158 @23.5 / 002685 @8.01。
  `_holdings.json` 由 5 只按 QMT 事实源合并为 3 只（600410/002261 不在 QMT 持仓，
  备份 `tmp/holdings_backup_20261207_night/`）。
- **`refresh_orders_meta` 覆盖 consumed 竞态（已修）**：QMT 与 PC 都整文件读改写，
  旧版「二次读后直接写」可能把 `consumed=True` 覆盖回 False → 重复 passorder。
  改为写前再读比对 orders，未变才落盘，最多重试 3 次。
- **`merge_into_view` 非原子写（已修）**：`open(_holdings.json,"w")` → tmp+`os.replace`。
- **首刷下载超时太短（已修）**：`_prep_timeout` 分级——下载 420s
  （`PUBLISH_PREP_DOWNLOAD_TIMEOUT`，实测有缺口要 6.2 分钟）、DAG 180s
  （`PUBLISH_PREP_TIMEOUT`）。
- 仍待处理：`_trim_advice.json` / `t_plan_advice.json` 仍是直接 `open("w")`（派生文件，
  丢了可重建）；QMT 里跑的仍是 `v20261207a`，需重新粘贴 `v20261207b` 才有双实例 CAS。

## 2026-12-07（深夜）策略信号统计 / 持仓三源去重 / 清空接口

- **exe 统计页新增两子页**（`AutoQuant/ui/gui/stats_tab.py`）：
  · `策略信号效率`：读 `data/stats/pick_accuracy_real.json`，D+1/3/5/10 合格率/胜率/
    盈亏比/均值 + APK 订单 + 分月表；「▶ 重新计算」直接跑 `pick_accuracy_real.py`。
  · `QMT持仓统计`：读 `_holdings.json`，展示数量/可用/可用口径(T+1|T+0)/成本/
    成本缺失/同码多账户，下方按 code 去重汇总。
- **`assess_portfolio` 按 code 合并**：同 code 多账户不再重复计入仓位与集中度；
  成本缺失的票**计入市值但不计入盈亏分母**，并输出「成本缺失 N 只…盈亏不是 0」。
  单测：同码两账户 + 1 只无成本 → n=3、total_mv 10900、pnl −12.1%、cost_missing=1。
- **持仓字段**（`qmt_live.merge_into_view`）：新增 `cost_missing`、`can_use`、
  `available_mode`(T+1/T+0)、`t0_ready`（110/111/113/118/123/127/128 视为可转债 T+0）。
  `position_diag.text()` 成本缺失时显示「⚠ 成本缺失…盈亏不可用」，不再静默跳过。
- **`smalltools/pick/pick_reset.py`（新）**：清今日选股记录（push_latest.picks /
  pick_round_ledger 今日行 / round_tables 今日 CSV）与 QMT 信号（orders 未消费 /
  fills 今日 SENT/DEAL / sim_positions / auto_orders state），改前全量备份
  `tmp/pick_reset_<ts>/`；`--dry` 预览、`--apply` 执行、`--qmt` 连 QMT 一起清。
  实测预览：清 5 行候选 / 删 6 行轮次 / 删 6 条 fills / 重置 1 只 state。
- **exe QMT 页「⑧ 清空与重置」**：`clear_today_picks` / `clear_qmt_signals` 两个 action，
  执行前弹确认框。
- **`auto_orders_config.json` max_orders 恢复 5**；选股侧由 `WBO_RES_REQUIRE=1` 保证只出共振票。
- **统计基线**（2026-09-08~12-07，去重 375 只）：D+5 合格率 33.3%/胜率 28.0%/
  盈亏比 0.90/均值 −2.2%；D+1 盈亏比 1.43 但胜率 17.6%；APK 精选 11 笔
  D+5 合格率 77.8%/盈亏比 0.66。

## 2026-12-07（深夜二）短线出场规则 / 转债票池 / 资金流回测 / pipeline 审计

- **短线出场规则**（`push_bundle._tag_source_column`）：短线票「备注」列追加
  `短T规则:+1卖⅓/+3卖⅓/-3止损/回撤1.5清`；龙头L3 与 `_holdings.json` 已持仓票**不加**。
  依据 D+1~D+5 区间统计：71.2% 到过 +1%、45.6% 到过 +3%，但 69.9% 先跌破 −3%。
- **可转债票池**（`smalltools/qmt/cb_pool.py` 新）：东财转债列表按成交额取前 N →
  `data/qmt_bridge/cb_request.json`，WBO_Meta 下一轮 `CB_EXPORT` 即有数据。
  实测写入 20 只（111012 福新 / 118058 微导 / 113707 科博 …）。`--dry` 预览、`--codes` 手工指定。
- **资金流回测**（`smalltools/bt/regime/flow_proxy_bt.py` 新，846 只 × 近 500 日，
  `data/stats_archive/flow_proxy_bt.json`）：量能比 vr = 当日额/前5日均额，fwd5 分桶——
  <0.7 +0.28%/40.7%，0.7~1.0 +0.35%/41.2%，1.0~1.5 +0.38%/41.3%，1.5~2.5 +0.35%/40.7%，
  **>2.5 +0.11%/38.6%（最差）**；交叉 `vr>2.5 × 涨0~3%` = **−0.92%/34.9%**（放量滞涨），
  `vr>2.5 × 涨>7%` = +0.73%/盈亏比1.57。结论：**资金流放量本身无正 alpha，
  不适合 level=4 直达；只宜「放量大涨」小幅加分、「放量滞涨」扣分。**
- **pipeline 审计**：39 个 usecase，25 个被 py 字面量引用，14 个疑似孤儿。真孤儿 =
  `phase_short_{bullish,oscillation,bearish}`（短线已改 WBO）、`phase_mid_*`（中线走 mid_term 三态）、
  `board_pos_gate` / `inst_holding` / `signal_ttrade` / `signal_unwind` / `phase_select` /
  `complete_closed_loop` / `dip_buy_deep`。假孤儿 = `wbo_short`（代码直接 import）、
  `phase_long_*`（`phase_%s_%s` 动态拼）。中线 `mid_term_usecase`、长线 `phase_long_{stake}`、
  基金 `etf_*`（`fund_etf/etf_publish.py` 独立链）都在用。

## 2026-12-07（深夜三）短T出场执行 + 孤儿复核修正

- **短T出场真正执行**（`smalltools/live/short_t_exit.py` 新）：
  `+1%卖⅓ / +3%再卖⅓ / −3%清仓 / 已卖后自高点回撤1.5%清剩余`；
  豁免锁仓（`note` 含锁仓/核心 或 `core=True`）。状态复用 `wave_sold_ratio`/`wave_peak`
  （`merge_into_view` 会保留，QMT 回写持仓不抹状态）；qty 不本地改，成交后由 QMT 回写。
  价格源：实时 `rt_quote` → 失败回落 K 线末根（标注 `price_src=last_close`）。
  `--apply` 走 `trade_gateway`（默认 dry_run，`--live` 才真实卖出）。
  实测：588170 硬止损 −3.3% → SELL_ALL；002685 +1.12% → 第一档卖⅓；000158 +0.94% → HOLD。
- **孤儿复核修正（推翻上一轮结论）**：用「PC py 字面量」判孤儿是错的，APK 大量按
  usecase id / 节点注册直接跑：
  · `signal_ttrade` / `signal_unwind` → APK `HoldingsMergedFragment.kt` 直接 run
  · `complete_closed_loop` → APK `StockSelectionSystemFragment.kt`
  · `phase_select` / `phase_short_*` / `phase_mid_*` → APK `UseCaseExecution.kt` 按 id 路由
  · `inst_holding` / `board_pos_gate` → APK 有对应 Kotlin 节点并注册
  → **这些都**不是真孤儿，不能删。唯一可疑：`dip_buy_deep`（只有自己的 XML，无任何入口引用）。
  **2026-12-20 更新（推翻上面 12-08 结论）**：用户要求只保留四周期选股，
  `complete_closed_loop` / `inst_holding` / `board_pos_gate` / `fund_flow` / `control_identify` /
  `sector_ambush_*` 老 usecase 及其独占 pipeline、别名、节点注册已删除；
  APK 侧对应卡片/深度闭环分支同步移除。`phase_select`/`phase_short_*`/`phase_mid_*` 属四相白名单，保留。
  **2026-12-08 结论**：`dip_buy_deep` 已于当日确认零引用后删除（归档 `data/_deleted_20261208/`）；
  孤儿判定不再靠 grep 猜，改看自动生成的
  `.codebuddy/skills/stock-arch-map/reference/USECASE_ENTRY_MAP.md`（全 38 个 usecase 逐条给
  PC/AQ/APK/DAG 引用数 + 首个调用点 + 预留台账）。
- `python smalltools/resonance/signal_combo_bt.py`：六维/共振/强势/D型四信号组合 D+1~D+5 胜率与幅度统计（输出 `data/stats/signal_combo_bt.json`）；`CODES_LIMIT=300` 可快速抽样。
- `python smalltools/review/signal_review.py --asof YYYY-MM-DD`：选股/持仓信号逐笔复盘（当时K线OHLC + 共振/六维/D型/强势 + D+1~D+5 + 失误归因），已挂到 `self_review --record` 每日自检。
- `python smalltools/review/daily_review.py --asof YYYY-MM-DD`：综合复盘（六指标+仓位上限、持仓做T/清仓/减仓、当日选股、股池埋伏、竞价龙头、行业概念20日统计、QMT执行归因），已挂 15:20 自检；输出 `output/review/daily_review_<asof>.md` + `data/stats_archive/daily_review_<asof>.json`。

## 2026-12-12（周六）exe 分片取数 + 历史选股补名称/周期

- **`python -m kline.kline_store --build-shards`**（新）：把 `data/kline_store.json` 切成**按票分片**
  （`SHARD_BARS=350`，每票一个 pkl + `_meta.json`），落 `data/kline_shards/`（856 只 / 26.9MB / 16.3s）。
  目的：exe「合并持仓 / 做T」页只读 5~20 只票，不必解析 395MB 全库
  （`load_store()` 8.6s + 峰值 +1.5GB → `load_store_for()` **0.055s / +2MB**）。
  · 新鲜度按**内容指纹**（`_src_sig` = size + 首尾各 64KB sha1），**不用 mtime**：
    冻结 exe 会把 store 复制到 exe 旁（mtime 变、内容同），指纹才能让仓库建的分片在 exe 侧直接复用。
  · **回退语义**：分片新鲜但票不在库里 → 直接返回（**不回退全量**）；只有分片缺失/过期才回退全量。
  · 其它子命令：`--refresh-shards`（增量刷新，只重写末根变化的票）/ `--shard-bars N`。
  · 写端自动同步：`update_cache_inc._write_cache` / `kline_store.save_store` / `qmt_store_sync` → `refresh_shards`。
  · exe 打包同步：`AutoQuant/build.py::_sync_kline_assets()` → **两处**
    （`_internal/data/kline_shards` 包内播种源 + `dist/<name>/data/kline_shards` exe 旁持久位，运行时真正读后者）。
  · 可观测日志：`[kline] 分片命中：请求 N 只 → 命中 M 只（目录）` / `分片回退全量`（同一 src 只打一次）。
- **`smalltools/trade/trade_params.py`**：`INDEX_CODES` / `needed_codes()` / `load_store_slim()` 新增，
  exe `holdings_merged_tab.py` / `trade_tab.py` / `qmt_monitor_tab.py` 改走分片取数。
- **`smalltools/review/review_tools.py`**：
  · `cmd_pick` 表头增「周期分布」「选股名称」两列（原表只有「最差票」一个名字，导出/截图看不出选了什么）。
  · 新增 `period_label()`：周期归一单一事实源（PC），与 APK `PickSignalReview.periodOf()` 同规则
    （`短线/short/shortterm/ShortTermQuant → 短线` 等）；`cmd_pick`/`cmd_signal`/`cmd_holdings`、
    exe `review_tab.py` 的周期列统一走它。
- **APK 周期列**：`PickSignalReview.kt`（信号巡诊 HEADER 增「周期」）、`DailyRhythmEngine.kt`（15:20 收盘复盘
  b 段增「周期」）、`QuantFragmentBase.kt:5915` 列宽同步（涨跌%列索引 i==5 → i==6）。
  编译验证 `./gradlew.bat :app:compileDebugKotlin` BUILD SUCCESSFUL。
- **exe 实机点击发现的 3 个真 bug（2026-12-12，已修）**：
  ① `AutoQuant/ui/gui/qmt_monitor_tab.py` 预览订单空结果弹窗：把 `%s` 和 `% asof` 分在两行字符串字面量 →
     `TypeError: not all arguments converted during string formatting`（弹窗直接崩，用户看到「点了没反应」）→
     合并成 `txt += ("...%s..." % asof)`。
  ② `smalltools/qmt/qmt_history_sync.py` 漏 `import io`（上一轮把 `json.load` 换成正则扫票码时漏的）→
     「请求全历史」按钮直接报 `name 'io' is not defined`，请求发不出去 → 顶部补 `import io`。
  ③ `AutoQuant/ui/auto_jobs.py` 漏 `import io`；`AutoQuant/ui/gui/trade_ops_tab.py` 漏 `import sys`。
  · 全仓 AST 精确扫描（扫 `Attribute.value` 是模块名 + 该名未在任何层级 import）已跑：
    17 个命中里 15 个是同名局部变量误报（`signal`/`warnings`/`calendar`），真 bug 3 处全修完。
  · **纪律**：exe 的 UI 改动必须用 pywinauto 按坐标实机点一遍（本轮 3 个 bug 读码都看不出来）。
  ④ `smalltools/qmt/qmt_history_sync.py` 冻结 exe 下 `_ROOT` 落到 exe 旁目录 → 「请求全历史」把请求文件
     写到 **QMT 读不到的地方**（QMT 用 `STOCKANALYSIS_ROOT`/`RECORDED_REPO` 找 `data/qmt_bridge`），
     且 `data/qmt_bridge` 目录不存在 → `[Errno 2] No such file or directory`。
     修：`ROOT` 优先 `STOCKANALYSIS_ROOT`（与 `core/qmt/WBO.py::_bridge_dir` 同口径）+ `os.makedirs(BRIDGE)` 兜底。
     同时 exe 状态栏「已生成 830 只全历史请求」写死旧票数 → 改为读请求文件实际 `n`。

## 2026-12-16 QMT 挂单/撤单端到端实测 + P5 守护臂落地

- **`python smalltools/live/qmt_bridge_order.py`**（PC → QMT 文件桥接下单/撤单/查询）：
  | 参数 | 作用 |
  |---|---|
  | （默认） | 提交卖单（`submit_sell_orders`）到 `data/qmt_bridge/orders.json`，QMT 策略下一轮 passorder |
  | `--pending` / `--retry` | 看待补单 / 重投待补单（闸未开或写盘失败时卖单不许丢） |
  | `--status` | 查订单现状：总数 / 未消费数 / meta(live+token) / sim；每行附 `remark`（QMT 撤单认的 user_order_id） |
  | `--cancel-status` | 查撤单请求处理状态（`pending` = 未被 QMT 消费数） |
  | `--fills N` | 查最近 N 条 `fills.json` 回写（`SENT`/`DEAL`/`CANCELLED`/`BLOCKED`…） |
  | `--cancel 订单ID` | 按**订单 id** 撤单（自动换算 remark，内部走 `submit_cancel_by_order_id`） |
- **`python smalltools/live/short_t_exit.py`**：短T出场决策 + 执行。2026-12-16 增 P5 龙头守护臂
  （`HOLD_STOP_GUARD=-0.09` / `HOLD_TARGET_GUARD=15`），由 `T_EXIT_HOLD_GUARD` 控制：
  `report`（默认，只标注不改动作）/ `on`（真正应用）。手册 §193.6。
- **实测结论（手册 §193.6.2）**：挂单端到端通（QMT 日志 `SUBMIT ret=0` + `fills.json` 回写 `SENT`）；
  撤单断在 **QMT 架构层**——内置策略无撤单 API（dll 公式指令表无撤单指令）、
  `init()` 未开 `set_auto_trade_callback` → `ORDER_ID_MAP` 恒空 → `mapped=0` → 必超时。
  PC 侧已修 remark 换算；QMT 侧已改（明文已部署，待客户端重跑生效）。

## 2026-12-16 晚 QMT 通道单一事实源 + 策略信号执行记录 + 撤单能力实测探针

- **`python -m core.broker_api.qmt_channels`**（新）：QMT 通道能力**全局单一事实源**。
  把「QMT 能不能用」拆成三层互不冒充的能力，一次探测、全局缓存（TTL 300s）：
  | 层 | 判定 | 本机实测 |
  |---|---|---|
  | `bridge` 文件桥（**默认下单/撤单通道**） | 桥接目录在 + `live_heartbeat.json` ≤60s | ✅ |
  | `data` xtdata 只读行情 | `xtdata.connect(58600)` | ✅（`XtItClient` 监听 58600） |
  | `trade` xttrader 实盘交易 | `XtQuantTrader.connect()==0` | ❌（-1，**无 `XtQuantServer` 进程**） |
  `--reset` 清缓存重探；`--json` 输出 JSON。环境变量 `QMT_CHANNEL=auto|bridge|direct` 可强制。
  ⚠ **修正上一版错误结论**：「xtquant 服务未启用」源于端口扫描范围错（只扫 58610~58622），
  实际 58600（XtItClient）**是通的**；不可用的只是**交易**服务 58610（`XtQuantServer` 进程不存在）。
- **`smalltools/trade/trade_gateway.py`**：`QmtGateway.connect()` 接入上面的单一事实源；
  直连不可用时**不再抛「无法连接 xtquant 服务」**，自动 `_bridged=True` 回落文件桥：
  `_do_place` → `orders.json`（QMT 策略 passorder）；`_do_query_positions` → `positions_export.json`；
  `_do_query_account` → 持仓市值汇总（cash 标 0 并注明「文件桥模式无资金口径，不猜」）。
  实测 `gw.positions()` 返回 6 只真实持仓（source=bridge）。
- **`python smalltools/qmt/qmt_import.py --bridge`**（新）：分钟线导入改走**文件桥**，
  读 `data/qmt_bridge/minute_export.json`（QMT 策略每 60s 导出），**不再依赖 xtquant 服务**；
  支持 `--period 1/5/15/30/60`（1 分钟聚合），输出同构 `data/intraday_qmt/{secid}_{period}.json`。
  实测：19 只 × 48 根 5 分钟 bar（09:30~14:55）。
- **`smalltools/live/auto_orders.py`**：新增**策略信号执行台账**
  `data/records/auto_orders_exec.jsonl`（append-only）。`generate()` **三个出口都落记录**
  （0 单 / dry 预览 / 写盘成功），每条含**具体执行时间**、模式、候选数、下单数、
  白名单、已下单数、**逐票跳过原因**；新增 `exec_log(n)` 读取函数。
  exe「QMT监控」页新增 **🕘 执行记录** 按钮展示最近 40 条。
  ⚠ **概念澄清**：`AUTO_ORDERS_PERIODS` 是**周期范围白名单**（只做短线），**不是防重复**；
  防重复是 `sent` 集合 = 当日 `fills.json` 回执 ∪ `auto_orders_state.json`。
- **`core/qmt/WBO.py` → v20261216a**：撤单能力改为**实测探针**
  （`_probe_cancel_capability()`：① 策略全局 `cancel`——`qmttools/functions.py` 42 个导出里没有；
  ② `xttrader.cancel_order_stock`——需 xtquantservice，本机 -1）；
  探针在 QMT 日志打印 `CANCEL_PROBE ok=True/False`，**最终定论以实测为准**，不再靠代码注释断言。
  另：`init()` 增 `set_auto_trade_callback(True)`（开回报，修 `ORDER_ID_MAP` 恒空）；
  `_refresh_order_id_map()` 用 `get_trade_detail_data(...,'order')` 兜底建映射。

### 附：守护进程存活 bug 修复（2026-12-16 晚）

`smalltools/daemon/daemon_ctl.py` 启动子进程时补 `DETACHED_PROCESS`
（原来只有 `CREATE_NEW_PROCESS_GROUP` = 新建进程组，**不等于脱离会话**）。
父会话结束时守护被连带回收 → 实测两次「7 个守护全停」（13:58 起、21:28 起，
均在启动后 20~45 分钟集体消失），连 `always=True` 的 `qmt_heartbeat`/`watchdog`
（休市日须活到次日 08:00）也一起没了 → 收盘后无人续心跳、次日无人拉起全守护。
修复后实测：22:10 重启 → 40 秒后 7 个全 running、心跳 5.5s 新鲜，父会话结束后继续存活。

另修 `core/broker_api/qmt.py::probe()`：`QMT_PATH`/`QMT_ACCOUNT` 缺失不再 early-return
（这两个只对**直连**有意义，文件桥不需要）→ 不再把「路径没配」误报成「整套 QMT 不可用」。

## qmt/cb_signal_eval.py（2026-12-19 新增）
可转债 T+0 信号（WBO_CB）效果统计：读 `cb_signals.json`（含观察态）+ `cb_export.json`（合约名/昨收）+ `minute_export.json`（分钟K），
按 WBO_CB.py 同参数（止盈+2%/止损-3%）算当日 T+0 成功率/均值/盈亏比；有 CB 日线分片时补 D+1/D+5 胜率/均值/盈亏比，否则标 pending。
落 `data/stats/cb_signal_eval.json`。exe「自动交易→QMT→💴可转债T+0」分段展示。
用法：`python smalltools/qmt/cb_signal_eval.py`（打印摘要+落盘）/ `--json`（只输出 JSON）。

## screen/shrink_smallcap.py + ShrinkSmallCapGate.kt（2026-12-19 高位闸修复）
缩量低市值超跌反包补票原只查「当日涨停+近10日有≤-8%大跌」，缺高位闸 → 东方海洋(sz002086) 20日+87%/pos60=0.94 仍被当超跌反包接盘。
双端新增 `MAX_RET20=30%` + `MAX_POS60=0.70` 两道闸（超跌反包须仍在低位），东方海洋实测被过滤；APK `compileDebugKotlin` 通过。

## screen/shrink_smallcap_bt.py（2026-12-20 新增）
缩量低市值超跌反包历史回测：复刻 shrink_smallcap 判据全池回放，按入选时 ret20 分桶统计 D+1/3/5 收益/胜率/盈亏比/区间回撤，验证高位闸依据。
结论落 `data/stats_archive/shrink_smallcap_bt.json` + 手册 §215。用法：`python smalltools/screen/shrink_smallcap_bt.py`。

## signals/volume_market_signal.py（2026-12-20 新增）
参考「成交量预测大盘+W双底放量突破」文档的本机数据版：大盘量能四态(sh000001日线)+10点量代理(minute_history)+正T/反T偏置+板块W双底/放量突破扫描(sector_flow_hist)。
输出 `data/stats/volume_market_signal.json`。用法：`python smalltools/signals/volume_market_signal.py`（`--json` 只输出）。

## tools/interface_smoke.py + data/interface_registry.json（2026-12-20 新增）
所有可冒烟接口的唯一注册表：`data/interface_registry.json`（QMT / 算法 / exe / 数据链 / APK 命令检查，
只含 read_only/local_write；dangerous/external_send 列在 `excluded_dangerous` 不自动跑）。
统一 runner：`python smalltools/tools/interface_smoke.py [--only qmt|exe|algo|data|apk] [--skip-heavy] [--list]`；
判据 = 退出码 + stdout_contains/stdout_not_contains，报告 `data/stats/interface_smoke_report.json`。
以后新增接口先登记注册表，不再散落临时命令。

## build_install_apk.py --install-only（2026-12-20）
命令表 APK 组新增「安装 APK」：只装已编译的 `app/build/outputs/apk/debug/app-debug.apk`，不重新编译（CodeBuddy 已编译好时用）。
用法：`python smalltools/build_install_apk.py --install-only`；原「编译安装 APK」行为不变。

## first_limit/limit_trend_pool.py + bt/limit_trend_bt.py（2026-12-21 升级）
涨停强趋势候选池升级：加放量V反/放量回踩买点、趋势龙头四点 a~d、封板代理/换手率(market_data.db)/板块联动(board_members)/四大指数情绪/量价背离/放量滞涨打分；`merge_items` 并入短线（LIMIT_TREND_GATE=on 默认、MIN_SCORE=70、MAX_ADD=5）。
回测 `python smalltools/bt/limit_trend_bt.py --start 2023-01-01` → `data/stats_archive/limit_trend_bt_20261221.json`（手册 §9）。

## wbo/wbo_vol_penalty_bt.py（2026-12-21 新增）
WBO 放量滞涨/破位放量惩罚组合级 A/B（`--start 2022-01-01 --step 15`）→ `data/stats_archive/wbo_vol_penalty_bt.json`（手册 §10）。
WBO 本体 `wbo_short.py` 新增 `WBO_VOL_PENALTY=on/report/off`，并合并 `kline_store_short.json` 进扫描宇宙（source=short_store）；APK `WboShort.kt` 已镜像惩罚。

## live/limit_guard.py（2026-12-21 新增）
防卖飞共享层：四大指数闸门（≥2 UP）+ 同票豁免次数递减（1次卖1/3、2次卖1/2、3次关闭；状态 `data/limit_guard_state.json`）。PC `short_t_exit.py`/`t_position.py` 与 APK `LimitStrong.kt`/`PositionAdvice.kt`/`AutoTradeExecutor.kt` 共用同口径。

## qmt/qmt_order_monitor.py（2026-12-21 新增，重点）
QMT 挂单实时监控状态机：买入挂单遇暴跌/破位/超时/收盘前撤单；卖出挂单转弱/超时/收盘前撤单改价；卖出成交后反T回补（回落≥1.5%）/涨破卖价+2.5%追回防卖飞。读 `data/qmt_bridge/orders_export.json`（WBO v20261221c 新增导出）+ 实时价 + 分片日线；配置 `data/qmt_order_monitor.json`（mode=report/auto_cancel/off，allow_place/allow_chase_rebuy）；守护 `daemon_ctl` 已注册 `qmt_order_monitor`。
用法：`python smalltools/qmt/qmt_order_monitor.py --once`（单轮）/`--daemon`（常驻）/`--report`。

## leader/limit_streak3_pattern.py（2026-12-21 新增，同日修正口径）
近10个月「涨停≥3次」强势形态（修正：任意滚动4日回撤≤1天 或 首板后放量调整≥1.5倍）→ 目标 93 段/68 只（基准 7.0%，Top10% 16.3%，80-100 分桶 13.4%）+ 首次涨停前5~10日特征对比 + 预封板龙头打分权重（17因子/总80.40）。产物 `data/stats_archive/limit_streak3_pattern.json` + `data/leader/limit_streak3_weights.json`（APK asset 同步）。接入 `leader_score.py`（S3/预封板龙）与 `dragon_head.py`（pre_score/pre_bonus/prelimit_watch），APK `PrelimitScore.kt` + `DragonHeadEngine` 镜像。用法：`python smalltools/leader/limit_streak3_pattern.py`。

## 2024 起回测（2026-12-21）
`python smalltools/bt/limit_trend_bt.py --start 2024-01-01 --out data/stats_archive/limit_trend_bt_2024.json`
`python smalltools/wbo/wbo_vol_penalty_bt.py --start 2024-01-01 --step 15 --out data/stats_archive/wbo_vol_penalty_bt_2024.json`
`python smalltools/t/t_3y_bt.py --start 2024-01-01 --end 2026-12-18 --json data/stats_archive/t_3y_2024.json`
`python smalltools/bt/exit_high_bt.py --start 2024-01-01 --step 5 --hold 20`（归档副本 `exit_high_bt_2024.json`）
`python -m smalltools.bt.holdings_mgmt_bt --days 500 --hold 10`（归档副本 `holdings_mgmt_bt_2024.json`）
`python smalltools/bt/mid_drawdown_guard_bt.py`（中线回撤 -65% 来源 + 高位滞涨/大阴线/移动止盈/破MA10 叠加 + CRASH 降仓；归档 `data/stats_archive/mid_drawdown_guard_2024.json`）

## tools/net_proxy_doctor.py（2026-12-21 新增，exe 命令表「网络」分组）
网络体检：查 WinINET 系统代理 / 环境变量代理 / WinHTTP 代理 / 代理进程(xsus/core 等) / 本地代理端口 / DNS / 直连 HTTP(S) 测试；`--fix` 关闭系统代理 + 删 AutoConfigURL + netsh winhttp reset proxy + ipconfig /flushdns（不杀进程）。exe 命令表新增「网络体检（代理/VPN/连通性）」「网络修复（关系统代理+清DNS）」。用法：`python smalltools/tools/net_proxy_doctor.py [--check|--fix]`。

## qmt/qmt_order_monitor.py 反T 14:40 截止（2026-12-21）
配置 `reverse_t_cutoff_time` 默认 14:40：14:40 后不登记/继续反T（先卖后买），带 REVT/反T/|T| 标记的未成交卖单与回补单直接撤单；普通止盈止损卖单仍按 14:50。守护 `qmt_order_monitor`。

## live/live_trade_switch.py（2026-12-22 四周期版）
总闸 TRADE_LIVE + 四周期开关 LIVE_SHORT/LIVE_MID/LIVE_LONG/LIVE_FUND；只拦新开仓买单；非周期策略默认打开仅受总闸约束；删除 LIVE_STOCK/LIVE_RESONANCE/LIVE_DIVIDEND/LIVE_DIP。`should_live_period/should_live_non_period`；CLI `--set`/`--off`；exe 交易与运维顶部与模拟盘任务管理顶部同款复选框。

## qmt/qmt_inner_config.py + live/auto_orders.py（2026-12-22 实盘账号修正）
`data/qmt_inner_config.json` sim_account=false（910900002205 实盘账户）；live_token 删除 sim_account 旁路；write_orders 逐单校验四周期闸+实盘账号只收 sim=False；auto_orders 按候选周期查闸，未开周期只模拟不写 QMT（执行台账记原因）。

## live/drawdown_guard.py（2026-12-22）
回撤观察层：`--check` 打印市场状态+QMT持仓观察信号；`exit_mode=report` 只写 data/records/drawdown_guard.jsonl；`apply_open_policy` 对 CRASH 状态中线新开仓半仓+同锚点上限2只（短/长/基金默认不动）。接入 auto_orders + qmt_order_monitor(5分钟观察)。配置 data/drawdown_guard_config.json。

## leader/limit_adjust_pattern.py（2026-12-22 新增）
首板→调整段(1~8日)→连板/强势四日：P1 连续两日涨停 / P2 4日弱日≤1且涨停≥2；分析洗盘段量能/振幅/回撤/均线特征。2026-12-22 扩展：新增首板后直接连板统计（首板→≥2连板 168/1274=13.2%，≥3连板 28）与首板前 T-5~T-1 特征（直接连板更多来自缩量阴跌低位首板），写入归档 `first_board_continuation`。产物 data/stats_archive/limit_adjust_pattern.json + data/leader/limit_adjust_weights.json。用法：`python smalltools/leader/limit_adjust_pattern.py`。

## leader/limit_adjust_bt.py（2026-12-22 新增）
洗盘段打分权重回测验证（接生产前）：用 `data/leader/limit_adjust_weights.json` 对 `find_cases` 样本打分，评估 insample / oos_pre(2024-01-01~2026-02-18) / y2025 / walk_forward(2024-01~2025-06 拟合→2025-07~2026-02 测试) 的 AUC、Top10/20/30% 命中提升、分桶与前向 5/10 日收益。结果：OOS top 有提升但前向收益不稳定 → 暂不接生产。归档 `data/stats_archive/limit_adjust_weights_bt.json`。用法：`python smalltools/leader/limit_adjust_bt.py`。

## strategy/trade/TTradeDiscipline.kt（2026-12-22 新增，APK）
做T纪律闸：单票每日2次 / 预期差价<1.5%不触发 / 单日亏损后停手；TTradeEngine 查 Room t_trade_records，AutoTradeExecutor 用 pref 台账（TTradeDiscipline.checkPlan/recordFill），与 PC qmt_order_monitor 同口径。

## ui/gui/qmt_status_tab.py（2026-12-22 新增，exe 独立页）
QMT系统状态独立页（自动交易组 QMT 页旁边）：顶部状态 chips（含总闸/订单摘要）+ 3列卡片网格实时显示全部桥接文件（2s刷新）+ 关键日志；每卡第一行增加可读状态摘要（订单数/live/token、成交最新状态、心跳 age 等），双击卡片或日志弹出 1180×820 大字号等宽放大窗（可复制），不再嵌在 QMT 页分段。

## ui/gui/holdings_merged_tab.py + trade_tab.py（2026-12-22 exe 修正）
账户概览工具条「买卖评估/操作方式/逐票实盘/自然语言」等四字按钮移除固定宽度按文字自适应；做T/波段/解套后台建议调用 `t_position.advice(..., store=store)` 传入分片缓存，修复 `board_state` 回退加载整库导致的首次切换 7.9s 卡顿（现单票 0.004s），首次加载即时显示「后台计算中…」。

## ui/gui/paper_monitor_tab.py（2026-12-22 新增，exe 自动交易→模拟盘）
模拟盘交易监控页（与 QMT 同级，放 QMT 右侧）：paper 账户总资产/可用现金/持仓市值/持仓只数 KPI + 模拟盘持仓表 + 最近执行流水（数据来自 `ui.auto_jobs.JobEngine("paper")`）。只读 + 手动「刷新」，不自动刷新/不自动取数。app.py 注册 `模拟盘` tab；apk_layout TREE 自动交易组顺序 交易与运维/任务管理/QMT/模拟盘/QMT系统状态。

## exe 手动刷新纪律（2026-12-22，skill exe-manual-refresh）
exe 页面禁止自动刷新/自动取数/自动执行算法（去 QTimer 周期刷新、showEvent 自动 reload、启动预热 _prewarm_common_tabs、构造期重计算）；所有页面保留/补充显式刷新控件，用户点击后再执行。自动交易页：交易与运维扁平单页（5 场景 + 异常处置右侧 📖 README，无实盘闸门/无内嵌子页签）；任务管理（原模拟盘任务管理）含实盘闸门+任务设置+流水；模拟盘为 paper 监控页；QMT/QMT系统状态手动刷新（QMT状态 2s 定时已移除）。后台守护（自动选股 publish / 自动做T qmt_order_monitor 等）不受影响。规则见 `.codebuddy/skills/exe-manual-refresh/SKILL.md`。

## qmt/qmt_order_monitor.py + daemon/daemon_health.py（2026-12-22 心跳修复）
常驻循环新增 `daemon_health.write_heartbeat("qmt_order_monitor", ...)`（启动即刻+每轮写入 mode/phase/trade_window/pending），`DAEMON_KEYS` 登记 `qmt_order_monitor` cmdline 关键字；修复 watchdog 启动自验「25s 未建立心跳」反复终止重拉。验证：`python smalltools/daemon/daemon_ctl.py start qmt_order_monitor` → 已启动（心跳已建立）。

## live/auto_orders.py 数量参数（2026-12-22）
`data/qmt_bridge/auto_orders_config.json` 新增读取 `qty`（固定每单股数，如 100=一手；覆盖风险预算 sizing，env `AUTO_ORDERS_QTY`）与 `daily_max_orders`（全天 auto_orders 自动单上限；env `AUTO_ORDERS_DAILY_MAX`），与 `max_orders`（每轮上限）配合。当前设置 `max_orders=1 / daily_max_orders=1 / qty=100 / enabled=true`（早盘只取 1 只、每只 1 手、全天只 1 笔；实盘真下单仍受 TRADE_LIVE+四周期闸控制）。

## exe 任务管理：选股自动单参数 UI（2026-12-22）
`AutoQuant/ui/gui/auto_trade_tab.py` 任务管理页新增「选股自动单参数」区（enabled / max_orders / daily_max_orders / qty），读写同一份 `data/qmt_bridge/auto_orders_config.json`，点「💾 保存自动单参数」后后台 auto_orders 下一轮生效（无需重启 publish）。区别于：任务设置=auto_jobs.json 模拟盘条件单；实盘闸门=live_trade_flags.json。

## exe 构造期自动加载残留清理 + 冻结路径修复（2026-12-22）
`ambush_tab/market_hot_tab/news_tab/notes_tab/pipeline_tab/strategy_list_tab/stats_tab/t_patrol_tab/settings_tab` 去构造期自动 reload/refresh，补状态提示与「刷新列表/重新读取/刷新」按钮；`app.py` 删除 `_prewarm_common_tabs` 死代码；`t_patrol_tab` 删除未启动 QTimer。修 frozen 版 `strategy_list_tab._app_root()` / `pipeline_tab.USECASE_DIR` 路径（策略页曾 0 条、Pipeline 列表为空），`_preview_flow` 改 `ui.gui.pipeline_flow` 导入，`pipeline_flow.PREVIEW_OUT` 改用 `repo_data_dir()`，`strategy_list_tab.run_selected()` 改用 `py_runner.python_exe()`。最终 UIA 实测：策略 33 条、Pipeline 65 条、做T巡诊 37 只，日志无异常。

## market/ice_boil_stats.py（2026-12-22 新增，冰点/沸点统计）
统计今日全市场涨跌家数/涨跌停/成交额（新浪 hs_a + 腾讯指数/ETF）、本地池 2010-2026 宽度分桶（冰点/偏冷/中性/偏热/沸点 + 冰点按量能拆分）、上证 2008-2026 指数冰点/沸点前向收益、588170 当前条件（自身跌>=4%/科创50跌>=2%/宽度冰点）未来上升概率。输出 `data/stats_archive/ice_boil_stats.json` + `data/stats/ice_boil_stats_latest.json`；手册 §28。命令：`python smalltools/market/ice_boil_stats.py`（约 80s，--no-fetch 可跳过今日网络抓取）。

## exe UI 立即显示 + 刷新右上角 + 备选池完整池（2026-12-22）
- `watchlist_tab.py`：备选池改为完整 CandidatePool 口径（candidate_universe+强势股+涨停回调+热门股/ETF热门+云同步，762 只），列拆「评分」「备注」两列，进入即显示。
- 立即显示（本地/实时读取，非算法）：`ambush_tab`（雷达top10+实时价后台补）、`etf_tab`（修 frozen 路径）、`dividend_tab`（有缓存即显示）、`dip_tab`（显示上次扫描缓存）、`market_hot_tab`（缓存+后台刷新）、`market_overview_tab`、`holdings_merged_tab`（账户自动/通知自动）、`t_patrol_tab`、`qmt_status_tab`、`paper_monitor_tab`、`qmt_monitor_tab`（缓存+后台刷新）、`auto_trade_tab`、`daemon_center_tab`、`notes/news/tools/strategy_list/pipeline/stats/settings`。
- 手动刷新仅保留算法页：做T/波段/解套、抄底扫描、因子体检/ML、回测、选股四周期、池扫描。刷新控件统一顶行右上角；持仓子页用 `QTabWidget.setCornerWidget` 与页签同水平线。QMT/交易运维字体提亮放大（12px/600/白字 + 表格高对比）。

## exe 冻结版读写路径统一仓库 data/（2026-12-22）
`ui/paths.py`（`_find_repo_root` 上溯 7 层 + `app_path` frozen 优先 `repo/AutoQuant`）、`ui/data.py`、`ui/board_search.py`、`ui/memory_body.py`、`cloudsync/cos_utils.py`、`gui/{auto_trade,qmt_monitor,qmt_status}_tab.py`，以及 smalltools 进程内模块（`live_trade_switch/auto_orders/trade_gateway/trade_guard/dividend_watch/dividend_hold/watchlist/nl_t_plan/ambush_rank/market_support/market_db/rt_quote/qmt_live/qmt_snapshot/qmt_inner_config/qmt_sim_to_view/kline_store/virtual_trading/vnpy_broker/data_root/prod_paths/code_name/push_bundle/review_tools/dip_scan/t_position`）统一在 frozen 时走 `bootstrap.repo_root()/data`，找不到仓库才回退 exe 同级 data。修「任务管理实盘闸门/自动单参数重开丢设置、exe 读旧静态 data」。手册 §30。

## market/volume_timing_stats.py（2026-12-22 新增，成交量×时段统计）
新浪 30m K（约128交易日）统计 4 大指数+588170：开盘30m量能×方向→当日收阳/10点后收益/正T反T环境；各时段放量→下一时段/至收盘收益；上午累计量能→午后强弱；日高/日低时段分布。产物 `data/stats/volume_timing_stats_latest.json` + `data/stats_archive/volume_timing_stats.json`；手册 §31。被 `signals/volume_market_signal.py` 消费（并新增冰点/沸点 breadth 与重写 10点量=上证30m首根/前20日均量）。

## exe 路径设置 + QMT 目录可配（2026-12-22）
`ui/paths.py`（`paths.json` 于 `%APPDATA%\AutoQuant`、`qmt_root()`）、`run_gui._pin_repo_root`、`smalltools/util/bootstrap.py`（`qmt_root/configured_repo_root`）、`py_runner`；`我的→设置` 新增仓库根目录/QMT 安装目录选择框；`qmt_dat_import/qmt_force_select/qmt_order_watch/qmt_order_keepalive/qmt_sim_audit/qmt_status/qmt_instance_ctl/qmt_wbo_version/qmt_status_tab/ops_tab` 改走 `qmt_root()`；`review_tab.show_volume_signal` 增宽度/时段环境行。手册 §31。

## bt/etf_t_sellfly_ab.py（2026-12-23 新增，卖飞归因 + 近价买回 A/B）
复算 588170 近 120 日「卖飞」与当日大盘(科创50/上证)关系、卖价−1~5 tick 近价买回的完成率/净利增量、分钟高/低点半小时内分布；产物 `data/stats_archive/etf_t_sellfly_ab.json`，手册 §230。命令：`python smalltools/bt/etf_t_sellfly_ab.py`（约 1.5s，全本地无外网）。配套纯函数：`smalltools/t/stock_t_profile.py` 的 `near_rebuy_delta()`（按 tick/双边费算折价）与 `pick_tier()`（按上证+关联指数+个股实时走势给稳健/激进档建议）；`smalltools/qmt/qmt_order_monitor.py` 的 `reverse_t_near_rebuy`（默认 False，待确认开启）。

## qmt/qmt_minute_dat_import.py + bt/etf_t_fly_nextopen.py（2026-12-23 新增，分钟历史/卖飞次日概率）
`qmt_minute_dat_import.py` 从本地 QMT `datadir/{SH,SZ}/60/*.DAT` 导入全池 1m 历史到 `data/minute_history/YYYYMMDD.json`（2642 只/157 日/106 万根，不开代理；`--all` / `--from-export` / `--probe CODE`）；`etf_t_fly_nextopen.py` 统计卖飞日成交量倍数、次日开盘>尾盘概率与分钟级严格「先高后低」，产物 `data/stats_archive/etf_t_fly_nextopen.json`，手册 §231。配套生产开关已写 `data/qmt_order_monitor.json`（近价买回+卖飞延期、不追高）；`stock_t_profile.predict_next_open()` 读统计基线给次日高开预测。

## push/pick_quality_gate.py（2026-12-23 新增，选股共振≥3 + K线当日硬门槛）
单一事实源：合并主库分片/短线库/QMT `kline_export.json` 取最新日线，要求末根日期=asof 且 `resonance_gate.state_of_snaps` 满足信号日细化口径（当天买>=3且卖=0；同日卖点失效、次日卖点+下跌失效）+ active_buy；把买/卖信号时间、价格、买卖共振数写 `data/records/resonance_signals.jsonl` 并挂 `push_latest.pick_meta.items[code]`。已接 `push_bundle.py` 与 `wbo_short.py`，APK `PcCandidateBridge`/`AutoPickScheduler` 同步消费（2026-12-26 信号日口径细化）。手册 §232/§251。命令：`python smalltools/push/pick_quality_gate.py --check 300674,003021,002432`。

## bt/etf_t_near_rebuy_opt.py + ambush/ambush_source_stats.py（2026-12-24 新增）
`etf_t_near_rebuy_opt.py`：588170 近价买回折价寻优，证明最优折价=step/2（0.005/0.010），产物 `data/stats_archive/etf_t_near_rebuy_opt.json`，手册 §233；`bt/t_unified_retest.py`：ETF 与个股统一 doT 脚本 120 日复测，产物 `data/stats_archive/t_unified_retest_20261224.json`，手册 §234；`ambush_source_stats.py`：聚合 PC 当日 8 类股池埋伏名单 + 扫描股票池五条件 D+5 准确率排名，产物 `data/ambush_source_stats.json`，由 `push_bundle.upload()` 上传 COS，APK「远程→下载→股池埋伏结果」消费。做T参数完整方法论见 `.codebuddy/skills/stock-t-profile-playbook/SKILL.md`。

## bt/ambush_compare_bt.py + bt/t_10x10_val.py + bt/pick_and_t_10x10.py（2026-12-24 新增）
- `bt/ambush_compare_bt.py`：股池埋伏各口径横向回测（2016-2026，835 只，去重 5 日）：共振≥3 / +卖过滤 / +趋势闸 / +有效性 / 完整共振埋伏 / MACD绿翻红 / 抄底 / 波段低吸/高抛/上升优先/下降优先/wave谷双拐；输出 `data/stats_archive/ambush_compare_bt.json`（D+5 胜率/均值/盈亏比、D+1~D+5 最高/最低）。命令：`python smalltools/bt/ambush_compare_bt.py --start 2016-01-01`（全量约 25 分钟）。
- `bt/t_10x10_val.py`：统一做T小样本验证（10 个股 + 10 ETF，重点 588170），日线 OHLC 保守口径（高抛=开盘+step/2，回落=高抛-step 或 step/2 近价买回净利≥50），输出 `data/stats_archive/t_10x10_val_20261224.json`。命令：`python smalltools/bt/t_10x10_val.py`。
- `bt/pick_and_t_10x10.py`：选股验证（最近 10 只有 D+5 前向数据的台账入选股）+ 引用做T结果，输出 `data/stats_archive/pick_and_t_10x10_20261224.json`。命令：`python smalltools/bt/pick_and_t_10x10.py`。
- `term/mid_select_bt.py` 新增 `--codes` 限定股票池（指数自动保留，小样本验证用；默认多周期产物修正为 `data/stats/period_select_bt.json`）。

## bt/wave_valley_short_ab.py（2026-12-24 新增）
生产链 `wbo_short.scan_short` 的同候选配对 A/B（基线 vs `WBO_WAVE_VALLEY_BONUS` 加分），输出 `data/stats_archive/wave_valley_short_ab.json`（锚点明细 + 基线/处理组 D+5 胜率/均值/PF + 配对差）。命令：`python smalltools/bt/wave_valley_short_ab.py --start 2023-01-01 --step 10 --bonus 20`（97 锚点约 5.6 分钟）。结论（噪声级提升、不接入生产）与逐票清仓上限/档位统一见手册 §237。

## qmt/qmt_dat_highdiv_fill.py + bt/wave_valley_fill_ab.py（2026-12-24 新增）
- `qmt/qmt_dat_highdiv_fill.py`：从 `D:/QMT/datadir/{SH,SZ}/86400/*.DAT` 补齐高息池缺席票，经 `kline_rebuild.rebuild_qcf` + 东财送转记录还原前复权后写回 `kline_store.json` 并重建分片（891→919 只，高息池覆盖 88/94=93.6%）；产物 `data/stats_archive/qmt_highdiv_backfill.json`。命令：`python smalltools/qmt/qmt_dat_highdiv_fill.py`（dry）/ `--apply`（写回）。手册 §239。
- `bt/wave_valley_fill_ab.py`：验证 `wbo_short.WBO_WAVE_FILL_POOL=1`（WBO 候选不足 top5 时用 wave谷双拐全池补空缺，默认 off），同锚点两次生产扫描组合级 A/B，产物 `data/stats_archive/wave_valley_fill_ab.json`。命令：`python smalltools/bt/wave_valley_fill_ab.py --start 2023-01-01 --step 10`。97 锚点约 17.8 分钟，结论：补池 +95 票次但均收益 1.530→1.292%/PF 1.476→1.467、最高价配对 −0.600pp，配对 12 赢 12 负属噪声 → 维持默认 off、不接生产，见手册 §239 第 9 条。

## bt/etf_intraday_volume_price.py（2026-12-24 新增）
用 `data/minute_history/*.json` + 当日 `data/qmt_bridge/minute_export.json` 的 1 分钟 OHLCV 验证早盘放量下跌 / 上午放量上涨+下午缩量 / 尾盘放量下跌三组量价规律，统计高后回撤、低点时段与次日表现，并逐日复盘 588170。产物 `data/stats_archive/etf_intraday_volume_price.json`。命令：`python smalltools/bt/etf_intraday_volume_price.py`。结论（588170 仅 3 天、全池 81% 偏 12/11 单日，不能拟合生产参数；首要阻塞是 QMT 拒 ETF）见手册 §240 第 3 条。配套修复：`core/qmt/WBO.py::WBO_VERSION=v20261224a` + `data/qmt_bridge/etf_allow.json`（ETF 窄白名单，后于 v20261224b 撤除并删除）、`short_t_exit._build_bridge_order`（大单拆成 ≤3 万）、`push_bundle.load_json`、`holdings_flow_daemon` / `t_trade_usecase` / `holdings_mgmt` / `position_trail_alert` 四处守护 DAG 真 bug。

## t/dynamic_position_lot.py（2026-12-24 新增）
滚动T动态仓位模式：`data/t_stock_profiles.json` 设 `lotMode="dynamic"` 生效（588170 已开），当日已实现盈利且 MA20 未破 → 单次量放大到上限 20% 底仓，趋势破 10%、无闭环盈亏 10%/5%、亏损或 `t_day.loss_stop` → 0%；盈亏读 `data/records/qmt_order_monitor.jsonl` 事件，回落 `fills.json` REVT 配对。接线于 `rolling_t.plan_t()`，不改变挂单价与买回策略。手册 §242。

## bt/intraday_vp_quadrant.py + t/vp_quadrant_gate.py + qmt/qmt_minute_sync.py（2026-12-24 新增）
- `bt/intraday_vp_quadrant.py`：分时量价四象限（放量拉升/放量下跌/缩量拉升/缩量下跌，量比+价格方向+当日分位+PV_corr+CMF）统计，输出 `data/stats_archive/intraday_vp_quadrant.json`（159 天 / 35605 窗，含位置交叉与 588170 复盘）。命令：`python smalltools/bt/intraday_vp_quadrant.py`。
- `t/vp_quadrant_gate.py`：只读象限标注（接 `rolling_t.plan_t`）+ 可选买回软闸（`data/qmt_order_monitor.json::vp_quadrant_gate`，默认 off；分钟线 >5 分钟不新鲜不拦）。
- `qmt/qmt_minute_sync.py`：新增 `--codes` / `--download`，配合 WBO `v20261224d` 调 QMT 内置 `download_history_data` 补 1m 历史。命令：`python smalltools/qmt/qmt_minute_sync.py --download --codes 588170.SH 1 20251201 20261224`。手册 §243。

## bt/rolling_t_588170_vp.py（2026-12-25 新增）
588170 滚动做T × 分时量价四象限回测：4 天 1m 事件驱动（开盘锚定、step 网格、每日≤3轮、14:45 强平、qty=20000），基线 vs 量价闸 A/B；产物 `data/stats_archive/rolling_t_588170_vp.json`。命令：`python smalltools/bt/rolling_t_588170_vp.py`。结果：最优 step 0.008 共 7 轮 +656 元，量价闸 4 天触发 0 次与基线相同（588170 30m 多为平量/震荡）。同批修复 `bt/intraday_vp_quadrant.py::load_days()` 把 minute_export 按导出时刻误标新交易日的 bug（恢复 159 天）。详见手册 §245。

## bt/vp_quadrant_t_ab.py（2026-12-24 新增）
量价四象限软闸接入做T买回的 A/B 回测（159 天 30m 窗、30164 笔、触发 376 笔），产物 `data/stats_archive/vp_quadrant_t_ab.json`。命令：`python smalltools/bt/vp_quadrant_t_ab.py`。结论：均收益 +8.06 元/笔（+0.05%）但胜率/PF 略降、588170 无变化 → 维持 `vp_quadrant_gate=false` 不接生产，详见手册 §244。

## bt/t_patrol_bt.py（2026-12-26 新增，做T巡诊回测）
读取 `data/apk_picks/t_recs.jsonl` + `kline_store` 分片，统计 T_BUY/RT_SELL 前向3日收益/方向胜/hit1% 分桶（下跌中/支撑低吸/低开/早盘冲高/高开/阻力/拉升中），并对比巡诊配对旧 FIFO vs「同日优先+LIFO」；产物 `data/stats_archive/t_patrol_bt.json`，手册 §251；方法论/结论见 `.codebuddy/skills/t-patrol-backtest/SKILL.md`。命令：`python smalltools/bt/t_patrol_bt.py`（约1s，全本地）。**已接入每日收盘守护**：`publish_candidates.daemon_serve` 15:35 槽位（rhythm flag `tpatrol`，等 15:25 K线库更新后）进程内调用 `t_patrol_bt.run(quiet=True)`，失败按退避重试、不阻塞后续。

## bt/t_time_opt_588170.py（2026-12-26 新增，588170 最新做T算法分钟级时间/买卖/成功率/盈亏比回测）
读 `D:/QMT/datadir/SH/60/588170.DAT`（QMT 60s，实测 243 个完整交易日 / 2025-12-24~2026-12-24，每日 241 根），按 588170 当前参数与最新滚动反T算法（锚=启动时价格，高抛=锚+step/2，近价买回=高抛-step/2 且 `near_rebuy_delta` 覆盖双边费+净利≥50元/轮，每日≤2轮、14:30后不新开、14:40截止、90min超时按截止分钟收盘盯市；不追高）逐日回测：稳健档 `step=0.01×20000` 与激进对照 `0.02×40000`；输出触发/完成/超时卖飞拆分、盈亏比/PF、卖点分时桶、启动时段网格、日内高低点时点、成交偏移。产物 `data/stats_archive/t_time_opt_588170.json`，手册 §251 第10条。命令：`python smalltools/bt/t_time_opt_588170.py`（约10s，全本地）。结论：稳健档 243日净利 -23,823 元/PF0.52（已完成193笔 +133元/笔 vs 超时卖飞73笔 -678元/笔→亏在卖飞），09:30 启动最大亏损，10:00/13:30/14:00 相对最优但仍为负。

## bt/t_588170_param_lab.py（2026-12-26 新增，588170 参数实验室：轮次上限/小仓位/买回/时段）
在 `t_time_opt_588170.py` 基础上做 180 组 start×step×lot×买回网格（243 日 60s DAT），验证：①每日≤2轮来自纪律闸而非寻优，放宽到4/8/99轮亏损扩大；②1000份受 ETF 双边最低费6元约束，净利目标按 `max(2, lot×0.0025)` 缩放；③卖飞已按 90min/14:40 收盘买回兑现，大仓位用「卖价+0.5%提前认错买回」少亏38%；④唯一正收益区 14:00 启动 + step≥0.03 + lot≥5000（PF1.27~1.57，小样本，未改生产）。产物 `data/stats_archive/t_588170_param_lab.json`；经验笔记 `docs/archive/经验归档/经验笔记.md` 第十二节；手册 §252 第2条。命令：`python smalltools/bt/t_588170_param_lab.py`。

## bt/ice_boil_four_index_swing_bt.py（2026-12-26 新增，冰点/沸点与四指数三共振波段统计）
本地池 882 只 / 宽度 3877 日（2010-12~2026-12），统计冰点(<=20%)/沸点(>=80%)、四指数 UP 组合（含「上证UP且≥3UP」）的 H=5/10/20/60 个股/上证/池等权胜率、均值、盈亏比、PF，以及「冰点买→首沸点卖」「沸点卖→首冰点买」配对波段。结论：宽度切换做波段不成立（冰点→沸点 PF1.06 扣费转负、反向 PF0.79）；上证+≥3UP 买指数/宽基正期望（上证 fwd20 PF2.02、4/4UP PF2.72）；冰点+上证UP且≥3UP（45日）个股 fwd10 59.9%/+3.38%/PF2.76 仅适 5~10 日短波段。产物 `data/stats_archive/ice_boil_four_index_swing.json`；经验笔记第十三节；手册 §252 第3条。命令：`python smalltools/bt/ice_boil_four_index_swing_bt.py`（约30s）。

## bt/t_micro_588170.py（2026-12-26 新增，588170 做T微观结构：5/10日线/板块×上证/缺口/高频step/时段）
数据 588170 60s DAT 243 日 + kline_store 指数日线。输出：①长历史板块(科创50/创业板)与上证背离/同步的次日胜率盈亏比；②588170 开盘缺口（高开/平开/低开）情绪与 T 结果；③昨日振幅→今日振幅回归/分档；④30min 时段涨跌与高低点分布（按上证涨跌分组）；⑤step 0.005~0.02 高频对照（cutoff/stop_up）；⑥5/10 日线/双指数过滤。产物 `data/stats_archive/t_micro_588170.json`；经验笔记第十四节；手册 §253。命令：`python smalltools/bt/t_micro_588170.py`（约15s）。
关键结论：反T只在空头/昨收<MA5（-23,823→-4,203/PF0.75）；「板块涨上证跌」长历史次日偏强（证伪回落猜测），真正不稳是「板块跌上证涨」；高开日反T +1,829/PF1.26；step0.005 提频完成78.4%但胜率47.6%更差；09:30-10:00 占全天高低点 42%/42%，上证涨日早盘低点+尾盘冲高，上证跌日早盘高点+尾盘见低。

## t/t_preflight.py（2026-12-26 新增，做T前预检单一事实源；APK 镜像 TPreflight.kt）
只用 T-1 已知日线 + 当日开盘缺口：输出 mode(REVERSE_T/FORWARD_T/NO_T/WAIT)、allow_reverse_t、strong_next、stop_up_pct、step_range(0.01~0.02)、reasons。规则：高开>=+0.3% 且 (T-1板块/上证|涨跌|>=0.3% 或 昨收<MA5 或 MA5<MA10) → 反T允许（实测 n=69 胜87.0% 净利+5,113 PF3.02）；低开 → 禁反T、改正T（正T实测 +7,206/+13,346）；平开/高开横盘 → NO_T。强次日(T-1板块涨>+0.3%/K涨S跌/齐涨) → 卖价上方+0.5%提前认错买回、超时/14:40不再延后到次日。已接入 `t/rolling_t.plan_t`（预检不过不出单；make_plan 记 preflight_skips；step clamp；强次日强制 REVT）与 `qmt/qmt_order_monitor.decide_reverse_t`（登记 strong_next；强次日提前买回/截止当天买回）。命令：`python smalltools/t/t_preflight.py --code 588170`。skill：`.codebuddy/skills/t-preflight-stats/SKILL.md`；手册 §254；笔记 14.7。

## bt/t_588170_strategy_opt.py（2026-12-26 新增，588170 做T策略优化：T-1对齐×缺口/强次日买回/正T）
T-1 板块&上证 × 当日缺口、T-1 MA×缺口、强次日买回规则（cutoff/stop_up0.5%/force30m/force60m/step4折价）、step 0.01/0.015/0.02、低开正T 对照；产物 `data/stats_archive/t_588170_strategy_opt.json`；手册 §254；笔记 14.7。命令：`python smalltools/bt/t_588170_strategy_opt.py`。
同批：`market/breadth_regime.py` 新增 `four_index_up/up_ok`、`ice_notification_text/notify_ice`（宽度冰点通知，含缩量/平量/放量冰点历史 split）；`market/ice_boil_stats.py` `--notify` + 今日量能定性 + Sina 分页重试；`dip/dip_confirm.py` 四指数≥3 UP 抄底闸、`dip/dip_scan.py::notify_signals` 抄底信号通知；`qmt/qmt_order_monitor.py::net_reduce_rebuy_allowed` 回退为仅放量冰点或四指数≥3 UP 可回补；`t/dynamic_position_lot.market_guard` 冰点/四指数≥3UP 封顶5%。

## dividend/dividend_entry_bt.py（2026-12-26 新增，红利低波ETF + 高息周期股 入场位置统计）
回答「低波红利ETF买哪些/何时入手」「高息周期股买哪些/何时入手」：12 只主力红利/低波 ETF（2015 起，腾讯 newfqkline 前复权日线缓存 `data/cache/dividend_etf_kline.json`，名单/成交额缓存 `data/cache/dividend_etf_list.json`）× 高息周期池 6 行业 28 只中的 26 只（2021 起，store + `data/cache/_dividend_cache.json` TTM股息率≥4%，无未来函数），按上证 pos60/pos250/距250日高/年线 × 自身 pos60/pos250/回撤/年线分桶，输出 H=20/60/120/250 均值/中位/胜率/相对上证超额与当前快照。产物 `data/stats_archive/dividend_lowvol_etf_entry.json`、`data/stats_archive/dividend_cyclical_stock_entry.json`；手册 §255。命令：`python smalltools/dividend/dividend_entry_bt.py --refresh-etf`（首次抓 ETF 日线，约1分钟）；之后 `python smalltools/dividend/dividend_entry_bt.py`（全本地约10秒）。结论：ETF 自身贴年高 60日仅 +0.74%/胜52.3%，回撤10-15% +3.85%/71.7%、15-20% +5.31%/79.9%；高息周期股 上证 pos250<20% 历史 60日 +12.63%/胜80.8%、个股 pos60<20% 60日 +6.92%/胜67.6%，但指数回撤10-20% 时买最深低位超额为负（-1.29%）而相对抗跌股（pos60 60-80%）超额+4.76%。


## market/buy_point_signal.py + market/buy_point_stats.py（2026-12-26 新增，三类买点单一事实源 + 2008-2026回测；替换旧「冰点+四指数≥3UP」闸）
`buy_point_signal.py`：三类买点规则（恐慌性=跌停家数TOP3且≥前20日均值×2 + 全池等跌幅TOP3且≥前20日均值×2；左侧共振=可用指数连续3日low逐日抬高+收阳止跌；右侧确认=左侧后5日内上证中阳≥1.0%+多数指数放量≥1.2×前5日均量）。接口 `evaluate(store,asof)` / `gate_ok()` / `compute_flags()` / `state_on()`（近110根指数快算+结果缓存）。APK 镜像 `strategy/techsignal/BuyPointGate.kt`。已接线：`dip/dip_confirm.py`（index_gate/confirm_dips/summary_text）、`dip/dip_scan.py::notify_signals`、`publish_candidates._panic_dip_section`、`app/.../usecase_pipeline.py::_dip_market_gate` + `usecases/dip_buy_pipeline.xml n_dip_gate`、`qmt/qmt_order_monitor.net_reduce_rebuy_allowed`、`t/dynamic_position_lot.market_guard`；APK `DipPageFragment.kt` / `DipBuyNodes.kt::DipMarketGateNode` / `NodeRegistry.kt`。`buy_point_stats.py`：2008-2026（4614交易日）D+1~D+5 指数/全池等权胜率/均值/盈亏比/PF、分段2008-15/2016-26、旧闸对照；产物 `data/stats_archive/three_buy_points_2008.json`；手册 §256；经验笔记 §十七；skill `market-buy-points`。命令：`python smalltools/market/buy_point_signal.py`（当前状态）；`python smalltools/market/buy_point_stats.py`（约10s）。核心：右侧确认全池 D+1 胜72.8%/D+3 76.7%/D+5 69.9% 均+1.74%/盈亏比1.4~1.6；左侧共振全池 D+3/D+5 胜67.7/65.7%两段一致；恐慌买点 D+1 胜67~74% 但盈亏比0.67~0.74（小仓短打3~5日）；旧四指数≥3UP全池D+5胜59.3%/+0.63%较弱被替换。

## bt/t_588170_dynamic_switch.py（2026-12-27 新增，588170 做T动态切换：每日按 T-1+缺口只选一档）
复算用户列出的五个档位（高开+K涨S跌 step0.01 / T-1双跌+高开 step0.01 / 带预检高开反T / 低开正T step0.01 / step0.02），解释反T全基准 75.6% 胜率却净利 −23,823 的原因（完成 193 笔 +25,668.5 vs 超时 73 笔 −49,491.7，盈亏比 0.17），并给出动态A/B/C 三套每日一档组合（动态B 胜率 89.4% 净利 +18,458.8 PF3.08 回撤 −1,966.5）；产物 `data/stats_archive/t_588170_dynamic_switch.json`；手册 §258。命令：`python smalltools/bt/t_588170_dynamic_switch.py`。
同批：`kline/minute_history_fetch.py` 修复腾讯分时字符串行解析 + 返回日期校验 + `tx_code` 多格式 + ETF `5` 前缀；`dividend/dividend_minute_fetch.py` 下载 12 红利 ETF + 94 高息池股 1m 分时 → `data/minute_history/dividend_t/` + `data/stats_archive/dividend_minute_fetch.json`；`tools/exe_smoke_full.py` / `tools/exe_ui_click_probe.py` / 新 `tools/exe_ui_smoke_sweep.py` 加模态弹窗自动确认与冻结包窗口匹配；`AutoQuant/ui/gui/tool_commands.py` 命令表新增「做T复现」8 条。

## qmt/qmt_bridge_flow_sim.py + qmt/qmt_deals_recover.py（2026-12-27 新增，桥接全链路模拟 + 真实成交历史恢复）
`qmt_bridge_flow_sim.py` 在 `output/qmt_bridge_sim_root` 隔离目录模拟 `build_order → submit_sell/buy_orders → B|/S| remark → WBO.resonance_poll/passorder → SENT/DEAL → _export_deals/deals_history → submit_cancels/process_cancels → orders_export`，13/13 通过（跨日调用前须重置 `ctx._last_deal = 0` 绕过 60s 节流）。命令：`python smalltools/qmt/qmt_bridge_flow_sim.py`。
`qmt_deals_recover.py` 从 QMT 客户端 `D:/QMT/userdata/users/<acct>/XtTradeData/*.ldb` 解析「限价买入/卖出成交」日志（含 Unix 秒时间戳），去重合并进 `data/qmt_bridge/deals_history.json`，已恢复 12-25 的 8 笔 588170 真实成交（含 14:29:58 卖 0.714×23500）。命令：`python smalltools/qmt/qmt_deals_recover.py [--dry]`。配套：`core/qmt/WBO.py::_export_deals` 累积 `deals_history.json`（需 QMT「模型交易」重载生效）；`AutoQuant/ui/gui/qmt_data_tab.py` 当日为空时回退历史成交。手册 §267，产物 `data/stats_archive/qmt_bridge_sim_20261227.json`。

## bt/stock_t_stats.py + qmt/qmt_minute_dat_import.py --codes（2026-12-28 新增，单票一年做T统计 + 定向 1m DAT 导入）
`qmt_minute_dat_import.py` 新增 `--codes 588170,002123` 只导入指定票 QMT 60s DAT（避免全池数百文件 IO）；588170 实测导入一年 244 日 / 58554 根。命令：`python smalltools/qmt/qmt_minute_dat_import.py --codes 588170,002123`。
`stock_t_stats.py` 单票一年日K/1m限价单做T统计（T-1 锚，低开正T/高开反T，佣金万1可配、最低5元可配、卖出万5印花税），网格 `entry/tgt` 六档 + 买入持有/MA20/pos60；支持 `--codes`/`--qty`/`--start`/`--minute`/`--min-comm`/`--comm-rate`/`--stamp-rate`。命令：`python smalltools/bt/stock_t_stats.py --codes sh588170,sz002123 --qty 20000,1000`、`python smalltools/bt/stock_t_stats.py --minute --codes sz002123 --qty 300 --min-comm 5 --comm-rate 0.0001`。产物 `data/stats_archive/stock_t_stats_20261228.json`、`stock_t_minute_stats_20261228.json`；手册 §268/§269。

## daemon/daemon_shim.py（2026-12-28 新增，协作式停止，沙箱免 taskkill）
`daemon_ctl.start_one()` 经 shim 派生真正守护，`daemon_health.request_stop/stop_requested/clear_stop` 用 `run/stop/stop_<tag>.flag` 通知 shim 只终止自己派生的子进程；`stop_one` 优先协作停止，失败才回落 taskkill。实测运行中 `restart scan` 协作重启成功。命令：`python smalltools/daemon/daemon_ctl.py restart <name|all>`。手册 §269。

## t/t_auto_params.py + bt/relvol_pick_eval.py（2026-12-28 新增，做T系统自算与量能选股评估）
`t/t_auto_params.py` 收盘后按最新已收日线+近120日回测+T-1区间分档自动重算做T参数，落 `data/t_auto_params.json`；UI 默认展示最新统计，用户当日设置优先，提供「系统自算 ⇄ 用户设置」切换；`holdings_flow_daemon` 每轮收盘后调用 `refresh()`。命令：`python smalltools/t/t_auto_params.py 588170 --force`。
`bt/relvol_pick_eval.py` 评估「相对大盘量能≥+10% / 5日最大÷20日中位≥1.3x」用于选股的增量（58锚点×837只，结论：不进选股打分）。命令：`python smalltools/bt/relvol_pick_eval.py`，产物 `data/stats_archive/relvol_pick_eval_20261228.json`；手册 §278。

## util/codebuddy_accounts.py（2026-12-28 新增，CodeBuddy 多账户 JSON 配置）
配置文件在仓库外 `~/.codebuddy/accounts.json`（可 `CODEBUDDY_ACCOUNTS_JSON` 覆盖），保存 skychin / Tanks 等账户的 api_key 与 environment，不进 git；`--use <账户>` 切换默认并自动注入 `CODEBUDDY_API_KEY / CODEBUDDY_ENVIRONMENT / CODEBUDDY_INTERNET_ENVIRONMENT`，`--user-env` 仅把公共 `CODEBUDDY_ENVIRONMENT=internal` 持久化到 HKCU\Environment。命令：`python smalltools/util/codebuddy_accounts.py --init`、`--list`、`--use skychin --user-env`。桥 `openai_bridge.mjs` 读同一 JSON，支持请求体 `{"account":"Tanks"}` 逐请求切换（两账户可同时配置），改 JSON 2 秒自动重载；`bridge_daemon.py` 启动桥时注入当前账户环境。详见 `.codebuddy/skills/stock-deep-analysis/SKILL.md` §3。


## t/holding_plan_stats.py（2026-12-29 新增，按票持仓管理系统默认参数 + exe 通用持仓管理面板）
按票统计「长期底仓 / 每日做T / 加仓一档 / 加仓二档 / 防守暂停 / 量能暂停」系统默认值，缓存 `data/records/holding_plan_defaults.json`；588170 采用 §279/§280 QMT 1m 定稿，其余票优先 QMT 1m A 单档小网格重标 entry/tgt，无 1m 回落日线口径（标注置信度较低）；可用/总持仓<1000 股自动判「不适合做T」（t_enabled=False/t_qty=0）。命令：`python smalltools/t/holding_plan_stats.py --all`、`--code 588170 --refresh`。用户手改值落 `data/records/holding_plan_user.json`；exe 入口 `AutoQuant/ui/gui/holdings_merged_tab.py::open_holding_manage_dialog`（持仓页双击/右键），做T参数仅「自动交易→账户管理」双击/右键。手册 §281。

## t/t_auto_params.py --live（2026-12-29 新增，实时行情覆写生产做T参数）
588170 按 data/records/t_588170_scheme.json 的 QMT 1m | A 单档固定 entry0.3%/tgt0.6%/40000 股 + 实时行情锚点重算，同时写 data/t_auto_params.json 与 data/t_stock_profiles.json，清除 min_sell_price=0.735 拦截与 full_roll；rolling_t 仅动态档执行 clamp_step。命令 `python smalltools/t/t_auto_params.py --live`。同批修 `t/t_signal_push.py::format_card` 读 short_t_exit 的 price/cur_price/sell_qty 字段，消除「高抛 0.000 / 建议总持仓」错误卡片。手册 §282。

## bt/t_588170_v4_ab.py（2026-12-29 新增，v4 打分引擎 vs A 单档固定离线 A/B）
246 日 QMT 1m + T-1 日线复现 refer_docs/t_engine_588170_v4_complete.md 的指标/层级闸/打分/状态机，网格 18 组 + 去层级闸裸打分 6 组；归档 data/stats_archive/t_588170_v4_vs_A_ab.json；结论：文档口径 0 笔成交（层级闸否决高分），裸打分净+5377/回撤-6936 远不如 A 单档 +23620/PF1.81，不接生产。同批给 t_order_gate 加 ETF 溢价>0.5% 禁买闸与做T单笔禁整仓卖出、给 short_t_exit/t_signal_push 统一价量字段并限幅。命令 `python smalltools/bt/t_588170_v4_ab.py`。手册 §283。
## bt/t_588170_tail_cancel_bt.py（2026-12-29 新增，尾盘 14:45 撤单 vs 主动卖再买回 / 强制买回）
245 日 QMT 1m 回测 14:11/14:30 挂单到 14:45 未成交的三种处理，以及已成交卖单在 14:45 高于卖价时「当天强制买回 vs 次日补回」；结论：尾盘拉升 44.5% 且次日低开 54.1%，主动卖再买回均 -87.36 元/笔（胜率 34.1%），强制尾盘追回滚亏均 -2164 元/笔，撤单平局最优。归档 data/stats_archive/t_588170_tail_cancel_bt.json；同批 qmt_order_monitor 改 14:45 未成交撤单、满仓滚动截止不追高、修 orders_export 缺标记导致撤单规则失效，t_order_gate 加下单前大幅减仓(>=30%)通知人工与磨底脉冲闸 0.8%，修 trade_guard 500 股误拦 ETF 回补。命令 `python smalltools/bt/t_588170_tail_cancel_bt.py`。手册 §285。

## 自动选股双轨配置（2026-12-29，paper / QMT 各自独立启用与周期）
`data/qmt_bridge/auto_orders_config.json` 增 paper_enabled/paper_periods、qmt_enabled/qmt_periods，selection_target 支持 both；`smalltools/live/auto_orders.py::track_config` 单一事实源；exe「自动交易→任务管理→⚙自动选股配置」重构为公共区 + 🧪paper 栏 + ⚡QMT 栏（每周期实盘放行勾选共用于 live_trade_switch），删除任务设置里多余的「⚡允许实盘」开关；执行流水加通道列与 QMT 实盘委托视角，任务绩效归因按 (通道,标的) 分 FIFO 队列并扣费用。手册 §286。
## market/etf_volume_regime_stats.py（2026-12-29 新增，动态地量/冰点沸点/科技板块拉升量能）
单键流式读 kline_store.json（588170/科创50/科创50ETF/上证），以近60日成交额分位为主定义地量/缩量/平量/放量/天量与量价冰点、沸点、磨底地量（规避 ETF 规模扩张导致 250 日绝对额非平稳）；按 vr20 分档统计 588170 5日冲高≥3% / 10日≥+5% 概率，产出 data/stats_archive/etf_volume_regime_stats.json。命令 `python smalltools/market/etf_volume_regime_stats.py`。同批 t_order_gate 加早尾盘不追高闸与方向判定修复、qmt_order_monitor 加尾盘趋势例外与高开不追高买回、exe paper 栏取消周期开关。手册 §287/§288。
## market/oscillation_timing.py + bt/t_588170_lot_ab.py + t/holding_plan_params.py（2026-12-29 新增）
`oscillation_timing.py` 动态判震荡 + 尾盘放量/缩量拉升×涨跌家数情绪 + 早盘10点前不参与（mtime+60s 缓存 373MB 行情库），接入 `t_order_gate` 与 `qmt_order_monitor`；`t_588170_lot_ab.py` 做T股数 1万/2万/3万/4万网格 + 主升浪踏空敞口，归档 `data/stats_archive/t_588170_lot_ab.json`；`holding_plan_params.py::effective_plan` 合并系统默认与用户覆盖，令持仓管理保存后后台即时生效。同批修 `core/qmt/WBO.py::_call_cancel_fn` 第4参 int 引发的 `request_id` 异常并部署 `D:/QMT/python/WBO.py`。手册 §289。
## t/t_sector_gate.py（2026-12-29 新增，做T板块层闸：大盘 > 板块 > 个股）
读 data/etf_sector_trend.json 的 ETF 代理趋势（down 禁止正T低吸/买回，只许反T高抛减仓；大盘DOWN+板块DOWN 停做新开），接入 t_direction_gate.direction(code=...)、intraday_realtime_t 与 t_order_gate 买单；APK TDirectionGate.kt 已镜像。同批 t_order_gate 二次审计修 3 处逻辑错误（买单现价读取/早盘低吸误拦/尾盘无现价臆断）、holding_plan_params.effective_lot 落地 588170 磨底2万/放量4万动态股数、build_all.bat 更名 build.bat 并支持打包后 Enter 返回菜单。手册 §290。
## t/paper_data_source.py（2026-12-29 新增，paper 模拟盘 QMT 实时/分时优先）
QMT `market_snapshot.json`（fresh<=300s）优先、连不上回落 `market.rt_quote` 腾讯；分时走 `qmt_minute_reader.load_day_bars`。接入 `ui/auto_jobs.py::_rt_quote` 与 `_eval_t_grid`（QMT 1m VWAP ±1.5% 确认 + 动态股数）、`refresh_tab` 选股实时价。同批清除 PC 手工仓（备份 `data/records/holdings_pc_backup_20261229_234154.json`）、账户管理收敛 QMT/模拟盘两视角、paper 每周期巡诊信号 `data/records/paper_pick_signals.jsonl`、QMT 账户代替 PC 账户推送 APK（`qmt_live.py` + `push_bundle.py`）。手册 §293。

## market/etf_universe.py（2026-12-30 新增，全市场 ETF 池每日更新一次）
新浪 `Market_Center.getHQNodeData node=etf_hq_fund` 分页拉全市场 ETF（实测 1767 只，含 588080 科创50ETF易方达），东财 clist 备用；落 `data/etf_universe.json` 并镜像 `app/src/main/assets/data/etf_universe.json`，`push_bundle.build()` 每日调用 `refresh_if_stale()` 并以 `items["etf_universe"]` 精简格式下发 APK filesDir 覆盖，供「雷达→ETF」搜索覆盖所有 ETF（原来只搜 47 只预设基金）。命令：`python smalltools/market/etf_universe.py`（当日已更新则跳过）、`--force`、`--check`。

## bt/pattern/auction_direct_patrol_stats.py（2026-12-30 新增，竞价稳定层直达巡诊胜率）
按 `screen.auction_leader.is_stable_entry`（gap≥2% + 粘合≤4%）回筛 `data/auction_leaders/leaders_history.jsonl` 2019-2026 收盘口径 r1/r3/r5，输出全样本/非稳定层/2019-2023/2024-2026 分桶胜率与均值，归档 `data/stats_archive/auction_direct_patrol_stats.json`：稳定层 n=2378 R+5 胜 49.6% 均 +3.75%，近端 2024-2026 衰减至胜 46.1% 均 +0.80%。命令 `python smalltools/bt/pattern/auction_direct_patrol_stats.py`。手册 §299。

## resonance/resonance_ambush_patrol_stats.py（2026-12-30 新增，PC 备选池埋伏选股记录 D+5 统计）
合并 `data/picks/resonance_ambush.json` 与历史归档 `_resonance_ambush.json` 按 (code, signal_date) 去重，用 `review.patrol_fwd.dn_range` 按信号日收盘算 D+1~D+5 最高价/最低价/收盘前向收益，统计最高价口径成功率、≥2%/≥5% 达标率、盈亏比与 D+5 收盘 PF，归档 `data/stats_archive/resonance_ambush_patrol_stats.json`。命令 `python smalltools/resonance/resonance_ambush_patrol_stats.py`。手册 §300。

## bt/t_window_patrol_bt.py（2026-12-30 新增，588170 做T时段下午卖出胜率）
按 QMT 真实 1m 归档（246 日 / 12567 个 5min 采样）统计各买入窗口之后下午 13:00~14:55 最高价触及 +0.3/+0.5/+0.8/+1.0% 的概率与「先不破 -0.5%」保守达标率，归档 `data/stats_archive/t_588170_window_bt.json`：11:10~11:30 最优（>买入价 85.9%、+0.5% 67.1%）。命令 `python smalltools/bt/t_window_patrol_bt.py`。手册 §301。

## bt/t_window_patrol_bt.py + resonance/resonance_short_track.py（2026-12-30 生产落地）
时段统计接入 `t_common`/`etf_forward_t` 午前 11:10~11:30 窗；`resonance_short_track.py` 将震荡备选池埋伏接入短线选股并持续追踪已登记持仓（+2%减半/+5%清余/-3%止损/卖共振/D+5），默认 `--candidates` 看候选、`--place` 允许调用下单（仍受总闸）。命令 `python smalltools/resonance/resonance_short_track.py --candidates` / `--place`。手册 §301/§302/§303。

## qmt/inflight_exposure.py + t/assist_manual_t.py（2026-12-30 新增，协作与在途敞口）
`inflight_exposure.snapshot()` 统一聚合人工+策略在途订单（按 owner_type 切片）；`assist_manual_t.py --code 588170` 按人工买入价生成 0.005/0.010 两档自动高抛计划并扣减在途卖单，`--place` 需实盘总闸。手册 §304。

## qmt/order_lifecycle.py（2026-12-30 新增，Camera2 风格订单四段状态机）
把 PC→QMT 报单映射为 `PENDING(pending_order_id)` → `INFLIGHT(inflight_order_id)` → `SUBMITTED(submitted_order_id)` → `RESULT(result)`，超时未返回标 `UNCERTAIN`（禁止自动重提）；本地桥单与券商直报单按 `pending_order_id ↔ submitted_order_id` 去重，`owner_type=STRATEGY|MANUAL` 不可变。`inflight_exposure.snapshot()` 已以其为单一事实源，四段全部计入同一限额池。命令 `python smalltools/qmt/order_lifecycle.py --code 588170` / `--json`。

## t/t_auto_params.py --intraday（2026-12-30 新增，当日实时分时参数重算）
盘中每 3 分钟按当日 QMT 1m 导出聚合 N 分钟桶（支持 1/3/5），选命中桶均幅中位数推导实时买/卖参数，落 `calc_mode=intraday_live / window_hm / bar_min / ref_prev_close`（昨收仅参考）；`etf_forward_t.decide_entry` 与 exe「操作参数」弹窗优先消费该实时参数。命令 `python smalltools/t/t_auto_params.py --intraday --force --bar-min 3`。

## bt/new_year_eve_1231.py（2026-12-30 新增，历年 12-31 大盘/科技代理走势）
逐年取 12 月最后一个交易日（12-31 休市则顺延取末日），统计当日涨跌/最高、次年首个交易日涨跌、两日累计；覆盖上证/深成指/创业板/科创50/科创50ETF/半导体ETF/588170，归档 `data/stats_archive/new_year_eve_1231.json`。命令 `python smalltools/bt/new_year_eve_1231.py`。

## bt/t_588170_two_tier_ab.py（2026-12-30 新增，「斜率+放量 → 0.705/0.710 双档」假设 A/B）
以因果低吸（首次相对截至当根累计 VWAP 下探≥4tick）为买点、3根涨幅≥3tick 且当根量≥前20根中位×2 为托底信号，对照单档 `vwap+0.005` 与两档 `+0.005/+0.010`、`+0.005/+0.008`，含午前窗 11:10~11:30 与无信号基准，未触及档按 14:45 收盘了结并单列 IS。归档 `data/stats_archive/t_588170_two_tier_ab.json`。命令 `python smalltools/bt/t_588170_two_tier_ab.py`。

## qmt/request_id.py（2026-12-30 新增，request → result 同号全链路追踪）
意图生成即分配不可变 `request_id=REQ<yyMMddHHmmss><4hex>`，编进 `qmt_bridge_order.build_order` 的 `id/tag`（WBO.py 为加密密文不改：`user_order_id=_pfx+tag` → `fills.json` 的 `id` 与 `orders_export.json` 的 `remark` 均携带同一 rid）；`trade_gateway.Order` 与所有 ok/rejected 日志同样带 rid。`trace(rid)` 聚合 trade_orders.jsonl / short_t_exit_pending.json / local_only_orders.json / orders.json / fills.json / orders_export.json / order_lifecycle.trace()，回答「模拟盘/实盘/仅本地/dry_run/被哪道闸拦截」。命令 `python smalltools/qmt/request_id.py <REQ...>` / `--recent 20`。

## t/intraday_ref.py（2026-12-30 新增，选股/持仓管理 3m 分时只读参考）
`holding_ref(c6)` 与 `selection_ref(codes)` 复用 `t_auto_params.intraday_stats`，输出当日 3m 分时窗口/振幅/命中桶占比只读行，接入「持仓管理」头部、「备选埋伏巡诊」与 `oscillation_ambush_short.json`；不改选股打分与持仓管理算法（主决策仍为大盘+板块+个股趋势）。

## qmt/manual_takeover.py（2026-12-30 新增，人工撤策略单后接管抑制）
检测 `orders_export.json`/`fills.json` 中带策略标记的已撤/部撤单，落 `data/records/manual_takeover_suppress.json`，10 分钟内由 `t_order_gate.check()` 抑制同票同向自动重挂；`request_id.trace()` 标注 `cancel_by=MANUAL`。人工加价重卖新单归属 MANUAL、不参与自动撤改但计入统一限额池。

## bt/t_588170_combo_grid.py（2026-12-30 新增，做T自动组合 IS/OOS 回测）
54 组「入场(vwap_dip/mid_win/slope_vol) × 趋势闸(none/not_down/up) × 档位(single/two/cond_two) × 止损(0/-0.5%)」因果回测，前半段 IS / 后半段 OOS 双正筛选，归档 `data/stats_archive/t_588170_combo_grid.json`。

## t/combo_t_engine.py + qmt/cancel_sync.py + qmt/order_smoke_test.py（2026-12-30 新增，通用趋势两档 + 撤单同步 + 冒烟）
`combo_t_engine.py` 将 54 组 IS/OOS 回测最优 C1(vwap_dip+not_down+two)/C2(mid_win+up+two) 泛化为任意票的通用做T引擎，逐档过 `t_order_gate` 后投递，已接入 `holdings_flow_daemon._combo_t_once`（120s 轮询，非交易时段自动跳过）；`cancel_sync.py` 提供跨进程撤单锁与撤单前最新委托复查（人工已撤/已成即跳过）；`order_smoke_test.py` 在非交易时段用 tmp 沙箱跑下单/撤单/人工接管 8 项冒烟（零生产写入，8/8 PASS）。

## .codebuddy/skills/stock-holding-t-playbook/（2026-12-30 新增，通用持仓管理+做T skill）
沉淀 588170 已验证流程为任意票通用手册：分层原则（大盘/板块/个股趋势为主，3m 分时仅作加减仓/做T参考）、3m 实时参数、C1/C2 趋势两档、人工/自动订单协作契约与风控闸；入口 `python .codebuddy/skills/stock-holding-t-playbook/scripts/run_playbook.py --code <6位>`（只读体检）。

## qmt/exe_cancel_sim.py + tools/exe_page_switch_probe.py + t/manual_intent.py（2026-12-30 新增）
`exe_cancel_sim.py` 在 tmp 沙箱通过 exe 真实入口 `AutoQuant/ui/auto_jobs.py::cancel_order/amend_order` 与 `trade_gateway._bridge_place` 跑 6 场景（request_id 贯通、用户先撤→exe跳过、活跃策略单撤后抑制重挂、paper 撤单/改单）6/6 PASS；`exe_page_switch_probe.py` 通用页面切换 UIA 自测（无交互桌面自动切 `AQ_DEBUG_PORT` 调试通道，逐页记耗时/内存Δ/异常）；`manual_intent.py` 识别人工大额暂时防守减仓（≥原持仓20%），记 `temporary_defensive/auto_rebuy=False` 并由 `t_order_gate` 禁自动买回。

## bt/t_588170_bear_rush_sell.py（2026-12-30 新增，大盘下跌日抢卖 A/B）
按上证当日跌幅≤-0.5%分组，对比 C1 两档与弱势抢卖（+0.002/+0.001 全清）：弱势日 n=61，C1 net −22940/PF 0.40/胜 39.3%，+0.001 抢跑 −9000/PF 0.63/胜 63.9%；已泛化为 `combo_t_engine.C3_bear_rush_single` 接入生产引擎。归档 `data/stats_archive/t_588170_bear_rush_sell.json`。

## t/manual_intent.py + t/overnight_reverse_t.py（2026-12-30 新增，人工减仓意图与隔日反T）
`manual_intent.py` 记录人工大额减仓（≥原持仓20%），两模式 `temporary_defensive`（暂不买回）/`overnight_reverse_t`（隔日反T待低点接回），持仓管理面板提供显式「意图 / 买回价 / 股数 / 保存意图」控件；`overnight_reverse_t.py --suggest` 按当日人工卖出均价与 1m 日低给出买回触发价（588170 今日卖均 0.702 / 日低 0.682 → 0.680），仅在现价 ≤ 触发价时分批买回（每档≤40000股、≤3档，逐档过 `t_order_gate`），不追高；已接 `holdings_flow_daemon._overnight_rt_once`。

## t/t_mode.py + t/t_lot.py（2026-12-30 新增，统一做T模式 + 公共自适应股数）
`t_mode.py` 单状态机覆盖 当日反T/当日正T/隔日反T/隔日正T/只观察/AUTO，按当日 1m 因果数据（20根斜率、尾盘量比、VWAP 偏离、上证涨跌、板块 trend、周五惩罚）自动推断并落 `data/records/t_mode.json` + history；持仓管理面板显示状态行并支持用户下拉锁定，`allows(code, action)` 约束 `combo_t_engine` 高抛与隔日接回，`sync_intent()` 将 `OVERNIGHT_REVERSE` 同步为次日低点买回意图（无有效触发价不落意图）。`t_lot.py` 公共自适应股数默认 20000，仅在趋势转强+放量+大盘/板块非下行时升 40000，支持按票锁定，已接入 `combo_t_engine.plan` 与 `overnight_reverse_t.plan`。

## qmt/qmt_status.py（2026-12-30，collect(light=True) 后台轻量档）
轻量档跳过 90MB `qmt_kline_store.json` 解析与重型巡诊重算，实测峰值 20.9MB（全量约 +459MB）；exe 账户管理 `showEvent` 先秒显缓存再 1.2s 后后台轻量刷新，右上角「🔄 刷新」仍做全量重算。

## bt/ambush_signal_minute_bt.py + bt/t_sector_gate_early_bt.py（2026-12-30 新增，口径复核与板块闸修正）
`ambush_signal_minute_bt.py` 用 1m 归档复核 §300：展示信号价=扫描日收盘（中位高于信号日收盘 +2.41%），D+1 限价成交率 100%（23 只覆盖样本），并对照 1m 路径阶梯与动量稍高卖；归档 `data/stats_archive/ambush_signal_minute_bt.json`。`t_sector_gate_early_bt.py` 用 588170 248 日 1m 回测板块下行日早盘承接正T（43 次 69.8%/PF2.31），归档 `data/stats_archive/t_sector_gate_early_bt.json`。

## t/early_absorb.py + resonance/ambush_track.py（2026-12-30 新增）
`early_absorb.py` 因果确认 09:30~10:00「A 低位放量拉起 / B 低开近 BOLL 浮动下沿」，为 `t_sector_gate`/`t_direction_gate` 提供板块 down 豁免（APK `TDirectionGate.kt` 镜像）；`ambush_track.py` 对备选池埋伏命中且实际成交的持仓做独立追踪与分时动态高抛，区别于三周期选股与震荡短线追踪，接 `holdings_flow_daemon._ambush_track_once`。

## bt/early_absorb_selection_t_bt.py + qmt/qmt_minute_backfill.py（2026-12-31 新增）
`early_absorb_selection_t_bt.py` 严格因果 A/B（确认后下一根 1m 收盘入场）复核早盘承接豁免：板块down全样本 43 次 46.5%/PF0.87，加上证日内>−0.5% 弱势闸后 28 次 60.7%/PF1.55；归档 `data/stats_archive/early_absorb_selection_t_bt.json`。`qmt_minute_backfill.py` 增 `--history-start/--history-end/--from-ambush` 下发 QMT 历史 1m 补数请求。

## resonance/ambush_minute_patrol.py + bt/ambush_max_hi_bt.py + bt/ambush_quality_minute_bt.py（2026-12-31 新增）
APK 备选池埋伏保留本机自算；PC 用 1m 分时算买点与 D+1~D+5 纯最高价巡诊（`resonance_ambush_minute.json`，供远程下载/exe 巡诊）。`ambush_max_hi_bt.py` 不统计收盘价、只统计最高价−买入价（展示信号价 84.0%/+2.45%，1m 分时成交 23 只 100%/+3.65%）；`ambush_quality_minute_bt.py` 叠加基本面不亏损/ROE/增速筛出 7 只 +4.14%。`qmt/qmt_minute_export_xtdata.py` 供 QMT 在线时把 2021~至今本地 1m 导出扩样。

## bt/early_absorb_grid_bt.py + t/regime_t_signals.py + bt/regime_t_signals_bt.py（2026-12-31 新增）
864 组 IS/OOS 网格寻优得早盘承接最优组合（A|B + 量能≥1.0 + 静态BOLL下沿 + 止盈0.8%/止损−0.5% + 上证>−0.5%，IS 91.7%/OOS 80.0%），已落 `early_absorb.py`/`etf_forward_t.py`；`regime_t_signals.py` 按文档落地三区间 BB/OBV/WR/KDJ + 量能信号并接入 `t_mode`，`regime_t_signals_bt.py` 验证 DOWN 区早盘豁免 73.2%/PF4.36、STOP 区停做正确。

## kline/kline_stream.py + bt/ambush_multiyear_bt.py（2026-12-31 新增，5年低内存选股回测）
`kline_stream.py` 用 4MB 滑动缓冲逐票流式解析 417MB `data/kline_store.json`（避免全量加载）；`ambush_multiyear_bt.py` 2022~2026 按 PC/APK 共振口径复现 1651 条埋伏信号，纯最高价口径 93.8%/+6.59%（次年开盘 97.8%/+6.61%），分板块证实双创弹性更高，归档 `data/stats_archive/ambush_multiyear_bt.json`。

## resonance/board_quality_filter.py + bt/t_modes_multiyear_bt.py + qmt/qmt_minute_fetch_2022.py（2026-12-31 新增）
`board_quality_filter.py` 分板块质量（主板价值PE≤50/创业≤80/科创≤150，均不亏损），已接入 `resonance_ambush.py` 排序权重；`t_modes_multiyear_bt.py` 四模式 248日1m 回测（当日反T 91.5%/PF4.23 最优）并优化 `t_mode.infer()`；`qmt_minute_fetch_2022.py` 待 QMT/xtdata 在线后从 20220101 补下载并导出 1m。

## qmt/qmt_dat_reader.py + resonance/ambush_usecase_filter.py + t/t_mode_config.py（2026-12-31 新增）
`qmt_dat_reader.py` 直解 QMT datadir 64字节记录（1m/5m/日线），`--coverage` 查各周期日期范围；`ambush_usecase_filter.py` 将备选池埋伏按五年A/B实证注入中/长线硬过滤与短线软优先，；候选不设额外日限，订单笔数由 daily_max_orders 控制；`t_mode_config.py` 管理做T共同算法可编辑参数并镜像 APK TCommon。

## bt/four_period_ambush_input_bt.py + resonance/board_quality_usecase.py（2026-12-31 新增）
`four_period_ambush_input_bt.py` 四周期输入源 A/B（原链 vs 埋伏 vs 埋伏+质量，含 ETF 与 ≥3% 站稳3根3m 概率）；`board_quality_usecase.py` 把分板块基本面质量软加权接入四周期选股。exe 增加「原选股链/备选池埋伏」一键互斥切换与每日下单上限。

## t/apk_short_holding_exit.py（2026-12-31 新增，APK短线超期持仓1m高抛）
接管 `data/holdings.json` 的 main/MidTermQuant 短线/超期持仓（不碰 QMT 实盘），用 QMT DAT 1m 分时算 VWAP/斜率，≥5% 盈利或 D+5 微盈坚决清仓并挂稍高价，接 `holdings_flow_daemon._apk_short_exit_once`。同批修复 `live/position_trail_alert.py` 建仓前历史峰值假回撤 Bug。

## bt/quality_fund_pool_bt.py（2026-12-31 新增，低波红利 + 进攻性优质基金池筛选/回测）
`python smalltools/bt/quality_fund_pool_bt.py`：腾讯前复权日线 2026 全年，对比 10 只低波/港股红利 ETF + 12 只进攻 ETF 的买入持有（收益/回撤/波动/收益波动比）与指标闸+动态离场策略（20日上限），输出候选池 `data/picks/etf_quality_pool.json` 与统计 `data/stats_archive/quality_fund_pool_bt.json`。结论：低波红利 Top5 等权 +11.09%/回撤 −12.13%，进攻 Top6 −11.02%/回撤 −44.72%（但动态离场单笔均正值），60/40 混合 +3.53%/回撤 −16.16%；同时修正本地 kline_shards 中 sh512480 未复权份额折算坏点。候选池尚未自动并入生产基金源，待确认。

## bt/dividend_etf_collect.py + bt/dividend_etf_source_ab.py（2027-01-01 新增，红利ETF全集与生产基金源A/B）
`python smalltools/bt/dividend_etf_collect.py` 从 `etf_universe.json` 收集全部名称含红利/股息/低波/分红的 ETF（100 只、93 只通过数据卫生），腾讯前复权 420 根日线，输出全集 `data/picks/etf_dividend_catalog.json`、A股质量精选 `data/picks/etf_dividend_selection.json`（10 只）与统计 `data/stats_archive/dividend_etf_collect.json`。`python smalltools/bt/dividend_etf_source_ab.py` 按指标闸+20日持有/动态离场/近10日3日持有三口径 A/B，归档 `data/stats_archive/dividend_etf_source_ab.json`；因并集三口径均优于基线，精选池已并入 `multi_source_usecase.SOURCES["基金"]`（32 只），并补离线 ETF 日线兜底供指标闸评估。

## bt/dividend_etf_history_bt.py + bt/cyclical_dividend_wave_scan.py（2027-01-01 新增，红利ETF历史年化与高股息周期wave扫描）
`python smalltools/bt/dividend_etf_history_bt.py` 用 QMT 日线 DAT（不复权）+ qfq/DAT 比值估股息率，核查 40 只红利ETF 长历史 CAGR/波动/回撤/年度胜率，筛出稳定且含息年化≥10% 的 5 只（513530/515450/515890/515080/515180），归档 `data/stats_archive/dividend_etf_history_bt.json` 与 `data/picks/etf_dividend_stable.json`。`python smalltools/bt/cyclical_dividend_wave_scan.py` 从高股息 77 只池筛周期股，按 wave 买点 + 指标闸 + 振幅/量比/成交额主力做T适配分输出 Top20 `data/picks/cyclical_dividend_wave_top20.json`。

## kline/dividend_etf_minute_fetch.py（2027-01-01 新增，10只低波红利ETF 1m分时补齐）
`python smalltools/kline/dividend_etf_minute_fetch.py [YYYY-MM-DD]`：用腾讯 `minute/query` 拉 10 只低波红利 ETF 最近交易日 242 根 1m，按主表键 `510880.SH` 合并进 `data/minute_history/YYYYMMDD.json`（含 3 只 SZ 159207/159307/159581）；历史 1m 由 `data/QMT/{SH,SZ}/60/*.DAT` 统一提供。40 只候选（10红利ETF+10进攻ETF+20周期股）1m 覆盖 40/40。

## qmt/qmt_dat_copy.py（2027-01-01 新增，QMT 文件桥 DAT 目录镜像）
`python smalltools/qmt/qmt_dat_copy.py`（`--check` 只统计）从三份候选清单取 40 只代码，把 `D:/QMT/datadir/{SH,SZ}/{60,300,86400}/*.DAT` 按 QMT 原目录结构增量镜像到 `data/QMT/`（当前 106 个 DAT / 149.11MB，缺失 14 个为 QMT datadir 本身未下载）。`qmt/qmt_dat_reader.py` 已支持 `dat_dirs()/find_dat()` 在外部 `D:/QMT` 不可用时自动回落 `data/QMT/`。

## bt/cyclical_dividend_wave_scan.py --refresh-profit（2027-01-01 更新，低位三维定义）
`--refresh-profit` 从东财 `RPT_LICO_FN_CPD` 补 2025 年报归母净利(亿元)到 `data/fund_profit.json`；`_low_position()` 按用户口径以「资产价格历史分位 + 现金流对分红覆盖能力 + 周期阶段位置」取代股息率历史分位，输出 `low_pos_score`/`price_pct_3y`/`cycle_stage`/`cash_cover`/`trap_flag`，wave✓ 优先排序，`dilution_flag` 仍标记不剔除。

## dividend/cyclical_low_position.py（2027-01-01 新增，S级低位候选单一事实源）
`python smalltools/dividend/cyclical_low_position.py --refresh`（首次抓 10 年权益/现金流/月线约36s；每轮 `publish_candidates.run_once` 自动增量刷新实时PB约1s）：PB近10年分位≤30%（kline_years + 东财 RPT_DMSK_FN_BALANCE + 腾讯 qt 实时PB/总市值）+ 经营现金流TTM/年度分红≥1.0（东财 RPT_DMSK_FN_CASHFLOW + `_dividend_cache.json` DPS）+ 周期非景气顶部，硬剔除频繁定增；grade=S 才表示符合低位。输出 `data/picks/cyclical_low_position.json`（s_rows/s_codes）→ 中/长线 `multi_source_usecase` + `push_bundle.items.cyclical_low_position` → APK 雷达高息埋伏 S级标记。

## bt/public_pipeline_factors_bt.py（2027-01-01 新增，公共Pipeline候选因子全池A/B）
`python smalltools/bt/public_pipeline_factors_bt.py`：kline_shards 938 只 × 2026 139629 事件，统计近10日涨停/近20日振幅/pos60/量能VR/MA20 对 fwd3/5/20/60 与5日最高/振幅的影响，归档 `data/stats_archive/public_pipeline_factors_bt.json`。结论：涨停不是必要条件（高息周期股 0/33，全池 fwd20 −2.89%/PF0.72）仅作短线冲高标签；pos60≤30%、amp20≥4%、涨停后低振幅进 `indicator_pipeline.extra_features`（+1 priority，APK IndicatorGate 同口径）。
