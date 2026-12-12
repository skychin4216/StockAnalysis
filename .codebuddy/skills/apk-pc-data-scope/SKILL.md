---
name: apk-pc-data-scope
description: StockAnalysis APK 端 PC/远程数据引用范围约定。当新增或修改 APK 页面、雷达 TOP10、持仓、悬浮提醒、远程下载等涉及读取 PC 推送包 / COS 云端 JSON 的功能时使用。核心：只有三处允许引用 PC 数据（雷达→雷达top10→PC推送精选、持仓→PC精选、远程→下载），其余一律只用 APK 本机数据。
---

# APK 端 PC 数据引用范围（2026-11-08 用户口径，强制）

## 0. 一句话

**APK 绝大多数页面只用本机数据；只有下面三个入口允许读 PC / COS 云端数据。**
改雷达、改持仓、改悬浮提醒、加新页、加"顺手兜底"之前先查本表，越界即视为 bug，
避免后续开发（含 AI）误判数据来源、把 PC 结论偷偷接回本机页面。

## 1. 白名单：仅此三处

| # | 入口 | 允许的 PC 数据 | 触发方式 |
|---|---|---|---|
| a | **雷达 → 雷达 TOP10 → PC 推送精选** | `push_latest.json` 中「PC 推送精选」段，`AmbushFragment` 的那一段展示 | 页面展示 / 用户主动刷新 |
| b | **持仓 → PC 精选** | PC 候选股云端包（`strategy_import` 类） | 用户点「云同步」，或「远程 → 下载 → PC 候选股」后渲染到持仓 |
| c | **远程 → 下载** | 远程面板（含 `RemoteControlPanel`）列出的全部下载项 | 用户主动点下载按钮，下载完在本页渲染 |

补充（不算第四处）：后台悬浮提醒 `PickAlertOverlayService` 是 PC 推送包的**展示端**，
读 `push_latest.json`（PC 优先；APK 结果 `generated_at` 更新且非空才切到 APK），
不额外引入其它云端输入。

## 2. 禁止清单

以下云端文件**不得**在雷达及其子页，或任何非白名单页面被读取 / 用作兜底：

- `dip_universe_cache.json`（PC 抄底候选；用户口径「PC 的抄底候选大概率是亏的」，2026-11-08 已清）
- `etf_live_picks.json`（ETF 低吸）
- `dividend_watch.json`（高息扫描）
- `factor_universe.json`（因子宇宙）
- `filesDir/_etf_holdings.json` 等 PC 覆盖副本（ETF 持仓只读 APK `assets/data/_etf_holdings.json`，走 `EtfHoldingsStore.loadBuiltIn()`）
- 已删除的复盘链路：`reviewKey` / `reviewHistoryKey` / `downloadReview*` / `ReviewFragment` / `RemoteControlDialog`

雷达 TOP10（`AmbushRank.rank()`）四路输入必须是 APK 本机：

1. `daily_snapshot` 全池日线（含上证 `sh000001` / 科创50 `sh000688` 指数闸门与跌势衰竭判定）
2. APK assets 内置 ETF 持仓清单
3. 本机高息扫描结果
4. 本机低吸现算

抄底页 `DipPageFragment` 不再解析 `dip_universe_cache.json`、不再有 PC 缓存兜底出表分支。

## 3. 判定流程（写/改代码时按序自查）

1. 这段代码属于哪个入口？不在 §1 白名单 → 只能用 Room / `filesDir` 本机生成结果 / APK assets。
2. 不在白名单 → **禁止**调用 `CloudSyncManager.downloadXxx()`、禁止读任何 PC 推送 JSON。
3. 在白名单 → 也只在**用户主动触发**（刷新 / 云同步 / 点下载）时拉远端；
   展示层优先读本机缓存，远端只负责更新缓存再重绘。
4. 禁止「拿不到远端就回退到 PC 旧结论」这类兜底：会污染胜率台账，且非交易日会显示隔日 asof。
5. 悬浮窗：刚打开只读缓存，只有点【🔄 更新】才拉 PC / 跑 APK；时间显示**数据生成时间**
   `yyyy-MM-dd HH:mm`，不是当前时间；APK 本轮 0 候选不得覆盖已有结果。

## 4. 正例 / 反例

- ✅ `AmbushFragment` 保留「PC 推送精选」段，`AmbushRank` 其余四路全本机。
- ✅ `RemoteControlPanel` 的「高息扫描 / 雷达TOP10 / 抄底宇宙 / 选股做T推送表」下载按钮保留，
  但下载结果只在该远程面板渲染，不喂给雷达页做输入。
- ✅ 「持仓 → PC 精选」由用户点云同步或远程下载 PC 候选股后更新。
- ❌ `AmbushRank` 读 `filesDir/dip_universe_cache.json` 补抄底候选。
- ❌ 抄底页解析 PC 收盘缓存，用缓存字段兜底出表。
- ❌ 浮窗在 `ACTION_START` 自动 `forceDownload=true` 重跑选股。

## 5. 自检命令

```powershell
cd E:/Android/StockAnalysis
# 命中只允许出现在 CloudSyncManager 的下载函数 + RemoteControlPanel / 持仓云同步调用方
rg -n "dip_universe_cache|etf_live_picks|dividend_watch|factor_universe|loadBuiltIn|downloadReview" app/src/main/java
# 雷达相关文件不应出现 downloadXxx
rg -n "download" app/src/main/java/com/chin/stockanalysis/ui/AmbushFragment.kt app/src/main/java/com/chin/stockanalysis/strategy/trade/ui/AmbushRank.kt
```

改完按项目约定跑 `.\gradlew.bat :app:compileDebugKotlin --offline`，再提交本轮相关文件。
