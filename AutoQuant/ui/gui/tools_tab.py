# -*- coding: utf-8 -*-
"""通用命令表页（2026-12-16）：一表跑任意 smalltools 脚本 / gradle / adb / git。

定位：**宿主无关的组件**。
  · 本页只做「渲染命令表 → 跑进程 → 显示输出」，不含任何 StockAnalysis 业务逻辑；
  · 命令清单来自 `ui.gui.tool_commands`（内置 + 仓库 data/tool_commands.json +
    环境变量 AQ_TOOL_COMMANDS 指向的外部表），所以别的 exe / 别的项目可以挂自己的
    命令表进来，同一个页面合并展示 —— 将来「主 UI 包含很多 exe」时，
    组件原样搬走、命令表文件跟着走即可。

纪律（沿用 exe-uia-selftest / apk-ui-style）：
  · 先画页面再加载数据（构造即完成 UI，数据在 QTimer.singleShot(0) 里读）；
  · 控件高度只包住文字（按钮 minHeight 30），不铺满不撑高；
  · 子进程统一走 QProcess（cwd 先设再 start，.bat 经 cmd.exe /c，隐藏控制台窗口）。
"""
import os

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)


class ToolsTab(QWidget):
    """命令表 = 分组 | 名称 | 说明 | 运行；下方命令预览 + 日志。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_finished)
        self._busy = False
        self._cmds = []
        self._cur = None
        self._init_ui()
        QTimer.singleShot(0, self.reload)

    # ── UI ──────────────────────────────────────────────────────────
    def _init_ui(self):
        v = QVBoxLayout(self)

        title = QLabel("🧰 通用命令表（任意 smalltools 脚本 / gradle / adb / git）")
        title.setStyleSheet("font-weight:bold;color:#FFD54F;font-size:13px;")
        v.addWidget(title)

        self.info = QLabel("正在读取命令表…")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#90A4AE;font-size:11px;")
        v.addWidget(self.info)

        bar = QHBoxLayout()
        self.btn_reload = QPushButton("🔄 重新加载")
        self.btn_reload.clicked.connect(self.reload)
        self.btn_reload.setMinimumHeight(30)
        self.btn_selfcheck = QPushButton("🔍 环境自检")
        self.btn_selfcheck.setMinimumHeight(30)
        self.btn_selfcheck.clicked.connect(self.selfcheck)
        # 2026-12-17：运行按钮上移到环境自检之后（不再在底部另起一行）
        self.btn_run = QPushButton("▶ 运行")
        self.btn_run.setMinimumHeight(30)
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.run_cur)
        bar.addWidget(self.btn_reload)
        bar.addWidget(self.btn_selfcheck)
        bar.addWidget(self.btn_run)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("过滤")
        self.filter_edit.setMinimumHeight(30)
        self.filter_edit.setMaximumWidth(64)   # 2026-12-17：搜索框不铺满，最多约4字宽
        self.filter_edit.textChanged.connect(self._render)
        bar.addWidget(self.filter_edit)
        bar.addStretch(1)
        v.addLayout(bar)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["分组", "名称", "说明"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._on_pick)
        v.addWidget(self.table, 1)

        run_row = QHBoxLayout()
        self.cmd_preview = QLabel("选中一条命令查看完整命令行")
        self.cmd_preview.setWordWrap(True)
        self.cmd_preview.setStyleSheet("color:#B0BEC5;font-size:11px;")
        run_row.addWidget(self.cmd_preview, 1)
        # 2026-12-17：运行按钮已移到顶部 bar（环境自检之后）
        v.addLayout(run_row)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#2ecc71;font-size:11px;")
        v.addWidget(self.status)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setPlaceholderText("命令输出会实时出现在这里…")
        v.addWidget(self.log, 1)

    # ── 数据 ────────────────────────────────────────────────────────
    def reload(self):
        try:
            from ui.gui import tool_commands as tc
        except Exception as e:                               # noqa: BLE001
            self.info.setText("命令表模块不可用：%s" % e)
            return
        self._cmds, srcs = tc.load_commands()
        self.info.setText("已加载来源：%s" % " · ".join(srcs))
        self._render()

    def _filtered(self):
        kw = (self.filter_edit.text() or "").strip().lower()
        if not kw:
            return list(self._cmds)
        out = []
        for c in self._cmds:
            blob = " ".join([str(c.get("group", "")), str(c.get("name", "")),
                              str(c.get("desc", ""))]).lower()
            if kw in blob:
                out.append(c)
        return out

    def selfcheck(self):
        """环境自检：把占位符解析结果直接摊开（exe 里最常见的坑是路径解析）。"""
        try:
            from ui.gui import tool_commands as tc
        except Exception as e:                               # noqa: BLE001
            self.status.setText("❌ 模块不可用：%s" % e)
            return
        ph = tc.placeholders()
        lines = ["环境自检（占位符解析）"]
        for k in ("{python}", "{repo}", "{smalltools}", "{data}", "{adb}"):
            val = ph.get(k) or "(未解析)"
            ok = "" if val.startswith("(") else ("✅" if os.path.exists(val) or k == "{python}" else "⚠")
            lines.append("  %-12s %s %s" % (k, ok, val))
        lines.append("  命令条数 = %d" % len(self._cmds))
        try:
            import sys
            lines.append("  frozen    = %s" % getattr(sys, "frozen", False))
            lines.append("  exe 目录  = %s" % os.path.dirname(sys.executable))
        except Exception:                                    # noqa: BLE001
            pass
        self.log.appendPlainText("\n" + "\n".join(lines))
        self.status.setText("✅ 环境自检完成（详情见下方日志）")
        self.status.setStyleSheet("color:#2ecc71;font-size:11px;")

    def _render(self):
        rows = self._filtered()
        self.table.setRowCount(len(rows))
        for i, c in enumerate(rows):
            g = QTableWidgetItem(str(c.get("group", "")))
            n = QTableWidgetItem(str(c.get("name", "")))
            d = QTableWidgetItem(str(c.get("desc", "")))
            if c.get("danger"):
                n.setForeground(QColor("#ff5252"))
            self.table.setItem(i, 0, g)
            self.table.setItem(i, 1, n)
            self.table.setItem(i, 2, d)
            n.setData(Qt.UserRole, c)        # 整条命令挂在「名称」列上
        self._on_pick()

    def _on_pick(self):
        row = self.table.currentRow()
        if row < 0:
            self._cur = None
            self.btn_run.setEnabled(False)
            self.cmd_preview.setText("选中一条命令查看完整命令行")
            return
        item = self.table.item(row, 1)
        self._cur = item.data(Qt.UserRole) if item is not None else None
        if not self._cur:
            self.btn_run.setEnabled(False)
            return
        argv = " ".join(str(a) for a in (self._cur.get("argv") or []))
        cwd = str(self._cur.get("cwd") or "")
        self.cmd_preview.setText("命令：%s%s" % (argv, ("    [cwd=%s]" % cwd) if cwd else ""))
        self.btn_run.setEnabled(not self._busy)
        if self._cur.get("danger"):
            self.btn_run.setStyleSheet("color:#ff5252;font-weight:bold;")
            self.btn_run.setText("▶ 运行（高风险）")
        else:
            self.btn_run.setStyleSheet("")
            self.btn_run.setText("▶ 运行")

    # ── 执行 ────────────────────────────────────────────────────────
    def run_cur(self):
        if self._busy or not self._cur:
            return
        if self._cur.get("danger"):
            ret = QMessageBox.question(
                self, "确认执行",
                "该命令属于高风险操作，确认执行？\n\n%s" % " ".join(
                    str(a) for a in (self._cur.get("argv") or [])),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ret != QMessageBox.Yes:
                return
        try:
            from ui.gui import tool_commands as tc
            from ui.gui import py_runner as _pr
        except Exception as e:                               # noqa: BLE001
            self.status.setText("❌ 模块不可用：%s" % e)
            return
        ph = tc.placeholders()
        argv = tc.build_argv(self._cur, ph)
        if not argv:
            self.status.setText("❌ 命令为空")
            return
        cwd = tc.expand(str(self._cur.get("cwd") or ""), ph)
        if cwd and not os.path.isdir(cwd):
            cwd = ph.get("{repo}") or ""
        self._busy = True
        self.btn_run.setEnabled(False)
        self.btn_reload.setEnabled(False)
        self.status.setText("⏳ 运行中：%s" % self._cur.get("name", ""))
        self.log.appendPlainText("\n$ %s" % " ".join(argv))
        if cwd:
            self.proc.setWorkingDirectory(cwd)      # 必须在 start() 之前
        try:
            _pr.hide_qprocess_window(self.proc)
            penv = QProcessEnvironment.systemEnvironment()
            for k, v in _pr.make_env().items():
                penv.insert(k, v)
            self.proc.setProcessEnvironment(penv)
        except Exception:                              # noqa: BLE001
            pass
        self.proc.start(argv[0], argv[1:])

    def _on_out(self):
        raw = self.proc.readAllStandardOutput().data().decode("utf-8", "replace")
        if raw:
            self.log.appendPlainText(raw.rstrip())

    def _on_finished(self, code, status):
        self._busy = False
        self.btn_reload.setEnabled(True)
        self.btn_run.setEnabled(self._cur is not None)
        ok = (code == 0)
        self.status.setText(("✅ 完成（rc=%d）" % code) if ok else ("❌ 失败（rc=%d）" % code))
        self.status.setStyleSheet("color:%s;font-size:11px;" % ("#2ecc71" if ok else "#ff5252"))
