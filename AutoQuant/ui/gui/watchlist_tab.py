# -*- coding: utf-8 -*-
"""备选池统一视图（PyQt 镜像 APK WatchlistUnifiedFragment 的 CANDIDATE 模式）。
2026-12-18：APK 已隐藏「自选/AI精选」切换，只保留备选池；exe 同步合并为单视图。

APK 对应实现：com.chin.stockanalysis.ui.WatchlistUnifiedFragment
  2026-10-23 交换：自选 = 纯平面用户清单（无周期 tab）；
  AI精选 = 按周期分组（全部/短线/中线/长线）展示机器选股结果。

PC 数据来源：手机 CloudSyncManager 上传到 COS 的 phone_*.zip
  → cloud_download 解压到 smalltools/records/cloud/<zip>/data.json；
  本页读最新一份镜像的 ai_selected_stock / user_watchlist。
  （若尚未同步：点「刷新」前请先运行 cloud_download 拉取最新手机包）

周期分组 canonicalSource 与 APK 完全同口径。
"""
import os
from util.code_name import resolve_name  # 2026-12-13 统一补名
import sys
import json

from PyQt5.QtCore import Qt, QTimer
from ui.gui import py_runner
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
        self.mode = "all"           # 2026-12-18：APK 已合并为单一备选池
        self.selected_source = ""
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

        # 顶部：APK 备选池已合并单一视图 → 不再有 AI精选/自选 切换按钮
        top = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setToolTip("重读手机云同步镜像（AI精选 + 自选）的备选池")
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        top.addStretch(1)
        root.addLayout(top)

        self.status_lbl = QLabel("")
        root.addWidget(self.status_lbl)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["代码", "名称", "来源", "日期", "评分/备注"])
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

    # ── 数据加载 ──
    def refresh(self):
        self.ai_data, self.wl_data = self._load_cloud_data()
        self._render()

    def _load_cloud_data(self):
        # 2026-12-18 冻结包路径修复：__file__ 在 _MEI 里不能用，统一走 py_runner.repo_root()
        root = py_runner.repo_root() or os.environ.get("STOCKANALYSIS_ROOT", "")
        base = os.path.join(root, "smalltools", "records", "cloud") if root else os.path.normpath(
            os.path.join(_HERE, "..", "..", "..", "smalltools", "records", "cloud"))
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
        # 单一备选池：AI精选 + 自选按代码去重（APK CANDIDATE 模式的 exe 镜像）
        seen = set()
        rows = []
        for r in self.ai_data or []:
            code = str(r.get("stock_code") or "")
            if not code or code[-6:] in seen:
                continue
            seen.add(code[-6:])
            rows.append({"code": code, "name": r.get("stock_name") or "",
                         "src": canonical_source(r.get("source", "")),
                         "date": r.get("selected_date", ""),
                         "score": str(r.get("score", ""))})
        for r in self.wl_data or []:
            code = str(r.get("stock_code") or "")
            if not code or code[-6:] in seen:
                continue
            seen.add(code[-6:])
            rows.append({"code": code, "name": r.get("stock_name") or "",
                         "src": "自选", "date": r.get("added_date") or r.get("date", ""),
                         "score": str(r.get("note") or r.get("reason") or "")})
        self.status_lbl.setText("备选池 %d 只（AI精选 %d + 自选 %d，按代码去重；数据源=手机云同步）"
                                % (len(rows), len(self.ai_data or []), len(self.wl_data or [])))
        cols = ["代码", "名称", "来源", "日期", "评分/备注"]
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["code"], resolve_name(r["code"], fallback=r["name"]),
                    r["src"], r["date"], r["score"]]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                it.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, it)
