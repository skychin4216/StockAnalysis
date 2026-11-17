# -*- coding: utf-8 -*-
"""共振埋伏（2026-11-17）——APK「雷达 → 共振埋伏」页的 PC 镜像。

对齐 APK ResonanceAmbushKit（单一事实源 = smalltools/_resonance_ambush.py）：
1. 强共振区：读 data/_resonance_ambush.json 的 groups（当日 ≥3 买共振且无卖），
   表头「名称/代码/涨幅/共振/现价/信号日」可点列排序（同 APK buildPanel）。
2. 观察中区：读 watching（自选/持仓里当日无共振的票），与强共振区分开。
3. 「重算」调 _resonance_ambush.scan_and_save()；点行进个股 K 线（技术指标页共振圈与 APK 同源）。

只展示+排序，不重写算法；共振判定全在 smalltools/_resonance_ambush.py（与 APK 同口径）。
"""
from __future__ import annotations

import json
import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from autoquant.gui.gui_kit import DARK, radar_top_bar

_SMALLTOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

# 与 APK ResonanceAmbushKit.SortKey 对齐（列 → 取数键）
_HEADER = ["名称", "代码", "涨幅", "共振", "现价", "信号日"]
_COL_KEY = ["name", "code", "signal_gain_pct", "buy_count", "price", "signal_date"]


def _data_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data"))


class ResonanceAmbushTab(QWidget):
    """共振埋伏：强共振表（可排序）+ 观察中区。"""

    def __init__(self, root_getter=None, parent=None):
        super().__init__(parent)
        self._root_getter = root_getter
        self._query = ""
        self._sort_col = 3      # 默认按共振数降序
        self._sort_desc = True
        self._build_ui()
        self.reload()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        (bar, self.date_lbl, self.om_cb, self.p120_cb, self.search_row,
         self.search_et, _, self.radar_refresh) = radar_top_bar(
            p=DARK, refresh_cb=lambda _=False: self.reload(),
            search_submit=self._on_search, search_text_cb=self._on_search)
        lay.addWidget(bar)

        top = QHBoxLayout()
        title = QLabel("🔥 共振埋伏 · 只看当天：≥3 指标共振买 + 无卖共振")
        title.setStyleSheet("font-weight:bold; font-size:13px; color:#FFB74D;")
        top.addWidget(title)
        top.addStretch(1)
        self.btn_rank = QPushButton("重算")
        self.btn_rank.setToolTip("跑 smalltools/_resonance_ambush.py 重扫并落盘 data/_resonance_ambush.json")
        self.btn_rank.clicked.connect(self.rebuild)
        top.addWidget(self.btn_rank)
        lay.addLayout(top)

        self.status = QLabel("")
        self.status.setStyleSheet("color:#90A4AE; font-size:11px;")
        lay.addWidget(self.status)

        self.table = QTableWidget(0, len(_HEADER))
        self.table.setHorizontalHeaderLabels(_HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.sectionClicked.connect(self._on_sort)
        self.table.doubleClicked.connect(self._on_open)
        lay.addWidget(self.table, 3)

        self.watch_lbl = QLabel("👀 观察中（自选/持仓 · 当日无≥3买共振）")
        self.watch_lbl.setStyleSheet("color:#90A4AE; font-size:11px; font-weight:bold;")
        lay.addWidget(self.watch_lbl)
        self.watch_table = QTableWidget(0, len(_HEADER))
        self.watch_table.setHorizontalHeaderLabels(_HEADER)
        self.watch_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.watch_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.watch_table.verticalHeader().setVisible(False)
        wh = self.watch_table.horizontalHeader()
        wh.setSectionResizeMode(QHeaderView.ResizeToContents)
        wh.setSectionResizeMode(0, QHeaderView.Stretch)
        self.watch_table.doubleClicked.connect(self._on_open_watch)
        lay.addWidget(self.watch_table, 2)

        self.note = QLabel("与 APK「雷达 → 共振埋伏」同一算法：smalltools/_resonance_ambush.py；详情页指标图共振圈同源。")
        self.note.setStyleSheet("color:#78909C; font-size:10px;")
        lay.addWidget(self.note)

    def _on_search(self, q=None):
        self._query = (q or "").strip()
        self.reload()

    def _on_sort(self, col):
        if not (0 <= col < len(_HEADER)):
            return
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col, self._sort_desc = col, True
        self.reload()

    def _fill_table(self, table, rows):
        key = _COL_KEY[self._sort_col]
        def sort_val(r):
            v = r.get(key, "")
            if key in ("signal_gain_pct", "buy_count", "price"):
                try:
                    return float(v or 0)
                except (TypeError, ValueError):
                    return 0.0
            return str(v or "")
        rows = sorted(rows, key=sort_val, reverse=self._sort_desc)
        table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            bc = r.get("buy_count", 0)
            vals = [
                r.get("name", ""), r.get("code", ""),
                "%+.2f%%" % float(r.get("signal_gain_pct") or 0),
                ("🔥%d" % bc) if bc else "—",
                ("%.2f" % float(r.get("price"))) if r.get("price") else "—",
                str(r.get("signal_date") or "")[-5:],
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c == 2:
                    item.setForeground(QColor("#69F0AE") if float(r.get("signal_gain_pct") or 0) <= 0 else QColor("#FFB74D"))
                elif c == 3 and bc:
                    item.setForeground(QColor("#FF5252") if bc >= 4 else QColor("#FF8A65"))
                elif c == 5:
                    item.setToolTip(str(r.get("bench") or ""))
                    item.setForeground(QColor("#78909C"))
                table.setItem(i, c, item)

    def reload(self):
        path = os.path.join(_data_dir(), "_resonance_ambush.json")
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.watch_table.setRowCount(0)
            self.status.setText("暂无共振埋伏数据（点「重算」生成 %s）" % path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("读取失败：%s" % e)
            return
        hits = []
        for g in data.get("groups") or []:
            for h in g.get("hits") or []:
                hits.append(h)
        q = self._query
        if q:
            hits = [h for h in hits if q.lower() in (str(h.get("code", "")) + str(h.get("name", ""))).lower()]
        self._fill_table(self.table, hits)
        watching = data.get("watching") or []
        if q:
            watching = [h for h in watching if q.lower() in (str(h.get("code", "")) + str(h.get("name", ""))).lower()]
        self._fill_table(self.watch_table, watching)
        self.date_lbl.setText("更新 %s" % data.get("updated", "—"))
        self.status.setText("扫描 %s 只 · 今日命中 %s 只 · 观察 %s 只"
                            % (data.get("scanned", "—"), data.get("hit_count", len(hits)), len(watching)))

    def _selected_code(self, table, idx):
        row = idx.row()
        if row < 0 or row >= table.rowCount():
            return None
        item = table.item(row, 1)
        return item.text() if item else None

    def _on_open(self, idx):
        code = self._selected_code(self.table, idx)
        if code:
            self._goto_kline(code)

    def _on_open_watch(self, idx):
        code = self._selected_code(self.watch_table, idx)
        if code:
            self._goto_kline(code)

    def _goto_kline(self, code):
        root = self._root_getter() if callable(self._root_getter) else None
        try:
            from autoquant.gui.apk_layout import goto_deep
            if root is not None and goto_deep(root, "指标"):
                self.status.setText("已切到指标页：%s" % code)
                return
        except Exception:  # noqa: BLE001
            pass
        self.status.setText("请到「技术扫描 → 指标」查看 %s 的共振圈" % code)

    def rebuild(self):
        self.status.setText("正在重扫共振埋伏…")
        self.btn_rank.setEnabled(False)
        try:
            import _resonance_ambush  # type: ignore
            _resonance_ambush.scan_and_save()
            self.reload()
        except Exception as e:  # noqa: BLE001
            self.status.setText("重算失败：%s" % e)
        finally:
            self.btn_rank.setEnabled(True)
