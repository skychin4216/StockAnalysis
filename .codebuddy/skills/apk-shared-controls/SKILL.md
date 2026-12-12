---
name: apk-shared-controls
description: StockAnalysis APK 多页同组件/同逻辑必须单一来源。当多个页面有相同 UI 功能（如搜索框）或相同数据取数（如全池因子扫描的宇宙）时，必须抽成 QuantUiKit 共享构件 / 共享 DAO 方法，禁止各页手搓导致走形与隐蔽 bug。涵盖 QuantUiKit.wrapSearchBar 搜索框规范与 DailySnapshotDao.getAllCodes 全样本宇宙。When 用户要求「抄底/高息/因子/指标 等页面点击搜索/刷新后行为/样式应该一致」「参考 ETF」「走的代码应该都是一样的」时使用。
---

# APK 跨页一致性：UI 与取数都走单一来源

> 核心原则（2026-11-07 由一次修复总结）：**N 个页面实现同一个功能 → 只写一份实现**。
> UI 抽进 `QuantUiKit.xxx(ctx, ...)` 共享构件；数据取数抽进一个 DAO 方法。
> 各页只传自己的状态/回调，不复写整段构造逻辑。否则必然走形——本次就出现
> 4 个页面把搜索框各写一遍，结果样式五花八门还埋了 bug。

## 1. 搜索框 = `QuantUiKit.wrapSearchBar`（2026-11-07 抽出，单一来源）

### 1.1 何时用

抄底/高息/因子/指标/ETF 等任何页面的「🔍 搜索」行，**全部调用同一个 builder**，
不再各自 `LinearLayout + addView(TextView("代码/名称")) + addView(EditText) + addView(Button("↩︎"))`。

### 1.2 函数签名与规范

```kotlin
// QuantUiKit.kt
fun wrapSearchBar(
    ctx: Context,
    et: EditText,                                   // 传本页已有的 EditText（复用，不 new）
    onSubmit: (String) -> Unit,                    // 点 🔍 或键盘「搜索」键时回调（参数为当前输入文本）
    onTextChanged: ((String) -> Unit)? = null      // 输入实时回调（边输入边过滤；不需要传 null）
): LinearLayout                                     // 返回的 bar 默认 visibility = GONE
```

builder 内部构造（与 ETF 页逐字一致，**禁止各页再改文案/配色**）：

| 部件 | 规范 |
|---|---|
| 标签 TextView | 文本固定 **`输入股票代码/名称`**，textSize 11f，颜色 `#90A4AE` |
| 输入框 `et` | `imeOptions = IME_ACTION_SEARCH`；`layoutParams = (0, WRAP, 1f)` + leftMargin 6dp；editor action → `onSubmit(et.text.trim())` |
| 🔍 按钮 | TextView，文本 `🔍`，textSize 14f，WHITE；padding `12/6/12/6`；bg `#1565C0`；onClick → `onSubmit(et.text.trim())` |

### 1.3 各页使用范式（照抄即可）

```kotlin
// 高息 / 抄底 / 因子 / 指标 统一这样写，只换 onSubmit / onTextChanged 里的本页逻辑
searchEt = QuantUiKit.searchEditText(ctx, "代码/名称/拼音/板块 · 输入即筛选")
searchBar = QuantUiKit.wrapSearchBar(
    ctx, searchEt,
    onSubmit = { renderContent() },                       // 本页：命中后重渲表格
    onTextChanged = { q -> if (searchActive) { searchQuery = q; renderContent() } }  // 本页：实时过滤
)
inner.addView(searchBar)                                 // 挂到内容区；🔍 搜索 控制其 GONE/VISIBLE
```

- `et` 用本页已有的 EditText 引用即可（因子页是 `codeEdt`，指标页是局部 `indEt`），builder 会接管它的
  imeOptions / layoutParams / editor action，页面不要再手动设这些。
- `onSubmit` 是各页差异点：高息/指标=重渲表格；抄底=`renderDipRight()`；因子=`submitSearch()`。
- `onTextChanged`（实时过滤）按需传；不需要就 `null`。

### 1.4 反例（本次修复前各页的走形，禁止再犯）

| 页面 | 原问题 |
|---|---|
| 抄底 DipPageFragment | 标签写成 `代码/名称`（应为 `输入股票代码/名称`）；**🔍 按钮 onClick 误绑 `toggleSearch()`**——点搜索框反而收起 |
| 因子 FactorInsightFragment | 用 `↩︎` 代替 `🔍`；输入框固定 128dp 宽放进搜索行显小 |
| 高息 DividendWatchFragment | 缺 `输入股票代码/名称` 标签（只有 hint） |
| 指标 TechIndicatorQuantFragment | 只有 EditText **没有 🔍 按钮** |

### 1.5 验证

- `gradlew :app:compileDebugKotlin` BUILD SUCCESSFUL；
- 真机打开 抄底/高息/因子/指标 → 各点 🔍搜索 → 应都是同一套「输入股票代码/名称 + 输入框 + 🔍」。

### 1.6 顶部控制条 = `QuantUiKit.radarBar`（雷达 6 页 + 股池 4 页共用）

行1 固定顺序：`持仓成分 · 仅主板(开/关) · pos120 · 埋伏 ·（弹簧）· 🔍`（**禁止各页手搓**）。

| 页面族 | 成员 | 语义 |
|---|---|---|
| 雷达 | 雷达TOP10 / 抄底 / ETF / 高息 / 因子 / 指标 | 过滤**股票行** |
| 股池 | 龙头 `SectorLeaderMapFragment` / 行业+概念 `SectorTabFragment` / 备选池 `WatchlistUnifiedFragment` | 见下 |

股池四页（2026-11-14 接入）：
- **持仓成分 / 埋伏**（互斥）：持仓成分 = 只留含持仓股的板块。判定统一走
  `strategy/gate/SectorHoldIndex`（持仓 → `BoardPosGate.info().boards` 板块名；映射缺失时回落
  `filesDir/sector_leaders_cache.json`），取不到数据要明确提示「未下载板块映射」，不许瞎猜。
- **仅主板 / pos120**：作用在**展开后的成分股**（龙头页评分榜、行业/概念页点行展开的 Top20 成分）。
- **🔍**：过滤板块行（板块名 / 代码 / 领涨股；`StockSearch.rank` 自带 `BoardIndex` 板块 tag 反查）。
- 备选池（股票页）两个开关直接筛股票行，pos120 走 `BoardPosGate.filterOutHigh`。

布局坑：控制条必须挂在 **ScrollView 之外**（否则随列表滚走），`addView` 时显式
`LayoutParams(MATCH_PARENT, WRAP_CONTENT)`，不要把 root 自带 layoutParams 带进 ScrollView。

### 1.7 板块成分取数 = `SectorLeaderCache` + 「非交易时段不联网」（2026-11-14 用户口径）

读写点**只有一个**：`strategy/gate/SectorLeaderCache`（`filesDir/sector_leaders_cache.json`，
`{BK: {time,name,leaders[{code,name,price,chg,turn,flow,cap,board,lim,brd}]}}`）。
龙头页 / 行业概念页 / 板块详情页 / 持仓成分判定（`SectorHoldIndex`）全部走它，禁止再各写一份 JSON 逻辑。

取数时序（**不许改成"每次打开都联网"**）：

| 时段 | 行为 | 提示语 |
|---|---|---|
| 交易中（`ChinaMarketTradingHours.a股是否交易中()`） | 先联网 `fetchSectorLeaders`，失败回落缓存 | 回落时「⚠ 东财取数失败，显示本地缓存成分（非实时）」 |
| 非交易（收盘后/周末/节假日/午休） | **直接读缓存，不联网**；缓存缺失才联网补一次 | 「📴 非交易时段：显示本地缓存的板块成分（不联网）」 |

- 内存 TTL：交易中 10 分钟 / 非交易 60 分钟（成分收盘后不变，别每 30 秒重算）。
- 网络层已加**双域名回退**：`fetchSectorLeaders` 先 `push2delay`、空再 `push2`（`DataConfig.eastmoneyPush2Raw`），
  两次都空才判「取不到」；`push2` 直连在多数网络不可用，仅作限流时的机会性重试。
- 注意别把"非交易时段读缓存"写成"限流"提示——用户会以为是故障，实际是正常行为。

## 2. 全池/因子扫描取数 = `getAllCodes()` 全样本宇宙（禁止单日 `getStockCodesByDate`）

### 2.1 何时用

因子页「全池打分」、任何需要「扫全市场」的页面，枚举代码清单时。

### 2.2 陷阱

原实现 `getStockCodesByDate(date)` 取**某一天**的代码表。非交易日 / 部分同步时，
那一天的 snapshot 可能只有 **1 只**票 → 现象「扫到 1 只代码，但每只日线都少于 80 根」（因子页 `factorRows` 要求 ≥80 根）。
`kline_universe.txt`（PC 推的全样本宇宙清单）若设备端缺失，`getStockCodesByDate` 就是唯一来源，必塌。

### 2.3 正确做法

抽一个 DAO 方法取「本机 daily_snapshot 全部有数据的代码」：

```kotlin
// HistoricalDataStore.kt / DailySnapshotDao
@Query("SELECT DISTINCT code FROM daily_snapshot")
suspend fun getAllCodes(): List<String>
```

扫描时：

```kotlin
var codes = dao.getAllCodes().toMutableList()
// kline_universe.txt 若存在且更大，仍优先它（PC 全样本口径）
runCatching {
    val f = java.io.File(appCtx.filesDir, "kline_universe.txt")
    if (f.exists()) {
        val list = f.readLines().map { it.trim() }.filter { it.isNotBlank() }
        if (list.size > codes.size) codes = list.toMutableList()
    }
}
if (codes.isEmpty()) return@withContext null
```

### 2.4 配套守卫（quiet 后台刷新不要清空盘缓存）

`scanUniverse(quiet = true)` 在首屏渲染盘缓存后**静默**重扫。若重扫失败，失败分支必须 `if (!quiet)` 守卫，
否则会把刚显示出来的盘缓存覆盖成失败提示：

```kotlin
if (res == null)    { if (!quiet) { statusTv.text = "…"; tableHost.removeAllViews(); tableHost.addView(…) } return@launch }
if (res.isEmpty())  { if (!quiet) { statusTv.text = "…"; tableHost.removeAllViews(); tableHost.addView(…) } return@launch }
```

### 2.5 诊断

```bash
# 设备端确认 kline_universe.txt 是否存在（缺失会回退单日代码表）
adb shell run-as com.chin.stockanalysis sh -c "ls -la files/kline_universe.txt 2>&1"
# 看本机全样本宇宙量（应与 PC kline_store 714 只量级一致）
# 拿到 db 后：SELECT COUNT(DISTINCT code) FROM daily_snapshot
```

真机验证：因子页点「刷新」后应出数据，logcat 抓 `全池扫描完成: 代码 N 只, 有效 M 只`，
N 应为全样本量（数百），不再是 1。

## 3. 验证闭环（缺一不可）

1. `gradlew :app:compileDebugKotlin` → BUILD SUCCESSFUL
2. `assembleDebug` + `adb install -r app-debug.apk`
3. 真机逐页点 🔍搜索 确认样式一致；因子点刷新确认不再「1 只」
4. 必要时 `adb logcat -c` 后抓日志确认取数 N 只

## 4. 与 apk-ui-style 的关系

- 搜索框的**尺寸/内边距/折叠交互**细节见 `apk-ui-style` SKILL §1~§2。
- 本 skill 负责「**多页同组件必须抽 QuantUiKit 单一来源**」这一更高层原则 + 具体 API；
  根 `ScrollView` 的 `isFillViewport=false` + 整屏不透明容器结构见 `apk-ui-style` §7.2/#3
  （短内容/空结果被拉伸挤到页面中间的根因与修法）。
