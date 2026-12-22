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
④ QMT 强制选择：`qmt/qmt_force_select.py`（数据源档位 / 竞价龙头 / 强制推模拟盘 / 链路自检）
⑤ 终端命令（2026-12-06）：下拉「类别 → 命令 → 功能」，选中即显示该命令有哪些功能、
   参数自动填入可编辑框；不新增一命令一按钮，命令表 TERMINAL_COMMANDS 是单一事实源。
⑥ 自定义命令（2026-12-09）：终端命令页底部加自由输入框（回车即执行），可粘贴任意
   `python smalltools/xxx.py --args` 一行；不以 .py 结尾的（Gradle / shell）只复制到剪贴板。

用户口径：「命令操作尽量集成到 UI」。本页只做四件事——拼命令、起子进程、把 stdout 贴到日志框、
必要时复制源码/命令到剪贴板，不实现任何逻辑，真正的口径全部留在 smalltools 脚本里（单一事实源）。
"""
import json
import os
import re
import shlex

from PyQt5.QtCore import QProcess, QProcessEnvironment, QSignalBlocker, Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                             QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                             QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget)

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
        bar = self._build_bar()
        if isinstance(bar, QWidget):
            v.addWidget(bar)
        else:
            v.addLayout(bar)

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

    def _mk_more(self, lay, items, text="更多 ▾"):
        """低频命令收进「更多」菜单（2026-12-09）： kept 常用按钮直接可见，其余按需展开。"""
        b = QToolButton()
        b.setText(text)
        b.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(b)
        for item in items:
            label, slot = item[0], item[1]
            tip = item[2] if len(item) > 2 else ""
            act = m.addAction(label)
            act.triggered.connect(slot)
            if tip:
                act.setToolTip(tip)
        b.setMenu(m)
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
        # 2026-12-09：低频重建/推送收进「更多」，首屏只留高频三项。
        self._mk_more(lay, [
            ("🔄 重建基础池500(滞回)",
             lambda: self.run("screen/midcap_dynamic.py",
                              ["--top", "500", "--buffer", "50"], "动态基础池"),
             "只取本机有 K 线的活跃 Top500，保留 450~550 名旧票，写回 PC/APK 两份"),
            ("📦 K线按年推送",
             lambda: self.run("push/push_kline_years.py",
                              ["--push", "--years", "2024,2025,2026"], "按年推送"),
             "adb push 近 3 年分片到手机 files/push/kline/"),
            ("📋 高息缺口清单",
             lambda: self.run("kline/kline_expand_highdiv.py", ["--list"], "高息缺口")),
            ("⬇ 高息抓取 + 重建",
             lambda: self.run("kline/kline_expand_highdiv.py",
                              ["--fetch", "--build", "--limit", "300"], "高息池补全"),
             "抓 raw 缓存后重建并写回 store，约 3~8 分钟"),
            ("🔧 重建全部受影响票",
             lambda: self.run("kline/kline_rebuild.py", ["--all-affected", "--apply"],
                              "重建受影响票"),
             "会写回 data/kline_store.json"),
        ])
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
        self._mk_btn(lay, "🔌 USB 直推行情库",
                     lambda: self.run("tools/push_bigfile.py", ["db"], "adb push 行情库"),
                     "adb push 到 APK 私有目录，最快")
        self._mk_more(lay, [
            ("⬆ 上传拟合参数",
             lambda: self.run("cloud/cloud_upload_params.py", [], "上传参数")),
            ("⬆ 上传行情库(COS)",
             lambda: self.run("cloud/cloud_upload_db.py", [], "上传 market_data.db"),
             "170MB，慢；能用 USB 直推就用上面那个"),
            ("📋 push 清单",
             lambda: self.run("tools/push_bigfile.py", ["list"], "push 清单")),
            ("⬇ 拉手机上传包",
             lambda: self.run("cloud/cloud_download.py", ["--max", "1", "--merge"],
                              "下载手机上传包")),
            ("⬇ 下载参数回流",
             lambda: self.run("cloud/cloud_download.py", ["--params"], "下载参数")),
        ])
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
        lay.addWidget(QLabel("留档"))
        self.links_spin = QSpinBox()
        self.links_spin.setRange(5, 200)
        self.links_spin.setValue(20)
        self.links_spin.setSuffix(" 条")
        lay.addWidget(self.links_spin)
        self._mk_btn(lay, "🔗 新闻留档",
                     lambda: self.run("news/news_watch.py",
                                      ["--links", str(self.links_spin.value())], "新闻留档"))
        self._mk_more(lay, [
            ("📄 外部资料扫描",
             lambda: self.run("tools/refer_docs_watch.py", [], "扫描 refer_docs"),
             "扫 E:\\Android\\refer_docs 有无新文档"),
            ("📚 资料台账",
             lambda: self.run("tools/refer_docs_watch.py", ["--list"], "台账")),
        ])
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



class _DropdownPanel(_Runner):
    """「类别 → 命令 → 功能 → 参数」三级下拉基类（2026-12-06）。

    QMT 强制选择页与终端命令页共用同一套交互/拼命令逻辑，避免两处手搓走形。
    子类只需提供 COMMANDS（命令表，单一事实源）与可选的 action 方法。
    """
    COMMANDS = ()
    DETAIL_MAX_H = 420          # 2026-12-09：按功能条数自适应，兼顾窗口总高不出现外层滚动

    def __init__(self, parent=None):
        self.group_combo = None
        self.cmd_combo = None
        self.func_combo = None
        self.args_edit = None
        self.detail = None
        self._loading = False
        super().__init__(parent)
        self._make_splitter()
        self._fill_groups()

    def _make_splitter(self):
        """控件区与日志区之间加可拖动分隔条（用户口径：单击长按上下移动）。"""
        v = self.layout()
        top = getattr(self, "_cmd_host", None)
        if top is None or v is None:
            return
        v.removeWidget(top)
        v.removeWidget(self.log)
        sp = QSplitter(Qt.Vertical)
        sp.setObjectName("cmd_log_splitter")
        sp.addWidget(top)
        sp.addWidget(self.log)
        sp.setStretchFactor(0, 1)
        sp.setStretchFactor(1, 1)
        sp.setSizes([420, 260])
        v.insertWidget(1, sp)
        self._cmd_splitter = sp

    def _build_bar(self):
        """两行布局：类别/命令/功能各占足够宽度，参数独占一行；功能清单整屏可见。"""
        host = QWidget()
        self._cmd_host = host
        v = QVBoxLayout(host)
        row = QHBoxLayout()
        row.addWidget(QLabel("类别"))
        self.group_combo = QComboBox()
        self.group_combo.setMaximumWidth(170)
        self.group_combo.view().setMinimumWidth(340)
        row.addWidget(self.group_combo)
        row.addWidget(QLabel("命令"))
        self.cmd_combo = QComboBox()
        self.cmd_combo.setMinimumWidth(420)
        self.cmd_combo.view().setMinimumWidth(620)
        row.addWidget(self.cmd_combo, 1)
        row.addWidget(QLabel("功能"))
        self.func_combo = QComboBox()
        self.func_combo.setMinimumWidth(340)
        self.func_combo.view().setMinimumWidth(620)
        row.addWidget(self.func_combo, 1)
        v.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("参数"))
        self.args_edit = QLineEdit()
        self.args_edit.setPlaceholderText("可直接编辑参数后再执行")
        row2.addWidget(self.args_edit, 1)
        self._mk_btn(row2, "▶ 执行", self._exec)
        self._mk_btn(row2, "⧉ 复制", self._copy)
        v.addLayout(row2)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.detail.setFixedHeight(self.DETAIL_MAX_H)
        self.detail.setPlaceholderText("选中命令后，这里列出它有哪些功能")
        v.addWidget(self.detail)

        self.group_combo.currentIndexChanged.connect(self._on_group)
        self.cmd_combo.currentIndexChanged.connect(self._on_cmd)
        self.func_combo.currentIndexChanged.connect(self._on_func)
        return host

    def _fill_groups(self):
        groups = []
        for c in self.COMMANDS:
            if c["group"] not in groups:
                groups.append(c["group"])
        self._loading = True
        self.group_combo.addItems(groups)
        self._loading = False
        self._on_group(self.group_combo.currentIndex())

    def _cmds(self):
        g = self.group_combo.currentText() if self.group_combo else ""
        return [c for c in self.COMMANDS if c["group"] == g]

    def _cur(self):
        cmds = self._cmds()
        i = self.cmd_combo.currentIndex() if self.cmd_combo else -1
        return cmds[i] if cmds and 0 <= i < len(cmds) else None

    def _on_group(self, _idx):
        if self._loading or self.cmd_combo is None:
            return
        self._loading = True
        self.cmd_combo.clear()
        self.cmd_combo.addItems([c["label"] for c in self._cmds()])
        self._loading = False
        self._on_cmd(self.cmd_combo.currentIndex())

    def _on_cmd(self, _idx):
        if self._loading or self.func_combo is None:
            return
        c = self._cur()
        if not c:
            return
        self._loading = True
        self.func_combo.clear()
        self.func_combo.addItems([f[0] for f in c["funcs"]])
        self._loading = False
        lines = [c["desc"], "", "功能清单（%d 项）：" % len(c["funcs"])]
        for name, _args, tip in c["funcs"]:
            lines.append("  · %s — %s" % (name, tip))
        self.detail.setPlainText("\n".join(lines))
        # 高度随功能条数自适应：选中命令后一眼看完全部功能，不再被 115px 逼出滚动条。
        # 不用 document().size() —— 未 show 时宽度为 0，会算出 84px 的假高度。
        nlines = len(lines) + len(c.get("desc") or "") // 90
        self.detail.setFixedHeight(max(100, min(self.DETAIL_MAX_H, 22 + 18 * nlines)))
        self._on_func(self.func_combo.currentIndex())

    def _on_func(self, _idx):
        if self._loading or self.args_edit is None:
            return
        c = self._cur()
        i = self.func_combo.currentIndex() if self.func_combo else -1
        if not c or i < 0 or i >= len(c["funcs"]):
            return
        name, args, tip = c["funcs"][i]
        self.args_edit.setText(args if isinstance(args, str) else " ".join(args))
        self.status.setText("%s → %s：%s" % (c["label"], name, tip))

    def _full_cmd(self):
        """→ (可复制的完整命令, (script, args) 或 None)。None=只复制不执行。"""
        c = self._cur()
        if not c:
            return "", None
        txt = (self.args_edit.text() or "").strip() if self.args_edit else ""
        if c.get("script") is None:
            return txt, None
        full = ("python smalltools/%s %s" % (c["script"], txt)).rstrip()
        try:
            return full, (c["script"], shlex.split(txt))
        except ValueError as e:
            self.status.setText("参数引号不配对：%s" % e)
            return full, None

    def _exec(self):
        c = self._cur()
        action = (c or {}).get("action")
        if action:
            fn = getattr(self, action, None)
            if fn:
                fn()
            else:
                self.status.setText("未实现的本地动作：%s" % action)
            return
        full, parsed = self._full_cmd()
        if not full:
            return
        if parsed is None:
            QApplication.clipboard().setText(full)
            self.log.appendPlainText("$ %s  [已复制，请在系统终端执行]" % full)
            self.status.setText("⧉ 已复制到剪贴板（构建类请在系统终端运行）")
            return
        self.run(parsed[0], parsed[1], c["label"] if c else "命令")

    def _copy(self):
        c = self._cur()
        if (c or {}).get("action"):
            self._exec()
            return
        full, _ = self._full_cmd()
        if full:
            QApplication.clipboard().setText(full)
            self.status.setText("⧉ 已复制：%s" % full)


class DaemonPanel(_Runner):
    """守护与日常任务（2026-12-06）：把后台实际跑的命令补成 exe 控件。"""
    TITLE = "守护与任务"
    HINT = "与 PC 守护/盘段脚本同命令；日志在本页下方。重启守护请在系统终端执行以避免沙箱子进程 exit=5。"

    def _build_bar(self):
        lay = QHBoxLayout()
        self._mk_btn(lay, "📊 守护状态",
                     lambda: self.run("daemon/daemon_ctl.py", ["status"], "守护状态"))
        self._mk_btn(lay, "🎯 选股一轮(不推送)",
                     lambda: self.run("publish_candidates.py", ["--dry", "--no-push"], "选股一轮"))
        self._mk_more(lay, [
            ("⬇ 增量K线",
             lambda: self.run("ingest/update_cache_inc.py", [], "增量K线"),
             "补最新交易日 K 线（约 1~2 分钟）"),
            ("📡 情报一轮",
             lambda: self.run("market/market_scan.py", ["--once"], "盘中情报一轮")),
            ("📰 新闻一轮",
             lambda: self.run("news/daily_intel.py", ["--dry"], "新闻一轮(不推送)")),
            ("📈 工作台统计上传",
             lambda: self.run("workbench/stats_workbench.py", ["--upload"], "统计重生成+上传")),
            ("🔁 雷达刷新+上传",
             lambda: self.run("screen/ambush_rank.py", ["--save", "--upload"], "雷达刷新")),
            ("🩺 GUI体检",
             lambda: self.run("tools/gui_tab_smoke.py", [], "GUI 冒烟")),
        ])
        return lay


# ══════════════════════════ ④ QMT 强制选择 ══════════════════════════
# ══════════════════════════ QMT 强制选择（按功能分类，2026-12-06） ══════════════════════════
# 用户口径：「单按钮的组合写法按功能分类分成几个下拉」。
# 与终端命令页共用 _DropdownPanel，命令表 QMT_COMMANDS 是单一事实源，
# 真正的实现全在 smalltools/qmt/*，本页只拼命令 / 复制源码。
def strategy_version(name="WBO.py"):
    """读取 core/qmt/<name> 顶部唯一版本常量（改版本只改策略文件顶部一行）。"""
    try:
        root = py_runner.repo_root() or r"E://Android//StockAnalysis"
        p = os.path.join(root, "core", "qmt", name)
        s = open(p, encoding="utf-8").read()
        m = re.search(r"^[A-Z_]+_VERSION\s*=\s*['\"]([^'\"]+)['\"]", s, re.M)
        if m:
            return m.group(1)
    except Exception:
        pass
    return "?"


STRATEGY_VERSION = strategy_version("WBO.py")  # 兼容旧引用；各策略以自身顶部常量为准
STRATEGY_FILES = {
    "WBO.py": "唯一下单实例：股票/竞价/订单验签（1分钟）",
    "WBO_Meta.py": "数据实例：快探测 + cb_export.json（不下单）",
    "WBO_CB.py": "可转债 T+0 决策实例（默认观察，cb_live.flag 打开才写单）",
}

QMT_COMMANDS = [
    {"group": "① 数据源档位", "label": "数据源 qmt_force_select", "script": "qmt/qmt_force_select.py",
     "desc": "读/写 data/qmt_bridge/data_source.flag。AUTO=QMT新鲜优先否则本地；QMT=强制桥接（断链抛错，不静默回退）；OFFLINE=只用离线库。进页直接读 flag 显示当前档位（不启子进程）。",
     "funcs": [
         ("读取当前档位", ["--source-show"], "只看不写，输出当前档位与环境变量"),
         ("设为 AUTO", ["--source", "AUTO"], "恢复自动（推荐默认）"),
         ("设为 QMT", ["--source", "QMT"], "强制 QMT 桥接，fail-closed"),
         ("设为 OFFLINE", ["--source", "OFFLINE"], "只走本地 kline_store"),
     ]},
    {"group": "② 集合竞价", "label": "竞价龙头 qmt_force_select", "script": "qmt/qmt_force_select.py",
     "desc": "9:25 集合竞价龙头榜：QMT 全推快照（qmt_l1）优先 → core/auction_feed → screen/auction_leader。--top 控制榜长。",
     "funcs": [
         ("Top10 龙头", ["--leaders", "--top", "10"], "下发竞价票池请求并重算 Top10"),
         ("Top5 龙头", ["--leaders", "--top", "5"], "更集中的龙头榜"),
         ("Top20 龙头", ["--leaders", "--top", "20"], "扩大观察范围"),
         ("龙头+推送", ["--all"], "先算竞价龙头，再强制推送（无龙头回退主表）"),
     ]},
    {"group": "③ 强制推单", "label": "推单 qmt_force_select", "script": "qmt/qmt_force_select.py",
     "desc": "绕开「非 09:25~15:05」「推送非当日」两道闸把候选写进 QMT 模拟盘 orders.json；live+token+30s心跳+HMAC+主板+单笔3万 六道安全闸不绕。推荐组合：先 --clear，再 --push --keepalive 300。",
     "funcs": [
         ("预览订单", ["--preview"], "只算不写：主板/实时价/股数/金额"),
         ("只预览不写单", ["--push", "--dry"], "走完整推单计算但不落 orders.json"),
         ("强制选择→模拟盘", ["--push"], "写单后自动续期保活最多 5 分钟，回显 SENT/DEAL"),
         ("推单+指定保活", ["--push", "--keepalive", "300"], "推荐：覆盖 ≥2 轮 QMT 轮询"),
         ("推单+不保活", ["--push", "--no-keepalive"], "仅调试；心跳 30s TTL 会让订单 BLOCKED"),
         ("用已存龙头推单", ["--push", "--use-leaders"], "复用上次竞价龙头，不重新算榜"),
     ]},
    {"group": "④ 保活与清理", "label": "心跳/清理 qmt_force_select", "script": "qmt/qmt_force_select.py",
     "desc": "WBO 文件桥接按 CHECK_INTERVAL_SEC=10s 轮询 orders.json，但每轮还要导出全历史K线/分钟线/竞价快照，实际读单可能滞后；live+token TTL 只有 30s，观察到 BLOCKED 即令牌过期。保活只重签 meta/心跳，不改 orders/consumed，安全闸一个都没放宽。",
     "funcs": [
         ("心跳续期 300s", ["--keepalive", "300"], "对已下单未消费的单续期，全部消费即提前结束"),
         ("心跳续期 600s", ["--keepalive", "600"], "更长的观察窗口"),
         ("清空残留单", ["--clear"], "清未消费订单，避免模型重启重放成 EXPIRED/BLOCKED"),
     ]},
    {"group": "⑤ 诊断与对账", "label": "链路状态 qmt_force_select", "script": "qmt/qmt_force_select.py",
     "desc": "一屏看全：QMT 策略 print 日志路径、活跃 reqid、banner、心跳 age、未消费订单、fills 分布、模拟持仓、竞价快照/龙头、META_FULL_EXPORT/CB_EXPORT 计数。",
     "funcs": [
         ("全链路状态", [], "无参数 = 状态自检"),
         ("状态+数据源", ["--source-show"], "单独看数据源档位"),
     ]},
    {"group": "⑤ 诊断与对账", "label": "开盘预检 qmt_preflight", "script": "qmt/qmt_preflight.py",
     "desc": "开盘前逐项检查 QMT 进程、桥接文件、心跳、账号、模拟盘开关。"
             "默认只读 push_latest 给候选数（秒回）；--deep 才跑完整共振链路（加载全量 K 线，约 30 秒）。",
     "funcs": [("预检（快）", [], "秒回版，推荐日常用"),
               ("预检 --deep", ["--deep"], "完整共振链路，慢但能验证选股 DAG")]},
    {"group": "⑤ 诊断与对账", "label": "模拟盘对账 qmt_sim_audit", "script": "qmt/qmt_sim_audit.py",
     "desc": "从 fills.json + QMT 日志重建模拟持仓台账，核对「已报未成交/已成交」。",
     "funcs": [("对账", [], "打印模拟持仓与委托状态")]},
    {"group": "⑤ 诊断与对账", "label": "挂单演练 qmt_demo_flow", "script": "qmt/qmt_demo_flow.py",
     "desc": "不接真实候选，走一遍挂单/撤单/回执链路，验证 WBO 是否在线。",
     "funcs": [("演练 wait2", ["--wait", "2"], "默认演练"),
               ("演练 wait5", ["--wait", "5"], "给 QMT 更长轮询时间")]},
    {"group": "⑤ 诊断与对账", "label": "全景状态 qmt_status", "script": "qmt/qmt_status.py",
     "desc": "版本 banner / 桥接文件新鲜度 / 心跳 / 历史导出进度 / 数据源档位 / 关键字计数（含 META_FULL_EXPORT、CB_EXPORT、WBO_META_BUILD）。",
     "funcs": [("全景状态", [], "人读一屏"), ("--json", ["--json"], "机器可读")]},
    {"group": "⑤ 诊断与对账", "label": "元数据/可转债 qmt_contract_meta", "script": "qmt/qmt_contract_meta.py",
     "desc": "消费 WBO 的 contract_meta.json 与独立数据策略 WBO_Meta 的 meta_full_export.json / cb_export.json。可转债 T+0 目前只导数据不下单。",
     "funcs": [
         ("--check", ["--check"], "新鲜度 + 23 个 ContextInfo 接口可用性 + ST/停牌/次新"),
         ("--full", ["--full"], "WBO_Meta 全量 API 探测报告"),
         ("--cb", ["--cb"], "可转债 T+0 数据 + 不下单硬约束"),
         ("--cb-codes", ["--cb-codes", "113050.SH", "123138.SZ"], "指定下轮导出的可转债票池"),
         ("--request-codes", ["--request-codes", "600895.SH", "--limit", "40"], "指定 WBO 下轮合约元数据票池"),
         ("--clear-request", ["--clear-request"], "回到 pool_export 默认票池"),
     ]},
    {"group": "⑥ 部署与源码", "label": "复制策略源码（下拉选）", "script": None,
     "action": "copy_strategy",
     "desc": "在本页顶部「策略」下拉里选 WBO / WBO_Meta / WBO_CB，点执行把对应源码复制到剪贴板。"
             "版本号取各策略文件顶部唯一常量（WBO 当前 %s）；改了 PC 源码不会自动生效，要在 QMT 模型编辑器 Ctrl+A 后重新粘贴并加密运行。"
             "WBO_CB 默认只写 cb_signals.json 观察，改 data/qmt_bridge/cb_live.flag 为「live:true」才写订单。"
             % STRATEGY_VERSION,
     "funcs": [("复制到剪贴板", [], "QMT 里 Ctrl+A 后从第一列粘贴；首行必须顶格 # coding:utf-8")]},
    {"group": "⑥ 部署与源码", "label": "导出 QMT 日志+源码（发给 deepseek）", "script": None,
     "action": "export_qmt_logs",
     "desc": "把 QMT 三类策略日志（尾部 8000 行）+ core/qmt/WBO.py、WBO_Meta.py 源码 + "
             "orders/fills/心跳/竞价/持仓/元数据等桥接快照打成一个 zip，路径自动复制到剪贴板。"
             "用途：直接发给 deepseek 定位「策略没信号 / 同一策略多标的没独立运行 / 委托被拒」。"
             "只读导出，不动 QMT 与仓库文件。",
     "funcs": [("导出并复制路径", [], "输出到 output/qmt_export_<时间>.zip")]},
    {"group": "⑦ 实例运维与周期", "label": "实例盘点 qmt_instance_ctl", "script": "qmt/qmt_instance_ctl.py",
     "desc": "模型交易里 UI 点「停止」对僵死 reqid 无效（日志刷 subscribeQuote, formula instance not found）。"
             "PC 侧没有「停止运行中策略」的 SDK 接口，QMT 的 .py 又是客户端加密的 → 唯一不依赖 UI 的清理方式 = 重启客户端。"
             "本命令默认只读；--restart / --stop-only 只打印计划，--apply 才动进程。",
     "funcs": [
         ("实例盘点", ["--status"], "一屏看全：WBO 1 + WBO_Meta 1 是按设计各一个，>1 个 WBO 才告警"),
         ("实例盘点 JSON", ["--status", "--json"], "机器可读，含 periods / last_run / ghost_reqids"),
         ("周期/起始时间现状", ["--show-period"], "配置 peroid(秒) + 实际 doRun m_period + 历史起始时间"),
         ("重启清理计划", ["--restart"], "dry-run：打印 PowerShell 计划，不执行"),
         ("仅停止计划", ["--stop-only"], "dry-run：只结束客户端不拉起"),
         ("WBO_Meta改日线预览", ["--set-period", "WBO_Meta", "1d"], "只预览，不改文件不动进程"),
         ("WBO_Meta恢复1分钟预览", ["--set-period", "WBO_Meta", "1m"], "回滚用的预览"),
     ]},
    {"group": "⑦ 实例运维与周期", "label": "⚠ 执行清理/改周期（系统终端）", "script": None,
     "desc": "进程控制与写 D:\\QMT\\config\\indexUserConfig.xml 必须在系统终端执行：IDE 沙箱会拦子进程(exit=5)，"
             "且 QMT 运行中/退出时会覆写配置。本项「▶ 执行」只把命令复制到剪贴板，请粘贴到系统终端。"
             "会断开交易连接并需重登；交易日 09:15~15:05 须加 --force。"
             "改周期固定走「停→备份→写 peroid→启→等 banner→核对 doRun m_period」。",
     "funcs": [
         ("重启清掉僵死实例",
          "python smalltools/qmt/qmt_instance_ctl.py --restart --apply --wait 90",
          "停 XtItClient → 3s → 启；startupAutorun=1 自动各起一个干净 WBO / WBO_Meta"),
         ("停客户端+WBO_Meta改日线",
          "python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1d --apply --wait 90",
          "推荐：清僵死实例 + 把纯数据模型改成日线，一次重启做完"),
         ("WBO_Meta恢复1分钟",
          "python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1m --apply --wait 90",
          "回滚；备份在 D:\\QMT\\config\\Temp\\indexUserConfig.xml_before_period_*"),
         ("仅停止客户端",
          "python smalltools/qmt/qmt_instance_ctl.py --stop-only --apply",
          "不自动拉起，需手工启动 QMT"),
     ]},
    {"group": "⑧ 清空与重置", "label": "清空今日选股记录", "script": None,
     "action": "clear_today_picks",
     "desc": "只清**今天**的候选与台账，历史台账不动；改前自动备份到 tmp/pick_reset_<时间>/。"
             "范围 = push_latest 候选 + pick_round_ledger 今日行 + round_tables 今日 CSV。"
             "点「执行」会先弹确认框。",
     "funcs": [("清空今日选股记录", [], "只清选股侧，保留 QMT 信号")]},
    {"group": "⑧ 清空与重置", "label": "清空今日 QMT 信号", "script": None,
     "action": "clear_qmt_signals",
     "desc": "清 orders 未消费单 + fills 今日 SENT/DEAL + 模拟持仓 + 当日去重记录"
             "（BLOCKED 诊断默认保留，--all-fills 才清）；同时清今日选股记录。"
             "改前自动备份到 tmp/pick_reset_<时间>/。点「执行」会先弹确认框。",
     "funcs": [("清空今日选股+QMT信号", [], "选股侧 + orders/fills/模拟持仓")]},
]


class QmtPanel(_DropdownPanel):
    """QMT 强制选择：7 类功能下拉（数据源/竞价/推单/保活/诊断/部署/实例运维），2026-12-06。

    真正的实现全在 `smalltools/qmt/*`，本页只拼命令 / 复制源码；
    命令表 `QMT_COMMANDS` 是单一事实源，交互与「终端命令」页共用 `_DropdownPanel`。
    """
    TITLE = "QMT 强制选择"
    HINT = ("强制选择 = 绕开「非交易时段 / 非当日推送」两道闸把候选写进 QMT 模拟盘；"
            "live+token+30s心跳+HMAC+主板+单笔3万 六道安全闸不绕。"
            "WBO 按 10s 轮询但全量导出会拖慢读单，token TTL 仅 30s；推送后会续期保活最多 5 分钟并回显 SENT/DEAL；"
            "QMT「模型交易」必须点运行且只保留唯一一个 WBO 实例。")
    COMMANDS = QMT_COMMANDS

    def __init__(self, parent=None):
        self.strategy_combo = None
        super().__init__(parent)
        # 2026-12-09：原先进页就起 python 子进程跑 --source-show（导入 pandas 等，
        # 首次打开运维页明显卡）。档位就是磁盘上一个 JSON，直接读，零子进程。
        self._show_source_local()

    def _show_source_local(self):
        p = os.path.join(py_runner.repo_root() or "", "data", "qmt_bridge", "data_source.flag")
        mode = "?"
        try:
            with open(p, encoding="utf-8") as f:
                mode = str((json.load(f) or {}).get("mode") or "?").upper()
        except Exception:  # noqa: BLE001
            pass
        env = os.environ.get("DATA_SOURCE") or ""
        self.status.setText("数据源档位 = %s（落盘 flag；%s）"
                            % (mode, ("本次环境变量 DATA_SOURCE=%s 覆盖" % env) if env else "无环境变量覆盖"))
        self.log.appendPlainText("数据源档位 = %s ｜ %s ｜ 改档位选「① 数据源档位」命令"
                                 % (mode, p))

    def _build_bar(self):
        """顶部加「策略」下拉：以后加新策略只需改 STRATEGY_FILES。"""
        host = super()._build_bar()
        v = host.layout() if isinstance(host, QWidget) else host
        row = QHBoxLayout()
        row.addWidget(QLabel("策略"))
        self.strategy_combo = QComboBox()
        for name, role in STRATEGY_FILES.items():
            self.strategy_combo.addItem(name, role)
        self.strategy_combo.view().setMinimumWidth(420)
        self.strategy_combo.setToolTip("各策略版本取文件顶部唯一常量（WBO 当前 %s）"
                                       % STRATEGY_VERSION)
        row.addWidget(self.strategy_combo)
        row.addWidget(QLabel("（选好后用「⑥ 部署与源码 → 复制策略源码」）"))
        row.addStretch(1)
        v.insertLayout(0, row)
        return host if isinstance(host, QWidget) else v

    def copy_strategy(self):
        name = (self.strategy_combo.currentText() if self.strategy_combo else "") or "WBO.py"
        role = STRATEGY_FILES.get(name, "")
        ver = strategy_version(name)
        self._copy_qmt_file(name, ver)
        self.log.appendPlainText("策略角色：%s ｜版本 %s" % (role, ver))

    def copy_wbo(self):
        self._copy_qmt_file("WBO.py", strategy_version("WBO.py"))

    def copy_wbo_meta(self):
        self._copy_qmt_file("WBO_Meta.py", strategy_version("WBO_Meta.py"))

    def _copy_qmt_file(self, name, banner):
        p = os.path.join(py_runner.repo_root() or "", "core", "qmt", name)
        self._copy_path(os.path.normpath(p), name, banner)

    def _copy_path(self, p, name, banner):
        try:
            s = open(p, encoding="utf-8").read()
            # 2026-12-09 QMT 粘贴事故：仓库 WBO.py 是 CRLF（且台账注释是新加的 LF），
            # QMT 编辑器对混合换行敏感，首行被它加缩进后直接
            # `IndentationError: unexpected indent (<string>, line 1)`。
            # 剪贴板统一成 LF，并去掉 BOM/首行前导空白；中文保留 UTF-8（WBO_Meta 同法已验证可跑）。
            s = s.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
            lines = s.split("\n")
            if lines and lines[0][:1] in (" ", "\t"):
                lines[0] = lines[0].lstrip()
            s = "\n".join(lines)
            QApplication.clipboard().setText(s)
            self.status.setText("✅ 已复制 %s（%d 字符）→ QMT 模型编辑器 Ctrl+A / Ctrl+V / 重新运行"
                                % (name, len(s)))
            self.log.appendPlainText("已复制 %s；新版 banner = %s（日志含 [中文说明]）" % (name, banner))
            if name == "WBO_Meta.py":
                self.log.appendPlainText("纯数据策略：请在「模型交易」新建第二个模型运行，"
                                        "只导出 meta_full_export.json / cb_export.json，不下单；"
                                        "主 WBO 仍必须是唯一下单实例。")
                self.log.appendPlainText("v20261209a 修复：实测第二个独立模型连 handlebar 都不触发，"
                                        "改为 init() 内同步首导出（banner 出现即写文件）+ handlebar 600s 续跑；"
                                        "必须重新粘贴并重新运行，否则 META_FULL_EXPORT 恒为 0。")
            else:
                self.log.appendPlainText("策略 print 只在 D:////QMT////userdata////log////"
                                        "XtClient_FormulaOutput_*.log；日志里没有 %s = 仍在跑旧代码。"
                                        % banner)
        except Exception as e:  # noqa: BLE001
            self.status.setText("复制失败：%s" % e)

    def export_qmt_logs(self):
        """导出 QMT 策略日志 + 源码 + 桥接快照（2026-12-07 用户需求）。

        用途：把「代码 + 策略日志」打成一个 zip 发给 deepseek，定位
        「策略监控多标的 / 信号没触发 / 委托异常」这类问题。
        只读 QMT 与仓库文件，不写回；日志只取尾部 8000 行（原始可能几十 MB）。
        """
        import datetime
        import zipfile

        day = datetime.datetime.now().strftime("%Y%m%d")
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        root = py_runner.repo_root() or os.getcwd()
        try:
            from ui.paths import qmt_root as _qmt_root
            logdir = os.path.join(_qmt_root(), "userdata", "log")
        except Exception:  # noqa: BLE001
            logdir = r"D:\QMT\userdata\log"
        zip_path = os.path.join(root, "output", "qmt_export_%s.zip" % stamp)
        TAIL = 8000
        items = []
        for name in ("XtClient_%s.log" % day,
                     "XtClient_Formula_%s.log" % day,
                     "XtClient_FormulaOutput_%s.log" % day):
            p = os.path.join(logdir, name)
            if os.path.isfile(p):
                items.append(("qmt_log/" + name, p, TAIL))
        for name in ("WBO.py", "WBO_Meta.py", "WBO_CB.py"):
            p = os.path.join(root, "core", "qmt", name)
            if os.path.isfile(p):
                items.append(("code/" + name, p, 0))
        for name in ("orders.json", "fills.json", "live_heartbeat.json",
                     "auction_snapshot.json", "sim_positions.json",
                     "positions_export.json", "meta_full_export.json", "cb_export.json"):
            p = os.path.join(root, "data", "qmt_bridge", name)
            if os.path.isfile(p):
                items.append(("bridge/" + name, p, 0))
        if not items:
            self.status.setText("未找到可导出的 QMT 日志/文件（QMT 是否已启动？）")
            return
        try:
            os.makedirs(os.path.dirname(zip_path), exist_ok=True)
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                readme = [
                    "导出时间: %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "QMT 日志目录: %s" % logdir,
                    "日志只保留尾部 %d 行；源码与桥接 JSON 为全量。" % TAIL,
                    "",
                    "排查建议：把本 zip 直接发给 deepseek，并说明现象"
                    "（例如「策略没信号」「同一策略监控多标的没独立运行」「委托被拒」）。",
                ]
                z.writestr("README.txt", "\r\n".join(readme))
                for arc, p, tail in items:
                    if tail:
                        with open(p, encoding="utf-8", errors="replace") as f:
                            lines = f.readlines()[-tail:]
                        z.writestr(arc, "".join(lines))
                    else:
                        z.write(p, arc)
            QApplication.clipboard().setText(zip_path)
            self.status.setText("✅ 已导出 %d 个文件 → %s（路径已复制）" % (len(items), zip_path))
            self.log.appendPlainText("导出完成：%s" % zip_path)
            self.log.appendPlainText("内容：QMT 三类日志尾部 %d 行 + WBO/WBO_Meta 源码 + 桥接快照"
                                     % TAIL)
            self.log.appendPlainText("把该 zip 发 deepseek 即可定位策略问题；路径已复制到剪贴板。")
        except Exception as e:  # noqa: BLE001
            self.status.setText("导出失败：%s" % e)

    def clear_today_picks(self):
        """清空今日选股记录（2026-12-07 用户需求，破坏性操作先确认）。"""
        self._confirm_clear(
            "清空今日选股记录",
            "只清**今天**的候选与轮次台账（push_latest 候选 / pick_round_ledger 今日行 / "
            "round_tables 今日 CSV），历史台账不动。\n改前自动备份到 tmp/pick_reset_<时间>/。",
            ["--apply"], "清空今日选股记录")

    def clear_qmt_signals(self):
        """清空今日 QMT 信号（orders 未消费单 / fills 今日有效回执 / 模拟持仓 / 去重 state）。"""
        self._confirm_clear(
            "清空今日 QMT 信号",
            "清 orders 未消费单 + fills 今日 SENT/DEAL + 模拟持仓 + 当日去重记录"
            "（BLOCKED 诊断默认保留），同时清今日选股记录。\n"
            "改前自动备份到 tmp/pick_reset_<时间>/。",
            ["--apply", "--qmt"], "清空今日 QMT 信号")

    def _confirm_clear(self, title, msg, args, label):
        r = QMessageBox.question(self, title, msg + "\n\n确定继续？",
                                 QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r == QMessageBox.Yes:
            self.run("pick/pick_reset.py", args, label)


# ══════════════════════════ ⑤ 终端命令（下拉式，2026-12-06） ══════════════════════════
# 用户口径：「命令操作尽量集成到 UI，但可以用下拉，不一定要一个控件对应一个命令，
#            选某一个命令可以显示它有哪些功能」。
# 一条命令 = group / label / script / desc / funcs[(功能名, 默认参数, 说明)]。
# script=None = 非 python 命令（gradlew / py_compile），UI 只复制到剪贴板：
# IDE 沙箱里派生子进程会 exit=5，构建类必须在系统终端执行（AGENTS.md §2）。
TERMINAL_COMMANDS = [
    # 2026-12-08 用户口径：所有「双击/命令行」入口都要在 exe 里能点。
    {"group": "守护总控", "label": "守护看门狗 daemon_guard", "script": "daemon/daemon_guard.py",
     "desc": "08:55 自检 5 个守护（bridge/scan/publish/holdings_flow/responder），缺的自动 start。"
             "起因：2026-12-08 全部守护停了 12 小时，当天盘前/竞价/盘中选股全没跑。"
             "计划任务注册（--install-task）在 exe 里可直接执行，不受 IDE 沙箱限制。",
     "funcs": [
         ("立即自检+补启动", [], "缺哪个起哪个，已有跳过（等价 08:55 计划任务）"),
         ("只报告不启动", ["--dry"], "先看状态再决定"),
         ("注册 08:55 计划任务", ["--install-task"], "每天 08:55 自动跑本脚本"),
         ("删除 08:55 计划任务", ["--remove-task"], "取消自启"),
     ]},
    {"group": "守护总控", "label": "守护总控 daemon_ctl", "script": "daemon/daemon_ctl.py",
     "desc": "PC 后台 5 个守护统一控制层。target 可填 all / publish / scan / cloud / holdings；"
             "非交易日默认 rest 不启动，--force 可强起。环境变量 DAEMON_SKIP_NONTRADING=0 / "
             "DAEMON_REST_KEEP=... 可覆盖休市策略。重启守护请在系统终端执行。",
     "funcs": [
         ("status 全部", ["status"], "看 5 个守护状态 / 心跳 / 下次开市"),
         ("status --json", ["status", "--json"], "机器可读状态"),
         ("status --stale-min", ["status", "--stale-min", "20"], "自定义心跳超时分钟数"),
         ("start 全部", ["start", "all"], "按交易日历启动全部守护"),
         ("start 全部 --force", ["start", "all", "--force"], "周末/休市强制启动调试"),
         ("stop 全部", ["stop", "all"], "停止全部守护"),
         ("restart 全部", ["restart", "all"], "重启全部守护"),
         ("restart 单个", ["restart", "publish"], "只重启选股推送守护"),
         ("logs 全部", ["logs", "all"], "查看守护日志尾部"),
         ("list", ["list"], "列出可管理的守护名"),
         ("send", ["send", "all", "HELLO"], "向守护发控制消息（extra 自行替换）"),
         ("rest-wait", ["rest-wait"], "阻塞等到下一交易日开市"),
     ]},
    {"group": "持仓与做T", "label": "短T出场双轨对比 short_t_exit", "script": "live/short_t_exit.py",
     "desc": "hold5（持满5日+−6%止损）vs partial（+1%/+3%分档）模拟期并排对比。"
             "每轮守护已把两条臂的决策写 data/records/short_t_shadow.jsonl，这里看哪个更好。",
     "funcs": [
         ("双轨对比", ["--shadow"], "按本地日K复算两条臂的纸面收益/胜率"),
         ("跑一轮(不下单)", [], "只出计划表，不动真实持仓"),
     ]},
    {"group": "回测与统计", "label": "回测持仓天数 usecase_bt_accuracy", "script": "bt/usecase_bt_accuracy.py",
     "desc": "按已有 partial 明细复算三周期+基金**实际持仓交易日**（不重跑选股），"
             "并写 data/backtest/accuracy/holding_days_YYYYMMDD.json。",
     "funcs": [
         ("复算持仓天数", ["--recompute-days"], "短/中/长/基金 均持日·中位·P90"),
         ("看历史对比", ["--compare"], "最近 8 次回测归档对比"),
     ]},
    {"group": "数据维护", "label": "K线库体检 kline_store", "script": "kline/kline_store.py",
     "desc": "单一数据源 data/kline_store.json 的体检/修复：删除「名称=代码且交易所前缀错误」的脏键"
             "（2026-12-08 实测 sh300548 / sz510500 / sz603160 三个重复键，会在共振/选股里冒充股票）。",
     "funcs": [
         ("体检(不写)", ["--prune-bad-keys", "--dry"], "只列出脏键与处理方式"),
         ("清理脏键", ["--prune-bad-keys"], "删除重复键 + 重建 pklcache（约 2 分钟）"),
     ]},
    {"group": "数据维护", "label": "代码名表 code_names", "script": "tools/code_names.py",
     "desc": "从 data/kline_store.json 抽 {代码: 中文名} 轻量表（data/code_names.json），"
             "供 exe 技术扫描/APK 显示。新增标的或改名后跑一次。",
     "funcs": [("重建名表", [], "约 25s，输出 data/code_names.json")]},
    {"group": "QMT 状态与诊断", "label": "QMT 全景状态 qmt_status", "script": "qmt/qmt_status.py",
     "desc": "QMT 接入第一命令：版本 banner / 桥接文件 / 心跳 / 历史导出进度 / 数据源档位。",
     "funcs": [("全景状态", [], "人读版一屏诊断"), ("--json", ["--json"], "机器可读，便于对账")]},
    {"group": "QMT 状态与诊断", "label": "WBO 版本台账 qmt_wbo_version",
     "script": "qmt/qmt_wbo_version.py",
     "desc": "D:/QMT/python/WBO.py 与 WBO_Meta.py 都是单行 base64 密文（磁盘名 WBO_META.py），"
             "加注释会让 QMT 解码失败，所以版本信息写在伴随文件：<名>.version.json（密文 sha256/"
             "字节/mtime/来源 commit + 最近 20 条历史）、<名>.sha256、WBO_versions/（密文快照）。"
             "「打印」不写盘，可随时核对「QMT 里跑的是不是仓库这版」。",
     "funcs": [("打印比对（不写盘）", [], "明文/密文双指纹对照，只读"),
               ("写台账 + 备份密文", ["--write"], "写两套伴随文件，并把当前密文存 WBO_versions/"),
               ("只写 WBO_Meta", ["--only", "WBO_Meta", "--write"], "只给数据策略补台账"),
               ("只写 WBO", ["--only", "WBO", "--write"], "只给下单实例补台账"),
               ("写但不备份", ["--write", "--no-backup"], "密文快照已存在时省一次拷贝")]},
    {"group": "QMT 状态与诊断", "label": "实例/周期盘点 qmt_instance_ctl",
     "script": "qmt/qmt_instance_ctl.py",
     "desc": "盘点客户端进程、活跃/僵死 reqid、开机自启、模型周期与历史起始时间。"
             "本页全是只读 / dry-run；真正停进程与改周期的命令在「QMT 强制选择 → ⑦ 实例运维与周期」，"
             "那里「执行」只复制到剪贴板，须在系统终端粘贴。",
     "funcs": [("实例盘点", ["--status"], "WBO 1 + WBO_Meta 1 属正常，>1 个 WBO 才告警"),
               ("实例盘点 JSON", ["--status", "--json"], "机器可读"),
               ("周期/起始时间", ["--show-period"], "配置 peroid(秒) + 实际 doRun m_period"),
               ("重启清理计划", ["--restart"], "dry-run，不执行"),
               ("WBO_Meta改日线预览", ["--set-period", "WBO_Meta", "1d"], "dry-run，不改文件")]},
    {"group": "QMT 状态与诊断", "label": "合约元数据 qmt_contract_meta",
     "script": "qmt/qmt_contract_meta.py",
     "desc": "消费 WBO 导出的 contract_meta.json：看新增的 ContextInfo 合约/状态/股东/板块接口"
             "在这个 QMT build 上哪些可用、哪些失败，并列出 ST / 停牌 / 次新竞价排除票。"
             "--full / --cb 读独立数据策略 WBO_Meta.py 的全量 API 探测与可转债 T+0 数据。",
     "funcs": [("--check", ["--check"], "新鲜度 + API 可用性 + 风险票清单"),
               ("--json", ["--json"], "输出原始桥接 JSON"),
               ("--request-codes", ["--request-codes", "600895.SH", "000001.SZ", "--limit", "40"],
                "指定 WBO 下轮导出哪些票（写 meta_request.json）"),
               ("--full", ["--full"], "WBO_Meta.py 全量 API 探测报告（可用/失败/未调用）"),
               ("--cb", ["--cb"], "可转债 T+0 数据 + 当前不接单的硬约束"),
               ("--cb-codes", ["--cb-codes", "113050.SH", "123138.SZ"],
                "写 cb_request.json 指定 WBO_Meta 下轮导出哪些可转债"),
               ("--clear-request", ["--clear-request"], "清指定，回到 pool_export 默认票池")]},
    {"group": "QMT 状态与诊断", "label": "历史导出进度 qmt_history_sync",
     "script": "qmt/qmt_history_sync.py",
     "desc": "830 只全历史 K 线导出请求管理；卡 140/830 时先看 status，再按 §4 用 DAT 补历史。",
     "funcs": [("--status", ["--status"], "看 done / skipped / 当前票"),
               ("--request", ["--request"], "重新生成 830 只全池请求"),
               ("--promote", ["--promote"], "QMT 全池完成后把 qmt_kline_store 转正为默认源")]},
    {"group": "QMT 状态与诊断", "label": "K 线导出探针 qmt_probe", "script": "qmt/qmt_probe.py",
     "desc": "对比本地 kline_store 与桥接 kline_export 的根数/起点，判断 QMT 是否真在导数据。",
     "funcs": [("探针", [], "打印根数对照与新鲜度")]},
    {"group": "QMT 状态与诊断", "label": "指数快照自检 qmt_snapshot", "script": "qmt/qmt_snapshot.py",
     "desc": "market_snapshot.json 的 last_of / is_fresh / index_line，大盘闸取数前自检。",
     "funcs": [("快照自检", [], "打印指数快照与新鲜度")]},
    {"group": "QMT 状态与诊断", "label": "DAT 补历史 qmt_dat_import", "script": "qmt/qmt_dat_import.py",
     "desc": "读 D:\\QMT\\datadir 的 64 字节定长 DAT 补 kline_store 缺失的更早日期，"
             "不依赖任何服务。--apply 前务必先备份 data/kline_store.json！",
     "funcs": [("--all 试算", ["--all"], "dry-run 看能补多少只"),
               ("--all --apply", ["--all", "--apply"], "正式写回 kline_store（先备份）"),
               ("--probe 单只", ["--probe", "600127"], "看某只票 DAT 根数与范围"),
               ("--codes --force", ["--codes", "300024", "--apply", "--force"], "指定票强制覆盖已有")]},
    {"group": "QMT 数据同步", "label": "当日 K 线回写 qmt_store_sync", "script": "qmt/qmt_store_sync.py",
     "desc": "kline_export.json 当日根 → kline_store.json；占位根过滤 + 5 分钟新鲜度 + 文件锁。",
     "funcs": [("同步当日根", [], "写回前会过滤非交易时段 OHLC 全等 / volume=0 的占位根")]},
    {"group": "QMT 数据同步", "label": "分钟线 qmt_minute_sync", "script": "qmt/qmt_minute_sync.py",
     "desc": "1m 历史补拉请求与自检；输出 data/minute_history/YYYYMMDD.json。",
     "funcs": [("--check", ["--check"], "检查已有分钟线覆盖"),
               ("--request", ["--request", "50", "20261101", "20261206"], "补拉 50 只 × 指定区间")]},
    {"group": "QMT 数据同步", "label": "导出股池 qmt_pool_export", "script": "qmt/qmt_pool_export.py",
     "desc": "写 pool_export.json 给 QMT 订阅用；历史导出期要放宽到全板，否则创业板/科创拉不到。",
     "funcs": [("默认主板池", [], "仅主板"),
               ("--include-midcap", ["--include-midcap"], "含中盘股（805 只，会变慢）"),
               ("--include-all", ["--include-all"], "全板订阅，历史导出期用")]},
    {"group": "QMT 数据同步", "label": "单票即时请求 qmt_request", "script": "qmt/qmt_request.py",
     "desc": "kline_request.json 单票即时 K 线请求；pending 超过 600s 自动清理。",
     "funcs": [("请求单票", ["sh600103"], "下发单票 K 线请求"),
               ("--list", ["--list"], "列出待处理请求"),
               ("--clear", ["--clear"], "清空残留请求")]},
    {"group": "QMT 数据同步", "label": "QMT 分钟线导入 qmt_import（文件桥）", "script": "qmt/qmt_import.py",
     "desc": "2026-12-16：默认走**文件桥**（读 QMT 策略导出的 minute_export.json），"
             "不需要 xtquant 服务；xtdata 直连仅在券商开了 xtquantservice 时才可用。",
     "funcs": [("--bridge", ["--bridge", "--period", "5"], "文件桥导入 5 分钟线（推荐）"),
               ("--bridge", ["--bridge", "--period", "1"], "文件桥导入 1 分钟线"),
               ("--from-store", ["--from-store", "--limit", "5"], "从本地库取 5 只试导"),
               ("--codes", ["--codes", "sh600895", "--period", "1d",
                            "--start", "20260101", "--end", "20261206"], "指定票/周期/区间")]},
    {"group": "QMT 交易闭环", "label": "桥接配置 qmt_inner_config", "script": "qmt/qmt_inner_config.py",
     "desc": "orders / fills / cancel 读写 + live_token() HMAC 签发 + 心跳续期，PC 独占写。",
     "funcs": [("查看配置", [], "打印当前闸与账号"),
               ("--set", ["--set", "max_order_amount=30000"], "改一个配置项（按需替换 k=v）")]},
    {"group": "QMT 交易闭环", "label": "成交回写 qmt_fills_apply", "script": "qmt/qmt_fills_apply.py",
     "desc": "fills.json 的 DEAL → qmt_live 真实持仓事实源 → 推 APK。",
     "funcs": [("--dry", ["--dry"], "只看将回写什么"),
               ("--selftest", ["--selftest"], "自检映射与去重"),
               ("正式回写", [], "真正写 qmt_live")]},
    {"group": "QMT 交易闭环", "label": "真实持仓 qmt_live", "script": "qmt/qmt_live.py",
     "desc": "QMT 账户真实持仓的同步 / 合并 / 查看。",
     "funcs": [("--sync", ["--sync"], "从 positions_export 同步"),
               ("--merge", ["--merge"], "与本地持仓合并"),
               ("--show", ["--show"], "打印当前真实持仓"),
               ("--selftest", ["--selftest"], "自检")]},
    {"group": "QMT 交易闭环", "label": "模拟台账 qmt_sim_positions", "script": "qmt/qmt_sim_positions.py",
     "desc": "fills.json 只滚留 500 条，模拟持仓要靠本台账重建，避免长周期后丢单。",
     "funcs": [("--rebuild", ["--rebuild"], "从 fills 重建 sim_positions.json")]},
    {"group": "QMT 交易闭环", "label": "模拟持仓视图 qmt_sim_to_view", "script": "qmt/qmt_sim_to_view.py",
     "desc": "把模拟台账投影成 exe/APK 可展示的持仓视图。",
     "funcs": [("生成视图", [], "刷新模拟持仓视图")]},
    {"group": "QMT 交易闭环", "label": "强制选择组合 qmt_force_select", "script": "qmt/qmt_force_select.py",
     "desc": "UI「QMT 强制选择」页的单按钮命令这里给组合写法：WBO 10s 轮询但全量导出拖慢读单、token TTL 30s，"
             "推单后必须续心跳保活，否则全 BLOCKED(>30s)。",
     "funcs": [("--clear", ["--clear"], "先清残留单，避免模型重启重放"),
               ("--push --keepalive", ["--push", "--keepalive", "300"], "推荐：推单 + 自动续期 5 分钟"),
               ("--push 不续期", ["--push", "--no-keepalive"], "调试用，观察 BLOCKED"),
               ("--keepalive 单独续", ["--keepalive", "300"], "只对已下单但 BLOCKED 的单续期"),
               ("--dry", ["--dry"], "只算不写")]},
    {"group": "编译与自检", "label": "GUI 冒烟 gui_tab_smoke", "script": "tools/gui_tab_smoke.py",
     "desc": "离屏构造 MainWindow 并逐个打开所有页面，验 exe UI 无异常（上一轮实测 77 页 / 失败 0）。",
     "funcs": [("全页冒烟", [], "构造主窗口并遍历所有 Tab")]},
    {"group": "编译与自检", "label": "Gradle 编译 Kotlin（仅复制）", "script": None,
     "desc": "构建类命令必须在系统终端执行：IDE 沙箱派生的 AAPT2/Gradle 子进程会 "
             "Daemon startup failed / exit=5。这里按功能生成命令，点执行=复制到剪贴板。",
     "funcs": [("compileDebugKotlin", "gradlew.bat compileDebugKotlin --no-daemon",
                "编译 Kotlin；--no-daemon 绕开被污染的守护"),
               ("assembleDebug", "gradlew.bat assembleDebug --no-daemon", "打 debug APK"),
               ("先停守护", "gradlew.bat --stop", "AAPT2 Daemon startup failed 时先停守护再重建")]},
    {"group": "编译与自检", "label": "Python 语法检查（仅复制）", "script": None,
     "desc": "批量 py_compile，验证改动过的脚本没有语法错误；同样可在 exe 日志框看到结果。",
     "funcs": [("核心脚本", "python -m py_compile core/qmt/WBO.py core/qmt/WBO_Meta.py "
                "smalltools/qmt/qmt_force_select.py smalltools/qmt/qmt_wbo_version.py "
                "AutoQuant/ui/gui/ops_tab.py smalltools/qmt/qmt_contract_meta.py",
                "改过 WBO / WBO_Meta / 强制选择 / 版本台账 / 运维页后跑")]},
]


class TerminalPanel(_DropdownPanel):
    """下拉「类别 → 命令 → 功能」+ 底部「自定义命令」自由入口。"""

    TITLE = "终端命令"
    HINT = ("选类别 → 选命令 → 下方列出该命令的全部功能 → 选功能自动填参数 → 执行/复制。"
            "底部「自定义命令」可直接粘贴 python smalltools/… 一行执行（回车即跑）；"
            "不以 .py 结尾的（Gradle / shell）只复制到剪贴板，请在系统终端运行。")
    COMMANDS = TERMINAL_COMMANDS

    def __init__(self, parent=None):
        self.free_edit = None
        super().__init__(parent)

    def _build_bar(self):
        host = super()._build_bar()
        v = host.layout() if isinstance(host, QWidget) else host
        row = QHBoxLayout()
        row.addWidget(QLabel("自定义"))
        self.free_edit = QLineEdit()
        self.free_edit.setPlaceholderText(
            "python smalltools/qmt/qmt_wbo_version.py --write   （回车直接执行）")
        self.free_edit.returnPressed.connect(self._exec_free)
        row.addWidget(self.free_edit, 1)
        self._mk_btn(row, "▶ 直接执行", self._exec_free,
                     "路径按 smalltools/ 解析；也可填绝对路径")
        self._mk_btn(row, "⧉ 复制", self._free_copy)
        v.addLayout(row)
        return host if isinstance(host, QWidget) else v

    def _parse_free(self, text):
        """'python smalltools/x.py --a 1' → (脚本路径, [参数])；非 .py 命令 → (原文, None)。"""
        try:
            parts = shlex.split(text)
        except ValueError as e:
            self.status.setText("参数引号不配对：%s" % e)
            return text, None
        if parts and os.path.basename(parts[0]).lower() in (
                "python", "python.exe", "python3", "py", "py.exe"):
            parts = parts[1:]
        if not parts:
            return text, None
        script = parts[0]
        if not script.lower().endswith(".py"):
            return text, None            # Gradle / shell / 其他：只复制
        low = script.replace("\\", "/")
        if os.path.isabs(script):
            path = script
        elif low.startswith("smalltools/"):
            path = os.path.join(os.path.dirname(self.st_dir), script)
        else:
            path = os.path.join(self.st_dir, script)
        return path, parts[1:]

    def _exec_free(self):
        text = (self.free_edit.text() or "").strip() if self.free_edit else ""
        if not text:
            self.status.setText("自定义命令为空：粘贴一条，如 "
                                "python smalltools/qmt/qmt_wbo_version.py --write")
            return
        path, args = self._parse_free(text)
        if args is None:
            QApplication.clipboard().setText(text)
            self.log.appendPlainText("$ %s  [非 .py 命令，已复制到剪贴板]" % text)
            self.status.setText("⧉ 已复制（Gradle / shell 类请在系统终端运行）")
            return
        if not os.path.isfile(path):
            self.status.setText("未找到脚本 %s" % path)
            return
        self.run(path, args, "自定义命令")

    def _free_copy(self):
        text = (self.free_edit.text() or "").strip() if self.free_edit else ""
        if not text:
            self.status.setText("自定义命令为空")
            return
        QApplication.clipboard().setText(text)
        self.status.setText("⧉ 已复制：%s" % text)


# ══════════════════════════ 容器 ══════════════════════════
class OpsTab(QWidget):
    # 2026-12-09：六个子页全部懒构造。原先进运维页会一次构造所有面板，
    # QmtPanel 还起一个 python 子进程跑 --source-show，首开明显卡顿。
    PAGES = (
        ("K 线维护", "kline", KlinePanel),
        ("云同步", "cloud", CloudPanel),
        ("事件与新闻", "intel", IntelPanel),
        ("守护与任务", "daemon", DaemonPanel),
        ("QMT 强制选择", "qmt", QmtPanel),
        ("终端命令", "terminal", TerminalPanel),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.inner = QTabWidget()
        self._built = set()
        self._switching = False
        for title, attr, _cls in self.PAGES:
            setattr(self, attr, None)
            self.inner.addTab(QWidget(), title)
        self.inner.currentChanged.connect(self._ensure_page)
        self._ensure_page(0)
        lay.addWidget(self.inner)

    def _ensure_page(self, idx):
        if self._switching or idx < 0 or idx >= len(self.PAGES):
            return
        title, attr, cls = self.PAGES[idx]
        if attr in self._built:
            return
        self._switching = True
        try:
            page = cls()
            setattr(self, attr, page)
            self._built.add(attr)
            self.inner.removeTab(idx)
            self.inner.insertTab(idx, page, title)
            self.inner.setCurrentIndex(idx)
        finally:
            self._switching = False
