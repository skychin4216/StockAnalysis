# -*- coding: utf-8 -*-
"""选股推送守护（daemon）面板：GUI 内一键启动/停止。

节奏（对应 smalltools/_publish_candidates.py 的 daemon_serve）：
- 交易时段分两个盘段：上午 9:30-11:30 / 下午 13:00-15:00
- 每盘段开始先自动「下载K线 + 回溯+拟合」（约 6~13 分钟，完成即进入选股节奏），
  之后每 15 分钟整轮选股：推送微信(pushplus/serverchan) + 上传 COS，
  APK「PC 候选 / 📡 远程」实时可见
- 非交易时段自动挂起，下一开盘自动续跑（无需重启 GUI）

实现说明：
- 以 QThread 后台线程运行，不阻塞 GUI；停止按钮通过事件标志优雅退出
- frozen(exe) 模式复用 PyInstaller 已收集的 _publish_candidates 模块；
  源码模式自动把 smalltools 加入 sys.path
"""
import os
import sys
from typing import Optional

from PyQt5.QtCore import QThread, pyqtSignal, Qt
from PyQt5.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)

# smalltools 目录：gui -> autoquant -> AutoQuant -> StockAnalysis/smalltools
_SMALLTOOLS_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'smalltools'))


def _load_publish_module():
    """加载 smalltools._publish_candidates（frozen 已收集；源码模式补 sys.path）。"""
    if "_publish_candidates" not in sys.modules:
        try:
            import _publish_candidates  # noqa: PLC0415  (frozen: PyInstaller 已收集)
        except ImportError:
            if os.path.isdir(_SMALLTOOLS_DIR) and _SMALLTOOLS_DIR not in sys.path:
                sys.path.insert(0, _SMALLTOOLS_DIR)
            import _publish_candidates  # noqa: PLC0415
    return sys.modules["_publish_candidates"]


class PublishDaemonWorker(QThread):
    """选股推送守护线程：盘段首刷「下载+回溯+拟合」→ 每 15 分钟整轮选股+推送微信。

    mode="daemon": 调用 _publish_candidates.daemon_serve 节奏引擎持续循环；
    mode="once": 立即执行一轮选股推送后退出（不做下载/回溯拟合）。
    """
    log_signal = pyqtSignal(str)
    state_signal = pyqtSignal(str)

    def __init__(self, mode: str = "daemon", interval_sec: int = 900,
                 use_ctx: bool = True, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.interval_sec = interval_sec
        self.use_ctx = use_ctx
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            pc = _load_publish_module()
        except Exception as e:  # noqa: BLE001
            self.log_signal.emit(f"❌ 无法加载 _publish_candidates: {e}")
            self.state_signal.emit("模块加载失败")
            return
        try:
            if self.mode == "once":
                self.state_signal.emit("正在执行一轮选股推送…")
                self._run_round(pc)
                self.state_signal.emit("单轮推送完成")
                return
            self.state_signal.emit("守护已启动（每盘段先下载+回溯+拟合，后每15分钟选股）")
            # 统一节奏引擎（daemon_serve）：段首 prep → 每 interval_sec 选股 → 非交易时段挂起
            pc.daemon_serve(
                prep=True,
                interval=self.interval_sec,
                use_ctx=self.use_ctx,
                log=self.log_signal.emit,
                stop_check=lambda: self._stop,
            )
            self.state_signal.emit("已停止")
        except Exception as e:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            self.log_signal.emit(f"❌ 守护异常: {e}\n{traceback.format_exc()}")
            self.state_signal.emit("异常停止")

    def _run_round(self, pc):
        self.log_signal.emit(f"[{pc.datetime.datetime.now().strftime('%H:%M:%S')}] 开始整轮选股…")
        rc = pc.run_once(dry=False, candidates_key=None,
                         timed_push=True, use_ctx=self.use_ctx)
        self.log_signal.emit(f"[{pc.datetime.datetime.now().strftime('%H:%M:%S')}] "
                             f"整轮选股+推送完成 (rc={rc})")


class DaemonTab(QWidget):
    """选股推送守护面板（GUI 内启动/停止）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[PublishDaemonWorker] = None
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # ── 顶部说明 ──
        tip = QLabel(
            "选股推送守护：上午 9:30 / 下午 13:00 开盘后先自动「下载当日K线 +\n"
            "回溯 + 拟合」(约6~13分钟，期间不选股)，完成后每 15 分钟整轮选股\n"
            "→ 微信(pushplus/serverchan)推送 + 上传 COS，APK「PC候选 / 📡远程」\n"
            "实时可见。非交易时段自动挂起、下一开盘续跑。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa0a6;")
        layout.addWidget(tip)

        # ── 控制行 ──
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
        self.once_btn.setToolTip("立即执行一轮选股并推送（交易时段内使用）")
        self.once_btn.clicked.connect(self.run_once)
        ctl.addWidget(self.once_btn)
        layout.addLayout(ctl)

        # ── 日志区 ──
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        layout.addWidget(self.log_view, 1)

    # ── 对外接口 ────────────────────────────────────────────
    def start_daemon(self):
        if self.worker is not None and self.worker.isRunning():
            return
        self.worker = PublishDaemonWorker(mode="daemon", parent=self)
        self._bind(self.worker)
        self._set_running(True)
        self.worker.start()

    def stop_daemon(self):
        if self.worker is not None and self.worker.isRunning():
            self.log_view.appendPlainText("正在停止（当前轮完成后退出）…")
            self.worker.stop()

    def run_once(self):
        if self.worker is not None and self.worker.isRunning():
            self.log_view.appendPlainText("守护运行中，请勿重复触发单轮推送")
            return
        self.worker = PublishDaemonWorker(mode="once", parent=self)
        self._bind(self.worker)
        self.worker.start()

    def shutdown(self):
        """GUI 关闭时调用：优雅停止守护线程。"""
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(5000)

    # ── 内部 ────────────────────────────────────────────────
    def _bind(self, w: PublishDaemonWorker):
        w.log_signal.connect(self._on_log)
        w.state_signal.connect(self._on_state)

    def _set_running(self, running: bool):
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.once_btn.setEnabled(not running)

    def _on_log(self, msg: str):
        self.log_view.appendPlainText(msg)
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_state(self, text: str):
        running = text.startswith("守护运行中") or text.startswith("正在执行") \
            or text.startswith("守护已启动") or text.startswith("非交易时段挂起")
        self.status_label.setText(("🟢 " if running else "⚪ ") + text)
        if text in ("已停止", "单轮推送完成", "异常停止", "模块加载失败"):
            self._set_running(False)
