# -*- coding: utf-8 -*-
"""🔍 ETF 搜索（2026-10-29 用户口径：APK ETF 页有「搜某票被哪些基金持有」，PC 也要有）。

数据源：`data/etf_holdings.json`（PC 守护生成，APK ETF 页同源）
结构：
  funds  = [{code, name, theme, top:[{code,name,ratio,chg_type,chg_pct}]}]
  stocks = {股票代码: {name, funds:[ETF代码...], sum_ratio, pos60, n}}

支持两种输入：
  · 个股票代码/名称 → 列出「哪些 ETF 持有它 + 合计权重 + pos60」
  · ETF 代码/名称   → 列出「它的前十大成分」
"""
import json
import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout)


def _data_dir():
    try:
        from ui.gui import py_runner
        d = py_runner.data_dir()
        if d and os.path.isdir(d):
            return d
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))


class EtfSearchDialog(QDialog):
    """票 ↔ ETF 互查。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("🔍 ETF 搜索（票 ↔ ETF 互查）")
        self.resize(920, 620)
        self._data = None
        self._init_ui()
        self._load()

    # ── UI ──
    def _init_ui(self):
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入股票代码/名称（如 603986 兆易创新）或 ETF 代码/名称（如 512480 半导体ETF）")
        self.edit.returnPressed.connect(self.search)
        top.addWidget(self.edit, 1)
        btn = QPushButton("↩︎ 搜索")
        btn.clicked.connect(self.search)
        top.addWidget(btn)
        lay.addLayout(top)

        self.status = QLabel("状态: —")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self.t1 = QTableWidget(0, 4)
        self.t1.setHorizontalHeaderLabels(["代码", "名称", "所属基金 / 主题", "占净值%"])
        self.t1.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.t1.verticalHeader().setVisible(False)
        self.t1.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(QLabel("① 该票被哪些 ETF 持有"))
        lay.addWidget(self.t1, 1)

        self.t2 = QTableWidget(0, 4)
        self.t2.setHorizontalHeaderLabels(["ETF 代码", "ETF 名称", "主题", "成分只数"])
        self.t2.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.t2.verticalHeader().setVisible(False)
        self.t2.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(QLabel("② 命中/包含该票的 ETF 概览"))
        lay.addWidget(self.t2, 1)

    # ── 数据 ──
    def _load(self):
        path = os.path.join(_data_dir(), "etf_holdings.json")
        if not os.path.isfile(path):
            self.status.setText("状态: 没有 ETF 持仓数据（先跑 smalltools/screen/etf_holdings.py）\n%s" % path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                self._data = json.load(f)
            n_s = len(self._data.get("stocks") or {})
            n_f = len(self._data.get("funds") or [])
            self.status.setText("状态: 已载入 %d 只股票 / %d 只 ETF（更新于 %s）"
                                % (n_s, n_f, self._data.get("updated", "-")))
        except Exception as e:  # noqa: BLE001
            self.status.setText("状态: 读取失败 %r" % e)

    # ── 搜索 ──
    def search(self):
        if not self._data:
            self._load()
            if not self._data:
                return
        q = self.edit.text().strip()
        if not q:
            self.status.setText("状态: 请输入股票代码/名称 或 ETF 代码/名称")
            return
        # 自动在线发现缺失 ETF（代码或主题关键词），再重载缓存
        try:
            from ui.gui import py_runner as _PR
            import sys as _sys
            _sys.path.insert(0, _PR.smalltools_dir())
            from screen import etf_holdings as _EH
            if _EH.ensure_etf_query(q, max_add=3):
                self._load()
        except Exception:  # noqa: BLE001
            pass
        funds = (self._data or {}).get("funds") or []
        stocks = (self._data or {}).get("stocks") or {}
        fund_by_code = {str(f.get("code")): f for f in funds}
        # 名称 → 代码（股票）
        code = q
        if q not in stocks:
            for c, v in stocks.items():
                if q in str(v.get("name", "")) or q.lower() == str(v.get("name", "")).lower():
                    code = c
                    break
        info = stocks.get(code)
        self.t1.setRowCount(0)
        self.t2.setRowCount(0)

        if info:
            names = []
            for fc in info.get("funds") or []:
                f = fund_by_code.get(str(fc)) or {}
                ratio = 0.0
                for t in f.get("top") or []:
                    if str(t.get("code")) == str(code):
                        ratio = float(t.get("ratio") or 0)
                        break
                self._add(self.t1, [str(fc), f.get("name", ""), f.get("theme", ""),
                                    ("%.2f" % ratio) if ratio else "—"])
                names.append("%s %s" % (fc, f.get("name", "")))
            self._add(self.t2, [code, info.get("name", ""),
                                "合计%.1f%%" % float(info.get("sum_ratio") or 0),
                                "n=%d pos60=%.1f" % (int(info.get("n") or 0),
                                                     float(info.get("pos60") or 0))])
            self.status.setText("状态: %s(%s) 被 %d 只 ETF 持有 ｜ %s"
                                % (info.get("name", ""), code,
                                   int(info.get("n") or 0), "、".join(names[:8])))
            return

        # ETF 侧：代码精确/前缀/名称匹配（输入 588170 或 588 都能列出基金与前十大重仓）
        hits = [f for f in funds
                if str(f.get("code", "")).startswith(q)
                or (not q.isdigit() and q in str(f.get("name", "")).lower())]
        if not hits:
            self.status.setText("状态: 未找到「%s」（股票 %d 只 / ETF %d 只可搜）"
                                % (q, len(stocks), len(funds)))
            return
        for hit in hits[:8]:
            tops = hit.get("top") or []
            for t in tops:
                self._add(self.t1, [str(t.get("code")), t.get("name", ""),
                                    "%s %s(%s)" % (hit.get("code", ""), hit.get("name", ""),
                                                   t.get("chg_type") or ""),
                                    ("%.2f" % float(t.get("ratio") or 0))])
            self._add(self.t2, [str(hit.get("code")), hit.get("name", ""),
                                hit.get("theme", ""), "%d 只重仓" % len(tops)])
        self.status.setText("状态: 「%s」命中 %d 只 ETF ｜ %s"
                            % (q, len(hits), "、".join(
                                "%s %s" % (f.get("code"), f.get("name")) for f in hits[:6])))

    @staticmethod
    def _add(table, vals):
        i = table.rowCount()
        table.insertRow(i)
        for c, v in enumerate(vals):
            item = QTableWidgetItem(str(v))
            item.setTextAlignment(Qt.AlignCenter)
            table.setItem(i, c, item)
