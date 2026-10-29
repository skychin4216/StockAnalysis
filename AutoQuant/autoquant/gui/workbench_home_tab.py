# -*- coding: utf-8 -*-
"""我的工作台 · PC 着陆页（镜像 APK QuantWorkbenchFragment）。

顶部圆形动作钮（选股/持仓/做T/解套/回测/同步/刷新）+ 选股内嵌 短/中/长/基金 周期 Tab。
设计原则（用户 2026-10-25）：autoquant 是 GUI 壳，smalltools 才是灵魂（算法包）。
所有动作触发都走 smalltools/_workbench_actions.py，本文件只做编排与展示。

配色对齐 APK：选股#E65100 / 持仓#EF6C00 / 做T#C62828 / 解套#C62828 / 回测#2E7D32 / 同步#00897B / 刷新#1565C0。
统一样式由 app.py 加载 styles.qss（T6）。
"""
import os
import sys
import subprocess
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QTabWidget, QStackedWidget, QTextEdit, QLabel)
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QFont

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SMALL = os.path.join(ROOT, "smalltools")

ACTIONS = [
    ("选股", "#E65100", "select"),
    ("持仓", "#EF6C00", "holdings"),
    ("做T", "#C62828", "ttrade"),
    ("解套", "#C62828", "unwind"),
    ("回测", "#2E7D32", "backtest"),
    ("同步", "#00897B", "sync"),
    ("刷新", "#1565C0", "refresh"),
    # 2026-10-27：通知右侧新增「高息」入口（跳到 💰 高息埋伏页；10-29 由「高股息」更名）
    ("高息", "#6A1B9A", "dividend"),
]
TAB_TARGET = {
    "backtest": "工作台回测",
}
PERIODS = [("short", "短线"), ("mid", "中线"), ("long", "长线"), ("fund", "基金")]


class _RunThread(QThread):
    """后台跑 _workbench_actions.py 子进程，实时把 stdout 回流到文本框，不卡 UI。"""
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, args):
        super().__init__()
        self.args = args

    def run(self):
        try:
            proc = subprocess.Popen(
                [sys.executable, os.path.join(SMALL, "_workbench_actions.py"), *self.args],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace")
            for ln in proc.stdout:
                self.line.emit(ln.rstrip("\n"))
            proc.wait()
            self.done.emit(proc.returncode)
        except Exception as ex:  # noqa: BLE001
            self.line.emit("运行失败: %s" % ex)
            self.done.emit(-1)


class WorkbenchHomeTab(QWidget):
    def __init__(self, main_tabs=None):
        super().__init__()
        self.main_tabs = main_tabs
        self.threads = []
        self._logs = {}
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.addWidget(QLabel("我的工作台（动作触发统一走 smalltools，镜像 APK 我的工作台）"))

        # ── 顶部圆形动作钮 ──
        bar = QHBoxLayout()
        bar.setSpacing(14)
        for label, color, key in ACTIONS:
            btn = QPushButton(label)
            btn.setFixedSize(58, 58)
            btn.setObjectName("wbAction")
            btn.setStyleSheet(
                f"QPushButton#wbAction{{background:{color};color:white;border-radius:29px;"
                f"font-size:13px;font-weight:bold;border:none;}}"
                f"QPushButton#wbAction:hover{{background:{color};opacity:0.85;}}"
                f"QPushButton#wbAction:disabled{{background:#555;}}")
            btn.clicked.connect(lambda _, k=key: self.on_action(k))
            bar.addWidget(btn)
        bar.addStretch(1)
        root.addLayout(bar)

        # ── 选股周期面板（默认显示） ──
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_select_panel())
        root.addWidget(self.stack, 1)

        # ── 动作输出日志 ──
        root.addWidget(QLabel("动作输出"))
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(QFont("Consolas", 9))
        self.out.setMaximumHeight(180)
        root.addWidget(self.out)

    def _build_select_panel(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("选股周期（点「运行」触发 smalltools 四套选股，与 APK 刷新同口径）"))
        tabs = QTabWidget()
        for p, name in PERIODS:
            page = QWidget()
            pv = QVBoxLayout(page)
            run = QPushButton(f"运行{name}选股")
            run.setObjectName("wbRun")
            run.clicked.connect(lambda _, pp=p: self.run_period(pp))
            log = QTextEdit()
            log.setReadOnly(True)
            pv.addWidget(run)
            pv.addWidget(log)
            self._logs[p] = log
            tabs.addTab(page, name)
        v.addWidget(tabs)
        return w

    # ── 动作分发 ──
    def on_action(self, key):
        if key == "select":
            self.stack.setCurrentIndex(0)
            self.out.append("→ 选股：在上方周期面板运行")
        elif key == "backtest":
            self._goto_tab(TAB_TARGET["backtest"])
        elif key == "dividend":
            self._goto_tab("💰 高息")
        elif key in ("holdings", "ttrade", "unwind", "sync", "refresh"):
            cmd = {"holdings": ["holdings"], "ttrade": ["ttrade"], "unwind": ["unwind"],
                   "sync": ["sync"], "refresh": ["refresh"]}[key]
            self._run_script(cmd)
        else:
            self.out.append(f"未知动作: {key}")

    def _goto_tab(self, target):
        if self.main_tabs is None:
            self.out.append(f"(无 main_tabs，无法跳转 {target})")
            return
        # 2026-10-26：导航改为 APK 同款多级结构，需递归查找（工作台回测在 工作台→回测 三级里）
        try:
            from autoquant.gui.apk_layout import goto_deep
            if goto_deep(self.main_tabs, target):
                return
        except Exception:  # noqa: BLE001
            pass
        self.out.append(f"(未找到页签「{target}」，可能已并入其它页)")

    def run_period(self, period):
        self._run_script(["run", period])

    def _run_script(self, args):
        self.out.append(f"$ _workbench_actions.py {' '.join(args)}")
        t = _RunThread(args)
        t.line.connect(self.out.append)
        t.done.connect(lambda rc: self.out.append(f"[完成 rc={rc}]"))
        t.start()
        self.threads.append(t)
