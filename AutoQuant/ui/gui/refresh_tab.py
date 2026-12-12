# -*- coding: utf-8 -*-
"""四周期刷新（2026-10-26 新增，exe 为主）

等价 APK「我的工作台 → 选股 → 刷新」：一键跑 短线/中线/长线/基金 四条 usecase，
实时日志 + 结果表。算法全部在 smalltools（引擎 = `quad_refresh.py`，与 APK 同一份 XML usecase），
exe 只负责编排与展示。
"""
import json
import os
import sys

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel,
                             QPlainTextEdit, QPushButton, QSplitter,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ui.gui import py_runner
from util.code_name import resolve_name  # 2026-12-13 统一补名

_TYPES = ["短线", "中线", "长线", "基金"]


class RefreshTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self._last_asof = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)

        top = QHBoxLayout()
        top.addWidget(QLabel("周期:"))
        self.checks = {}
        for t in _TYPES:
            cb = QCheckBox(t)
            cb.setChecked(True)
            self.checks[t] = cb
            top.addWidget(cb)
        self.common_cb = QCheckBox("先跑 common 公共研判（慢，最贴生产）")
        top.addWidget(self.common_cb)
        top.addStretch(1)
        self.run_btn = QPushButton("▶ 开始刷新")
        self.run_btn.clicked.connect(self.start)
        top.addWidget(self.run_btn)
        self.stop_btn = QPushButton("■ 停止")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        top.addWidget(self.stop_btn)
        self.clear_btn = QPushButton("◻ 清空日志")
        self.clear_btn.clicked.connect(lambda: self.log.clear())
        top.addWidget(self.clear_btn)
        self.reload_btn = QPushButton("读上次结果")
        self.reload_btn.clicked.connect(lambda: self.load_result(""))
        top.addWidget(self.reload_btn)
        lay.addLayout(top)

        self.status = QLabel("就绪 · 引擎 = smalltools/workbench/quad_refresh.py（与 APK 同一份 usecase XML）")
        self.status.setStyleSheet("color:#666;")
        lay.addWidget(self.status)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["类型", "代码", "名称", "评分", "现价", "备注"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        split.addWidget(self.table)

        self.log = QPlainTextEdit()
        f = QFont("Consolas")
        f.setPointSize(9)
        self.log.setFont(f)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        split.addWidget(self.log)
        split.setSizes([260, 380])
        lay.addWidget(split, 1)

        self._check_env()

    # ────────────────────────── 环境 ──────────────────────────
    def _check_env(self):
        self.st_dir = py_runner.smalltools_dir()
        self.py = py_runner.python_exe()
        if not self.st_dir:
            self.status.setText("未找到 smalltools 目录（exe 需与仓库同级部署）")
            self.run_btn.setEnabled(False)
        elif not self.py:
            self.status.setText("未找到 python 解释器（exe 模式需要一个 python 在 PATH 里）")
            self.run_btn.setEnabled(False)
        else:
            self.status.setText("就绪 · smalltools=%s · python=%s" % (self.st_dir, self.py))
        self.load_result("")

    # ────────────────────────── 执行 ──────────────────────────
    def start(self):
        types = [t for t in _TYPES if self.checks[t].isChecked()]
        if not types:
            self.status.setText("请至少勾选一个周期")
            return
        script = os.path.join(self.st_dir, "workbench/quad_refresh.py")
        args = [script, "--types", ",".join(types)]
        if self.common_cb.isChecked():
            args.append("--common")
        # 启动诊断：把实际用的解释器和脚本路径打到日志，便于 exe 部署排错
        self.log.appendPlainText("$ %s %s" % (self.py, " ".join(args)))
        if not os.path.isfile(script):
            self.status.setText("找不到引擎脚本: %s" % script)
            self.log.appendPlainText("✗ 引擎脚本不存在，请确认 exe 与仓库 smalltools 同级部署")
            return
        self.status.setText("⏳ 正在执行 %s …（加载 kline_store 约 20s）" % "/".join(types))
        self.table.setRowCount(0)
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(self.st_dir)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        env = py_runner.make_env()
        penv = QProcessEnvironment.systemEnvironment()
        for k, v in env.items():
            penv.insert(k, v)
        self.proc.setProcessEnvironment(penv)
        # Windows：禁止子进程弹控制台/PowerShell 黑窗口
        if sys.platform == "win32":
            try:
                def _no_window(proc_args):
                    si = proc_args.startupInfo()
                    si.dwFlags |= 0x00000001  # STARTF_USESHOWWINDOW
                    si.wShowWindow = 0        # SW_HIDE
                    proc_args.setStartupInfo(si)
                self.proc.setCreateProcessArgumentsModifier(_no_window)
            except Exception:  # noqa: BLE001
                pass
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_done)
        def _on_proc_error(e):
            # 窗口关闭后 QProcess 的 errorOccurred 仍可能回调；此时 C++ 控件已销毁，
            # 直接 setText 会抛 RuntimeError（冒烟退出时刷一条未处理异常）。
            try:
                self.status.setText("QProcess 错误: %s" % e)
                self.log.appendPlainText("✗ QProcess 错误: %s（解释器=%s）" % (e, self.py))
            except RuntimeError:
                pass
        self.proc.errorOccurred.connect(_on_proc_error)
        self.proc.start(self.py, args)
        self.run_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.log.appendPlainText("… 已终止")
            self.status.setText("已终止")

    def _on_out(self):
        raw = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self.log.appendPlainText(line.rstrip())
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _on_done(self, code, _status):
        self.run_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status.setText("执行结束（exit=%s）" % code)
        self.load_result("")

    # ────────────────────────── 结果 ──────────────────────────
    def load_result(self, _x=""):
        d = py_runner.data_dir()
        if not d:
            return
        folder = os.path.join(d, "quad_refresh")
        if not os.path.isdir(folder):
            return
        files = sorted((f for f in os.listdir(folder) if f.endswith(".json")), reverse=True)
        if not files:
            return
        path = os.path.join(folder, files[0])
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("读结果失败: %r" % (e,))
            return
        rows = []
        for t, picks in (obj.get("types") or {}).items():
            for p in picks or []:
                rows.append((t, p.get("code") or "", resolve_name(p.get("code"), fallback=p.get("name")),
                             p.get("score"), p.get("price"), p.get("reason") or ""))
        self.table.setRowCount(0)
        for r in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            for c, v in enumerate(r):
                it = QTableWidgetItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if c == 0:
                    it.setForeground(QColor("#1565C0"))
                self.table.setItem(i, c, it)
        self._last_asof = obj.get("asof") or ""
        self.status.setText("结果 %s · 大盘 %s · %d 条 · 耗时 %ss"
                            % (self._last_asof, obj.get("state"), len(rows),
                               obj.get("elapsed_s")))
