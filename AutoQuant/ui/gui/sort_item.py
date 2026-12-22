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
