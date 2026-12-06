# -*- coding: utf-8 -*-
"""强势票启动（PC · 雷达内页，镜像 APK 埋伏面板的「强势」列）

算法单一事实源 = `smalltools/bt/pattern/strong_pattern.py`（与 APK `LimitLeaderRank.patternScore` 同式）。
本页只做展示：

    首板（今日首板，强分≥40）/ 回踩（断板 1~3 日守 MA5，强分+35≥55）/ 2~4 连板
    → 强分 = 8 特征朴素贝叶斯（一字/量比/250日位置/前60日涨幅/振幅/连跌/均线/MA20斜率）
    → 列 D+1~D+5 = 相对最后涨停日收盘的最高/最低涨幅

研究结论见 docs/选股思路/03_技术形态与量价/强势票启动特征_2008-2026.md：
2020-2026 校验 强分≥40 → 强票率 4.6%（基率 2.1%）、20 日 +6.5%；≥55 → 7.7% / +9.7%。
"""
import os
import sys

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SMALL = os.path.join(ROOT, "..", "smalltools")
if SMALL not in sys.path:
    sys.path.insert(0, SMALL)

COLS = ["名称", "代码", "阶段", "强分", "10日板", "连板", "回撤%", "信号日", "现价", "信号价",
        "D+1", "D+2", "D+3", "D+4", "D+5", "建议"]
WIDTHS = [96, 78, 64, 46, 56, 44, 60, 84, 68, 68, 72, 72, 72, 72, 72, 260]
UP = QColor(229, 77, 66)
DOWN = QColor(45, 178, 76)
MUTED = QColor(140, 140, 140)


class _ScanThread(QThread):
    done = pyqtSignal(list, str)

    def __init__(self, only_main=False, parent=None):
        super().__init__(parent)
        self.only_main = only_main

    def run(self):
        try:
            from util import bootstrap as _bootstrap 
            _bootstrap.ensure_path()
            # 2026-12-06：strong_pattern 已随目录重构迁到 smalltools/bt/pattern/，
            # 旧裸 import 在 exe/源码都会 ModuleNotFoundError（GUI 冒烟「量化选股/强势」页报错）。
            try:
                from bt.pattern import strong_pattern as sp
            except ImportError:  # 兜底：直接把 pattern 目录挂到 sys.path 的旧环境
                import strong_pattern as sp
            self.done.emit(sp.scan(only_main=self.only_main), "")
        except Exception as e:  # noqa: BLE001
            self.done.emit([], "%s: %s" % (type(e).__name__, e))


class StrongTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None
        self._rows = []

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(4)

        bar = QHBoxLayout()
        title = QLabel("强势票启动（首板 / 断板回踩 / 连板中继）")
        title.setStyleSheet("color:#FFB74D;font-weight:bold;")
        bar.addWidget(title)
        self.btn_main = QPushButton("仅主板 关")
        self.btn_main.setCheckable(True)
        self.btn_main.setFixedHeight(26)
        self.btn_main.toggled.connect(self._toggle_main)
        bar.addWidget(self.btn_main)
        self.btn = QPushButton("刷新扫描")
        self.btn.setFixedHeight(26)
        self.btn.clicked.connect(self.refresh)
        bar.addWidget(self.btn)
        bar.addStretch(1)
        self.status = QLabel("未扫描")
        self.status.setStyleSheet("color:#90A4AE;")
        bar.addWidget(self.status)
        root.addLayout(bar)

        tip = QLabel("强分=启动前特征分(0~100)：一字首板13%成强票、缩量首板7%、连跌≥5后4.9%、"
                     "断板1~3日守MA5回撤≤15%达7~24%；D+n=相对最后涨停日收盘的最高/最低涨幅")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#78909C;font-size:11px;")
        root.addWidget(tip)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        for i, w in enumerate(WIDTHS):
            self.table.setColumnWidth(i, w)
        self.table.cellDoubleClicked.connect(self._open_kline)
        root.addWidget(self.table, 1)

    def _toggle_main(self, on):
        self.btn_main.setText("仅主板 %s" % ("开" if on else "关"))

    def refresh(self):
        if self._thread is not None and self._thread.isRunning():
            return
        self.btn.setEnabled(False)
        self.status.setText("扫描中…（首次要读 kline_store，约 10~30s）")
        self._thread = _ScanThread(self.btn_main.isChecked(), self)
        self._thread.done.connect(self._on_done)
        self._thread.start()

    def _on_done(self, rows, err):
        self.btn.setEnabled(True)
        if err:
            self.status.setText("扫描失败：%s" % err)
            return
        self._rows = rows
        self._fill(rows)
        n_first = sum(1 for r in rows if r["stage"] == "首板")
        n_pull = sum(1 for r in rows if r["stage"] == "回踩")
        self.status.setText("候选 %d 只（首板 %d / 回踩 %d / 连板 %d）· %s"
                            % (len(rows), n_first, n_pull, len(rows) - n_first - n_pull,
                               rows[0]["signalDate"] if rows else "-"))

    def _fill(self, rows):
        t = self.table
        t.setRowCount(0)
        for r in rows:
            i = t.rowCount()
            t.insertRow(i)
            vals = [r["name"], r["code"], r["stage"], str(r["prob"]), str(r["board10"]),
                    str(r["streak"]), "%+.1f" % r["dd"], r["signalDate"],
                    "%.2f" % r["price"], "%.2f" % r["signalPrice"] if r["signalPrice"] else "—"]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c >= 3:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 2:
                    it.setForeground(QColor(255, 183, 77) if r["stage"] != "连板" else QColor(239, 83, 80))
                if c == 3:
                    it.setForeground(UP if r["prob"] >= 70 else QColor(255, 183, 77) if r["prob"] >= 55 else MUTED)
                t.setItem(i, c, it)
            for k in range(5):
                rg = r["dn"][k] if k < len(r["dn"]) else None
                txt = "—" if not rg else "%+.1f/%+.1f" % (rg[0], rg[1])
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if rg:
                    it.setForeground(UP if rg[0] > 0 else DOWN)
                t.setItem(i, 10 + k, it)
            t.setItem(i, 15, QTableWidgetItem(r["advice"]))
        if rows:
            t.sortItems(3, Qt.DescendingOrder)

    def _open_kline(self, row, _col):
        if row < 0 or row >= len(self._rows):
            return
        r = self._rows[row]
        try:
            from ui.gui.stock_tab import KlineDialog
            from kline import kline_store as _kline_store 
            snaps = (_kline_store.load_store().get(r["code"]) or {}).get("snaps") or []
            if not snaps:
                return
            import pandas as pd
            df = pd.DataFrame(snaps)
            KlineDialog(df, "%s %s" % (r["code"], r["name"]), self).exec_()
        except Exception as e:  # noqa: BLE001
            self.status.setText("打开K线失败：%s" % e)
