# -*- coding: utf-8 -*-
"""自动交易 Tab（PC 自动化买卖 · 模拟盘骨架）。

设计原则（用户 2026-10-25）：autoquant 是 GUI 壳，算法灵魂在 core/smalltools。
- 灵魂：core.algorithms.auto_trader（选股→模拟买卖，写量化持仓仓库）
        securities / smalltools._vpaper（RealtimePaperTrader：限价穿透/T+1/涨跌停/佣金印花税，盈亏曲线）
- 真实券商未接入前，交易通道走 paper 模拟盘（core.broker_api.get_trade_channel('live_broker') 接通后
  本 Tab 代码不变即可切真盘）。
- 本 Tab 只做编排 + 展示，全部动作走对应灵魂 CLI 子进程（与工作台一致，不重写逻辑）。
"""
import os
import sys
import subprocess
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QGridLayout, QPushButton,
                             QTextEdit, QLabel)
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtGui import QFont

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SMALL = os.path.join(ROOT, "smalltools")


class _RunThread(QThread):
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, cmd, cwd=ROOT):
        super().__init__()
        self.cmd = cmd
        self.cwd = cwd

    def run(self):
        try:
            proc = subprocess.Popen(
                self.cmd, cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace")
            for ln in proc.stdout:
                self.line.emit(ln.rstrip("\n"))
            proc.wait()
            self.done.emit(proc.returncode)
        except Exception as ex:  # noqa: BLE001
            self.line.emit("运行失败: %s" % ex)
            self.done.emit(-1)


class AutoTradeTab(QWidget):
    def __init__(self):
        super().__init__()
        self.threads = []
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.addWidget(QLabel("自动交易（模拟盘 Paper · 真实券商未接入前默认 dry-run）"))
        root.addWidget(QLabel("灵魂 = core.algorithms.auto_trader（选股→买卖）+ securities/_vpaper（虚拟账户）"))

        grid = QGridLayout()
        btns = [
            ("账户状态", self.out_status),
            ("行情源/通道", self.out_list),
            ("运行选股+模拟买卖", self.run_autotrade),
            ("虚拟账户重置(10万)", self.reset_vpaper),
            ("手动心跳 tick", self.run_tick),
        ]
        for i, (text, fn) in enumerate(btns):
            b = QPushButton(text)
            b.setObjectName("wbRun")
            b.clicked.connect(fn)
            grid.addWidget(b, i // 3, i % 3)
        root.addLayout(grid)

        root.addWidget(QLabel("输出"))
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(QFont("Consolas", 9))
        root.addWidget(self.out, 1)

    def _run(self, cmd, cwd=ROOT):
        self.out.append("$ " + " ".join(cmd))
        t = _RunThread(cmd, cwd)
        t.line.connect(self.out.append)
        t.done.connect(lambda rc: self.out.append(f"[完成 rc={rc}]"))
        t.start()
        self.threads.append(t)

    # ── 各动作 → 对应灵魂 CLI ──
    def out_status(self):
        self._run([sys.executable, os.path.join(SMALL, "_vpaper.py"), "--status"])

    def out_list(self):
        self._run([sys.executable, os.path.join(SMALL, "_vpaper.py"), "--list"])

    def run_autotrade(self):
        # 选股→模拟买卖（dry-run 不真实报单）；真实盘需 TRADE_LIVE=1 + 券商接入
        self._run([sys.executable, "-m", "core.algorithms.auto_trader", "--dry-run"])

    def reset_vpaper(self):
        self._run([sys.executable, os.path.join(SMALL, "_vpaper.py"), "--reset", "--cash", "100000"])

    def run_tick(self):
        self._run([sys.executable, os.path.join(SMALL, "_vpaper.py"), "--tick"])
