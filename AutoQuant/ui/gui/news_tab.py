# -*- coding: utf-8 -*-
"""热点新闻（2026-10-26 新增，对应 APK「股票 → 热点新闻」）

数据源与 PC 守护完全同一份：`smalltools/news_authoritative.json`
（六类权威源：美国 1财经+1政治+1机构 / 中国 1财经+1政治+1机构；由 `_news_watch.collect_authoritative()` 采集）。
exe 只负责展示；点「重新采集」时 QProcess 调 smalltools 采集一次。
"""
import json
import os

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                             QPushButton, QTabWidget, QVBoxLayout, QWidget)

from ui.gui import py_runner

_GROUPS = [
    ("us_finance", "🇺🇸 美国·财经"),
    ("us_politics", "🇺🇸 美国·政治"),
    ("us_inst", "🇺🇸 美国·机构"),
    ("cn_finance", "🇨🇳 中国·财经"),
    ("cn_politics", "🇨🇳 中国·政治"),
    ("cn_inst", "🇨🇳 中国·机构"),
]


class NewsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)

        top = QHBoxLayout()
        self.status = QLabel("读 smalltools/news_authoritative.json")
        self.status.setStyleSheet("color:#666;")
        top.addWidget(self.status, 1)
        self.reload_btn = QPushButton("重新读取")
        self.reload_btn.clicked.connect(self.reload)
        top.addWidget(self.reload_btn)
        self.collect_btn = QPushButton("重新采集（六类权威源）")
        self.collect_btn.clicked.connect(self.collect)
        top.addWidget(self.collect_btn)
        lay.addLayout(top)

        self.tabs = QTabWidget()
        self.lists = {}
        for key, title in _GROUPS:
            lst = QListWidget()
            f = QFont("Microsoft YaHei")
            f.setPointSize(9)
            lst.setFont(f)
            lst.setWordWrap(True)
            lst.itemDoubleClicked.connect(self._open)
            self.lists[key] = lst
            self.tabs.addTab(lst, title)
        lay.addWidget(self.tabs, 1)
        # 2026-12-22 用户口径：exe 页面不自动刷新；点「重新读取」再加载。
        self.status.setText("点击「重新读取」加载 smalltools/news_authoritative.json")

    # ──────────────── 数据 ────────────────
    def _json_path(self):
        st = py_runner.smalltools_dir()
        if not st:
            return ""
        p = os.path.join(st, "news_authoritative.json")
        return p if os.path.isfile(p) else ""

    def reload(self):
        p = self._json_path()
        if not p:
            self.status.setText("未找到 smalltools/news_authoritative.json")
            return
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("解析失败: %r" % (e,))
            return
        total = 0
        for key, _ in _GROUPS:
            lst = self.lists[key]
            lst.clear()
            for it in (d.get(key) or []):
                title = (it.get("title") or "").replace("\n", " ").strip()
                tm = it.get("time") or ""
                url = it.get("url") or ""
                text = "%s  %s" % (tm, title[:160]) if tm else title[:160]
                row = QListWidgetItem(text)
                row.setData(Qt.UserRole, url)
                row.setToolTip("%s\n%s" % (title, url))
                lst.addItem(row)
                total += 1
        self.status.setText("更新于 %s · 共 %d 条 · 源 %s"
                            % (d.get("ts") or "?", total, os.path.basename(p)))

    def _open(self, item):
        url = item.data(Qt.UserRole)
        if url:
            try:
                os.startfile(url)  # noqa: S606
            except Exception:  # noqa: BLE001
                pass

    # ──────────────── 采集 ────────────────
    def collect(self):
        st = py_runner.smalltools_dir()
        py = py_runner.python_exe()
        if not st or not py:
            self.status.setText("需要 smalltools 目录 + python 解释器")
            return
        self.status.setText("⏳ 采集中（六类权威源，约 10~60s）…")
        code = ("import sys;sys.path.insert(0,r'%s');"
                "from _news_watch import collect_authoritative;"
                "d=collect_authoritative();print('采集完成', {k:len(v) for k,v in d.items() if isinstance(v,list)})"
                % st.replace("\\", "\\\\"))
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(st)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self.proc)
        _penv = QProcessEnvironment.systemEnvironment()
        for k, v in py_runner.make_env().items():
            _penv.insert(k, v)
        self.proc.setProcessEnvironment(_penv)
        self.proc.finished.connect(lambda c, s: self.reload())
        self.proc.start(py, ["-c", code])
