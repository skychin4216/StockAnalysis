# -*- coding: utf-8 -*-
"""运维命令（2026-12-01 新增）：把原来只能在终端敲的 smalltools 命令收进 exe UI。

用户口径：「命令操作尽量集成到 UI」。本页只做三件事——拼命令、起子进程、把 stdout 贴到日志框，
不实现任何逻辑，真正的口径全部留在 smalltools 脚本里（单一事实源）。

三个子页
--------
① K 线维护：`kline/kline_rebuild.py`（价格事实源体检/重建）+ `kline/kline_expand_highdiv.py`（高息池补全）
② 云同步：`push_bundle.py --upload` / `cloud_upload_params.py` / `cloud_upload_db.py` /
   `tools/push_bigfile.py`（USB 直推免流量）/ `cloud_download.py`（拉手机上传包）
③ 事件与新闻：`news/event_kb.py`（活跃宏观事件）/ `news/offhour_watch.py --drain`（非交易时段新闻池）/
   `tools/refer_docs_watch.py`（外部资料台账）/ `news/news_watch.py --links`（新闻留档）
"""
import json
import os

from PyQt5.QtCore import QProcess, QProcessEnvironment
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                             QPushButton, QSpinBox, QTabWidget, QVBoxLayout,
                             QWidget)

from ui.gui import py_runner

_OK = QColor("#1B7A3D")
_BAD = QColor("#C62828")


class _Runner(QWidget):
    """命令面板基类：一行按钮 + 输出日志。子类在 _build_bar() 里加按钮。"""

    TITLE = ""
    HINT = ""
    SCRIPT = ""          # 相对 smalltools 的脚本名

    def __init__(self, parent=None):
        super().__init__(parent)
        self.st_dir = py_runner.smalltools_dir()
        self.py = py_runner.python_exe()
        self.data = py_runner.data_dir()
        self.proc = None
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)

        self.status = QLabel(self.HINT or "")
        self.status.setStyleSheet("color:#666;")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        v.addLayout(self._build_bar())

        self.log = QPlainTextEdit()
        f = QFont("Consolas")
        f.setPointSize(9)
        self.log.setFont(f)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setPlaceholderText("命令输出会显示在这里")
        v.addWidget(self.log, 1)

    def _build_bar(self):
        lay = QHBoxLayout()
        lay.addStretch(1)
        return lay

    def _mk_btn(self, lay, text, slot, tip=""):
        b = QPushButton(text)
        if tip:
            b.setToolTip(tip)
        b.clicked.connect(slot)
        lay.addWidget(b)
        return b

    def run(self, script, args, note=""):
        if not self.st_dir or not self.py:
            self.status.setText("需要 smalltools 目录 + python 解释器")
            return
        path = script if os.path.isabs(script) else os.path.join(self.st_dir, script)
        if not os.path.isfile(path):
            self.status.setText("未找到脚本 %s" % path)
            return
        self.log.appendPlainText("$ python %s %s" % (os.path.basename(path), " ".join(args)))
        self.status.setText("⏳ 运行中：%s" % (note or os.path.basename(path)))
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(self.st_dir)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self.proc)
        penv = QProcessEnvironment.systemEnvironment()
        for k, val in py_runner.make_env().items():
            penv.insert(k, val)
        self.proc.setProcessEnvironment(penv)
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_done)
        self.proc.start(self.py, [path] + list(args))

    def _on_out(self):
        if not self.proc:
            return
        raw = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self.log.appendPlainText(line.rstrip())
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _on_done(self, code, _status):
        self.status.setText(("✅ 完成 exit=%s" % code) if code == 0 else ("❌ 失败 exit=%s" % code))
        self.status.setStyleSheet("color:%s;" % (_OK.name() if code == 0 else _BAD.name()))
        self.after_done()

    def after_done(self):
        pass


# ══════════════════════════ ① K 线维护 ══════════════════════════
class KlinePanel(_Runner):
    TITLE = "K 线维护"
    SCRIPT = "kline/kline_rebuild.py"
    HINT = "价格事实源 = data/kline_store.json；体检不写盘，重建才写回（重建前建议先备份）"

    def __init__(self, parent=None):
        self.codes_edit = None
        super().__init__(parent)
        self.refresh_status()

    def _build_bar(self):
        lay = QHBoxLayout()
        self._mk_btn(lay, "🔍 体检（不写盘）",
                     lambda: self.run("kline/kline_rebuild.py", ["--audit"], "体检"))
        # 2026-12-06：动态基础池（周更 Top500 + 滞回 buffer）+ 按年 K 线分片推送
        self._mk_btn(lay, "🔄 重建基础池500(滞回)",
                     lambda: self.run("screen/midcap_dynamic.py",
                                      ["--top", "500", "--buffer", "50"], "动态基础池"),
                     "只取本机有 K 线的活跃 Top500，保留 450~550 名旧票，写回 PC/APK 两份")
        self._mk_btn(lay, "📦 K线按年推送",
                     lambda: self.run("push/push_kline_years.py",
                                      ["--push", "--years", "2024,2025,2026"], "按年推送"),
                     "adb push 近 3 年分片到手机 files/push/kline/")
        self._mk_btn(lay, "📋 高息缺口清单",
                     lambda: self.run("kline/kline_expand_highdiv.py", ["--list"], "高息缺口"))
        self._mk_btn(lay, "⬇ 高息抓取 + 重建",
                     lambda: self.run("kline/kline_expand_highdiv.py",
                                      ["--fetch", "--build", "--limit", "300"],
                                      "高息池补全"),
                     "抓 raw 缓存后重建并写回 store，约 3~8 分钟")
        self._mk_btn(lay, "🔧 重建全部受影响票",
                     lambda: self.run("kline/kline_rebuild.py", ["--all-affected", "--apply"],
                                      "重建受影响票"),
                     "会写回 data/kline_store.json")
        lay.addWidget(QLabel("指定票"))
        self.codes_edit = QLineEdit()
        self.codes_edit.setPlaceholderText("sh600188 sh601225（空格分隔）")
        self.codes_edit.setMaximumWidth(280)
        lay.addWidget(self.codes_edit)
        self._mk_btn(lay, "重建这些", self._run_codes)
        self._mk_btn(lay, "重载概况", self.refresh_status)
        return lay

    def _run_codes(self):
        txt = (self.codes_edit.text() or "").strip()
        if not txt:
            self.status.setText("先填要重建的代码（空格分隔）")
            return
        self.run("kline/kline_rebuild.py", ["--codes"] + txt.split() + ["--apply"], "重建指定票")

    def refresh_status(self):
        """概况用 kline_health.json + 文件 mtime/size —— 不 json.load 整个 350MB store。"""
        path = os.path.join(self.data or "", "kline_store.json")
        if not os.path.isfile(path):
            self.status.setText("未找到 %s" % path)
            return
        import time
        mb = os.path.getsize(path) / 1048576.0
        mt = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
        bits = ["kline_store.json %.0f MB · 更新 %s" % (mb, mt)]
        hp = os.path.join(self.data or "", "kline_health.json")
        if os.path.isfile(hp):
            try:
                with open(hp, encoding="utf-8") as f:
                    h = json.load(f)
                bits.append("体检 %s：%s 只 / 脏点 %s / 截断(2016前) %s / 待人工 %s"
                            % (h.get("generated") or "?", h.get("codes", "?"),
                               h.get("dirty", "?"), h.get("truncate_pre2016", "?"),
                               h.get("needs_manual", "?")))
            except Exception:  # noqa: BLE001
                pass
        self.status.setText(" ｜ ".join(bits))


# ══════════════════════════ ② 云同步 ══════════════════════════
class CloudPanel(_Runner):
    TITLE = "云同步"
    HINT = "COS = 腾讯云对象存储；>1MB 大文件（行情库）优先走 USB 直推，免流量"

    def _build_bar(self):
        lay = QHBoxLayout()
        self._mk_btn(lay, "⬆ 上传精选推送包",
                     lambda: self.run("push/push_bundle.py", ["--upload"], "上传 push_latest"),
                     "push_latest.json + 结构化表格，APK 消费这份")
        self._mk_btn(lay, "⬆ 上传拟合参数",
                     lambda: self.run("cloud/cloud_upload_params.py", [], "上传参数"))
        self._mk_btn(lay, "⬆ 上传行情库(COS)",
                     lambda: self.run("cloud/cloud_upload_db.py", [], "上传 market_data.db"),
                     "170MB，慢；能用 USB 直推就用右边那个")
        self._mk_btn(lay, "🔌 USB 直推行情库",
                     lambda: self.run("tools/push_bigfile.py", ["db"], "adb push 行情库"),
                     "adb push 到 APK 私有目录，最快")
        self._mk_btn(lay, "📋 push 清单",
                     lambda: self.run("tools/push_bigfile.py", ["list"], "push 清单"))
        self._mk_btn(lay, "⬇ 拉手机上传包",
                     lambda: self.run("cloud/cloud_download.py", ["--max", "1", "--merge"],
                                      "下载手机上传包"))
        self._mk_btn(lay, "⬇ 下载参数回流",
                     lambda: self.run("cloud/cloud_download.py", ["--params"], "下载参数"))
        return lay


# ══════════════════════════ ③ 事件与新闻 ══════════════════════════
class IntelPanel(_Runner):
    TITLE = "事件与新闻"
    HINT = "事件库 / 新闻池 / 外部资料 / 新闻留档——原来都是终端命令，这里一键看"

    def __init__(self, parent=None):
        self.date_edit = None
        self.links_spin = None
        super().__init__(parent)
        self.load_events_table()

    def _build_bar(self):
        lay = QHBoxLayout()
        lay.addWidget(QLabel("日期"))
        self.date_edit = QLineEdit()
        self.date_edit.setPlaceholderText("YYYY-MM-DD（空=今天）")
        self.date_edit.setMaximumWidth(140)
        lay.addWidget(self.date_edit)
        self._mk_btn(lay, "📅 活跃事件", self._run_events,
                     "查 event_library.json 在该日生效的宏观事件")
        self._mk_btn(lay, "🧹 新闻池 drain",
                     lambda: self.run("news/offhour_watch.py", ["--drain"], "消费新闻池"))
        self._mk_btn(lay, "📄 外部资料扫描",
                     lambda: self.run("tools/refer_docs_watch.py", [], "扫描 refer_docs"),
                     "扫 E:\\Android\\refer_docs 有无新文档")
        self._mk_btn(lay, "📚 资料台账",
                     lambda: self.run("tools/refer_docs_watch.py", ["--list"], "台账"))
        lay.addWidget(QLabel("留档"))
        self.links_spin = QSpinBox()
        self.links_spin.setRange(5, 200)
        self.links_spin.setValue(20)
        self.links_spin.setSuffix(" 条")
        lay.addWidget(self.links_spin)
        self._mk_btn(lay, "🔗 新闻留档",
                     lambda: self.run("news/news_watch.py",
                                      ["--links", str(self.links_spin.value())], "新闻留档"))
        return lay

    def _run_events(self):
        import datetime
        d = (self.date_edit.text() or "").strip() or datetime.date.today().isoformat()
        self.run("news/event_kb.py", [d], "活跃事件 %s" % d)

    def load_events_table(self):
        """静态载入事件库，直接在日志区先给一份概览（不用起进程）。"""
        p = os.path.join(py_runner.repo_root() or "", "app", "src", "main", "assets",
                         "macro_events", "event_library.json")
        if not os.path.isfile(p):
            return
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
        except Exception:  # noqa: BLE001
            return
        types = doc.get("event_types") or []
        insts = doc.get("instances") or []
        upd = (doc.get("meta") or {}).get("updated") or "?"
        self.log.appendPlainText("事件库 %s：类型 %d 个 / 实例 %d 条 / 更新 %s"
                                 % (os.path.basename(p), len(types), len(insts), upd))
        for t in types[:20]:
            self.log.appendPlainText("  · %-22s %s" % (t.get("id"), t.get("name") or ""))



class DaemonPanel(_Runner):
    """守护与日常任务（2026-12-06）：把后台实际跑的命令补成 exe 控件。"""
    TITLE = "守护与任务"
    HINT = "与 PC 守护/盘段脚本同命令；日志在本页下方。重启守护请在系统终端执行以避免沙箱子进程 exit=5。"

    def _build_bar(self):
        lay = QHBoxLayout()
        self._mk_btn(lay, "📊 守护状态",
                     lambda: self.run("daemon/daemon_ctl.py", ["status"], "守护状态"))
        self._mk_btn(lay, "⬇ 增量K线",
                     lambda: self.run("ingest/update_cache_inc.py", [], "增量K线"),
                     "补最新交易日 K 线（约 1~2 分钟）")
        self._mk_btn(lay, "📡 情报一轮",
                     lambda: self.run("market/market_scan.py", ["--once"], "盘中情报一轮"))
        self._mk_btn(lay, "📰 新闻一轮",
                     lambda: self.run("news/daily_intel.py", ["--dry"], "新闻一轮(不推送)"))
        self._mk_btn(lay, "🎯 选股一轮(不推送)",
                     lambda: self.run("publish_candidates.py", ["--dry", "--no-push"], "选股一轮"))
        self._mk_btn(lay, "📈 工作台统计上传",
                     lambda: self.run("workbench/stats_workbench.py", ["--upload"], "统计重生成+上传"))
        self._mk_btn(lay, "🔁 雷达刷新+上传",
                     lambda: self.run("screen/ambush_rank.py", ["--save", "--upload"], "雷达刷新"))
        self._mk_btn(lay, "🩺 GUI体检",
                     lambda: self.run("tools/gui_tab_smoke.py", [], "GUI 冒烟"))
        return lay

# ══════════════════════════ 容器 ══════════════════════════
class OpsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.inner = QTabWidget()
        self.kline = KlinePanel()
        self.cloud = CloudPanel()
        self.intel = IntelPanel()
        self.daemon = DaemonPanel()
        self.inner.addTab(self.kline, "K 线维护")
        self.inner.addTab(self.cloud, "云同步")
        self.inner.addTab(self.intel, "事件与新闻")
        self.inner.addTab(self.daemon, "守护与任务")
        lay.addWidget(self.inner)
