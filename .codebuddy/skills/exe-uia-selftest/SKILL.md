---
name: exe-uia-selftest
description: StockAnalysis/AutoQuant exe 的 UI 自测规范。凡是改了 exe 的界面（按钮/Tab/页面/弹窗/状态文案），或排查「exe 卡/慢/点了没反应/内存涨」，必须用 pywinauto UIA 控件树逐页点一遍验证，不靠截图。核心：控件树 XML + 矩形坐标直接验证，配合逐页内存采样抓 LazyTab 才触发的全量加载。
---

# exe UI 自测（pywinauto UIA，不靠截图）

## 0. 为什么必须有这个 skill（2026-12-12/13 血泪）

**「读码看不出来、启动 profiling 抓不到，只有点下去/点开页面才炸」** 是本项目的常态：

- 2026-12-12：3 个 QMT 按钮 bug 全是漏 import / `%` 格式化跨行 —— 读码正常、点下去弹窗崩。
- 2026-12-13：「启动内存 26MB」但点「巡诊」跳 +818MB、点「技术扫描」跳 +707MB ——
  页面是 `LazyTab`，**不点就不加载**，启动 profiling 完全看不到。

纪律：**exe 的 UI 改动必须用 UIA 实机点一遍**，不许只靠截图或读码下结论。

## 1. 两个已转正的工具（直接复用，不要重写）

| 工具 | 用途 | 命令 |
|---|---|---|
| `smalltools/tools/exe_ui_click_probe.py` | UIA 控件树验证：找到按钮 → 点击 → 读状态文案（不截图） | `python smalltools/tools/exe_ui_click_probe.py <exe路径> [reuse]` |
| `smalltools/tools/exe_ui_memory.py` | 逐页点击 + 每秒采工作集，定位「点开才触发的全量加载」 | `python smalltools/tools/exe_ui_memory.py <exe路径>` |

### 1.1 `exe_ui_click_probe.py` 做的事
1. UIA 遍历控件树，列出所有 `Button` / `TabItem` / `Static` 的 `window_text()` + 矩形。
2. 按顺序点一级页 TabItem（如「自动交易」）→ 二级页 → 目标按钮。
3. 读回状态标签文本（如「⏳ 云端同步进行中：下载新数据 → 拟合 → 上传…」）确认点击生效。
4. 可选落截图到 `output/diagrams/`，但**判据是控件树文本，不是截图**。

### 1.2 `exe_ui_memory.py` 做的事
1. 启动 exe，采启动稳定后的工作集基线。
2. 点开「量化选股」展开二级页，逐页点击（`持仓/回溯/统计/雷达/巡诊/技术扫描/策略`）。
3. 每页后 `tasklist` 采工作集，打印 `ΔMB`。
4. **任何一页 Δ > 100MB 就是可疑的全量加载**，用 py-spy / 打桩继续定位（见 §4）。

## 2. UIA 控件树基础（自己写探针时的骨架）

```python
from pywinauto import Desktop, mouse

# ① 找主窗口 —— 必须用「智能量化交易系统」匹配，
#    不能用 "AutoQuant"（会误匹配资源管理器里的 AutoQuant-GUI_old 标题）
def find_win():
    for w in Desktop(backend="uia").windows():
        try:
            if "智能量化交易系统" in w.window_text():
                return w
        except Exception:
            pass
    return None

win = find_win()
win.set_focus()

# ② 遍历控件树：friendly_class_name() + window_text() + rectangle()
def controls(win, keys=None):
    out = []
    for c in win.descendants():
        try:
            cls = c.friendly_class_name()      # Button / TabItem / Static / StatusBar ...
            txt = c.window_text().strip()
            if txt and (not keys or any(k in txt for k in keys)):
                out.append((cls, txt, c.rectangle()))
        except Exception:
            pass
    return out

# ③ 按矩形坐标点击
def click_rect(r):
    p = r.mid_point()
    mouse.click(coords=(p.x, p.y))
    # ⚠ 第一次 click 常被窗口激活吃掉，必须点第二次才生效
    mouse.click(coords=(p.x, p.y))
```

### 2.1 常见控件类型与含义
| 类型 | 含义 | 例子 |
|---|---|---|
| `TabItem` | 一级/二级页签 | 「自动交易」「量化选股」「持仓」 |
| `Button` | 可点按钮 | 「☁ 下载 7 包 → 拟合 → 上传参数」 |
| `Static` | 文本标签 | 状态提示、步骤卡标题 |
| `StatusBar` | 主窗口底部状态栏 | 「云端同步：发现 7 个新数据包…」 |
| `TabControl` | 页签容器 | 「操作台」「交易与运维」 |

### 2.2 关键纪律
- **窗口匹配用「智能量化交易系统」**，不要用 "AutoQuant" —— 后者会匹配到资源管理器窗口
  （标题含 `AutoQuant-GUI_old`），导致 `child_window` 找不到控件、白跑一轮。
- **点击点两次**：第一次常被窗口激活吃掉（焦点切换），第二次才真正触发。
- **禁止自动刷新/自动加载（2026-12-22，详见 skill `exe-manual-refresh`）**：
  exe 页面打开/切页不得自动刷新、自动起线程取数或自动算算法（含 `QTimer.singleShot(..., refresh)`、
  `showEvent` 自动 reload、周期定时器、启动预热）；必须给显式「刷新/重算/计算」按钮，用户点击后再执行。
  旧条目「改为 `QTimer.singleShot(0, self.reload)`」已作废；后台守护（自动选股/自动做T等）不受影响。
- **判据是文本变化**：点击后必须有可观测的状态文案变化（按钮禁用、状态栏、状态标签），
  否则「点了没反应」无法与「点错了控件」区分。

## 3. 标准验证流程（改完 exe UI 必走）

1. **改完代码 → py_compile → 打包**：
   ```bash
   python AutoQuant/build.py --mode 1 --no-pause --kill
   ```
   ⚠ 已知坑：PyInstaller 自身 `shutil.rmtree` 会被沙箱 safe-delete 拦截（trash helper timeout）。
   打包前若 `AutoQuant/build/` 或 `dist/AutoQuant-GUI/` 残留，先用 `os.rename` 移到
   `tmp/_build_backup/`（build.py 的 `_rm` 已这么做，但 PyInstaller 内部那次需手动清）。

2. **控件树验证按钮/状态**：
   ```bash
   python smalltools/tools/exe_ui_click_probe.py "E:/Android/StockAnalysis/AutoQuant/dist/AutoQuant-GUI/AutoQuant-GUI.exe"
   ```

3. **逐页内存验证丝滑**：
   ```bash
   python smalltools/tools/exe_ui_memory.py "E:/Android/StockAnalysis/AutoQuant/dist/AutoQuant-GUI/AutoQuant-GUI.exe"
   ```
   判据：每页 Δ ≤ 几十 MB、全程峰值 < 500MB。**任何页跳 GB 级 = 有残留全量 `load_store()`**。

4. **启动阻塞验证**：读 `AutoQuant/dist/AutoQuant-GUI/output/gui_stderr.log`：
   - `alive 3s` 与 `alive 10s` 时间戳应相差 ~7 秒；
   - 若相同/相差几十秒 → 事件循环被阻塞，抓栈定位（见 §4）。

## 4. 定位「点开才卡」的方法

### 4.1 py-spy（必须用绝对路径）
```bash
C:/Users/sky1c/AppData/Roaming/Python/Python313/Scripts/py-spy.exe dump --pid <PID>
C:/Users/sky1c/AppData/Roaming/Python/Python313/Scripts/py-spy.exe record --pid <PID> -d 20 -f speedscope -o tmp/x.json
```
- `py-spy` 命令本身和 `python -m py_spy` 都不可用，必须用绝对路径。
- speedscope 是 JSON：`d['shared']['frames']` + `d['profiles'][0]['samples']`（每个采样点一栈）。

### 4.2 源码态打桩（更精准，推荐）
当 py-spy 抓不到瞬间（加载已完成主线程 idle），在源码态给 `kline_store.load_store` 打桩：

```python
import kline.kline_store as K
_orig = K.load_store
def spy(*a, **k):
    traceback.print_stack(limit=10)   # 打印调用栈
    return _orig(*a, **k)
K.load_store = spy
# 然后实例化目标页 / 调用 reload()
```

2026-12-13 就是这样抓到 `AuctionPatrolTab.__init__` → `_auction_fwd` → `load_store()` 的。

### 4.3 根治思路
「为几只票解析 400MB 全库」是这类卡顿的统一根因。修法：
- 按票分片：`kline_store.load_store_for(codes, bars=N)`（毫秒级/几 MB）；
- 缺票返回空、不回退全量（`allow_full=False`）；
- 需要整库的页面（如股票池扫描）保持 `load_store()`，但要确认它在后台线程/不阻塞首绘。

## 5. 历史战绩（这些 bug 都是 UIA 实测抓出来的）
- 2026-12-12「QMT 监控」四按钮：预览订单 `%` 格式化跨行崩、请求全历史漏 `import io`、路径写错。
- 2026-12-12 云端同步：启动自动跑闭环吃 4~6GB → 改手动按钮，UIA 验证启动只提示不下载。
- 2026-12-13 三处残留全量加载：巡诊 +807MB / 技术扫描 +707MB / 竞价龙头 +818MB，
  全部改分片 + `QTimer.singleShot(0, reload)`，峰值 1.68GB → 194MB。

## 6. 与其它规范的关系
- **内存纪律（申请-释放、禁止静默回退全量、缓存失效、原子写、kstore 共享内存评估）：见 `kline-memory-discipline` skill** —— 逐页内存抓到 GB 级跳升后，按那个 skill 修根因。
- 打包纪律、safe-delete 坑：`AGENTS.md` §0/§2。
- 「UI 改动必须实机点一遍」纪律：手册 §165.5 / §166.6。
- 临时探针收尾：`tmp-file-hygiene` skill（可复用的采集能力必须转正 + 登记 README）。
