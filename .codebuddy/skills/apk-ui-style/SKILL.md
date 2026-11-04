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
