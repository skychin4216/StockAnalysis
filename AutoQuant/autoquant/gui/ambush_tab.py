# -*- coding: utf-8 -*-
"""📡 雷达（2026-11-05）

对齐 APK「策略 → 📡 雷达」页（`AmbushFragment`）：APK 把原先散在工作台的
抄底 / ETF / 高息 / 因子 / 指标 收拢成一页，并在最前面加「雷达 TOP10」。

PC 端在本就是多 Tab，不需要隐藏旧入口，本页做两件事：
1. **展示雷达 TOP10** —— 读 `data/_ambush_top5.json`（`smalltools/_ambush_rank.py` 产出，
   守护经 COS 下发到手机 `filesDir/ambush_top5.json`，两端同一份数据、同一套打分）；
2. **五路入口跳转** —— 抄底 / ETF / 高息 / 因子 / K线趋势（技术指标），
   等价于 APK 雷达页的二级页签。

⚠ 只展示与跳转，不重写任何算法；TOP10 的打分口径全在 `_ambush_rank.py` 里。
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

_SMALLTOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

# 2026-11-05 #5：加「趋势」列（均线多头 12 / 均线向上 8 / 站上MA20 5，只加不扣）
_HEADER = ["#", "名称", "代码", "埋伏分", "趋势", "现价", "参考买区", "依据（命中来源）"]


def _data_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data"))


class AmbushTab(QWidget):
    """📡 雷达：TOP10 列表 + 五路跳转。"""

    def __init__(self, root_getter=None, parent=None):
        super().__init__(parent)
        self._root_getter = root_getter
        self._build_ui()
        self.reload()

    # ── UI ────────────────────────────────────────────────────────────
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("📡 雷达 TOP10（抄底 × ETF持仓 × 高息 × ETF低吸）")
        title.setStyleSheet("font-weight:bold; font-size:13px; color:#FFB74D;")
        top.addWidget(title)
        top.addStretch(1)
        self.btn_rank = QPushButton("🔄 重算")
        self.btn_rank.setToolTip("跑 smalltools/_ambush_rank.py 重新聚合打分并落盘 data/_ambush_top5.json")
        self.btn_rank.clicked.connect(self.rebuild)
        top.addWidget(self.btn_rank)
        self.btn_refresh = QPushButton("⟳ 刷新")
        self.btn_refresh.setToolTip("只重读 data/_ambush_top5.json（不重算）")
        self.btn_refresh.clicked.connect(self.reload)
        top.addWidget(self.btn_refresh)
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
        hh.setSectionResizeMode(len(_HEADER) - 1, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)

        # 五路入口（与 APK 雷达页的二级页签对应）
        nav = QHBoxLayout()
        nav.addWidget(QLabel("进入："))
        for text, kw in (
            ("🎯 抄底", "🎯 抄底"),
            ("🧲 ETF", "🧲 ETF"),
            ("💰 高息", "💰 高息"),
            ("🧪 因子", "🧪 因子"),
            ("📈 技术指标", "📈 K线趋势"),
        ):
            b = QPushButton(text)
            b.setMinimumWidth(0)
            b.clicked.connect(lambda _=False, k=kw: self.goto(k))
            nav.addWidget(b)
        nav.addStretch(1)
        lay.addLayout(nav)

        self.note = QLabel("打分口径：smalltools/_ambush_rank.py（展示层排序，不影响选股链）")
        self.note.setStyleSheet("color:#78909C; font-size:10px;")
        lay.addWidget(self.note)

    # ── 行为 ──────────────────────────────────────────────────────────
    def goto(self, keyword: str):
        root = self._root_getter() if callable(self._root_getter) else None
        if root is None:
            self.status.setText("⚠ 未取到主标签树，无法跳转")
            return
        try:
            from autoquant.gui.apk_layout import goto_deep
            if not goto_deep(root, keyword):
                self.status.setText("⚠ 未找到页面：%s" % keyword)
        except Exception as e:  # noqa: BLE001
            self.status.setText("⚠ 跳转失败：%s" % e)

    def reload(self):
        path = os.path.join(_data_dir(), "_ambush_top5.json")
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.status.setText("⚠ 暂无雷达名单（点「🔄 重算」生成 %s）" % path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("⚠ 读取失败：%s" % e)
            return
        items = data.get("items") or []
        self.table.setRowCount(len(items))
        for i, r in enumerate(items):
            _tb = float(r.get("trend_bonus") or 0)
            _tl = r.get("trend_label") or ""
            vals = [
                str(i + 1), r.get("name", ""), r.get("code", ""),
                "%.0f" % float(r.get("score") or 0),
                ("+%d %s" % (int(_tb), _tl)).strip() if _tb else "—",
                ("%.2f" % float(r.get("price"))) if r.get("price") else "—",
                r.get("zone", "—"), r.get("reason", ""),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c == 3:
                    item.setForeground(QColor("#C62828") if float(r.get("score") or 0) >= 85 else QColor("#EF6C00"))
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 4:
                    item.setForeground(QColor("#2E7D32") if _tb else QColor("#90A4AE"))
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 0:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, item)
        # 2026-11-05：把「各路输入文件的时间」也摊开 —— 回答用户「点重算是不是真的重算」：
        # 排序每次都会重算，但输入文件不刷新的话结果必然一样。
        _ins = data.get("inputs") or {}
        _ins_txt = ""
        if _ins:
            _ins_txt = " ｜ 输入: " + " · ".join(
                "%s %s" % (k.replace(".json", ""), v) for k, v in _ins.items() if v)
        self.status.setText("生成时间 %s · %d 条 · %s%s"
                            % (data.get("generated_at", "—"), len(items),
                               data.get("note", ""), _ins_txt))

    def rebuild(self):
        self.status.setText("正在重算雷达 TOP10…")
        self.btn_rank.setEnabled(False)
        try:
            import _ambush_rank  # type: ignore
            _ambush_rank.main(["--save"])
            self.reload()
        except Exception as e:  # noqa: BLE001
            self.status.setText("⚠ 重算失败：%s" % e)
        finally:
            self.btn_rank.setEnabled(True)
