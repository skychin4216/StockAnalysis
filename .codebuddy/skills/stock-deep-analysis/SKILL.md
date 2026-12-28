---
name: stock-deep-analysis
description: 单票全面分析报告与做T参数自动落盘。当用户说「全面分析 588170」「详细分析这只票/ETF」「按参考文档格式分析」「生成做T参数报告」「双击操作参数弹窗看全面分析」「应用分析报告参数」或要跑 smalltools/analysis/stock_deep_analysis.py 时使用。范围默认仅 ETF + 持仓股（--all 放宽），输出 M1～M7 七节报告；M4 产业/政策段接 CodeBuddy 输入接口或本地桥；建议做T参数默认写回 data/t_stock_profiles.json，用户在弹窗修改后须点「应用参数」才生效。
---

# 单票全面分析算法（StockAnalysis，2026-12-28）

> 参考原型：`E:\Android\refer_docs\588170_科创半导体ETF华夏_全面分析.md`。
> 单一事实源：`smalltools/analysis/stock_deep_analysis.py`；产物 `data/stock_analysis/<code>_<asof>.json` + `docs/stock_analysis/<code>_<asof>.md`。
> 统计依据：§271～§274（`docs/量化统计与算法手册.md`）+ `data/stats_archive/t_588170_*_20261228.json`。

## 0. 快速命令

```bash
# 默认：ETF + 持仓股，M4 走 CodeBuddy 桥（未鉴权自动回落），默认写回做T参数
python smalltools/analysis/stock_deep_analysis.py --code 588170 --print

# CodeBuddy 直接输入接口（在 CodeBuddy Agent 对话里直接生成 M4 后传入）
python smalltools/analysis/stock_deep_analysis.py --code 588170 --m4-text "①...②...③...④..."

# 只看报告、不写回参数
python smalltools/analysis/stock_deep_analysis.py --code 588170 --no-apply --print

# 全市场任意代码
python smalltools/analysis/stock_deep_analysis.py --code 002123 --all --print
```

## 1. 范围与数据纪律

| 项 | 口径 |
|---|---|
| 允许代码 | `data/etf_holdings.json` 已收录 ETF + `data/holdings.json` 持仓股，其余代码拒绝（`--all` 放宽） |
| 日线 | `kline_store.load_store_for([code], bars=400)` **按票分片**，严禁 `load_store` 全量；字段 `close`（兼容 `c`） |
| 分时 | `data/qmt_bridge/minute_export.json`（量比/当日成交额）；`data/minute_history/*.json` 246 日 1m 归档画像 |
| 参数 | `data/t_stock_profiles.json` 读写经 `t.stock_t_profile`；阈值单一事实源 `t.t_common` |
| 禁止 | 臆造未给出的价格/估值/成交额/政策数字；跨 2026-07 份额折算比较 588170 绝对价（用相对涨跌幅） |

## 2. 报告七节（M1～M7）

| 节 | 内容 | 数据来源 |
|---|---|---|
| M1 标的画像 | 主题、前十大重仓与集中度、持仓成本/数量、交易规则（股票 ETF 二级 T+1） | `etf_holdings.json` + `holdings.json` |
| M2 技术面 | 现价、MA5/10/20/60、BOLL、RSI6、MACD、pos60、距 60 日高 | 分片 kline_store 现算 |
| M3 分段 | 近一年显著 pivot 拆分 ≥8% 的涨跌段（相对涨跌幅） | 分片 kline_store |
| M4 产业与政策 | ①产业/需求周期 ②政策与利率 ③做T与持仓纪律 ④观点失效信号 | **CodeBuddy 输入接口 / 本地桥**，回落 doubao，再降级模板并显式标注 |
| M5 量能与做T参数 | 5/10/30min 历史 TOP 量能桶（246 日样本）、当前量比/成交额、建议参数与写回状态 | `t_volume_profile` + `t_common` + `t_stock_profiles` |
| M6 关键价位 | 支撑（60 日低/BOLL 下轨/整数档）、压力（MA5/10/20/BOLL 上轨/60 日高）、成本区 | M2 + M1 |
| M7 失效信号 | 跌破 60 日低放量停正T、右侧转强共振条件、地量桶不做T | §272/§273 统计口径 |

## 3. M4 接 CodeBuddy 的两条路径

1. **输入接口（首选，`--m4-text` / `--m4-file`）**：在 CodeBuddy Agent 对话中按 M4 四条要求生成文本，由 Agent 直接传给脚本；报告中 source 标为「CodeBuddy 输入接口」。
2. **本地桥（`provider='codebuddy'`）**：`AutoQuant/ui/ai_config.py::PROVIDERS["codebuddy"]` → `http://127.0.0.1:8787/v1/chat/completions`，由 `codebuddy_bridge/openai_bridge.mjs` 调 `@tencent-ai/agent-sdk`。
   - **密钥获取（2026-12-28 官方文档核对）**：
     - 中国版（本项目 `openai_bridge.mjs` 默认 `environment="internal"`）：登录 https://copilot.tencent.com/profile/ → 个人/API Key 页面创建并复制 `CODEBUDDY_API_KEY`；
     - 海外版：https://www.codebuddy.ai/profile/keys；iOA 版：https://tencent.sso.copilot.tencent.com/profile/keys；
     - 企业 OAuth 需旗舰版 + Client ID/Secret（走 `CODEBUDDY_AUTH_TOKEN`），个人开发用静态 API Key 即可；
     - 若本机已执行过 `codebuddy` 交互式登录，Agent SDK 可直接复用登录凭据，无需显式 key。
   - **多账户 JSON 配置（2026-12-28 推荐，仓库外不进 git）**：`C:\Users\<user>\.codebuddy\accounts.json`（由 `CODEBUDDY_ACCOUNTS_JSON` 覆盖），结构：
     ```json
     {"active":"skychin","environment":"internal",
      "accounts":{"skychin":{"api_key":"","environment":"internal"},
                  "Tanks":{"api_key":"","environment":"internal"}}}
     ```
     `smalltools/util/codebuddy_accounts.py` 与 `codebuddy_bridge/openai_bridge.mjs`（同步 `external/codebuddy_bridge/`）读取同一 JSON：
     - `--use <账户>` 切换默认账户并自动注入 `CODEBUDDY_API_KEY` / `CODEBUDDY_ENVIRONMENT` / `CODEBUDDY_INTERNET_ENVIRONMENT`；`--user-env` 仅把公共 `CODEBUDDY_ENVIRONMENT=internal` 持久化到 HKCU（key 不落注册表）；
     - 两个账户可**同时**写在 JSON 中，请求体加 `{"account":"Tanks"}` 逐请求切换（SDK `options.env` 并发安全），`/health` 返回当前 active 与账户列表；改 JSON 后桥 2 秒自动重载；
     - `bridge_daemon._spawn_node()` 启动桥时自动注入当前账户环境变量，不依赖 Windows 用户环境是否刷新。
     常用命令：`python smalltools/util/codebuddy_accounts.py --init`、`--list`、`--use skychin --user-env`、`--show Tanks`；切换后 `python smalltools/daemon/daemon_ctl.py restart bridge`。
     验证：`Invoke-RestMethod http://127.0.0.1:8787/health`。
   - 否则 SDK 返回 `Authentication required. Please use /login command to sign in to your account`；未鉴权时脚本自动在 M4 下方打印 `> CodeBuddy 桥状态：...`，并回落 doubao（不得静默冒充 CodeBuddy 输出）。

## 4. 参数应用规则（用户 2026-12-28 口径）

- **默认应用**：CLI 默认 `--apply`（即不加 `--no-apply`），生成报告后把 M5 建议参数写回 `t_stock_profiles.json`，弹窗内自动刷新显示。
- **用户修改后须点「应用参数」**：exe「操作参数」弹窗提供 `📋 全面分析报告` 与 `💾 应用参数`；如果用户改了弹窗里的数值，点「全面分析报告」生成后不会覆盖手动改动，必须再点「应用参数」才写回。
- 写回字段：`spread / lot / min_sell_price / fwd_buy_below / fwd_offset_ticks / fwd_vr_shrink / fwd_vr_expand / timing_bucket_min / timing_hot_amp / timing_cold_amp`。

## 5. 与做T轮询的联动

- `smalltools/t/t_timing.py` 每轮读取 1m 分时，按 5/10min 量能桶输出 `DO_T / WATCH / WAIT` 到 `data/t_timing_latest.json`（软决策/展示，不做硬买卖闸）。
- `smalltools/daemon/holdings_flow_daemon.py`：`ST_INTERVAL` 默认 120s（1~3 分钟区间，可用 `SHORT_T_EXIT_INTERVAL=60|120|180` 覆盖），每轮执行 `_short_t_exit_once()` + `_t_timing_once()` + `_fwd_t_once()`；冲高回落提醒 `_trail_alert_once()` 约 10 分钟一次防重复推送。
- 5min 桶统计依据：`data/stats_archive/t_588170_timing_5m_20261228.json`（hot amp≥1.3 后 5min 振幅 0.690% / 10min 0.984%；cold amp≤0.7 后 5min 仅 0.349%）。

## 6. 验证命令

```bash
python -m py_compile smalltools/analysis/stock_deep_analysis.py smalltools/t/t_timing.py smalltools/daemon/holdings_flow_daemon.py
python smalltools/analysis/stock_deep_analysis.py --code 588170 --no-apply --print
python smalltools/t/t_timing.py --code 588170
python smalltools/daemon/daemon_ctl.py status
```
