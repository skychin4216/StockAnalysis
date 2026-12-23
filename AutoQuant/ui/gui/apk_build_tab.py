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

from PyQt5.QtCore import QProcess, QProcessEnvironment, QTimer
from PyQt5.QtWidgets import (QGroupBox, QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)

def _repo_root():
    """仓库根（gradlew.bat 所在目录）。源码态与 frozen 态 __file__ 位置不同：
      源码态 gui->ui->AutoQuant->StockAnalysis（上三级）；
      frozen 态 exe 在 AutoQuant/dist/AutoQuant-GUI/（上两级到 AutoQuant，再一级到仓库）。
      多候选探测，取第一个存在 gradlew.bat 的目录；都不存在时回落源码态推算。

    ⚠ 2026-12-16 修：frozen 态 __file__ 在 `_internal/ui/gui/` 下，上溯 3~4 级都到不了仓库根
      → exe 里点「编译 APK」直接报「找不到 gradlew.bat」。
      现在按「逐级上溯 + 多锚点」找（最多上溯 6 级），并把 py_runner.repo_root()
      （exe 里定位仓库的**单一事实源**）列为首选候选。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    cands = []
    env_root = os.environ.get("STOCKANALYSIS_ROOT", "")
    if env_root:
        cands.append(env_root)
    try:                       # exe 内的单一事实源（能定位含 smalltools/ 的仓库根）
        from ui.gui import py_runner as _pr
        rr = _pr.repo_root()
        if rr:
            cands.append(rr)
    except Exception:                                          # noqa: BLE001
        pass
    up = here
    for _ in range(6):          # 逐级上溯：源码态 3 级到根，frozen 态 4~5 级到根
        up = os.path.dirname(up)
        cands.append(up)
    cands.append(os.path.join(os.getcwd()))
    cands.append(os.path.dirname(os.getcwd()))
    seen = set()
    for c in cands:
        if not c or c in seen:
            continue
        seen.add(c)
        if os.path.isfile(os.path.join(c, "gradlew.bat")):
            return c
    # 没找到：给出最有希望的那个（用于报错时提示搜索路径）
    for c in seen:
        if os.path.isdir(os.path.join(c, "app")):
            return c
    return cands[0] if cands else here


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
        # 2026-12-16：exe 里偶发 rc=5（Windows 错误 5＝子进程被拒创建，常见于
        # 杀软扫描/受控台瞬间冲突）。这属于**可重试**故障，自动重跑一次再判失败。
        self._retry_left = 0
        self._cmd = None
        self._cwd = None
        self._label = ""
        self._init_ui()
        QTimer.singleShot(0, self._refresh_info)

    def _init_ui(self):
        v = QVBoxLayout(self)
        title = QLabel("📱 APK 编译 / 安装（gradlew assembleDebug → adb install -r）")
        title.setStyleSheet("font-weight:bold;color:#FFD54F;font-size:15px;")
        v.addWidget(title)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#90A4AE;font-size:15px;")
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
        self.status.setStyleSheet("color:#2ecc71;font-size:15px;")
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
        self._cmd = cmd
        self._cwd = cwd
        self._label = label
        for b in (self.btn_build, self.btn_devices, self.btn_install):
            b.setEnabled(False)
        self.status.setText("⏳ %s 启动中…" % label)
        self.log.appendPlainText("\n$ %s" % " ".join(cmd))
        # ⚠ 2026-12-16 修三个真 bug（exe 里点「编译 APK」必失败的根因）：
        # ① cwd 必须在 start() **之前**设置，否则 gradlew 在 exe 的 dist 目录里跑 →
        #    找不到 wrapper/项目。（原代码 start() 在 setWorkingDirectory() 之前。）
        # ② Windows 上 QProcess **不能直接执行 .bat** → 必须走 `cmd.exe /c`。
        #    （原代码 self.proc.start("gradlew.bat", ...) 直接失败，exe 里表现为「编译失败」。）
        # ③ 注入统一环境变量（PYTHONUTF8 等）+ 隐藏控制台窗口（否则弹黑窗）。
        if cwd:
            self.proc.setWorkingDirectory(cwd)
        try:
            from ui.gui import py_runner as _pr
            _pr.hide_qprocess_window(self.proc)
            penv = QProcessEnvironment.systemEnvironment()
            for k, v in _pr.make_env().items():
                penv.insert(k, v)
            self.proc.setProcessEnvironment(penv)
        except Exception:                                          # noqa: BLE001
            pass
        self.proc.start(cmd[0], cmd[1:])

    def _on_out(self):
        raw = self.proc.readAllStandardOutput().data().decode("utf-8", "replace")
        if raw:
            self.log.appendPlainText(raw.rstrip())

    def _on_finished(self, code, status):
        self._busy = False
        # 2026-12-16：rc=5（Windows ERROR_ACCESS_DENIED，子进程被拒创建）是**偶发**故障，
        # 自动重跑一次再判失败，避免用户白等一轮才发现没编上。
        if code == 5 and self._retry_left > 0:
            self._retry_left -= 1
            self.status.setText("🔁 子进程被环境拦（rc=5），自动重试…")
            self.status.setStyleSheet("color:#FFD54F;font-size:15px;")
            self.log.appendPlainText(
                "\n⚠ 上一次以 exit=5 结束（Windows 拒绝创建子进程，杀软/受控台瞬时冲突），"
                "自动重试一次…")
            QTimer.singleShot(2000, self._retry_run)
            return
        for b in (self.btn_build, self.btn_devices, self.btn_install):
            b.setEnabled(True)
        ok = (code == 0)
        self.status.setText(("✅ 完成（rc=%d）" % code) if ok else ("❌ 失败（rc=%d）" % code))
        self.status.setStyleSheet("color:%s;font-size:15px;" % ("#2ecc71" if ok else "#ff5252"))
        if not ok:
            # 2026-12-16：把最常见的两种失败原因直接说清楚，别让用户猜
            txt = self.log.toPlainText()
            if "AAPT2" in txt or "Daemon startup failed" in txt:
                self.log.appendPlainText(
                    "\n⚠ 这是 Android 构建工具（AAPT2）启动失败："
                    "通常发生在 IDE 沙箱里派生的子进程被拦。"
                    "→ 请在**系统终端**执行：\n"
                    "    cd %s && gradlew.bat :app:assembleDebug --no-daemon" % _ROOT)
            elif "exit=5" in txt or "CreateProcess" in txt:
                self.log.appendPlainText(
                    "\n⚠ 子进程被环境拦截（exit=5）：请在**系统终端**执行 gradlew.bat。")
            self.log.appendPlainText(
                "\n（完整命令：cd %s && gradlew.bat :app:assembleDebug --no-daemon）" % _ROOT)
        self._refresh_info()

    def _retry_run(self):
        if self._cmd:
            self._run(self._cmd, cwd=self._cwd, label=self._label)

    def build(self):
        if not os.path.isfile(_GRADLEW):
            self.status.setText("❌ 找不到 gradlew.bat：%s" % _GRADLEW)
            self.log.appendPlainText(
                "❌ 找不到仓库根（gradlew.bat）。\n"
                "已搜索：%s\n"
                "→ 请设环境变量 STOCKANALYSIS_ROOT=<仓库根> 后重启 exe。"
                % os.path.dirname(_GRADLEW))
            return
        self._retry_left = 1          # 允许自动重试一次
        # .bat 不能被 QProcess 直接执行 → 走 cmd.exe /c
        # 用相对名 "gradlew.bat" + cwd=_ROOT，避免路径含空格时 cmd 引号处理出错
        self._run(["cmd.exe", "/c", "gradlew.bat", ":app:assembleDebug", "--no-daemon"],
                  cwd=_ROOT, label="编译 APK")

    def devices(self):
        self._retry_left = 0
        self._run([_adb(), "devices"], cwd=_ROOT, label="查设备")

    def install(self):
        if not os.path.isfile(_APK):
            self.status.setText("❌ APK 不存在，请先编译")
            return
        self._retry_left = 0
        self._run([_adb(), "install", "-r", _APK], cwd=_ROOT, label="安装 APK")
