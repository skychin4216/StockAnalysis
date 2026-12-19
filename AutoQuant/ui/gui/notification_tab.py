# -*- coding: utf-8 -*-
"""通知面板（2026-12-17，镜像 APK NotificationPanelFragment，挂在「持仓 → 通知」）。

只做展示 / 复制 / 清空，不写算法：
  · 主数据源 `data/notify_history.jsonl`（`push_channel.push` 每次推送追加一行摘要）；
  · 追加 `smalltools/records/_push_queue.jsonl`（通道失败待补发的积压通知）。
"""
from __future__ import annotations

import json
import os

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from ui.gui import py_runner

_HISTORY_NAME = "notify_history.jsonl"
_MAX_ROWS = 60


def _paths():
    out = []
    d = ""
    try:
        d = py_runner.data_dir()
    except Exception:  # noqa: BLE001
        d = ""
    if d:
        out.append(os.path.join(d, _HISTORY_NAME))
    root = ""
    try:
        root = py_runner.repo_root()
    except Exception:  # noqa: BLE001
        root = ""
    if root:
        q = os.path.join(root, "smalltools", "records", "_push_queue.jsonl")
        if os.path.isfile(q):
            out.append(q)
    return out


def _read_jsonl(path):
    rows = []
    if not path or not os.path.isfile(path):
        return rows
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    d = json.loads(ln)
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(d, dict) and (d.get("title") or d.get("content")):
                    rows.append(d)
    except Exception:  # noqa: BLE001
        pass
    return rows


def load_notifications():
    """返回按时间倒序的通知列表 [{ts,title,content,kind,pending}]。"""
    hist_path = ""
    paths = _paths()
    if paths:
        hist_path = paths[0]
    rows = _read_jsonl(hist_path)
    for p in paths[1:]:
        for r in _read_jsonl(p):
            rr = dict(r)
            rr["pending"] = True
            rows.append(rr)
    for r in rows:
        r.setdefault("ts", "")
        r.setdefault("title", "")
        r.setdefault("content", "")
        r.setdefault("kind", "notice")
    rows.sort(key=lambda x: str(x.get("ts") or ""), reverse=True)
    return rows[:_MAX_ROWS]


class NotificationPanelTab(QWidget):
    """持仓 → 通知（对齐 APK 账户/做T/解套/通知 第 4 个子 Tab）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._timer = QTimer(self)
        self._timer.setInterval(30000)
        self._timer.timeout.connect(self.refresh)
        self._build_ui()
        QTimer.singleShot(0, self.refresh)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self.title_lbl = QLabel("通知")
        self.title_lbl.setStyleSheet("font-weight:bold;font-size:13px;color:#FFB74D;")
        bar.addWidget(self.title_lbl)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#90A4AE;font-size:10px;")
        bar.addWidget(self.status, 1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        bar.addWidget(self.btn_refresh)
        self.btn_clear = QPushButton("🧹 清空")
        self.btn_clear.clicked.connect(self.clear_all)
        bar.addWidget(self.btn_clear)
        root.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget()
        self.vbox = QVBoxLayout(self.host)
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(6)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)

    def showEvent(self, e):
        super().showEvent(e)
        if self._timer is not None and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _clear_list(self):
        while self.vbox.count():
            it = self.vbox.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def refresh(self):
        try:
            rows = load_notifications()
        except Exception as e:  # noqa: BLE001
            rows = []
            self.status.setText("读取失败: %s" % e)
        self._rows = rows
        self._render()

    def _render(self):
        self._clear_list()
        rows = self._rows
        if not rows:
            empty = QLabel("（暂无通知）")
            empty.setStyleSheet("color:#999999;font-size:11px;")
            self.vbox.addWidget(empty)
            self.status.setText("共 0 条")
            self.vbox.addStretch(1)
            return
        for r in rows:
            card = QFrame()
            card.setStyleSheet(
                "QFrame{background:#1A222C;border:1px solid #2A3642;border-radius:6px;}")
            v = QVBoxLayout(card)
            v.setContentsMargins(10, 6, 10, 6)
            v.setSpacing(2)
            ts = str(r.get("ts") or "")
            title = str(r.get("title") or "")
            content = str(r.get("content") or "")
            pending = bool(r.get("pending"))
            head = "· %s  %s%s" % (ts, title, "  [待补发]" if pending else "")
            lbl = QLabel(head + ("\n" + content if content else ""))
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl.setStyleSheet("color:#D6DEE6;font-size:11.5px;border:none;")
            v.addWidget(lbl)
            btn = QPushButton("📋 复制")
            btn.setMaximumWidth(84)
            btn.clicked.connect(lambda _=False, t=title, c=content: self._copy(t, c))
            v.addWidget(btn)
            self.vbox.addWidget(card)
        self.status.setText("共 %d 条" % len(rows))
        self.vbox.addStretch(1)

    def _copy(self, title, content):
        try:
            QApplication.clipboard().setText((title + "\n" + content).strip())
            self.status.setText("已复制：%s" % (title[:24] or "通知"))
        except Exception:  # noqa: BLE001
            pass

    def clear_all(self):
        """清空本机通知历史（保留待补发队列，避免丢推送）。"""
        try:
            paths = _paths()
            if paths:
                with open(paths[0], "w", encoding="utf-8"):
                    pass
        except Exception as e:  # noqa: BLE001
            self.status.setText("清空失败: %s" % e)
        self.refresh()
