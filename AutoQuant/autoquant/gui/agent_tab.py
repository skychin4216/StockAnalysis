# -*- coding: utf-8 -*-
"""Agent 控制面板：计划-执行循环 / 自动复盘 / 下一步建议。

- Provider / 模型 / API Key 统一在「⚙️ 我的 → ⚙️ 设置」配置（2026-10-26，对齐 APK），
  本页只读展示当前配置 + 「⟳ 刷新配置」，不再重复放设置项
- 目标指令输入 → LLM 计划 → 工具执行 → 结论（日志实时显示）
- 自动复盘：读取 journal 决策日志 + 当日市场 → LLM 复盘
"""
import os
from typing import Optional

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (QCheckBox, QHBoxLayout, QLabel,
                             QLineEdit, QPlainTextEdit, QPushButton,
                             QVBoxLayout, QWidget, QFileDialog)

from autoquant import ai_config
from autoquant import agent_loop
from autoquant import multi_agent


class AgentWorker(QThread):
    """Agent 后台线程。"""
    log_signal = pyqtSignal(str)
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, mode: str, goal: str, provider_id: str, parent=None):
        super().__init__(parent)
        self.mode = mode          # plan / review / suggest / multi
        self.goal = goal
        self.provider_id = provider_id

    def run(self):
        try:
            if self.mode == "multi":
                result = multi_agent.run_multi_agent(
                    self.goal, provider_id=self.provider_id,
                    progress=self.log_signal.emit)
            elif self.mode == "mainline":
                result = agent_loop.run_main_line_research(
                    self.goal, provider_id=self.provider_id,
                    progress=self.log_signal.emit)
            elif self.mode == "plan":
                result = agent_loop.run_agent_plan(
                    self.goal, provider_id=self.provider_id,
                    progress=self.log_signal.emit)
            elif self.mode == "review":
                result = agent_loop.run_auto_review(
                    provider_id=self.provider_id, progress=self.log_signal.emit)
            else:  # suggest
                result = agent_loop.run_agent_suggest(
                    provider_id=self.provider_id, progress=self.log_signal.emit)
            if not result.get("ok"):
                self.error_signal.emit(result.get("error", "未知错误"))
            else:
                self.done_signal.emit(result)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class AgentTab(QWidget):
    """Agent 能力面板。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self._init_ui()
        self._refresh_provider_label()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # 顶部：当前 AI 配置（只读，配置入口统一在「⚙️ 我的 → ⚙️ 设置」）
        cfg = QHBoxLayout()
        self.provider_label = QLabel("Provider: —")
        cfg.addWidget(self.provider_label)
        self.refresh_cfg_btn = QPushButton("⟳ 刷新配置")
        self.refresh_cfg_btn.setToolTip("重新读取「⚙️ 我的 → ⚙️ 设置」里保存的 Provider / 模型 / Key")
        self.refresh_cfg_btn.clicked.connect(self._refresh_provider_label)
        cfg.addWidget(self.refresh_cfg_btn)
        cfg.addStretch()
        layout.addLayout(cfg)

        # 模式行
        mode_row = QHBoxLayout()
        self.review_chk = QCheckBox("自动复盘")
        self.review_chk.setToolTip("读取决策日志 + 当日市场，LLM 输出复盘结论")
        mode_row.addWidget(self.review_chk)
        self.suggest_chk = QCheckBox("下一步建议")
        self.suggest_chk.setToolTip("先查板块信号+选股，再给出今日操作建议")
        mode_row.addWidget(self.suggest_chk)
        self.multi_chk = QCheckBox("🤖 多Agent")
        self.multi_chk.setToolTip(
            "父规划器把需求自动拆成多个子Agent（板块/选股/持仓/复盘…）各自执行后汇总")
        self.multi_chk.setStyleSheet("QCheckBox{color:#7b2ff7;font-weight:bold}")
        mode_row.addWidget(self.multi_chk)
        self.mainline_chk = QCheckBox("📊 主线研究")
        self.mainline_chk.setToolTip(
            "研报/宏观→主线提取→主板代码+轮动确认漏斗+概率排序+卖出铁律+价位区间（类似元宝主线研究）")
        self.mainline_chk.setStyleSheet("QCheckBox{color:#0a7d3b;font-weight:bold}")
        mode_row.addWidget(self.mainline_chk)
        self.goal_edit = QLineEdit()
        self.goal_edit.setPlaceholderText(
            "目标指令，如：分析今日板块轮动并选出短线Top3（不勾选模式时执行）")
        mode_row.addWidget(self.goal_edit, 1)
        self.pdf_btn = QPushButton("📎 PDF")
        self.pdf_btn.setToolTip(
            "载入研报/宏观 PDF，提取文字并切 📊主线研究（图片型 PDF 需 tesseract，或用 APK 端 ML Kit 中文 OCR）")
        self.pdf_btn.clicked.connect(self.load_pdf)
        mode_row.addWidget(self.pdf_btn)
        self.run_btn = QPushButton("▶ 运行Agent")
        self.run_btn.clicked.connect(self.run_agent)
        mode_row.addWidget(self.run_btn)
        self.journal_btn = QPushButton("📒 决策日志")
        self.journal_btn.clicked.connect(self.open_journal)
        mode_row.addWidget(self.journal_btn)
        layout.addLayout(mode_row)

        # 日志区
        layout.addWidget(QLabel("执行日志 / 结论"))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        layout.addWidget(self.log_view, 1)

        hint = ("说明: Agent 会调用工具（select_stocks/sector_rotation/realtime_quote/"
                "today_plan/review_holdings/backtest_window）完成目标，执行过程与结论实时显示，"
                "并自动写入 journal/ 决策日志。")
        layout.addWidget(QLabel(hint))

    def showEvent(self, event):
        """每次切回本页自动重读设置（设置页改完 Key/模型无需手动刷新）。"""
        super().showEvent(event)
        try:
            self._refresh_provider_label()
        except Exception:  # noqa: BLE001
            pass

    def _refresh_provider_label(self):
        """读取「设置」页保存的配置，只读展示。"""
        pid = ai_config.get_selected_provider()
        p = ai_config.PROVIDERS.get(pid) or {}
        has_key = bool(ai_config.get_api_key(pid))
        model = ai_config.get_model(pid) or p.get("default_model", "—")
        self.provider_label.setText(
            f"Provider: {p.get('name', pid)} {'' if has_key else '（未配 Key）'} | 模型: {model}"
            "　·　在 ⚙️ 我的 → ⚙️ 设置 中修改")

    def _current_provider_id(self) -> str:
        return ai_config.get_selected_provider()

    def run_agent(self):
        if self.worker is not None and self.worker.isRunning():
            self.log_view.appendPlainText("⏳ Agent 正在运行中…")
            return
        self._refresh_provider_label()
        pid = self._current_provider_id()
        if not ai_config.get_api_key(pid):
            self.log_view.appendPlainText(
                "⚠ 未配置 API Key：请到 ⚙️ 我的 → ⚙️ 设置 → ✏ 修改 AI 配置 填写后重试")
            return
        if self.review_chk.isChecked():
            mode = "review"
        elif self.suggest_chk.isChecked():
            mode = "suggest"
        elif self.multi_chk.isChecked():
            mode = "multi"
        elif self.mainline_chk.isChecked():
            mode = "mainline"
        else:
            mode = "plan"
        goal = self.goal_edit.text().strip() or "请制定今日交易计划"
        self.log_view.clear()
        self.log_view.appendPlainText(f"🚀 模式={mode} | Provider={pid}\n目标: {goal}\n")
        self.run_btn.setEnabled(False)
        self.worker = AgentWorker(mode, goal, pid)
        self.worker.log_signal.connect(
            lambda s: self.log_view.appendPlainText(str(s)))
        self.worker.done_signal.connect(self._on_done)
        self.worker.error_signal.connect(self._on_error)
        self.worker.start()

    def _on_done(self, result):
        self.run_btn.setEnabled(True)
        if result.get("sub_agents"):
            self.log_view.appendPlainText(
                "\n· 子Agent构成: " + "、".join(result.get("steps", [])))
        if result.get("conclusion"):
            self.log_view.appendPlainText("\n━━ 结论 ━━\n" + result["conclusion"])
        elif result.get("review"):
            self.log_view.appendPlainText("\n━━ 复盘结论 ━━\n" + result["review"])
        self.log_view.appendPlainText("\n✅ Agent 完成")

    def _on_error(self, msg):
        self.run_btn.setEnabled(True)
        self.log_view.appendPlainText(f"\n❌ {msg}")

    def open_journal(self):
        try:
            from PyQt5.QtCore import QUrl
            from PyQt5.QtGui import QDesktopServices
            d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "journal")
            os.makedirs(d, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))
        except Exception:  # noqa: BLE001
            self.log_view.appendPlainText("无法打开日志目录")

    def load_pdf(self):
        """载入研报/宏观 PDF：提取文字 → 预填目标并切到 📊主线研究。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 PDF / 研报", "", "PDF Files (*.pdf)")
        if not path:
            return
        try:
            import fitz  # pymupdf
        except Exception as ie:  # noqa: BLE001
            self.log_view.appendPlainText(
                "⚠ 当前 exe 未包含 PDF 解析库（PyMuPDF 的 onnx 子模块会让 PyInstaller 打包进程崩溃，"
                "已在 build_exe 中排除）：\n"
                f"   {ie}\n"
                "   → 源码环境（python run_gui.py）可用；或用 APK 端 PDF/OCR 上传后再同步。")
            return
        try:
            doc = fitz.open(path)
            parts = []
            for i, page in enumerate(doc):
                t = page.get_text().strip()
                if not t:
                    # 文本层为空（图片型 PDF）：尝试 OCR（需 pytesseract，PC 端常未装）
                    try:
                        import pytesseract
                        from PIL import Image
                        import io
                        pix = page.get_pixmap(dpi=200)
                        img = Image.open(io.BytesIO(pix.tobytes("png")))
                        t = pytesseract.image_to_string(img, lang="chi_sim+eng")
                    except Exception as oe:  # noqa: BLE001
                        t = ""
                        self.log_view.appendPlainText(
                            f"⚠ 第{i+1}页无文本层且 OCR 不可用: {oe}")
                if t:
                    parts.append(f"--- 第 {i+1} 页 ---\n{t}")
            doc.close()
            text = "\n\n".join(parts)
        except Exception as e:  # noqa: BLE001
            self.log_view.appendPlainText(f"❌ 读取 PDF 失败: {e}")
            return
        if not text.strip():
            self.log_view.appendPlainText(
                "⚠ 未能从 PDF 提取文字（图片型 PDF 需 OCR；PC 端请安装 tesseract，"
                "或用 APK 端 ML Kit 中文 OCR 上传）。")
            return
        if len(text) > 16000:
            text = text[:16000] + "\n...[已截断]"
        self.goal_edit.setText(text)
        self.mainline_chk.setChecked(True)
        self.log_view.appendPlainText(
            f"📎 已载入 PDF 文本（{len(text)} 字），已切 📊主线研究，点击「▶ 运行Agent」开始。")
