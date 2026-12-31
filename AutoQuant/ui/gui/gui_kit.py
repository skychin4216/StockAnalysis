# -*- coding: utf-8 -*-
"""exe 端「统一 UI 构件」—— 镜像 APK 的 QuantUiKit（strategy/trade/ui/QuantUiKit.kt）。

目的：
- APK 把所有「标题行 / 卡片 / 横滑表 / 按钮 / 状态徽标 / 折叠区 / 控制条 / 搜索框」收敛到
  QuantUiKit 一个类，深/浅两套调色板，业务只依赖它不硬编码颜色；
- exe（PyQt5）此前每个 tab 各写一套 setStyleSheet / QColor，配色漂移、改一边忘一边。
- 本模块把同套构件搬成 PyQt 版，业务 tab 全部从这里取构件，保证两端视觉一致。

调色板严格对齐 QuantUiKit：
- DARK  （雷达/高息/因子/指标/统计 用）：bg#0E1116 card#141A24 headerBg#3B5B92 cellBg#171E28
           title#FF8A50 text#E0E0E0 subText#8A8F98 accent#64B5F6 up#FF8A80 down#64B5F6
           ok#69F0AE warn#FFD54F bad#E57373 tip#6E7683
- LIGHT （三周期/选股/持仓/信号/策略 用）：bg#F5F6FA card#FFFFFF headerBg#3B5B92 cellBg#FFFFFF
           title#1A1A2E text#37474F subText#999999 accent#1976D2 up#D32F2F down#1976D2
           ok#2E7D32 warn#EF6C00 bad#C62828 tip#999999

A 股盘面习惯：红涨蓝跌（up=红 down=蓝），与 APK 一致。
"""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)


class Palette:
    """深/浅两套调色板（value 全为 hex 字符串，业务侧用 c() 取 QColor）。"""

    def __init__(self, **kw):
        self.dark = kw.get("dark", False)
        for k, v in kw.items():
            setattr(self, k, v)

    def c(self, name: str) -> QColor:
        return QColor(getattr(self, name, "#000000"))

    def hex(self, name: str) -> str:
        return getattr(self, name, "#000000")


DARK = Palette(
    dark=True, bg="#0E1116", card="#141A24", headerBg="#3B5B92", cellBg="#171E28",
    title="#FF8A50", text="#E0E0E0", subText="#8A8F98", accent="#64B5F6",
    up="#FF5252", down="#69F0AE", ok="#69F0AE", warn="#FFD54F", bad="#E57373",
    tip="#6E7683",
)

LIGHT = Palette(
    dark=False, bg="#F5F6FA", card="#FFFFFF", headerBg="#3B5B92", cellBg="#FFFFFF",
    title="#1A1A2E", text="#37474F", subText="#999999", accent="#1976D2",
    up="#D32F2F", down="#1976D2", ok="#2E7D32", warn="#EF6C00", bad="#C62828",
    tip="#999999",
)


def c(hex_or_color) -> QColor:
    """任意 hex -> QColor。"""
    if isinstance(hex_or_color, QColor):
        return hex_or_color
    return QColor(hex_or_color)


# ══════════════════ 卡片 / 分隔线 ════════════════

def card(parent=None, title: str = None, p: Palette = DARK) -> QFrame:
    """圆角卡片（深色页用 #141A24，浅色页用白底）。可选标题行。"""
    fr = QFrame(parent)
    fr.setStyleSheet(
        "QFrame{background:%s; border:1px solid %s; border-radius:10px;}"
        % (p.card, "#232B36" if p.dark else "#DDDDDD"))
    lay = QVBoxLayout(fr)
    lay.setContentsMargins(10, 8, 10, 8)
    lay.setSpacing(4)
    if title:
        lay.addWidget(title_row(title, p=p))
    fr._body = lay
    return fr


def divider(parent=None, p: Palette = DARK) -> QFrame:
    line = QFrame(parent)
    line.setFrameShape(QFrame.HLine)
    line.setStyleSheet("color:%s;" % ("#232B36" if p.dark else "#DDDDDD"))
    return line


# ══════════════════ 标题行 ════════════════

def title_row(title: str, subtitle: str = None, trailing: str = None,
              trailing_cb=None, p: Palette = DARK, size: int = 13) -> QWidget:
    """`标题   副标题 ............ 尾部动作`。"""
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 4, 0, 2)
    t = QLabel(title)
    t.setStyleSheet("font-weight:bold; font-size:%dpx; color:%s;" % (size, p.title))
    h.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setStyleSheet("font-size:15px; color:%s;" % p.subText)
        h.addWidget(s)
    else:
        h.addStretch(1)
    if trailing:
        tr = QLabel(trailing)
        tr.setStyleSheet("font-size:15px; color:%s;" % p.accent)
        if trailing_cb:
            tr.setCursor(Qt.PointingHandCursor)
            tr.mousePressEvent = lambda _e, cb=trailing_cb: cb()
        h.addWidget(tr)
    else:
        h.addStretch(1)
    return row


# ══════════════════ 文字 / 键值 / 徽标 ════════════════

def note(text: str, p: Palette = DARK, color_hex: str = None, size: int = 11) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet("font-size:%dpx; color:%s;" % (size, color_hex or p.subText))
    return lab


def kv_row(label: str, value: str, p: Palette = DARK, value_color: str = None,
          size: int = 11) -> QWidget:
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 1, 0, 1)
    l = QLabel(label)
    l.setStyleSheet("font-size:%dpx; color:%s;" % (size, p.subText))
    h.addWidget(l, 0)
    h.addStretch(1)
    v = QLabel(value)
    v.setStyleSheet("font-size:%dpx; font-weight:bold; color:%s;"
                   % (size, value_color or p.text))
    h.addWidget(v, 0)
    return row


def chip(text: str, ok: bool, p: Palette = DARK) -> QLabel:
    lab = QLabel(text)
    lab.setAlignment(Qt.AlignCenter)
    if p.dark:
        bg = "#1D3A2A" if ok else "#3A1D1D"
        fg = p.ok if ok else p.bad
    else:
        bg = "#E8F5E9" if ok else "#FDECEA"
        fg = p.text
    lab.setStyleSheet("font-size:15px; color:%s; background:%s; border-radius:6px;"
                      "padding:2px 8px;" % (fg, bg))
    return lab


# ══════════════════ 按钮 ════════════════

def button(text: str, color_hex: str, p: Palette = DARK, weight: int = 0) -> QPushButton:
    """小尺寸彩底白字按钮（高 ~24px，贴合 APK QuantUiKit.button）。"""
    b = QPushButton(text)
    b.setStyleSheet(
        "QPushButton{background:%s; color:#FFFFFF; border:none; border-radius:6px;"
        "font-size:15px; padding:4px 12px;}"
        "QPushButton:hover{background:%s;}"
        "QPushButton:disabled{background:#333333; color:#777777;}"
        % (color_hex, _lighten(color_hex)))
    b.setMinimumWidth(0)
    b.setMaximumHeight(26)
    return b


def _lighten(hex_str: str, amt: int = 24) -> str:
    col = c(hex_str)
    return "#%02X%02X%02X" % (
        min(255, col.red() + amt), min(255, col.green() + amt), min(255, col.blue() + amt))


# ══════════════════ 横滑表 ════════════════

def table(headers, widths, p: Palette = DARK, parent=None, tip: str = None) -> (QWidget, QTableWidget):
    """返回 (容器 QWidget(含横滑), QTableWidget)。列宽由 widths 指定（px）。"""
    QHeaderView = __import__("PyQt5.QtWidgets", fromlist=["QHeaderView"]).QHeaderView
    host = QWidget(parent)
    v = QVBoxLayout(host)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    if tip:
        v.addWidget(note(tip, p=p, size=10))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    scroll.setStyleSheet("QScrollArea{border:none; background:transparent;}")
    table = QTableWidget(0, len(headers), scroll)
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.verticalHeader().setVisible(False)
    table.setShowGrid(False)
    table.setStyleSheet(_table_style(p))
    hh = table.horizontalHeader()
    hh.setSectionResizeMode(QHeaderView.ResizeToContents)
    table.setMinimumWidth(sum(widths) + 20)
    scroll.setWidget(table)
    v.addWidget(scroll, 1)
    return host, table


def _table_style(p: Palette) -> str:
    return (
        "QTableWidget{background:%s; gridline-color:%s; border:none;}"
        "QHeaderView::section{background:%s; color:#FFFFFF; font-weight:bold;"
        "font-size:15px; padding:5px 4px; border:none; border-right:1px solid #3A4654;}"
        "QHeaderView::handle{background:#3A4654; width:5px;}"
        "QTableWidget::item{color:%s; font-size:15px; padding:4px;}"
        % (p.card, "#232B36" if p.dark else "#DDDDDD", p.headerBg, p.text))


def fill_table(table: QTableWidget, rows, widths, p: Palette = DARK,
               color_of=None, bold_first: bool = True, align_of=None,
               sortable: bool = False):
    """rows: list[list[str]]。color_of(col, val)->hex 可选；align_of(col)->Qt.Alignment。

    2026-12-31：默认列分隔线可拖动（原 ResizeToContents 覆盖 setColumnWidth 导致无法拖动），
    单元格用 NumItem 数值感知；sortable=True 时开点表头排序，填表期间关排序防行错位。
    """
    QHeaderView = __import__("PyQt5.QtWidgets", fromlist=["QHeaderView"]).QHeaderView
    try:
        from ui.gui.sort_item import NumItem, begin_fill, enable_sort
        done = begin_fill(table) if sortable else (lambda: None)
        ItemCls = NumItem
    except Exception:  # noqa: BLE001
        done = lambda: None
        ItemCls = QTableWidgetItem
    table.setRowCount(len(rows))
    table.setColumnCount(max(len(widths), 1))
    for r, vals in enumerate(rows):
        for ci, val in enumerate(vals):
            item = ItemCls(str(val))
            item.setTextAlignment((align_of(ci) if align_of else Qt.AlignCenter))
            if bold_first and ci == 0:
                item.setForeground(c(p.text))
                try:
                    item.setFont(_bold_font())
                except Exception:  # noqa: BLE001
                    pass
            col = color_of(ci, str(val)) if color_of else None
            if col:
                item.setForeground(c(col))
            table.setItem(r, ci, item)
    hh = table.horizontalHeader()
    for i in range(table.columnCount()):
        hh.setSectionResizeMode(QHeaderView.Interactive)
    for i, w in enumerate(widths):
        table.setColumnWidth(i, w)
    table.resizeRowsToContents()
    done()
    if sortable:
        enable_sort(table)


_BOLD = None


def _bold_font():
    global _BOLD
    if _BOLD is None:
        from PyQt5.QtGui import QFont
        _BOLD = QFont()
        _BOLD.setBold(True)
    return _BOLD


# ══════════════════ 折叠区块 ════════════════

def collapsible(title: str, p: Palette = DARK, expanded: bool = False):
    """可折叠区。返回 (holder QWidget, body QWidget)。点标题切换（不加 ▶/▼ 三角，APK 同款）。"""
    holder = QWidget()
    v = QVBoxLayout(holder)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    hdr = title_row(title, p=p, size=12)
    hdr.setCursor(Qt.PointingHandCursor)
    body = QWidget()
    bv = QVBoxLayout(body)
    bv.setContentsMargins(2, 0, 2, 4)
    bv.setSpacing(4)
    body.setVisible(expanded)
    v.addWidget(hdr)
    v.addWidget(body)

    def toggle():
        body.setVisible(not body.isVisible())

    hdr.mousePressEvent = lambda _e: toggle()
    return holder, body


# ══════════════════ 控制条 / 搜索框 ════════════════

# ── 全局「仅主板」唯一状态源（2026-11-12，对齐 APK QuantWorkbenchState）──
# 雷达 TOP10 / 抄底 / ETF / 高息 / 指标 / 因子 以及工作台的所有「仅主板」开关
# 全部读写这里：任一切换广播给所有已建页面，避免各页各自记一份状态。
_MAIN_BOARD_ONLY = True
_MAIN_BOARD_LISTENERS = []


def main_board_only() -> bool:
    return _MAIN_BOARD_ONLY


def set_main_board_only(v: bool):
    global _MAIN_BOARD_ONLY
    v = bool(v)
    if v == _MAIN_BOARD_ONLY:
        return
    _MAIN_BOARD_ONLY = v
    for cb in list(_MAIN_BOARD_LISTENERS):
        try:
            cb(v)
        except Exception:  # noqa: BLE001
            pass


def observe_main_board(cb):
    _MAIN_BOARD_LISTENERS.append(cb)
    return lambda: _MAIN_BOARD_LISTENERS.remove(cb) if cb in _MAIN_BOARD_LISTENERS else None


def control_bar(only_main: bool = True, date_text: str = "",
                refresh_cb=None, p: Palette = DARK):
    """行1 公共控制条：仅主板 Switch + 日期 + 刷新按钮（对齐 APK QuantUiKit.topBar）。"""
    import datetime
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 6)
    sw = QCheckBox("仅主板")
    sw.setChecked(main_board_only())
    sw.setStyleSheet("font-size:15px; color:%s;" % p.subText)
    sw.stateChanged.connect(lambda _s: set_main_board_only(sw.isChecked()))
    observe_main_board(lambda v: sw.setChecked(v) if sw.isChecked() != v else None)
    h.addWidget(sw)
    date_lbl = QLabel(date_text or datetime.date.today().isoformat())
    date_lbl.setStyleSheet("font-size:15px; color:%s; padding-left:8px;" % p.subText)
    h.addWidget(date_lbl)
    h.addStretch(1)
    btn = button("刷新", "#1565C0", p=p)
    if refresh_cb:
        btn.clicked.connect(refresh_cb)
    h.addWidget(btn)
    return row, sw, date_lbl, btn


def radar_top_bar(p: Palette = DARK, date_text: str = "", only_main: bool = True,
                   pos120: bool = False, search_submit=None, search_text_cb=None,
                   refresh_cb=None):
    """雷达子页第一行（APK §9 统一模板）：时间(日期) | 仅主板 | pos120 | 搜索 | 刷新。

    返回 (container, date_label, only_main_cb, pos120_cb, search_row, search_et,
           search_toggle, refresh_btn) —— 业务侧用回调接自己的过滤/刷新逻辑。
    pos120 打开 = 只保留 pos120<0.5（剔除高位票）。搜索行默认隐藏，点「搜索」toggle。
    """
    import datetime
    container = QWidget()
    v = QVBoxLayout(container)
    v.setContentsMargins(0, 0,0, 0)
    v.setSpacing(4)

    r1 = QWidget()
    h = QHBoxLayout(r1)
    h.setContentsMargins(0, 0, 0, 0)
    date = QLabel(date_text or datetime.date.today().isoformat())
    date.setStyleSheet("font-size:15px; color:%s; padding-right:8px;" % p.subText)
    h.addWidget(date)
    # 2026-11-08 用户口径：与 APK 的胶囊开关同款 —— 文案直接写「开/关」，点一次翻转。
    # 仍是 QCheckBox，业务侧 om.isChecked() / p120.isChecked() 不用改。
    _om0 = main_board_only()
    om = QCheckBox("仅主板 开" if _om0 else "仅主板 关")
    om.setChecked(_om0)
    om.setStyleSheet("font-size:15px; color:%s;" % p.subText)
    om.stateChanged.connect(
        lambda _s: om.setText("仅主板 开" if om.isChecked() else "仅主板 关"))
    # 2026-11-12：仅主板全局唯一状态（pos120 保持本页独立，不动）
    om.stateChanged.connect(lambda _s: set_main_board_only(om.isChecked()))
    observe_main_board(lambda v: om.setChecked(v) if om.isChecked() != v else None)
    h.addWidget(om)
    p120 = QCheckBox("pos120 开" if pos120 else "pos120 关")
    p120.setChecked(pos120)
    p120.setToolTip("只保留 pos120 < 0.5（剔除高位票）")
    p120.setStyleSheet("font-size:15px; color:%s;" % p.subText)
    p120.stateChanged.connect(
        lambda _s: p120.setText("pos120 开" if p120.isChecked() else "pos120 关"))
    h.addWidget(p120)
    h.addStretch(1)
    sr, et = search_bar(p=p, submit_cb=search_submit, text_cb=search_text_cb)
    sr.setVisible(False)
    search_toggle = QLabel("搜索")
    search_toggle.setStyleSheet("font-size:15px; color:%s; padding:2px 8px;" % p.accent)
    search_toggle.setCursor(Qt.PointingHandCursor)
    search_toggle.mousePressEvent = lambda _e: sr.setVisible(not sr.isVisible())
    h.addWidget(search_toggle)
    refresh = button("刷新", "#1565C0", p=p)
    if refresh_cb:
        refresh.clicked.connect(refresh_cb)
    h.addWidget(refresh)
    v.addWidget(r1)
    v.addWidget(sr)
    return container, date, om, p120, sr, et, search_toggle, refresh


def apk_pool_bar(p: Palette = DARK, ambush_cb=None, toggles=None, extras=None,
                 only_main: bool = True, pos120: bool = False,
                 search_submit=None, search_text_cb=None):
    """APK 备选池/雷达五页统一控制条（单行，2026-12-27）。

    顺序严格对齐 APK：埋伏 | 持仓成分 | 仅主板 开/关 | pos120 开/关 | ... | 搜索
    「重算/刷新」移入各页标题/状态行，不再占控制条。
    返回 (container, om, p120, search_toggle, search_row, search_et, boxes, ambush_btn)。
    """
    container = QWidget()
    v = QVBoxLayout(container)
    v.setContentsMargins(0, 0, 0, 4)
    v.setSpacing(3)
    r1 = QWidget()
    h = QHBoxLayout(r1)
    h.setContentsMargins(0, 0, 0, 0)

    if ambush_cb is None:
        def _default_ambush(_checked=False):
            from PyQt5.QtWidgets import QApplication
            for w in QApplication.topLevelWidgets():
                cb = getattr(w, "_goto_ambush_global", None)
                if callable(cb):
                    cb()
                    return
        ambush_cb = _default_ambush
    ambush_btn = QPushButton("🎯 埋伏")
    ambush_btn.setObjectName("ambush_entry_btn")
    ambush_btn.setToolTip("强共振埋伏扫描（与 APK 备选池/雷达/扫描/龙头/板块 埋伏同功能）")
    ambush_btn.setStyleSheet(
        "background:#6A1B9A;color:#fff;font-size:15px;padding:4px 10px;border-radius:6px;")
    ambush_btn.clicked.connect(lambda _=False: ambush_cb())
    h.addWidget(ambush_btn)

    boxes = {}
    for label, checked, slot in (toggles or []):
        cb = QCheckBox(label)
        cb.setChecked(checked)
        cb.setStyleSheet("font-size:15px; color:%s;" % p.subText)
        if slot:
            cb.stateChanged.connect(slot)
        h.addWidget(cb)
        boxes[label] = cb

    om0 = main_board_only() if only_main else False
    om = QCheckBox("仅主板 开" if om0 else "仅主板 关")
    om.setChecked(om0)
    om.setStyleSheet("font-size:15px; color:%s;" % p.subText)
    om.stateChanged.connect(lambda _s: om.setText("仅主板 开" if om.isChecked() else "仅主板 关"))
    # 仅主板全局唯一状态（与 APK 开关同步）
    om.stateChanged.connect(lambda _s: set_main_board_only(om.isChecked()))
    observe_main_board(lambda val: om.setChecked(val) if om.isChecked() != val else None)
    h.addWidget(om)

    p120 = QCheckBox("pos120 开" if pos120 else "pos120 关")
    p120.setChecked(pos120)
    p120.setToolTip("只保留 pos120 < 0.5（剔除高位票）")
    p120.setStyleSheet("font-size:15px; color:%s;" % p.subText)
    p120.stateChanged.connect(lambda _s: p120.setText("pos120 开" if p120.isChecked() else "pos120 关"))
    h.addWidget(p120)

    for w in (extras or []):
        h.addWidget(w)
    h.addStretch(1)

    sr, et = search_bar(p=p, submit_cb=search_submit, text_cb=search_text_cb)
    sr.setVisible(False)
    search_toggle = QLabel("搜索")
    search_toggle.setStyleSheet("font-size:15px; color:%s; padding:2px 8px;" % p.accent)
    search_toggle.setCursor(Qt.PointingHandCursor)
    search_toggle.mousePressEvent = lambda _e: sr.setVisible(not sr.isVisible())
    h.addWidget(search_toggle)
    v.addWidget(r1)
    v.addWidget(sr)
    return container, om, p120, search_toggle, sr, et, boxes, ambush_btn


def radar_tab_row(p: Palette = DARK, toggles=None, extras=None):
    """雷达子页第二行（APK §9 统一模板）：持仓成分 | 可以埋伏 (+ 页专属 extras)。

    toggles: list[(label, checked, slot)]；extras: list[QWidget]。
    返回 (row_widget, {label: QCheckBox})，业务侧可后续读取状态。
    """
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0,0, 4)
    boxes = {}
    for label, checked, slot in (toggles or []):
        cb = QCheckBox(label)
        cb.setChecked(checked)
        cb.setStyleSheet("font-size:15px; color:%s;" % p.subText)
        if slot:
            cb.stateChanged.connect(slot)
        h.addWidget(cb)
        boxes[label] = cb
    h.addStretch(1)
    for w in (extras or []):
        h.addWidget(w)
    return row, boxes


def search_bar(p: Palette = DARK, submit_cb=None, text_cb=None,
               label: str = "输入股票代码/名称") -> (QWidget, QLineEdit):
    """统一搜索行：标签 + 输入框 + 🔍 按钮（默认隐藏，业务侧 toggle 显隐）。"""
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 6)
    lab = QLabel(label)
    lab.setStyleSheet("font-size:15px; color:#90A4AE;")
    h.addWidget(lab)
    et = QLineEdit()
    et.setStyleSheet(
        "QLineEdit{background:#1B2430; color:#E0E0E0; border:1px solid #2A3645;"
        "border-radius:4px; padding:5px 8px; font-size:15px;}")
    et.setPlaceholderText("代码/名称 · 输入即筛选")
    h.addWidget(et, 1)
    btn = QLabel("🔍")
    btn.setAlignment(Qt.AlignCenter)
    btn.setStyleSheet("font-size:15px; color:#FFFFFF; background:#1565C0;"
                      "padding:6px 12px; border-radius:4px;")
    btn.setCursor(Qt.PointingHandCursor)
    h.addWidget(btn)
    if submit_cb:
        btn.mousePressEvent = lambda _e, cb=submit_cb, e=et: cb(e.text().strip())
        et.returnPressed.connect(lambda: submit_cb(et.text().strip()))
    if text_cb:
        et.textChanged.connect(lambda t: text_cb(t.strip()))
    return row, et
