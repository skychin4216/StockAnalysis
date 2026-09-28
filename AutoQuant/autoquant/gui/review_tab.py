# -*- coding: utf-8 -*-
"""📝 复盘工具台（2026-09-18 新增；核心引擎 = smalltools/_review_tools.py）。

一键按钮 → 子进程运行 _review_tools.py 对应子命令（--json）→ 渲染表格：
  📋 选股复盘   近N日选股 T+1/T+3 胜率/超额 vs 上证 + 高PE/亏损占比（A2闸口径）
  🩺 信号票巡诊 近N日逐票：主力成本/PE静/PB/营收/净利/ROE/PEG/距60高 + 入选后
                1~5日/至今涨跌（涨红跌绿；统一表基本面口径，2026-09-18 需求）
  💼 实仓扫描   持仓基本面8列+主力成本+浮盈+风险级（A2 杀估值口径）
  🏛 加息影响表 美联储加息核心结论 + 时间轴板块矩阵 + 实仓动态扫描
  🎯 埋伏扫描   XML DAG usecase（ETF全景/热门板块；含 KDJ/BOLL/均线粘合/换手/量比/VOL）

每个命令同时落盘 PNG 到 data/review_tables/（涨红跌绿同款渲染），
「🖼 打开图片」调系统看图，「推送企微」勾选后执行时同步推送。
"""
import json
import os
import subprocess
import sys

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QHeaderView,
                             QLabel, QPushButton, QSpinBox, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..",
                 "smalltools"))
_TOOL = os.path.join(_SMALLTOOLS, "_review_tools.py")

_UP_RED = QColor("#C62828")      # A股口径：涨红
_DN_GREEN = QColor("#1B7A3D")    # 跌绿
_HI_RED = QColor("#E53935")
_LO_GREEN = QColor("#43A047")


def _pct_val(v):
    """'+5.9%' / '-0.7' / '—' → float / None。"""
    try:
        return float(str(v).strip().rstrip("%").replace("+", ""))
    except ValueError:
        return None


class ReviewWorker(QThread):
    """后台跑 _review_tools.py 子命令，解析 __JSON__ 结果。"""
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, args, timeout=240):
        super().__init__()
        self.args = args
        self.timeout = timeout

    def run(self):
        try:
            proc = subprocess.run(
                [sys.executable, _TOOL] + self.args,
                cwd=_SMALLTOOLS, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout)
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "exit != 0")[-600:])
            payload = None
            for line in (proc.stdout or "").splitlines():
                if line.startswith("__JSON__"):
                    payload = json.loads(line[len("__JSON__"):])
            if payload is None:
                raise RuntimeError("未解析到 __JSON__ 输出:\n"
                                   + (proc.stdout or "")[-400:])
            self.done_signal.emit(payload)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class ReviewTab(QWidget):
    """复盘工具台页签。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.last_png = ""
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # ── 按钮行 ──
        top = QHBoxLayout()
        self.pick_btn = QPushButton("📋 选股复盘")
        self.pick_btn.clicked.connect(self.run_pick)
        top.addWidget(self.pick_btn)
        self.days = QSpinBox()
        self.days.setRange(3, 30)
        self.days.setValue(6)
        top.addWidget(QLabel("近N日"))
        top.addWidget(self.days)
        self.signal_btn = QPushButton("🩺 信号票巡诊")
        self.signal_btn.clicked.connect(self.run_signal)
        top.addWidget(self.signal_btn)
        self.hold_btn = QPushButton("💼 实仓扫描")
        self.hold_btn.clicked.connect(lambda: self._run(["holdings"]))
        top.addWidget(self.hold_btn)
        self.fed_btn = QPushButton("🏛 加息影响表")
        self.fed_btn.clicked.connect(lambda: self._run(["fedhike"]))
        top.addWidget(self.fed_btn)
        self.ambush_btn = QPushButton("🎯 埋伏扫描")
        self.ambush_btn.clicked.connect(self.run_ambush)
        top.addWidget(self.ambush_btn)
        self.universe = QComboBox()
        self.universe.addItems(["ETF全景", "热门板块"])
        top.addWidget(self.universe)
        top.addStretch()
        self.push_check = QCheckBox("推送企微")
        top.addWidget(self.push_check)
        layout.addLayout(top)

        # ── 状态行 ──
        self.status = QLabel("状态: 待运行（数据=kline_store+腾讯行情+新浪兜底）")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # ── 结果表 ──
        self.table = QTableWidget(0, 8)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.table, 1)

        # ── 底部 ──
        bottom = QHBoxLayout()
        self.note = QLabel("")
        self.note.setWordWrap(True)
        bottom.addWidget(self.note, 1)
        self.open_btn = QPushButton("🖼 打开图片")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self.open_png)
        bottom.addWidget(self.open_btn)
        layout.addLayout(bottom)

    # ── 执行 ──
    def run_pick(self):
        self._run(["pick", "--days", str(self.days.value())])

    def run_signal(self):
        self._run(["signal", "--days", str(self.days.value())])

    def run_ambush(self):
        u = "etf" if self.universe.currentText() == "ETF全景" else "hot_sector"
        self._run(["ambush", "--universe", u])

    def _run(self, args):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("状态: ⏳ 上一个任务还在跑…")
            return
        if not os.path.isfile(_TOOL):
            self.status.setText(
                "状态: ⚠ 找不到引擎 smalltools/_review_tools.py"
                "（exe 分发需把 smalltools/ 与 exe 同级放置）")
            return
        if self.push_check.isChecked():
            args = args + ["--push"]
        self._set_busy(True, args[0])
        self.worker = ReviewWorker(args)
        self.worker.done_signal.connect(self._on_done)
        self.worker.error_signal.connect(self._on_error)
        self.worker.start()

    def _set_busy(self, busy, cmd=""):
        for b in (self.pick_btn, self.signal_btn, self.hold_btn,
                  self.fed_btn, self.ambush_btn):
            b.setEnabled(not busy)
        if busy:
            hint = {"pick": "选股复盘（读台账+拉行情，约1~2分钟）",
                    "signal": "信号票巡诊（近N日逐票基本面+涨跌，约1~2分钟）",
                    "holdings": "实仓扫描（实时PE/PB+主力成本）",
                    "fedhike": "加息影响表生成",
                    "ambush": "埋伏扫描（XML DAG 引擎，约半分钟）"}.get(cmd, cmd)
            self.status.setText("状态: ⏳ 正在运行 %s …" % hint)

    def _on_done(self, res):
        self._set_busy(False)
        if not res.get("ok"):
            self.status.setText("状态: ⚠ " + str(res.get("error") or "执行失败"))
            return
        header = res.get("header") or []
        rows = res.get("rows") or []
        color_cols = set(res.get("color_cols") or [])
        self.table.setColumnCount(max(len(header), 1))
        self.table.setRowCount(0)
        if header:
            self.table.setHorizontalHeaderLabels([str(h) for h in header])
        for ri, r in enumerate(rows):
            i = self.table.rowCount()
            self.table.insertRow(i)
            for c in range(len(header)):
                v = str(r[c]) if c < len(r) and r[c] is not None else ""
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c in color_cols:
                    x = _pct_val(v)
                    if x is not None:
                        item.setForeground(_UP_RED if x > 0 else _DN_GREEN)
                elif "高风险" in v:
                    item.setForeground(_HI_RED)
                elif "低风险" in v:
                    item.setForeground(_LO_GREEN)
                self.table.setItem(i, c, item)
        png = res.get("png") or ""
        self.last_png = png if png and os.path.isfile(png) else ""
        self.open_btn.setEnabled(bool(self.last_png))
        self.note.setText(res.get("note") or "")
        self.status.setText("状态: ✅ %s · %d 行 · 耗时 %ss%s"
                            % (res.get("title", ""), len(rows),
                               res.get("elapsed_s", "?"),
                               " · 已推送企微" if res.get("pushed") else ""))

    def _on_error(self, msg):
        self._set_busy(False)
        self.status.setText("状态: ⚠ 执行失败")
        self.note.setText(msg)

    def open_png(self):
        if self.last_png and os.path.isfile(self.last_png):
            try:
                os.startfile(self.last_png)  # noqa: S606 (Windows)
            except Exception as e:  # noqa: BLE001
                self.status.setText("状态: ⚠ 打开图片失败: %r" % e)
