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
    QVBoxLayout, QWidget, QComboBox, QLineEdit,
)

from ui.gui import py_runner

_HISTORY_NAME = "notify_history.jsonl"
_MAX_ROWS = 60
_KINDS = [("全部", ""), ("做T", "tt"), ("解套", "un"), ("波段", "swing"),
          ("普通通知", "plain")]
# 做T/解套/波段 三类归为「操作推送」，便于复用同一通知页按类别查看
_TRADE_KINDS = {"tt", "un", "swing"}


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


def load_notifications(max_rows=_MAX_ROWS):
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
    return rows[:max_rows]


class NotificationPanelTab(QWidget):
    """持仓 → 通知（对齐 APK 账户/做T/解套/通知 第 4 个子 Tab）。"""

    def __init__(self, parent=None, show_refresh=True):
        super().__init__(parent)
        self._rows = []
        self._show_refresh = show_refresh
        self._timer = None
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self.title_lbl = QLabel("通知")
        self.title_lbl.setStyleSheet("font-weight:bold;font-size:15px;color:#FFB74D;")
        bar.addWidget(self.title_lbl)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#90A4AE;font-size:15px;")
        bar.addWidget(self.status, 1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_clear = QPushButton("🧹 清空")
        self.btn_clear.clicked.connect(self.clear_all)
        bar.addWidget(self.btn_clear)
        if self._show_refresh:
            bar.addWidget(self.btn_refresh)
        root.addLayout(bar)

        # 2026-12-28：复用通知页承载 做T/解套/波段 文本推送（分类 + 搜索 + 删除统计）
        flt = QHBoxLayout()
        flt.addWidget(QLabel("分类"))
        self.cb_kind = QComboBox()
        for _lbl, _val in _KINDS:
            self.cb_kind.addItem(_lbl, _val)
        self.cb_kind.currentIndexChanged.connect(lambda _i: self.refresh())
        flt.addWidget(self.cb_kind)
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("搜索标题 / 内容 / 日期")
        self.ed_search.textChanged.connect(lambda _t: self._render())
        flt.addWidget(self.ed_search, 1)
        self.btn_del = QPushButton("🗑 删除筛选")
        self.btn_del.setToolTip("仅删除当前分类与搜索命中的本机通知历史，保留待补发队列")
        self.btn_del.clicked.connect(self.delete_filtered)
        flt.addWidget(self.btn_del)
        root.addLayout(flt)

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
        # 本地 notify_history.jsonl，进入即显示/刷新；内容/筛选未变则跳过重建 500 张卡片（2027-01-01 修切页卡）。
        try:
            sig = self._render_sig()
            if sig == getattr(self, "_last_show_sig", None):
                return
            self._last_show_sig = sig
            self.refresh()
        except Exception:  # noqa: BLE001
            pass

    def _render_sig(self):
        paths = _paths()
        p = paths[0] if paths else ""
        try:
            st = os.stat(p) if p and os.path.isfile(p) else None
            mt = (st.st_mtime_ns, st.st_size) if st else (0, 0)
        except OSError:
            mt = (0, 0)
        return (mt, self.cb_kind.currentData() or "",
                (self.ed_search.text() or "").strip().lower(), getattr(self, "_deleted_n", 0))

    def hideEvent(self, e):
        super().hideEvent(e)

    def _clear_list(self):
        while self.vbox.count():
            it = self.vbox.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def refresh(self):
        try:
            rows = load_notifications(max_rows=500)
        except Exception as e:  # noqa: BLE001
            rows = []
            self.status.setText("读取失败: %s" % e)
        self._rows = rows
        self._render()
        try:
            self._last_show_sig = self._render_sig()
        except Exception:  # noqa: BLE001
            pass

    def _matches(self, r):
        k = str(r.get("kind") or "notice").lower()
        kf = self.cb_kind.currentData() or ""
        if kf == "plain":
            if k in _TRADE_KINDS:
                return False
        elif kf and k != kf:
            return False
        q = (self.ed_search.text() or "").strip().lower()
        if q and not any(q in str(r.get(f) or "").lower()
                         for f in ("ts", "title", "content", "kind")):
            return False
        return True

    def _render(self):
        self._clear_list()
        all_rows = self._rows
        rows = [r for r in all_rows if self._matches(r)]
        kc = {k: sum(1 for r in all_rows if str(r.get("kind") or "notice").lower() == k)
              for k in _TRADE_KINDS}
        stat = "共 %d 条｜做T %d / 解套 %d / 波段 %d｜当前 %d 条" % (
            len(all_rows), kc["tt"], kc["un"], kc["swing"], len(rows))
        if getattr(self, "_deleted_n", 0):
            stat += "｜已删除 %d 条" % self._deleted_n
        if not rows:
            empty = QLabel("（暂无符合条件的通知）")
            empty.setStyleSheet("color:#999999;font-size:15px;")
            self.vbox.addWidget(empty)
            self.status.setText(stat)
            self.vbox.addStretch(1)
            return
        # 按日期分组，倒序显示（新日期在上）
        groups = {}
        for r in rows:
            day = str(r.get("ts") or "")[:10] or "未知日期"
            groups.setdefault(day, []).append(r)
        for day in sorted(groups, reverse=True):
            hdr = QLabel("📅 %s（%d 条）" % (day, len(groups[day])))
            hdr.setStyleSheet("color:#FFB74D;font-weight:bold;font-size:12.5px;"
                              "background:#141A24;padding:3px 6px;border-radius:4px;")
            self.vbox.addWidget(hdr)
            for r in groups[day]:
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
        days = len(groups)
        self.status.setText(stat.replace("｜当前 %d 条" % len(rows),
                                         "｜当前 %d 条 / %d 天" % (len(rows), days)))
        self.vbox.addStretch(1)

    def delete_filtered(self):
        """删除当前分类+搜索命中的本机通知历史，并统计删除条数（不动待补发队列）。"""
        paths = _paths()
        if not paths or not os.path.isfile(paths[0]):
            self._deleted_n = 0
            self.refresh()
            return
        try:
            keep, removed = [], 0
            for r in _read_jsonl(paths[0]):
                if self._matches(r):
                    removed += 1
                else:
                    keep.append(r)
            if removed:
                tmp = paths[0] + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    for r in keep:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
                os.replace(tmp, paths[0])
            self._deleted_n = removed
        except Exception as e:  # noqa: BLE001
            self.status.setText("删除失败: %s" % e)
            return
        self.refresh()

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
