# -*- coding: utf-8 -*-
"""做T / 解套 工作台标签页（exe 侧，2026-10-14 与 APK 同步）。

APK 对应实现：
  - com.chin.stockanalysis.strategy.trade.TTradeWorkbenchFragment   （做T tab）
  - com.chin.stockanalysis.strategy.trade.UnwindWorkbenchFragment    （解套 tab）
两端列口径一致：
  账户(持仓) | 做T/解套 | 持仓 | 成本 | 现价 | 盈亏% | 低吸 | 高抛 | 振幅% | 参数 | 备注
账户行显示「账户名   成功率 X%」（成功率点按可看历史记录），刷新按钮在顶部。

计算全部复用 smalltools/_trade_params.py（与 APK TradeTechExtras / localTRange 同口径）。
"""
import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QMessageBox, QApplication
)

# 让 exe 也能 import 到 smalltools/_trade_params.py
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _trade_params as tp  # noqa: E402


HEAD_TT = ["账户(持仓)", "做T", "持仓", "成本", "现价", "盈亏%", "低吸", "高抛", "振幅%", "参数", "备注"]
HEAD_UN = ["账户(持仓)", "解套", "持仓", "成本", "现价", "盈亏%", "低吸", "高抛", "振幅%", "参数", "备注"]


class TradeWorkbenchTab(QWidget):
    """做T / 解套 工作台（exe）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.store = None
        self.rows_tt = []
        self.rows_un = []
        self._init_ui()
        self.refresh()

    # ───────────── UI ─────────────
    def _init_ui(self):
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.btn_refresh = QPushButton("⟳ 刷新")
        self.btn_refresh.setFixedWidth(90)
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        top.addStretch()
        root.addLayout(top)

        self.tabs = QTabWidget()
        self.table_tt = self._make_table(HEAD_TT)
        self.table_un = self._make_table(HEAD_UN)
        self.tabs.addTab(self.table_tt, "做T")
        self.tabs.addTab(self.table_un, "解套")
        root.addWidget(self.tabs)

    def _make_table(self, head):
        t = QTableWidget(0, len(head))
        t.setHorizontalHeaderLabels(head)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setWordWrap(True)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        t.itemDoubleClicked.connect(self._on_item_double_clicked)
        t.setSpan(0, 0, 0, 0)
        return t

    # ───────────── 数据 ─────────────
    def refresh(self):
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("⟳ 刷新中…")
        QApplication.processEvents()
        try:
            self.store = tp.load_store()
            self.rows_tt = tp.build_rows(True, self.store)
            self.rows_un = tp.build_rows(False, self.store)
            self._fill(self.table_tt, self.rows_tt, HEAD_TT)
            self._fill(self.table_un, self.rows_un, HEAD_UN)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "刷新失败", str(e))
        finally:
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("⟳ 刷新")

    def _fill(self, table, rows, head):
        table.setRowCount(len(rows))
        table.clearSpans()
        for i, r in enumerate(rows):
            if r.get("kind") == "account":
                item = QTableWidgetItem("%s　(%d只)　　成功率 %s"
                                        % (r["label"], r["count"], r["rate"]))
                item.setBackground(QColor("#FFF3E0"))
                f = QFont()
                f.setBold(True)
                item.setFont(f)
                table.setItem(i, 0, item)
                table.setSpan(i, 0, 1, len(head))
                table.setRowHeight(i, 28)
                continue
            action = "参考低吸/高抛" if (r["low"] != "—") else "—"
            vals = [
                "%s(%s)" % (r["name"], r["code"]),
                action,
                str(r["qty"]),
                "%.2f" % r["cost"],
                "%.2f" % r["cur"],
                "%.2f" % r["pnl"],
                r["low"],
                r["high"],
                r["amp"],
                r["params"],
                r["note"],
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 5:  # 盈亏%：涨红跌绿
                    try:
                        it.setForeground(QColor("#D32F2F" if float(v) >= 0 else "#2E7D32"))
                    except Exception:
                        pass
                table.setItem(i, c, it)

    # ───────────── 交互 ─────────────
    def _on_item_double_clicked(self, item):
        """双击「参数」或「备注」列 → 复制全文（与 APK 点按拷贝一致）。"""
        if item is None:
            return
        col = item.column()
        if col in (9, 10):
            QApplication.clipboard().setText(item.text() or "")
