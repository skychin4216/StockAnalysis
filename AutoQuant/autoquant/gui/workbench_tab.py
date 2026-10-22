# -*- coding: utf-8 -*-
"""「我的工作台」统一回测 Tab（exe 侧，对应 APK 我的工作台 回测能力）。

封装 smalltools/_workbench.py 四策略回测：选股 / 做T / 解套 / 抄底。
子进程运行，stdout 实时回填到文本框，不阻塞 UI。

另含「成本分析」页：调 smalltools/_chip_dist.summary 输出
  · 套牢盘成本（高位成交密集被套均价）
  · 被守护底线（阶梯式，急跌票尤其有用）
  · MA20 由本页就地算
"""
import os
import sys
import json
import subprocess

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLineEdit,
    QLabel, QTextEdit, QComboBox, QTabWidget,
)

_HERE = os.path.dirname(os.path.abspath(__file__))
_SMALL = os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools"))
_ROOT = os.path.normpath(os.path.join(_HERE, "..", "..", ".."))


class _RunThread(QThread):
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, args):
        super().__init__()
        self.args = args

    def run(self):
        try:
            proc = subprocess.Popen(
                self.args, cwd=_ROOT,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
            )
            for ln in proc.stdout:
                self.line.emit(ln.rstrip("\n"))
            proc.wait()
            self.done.emit(proc.returncode)
        except Exception as ex:  # noqa: BLE001
            self.line.emit("运行失败: %s" % ex)
            self.done.emit(-1)


class _CostThread(QThread):
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, codes):
        super().__init__()
        self.codes = codes

    def run(self):
        try:
            if _SMALL not in sys.path:
                sys.path.insert(0, _SMALL)
            import _chip_dist  # noqa: E402
            self.line.emit("代码  名称  现价 | 套牢盘成本(+%) / 主力成交密集(+%) / 被守护底线(+%, 守/破)")
            for c in self.codes:
                try:
                    s = _chip_dist.summary(c)
                    if "error" in s:
                        self.line.emit("  %s: %s" % (c, s["error"]))
                        continue
                    last = s["close"]
                    tc = s.get("trapped_cost")
                    fc = s.get("floor_cost")
                    tcv = (tc / last - 1) * 100 if tc else 0.0
                    mcv = s.get("main_vs_now", 0) * 100
                    fcv = (fc / last - 1) * 100 if fc else 0.0
                    fheld = "守" if s.get("floor_held") else ("破@" + str(s.get("floor_last_break")))
                    self.line.emit("%s %s %.2f | 套牢%.2f(%+.1f%%) / 主力密集%.2f(%+.1f%%) / 底线%.2f(%+.1f%%, %s)"
                                   % (c, s.get("name", c), last, tc, tcv, s.get("main_cost"), mcv, fc, fcv, fheld))
                except Exception as ex:  # noqa: BLE001
                    self.line.emit("  %s 失败: %s" % (c, ex))
            self.done.emit(0)
        except Exception as ex:  # noqa: BLE001
            self.line.emit("运行失败: %s" % ex)
            self.done.emit(-1)


class CostAnalysisTab(QWidget):
    """成本分析页：套牢盘成本 + 被守护底线 + MA20。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None
        self._init_ui()

    def _default_codes(self):
        try:
            p = os.path.join(_ROOT, "data", "_holdings.json")
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
            return ",".join(d.keys())
        except Exception:
            return "601001,600188,002281"

    def _init_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("代码(逗号分隔)"))
        self.ed = QLineEdit(self._default_codes())
        top.addWidget(self.ed)
        self.btn = QPushButton("💰 分析成本")
        self.btn.setFixedWidth(100)
        self.btn.clicked.connect(self.run)
        top.addWidget(self.btn)
        top.addStretch()
        root.addLayout(top)
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(QFont("Consolas", 9))
        root.addWidget(self.out)

    def run(self):
        if self.thread is not None and self.thread.isRunning():
            return
        codes = [c.strip() for c in self.ed.text().split(",") if c.strip()]
        if not codes:
            return
        self.out.clear()
        self.out.append("分析: %s\n" % ",".join(codes))
        self.btn.setEnabled(False)
        self.thread = _CostThread(codes)
        self.thread.line.connect(self.out.append)
        self.thread.done.connect(lambda _rc: self.btn.setEnabled(True))
        self.thread.start()


class WorkbenchBacktestTab(QTabWidget):
    """工作台统一回测页（含「回测」与「成本分析」两个子页）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None
        self._init_ui()

    def _init_ui(self):
        self.addTab(self._build_backtest_page(), "回测")
        self.addTab(CostAnalysisTab(), "成本分析")

    def _build_backtest_page(self):
        w = QWidget()
        root = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("策略"))
        self.combo = QComboBox()
        self.combo.addItems(["dip(抄底)", "trade(做T)", "unwind(解套)", "selection(选股)"])
        top.addWidget(self.combo)
        top.addWidget(QLabel("起"))
        self.ed_start = QLineEdit("2023-01-01")
        self.ed_start.setFixedWidth(95)
        top.addWidget(self.ed_start)
        top.addWidget(QLabel("止"))
        self.ed_end = QLineEdit("2024-12-31")
        self.ed_end.setFixedWidth(95)
        top.addWidget(self.ed_end)
        top.addWidget(QLabel("纪律"))
        self.chk_dyn = QComboBox()
        self.chk_dyn.addItems(["关", "开(_dynamic_sell)"])
        top.addWidget(self.chk_dyn)
        self.btn = QPushButton("▶ 运行回测")
        self.btn.setFixedWidth(100)
        self.btn.clicked.connect(self.run)
        top.addWidget(self.btn)
        top.addStretch()
        root.addLayout(top)

        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(QFont("Consolas", 9))
        root.addWidget(self.out)
        return w

    def run(self):
        if self.thread is not None and self.thread.isRunning():
            return
        strat = self.combo.currentText().split("(")[0]
        start = self.ed_start.text().strip()
        end = self.ed_end.text().strip()
        dynamic = self.chk_dyn.currentText().startswith("开")
        wb = os.path.join(_SMALL, "_workbench.py")
        args = [sys.executable, wb, "--strategy", strat, "--start", start, "--end", end]
        if strat == "trade" and dynamic:
            args.append("--dynamic")
        self.out.clear()
        self.out.append("运行: %s\n" % " ".join(args))
        self.btn.setEnabled(False)
        self.thread = _RunThread(args)
        self.thread.line.connect(self.out.append)
        self.thread.done.connect(lambda _rc: self.btn.setEnabled(True))
        self.thread.start()
