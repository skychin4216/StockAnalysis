# -*- coding: utf-8 -*-
"""APK 构建/安装 Tab（2026-12-15 用户需求：exe 里加一页专门编译和安装 apk）。

底层复用项目现成命令，**不重写**：
  · 编译：`gradlew.bat :app:assembleDebug`（产物 app/build/outputs/apk/debug/app-debug.apk）
  · 安装：`adb devices` → `adb install -r <apk>`
  · 另提供「查设备」按钮（adb devices 实时状态）

全部走 QProcess 后台执行，启动时/过程中不阻塞 UI（遵守 exe-uia-selftest 的
「先画页面再加载」纪律）。日志落在 QPlainTextEdit，状态标签 Text 变化作为 UIA 判据。
"""
import os
import re
import sys

from PyQt5.QtCore import QProcess, QTimer
from PyQt5.QtWidgets import (QGroupBox, QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)

def _repo_root():
    """仓库根（gradlew.bat 所在目录）。源码态与 frozen 态 __file__ 位置不同：
      源码态 gui->ui->AutoQuant->StockAnalysis（上三级）；
      frozen 态 exe 在 AutoQuant/dist/AutoQuant-GUI/（上两级到 AutoQuant，再一级到仓库）。
      多候选探测，取第一个存在 gradlew.bat 的目录；都不存在时回落源码态推算。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.environ.get("STOCKANALYSIS_ROOT", ""),
        os.path.normpath(os.path.join(here, "..", "..", "..")),
        os.path.normpath(os.path.join(here, "..", "..", "..", "..")),
        os.path.normpath(os.path.join(os.getcwd())),
        os.path.normpath(os.path.join(os.getcwd(), "..")),
    ]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "gradlew.bat")):
            return c
    return cands[1]


_ROOT = _repo_root()
_APK = os.path.join(_ROOT, "app", "build", "outputs", "apk", "debug", "app-debug.apk")
_GRADLEW = os.path.join(_ROOT, "gradlew.bat")


def _adb():
    """adb 可执行文件：PATH 优先，回落 SDK platform-tools。"""
    import shutil
    a = shutil.which("adb")
    if a:
        return a
    for base in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")):
        if base:
            p = os.path.join(base, "platform-tools", "adb.exe")
            if os.path.isfile(p):
                return p
    return "adb"


class ApkBuildTab(QWidget):
    """编译 / 查设备 / 安装 APK 三按钮 + 实时日志。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_finished)
        self._busy = False
        self._init_ui()
        QTimer.singleShot(0, self._refresh_info)

    def _init_ui(self):
        v = QVBoxLayout(self)
        title = QLabel("📱 APK 编译 / 安装（gradlew assembleDebug → adb install -r）")
        title.setStyleSheet("font-weight:bold;color:#FFD54F;font-size:13px;")
        v.addWidget(title)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#90A4AE;font-size:11px;")
        v.addWidget(self.info)

        box = QGroupBox("操作")
        h = QHBoxLayout(box)
        self.btn_build = QPushButton("🔨 编译 APK")
        self.btn_build.clicked.connect(self.build)
        self.btn_devices = QPushButton("🔌 查设备")
        self.btn_devices.clicked.connect(self.devices)
        self.btn_install = QPushButton("📲 安装到手机")
        self.btn_install.clicked.connect(self.install)
        for b in (self.btn_build, self.btn_devices, self.btn_install):
            b.setMinimumHeight(30)
            h.addWidget(b)
        v.addWidget(box)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#2ecc71;font-size:11px;")
        v.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setPlaceholderText("编译/安装输出会实时出现在这里…")
        v.addWidget(self.log, 1)

    def _refresh_info(self):
        exists = os.path.isfile(_APK)
        if exists:
            import datetime
            mt = datetime.datetime.fromtimestamp(os.path.getmtime(_APK))
            mb = os.path.getsize(_APK) / 1024 / 1024
            self.info.setText("APK：%s（%.1f MB，%s）" % (_APK, mb, mt.strftime("%Y-%m-%d %H:%M:%S")))
        else:
            self.info.setText("APK 尚未生成：%s（点「编译 APK」）" % _APK)

    def _run(self, cmd, cwd=None, label=""):
        if self._busy:
            self.status.setText("⏳ 上一任务还在运行，请稍候")
            return
        self._busy = True
        for b in (self.btn_build, self.btn_devices, self.btn_install):
            b.setEnabled(False)
        self.status.setText("⏳ %s 启动中…" % label)
        self.log.appendPlainText("\n$ %s" % " ".join(cmd))
        self.proc.start(cmd[0], cmd[1:])
        if cwd:
            self.proc.setWorkingDirectory(cwd)

    def _on_out(self):
        raw = self.proc.readAllStandardOutput().data().decode("utf-8", "replace")
        if raw:
            self.log.appendPlainText(raw.rstrip())

    def _on_finished(self, code, status):
        self._busy = False
        for b in (self.btn_build, self.btn_devices, self.btn_install):
            b.setEnabled(True)
        ok = (code == 0)
        self.status.setText(("✅ 完成（rc=%d）" % code) if ok else ("❌ 失败（rc=%d）" % code))
        self.status.setStyleSheet("color:%s;font-size:11px;" % ("#2ecc71" if ok else "#ff5252"))
        self._refresh_info()

    def build(self):
        if not os.path.isfile(_GRADLEW):
            self.status.setText("❌ 找不到 gradlew.bat：%s" % _GRADLEW)
            return
        self._run([_GRADLEW, ":app:assembleDebug", "--no-daemon"],
                  cwd=_ROOT, label="编译 APK")

    def devices(self):
        self._run([_adb(), "devices"], cwd=_ROOT, label="查设备")

    def install(self):
        if not os.path.isfile(_APK):
            self.status.setText("❌ APK 不存在，请先编译")
            return
        self._run([_adb(), "install", "-r", _APK], cwd=_ROOT, label="安装 APK")
