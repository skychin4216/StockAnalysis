---
name: apk-ui-style
description: StockAnalysis APK 界面控件尺寸与折叠交互规范。新增或调整 APK 界面控件（按钮、开关、Tab、折叠区、表格）时使用。核心：控件高度与宽度只包住文字，不铺满不撑高；折叠区点标题即展开且不加三角形。
---

# APK 界面规范（StockAnalysis）

## 1. 控件尺寸：刚好覆盖文字

默认原则：**控件的宽高只包住文字 + 最小必要内边距，不为"好看"撑大**。

按钮一律 `WRAP_CONTENT`，并显式压掉 Android 默认的最小尺寸：

```kotlin
Button(ctx).apply {
    text = "刷新"; textSize = 12f
    minHeight = 0; minimumHeight = 0
    minWidth = 0; minimumWidth = 0
    setPadding(dp(10), dp(4), dp(10), dp(4))
}
```

原因：`Button` 默认 `minHeight = 48dp`、`minWidth = 88dp`，不压掉就会又高又宽。

### 纵向内边距下限（2026-10-29 修订，必须遵守）

**文字高度 + 上下各 ≥4dp**。上下 `2dp` 会把中文字形的上下缘切掉/贴边，用户会直接反馈
"控件高度没有覆盖文字"。按字号取：

| textSize | 上下 padding | 左右 padding |
|---|---|---|
| 11f | 3dp | 8~10dp |
| 12f | **4dp** | 10~12dp |
| 13f | 4~5dp | 14dp（ETF 页「刷新」基准） |
| 14f+ | 5dp | 14dp |

- **参考实现**：`EtfHoldingsFragment` 控制条（`仅主板` 开关 + `刷新`：13f + `dp(14), dp(3)`）= 尺寸基准；
  `DividendWatchFragment` 的 `⟳ 刷新` / `🧧 分红操盘`、`FactorInsightFragment` 的 `查看因子` 均已按 12f + `dp(4)` 对齐（2026-10-29 修正）。
- **禁止**：`layout_height="48dp"` 之类固定大高度；纵向 `padding` 超过 5dp 的"卡片式"按钮。
- 同一行多个控件用 `WRAP_CONTENT` + `gravity = CENTER_VERTICAL`，不要用 `weight` 把按钮拉宽。

## 2. 折叠区：点标题即折叠，不加三角形

- 标题文本**不带** `▶ / ▼`，点击标题即切换内容显隐。
- 统一用 `SettingsFragment.setupCollapsible(header, content, withArrow = false)`。
- 首帧 `visibility` 必须与 XML 一致，避免"标题没有箭头但内容已展开"的错位观感。

## 3. 表格：页面宽度 = 屏宽，宽表内部横滚

- 页面容器一律 `MATCH_PARENT`（与「经验笔记」页一致）。
- **不要**用外层 `HorizontalScrollView` 把整页撑宽 —— 会出现"只显示左半屏"。
- 列多的表格由 `QuantUiKit.table(...)` 内部自带宽表横滚，页面本身不滚。
- **例外：对话/日志这类"内容可能超宽"的区域**要同时支持上下 + 左右滚动，
  写法 = `HorizontalScrollView(横)` 套 `ScrollView(竖)`，内容盒 `minimumWidth = 屏宽 - 左右 padding`
  （默认正好贴满整屏、观感不变；只有内容超宽才横向溢出）。见 `RemoteControlPanel` 会话区（2026-10-29）。

## 4. 文案与格式

- 页内状态行用 11f + `subText` 色，不占用大号标题空间。
- `String.format` 里的字面百分号必须写 `%%`：裸 `%` 后接空格/斜杠等非格式字符会抛
  `java.util.UnknownFormatConversionException`（2026-10-28 分红操盘即踩此坑）。

## 5. 清理原则

- 删除某控件时，连带删掉它的容器、状态字段、`findViewWithTag` 引用与专用刷新方法，
  不要只把 `visibility` 设成 `GONE`（残留代码会让人误以为功能还在）。
- 被多处复用的反馈控件（如 `statusTv`）不能跟着一起删，改挂到页面顶部做轻量状态行。

## 6. APK UI 改动必须同步 exe（2026-11-05 用户定规）

改 APK 任何界面后，必须同步评估 PC 端（`AutoQuant/autoquant/gui`）的对应落地，否则两端功能不一致：

| APK 改动 | exe 必做动作 |
|---|---|
| 新增/改名 一级 Tab、二级页签 | `app.py` 里 `right_panel.addTab(...)` + `apk_layout.py` 的 `TREE` 登记（不登记会落进「🧰 未归类」） |
| 新增一个功能页 | 在 `AutoQuant/autoquant/gui/` 建对应 `xxx_tab.py`，**读 data/ 同一份文件**，禁止两端各算一套 |
| 入口收敛 / 隐藏旧按钮 | exe 不需要藏，但要能跳过去：`apk_layout.goto_deep(root, "关键字")` |
| 新增本地记忆/偏好（如 🧠 记忆体） | PC 同名落地：`autoquant/memory_body.py` + GUI 编辑入口，并注入 AI 助手 system prompt |
| 新增数据文件（`*_top5.json` 等） | ①PC 脚本 `--upload` 到 COS ②`CloudSyncManager` 加 key + `downloadXxx` ③`RemoteControlPanel` 加一行「下载」 |
| 打包 | `AutoQuant/build_exe.bat` 补 `--hidden-import`（函数内 import 的 gui 模块 / smalltools 脚本） |

**验证闭环（缺一不可）**：`gradlew :app:compileDebugKotlin`（APK）+ `python -m py_compile`（exe 改动文件）
+ 离屏构造 `MainWindow()._build_ui_phase2()`，打印新页行数与 `goto_deep` 跳转结果。

## 7. 同类子页骨架：控制条**本页手写（照抄 ETF）** + 各页只画自己的表格（2026-11-05 修订）

> ⚠ 本节 2026-11-05 被推翻重写。旧结论是「上半部分统一由 `QuantUiKit.topBar()/pageHeader()` 生成，
> 禁止各页手搓一份」—— **这条本身就是 bug 的源头**，不要再按它做。

### 7.1 事实：ETF 页不坏，是因为它**压根没用 `topBar`**

- `EtfHoldingsFragment.buildXxxView()` 里的三行（`仅主板|日期|spacer|刷新` / `tab|spacer|🔍搜索` /
  搜索行）全部是**本页手写**的 `LinearLayout` + `WRAP_CONTENT` 子控件，一次都没调 `QuantUiKit.topBar`。
- 参考实现：`EtfHoldingsFragment`（控制条 ≈ L99~L160）、`DipPageFragment.buildDipView()`（L91~L182）、
  `FactorInsightFragment.buildTopBars()`（2026-11-05 由 topBar 改为手写）。

### 7.2 「照抄 ETF 就行」为什么会失败

只抄了**外观**（几行、胶囊、tab 字样），却仍调用 `QuantUiKit.topBar(...)` 并直接 `addView(tb.root)`：

- `topBar` 返回的 `root` **自带 `layoutParams`**；在 `ScrollView(isFillViewport = true)` 里
  会被测量成**整页高**（实测 h≈1599px）；
- 于是后面的 tab 行 / 表格全被挤成 **0 高** → 观感就是「整页只剩顶栏」「刷新/仅主板悬在页面中间」。

规则（按优先级）：

1. 子页控制条**本页手写**，不要调 `QuantUiKit.topBar`（ETF 页就是唯一可信模板）。
2. 万一仍要复用：`host.addView(tb.root, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))`
   显式覆写高度，**永远不要** `addView(tb.root)` 裸加（指标页就是这种写法，也安全）。
3. 根 `ScrollView` 一律 `MATCH_PARENT × MATCH_PARENT`；写 `WRAP_CONTENT` 再挂进
   「0 高 + weight=1」的宿主容器必定塌成「只有顶栏」。
4. 表格区**先同步铺占位**（`⏳ 正在扫描…`），扫描完成 `removeAllViews()` 再替换；
   否则扫描那几秒整页只剩控制条。

### 7.3 各页只画自己的表格

- 「抄底 / ETF持仓 / 高息 / 因子 / 指标」这类平级子页，**下半部分各页单独绘制自己的表格**
  （`renderDipRight` / `renderContent` / `renderUniverse` / `renderIdleHint`），不复用别人的容器。
- 抄底页表格口径（2026-11-05）：每类别一张表，列 = `名称|代码|来源|连跌|段跌%|RSI|量比|收盘|低吸区|高抛区`；
  主力启动段 = `名称|代码|评分|标签`。
- 因子页表格口径（2026-11-05）：全池打分按 `>0 偏多 / =0 中性 / <0 回避` 三段各一张表，
  列 = `名称|代码|现价|动量20|距60高|振幅20|打分|结论`。
- **禁止把「我的工作台」`QuantWorkbenchFragment` 整个塞进子页再切 `tradeMode`**：
  工作台自己的圆形导航行（选股/持仓/回测/统计/通知）、公共「周期」行、每页外部参数条
  全都会被带进来，形成不属于该子页的第二套上半部分，把真正的控制条挤到屏幕中部。
  若暂时必须复用：用 `initial_mode` 标记嵌入，在 `setViewMode()` 末尾统一 `applyRadarEmbeddedChrome()`
  剥离外壳（导航行 / 周期行 / 参数条 GONE + rootLayout 刷深色），
  并给所有可能把外壳设回 VISIBLE 的异步回调（`updateCommonRowsForTab` 等）加守卫。
- 表格数据异步时**同步先铺占位**（指标页 `renderIdleHint()` / 因子页 `tableHost` 占位是范式），
  否则扫描那几秒整页只剩控制条 —— 这就是「总在页面中间先显示刷新/仅主板」的观感来源之一。

### 7.4 已按本规范改造的页面（2026-11-05）

| 页面 | 控制条 | 自己的表格 |
|---|---|---|
| `EtfHoldingsFragment` | 手写（基准） | ETF 持仓/埋伏表 |
| `DipPageFragment`（抄底） | 手写（照抄 ETF） | 每类别一张 `addDipTable` / `addLaunchTable` |
| `FactorInsightFragment`（因子） | 手写（本轮由 topBar 改为手写） | `renderUniverse()` 三段打分表 / `render(pack)` 单票画像 |
| `TechIndicatorQuantFragment`（指标） | `topBar` + 显式 WRAP 覆写 | `rerenderResultRows()` |
| `DividendWatchFragment`（高息） | 手写 | 高息表 |
| `AmbushFragment`（雷达TOP10） | 手写（2026-11-08 由 `controlBar` 改为照抄 ETF） | `renderRows()` 一张横滑表 |

### 7.5 点击控件时「中间闪一帧」的根因（2026-11-08，用户多次反馈）

用 `QuantUiKit.controlBar` 的页面，**每次点 tab / 刷新都会重建整块控制条**；
重建首帧里行1 的 `spacer(weight=1)` 还没拿到剩余宽度 → 「刷新」按钮先停在行中央一帧，
视觉上就是「中间闪一下」。修复只有一种：**控制条在 `onCreateView` 里建一次**，点击只重渲染内容区。

配套两条硬规则：
1. **不要 `body.removeAllViews()` 再等异步结果**——先清空会让表「消失→出现」，同样闪。
   正确做法：状态行写「…（下方为上次结果）」，新结果到了再整体替换内容区。
2. 内容区必须是 `WRAP_CONTENT`，页面结构（控制条/标题/状态行/tab/搜索）**永不重建**。

### 7.6 内嵌 Fragment「只剩标题、正文一片空白」= 嵌套 SwipeRefreshLayout 的 WRAP+MATCH 测量死锁（2026-11-15）

**症状**：股票详情页内嵌的因子卡（`StockDetailFragment` 里 `replace(factorHost.id, FactorInsightFragment.newInstance(code))`）
只显示标题「🧪 因子打分」，下面正文全空；但独立因子页正常、本机日线数据齐全、代码链路
`newInstance→preset→calc→render` 全对（诊断日志证明 render 已执行、rows>0）。

**根因**：`QuantUiKit.swipeWrap(ctx, content, onRefresh)` 内部把 `content` 的 layoutParams
**写死成 `MATCH_PARENT × MATCH_PARENT`**（QuantUiKit.kt:74-81）。而内嵌页为了塞进外层可滚动卡片，
把整个 swipeWrap 的根设成 `WRAP_CONTENT`（FactorInsightFragment embedded 分支）——
形成 **WRAP 父 + MATCH 子** 的测量死锁：父要子先给高度、子要父先给高度 → 子被量成 **0 高** → 正文不可见。
这与 §7.2 的「WRAP ScrollView 挂 0 高 weight 宿主」是同一类坑，只是这次藏在 swipeWrap 内部。

**排查法（别再从头读代码）**：
1. 先排除数据：用 `run-as <pkg> cat databases/*.db` 查该票 `daily_snapshot` 行数（因子需 ≥80 根）；
2. 再看 render 是否执行：临时加 `Log.d(TAG,"render rows=... tableHost=${tableHost.childCount}")`（定位后删掉）；
3. 若 render 执行了但 UI 空白 → **100% 是高度被量成 0**，直接查外层链每个容器的 layoutParams。

**修复（二选一）**：
- ✅ 首选：**内嵌场景不套 `SwipeRefreshLayout`**（外层详情页本就可滚）——直接
  `root.addView(rootScroll, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))`。
- 备选：保留 swipeWrap，但 addView 时显式覆写 `WRAP_CONTENT`；或改 swipeWrap 让 content 也用 WRAP。

**铁律**：`SwipeRefreshLayout`/`ScrollView` 作子 View 时，若父是 `WRAP_CONTENT`，子**绝不能**维持 `MATCH_PARENT`；
任何「内嵌页只显示标题/空白」先怀疑这一条，再看数据。

## 8. 搜索框 / 全池扫描取数：走「单一来源」共享构件（2026-11-07）

抄底/高息/因子/指标/ETF 的「🔍 搜索」行**必须全部调用同一个 `QuantUiKit.wrapSearchBar(ctx, et, onSubmit, onTextChanged)`**
（标签固定 `输入股票代码/名称` + EditText + 🔍 按钮，默认 GONE），**禁止各页手搓**——
本次修复前 4 个页面把搜索框各写一遍，结果 抄底🔍误绑 `toggleSearch()`、因子用 `↩︎` 代替🔍、高息/指标缺标签。
全池因子扫描枚举代码也必须走 `DailySnapshotDao.getAllCodes()`（全样本宇宙），**禁止 `getStockCodesByDate(单日)`**
（非交易日/部分同步时单日代码表会塌成 1 只）。

完整 API、反例表、取数诊断见 **`apk-shared-controls` SKILL.md**（搜索框与取数的单一来源规范）。

## 8. 禁止 emoji（2026-11-08 用户硬性要求）

**未经用户明确要求，界面文案一律不加 emoji** —— tab 名、按钮、标题、状态行、卡片标题、提示语全算在内。

- 用户原话：「我让你加 emoji 了么？以后未经允许，不能加 emoji」。
- 唯一例外：用户在需求里**自己写出来**的 emoji（例如他写的「🔍搜索」）才可保留。
- 已清理（2026-11-08）：持仓成分 / 可以埋伏 / 精选 / 分红操作 / 雷达 TOP10 标题 / 信号巡诊。
- 历史遗留的 📊 🌐 ✅ 🧧 📡 🩺 📌 之类，凡是改到那一行就顺手删掉，**不要新增**。

## 9. 雷达各子页第一行/第二行统一模板（2026-11-08）

雷达（雷达top10 / 抄底 / ETF / 高息 / 因子 / 指标）第一行与第二行**必须**由公共函数生成，禁止各页手写：

    第一行：  时间   仅主板开关   pos120 开关   🔍搜索   刷新
    第二行：  持仓成分   可以埋伏            （高息追加：精选  分红操作）

- 时间只放日期 `yyyy-MM-dd`，不加「数据 / 本机 / 星期」等前缀后缀。
- pos120 开关打开 = **只保留 pos120 < 0.5**（剔除高位票），文案固定为「pos120」。
- 公共函数：`QuantUiKit.radarTopBar(...)` / `QuantUiKit.radarTabRow(...)`（见后文实现记录）。

## 10. 真机 adb 验证：进个股详情页最快路径（2026-11-16 实测）

需要真机验证详情页/因子卡/K线等**任何个股相关 UI** 时，**不要**在持仓页找股票行
（那些行 `clickable=false`，点了没反应），也不要试图从"对话"页发股票名（AI 慢且不确定）。
最稳路径（设备 R5CX73TA50W 实测成功）：

1. `adb shell monkey -p com.chin.stockanalysis -c android.intent.category.LAUNCHER 1` 起 app；
2. 底部导航点「工作台」(x≈50,y≈1015) → 顶部 tab 点「雷达」(x≈180,y≈80，**坐标以
   `uiautomator dump` 为准，dump 出来的 text+bounds 才是真的，肉眼看的高亮常滞后**)；
3. 雷达页「📊雷达top10」列表里点任一行股票名（如 `1.中国铝业` x≈196,y≈589）
   → 即进 `StockDetailFragment` 详情页。
   - 股池路径（2026-11-16 实测）：底部「股池」→ 顶部「**备选池**」tab → 点任一行股票名（如山西汾酒）进详情；
     ⚠「龙头/行业/概念」tab 里的板块行/龙头名点开是**板块成分**（且常因东财限流提示取不到），**不进详情**；
4. 进详情页后**立刻**抓日志（不要先 `uiautomator dump`——它会刷屏
   `AccessibilityNodeInfoDumper` 把 logcat 缓冲区冲爆，把 app 日志冲没）：
   `adb logcat -d -s StockDetailFragment` 或 `adb logcat -d | Select-String "⏱"`。

坑：top tab 坐标会随页面状态变，**先 dump 再点**，不要凭上一页的截图坐标盲点。

## 11. MPAndroidChart value 标签：非 ASCII 字形会被吞（2026-11-16 实测）

现象：`valueFormatter.getPointLabel(e)` 明明返回了 `"○8.86"`，日志也确认 price/data 都正确，
但图上只画出 1 个像素点。换成纯 ASCII（`"B4 9.48"`）立刻正常。

结论：**value Paint 对非 ASCII 字形（○ ★ ◆ 🔥 ⭐ 等）不渲染**（连 U+25CB 都不行），
不要把图标编码进 value 字符串。正确做法：

- 强度用**圆点半径 + 颜色深浅**编码（`setDrawCircles(true)` / `circleRadius` / `setCircleColor`）；
- 最高档用 `setDrawCircleHole(true)` + `circleHoleRadius` + 白色洞（靶心，最醒目）；
- 价格用 value 标签只放数字 `"%.2f"`（ASCII）。
- 验证手段：`adb logcat -s TechChartKit` 打 `resBuy/resSell/dsCount` 与 `getPointLabel` 实参。

另一个坑：`setExtraRightOffset(dp)` 会在卡片右侧留出一条比卡片更深的色带（看着像「黑边」）。
把图表 `setBackgroundColor(Color.TRANSPARENT)` 让卡片色透出即可消除。

## 12. 图表手势单一来源（2026-11-16）

`TechChartKit.enableIndependentZoom / installElasticPan / attachZoomReveal` 已改为 `internal`，
是**全项目图表手势的唯一实现**（只放 X、Y 锁定、单指平移、长按自由平移 Y 限幅 15%、松手弹性归位）。
指标页 `TechIndicatorQuantFragment.enableChartInteraction` 已改为委托调用，不要再另写一套。

2026-11-16 复验：新版 APK 从「雷达 → 📊雷达top10 → 1.中国铝业」一步进详情成功；
详情页顶部顺序已定稿 = 头部 → 状态条 → **属性速览（板块.MA.形态.评级.持仓.股息，无独立"所属板块"标题）**
→ K线走势（只留图表，文字版评级/持仓已剪切）→ 指标信号 → 因子打分 → 综合分析。
验证时不要再去持仓页找股票行，也不要从"对话"页搜股票名。
