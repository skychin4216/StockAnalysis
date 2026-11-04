# -*- coding: utf-8 -*-
"""🧠 记忆体编辑对话框（2026-11-05）

镜像 APK 对话页「🧠 记忆体」（`MemoryBodyDialog.kt`）：
输入 **板块 / 个股 / 方向** → 落 `data/_memory_body.json` → `AIAssistant` 每次请求自动拼进
system prompt（前置上下文，不用每轮重复交代）。同关键词再次保存视为覆盖。
"""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from autoquant import memory_body

_CATS = [("📌 板块", "sector"), ("🔍 个股", "stock_focus"), ("🧭 方向", "direction")]


class MemoryBodyDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("🧠 记忆体")
        self.resize(560, 470)
        self._build()
        self.reload()

    # ── UI ────────────────────────────────────────────────────────────
    def _build(self):
        lay = QVBoxLayout(self)
        lay.setSpacing(6)

        lay.addWidget(QLabel("输入 板块 / 个股 / 方向，存本地记忆库；之后每次 AI 对话自动带上（前置上下文）。"))

        row = QHBoxLayout()
        self.cat = QComboBox()
        for text, val in _CATS:
            self.cat.addItem(text, val)
        row.addWidget(self.cat)
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("关键词，如：固态电池 / 兴发集团 / 只看主板")
        row.addWidget(self.key_edit, 1)
        lay.addLayout(row)

        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("补充说明（可选）：为什么关注 / 约束条件 / 目标价…")
        lay.addWidget(self.value_edit)

        btns = QHBoxLayout()
        b_save = QPushButton("💾 存入记忆体")
        b_save.clicked.connect(self.on_save)
        btns.addWidget(b_save)
        btns.addStretch(1)
        b_del = QPushButton("🗑 删除选中")
        b_del.clicked.connect(self.on_delete)
        btns.addWidget(b_del)
        lay.addLayout(btns)

        lay.addWidget(QLabel("📚 已存记忆体（自动注入 AI 分析）"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["类别", "关键词", "说明"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)

        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#888; font-size:11px;")
        lay.addWidget(self.hint)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        b_close = QPushButton("关闭")
        b_close.clicked.connect(self.accept)
        bottom.addWidget(b_close)
        lay.addLayout(bottom)

    # ── 行为 ──────────────────────────────────────────────────────────
    def reload(self):
        items = memory_body.load()
        self.table.setRowCount(len(items))
        for i, it in enumerate(items):
            cat = it.get("category", "general")
            vals = [memory_body.CAT_LABELS.get(cat, "偏好"), it.get("key", ""), it.get("value", "")]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c == 0:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, item)
        self.hint.setText("文件：%s · %d 条" % (memory_body.path(), len(items)))

    def on_save(self):
        key = self.key_edit.text().strip()
        if not key:
            QMessageBox.information(self, "记忆体", "请先输入关键词")
            return
        memory_body.upsert(self.cat.currentData(), key, self.value_edit.text().strip())
        self.key_edit.clear()
        self.value_edit.clear()
        self.reload()

    def on_delete(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "记忆体", "请先选中一行")
            return
        key = self.table.item(row, 1)
        if key is not None:
            memory_body.remove(key.text())
            self.reload()
