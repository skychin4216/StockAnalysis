# -*- coding: utf-8 -*-
"""exe 全局文本/数字复制能力（单一来源，2026-12-28）。

一处安装到 QApplication：
  · 所有 QLabel（含各页与弹窗内动态创建的）鼠标可选中复制；
  · 所有 QTableWidget / QTreeWidget / QListWidget 支持 Ctrl+C 复制选中区域
    （多格按行 tab 分隔），不动各页已有的双击/右键行为。
"""
from PyQt5.QtCore import QObject, QEvent, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (QApplication, QLabel, QTableView, QTreeView,
                             QListView)


def _selection_text(view):
    if isinstance(view, QTableView):
        sm = view.selectionModel()
        if not sm:
            return ''
        cells = {}
        for idx in sm.selectedIndexes():
            txt = view.model().data(idx, Qt.DisplayRole)
            cells[(idx.row(), idx.column())] = '' if txt is None else str(txt)
        if not cells:
            return ''
        rows = sorted({r for r, _ in cells})
        cols = sorted({c for _, c in cells})
        return '\n'.join('\t'.join(cells.get((r, c), '') for c in cols) for r in rows)
    if isinstance(view, QTreeView):
        sm = view.selectionModel()
        if not sm:
            return ''
        out = []
        for idx in sm.selectedIndexes():
            if not idx.isValid() or not idx.parent().isValid():
                continue
            cols = view.model().columnCount(idx.parent())
            out.append('\t'.join(str(view.model().data(view.model().index(idx.row(), c, idx.parent()), Qt.DisplayRole) or '')
                                 for c in range(cols)))
        return '\n'.join(out)
    if isinstance(view, QListView):
        sm = view.selectionModel()
        if not sm:
            return ''
        return '\n'.join(str(view.model().data(idx, Qt.DisplayRole) or '')
                         for idx in sm.selectedIndexes() if idx.isValid())
    return ''


class _CopyFilter(QObject):
    def eventFilter(self, obj, event):
        t = event.type()
        if t == QEvent.Show and isinstance(obj, QLabel):
            flags = obj.textInteractionFlags()
            if not (flags & Qt.TextSelectableByMouse):
                obj.setTextInteractionFlags(flags | Qt.TextSelectableByMouse)
        elif t == QEvent.KeyPress and isinstance(obj, (QTableView, QTreeView, QListView)):
            if event.matches(QKeySequence.Copy):
                txt = _selection_text(obj)
                if txt:
                    QApplication.clipboard().setText(txt)
                    return True
        return super().eventFilter(obj, event)


def install_global_copy(app):
    """给整个 exe 装一次全局复制支持（幂等）。"""
    if getattr(app, '_sa_copy_filter', None) is not None:
        return
    flt = _CopyFilter(app)
    app.installEventFilter(flt)
    app._sa_copy_filter = flt
