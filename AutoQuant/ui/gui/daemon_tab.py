# -*- coding: utf-8 -*-
"""选股推送守护面板（exe 内嵌于「选股建仓」页）。

统一口径（2026-11-07）：
- 此前本面板用「进程内 QThread 跑 _publish_candidates.daemon_serve」，
  与 daemon_center_tab（守护总控，经 smalltools/daemon/daemon_ctl.py 拉起**独立常驻进程**）
  **同时控制 publish** → 会双开、每 15 分钟跑两轮选股推送。
- 现统一：本面板与「守护总控」**共用同一套独立常驻进程**（daemon_ctl.py），
  二者只是同一 publish 守护的两个前端，不再各跑一份。
- exe 启动**不会**自动 spawn 任何守护；需用户在面板点「▶ 启动守护」，或由 CLI/计划任务拉起。
  （守护进程是独立 python 进程，exe 退出不随其退出。）
"""
import os
import sys
import time

from PyQt5.QtCore import QThread, pyqtSignal, Qt, QTimer
from PyQt5.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)

# smalltools 目录：gui -> ui -> AutoQuant -> StockAnalysis/smalltools
_SMALLTOOLS_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'smalltools'))


def _load_ctl():
    """加载 smalltools 的 daemon_ctl（frozen 已收集；源码模式补 sys.path）。"""
    try:
        from util import bootstrap as _bs_path # noqa: PLC0415
        _bs_path.ensure_path()
    except Exception:
        pass
    try:
        from daemon import daemon_ctl as _daemon_ctl # noqa: PLC0415  (frozen: PyInstaller 已收集)
    except ImportError:
        if os.path.isdir(_SMALLTOOLS_DIR) and _SMALLTOOLS_DIR not in sys.path:
            sys.path.insert(0, _SMALLTOOLS_DIR)
        from daemon import daemon_ctl as _daemon_ctl # noqa: PLC0415
    return _daemon_ctl


_PUBLISH = "publish"


class _OnceWorker(QThread):
    """单轮推送：独立子进程跑一次 publish_candidates.py（不带 --daemon），不影响常驻守护。"""
    log_signal = pyqtSignal(str)
    state_signal = pyqtSignal(str)

    def run(self):
        try:
            import subprocess
            self.log_signal.emit("[单轮] 启动一次性选股推送（不影响常驻守护）…")
            self.state_signal.emit("正在执行一轮选股推送…")
            proc = subprocess.run(
                [sys.executable, "publish_candidates.py"],
                cwd=_SMALLTOOLS_DIR, capture_output=True, text=True,
                encoding="utf-8", timeout=600, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000))
            tail = (proc.stdout or proc.stderr or "")[-800:]
            if proc.returncode == 0:
                self.log_signal.emit("[单轮] 完成: " + tail)
                self.state_signal.emit("单轮推送完成")
            else:
                self.log_signal.emit("[单轮] 失败(%d): %s" % (proc.returncode, tail))
                self.state_signal.emit("单轮推送失败")
        except Exception as e:  # noqa: BLE001
            self.log_signal.emit("[单轮] 异常: %s" % e)
            self.state_signal.emit("单轮推送异常")


class DaemonTab(QWidget):
    """选股推送守护面板 —— 统一经 daemon_ctl.py 控制独立常驻进程（与 守护总控 同一套）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_status)
        self._init_ui()
        # 2026-12-22：exe 不自动刷新（由所在页手动刷新）

    def _init_ui(self):
        layout = QVBoxLayout(self)

        tip = QLabel(
            "选股推送守护（publish）：与「守护总控」共用同一套独立常驻进程\n"
            "（smalltools/daemon/daemon_ctl.py，盘段每 10 分钟一轮选股 → 微信推送 + 上传 COS，\n"
            "APK「PC候选 / 远程」实时可见）。本面板与守护总控只是同一守护的两个前端，不会双开。\n"
            "exe 启动不会自动拉起守护；退出 exe 也不影响已在跑的守护进程。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8A8F98; font-size:11px;")
        layout.addWidget(tip)

        ctl = QHBoxLayout()
        self.status_label = QLabel("● 未启动")
        self.status_label.setStyleSheet("font-weight:bold;")
        ctl.addWidget(self.status_label)
        ctl.addStretch()
        self.start_btn = QPushButton("▶ 启动守护")
        self.start_btn.clicked.connect(self.start_daemon)
        ctl.addWidget(self.start_btn)
        self.stop_btn = QPushButton("⏹ 停止守护")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_daemon)
        ctl.addWidget(self.stop_btn)
        self.once_btn = QPushButton("单轮推送")
        self.once_btn.setToolTip("独立子进程跑一次选股推送（不影响常驻守护）")
        self.once_btn.clicked.connect(self.run_once)
        ctl.addWidget(self.once_btn)
        self.refresh_btn = QPushButton("刷新状态")
        self.refresh_btn.clicked.connect(self._refresh_status)
        ctl.addWidget(self.refresh_btn)
        layout.addLayout(ctl)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        layout.addWidget(self.log_view, 1)

    # ── 控制（统一经 _daemon_ctl）───────────────────────────
    def start_daemon(self):
        try:
            ctl = _load_ctl()
            d = ctl.BY_NAME[_PUBLISH]
            if ctl._alive(ctl._read_pid(_PUBLISH)):
                self.log_view.appendPlainText("守护已在运行")
            else:
                ctl.start_one(d)
                self.log_view.appendPlainText("已提交启动 publish 守护（独立进程）")
        except Exception as e:  # noqa: BLE001
            self.log_view.appendPlainText("启动失败: %s" % e)
        self._refresh_status()

    def stop_daemon(self):
        try:
            ctl = _load_ctl()
            ctl.stop_one(ctl.BY_NAME[_PUBLISH])
            self.log_view.appendPlainText("已提交停止 publish 守护")
        except Exception as e:  # noqa: BLE001
            self.log_view.appendPlainText("停止失败: %s" % e)
        self._refresh_status()

    def run_once(self):
        if self.worker is not None and self.worker.isRunning():
            return
        self.worker = _OnceWorker()
        self.worker.log_signal.connect(self._on_log)
        self.worker.state_signal.connect(self._on_state)
        self.worker.start()

    def shutdown(self):
        """GUI 关闭：本面板不管理守护生命周期（守护是独立进程），无需停止。"""
        self._timer.stop()

    # ── 状态轮询 ────────────────────────────────────────────
    def _refresh_status(self):
        try:
            ctl = _load_ctl()
            st = ctl.status_of(ctl.BY_NAME[_PUBLISH])
            state = st["state"]
            running = state == "running"
            self.start_btn.setEnabled(not running)
            self.stop_btn.setEnabled(running)
            self.once_btn.setEnabled(True)
            txt = {"running": "运行中", "stale": "🟡 心跳陈旧", "stopped": "⚪ 未启动"}.get(state, state)
            extra = ""
            if st.get("started_at"):
                extra = "（启动 %s）" % st["started_at"]
            if not running and st.get("log_age_min") is not None:
                extra += " 日志 %s 分钟前" % st["log_age_min"]
            self.status_label.setText(txt + extra)
            for line in (st.get("tail") or [])[-3:]:
                self._last_tail = line
        except Exception as e:  # noqa: BLE001
            self.status_label.setText("⚪ 状态读取失败: %s" % e)

    # ── 内部 ────────────────────────────────────────────────
    def _on_log(self, msg: str):
        self.log_view.appendPlainText(msg)
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_state(self, text: str):
        running = text.startswith("正在执行") or text.startswith("守护运行中")
        self.status_label.setText(("" if running else "⚪ ") + text)
        if text in ("单轮推送完成", "单轮推送失败", "单轮推送异常"):
            self.once_btn.setEnabled(True)
