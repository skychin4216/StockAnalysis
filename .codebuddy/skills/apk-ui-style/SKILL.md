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
    setPadding(dp(10), dp(2), dp(10), dp(2))
}
```

原因：`Button` 默认 `minHeight = 48dp`、`minWidth = 88dp`，不压掉就会又高又宽。

- **参考实现**：`EtfHoldingsFragment` 的控制条（`仅主板` 开关 + `刷新` 文本按钮）—— 本项目尺寸基准。
- **禁止**：`layout_height="48dp"` 之类固定大高度；纵向 `padding` 超过 4dp 的"卡片式"按钮。
- 同一行多个控件用 `WRAP_CONTENT` + `gravity = CENTER_VERTICAL`，不要用 `weight` 把按钮拉宽。

## 2. 折叠区：点标题即折叠，不加三角形

- 标题文本**不带** `▶ / ▼`，点击标题即切换内容显隐。
- 统一用 `SettingsFragment.setupCollapsible(header, content, withArrow = false)`。
- 首帧 `visibility` 必须与 XML 一致，避免"标题没有箭头但内容已展开"的错位观感。

## 3. 表格：页面宽度 = 屏宽，宽表内部横滚

- 页面容器一律 `MATCH_PARENT`（与「经验笔记」页一致）。
- **不要**用外层 `HorizontalScrollView` 把整页撑宽 —— 会出现"只显示左半屏"。
- 列多的表格由 `QuantUiKit.table(...)` 内部自带宽表横滚，页面本身不滚。

## 4. 文案与格式

- 页内状态行用 11f + `subText` 色，不占用大号标题空间。
- `String.format` 里的字面百分号必须写 `%%`：裸 `%` 后接空格/斜杠等非格式字符会抛
  `java.util.UnknownFormatConversionException`（2026-10-28 分红操盘即踩此坑）。

## 5. 清理原则

- 删除某控件时，连带删掉它的容器、状态字段、`findViewWithTag` 引用与专用刷新方法，
  不要只把 `visibility` 设成 `GONE`（残留代码会让人误以为功能还在）。
- 被多处复用的反馈控件（如 `statusTv`）不能跟着一起删，改挂到页面顶部做轻量状态行。
