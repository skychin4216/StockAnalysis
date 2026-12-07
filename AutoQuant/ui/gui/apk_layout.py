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
from PyQt5.QtWidgets import QTabWidget, QWidget, QVBoxLayout, QLabel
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
    ("对话", [
        ("对话", "AI助手"),
    ]),
    ("远程", [
        ("消息消费", "消息消费"),
        ("守护总控（启动/重启/日志）", "守护"),
    ]),
    ("股票", [
        ("精选股票", "自选/AI精选"),
        ("热门行情", "板块热度"),
        ("热点新闻", "热点新闻"),
    ]),
    # 2026-11-05 用户口径：**完全按 APK 的层级重排**
    #   APK: 我的工作台 / 雷达 / 策略（StrategyFragment 的三个一级 Tab）
    #     我的工作台 → 选股(短线/中线/长线/基金) 持仓 回溯 统计
    #     雷达       → 雷达TOP10 抄底 ETF 高息 因子
    #     策略       → 策略清单（usecase 选股链，分组折叠 + 执行/导出）
    #     技术扫描   → 扫描股票池 / 趋势图 / 指标（2026-11-08「指标」由雷达迁入）
    ("量化选股", [
        ("我的工作台", [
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
                ("刷新", "统计与信号"),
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
            ("强势", "强势"),
            ("因子", "因子"),
        ]),
        ("策略", "策略列表"),
        # 2026-11-08 用户口径：APK「技术扫描」= 扫描股票池 + 趋势图 + 指标
        #   （StrategyFragment Tab3 → TrendChartTabFragment）。
        ("技术扫描", [
            ("扫描股票池 / 趋势图", "股票"),
            ("指标", "指标"),
        ]),
        # 2026-11-05 用户要求：删除「着陆页」—— APK 没有这个页面，默认进「选股」即可。
        # 同时删除「AI 分析」页（AgentTab 已不上屏，个股/板块分析走「对话 → AI助手」）。
    ]),
    # 2026-10-26：自动交易由「我的 → 工具与设置」提升为一级导航，紧邻「量化选股」
    # 2026-10-27：下辖两页 —— 策略层（自动交易）+ 执行层（实盘监控，vnpy 柜台）
    ("自动交易", [
        ("自动交易", "自动交易"),
        ("实盘监控", "实盘监控"),
        # 2026-12-01：QMT 持仓/委托/成交直接进 UI（用户口径：命令全部集成到 exe）。
        ("QMT 持仓/委托/成交", "QMT监控"),
    ]),
    # 2026-12-01：运维命令页 —— K 线维护 / 云同步 / 事件与新闻，
    # 把原来只能在终端敲的 smalltools 命令收进 UI（逻辑仍在脚本里）。
    ("运维", [
        ("运维命令", "运维命令"),
    ]),
    # 「回测结果」「持仓评估」两个独立页已取消：
    #   回测结果 → 老策略引擎回测完成后弹窗（工作台/回测与拟合已覆盖回测）
    #   持仓评估 → 并入「合并持仓 → 评估」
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
    return items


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
