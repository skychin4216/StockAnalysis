# -*- coding: utf-8 -*-
"""后台守护总控 Tab（2026-09-19 新增）。

背景：守护有 4 个（publish / scan / holdings_flow / bridge），此前只能靠命令行
ps1 或 codebuddy skill 管；exe 里只能看到「选股推送」那一个（旧 `DaemonTab` 嵌在
选股建仓页、且按钮被 hide）。

本 Tab 是**统一控制层的 exe 前端**：所有操作都走 `smalltools/daemon/daemon_ctl.py`
（与 codebuddy skill、命令行**同一实现**，避免三套逻辑漂移）。

功能：
  · 4 守护状态表：状态灯 / PID / 心跳（含 stale=疑假死判定，按交易时段动态阈值）
  · 启动 / 停止 / 重启（全部 或 选中行）
  · 日志查看（下拉选守护，随状态一起 10 秒自动刷新）
  · 指令发送（如给 publish 发 once = 立刻跑一轮）
"""
import os
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout,
                             QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)
from util.code_name import resolve_name  # 2026-12-13 统一补名

# smalltools 目录：gui -> ui -> AutoQuant -> StockAnalysis/smalltools
_SMALLTOOLS_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'smalltools'))

_STATE_TEXT = {
    "running": "运行中",
    "stale": "🟡 心跳超时(疑假死)",
    "stopped": "⚪ 未运行",
}
_STATE_COLOR = {"running": "#2ecc71", "stale": "#f1c40f", "stopped": "#9aa0a6"}
_COLS = ["守护", "状态", "PID", "日志心跳", "说明"]


def _load_daemon_ctl():
    """加载 smalltools.daemon._daemon_ctl（frozen 已收集；源码模式补 sys.path）。"""
    try:
        from util import bootstrap as _bs_path # noqa: PLC0415
        _bs_path.ensure_path()
    except Exception:
        pass
    if "_daemon_ctl" not in sys.modules:
        try:
            from daemon import daemon_ctl as _daemon_ctl # noqa: PLC0415  (frozen: PyInstaller 已收集)
        except ImportError:
            if os.path.isdir(_SMALLTOOLS_DIR) and _SMALLTOOLS_DIR not in sys.path:
                sys.path.insert(0, _SMALLTOOLS_DIR)
            from daemon import daemon_ctl as _daemon_ctl # noqa: PLC0415
    return sys.modules["_daemon_ctl"]


class DaemonCenterTab(QWidget):
    """4 个后台守护的统一面板。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._timer = QTimer(self)
        self._timer.setInterval(10000)
        self._timer.timeout.connect(self.refresh)
        self._init_ui()
        # 2026-10-29 启动提速：refresh() 要起子进程问 _daemon_ctl status（约 3~5s），
        # 构造时同步做会拖住主窗口构建 → 延后到事件循环空闲时再拉。
        QTimer.singleShot(1500, self.refresh)

    # ── UI ────────────────────────────────────────────────
    def _init_ui(self):
        layout = QVBoxLayout(self)

        tip = QLabel(
            "后台守护总控（与 codebuddy skill / 命令行共用 smalltools/daemon/daemon_ctl.py）：\n"
            "· publish 盘段推送（选股/情报/复盘）   · scan 盘中情报扫描（快讯/研报/亚太）\n"
            "· holdings_flow 持仓+板块资金流监控   · bridge 手机桥（本机API+COS中继）\n"
            "「心跳超时」按交易时段动态判定（盘中 20 分钟 / 盘后 3 小时 / 非交易日 4 小时），\n"
            "非交易时段守护本来就安静，不会误报。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa0a6;")
        layout.addWidget(tip)

        # 控制行
        ctl = QHBoxLayout()
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        ctl.addWidget(self.refresh_btn)
        self.auto_chk = QCheckBox("⏰ 自动刷新(10s)")
        self.auto_chk.toggled.connect(self._on_auto_toggled)
        ctl.addWidget(self.auto_chk)
        ctl.addStretch()
        for text, slot, tip_ in (
                ("▶ 全部启动", self.start_all, "启动 4 个守护（已在运行的不动）"),
                ("⏹ 全部停止", self.stop_all, "停止 4 个守护"),
                ("▶ 启动选中", self.start_sel, "启动表格中选中行的守护"),
                ("⏹ 停止选中", self.stop_sel, "停止表格中选中行的守护"),
                ("🔁 重启选中", self.restart_sel, "重启选中行的守护（改代码后加载新逻辑）")):
            b = QPushButton(text)
            b.setToolTip(tip_)
            b.clicked.connect(slot)
            ctl.addWidget(b)
        layout.addLayout(ctl)

        # 状态表
        self.table = QTableWidget(0, len(_COLS))
        self.table.setHorizontalHeaderLabels(_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        layout.addWidget(self.table, 1)

        # 日志区
        log_box = QGroupBox("📄 日志")
        log_layout = QVBoxLayout(log_box)
        log_row = QHBoxLayout()
        log_row.addWidget(QLabel("守护："))
        self.log_pick = QComboBox()
        log_row.addWidget(self.log_pick)
        self.log_btn = QPushButton("刷新日志")
        self.log_btn.clicked.connect(self.refresh_log)
        log_row.addWidget(self.log_btn)
        log_row.addStretch()
        log_layout.addLayout(log_row)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        log_layout.addWidget(self.log_view, 1)
        layout.addWidget(log_box, 1)

        # 指令区
        cmd_box = QGroupBox("⌨ 给守护发指令")
        cmd_layout = QHBoxLayout(cmd_box)
        self.cmd_input = QLineEdit()
        self.cmd_input.setPlaceholderText(
            "例：once（立刻跑一轮） / reload（重载配置） / 其它自定义指令 —— 回车或点发送")
        self.cmd_input.returnPressed.connect(self.send_cmd)
        cmd_layout.addWidget(self.cmd_input, 1)
        self.cmd_btn = QPushButton("发送")
        self.cmd_btn.clicked.connect(self.send_cmd)
        cmd_layout.addWidget(self.cmd_btn)
        layout.addWidget(cmd_box)

        self.status_label = QLabel("就绪")
        self.status_label.setStyleSheet("color:#9aa0a6;")
        layout.addWidget(self.status_label)

    # ── 状态 ──────────────────────────────────────────────
    def refresh(self):
        try:
            ctl = _load_daemon_ctl()
            rows = ctl.status_all()
        except Exception as e:  # noqa: BLE001
            self.status_label.setText("无法加载 _daemon_ctl：%s" % e)
            return
        self._rows = rows or []
        if self.log_pick.count() != len(self._rows):
            self.log_pick.clear()
            for r in self._rows:
                self.log_pick.addItem(resolve_name(r.get("code") or r.get("secid"), fallback=r.get("name")))
        self.table.setRowCount(len(self._rows))
        for i, r in enumerate(self._rows):
            st = r.get("state") or "stopped"
            age = r.get("log_age_min")
            hb = ("%.1f 分钟前（%s）" % (age, r.get("log_mtime") or "")
                  if isinstance(age, (int, float)) else "—")
            cells = [resolve_name(r.get("code") or r.get("secid"), fallback=r.get("name")), _STATE_TEXT.get(st, st),
                     str(r.get("pid") or "—"), hb, r.get("desc") or ""]
            for j, txt in enumerate(cells):
                item = QTableWidgetItem(txt)
                if j == 1:
                    item.setForeground(__import__("PyQt5.QtGui", fromlist=["QColor"])
                                       .QColor(_STATE_COLOR.get(st, "#9aa0a6")))
                self.table.setItem(i, j, item)
        self.table.resizeColumnsToContents()
        n_run = sum(1 for r in self._rows if r.get("state") == "running")
        n_stale = sum(1 for r in self._rows if r.get("state") == "stale")
        self.status_label.setText("共 %d 个守护：运行 %d，疑假死 %d，未运行 %d"
                                  % (len(self._rows), n_run, n_stale,
                                     len(self._rows) - n_run - n_stale))
        if self.auto_chk.isChecked():
            self.refresh_log()

    def refresh_log(self):
        name = self.log_pick.currentText()
        if not name:
            return
        try:
            ctl = _load_daemon_ctl()
            ds = ctl.resolve(name)
            d = (ds[0] if isinstance(ds, (list, tuple)) and ds else ds) or {}
            tag = (d.get("tag") if isinstance(d, dict) else None) or name
            lines = ctl._tail(ctl._log_file(tag), 400)   # _tail 返回 list[str]
            if isinstance(lines, (list, tuple)):
                lines = "\n".join(str(x) for x in lines)
            self.log_view.setPlainText(lines or "")
            self.log_view.verticalScrollBar().setValue(
                self.log_view.verticalScrollBar().maximum())
        except Exception as e:  # noqa: BLE001
            self.log_view.setPlainText("读取日志失败：%s" % e)

    def _on_auto_toggled(self, on):
        if on:
            self._timer.start()
        else:
            self._timer.stop()

    def _on_row_selected(self):
        i = self.table.currentRow()
        if 0 <= i < self.log_pick.count():
            self.log_pick.setCurrentIndex(i)
            self.refresh_log()

    # ── 操作 ──────────────────────────────────────────────
    def _do(self, action, names, done_msg):
        """action: 'start' | 'stop' | 'restart'（对每个名字执行）。"""
        try:
            ctl = _load_daemon_ctl()
        except Exception as e:  # noqa: BLE001
            self.status_label.setText("无法加载 _daemon_ctl：%s" % e)
            return
        errs = []
        for n in names:
            try:
                for d in ctl.resolve(n):        # resolve 返回 list（all/空 = 全部）
                    if action in ("stop", "restart"):
                        ctl.stop_one(d)
                    if action in ("start", "restart"):
                        ctl.start_one(d)
            except Exception as e:  # noqa: BLE001
                errs.append("%s: %s" % (n, e))
        self.refresh()
        self.status_label.setText(("" + "; ".join(errs)) if errs else done_msg)

    def _all_names(self):
        return [r.get("name") for r in self._rows if r.get("name")]

    def _sel_names(self):
        i = self.table.currentRow()
        return [self._rows[i]["name"]] if 0 <= i < len(self._rows) else []

    def start_all(self):
        self._do("start", self._all_names(), "已启动全部守护")

    def stop_all(self):
        self._do("stop", self._all_names(), "已停止全部守护")

    def start_sel(self):
        names = self._sel_names()
        self._do("start", names, "已启动 %s" % ", ".join(names) if names else "未选中行")

    def stop_sel(self):
        names = self._sel_names()
        self._do("stop", names, "已停止 %s" % ", ".join(names) if names else "未选中行")

    def restart_sel(self):
        names = self._sel_names()
        self._do("restart", names, "已重启 %s" % ", ".join(names) if names else "未选中行")

    def send_cmd(self):
        name = self.log_pick.currentText()
        text = self.cmd_input.text().strip()
        if not name or not text:
            return
        try:
            ctl = _load_daemon_ctl()
            r = ctl.send_cmd(name, text)        # send_cmd 收 name(str) 而非守护对象
            self.status_label.setText("已给 %s 发送指令：%s（%s）"
                                      % (name, text, (r or {}).get("msg") or ""))
            self.cmd_input.clear()
            QTimer.singleShot(1200, self.refresh_log)
        except Exception as e:  # noqa: BLE001
            self.status_label.setText("发送失败：%s" % e)

    # ── 生命周期 ──────────────────────────────────────────
    def shutdown(self):
        """关窗时只停刷新定时器；守护是**独立常驻进程**，不随 exe 退出。"""
        self._timer.stop()
