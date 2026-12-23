# -*- coding: utf-8 -*-
"""表格数值感知排序项（2026-12-23）。

QTableWidget 默认按字符串排（"9" > "10"、带 %/+/— 更乱）。NumItem 解析文本里的数字
（支持 +/-、百分号、千分位、亿/万）按数值比较；无值（—/空/无K线）恒排最后。
"""
from __future__ import annotations
from PyQt5.QtWidgets import QTableWidgetItem


def _num(s):
    t = str(s or "").strip().replace(",", "").replace("%", "").replace("+", "")
    if t in ("", "—", "-", "--", "无K线"):
        return None
    mult = 1.0
    if t.endswith("亿"):
        mult, t = 1e8, t[:-1]
    elif t.endswith("万"):
        mult, t = 1e4, t[:-1]
    try:
        return float(t) * mult
    except ValueError:
        return None


class NumItem(QTableWidgetItem):
    def __lt__(self, other):
        a = _num(self.text())
        b = _num(other.text()) if other is not None else None
        if a is not None and b is not None:
            return a < b
        if a is not None:
            return False      # 有值排在无值之后（降序时有值在前）
        if b is not None:
            return True
        return str(self.text()) < str(other.text() if other is not None else "")


def enable_sort(table, default_col=None, desc=True):
    """开启点表头排序（数值列按数值，不按字符串）。"""
    try:
        table.setSortingEnabled(True)
        hh = table.horizontalHeader()
        hh.setSortIndicatorShown(True)
        if default_col is not None:
            from PyQt5.QtCore import Qt
            table.sortItems(default_col, Qt.DescendingOrder if desc else Qt.AscendingOrder)
    except Exception:  # noqa: BLE001
        pass


def begin_fill(table):
    """填表前调用：暂时关闭排序，返回的 done() 负责恢复原列排序。

    QTableWidget 在 sortingEnabled=True 时逐格 setItem 会边填边挪行，导致行内数据错位；
    必须先关排序填完再 sortItems 恢复。
    """
    hh = table.horizontalHeader()
    was = bool(table.isSortingEnabled())
    col = hh.sortIndicatorSection()
    order = hh.sortIndicatorOrder()
    table.setSortingEnabled(False)

    def done():
        if was:
            table.setSortingEnabled(True)
            if 0 <= col < table.columnCount():
                table.sortItems(col, order)
    return done


def autosize_columns(table, min_w=90, pad=26, max_w=460, font_px=15):
    """按表头字数 + 内容长度自适应列宽（2026-12-23 用户口径：峰值合格率/最大回撤等别截断）。

    15px 字体下每个汉字约 15px、ASCII 约 8px；取表头与内容最大宽度，设合理上下限，
    并把表头设为 Interactive（可左右拖动），横向可滚动。
    """
    from PyQt5.QtWidgets import QHeaderView
    from PyQt5.QtCore import Qt
    try:
        hh = table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setMinimumSectionSize(60)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        ncol = table.columnCount()
        for c in range(ncol):
            hw = table.horizontalHeaderItem(c)
            title = str(hw.text() if hw else "")
            # 估算：中文按 font_px，ASCII 按 0.58*font_px
            tw = sum(font_px if ord(ch) > 127 else font_px * 0.58 for ch in title)
            cw = tw
            for r in range(min(table.rowCount(), 200)):
                it = table.item(r, c)
                if it is None:
                    continue
                txt = str(it.text() or "").split("\n")[0]
                w = sum(font_px if ord(ch) > 127 else font_px * 0.58 for ch in txt)
                if w > cw:
                    cw = w
            table.setColumnWidth(c, int(max(min_w, min(max_w, cw + pad))))
    except Exception:  # noqa: BLE001
        pass
