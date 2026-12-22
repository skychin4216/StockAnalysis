# -*- coding: utf-8 -*-
"""我的 → 设置（PyQt 版，镜像 APK ui/SettingsFragment 的 AI 配置）

APK 对应实现：com.chin.stockanalysis.ui.SettingsFragment
    - 卡片展示：当前 AI 提供商 / 模型 / API Key 来源（用户自定义 or 服务器默认）
    - 按钮「修改 API Key」→ 对话框：Provider 下拉 + 模型下拉 + API Key 输入
    - 保存到本机（APK=SharedPreferences；exe=ai_keys.properties，运行时同步 ai_config）

约定（2026-10-26 用户要求）：AI 的 Provider / API Key / 模型**只在这里配置**，
AI 分析（AgentTab）页内不再重复放这些设置项。
"""
import os

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
                             QWidget)

from ui import ai_config
from ui import paths as ui_paths


class _ProbeThread(QThread):
    """测试连接（后台，避免卡 UI）。"""
    done = pyqtSignal(bool, str)

    def __init__(self, provider_id: str, parent=None):
        super().__init__(parent)
        self.provider_id = provider_id

    def run(self):
        try:
            from ui.ai_client import chat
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
            self.provider_combo.addItem(f"{name}{' ' if has_key else ''}", pid)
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
        # 本地配置读取，进入即显示。
        self.refresh()

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)

        box = QGroupBox("AI 服务")
        lay = QVBoxLayout(box)
        self.lbl_provider = QLabel("当前 AI 提供商: —")
        self.lbl_provider.setStyleSheet("font-weight:bold;")
        lay.addWidget(self.lbl_provider)
        self.lbl_model = QLabel("模型: —")
        self.lbl_model.setWordWrap(True)
        lay.addWidget(self.lbl_model)
        hint = QLabel("AI 分析（Agent）只用这里配置的 Provider/Key，页内不再重复设置。")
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
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        row.addWidget(self.btn_refresh)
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

        # 2026-12-22：换电脑/换盘符时手动指定仓库与 QMT 安装目录（存 %APPDATA%/AutoQuant/paths.json）
        dir_box = QGroupBox("路径设置")
        dlay = QVBoxLayout(dir_box)
        rrow = QHBoxLayout()
        rrow.addWidget(QLabel("仓库根目录:"))
        self.repo_edit = QLineEdit()
        self.repo_edit.setMinimumWidth(360)
        self.repo_edit.setPlaceholderText(r"含 core\qmt\WBO.py 与 data\ 的 StockAnalysis 目录")
        rrow.addWidget(self.repo_edit, 1)
        self.btn_repo = QPushButton("📁 选择")
        self.btn_repo.clicked.connect(self._browse_repo)
        rrow.addWidget(self.btn_repo)
        dlay.addLayout(rrow)

        qrow = QHBoxLayout()
        qrow.addWidget(QLabel("QMT 安装目录:"))
        self.qmt_edit = QLineEdit()
        self.qmt_edit.setMinimumWidth(360)
        self.qmt_edit.setPlaceholderText(r"例如 D:\QMT（含 userdata\log、datadir、python）")
        qrow.addWidget(self.qmt_edit, 1)
        self.btn_qmt = QPushButton("📁 选择")
        self.btn_qmt.clicked.connect(self._browse_qmt)
        qrow.addWidget(self.btn_qmt)
        dlay.addLayout(qrow)

        srow = QHBoxLayout()
        self.lbl_dirs = QLabel("")
        self.lbl_dirs.setWordWrap(True)
        self.lbl_dirs.setStyleSheet("color:#90A4AE;")
        srow.addWidget(self.lbl_dirs, 1)
        self.btn_save_dirs = QPushButton("💾 保存路径")
        self.btn_save_dirs.clicked.connect(self._save_dirs)
        srow.addWidget(self.btn_save_dirs)
        dlay.addLayout(srow)
        self.lbl_cfg_path = QLabel(ui_paths.user_config_path())
        self.lbl_cfg_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_cfg_path.setStyleSheet("color:#78909C;font-size:11px;")
        dlay.addWidget(self.lbl_cfg_path)
        root.addWidget(dir_box)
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
        self._refresh_dirs()

    def _refresh_dirs(self):
        repo = ui_paths._find_repo_root()
        qmt = ui_paths.qmt_root()
        self.repo_edit.setText(repo or "")
        self.qmt_edit.setText(qmt or "")
        repo_ok = bool(repo and os.path.isfile(os.path.join(repo, "core", "qmt", "WBO.py")))
        qmt_ok = bool(qmt and os.path.isdir(os.path.join(qmt, "userdata", "log")))
        self.lbl_dirs.setText(
            f"当前生效：仓库 {'✅' if repo_ok else '❌'} {repo or '未找到'} ｜ "
            f"QMT {'✅' if qmt_ok else '❌'} {qmt or '未找到'}")

    def _browse_repo(self):
        d = QFileDialog.getExistingDirectory(self, "选择 StockAnalysis 仓库根目录",
                                             self.repo_edit.text() or os.getcwd())
        if d:
            self.repo_edit.setText(os.path.normpath(d))

    def _browse_qmt(self):
        d = QFileDialog.getExistingDirectory(self, "选择 QMT 安装目录",
                                             self.qmt_edit.text() or os.getcwd())
        if d:
            self.qmt_edit.setText(os.path.normpath(d))

    def _save_dirs(self):
        repo = os.path.normpath(self.repo_edit.text().strip()) if self.repo_edit.text().strip() else ""
        qmt = os.path.normpath(self.qmt_edit.text().strip()) if self.qmt_edit.text().strip() else ""
        if repo and not os.path.isfile(os.path.join(repo, "core", "qmt", "WBO.py")):
            QMessageBox.warning(self, "仓库目录无效",
                                "所选目录不是 StockAnalysis 仓库根（缺少 core\\qmt\\WBO.py）：\n" + repo)
            return
        if repo and not os.path.isdir(os.path.join(repo, "data")):
            QMessageBox.warning(self, "仓库目录无效", "所选目录缺少 data\\：\n" + repo)
            return
        if qmt and not os.path.isdir(qmt):
            QMessageBox.warning(self, "QMT 目录无效", "目录不存在：\n" + qmt)
            return
        p = ui_paths.save_user_paths({"repo_root": repo, "qmt_dir": qmt})
        if repo:
            os.environ["STOCKANALYSIS_ROOT"] = repo
        if qmt:
            os.environ["QMT_HOME"] = qmt
        self._refresh_dirs()
        QMessageBox.information(self, "路径已保存",
                                "已保存到：\n%s\n\n重启 exe 后全部页面生效。" % p)

    def open_config(self):
        dlg = ApiConfigDialog(self)
        if dlg.exec_():
            self.refresh()
            self.lbl_probe.setText("配置已保存")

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
        self.lbl_probe.setText(("连接正常: " if ok else "连接失败: ") + (msg or ""))
