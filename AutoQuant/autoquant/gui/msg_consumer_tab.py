# -*- coding: utf-8 -*-
"""APK ↔ PC「登录即聊」消息消费者面板：GUI 内一键启动/停止。

闭环（配合 APK 端「📡 远程」面板 / CodeBuddy 消息区）：
    APK 发消息 ──▶ DataService.post_msg 写入 data/cb_inbox.json
    本消费者  ──▶ 轮询 get_inbox(pending) → AI(agent_loop.run_agent_plan) 生成回复
    回复回传  ──▶ reply_msg 写入 data/cb_outbox.json → APK 轮询显示

实现说明：
- 与 daemon_tab 同构：QThread 后台轮询 + pyqtSignal 回传，不阻塞 GUI；
  停止按钮通过事件标志优雅退出（当前轮 AI 完成后退出）。
- 消息桥方法均为纯文件操作，进程内 new DataService() 即可使用（无需启动 HTTP）。
- AI 后端复用仓库既有 provider 体系（ai_config：豆包/DeepSeek 等），
  未配置 API Key 时自动回复 APK 并提示。
"""
from typing import Optional

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)

try:
    from autoquant.ai_config import get_available_providers
    from autoquant.data_service import DataService
except ImportError:  # noqa: PERF203  (exe 打包等异常情况)
    from ai_config import get_available_providers
    from data_service import DataService


class MsgConsumerWorker(QThread):
    """消息消费者线程：轮询 inbox(pending) → AI 回复 → outbox。"""

    log_signal = pyqtSignal(str)
    state_signal = pyqtSignal(str)

    def __init__(self, provider_id: Optional[str] = None, poll_sec: float = 3.0,
                 max_turns: int = 4, parent=None):
        super().__init__(parent)
        self.provider_id = provider_id   # None = 自动选择已配置的 Provider
        self.poll_sec = poll_sec
        self.max_turns = max_turns
        self._stop = False

    def stop(self):
        self._stop = True

    def _sleeper(self, seconds: float):
        """分段 sleep，便于快速响应停止请求。"""
        step = 0.2
        elapsed = 0.0
        while elapsed < seconds and not self._stop:
            self.msleep(int(step * 1000))
            elapsed += step

    def run(self):
        svc = DataService()
        from autoquant import agent_loop  # noqa: PLC0415
        from autoquant import ai_config   # noqa: PLC0415
        provider_label = ""
        if self.provider_id:
            p = ai_config.PROVIDERS.get(self.provider_id, {})
            provider_label = f"（{p.get('name', self.provider_id)}）"
        else:
            resolved = ai_config.resolve_provider()
            provider_label = f"（自动：{resolved.get('base_url', '')}）"
        if not ai_config.get_api_key(self.provider_id or "") and not self.provider_id:
            # auto 模式下检查是否有任一已配 key
            has_key = any(k for _, _, k in ai_config.get_available_providers())
            if not has_key:
                self.log_signal.emit(
                    "⚠️ 未检测到任何已配置的 API Key。请先在 exe 的 "
                    "「🤖 AI 助手」页填入 Key（或 ai_keys.properties），否则 AI 只能自动回复错误提示。")

        self.log_signal.emit(f"消费者已启动 · 轮询间隔 {self.poll_sec}s · AI Provider {provider_label}")
        self.state_signal.emit("消费中 · 等待 APK 消息…")
        try:
            while not self._stop:
                try:
                    inbox = svc.get_inbox(state="pending", limit=50)
                    msgs = (inbox.get("messages") or [])
                except Exception as e:  # noqa: BLE001
                    self.log_signal.emit(f"⚠️ 读取消息桥失败: {e}")
                    msgs = []
                if not msgs:
                    self._sleeper(self.poll_sec)
                    continue
                self.state_signal.emit(f"消费中 · 处理 {len(msgs)} 条消息…")
                for m in msgs:
                    if self._stop:
                        break
                    self._handle(svc, agent_loop, m)
                self.state_signal.emit("消费中 · 等待 APK 消息…")
            self.log_signal.emit("🛑 消费者已停止")
            self.state_signal.emit("已停止")
        except Exception as e:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            self.log_signal.emit(f"❌ 消费者异常: {e}\n{traceback.format_exc()}")
            self.state_signal.emit("异常停止")

    def _handle(self, svc: DataService, agent_loop, m: dict):
        """处理单条 APK 消息：AI 生成回复 → reply_msg 回传。"""
        msg_id = (m.get("id") or "")[:12]
        content = (m.get("content") or "").strip()
        self.log_signal.emit(f"📩 收到 APK 消息 [{msg_id}]：{content[:200]}")
        if not content:
            svc.done_msg(msg_id)
            self.log_signal.emit("（空消息，已标记完成）")
            return
        try:
            result = agent_loop.run_agent_plan(
                goal=content,
                provider_id=self.provider_id,
                progress=lambda s: self.log_signal.emit(f"   {s}"),
                max_turns=self.max_turns,
            )
            if result.get("ok"):
                reply = (result.get("conclusion") or "").strip()
                if not reply:
                    reply = "（已执行完毕，无文本结论，详见 PC 日志）"
            else:
                reply = "⚠️ AutoQuant 未能回复：" + str(result.get("error", "未知错误"))
        except Exception as e:  # noqa: BLE001
            reply = f"⚠️ AutoQuant 处理异常：{e}"
        try:
            svc.reply_msg(msg_id, reply)
            self.log_signal.emit(f"💬 已回复 [{msg_id}]：{reply[:160]}")
        except Exception as e:  # noqa: BLE001
            self.log_signal.emit(f"❌ 回复失败 [{msg_id}]：{e}")


class MsgConsumerTab(QWidget):
    """APK↔PC 消息消费面板（GUI 内启动/停止）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[MsgConsumerWorker] = None
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        tip = QLabel(
            "APK ↔ PC「登录即聊」消息消费者：\n"
            "手机 App「📡 远程 → CodeBuddy」发消息 → 本页实时消费 → AI 生成回复 →\n"
            "回传到手机（每 3 秒轮询）。AI 用 Agent 模式，可自行调用选股/行情/复盘等工具。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa0a6;")
        layout.addWidget(tip)

        ctl = QHBoxLayout()
        self.status_label = QLabel("● 未启动")
        self.status_label.setStyleSheet("font-weight:bold;")
        ctl.addWidget(self.status_label)
        ctl.addSpacing(10)
        ctl.addWidget(QLabel("AI Provider:"))
        self.provider_combo = QComboBox()
        self._fill_provider_combo()
        self.provider_combo.setToolTip("「默认」= 自动选择已配置 Key 的 Provider；"
                                       "也可指定 Provider（需先在 🤖 AI 助手 页配置 Key）")
        ctl.addWidget(self.provider_combo)
        ctl.addStretch()
        self.start_btn = QPushButton("▶ 启动消费")
        self.start_btn.clicked.connect(self.start_consume)
        ctl.addWidget(self.start_btn)
        self.stop_btn = QPushButton("⏹ 停止消费")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_consume)
        ctl.addWidget(self.stop_btn)
        layout.addLayout(ctl)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        layout.addWidget(self.log_view, 1)

    def _fill_provider_combo(self):
        """下拉项：默认(自动) + 全部 Provider（已配 Key 的带 ✅）。"""
        self.provider_combo.clear()
        self.provider_combo.addItem("默认（自动选择已配置的 Provider）", None)
        try:
            for pid, name, has_key in get_available_providers():
                self.provider_combo.addItem(
                    f"{name} [{pid}]{' ✅' if has_key else ''}", pid)
        except Exception:  # noqa: BLE001
            pass

    # ── 对外接口 ────────────────────────────────────────────
    def start_consume(self):
        if self.worker is not None and self.worker.isRunning():
            return
        provider_id = self.provider_combo.currentData()
        self.worker = MsgConsumerWorker(provider_id=provider_id, parent=self)
        self.worker.log_signal.connect(self._on_log)
        self.worker.state_signal.connect(self._on_state)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.provider_combo.setEnabled(False)
        self.worker.start()

    def stop_consume(self):
        if self.worker is not None and self.worker.isRunning():
            self.log_view.appendPlainText("正在停止（当前条 AI 处理完成后退出）…")
            self.worker.stop()

    def shutdown(self):
        """GUI 关闭时调用：优雅停止消费者线程。"""
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(5000)

    # ── 内部 ────────────────────────────────────────────────
    def _on_log(self, msg: str):
        self.log_view.appendPlainText(msg)
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_state(self, text: str):
        running = text.startswith("消费中")
        self.status_label.setText(("🟢 " if running else "⚪ ") + text)
        if text in ("已停止", "异常停止"):
            self._set_idle()

    def _set_idle(self):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.provider_combo.setEnabled(True)
