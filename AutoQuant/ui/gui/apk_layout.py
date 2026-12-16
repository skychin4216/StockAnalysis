# -*- coding: utf-8 -*-
"""把 exe 的扁平标签页重排成 **APK 同款导航结构**（2026-10-26 新增）

为什么：用户要求「exe 用 APK 的 UI，一一对应；多余的删除或重命名」。
APK 一级导航（`res/menu/nav_menu.xml`）：对话 / 远程 / 股票 / 量化选股 / 我的；
其中「量化选股」内部 = 我的工作台 / 策略 / AI 分析，
「股票」内部 = 精选股票 / K线趋势 / 热门行情 / 热点新闻，
「我的工作台」内部 = 选股 / 持仓 / 抄底 / 回测 / 统计 / ETF（APK 是圆形按钮，exe 用子 Tab 等价）。

本模块只在**组装完成后**做一次重排，不修改任何页面内部实现：
    items = regroup_like_apk(right_panel)
找不到归属的页面不会被删除，统一收进「我的 → 未归类」。
"""
import json
import os
import socket
import threading
import time
import queue

from PyQt5.QtWidgets import QTabWidget, QWidget, QVBoxLayout, QLabel, QApplication
from PyQt5.QtCore import QTimer


class LazyTab(QWidget):
    """惰性 Tab 占位（2026-11-29 启动提速）：切到时才调用 factory 构造真实页面。

    属性代理：外部访问 `lazy.wbo_edit` 等会先触发构造再转发，
    因此 `self.xxx_tab` 即便指向 LazyTab 也保持原有调用方式兼容。
    """
    def __init__(self, factory, title="", parent=None):
        super().__init__(parent)
        self._lazy_factory = factory
        self._lazy_real = None
        self._lazy_title = title
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel("加载中：%s…" % title))

    def _ensure_real(self):
        if self._lazy_real is not None:
            return self._lazy_real
        try:
            real = self._lazy_factory()
        except Exception as e:
            real = QLabel("加载失败：%s" % e)
        self._lazy_real = real
        lay = self.layout()
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        lay.addWidget(real)
        return real

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._lazy_real is None:
            QTimer.singleShot(0, self._ensure_real)

    def __getattr__(self, name):
        # 只对 _lazy_* 之外的属性代理；避免递归
        if name.startswith('_lazy') or name.startswith('_'):
            raise AttributeError(name)
        real = self.__dict__.get('_lazy_real')
        if real is None:
            real = self._ensure_real()
        return getattr(real, name)

# 一级 → 二级 → (三级)；字符串 = 现有 tab 的标题（作为定位键）
TREE = [
    # 2026-12-13 用户口径：**APK 已经没有「量化选股」一级页**。
    #   APK 底栏 = 工作台 / 股池 / 对话 / 远程 / 我的（res/menu/nav_menu.xml；
    #   MainActivity 页序 0..4 = StrategyFragment / StockTabFragment / ChatTabFragment /
    #   RemoteTabFragment / SettingsFragment）。PC 只多「自动交易」（APK 不做交易执行）。
    #   工作台 = StrategyFragment 的 4 个子 Tab：工作台(选股/持仓/统计/回溯) ·
    #   雷达(TOP10/抄底/ETF/高息/因子) · 技术扫描(扫描股票池+趋势图+指标) · 策略库。
    ("工作台", [
        ("工作台", [
            ("选股", [
                ("四周期刷新", "四周期刷新"),
                ("🛒 选股建仓", "选股建仓"),
            ]),
            ("持仓", "合并持仓"),
            ("回溯", [
                ("回测与拟合", "回测与拟合"),
                ("工作台回测", "工作台回测"),
            ]),
            ("统计", [
                ("统计", "统计与信号"),
                ("经验笔记", "经验笔记"),
                ("复盘", "复盘"),
            ]),
        ]),
        # 雷达：与 APK 的 AmbushFragment 子 Tab 对齐（指标已迁出）。
        # 2026-12-08：删除「共振埋伏」「共振交易」——APK 2026-11-16 已把共振埋伏并入雷达 TOP10
        # （共振≥3 必要条件 + 共振列），且 APK 从来没有「共振交易」页。
        ("雷达", [
            ("雷达TOP10", "雷达"),
            ("抄底", "抄底"),
            ("ETF", "ETF"),
            ("高息", "高息"),
            ("因子", "因子"),
        ]),
        # 2026-12-13：竞价/股池巡诊 APK 没有对应页 → 不在一级树里，自动落「我的 → 未归类」。
        # APK StrategyFragment Tab2 = 技术扫描（扫描股票池 / 趋势图 / 指标）
        ("技术扫描", [
            ("扫描股票池 / 趋势图", "股票"),
            ("指标", "指标"),
        ]),
        # APK StrategyFragment Tab3 = 策略库（StrategyListFragment）
        ("策略库", "策略列表"),
    ]),
    # APK StockTabFragment：备选池 / 龙头 / 行业 / 概念（2026-12-15 用户口径对齐）。
    # 此前 exe 把三者合并为「板块热度」一页，现拆成 3 个独立 tab（共用 MarketHotTab，
    # 预设行业/概念下拉），与 APK 页签一一对应。
    ("股池", [
        ("备选池", "自选/AI精选"),
        ("龙头", "龙头"),
        ("行业", "行业"),
        ("概念", "概念"),
        ("热点新闻", "热点新闻"),
    ]),
    ("对话", [
        ("AI助手", "AI助手"),
    ]),
    ("远程", [
        ("消息消费", "消息消费"),
        ("守护", "守护"),
    ]),
    # 2026-12-09：原「自动交易」+「运维命令」合并为「交易与运维」一页：
    # 场景化引导（巡检/推单/任务/数据/异常）+ 明示命令 + 结果解读；
    # 原两页能力收进该页底部高级区，不单独挂 Tab。
    ("自动交易", [
        ("交易与运维", "交易与运维"),
        ("实盘监控", "实盘监控"),
        # 2026-12-01：QMT 持仓/委托/成交直接进 UI（用户口径：命令全部集成到 exe）。
        ("QMT 持仓/委托/成交", "QMT监控"),
    ]),
    # 「回测结果」「持仓评估」两个独立页已取消：
    #   回测结果 → 老策略引擎回测完成后弹窗（工作台/回测与拟合已覆盖回测）
    #   持仓评估 → 并入「合并持仓 → 评估」
    # 2026-12-16 用户口径：新增一级分组「🧰 工具」——通用命令表 + APK 编译安装。
    #   组件宿主无关（ui.gui.tools_tab 只认命令表格式），命令清单可外置/外部注册，
    #   将来「主 UI 包含多个 exe」时本页原样搬走、命令表文件跟着走。
    ("🧰 工具", [
        ("命令表", "工具命令表"),
        ("APK构建", "APK构建"),
    ]),
    ("我的", [
        ("设置", "设置"),
    ]),
]

_EXTRA_GROUP = ("未归类", "我的")


def _mk_tabs(pairs):
    tw = QTabWidget()
    tw.setDocumentMode(True)
    tw.tabBar().setExpanding(False)
    for t, w in pairs:
        tw.addTab(w, t)
    return tw


def regroup_like_apk(rp: QTabWidget) -> dict:
    """就地重排 rp（QTabWidget）。返回 {原 tab 标题: widget} 便于外部回填引用。"""
    items = {}
    for i in range(rp.count()):
        items[rp.tabText(i)] = rp.widget(i)

    used = set()

    def build(node_list):
        """返回 QWidget 或 QTabWidget；单子项时返回该子 widget 本身（不再多套一层标签）。"""
        pairs = []
        for title, spec in node_list:
            if isinstance(spec, list):
                sub = build(spec)
                if sub is None:
                    continue
                pairs.append((title, sub))
            else:
                w = items.get(spec)
                if w is None:
                    continue
                used.add(spec)
                pairs.append((title, w))
        if not pairs:
            return None
        if len(pairs) == 1:
            return pairs[0][1]
        return _mk_tabs(pairs)

    rp.blockSignals(True)
    while rp.count():
        rp.removeTab(0)

    for top_title, spec in TREE:
        w = build(spec)
        if w is not None:
            rp.addTab(w, top_title)

    # 未归类的页面统一收进「我的 → 未归类」，不丢功能
    leftovers = [(t, w) for t, w in items.items() if t not in used]
    if leftovers:
        grp = _mk_tabs(leftovers)
        idx = None
        for i in range(rp.count()):
            if rp.tabText(i) == _EXTRA_GROUP[1]:
                idx = i
        if idx is not None:
            holder = rp.widget(idx)
            if not isinstance(holder, QTabWidget):
                # 「我的」下只有单个子页时 build() 会折叠成裸 widget，
                # 这里补一层容器，避免出现两个同名一级 Tab
                old_title = rp.tabText(idx)
                wrap = _mk_tabs([(old_title, holder)])
                rp.removeTab(idx)
                rp.insertTab(idx, wrap, old_title)
                holder = wrap
            for i in range(holder.count()):
                if holder.tabText(i) == _EXTRA_GROUP[0]:
                    inner = holder.widget(i)
                    if isinstance(inner, QTabWidget):
                        for t, w in leftovers:
                            inner.addTab(w, t)
                    break
            else:
                holder.addTab(grp, _EXTRA_GROUP[0])
        else:
            rp.addTab(_mk_tabs([(_EXTRA_GROUP[0], grp)]), _EXTRA_GROUP[1])

    rp.blockSignals(False)
    # 2026-12-13：无交互桌面时 UIA 点不动 Qt TabItem（SetCursorPos 失败），
    # 改用进程内调试通道：AQ_DEBUG_PORT=17890 时开一个本地 socket，
    # 收到 `goto <关键字>` 就走 goto_deep 切页并回真实耗时（含懒加载构造）。
    _port = os.environ.get('AQ_DEBUG_PORT') or ''
    if _port.isdigit():
        _install_debug(rp, int(_port))
    return items


_DEBUG_KEEP = []      # 持有 QTimer 的强引用（PyQt 局部变量会被 GC，计时器随即失效）


def _install_debug(panel, port):
    """进程内切页调试通道（仅 AQ_DEBUG_PORT 设置时启用，只监听 127.0.0.1）。"""
    q = queue.Queue()

    def _server():
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(('127.0.0.1', port))
        srv.listen(4)
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                data = conn.recv(4096).decode('utf-8', 'ignore').strip()
            except OSError:
                conn.close()
                continue
            ev = threading.Event()
            q.put((data, ev, conn))
            ev.wait(20)

    threading.Thread(target=_server, daemon=True).start()

    def _poll():
        while not q.empty():
            try:
                cmd, ev, conn = q.get_nowait()
            except queue.Empty:
                return
            out = '{"err":"unknown"}'
            try:
                t0 = time.perf_counter()
                if cmd.startswith('goto '):
                    kw = cmd[5:].strip()
                    ok = goto_deep(panel, kw)
                    QApplication.processEvents()
                    out = json.dumps({'ok': ok, 'ms': round((time.perf_counter() - t0) * 1000, 1),
                                      'top': panel.tabText(panel.currentIndex())},
                                     ensure_ascii=False)
                elif cmd == 'list':
                    out = json.dumps([panel.tabText(i) for i in range(panel.count())],
                                     ensure_ascii=False)
                elif cmd.startswith('cmd '):
                    # cmd <命令表名称>：进程内执行「工具命令表」的一条命令并回输出
                    # 2026-12-16：exe UI 验证用（比 UIA 点按钮快 100 倍，且不依赖桌面）。
                    name = cmd[4:].strip()
                    out = json.dumps(_run_tool_command(name), ensure_ascii=False)
                elif cmd.startswith('walk '):
                    # walk <一级>: 逐个子页切一遍并计时（懒加载构造耗时）
                    top = cmd[5:].strip()
                    res = []
                    for i in range(panel.count()):
                        if top and top not in panel.tabText(i):
                            continue
                        t0 = time.perf_counter()
                        panel.setCurrentIndex(i)
                        QApplication.processEvents()
                        res.append({'tab': panel.tabText(i),
                                    'ms': round((time.perf_counter() - t0) * 1000, 1)})
                    out = json.dumps(res, ensure_ascii=False)
            except Exception as e:  # noqa: BLE001
                out = json.dumps({'err': str(e)[:160]}, ensure_ascii=False)
            try:
                conn.sendall(out.encode('utf-8'))
                conn.close()
            except OSError:
                pass
            ev.set()

    t = QTimer()
    t.timeout.connect(_poll)
    t.start(50)
    _DEBUG_KEEP.append(t)


def _run_tool_command(name, timeout=120):
    """在进程内跑「工具命令表」的一条命令，返回 {ok, rc, out}（调试通道用）。"""
    try:
        from ui.gui import tool_commands as tc
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "err": "tool_commands 不可用: %s" % e}
    cmds, _srcs = tc.load_commands()
    hit = None
    for c in cmds:
        if str(c.get("name", "")).strip() == name:
            hit = c
            break
    if hit is None:
        return {"ok": False, "err": "命令表里没有「%s」" % name}
    ph = tc.placeholders()
    argv = tc.build_argv(hit, ph)
    cwd = tc.expand(str(hit.get("cwd") or ""), ph)
    if cwd and not os.path.isdir(cwd):
        cwd = ph.get("{repo}") or ""
    import subprocess
    try:
        p = subprocess.run(argv, cwd=cwd or None, capture_output=True, timeout=timeout,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "err": str(e)[:200], "argv": argv, "cwd": cwd}
    body = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
    return {"ok": p.returncode == 0, "rc": p.returncode, "argv": argv, "cwd": cwd,
            "out": body[-2000:]}


def goto_deep(root: QTabWidget, keyword: str) -> bool:
    """在（可能多级的）标签树里跳到标题含 keyword 的页，逐级 setCurrentIndex。"""
    if root is None:
        return False
    for i in range(root.count()):
        if keyword in root.tabText(i):
            root.setCurrentIndex(i)
            return True
        w = root.widget(i)
        if isinstance(w, QTabWidget) and goto_deep(w, keyword):
            root.setCurrentIndex(i)
            return True
    return False
