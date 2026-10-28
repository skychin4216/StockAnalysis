# -*- coding: utf-8 -*-
"""📊 统计与信号（2026-10-26 新增，exe 为主）

两个子页，全部读 smalltools 落的文件 / 用 smalltools 跑，exe 只做展示：
  ① 正确率基线：`data/backtest_accuracy/history.jsonl`（每次 usecase 回测一行，
     三周期+基金 n/正确率/均收益/盈亏比/累计/回撤，并与上一次对比 Δ）
  ② 低位大阳线：`data/_big_yang_scan.json`（`_big_yang_low_pos.py --scan` 的当日扫描：
     涨≥7% + 量比<1.8 + pos60≤-15% = 历史胜率最高档）
"""
import json
import os

from PyQt5.QtCore import QProcess, Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel,
                             QPlainTextEdit, QPushButton, QTabWidget,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from autoquant.gui import py_runner

_UP = QColor("#C62828")
_DN = QColor("#1B7A3D")


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class StatsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.inner = QTabWidget()
        self.inner.addTab(self._build_bt(), "📈 正确率基线")
        self.inner.addTab(self._build_scan(), "🔥 低位大阳线")
        lay.addWidget(self.inner)
        self.st_dir = py_runner.smalltools_dir()
        self.py = py_runner.python_exe()
        self.data = py_runner.data_dir()
        self.reload_bt()
        self.reload_scan()

    # ══════════════════════ 子页1：正确率基线 ══════════════════════
    def _build_bt(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        self.bt_status = QLabel("读 data/backtest_accuracy/history.jsonl")
        self.bt_status.setStyleSheet("color:#666;")
        top.addWidget(self.bt_status, 1)
        self.bt_reload = QPushButton("🔄 重载")
        self.bt_reload.clicked.connect(self.reload_bt)
        top.addWidget(self.bt_reload)
        self.bt_run = QPushButton("▶ 跑一次回测（2020→今 / step=2）")
        self.bt_run.clicked.connect(self.run_bt)
        top.addWidget(self.bt_run)
        v.addLayout(top)

        self.bt_table = QTableWidget(0, 11)
        self.bt_table.setHorizontalHeaderLabels(
            ["时间", "来源", "窗口", "类型", "n", "正确率", "Δ上次",
             "均收益", "盈亏比", "累计", "回撤"])
        self.bt_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.bt_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.bt_table, 3)

        self.bt_log = QPlainTextEdit()
        f = QFont("Consolas")
        f.setPointSize(9)
        self.bt_log.setFont(f)
        self.bt_log.setReadOnly(True)
        self.bt_log.setMaximumBlockCount(2000)
        self.bt_log.setPlaceholderText("跑回测时的输出会显示在这里（约 25~40 分钟，可后台跑）")
        v.addWidget(self.bt_log, 1)
        self.bt_proc = None
        return w

    def reload_bt(self):
        path = os.path.join(self.data or "", "backtest_accuracy", "history.jsonl")
        if not os.path.isfile(path):
            self.bt_status.setText("⚠ 未找到 %s（先跑 _usecase_bt_accuracy.py）" % path)
            return
        entries = []
        try:
            with open(path, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if ln:
                        entries.append(json.loads(ln))
        except Exception as e:  # noqa: BLE001
            self.bt_status.setText("⚠ 解析失败: %r" % (e,))
            return

        # 每个类型上一次的 wr（按时间顺序扫，用于算 Δ）
        prev_wr = {}
        rows = []
        for e in entries:
            win = e.get("window") or {}
            wintxt = "%s→%s step=%s" % (win.get("start"), win.get("end"), win.get("step"))
            for t, s in (e.get("types") or {}).items():
                if not s or not s.get("n"):
                    continue
                wr = s.get("wr")
                delta = None
                if wr is not None and t in prev_wr and prev_wr[t] is not None:
                    delta = wr - prev_wr[t]
                if wr is not None:
                    prev_wr[t] = wr
                rows.append((e.get("ts", "")[:16], e.get("source") or "usecase", wintxt, t,
                             s.get("n"), wr, delta, s.get("avg"), s.get("pf"),
                             s.get("cum"), s.get("mdd")))
        self.bt_table.setRowCount(0)
        for r in rows:
            i = self.bt_table.rowCount()
            self.bt_table.insertRow(i)
            for c, v in enumerate(r):
                txt = "" if v is None else (("%+.1fpp" % v) if c == 6 else str(v))
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter)
                if c in (5, 6, 7, 9):
                    x = _num(v)
                    if x is not None:
                        it.setForeground(_UP if x > 0 else (_DN if x < 0 else QColor("#333")))
                if c == 1 and str(v) != "usecase":
                    it.setForeground(QColor("#888"))
                self.bt_table.setItem(i, c, it)
        last = entries[-1] if entries else {}
        self.bt_status.setText("共 %d 次回测记录 · 最近 %s（%s）· 引擎 %s"
                               % (len(entries), (last.get("ts") or "")[:16],
                                  last.get("source") or "usecase", last.get("engine_fp")))
        if len(entries) > 1 and entries[-2].get("window") != last.get("window"):
            self.bt_status.setText(self.bt_status.text() +
                                   "  ⚠ 窗口/口径与上次不同，Δ 只看方向")

    def run_bt(self):
        if not self.st_dir or not self.py:
            self.bt_status.setText("⚠ 需要 smalltools 目录 + python 解释器")
            return
        script = os.path.join(self.st_dir, "_usecase_bt_accuracy.py")
        self.bt_log.clear()
        self.bt_status.setText("⏳ 回测中（41 个锚点，约 25~40 分钟）…")
        self.bt_proc = QProcess(self)
        self.bt_proc.setWorkingDirectory(self.st_dir)
        self.bt_proc.setProcessChannelMode(QProcess.MergedChannels)
        self.bt_proc.setEnvironment([("%s=%s" % (k, v))
                                     for k, v in py_runner.make_env().items()])
        self.bt_proc.readyReadStandardOutput.connect(self._bt_out)
        self.bt_proc.finished.connect(lambda c, s: (self.bt_status.setText(
            "✅ 回测结束 exit=%s" % c), self.reload_bt()))
        self.bt_proc.start(self.py, [script, "--start", "2020-01-01", "--step", "2"])

    def _bt_out(self):
        raw = bytes(self.bt_proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self.bt_log.appendPlainText(line.rstrip())
        self.bt_log.verticalScrollBar().setValue(self.bt_log.verticalScrollBar().maximum())

    # ══════════════════════ 子页2：低位大阳线扫描 ══════════════════════
    def _build_scan(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        top.addWidget(QLabel("涨幅≥"))
        self.sp_pct = QDoubleSpinBox()
        self.sp_pct.setRange(3, 20)
        self.sp_pct.setValue(7.0)
        self.sp_pct.setSuffix(" %")
        top.addWidget(self.sp_pct)
        top.addWidget(QLabel("量比<"))
        self.sp_vr = QDoubleSpinBox()
        self.sp_vr.setRange(0.5, 5.0)
        self.sp_vr.setSingleStep(0.1)
        self.sp_vr.setValue(1.8)
        top.addWidget(self.sp_vr)
        top.addWidget(QLabel("距60日高≤"))
        self.sp_pos = QDoubleSpinBox()
        self.sp_pos.setRange(-80, 0)
        self.sp_pos.setValue(-15)
        self.sp_pos.setSuffix(" %")
        top.addWidget(self.sp_pos)
        self.scan_btn = QPushButton("🔍 扫描当日")
        self.scan_btn.clicked.connect(self.run_scan)
        top.addWidget(self.scan_btn)
        top.addStretch(1)
        self.scan_reload = QPushButton("🔄 重载结果")
        self.scan_reload.clicked.connect(self.reload_scan)
        top.addWidget(self.scan_reload)
        v.addLayout(top)

        self.scan_status = QLabel("历史口径：低位(≤-15%)+缩量+非涨停 f5 涨率 57.8%；"
                                 "深跌(≤-30%) 60.6%、盈亏比 1.79；放量≥1.8 降到 49%")
        self.scan_status.setStyleSheet("color:#666;")
        v.addWidget(self.scan_status)

        self.scan_table = QTableWidget(0, 8)
        self.scan_table.setHorizontalHeaderLabels(
            ["代码", "名称", "涨幅", "量比", "距60高", "距250高", "振幅", "备注"])
        self.scan_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        v.addWidget(self.scan_table, 1)
        self.scan_proc = None
        return w

    def run_scan(self):
        if not self.st_dir or not self.py:
            self.scan_status.setText("⚠ 需要 smalltools 目录 + python 解释器")
            return
        script = os.path.join(self.st_dir, "_big_yang_low_pos.py")
        self.scan_status.setText("⏳ 扫描中（加载 kline_store 约 20s）…")
        self.scan_proc = QProcess(self)
        self.scan_proc.setWorkingDirectory(self.st_dir)
        self.scan_proc.setProcessChannelMode(QProcess.MergedChannels)
        self.scan_proc.setEnvironment([("%s=%s" % (k, v))
                                       for k, v in py_runner.make_env().items()])
        self.scan_proc.finished.connect(lambda c, s: self.reload_scan())
        self.scan_proc.start(self.py, [script, "--scan",
                                       "--min-pct", str(self.sp_pct.value()),
                                       "--max-vr", str(self.sp_vr.value()),
                                       "--max-pos", str(self.sp_pos.value())])

    def reload_scan(self):
        path = os.path.join(self.data or "", "_big_yang_scan.json")
        if not os.path.isfile(path):
            self.scan_status.setText("⚠ 未找到 %s（点「🔍 扫描当日」）" % path)
            return
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.scan_status.setText("⚠ 解析失败: %r" % (e,))
            return
        rows = obj.get("rows") or []
        p = obj.get("params") or {}
        self.scan_table.setRowCount(0)
        for r in rows:
            deep = (r.get("dd250") or 0) <= -30
            note = "深跌档(60.6%)" if deep else "低位档(57.8%)"
            vals = [r.get("code"), r.get("name"), "%.2f%%" % (r.get("pct") or 0),
                    "%.2f" % (r.get("vr") or 0), "%.1f%%" % (r.get("pos60") or 0),
                    "%.1f%%" % (r.get("dd250") or 0), "%.2f%%" % (r.get("amp") or 0), note]
            i = self.scan_table.rowCount()
            self.scan_table.insertRow(i)
            for c, v in enumerate(vals):
                it = QTableWidgetItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if c == 2:
                    it.setForeground(_UP)
                if c == 7 and "深跌" in str(v):
                    it.setForeground(QColor("#E53935"))
                self.scan_table.setItem(i, c, it)
        self.scan_status.setText(
            "锚点 %s · 命中 %d 只 · 参数 涨≥%.0f%% / 量比<%.1f / pos60≤%.0f%%"
            % (obj.get("asof"), len(rows), p.get("min_pct") or 0,
               p.get("max_vr") or 0, p.get("max_pos") or 0))
