# -*- coding: utf-8 -*-
"""自选 / AI精选 统一视图（PyQt 镜像 APK WatchlistUnifiedFragment，2026-10-23）。

APK 对应实现：com.chin.stockanalysis.ui.WatchlistUnifiedFragment
  2026-10-23 交换：自选 = 纯平面用户清单（无周期 tab）；
  AI精选 = 按周期分组（全部/短线/中线/长线）展示机器选股结果。

PC 数据来源：手机 CloudSyncManager 上传到 COS 的 phone_*.zip
  → cloud_download 解压到 smalltools/_records/cloud/<zip>/data.json；
  本页读最新一份镜像的 ai_selected_stock / user_watchlist。
  （若尚未同步：点「刷新」前请先运行 cloud_download 拉取最新手机包）

周期分组 canonicalSource 与 APK 完全同口径。
"""
import os
from util.code_name import resolve_name  # 2026-12-13 统一补名
import sys
import json

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QTableWidget,
    QTableWidgetItem, QLabel,
)

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def canonical_source(src):
    """与 APK WatchlistUnifiedFragment.canonicalSource 完全同口径。"""
    s = (src or "").lower()
    if "auto_short" in s:
        return "短线"
    if "auto_mid" in s:
        return "中线"
    if "auto_long" in s:
        return "长线"
    if "agent" in s or "unified" in s or "deep" in s:
        return "AI精选"
    return "AI精选"


class WatchlistTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "ai"            # "ai" = AI精选  /  "watch" = 自选
        self.selected_source = ""   # "" = 全部
        self.ai_data = []
        self.wl_data = []
        self._init_ui()
        # 2026-11-29 启动提速：构造期 refresh 读云包/大 JSON，延迟+可见时才刷
        QTimer.singleShot(1500, self._deferred_refresh)

    def _deferred_refresh(self):
        if self.isVisible():
            self.refresh()
        else:
            self._pending_refresh = True

    def showEvent(self, ev):
        super().showEvent(ev)
        if getattr(self, '_pending_refresh', False):
            self._pending_refresh = False
            QTimer.singleShot(0, self.refresh)

    def _init_ui(self):
        root = QVBoxLayout(self)

        # 顶部 模式切换
        top = QHBoxLayout()
        self.btn_ai = QPushButton("AI精选")
        self.btn_watch = QPushButton("自选")
        self.btn_ai.setCheckable(True)
        self.btn_watch.setCheckable(True)
        self.btn_ai.clicked.connect(lambda: self._set_mode("ai"))
        self.btn_watch.clicked.connect(lambda: self._set_mode("watch"))
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_ai)
        top.addWidget(self.btn_watch)
        top.addStretch(1)
        top.addWidget(self.btn_refresh)
        root.addLayout(top)

        # 周期 chips 行（仅 AI 模式可见）
        self.chip_row = QHBoxLayout()
        root.addLayout(self.chip_row)

        self.status_lbl = QLabel("")
        root.addWidget(self.status_lbl)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["代码", "名称", "来源", "日期", "评分/备注"])
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

    # ── 模式 / chips ──
    def _set_mode(self, mode):
        if self.mode != mode:
            self.mode = mode
            self.selected_source = ""   # 切换清空筛选，避免残留
            self._render_chips()
        self._render()

    def _render_chips(self):
        while self.chip_row.count():
            w = self.chip_row.takeAt(0).widget()
            if w:
                w.deleteLater()
        if self.mode != "ai":
            return
        groups = []
        for it in self.ai_data:
            g = canonical_source(it.get("source", ""))
            if g not in groups:
                groups.append(g)
        for c in ["全部"] + groups:
            b = QPushButton(c)
            b.setCheckable(True)
            key = "" if c == "全部" else c
            b.clicked.connect(lambda _checked, k=key, btn=b: self._on_chip(k, btn))
            if (key == "" and self.selected_source == "") or (key == self.selected_source):
                b.setChecked(True)
            self.chip_row.addWidget(b)

    def _on_chip(self, key, btn):
        self.selected_source = key
        for i in range(self.chip_row.count()):
            w = self.chip_row.itemAt(i).widget()
            if isinstance(w, QPushButton):
                w.setChecked(w is btn)
        self._render()

    # ── 数据加载 ──
    def refresh(self):
        self.ai_data, self.wl_data = self._load_cloud_data()
        self._render_chips()
        self._render()

    def _load_cloud_data(self):
        base = os.path.normpath(os.path.join(
            _HERE, "..", "..", "..", "smalltools", "_records", "cloud"))
        if not os.path.isdir(base):
            return [], []
        mirrors = sorted(d for d in os.listdir(base)
                        if d.startswith("phone_") and os.path.isdir(os.path.join(base, d)))
        if not mirrors:
            return [], []
        p = os.path.join(base, mirrors[-1], "data.json")
        if not os.path.exists(p):
            return [], []
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return [], []
        return (d.get("ai_selected_stock") or []), (d.get("user_watchlist") or [])

    # ── 渲染 ──
    def _render(self):
        self.btn_ai.setChecked(self.mode == "ai")
        self.btn_watch.setChecked(self.mode == "watch")

        if self.mode == "ai":
            rows = self.ai_data
            if self.selected_source:
                rows = [r for r in rows
                        if canonical_source(r.get("source", "")) == self.selected_source]
            self.status_lbl.setText(
                "AI精选 %d 只（按周期分组；数据源=手机云同步）" % len(rows))
            cols = ["代码", "名称", "周期", "入选日", "评分"]
        else:
            rows = self.wl_data
            self.status_lbl.setText("自选 %d 只（纯平面清单）" % len(rows))
            cols = ["代码", "名称", "来源", "添加日", "备注"]

        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            if self.mode == "ai":
                vals = [r.get("stock_code", ""), resolve_name(r.get("stock_code"), fallback=r.get("stock_name")),
                        canonical_source(r.get("source", "")),
                        r.get("selected_date", ""), str(r.get("score", ""))]
            else:
                vals = [r.get("stock_code", ""), resolve_name(r.get("stock_code"), fallback=r.get("stock_name")),
                        r.get("source", ""), r.get("added_date", ""),
                        str(r.get("notes", ""))]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(i, j, item)
        self.table.resizeColumnsToContents()
