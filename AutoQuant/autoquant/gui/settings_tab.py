# -*- coding: utf-8 -*-
"""⚙️ 我的 → 设置（PyQt 版，镜像 APK ui/SettingsFragment 的 AI 配置）

APK 对应实现：com.chin.stockanalysis.ui.SettingsFragment
    - 卡片展示：当前 AI 提供商 / 模型 / API Key 来源（用户自定义 or 服务器默认）
    - 按钮「修改 API Key」→ 对话框：Provider 下拉 + 模型下拉 + API Key 输入
    - 保存到本机（APK=SharedPreferences；exe=ai_keys.properties，运行时同步 ai_config）

约定（2026-10-26 用户要求）：AI 的 Provider / API Key / 模型**只在这里配置**，
🤖 AI 分析（AgentTab）页内不再重复放这些设置项。
"""
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                             QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QVBoxLayout, QWidget)

from autoquant import ai_config


class _ProbeThread(QThread):
    """测试连接（后台，避免卡 UI）。"""
    done = pyqtSignal(bool, str)

    def __init__(self, provider_id: str, parent=None):
        super().__init__(parent)
        self.provider_id = provider_id

    def run(self):
        try:
            from autoquant.ai_client import chat
            provider = ai_config.get_provider(self.provider_id)
            if not provider or not provider.get("api_key"):
                self.done.emit(False, "未配置 API Key")
                return
            txt = chat(provider, [{"role": "user", "content": "回复两个字：可用"}],
                       max_tokens=16, timeout=25)
            self.done.emit(True, (txt or "").strip()[:80])
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, str(e)[-300:])


class ApiConfigDialog(QDialog):
    """修改 AI 配置（APK showApiConfigDialog 的 PyQt 版）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("修改 AI 配置")
        self.setMinimumWidth(520)
        self._init_ui()

    def _init_ui(self):
        root = QVBoxLayout(self)

        form = QFormLayout()
        self.provider_combo = QComboBox()
        for pid, name, has_key in ai_config.get_available_providers():
            self.provider_combo.addItem(f"{name}{' ✅' if has_key else ''}", pid)
        cur = ai_config.get_selected_provider()
        idx = self.provider_combo.findData(cur)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("AI 提供商:", self.provider_combo)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        form.addRow("模型:", self.model_combo)

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("可选：填写你自己的 API Key，留空则用本机文件/环境变量")
        form.addRow("API Key:", self.key_edit)
        root.addLayout(form)

        self.desc = QLabel("")
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet("color:#888;")
        root.addWidget(self.desc)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Save).setText("保存")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self._on_provider_changed()

    def _pid(self) -> str:
        return self.provider_combo.currentData() or "deepseek"

    def _on_provider_changed(self, *_):
        pid = self._pid()
        p = ai_config.PROVIDERS.get(pid) or {}
        models = ai_config.get_models(pid)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        cur_model = ai_config.get_model(pid) or p.get("default_model", "")
        if cur_model:
            self.model_combo.setCurrentText(cur_model)
        self.key_edit.setText(ai_config.get_api_key(pid))
        self.desc.setText(
            f"{p.get('name', pid)}\n接口: {p.get('base_url', '')}\n\n"
            "不填写 API Key：使用本机 ai_keys.properties / 环境变量里的 Key。\n"
            "填写 API Key：保存在本机 ai_keys.properties，重启后仍生效。")

    def _save(self):
        pid = self._pid()
        ai_config.set_selected_provider(pid)
        ai_config.set_model(pid, self.model_combo.currentText().strip())
        path = ai_config.save_api_key(pid, self.key_edit.text())
        if not path:
            QMessageBox.warning(self, "保存失败", "无法写入 ai_keys.properties（目录不可写）")
        self.accept()


class SettingsTab(QWidget):
    """设置页（当前只有 AI 服务卡片，后续可扩展语言/缓存等）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.probe = None
        self._init_ui()
        self.refresh()

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)

        box = QGroupBox("🤖 AI 服务")
        lay = QVBoxLayout(box)
        self.lbl_provider = QLabel("当前 AI 提供商: —")
        self.lbl_provider.setStyleSheet("font-weight:bold;")
        lay.addWidget(self.lbl_provider)
        self.lbl_model = QLabel("模型: —")
        self.lbl_model.setWordWrap(True)
        lay.addWidget(self.lbl_model)
        hint = QLabel("AI 分析（🤖 Agent）只用这里配置的 Provider/Key，页内不再重复设置。")
        hint.setStyleSheet("color:#888;")
        lay.addWidget(hint)

        row = QHBoxLayout()
        self.btn_edit = QPushButton("✏ 修改 AI 配置")
        self.btn_edit.clicked.connect(self.open_config)
        row.addWidget(self.btn_edit)
        self.btn_probe = QPushButton("🔍 测试连接")
        self.btn_probe.clicked.connect(self.probe_conn)
        row.addWidget(self.btn_probe)
        row.addStretch()
        lay.addLayout(row)

        self.lbl_probe = QLabel("")
        self.lbl_probe.setWordWrap(True)
        lay.addWidget(self.lbl_probe)
        root.addWidget(box)

        path_box = QGroupBox("本机配置")
        pbox = QVBoxLayout(path_box)
        self.lbl_path = QLabel(ai_config.keys_path())
        self.lbl_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pbox.addWidget(self.lbl_path)
        pbox.addWidget(QLabel("（等价 APK「我的 → 设置」的本机保存，重启后仍生效）"))
        root.addWidget(path_box)
        root.addStretch()

    def refresh(self):
        pid = ai_config.get_selected_provider()
        p = ai_config.PROVIDERS.get(pid) or {}
        key = ai_config.get_api_key(pid)
        self.lbl_provider.setText(f"当前 AI 提供商: {p.get('name', pid)}")
        self.lbl_model.setText(
            f"模型: {ai_config.get_model(pid) or p.get('default_model', 'N/A')}\n"
            f"API Key: {'用户自定义 Key' if key else '未配置（可用环境变量/本机文件）'}")
        self.lbl_path.setText(ai_config.keys_path())

    def open_config(self):
        dlg = ApiConfigDialog(self)
        if dlg.exec_():
            self.refresh()
            self.lbl_probe.setText("✅ 配置已保存")

    def probe_conn(self):
        if self.probe is not None and self.probe.isRunning():
            return
        self.btn_probe.setEnabled(False)
        self.lbl_probe.setText("⏳ 测试连接中…")
        self.probe = _ProbeThread(ai_config.get_selected_provider(), self)
        self.probe.done.connect(self._on_probe_done)
        self.probe.start()

    def _on_probe_done(self, ok: bool, msg: str):
        self.btn_probe.setEnabled(True)
        self.lbl_probe.setText(("✅ 连接正常: " if ok else "❌ 连接失败: ") + (msg or ""))
