---
name: ui-coord-probe
description: 取 Windows / Android 界面坐标的单一入口。Android 用 uiautomator（adb dump）/ uiautomator2 + weditor；Windows 用 pywinauto UIA。当需要「点某个按钮」「验证控件 0 高/错位/被遮挡」「算点击落点」「做 UI 自测」时使用。核心：坐标一律取控件矩形中心（屏幕物理像素，与 input tap / mouse.click 同一坐标系），不靠截图目测；Android Studio Layout Inspector 不入选（IDE GUI、给的是布局 dp 不是屏幕像素、需可调试进程、无法脚本化）。
---

# Windows / Android 坐标探针（三选二：uiautomator + weditor）

## 0. 选型结论（2026-12-14 定）

| 工具 | 能不能取「屏幕像素坐标」 | 能不能脚本化 | 结论 |
|---|---|---|---|
| **uiautomator**（`adb shell uiautomator dump` / `uiautomator2`） | ✅ bounds 就是屏幕像素，含状态栏 | ✅ XML / Python API | **选** |
| **weditor**（atx 生态可视化） | ✅ 网页里点控件直接给 bounds | ⚠ 半自动（人看） | **选**（补「看得见」） |
| ~~Android Studio Layout Inspector~~ | ❌ 给 dp/layout 层级，不是屏幕像素；还要可调试进程 | ❌ 只有 IDE GUI | **排除** |

Windows 侧没有对应选择：weditor / Layout Inspector **都是 Android 专用**，
Windows 唯一可靠通道是 **pywinauto(UIA) + Win32**（项目 `exe-uia-selftest` skill 已验证）。

## 1. Android：`smalltools/tools/verify/android_coords.py`

两个通道同源同坐标系：
1. **uiautomator2**（`pip install uiautomator2`，实测 3.11.2）：`dump_hierarchy()` 直出 XML，快、免 pull；
2. **原生 adb**（零依赖）：`adb shell uiautomator dump --compressed` + `adb pull`，
   u2 装不上 / atx-agent 部署失败的机器走这条（`--raw` 强制）。

```bash
# 屏幕尺寸/密度/当前焦点窗口
python smalltools/tools/verify/android_coords.py info
# 控件树（带 bounds→center）
python smalltools/tools/verify/android_coords.py tree --limit 60
# 按文字/资源 id/class 找坐标（条件之间是 AND）
python smalltools/tools/verify/android_coords.py find --text 选股
python smalltools/tools/verify/android_coords.py find --id ".*search.*" --clickable
# 找到就点（先打印落点再 input tap）
python smalltools/tools/verify/android_coords.py tap --text 选股
# 直接按坐标点
python smalltools/tools/verify/android_coords.py tap --x 540 --y 1200
# 抓 0 高/0 宽的坏控件（这正是「点不到」的定量证据）
python smalltools/tools/verify/android_coords.py find --clickable --min-h 40 --json
```

输出样例（`find --text 选股`）：
```
TextView       选股                   [24,96][312,168] (168, 132)  size=288x72
```
`(168,132)` 就是可直接 `adb shell input tap 168 132` 的点。

**weditor 可视化点选**（同栈，人工辅助）：
```bash
python -m weditor            # 或 %APPDATA%\Python\Python313\Scripts\weditor.exe
# 浏览器打开 http://localhost:17310 → 点控件 → 右侧直接显示 bounds/center
```
用途：控件文字是动态的（价格、时间）、或 Compose/Flutter 整块 dump 不出来时，用它在屏幕上量。

## 2. Windows：`smalltools/tools/verify/windows_coords.py`

```bash
python smalltools/tools/verify/windows_coords.py dpi                    # 屏幕 + DPI 缩放（实测 1920x1200 / 120dpi=125%）
python smalltools/tools/verify/windows_coords.py list --title AutoQuant  # 窗口 rect（正则匹配标题）
python smalltools/tools/verify/windows_coords.py rect --title AutoQuant  # 单窗口 rect + center
python smalltools/tools/verify/windows_coords.py find --title AutoQuant --text 选股
python smalltools/tools/verify/windows_coords.py find --title AutoQuant --type Button --clickable
python smalltools/tools/verify/windows_coords.py click --title AutoQuant --text 选股
```

输出样例（`list`）：
```
无标题 (工作区) - CodeBuddy CN   Chrome_WidgetWin  (-9, -9, 1929, 1149) size=1938x1158 center=(960, 570)
```

## 3. 坐标口径（踩过的坑，按这个来就不会错）

**Android**
- `bounds="[x1,y1][x2,y2]"` 左上**含状态栏**，与 `input tap x y` **同一坐标系** → 不要再减状态栏高度。
- 中心点用 `((x1+x2)//2, (y1+y2)//2)`，别用左下/右上角（圆角控件会点到边）。
- 设备必须**解锁 + 亮屏**；否则 dump 到锁屏层级，表现为「明明在页面上却找不到控件」。
- Compose / Flutter / Unity / WebView 内部元素 dump 不到（整块一个 View）→ 用 weditor 目测，
  或给 WebView 开 `setWebContentsDebuggingEnabled` 走 Chrome DevTools。
- 同一控件出现在多帧/多 Fragment 会有多条同名 bounds → `--unique` 去重，或按 `size` 取最大的。
- 「点不到」优先查：`size=0x0`、`enabled=false`、被同位置更高层级的 View 覆盖（dump 顺序后者在上）。

**Windows**
- **DPI 必须先声明感知**：脚本启动即 `SetProcessDpiAwareness(2)`。125% 缩放下不声明会差 1.25 倍，
  表现为「点偏到隔壁按钮」。
- pywinauto `rectangle()` 是**屏幕坐标**，`mouse.click(coords=...)` 同系 → 直接用，不用换算。
- PyQt/Qt 自绘控件常在 UIA 树里表现为一个整体（子控件不可见）→ 抓不到就用
  `--type` 收窄，或退回 `exe-uia-selftest` skill 的 `print_control_identifiers()` 全树导出。
- 窗口最小化/被遮挡时 rect 仍是原值，但**点击会落到遮挡物上** → 先 `w.set_focus()` / 还原。
- 多显示器时坐标为虚拟桌面合并坐标，负值正常（副屏在主屏左侧）。

## 4. 与其它 skill 的关系

| skill | 关系 |
|---|---|
| `exe-uia-selftest` | exe 的**自测规范**（逐页点一遍 + 内存采样）；本 skill 提供它要的**坐标取数层** |
| `apk-ui-style` | APK 控件尺寸规范；用本 skill 量「高/宽是否只包住文字」 |
| `apk-pc-data-scope` / `stock-daemon` | 无关（数据面） |

## 5. 验收清单（改完 UI 必须过）

1. `android_coords.py find --clickable --min-h 40` → 目标按钮**尺寸 > 0**（0 高就是布局被压扁）
2. `android_coords.py tap --text <按钮>` → 落点在目标 bounds 内，页面有响应
3. `windows_coords.py find --title <exe> --text <按钮>` → rect 在窗口内、size 合理
4. 任何「点不到/点偏」的结论必须带 **bounds + size** 才算证据，截图不算
