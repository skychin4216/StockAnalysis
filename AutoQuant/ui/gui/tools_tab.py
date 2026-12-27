# -*- coding: utf-8 -*-
"""命令中心（2026-12-17 合并「命令表」+「交易与运维 → 全部命令」）。

单一入口，两类命令同页浏览/执行：
  ① 常用功能命令（`ops_tab.TERMINAL_COMMANDS`）：分组 → 命令 → 功能 → 参数；
  ② 通用命令表（`tool_commands.load_commands()`：内置 + `data/tool_commands.json` +
     `AQ_TOOL_COMMANDS` 外部表）：分组 → 命令 → argv 预览；
     与 ① 中 script+args 完全相同的条目自动去重。
底部「自定义」可直接粘贴 python smalltools/… 一行执行（非 .py 只复制到剪贴板）。

与「自动交易 → 交易与运维 → 操作台」的分工：
  · 操作台 = 按场景（日常巡检/推单/任务/数据/异常）勾选步骤，每步一张结果卡；
  · 命令中心 = 全部命令/自定义命令的完整清单与执行日志。
"""
import os
import shlex

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                             QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem,
                             QVBoxLayout, QWidget)


def _args_list(a):
    if isinstance(a, str):
        try:
            return shlex.split(a)
        except ValueError:
            return a.split()
    return list(a or [])


def _rel_script(s):
    s = str(s or "").replace("\\", "/")
    for pre in ("{smalltools}/", "{repo}/smalltools/", "smalltools/"):
        if pre in s:
            return s.split(pre, 1)[1]
    return s


# 别名 → 页面路径：用户常找的「数据管理 → 历史数据下载」是 QMT 客户端菜单，
# 对应 exe 侧的「自动交易 → QMT数据」页（可看 DAT 覆盖/补数状态）。
PAGE_ALIASES = {
    "数据管理 → 历史数据下载": "自动交易 → QMT数据",
    "历史数据下载": "自动交易 → QMT数据",
    "QMT 历史数据下载": "自动交易 → QMT数据",
    "QMT datadir": "自动交易 → QMT数据",
}


def page_index():
    """从 apk_layout.TREE 生成 [(显示路径, 匹配文本)]，供命令中心搜索页面。"""
    try:
        from ui.gui import apk_layout as AL
        tree = AL.TREE
    except Exception:  # noqa: BLE001
        return []
    out = []

    def walk(nodes, prefix):
        for title, spec in nodes:
            path = prefix + [title]
            blob = " / ".join(path)
            if isinstance(spec, str):
                blob += " / " + spec
            out.append((" → ".join(path), blob))
            if isinstance(spec, list):
                walk(spec, path)

    walk(tree, [])
    for alias, target in PAGE_ALIASES.items():
        out.append((target, alias + " / " + target))
    return out


class ToolsTab(QWidget):
    """命令中心：左树（分组/命令）+ 右详情（功能/参数/执行）+ 自定义命令 + 日志。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self._cur = None
        self._proc = None
        self._busy = False
        self._pending_generic = None
        self._init_ui()
        # 2026-12-22：命令表是本地 JSON，进入即显示；右上角「🔄 重新加载」可重读。
        self.reload()

    # ── UI ──────────────────────────────────────────────────────────
    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("🧰 命令中心")
        title.setStyleSheet("font-weight:bold;color:#FFD54F;font-size:15px;")
        top.addWidget(title)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#90A4AE;font-size:15px;")
        top.addWidget(self.info, 1)
        self.btn_selfcheck = QPushButton("🔍 环境自检")
        self.btn_selfcheck.setMinimumHeight(30)
        self.btn_selfcheck.clicked.connect(self.selfcheck)
        top.addWidget(self.btn_selfcheck)
        self.btn_reload = QPushButton("🔄 重新加载")
        self.btn_reload.setMinimumHeight(30)
        self.btn_reload.clicked.connect(self.reload)
        top.addWidget(self.btn_reload)
        root.addLayout(top)

        body = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(4)
        # 2026-12-27：条件搜索 = 范围（全部/命令/页面）+ 关键字，页面命中可直接跳转
        search = QHBoxLayout()
        search.setSpacing(4)
        self.scope_combo = QComboBox()
        self.scope_combo.addItems(["全部", "命令", "页面"])
        self.scope_combo.setMinimumHeight(28)
        self.scope_combo.setToolTip("搜索范围：命令 / exe 页面（含 QMT 历史数据下载等入口）")
        self.scope_combo.currentIndexChanged.connect(self._render_tree)
        search.addWidget(self.scope_combo)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("搜索命令 / 页面 / 分组 / 参数")
        self.filter_edit.setMinimumHeight(28)
        self.filter_edit.textChanged.connect(self._render_tree)
        search.addWidget(self.filter_edit, 1)
        lv.addLayout(search)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["命令 / 页面", "类型"])
        self.tree.setColumnWidth(0, 250)
        self.tree.header().setStretchLastSection(True)
        self.tree.setMinimumWidth(300)
        self.tree.currentItemChanged.connect(self._on_pick)
        lv.addWidget(self.tree, 1)
        body.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(4, 0, 0, 0)
        rv.setSpacing(5)

        self.detail_title = QLabel("选择左侧命令")
        self.detail_title.setStyleSheet("font-weight:bold;font-size:15px;")
        rv.addWidget(self.detail_title)
        self.detail_desc = QLabel("")
        self.detail_desc.setWordWrap(True)
        self.detail_desc.setStyleSheet("color:#8A94A6;font-size:15px;")
        rv.addWidget(self.detail_desc)

        row_func = QHBoxLayout()
        row_func.addWidget(QLabel("功能"))
        self.func_combo = QComboBox()
        self.func_combo.setMinimumWidth(260)
        self.func_combo.currentIndexChanged.connect(self._on_func)
        row_func.addWidget(self.func_combo, 1)
        rv.addLayout(row_func)

        row_args = QHBoxLayout()
        row_args.addWidget(QLabel("参数"))
        self.args_edit = QLineEdit()
        self.args_edit.setPlaceholderText("参数（可编辑）")
        self.args_edit.textChanged.connect(self._update_preview)
        row_args.addWidget(self.args_edit, 1)
        self.btn_run = QPushButton("▶ 执行")
        self.btn_run.setMinimumHeight(28)
        self.btn_run.clicked.connect(self.run_cur)
        row_args.addWidget(self.btn_run)
        self.btn_copy = QPushButton("⧉ 复制")
        self.btn_copy.setMinimumHeight(28)
        self.btn_copy.clicked.connect(self.copy_cur)
        row_args.addWidget(self.btn_copy)
        rv.addLayout(row_args)

        self.preview_label = QLabel("")
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f = QFont("Consolas")
        f.setPointSize(9)
        self.preview_label.setFont(f)
        self.preview_label.setStyleSheet("background:#202328;color:#E8E8E8;padding:3px 5px;")
        rv.addWidget(self.preview_label)

        self.detail_text = QPlainTextEdit()
        self.detail_text.setReadOnly(True)
        self.detail_text.setMaximumHeight(110)
        self.detail_text.setPlaceholderText("命令说明 / 功能清单")
        rv.addWidget(self.detail_text)

        row_free = QHBoxLayout()
        row_free.addWidget(QLabel("自定义"))
        self.free_edit = QLineEdit()
        self.free_edit.setPlaceholderText("python smalltools/xxx.py --arg")
        self.free_edit.returnPressed.connect(self._exec_free)
        row_free.addWidget(self.free_edit, 1)
        self.btn_free_run = QPushButton("▶ 执行")
        self.btn_free_run.setMinimumHeight(28)
        self.btn_free_run.clicked.connect(self._exec_free)
        row_free.addWidget(self.btn_free_run)
        self.btn_free_copy = QPushButton("⧉ 复制")
        self.btn_free_copy.setMinimumHeight(28)
        self.btn_free_copy.clicked.connect(self._free_copy)
        row_free.addWidget(self.btn_free_copy)
        rv.addLayout(row_free)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#666;font-size:15px;")
        rv.addWidget(self.status)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setFont(f)
        self.log.setPlaceholderText("命令输出")
        rv.addWidget(self.log, 1)

        body.addWidget(right)
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setSizes([360, 820])
        root.addWidget(body, 1)
        self._clear_detail()

    def _clear_detail(self):
        self._cur = None
        self.detail_title.setText("选择左侧命令")
        self.detail_desc.setText("")
        self.func_combo.blockSignals(True)
        self.func_combo.clear()
        self.func_combo.blockSignals(False)
        self.func_combo.hide()
        self.args_edit.setText("")
        self.args_edit.hide()
        self.preview_label.setText("")
        self.detail_text.setPlainText("")
        self.btn_run.setText("▶ 执行")
        self.btn_run.setEnabled(False)
        self.btn_copy.setEnabled(False)

    # ── 数据加载 / 合并 ────────────────────────────────────────────
    def reload(self):
        try:
            from ui.gui import tool_commands as tc
        except Exception as e:  # noqa: BLE001
            self.info.setText("命令表模块不可用：%s" % e)
            return
        gen, srcs = tc.load_commands()
        try:
            from ui.gui.ops_tab import TERMINAL_COMMANDS
            curated = [dict(c) for c in TERMINAL_COMMANDS]
        except Exception as e:  # noqa: BLE001
            curated = []
            srcs.append("常用功能命令不可用：%s" % e)

        curated_entries = []
        cur_keys = set()
        for c in curated:
            e = {"kind": "terminal", "group": c.get("group") or "常用",
                 "name": c.get("label") or "?", "desc": c.get("desc") or "",
                 "script": c.get("script"), "funcs": list(c.get("funcs") or []),
                 "action": c.get("action"), "source": "功能命令"}
            curated_entries.append(e)
            if c.get("script"):
                for fn in e["funcs"]:
                    cur_keys.add((_rel_script(c["script"]), tuple(_args_list(fn[1]))))

        gen_entries, dup = [], 0
        for g in gen:
            argv = list(g.get("argv") or [])
            key = None
            if argv:
                a0 = str(argv[0]).lower()
                is_py = ("python" in os.path.basename(a0)) or a0.startswith("{python}") or a0 == "py"
                if is_py:
                    for i, a in enumerate(argv[1:], 1):
                        if str(a).lower().endswith(".py"):
                            key = (_rel_script(a), tuple(str(x) for x in argv[i + 1:]))
                            break
                else:
                    key = (str(argv[0]), tuple(str(x) for x in argv[1:]))
            if key and key in cur_keys:
                dup += 1
                continue
            gen_entries.append({
                "kind": "generic", "group": g.get("group") or "通用",
                "name": g.get("name") or "?", "desc": g.get("desc") or "",
                "argv": argv, "cwd": g.get("cwd") or "", "shell": bool(g.get("shell")),
                "danger": bool(g.get("danger")), "source": "通用"})

        self.entries = curated_entries + gen_entries
        self.info.setText("共 %d 条（功能命令 %d + 通用 %d，去重 %d）｜%s"
                          % (len(self.entries), len(curated_entries), len(gen_entries),
                             dup, " · ".join(srcs)))
        self._cur = None
        self._render_tree()

    def _match(self, e, kw):
        if not kw:
            return True
        blob = " ".join([e.get("group", ""), e.get("name", ""), e.get("desc", ""),
                         str(e.get("script") or ""), " ".join(e.get("argv") or [])]).lower()
        return kw in blob

    def _render_tree(self, *_):
        kw = (self.filter_edit.text() or "").strip().lower()
        scope = self.scope_combo.currentText()
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = {}
        pick_item = None
        show_cmd = scope in ("全部", "命令")
        show_page = scope in ("全部", "页面") and bool(kw)
        if show_page:
            hits = {}
            for path, blob in page_index():
                if kw in blob.lower() and path not in hits:
                    hits[path] = blob
            if hits:
                parent = QTreeWidgetItem(["📄 页面", "%d" % len(hits)])
                parent.setFlags(parent.flags() & ~Qt.ItemIsSelectable)
                parent.setForeground(0, QColor("#4FC3F7"))
                self.tree.addTopLevelItem(parent)
                for path, blob in hits.items():
                    pe = {"kind": "page", "group": "📄 页面",
                          "name": path, "desc": "跳转到 exe 页面：%s" % path,
                          "path": path, "source": "页面"}
                    child = QTreeWidgetItem([path, "页面"])
                    child.setData(0, Qt.UserRole, pe)
                    child.setToolTip(0, blob)
                    parent.addChild(child)
                    if self._cur is not None and self._cur.get("kind") == "page" \
                            and self._cur.get("path") == path:
                        pick_item = child
        if show_cmd:
            for e in self.entries:
                if not self._match(e, kw):
                    continue
                g = e["group"]
                parent = groups.get(g)
                if parent is None:
                    parent = QTreeWidgetItem([g, ""])
                    parent.setFlags(parent.flags() & ~Qt.ItemIsSelectable)
                    parent.setForeground(0, QColor("#FFB74D"))
                    groups[g] = parent
                    self.tree.addTopLevelItem(parent)
                child = QTreeWidgetItem([e["name"], e.get("source") or ""])
                child.setData(0, Qt.UserRole, e)
                child.setToolTip(0, e.get("desc") or e["name"])
                if e.get("danger"):
                    child.setForeground(0, QColor("#ff5252"))
                parent.addChild(child)
                if self._cur is not None and e is self._cur:
                    pick_item = child
        self.tree.expandAll()
        self.tree.blockSignals(False)
        if pick_item is not None:
            self.tree.setCurrentItem(pick_item)
        elif self._cur is not None:
            self._clear_detail()

    # ── 选中详情 ──────────────────────────────────────────────────
    def _on_pick(self, cur, _prev=None):
        e = cur.data(0, Qt.UserRole) if cur is not None else None
        if not isinstance(e, dict):
            return
        self._cur = e
        self.detail_title.setText("%s / %s" % (e["group"], e["name"]))
        self.detail_desc.setText(e.get("desc") or "")
        self._pending_generic = None
        if e["kind"] == "page":
            self.func_combo.hide()
            self.args_edit.hide()
            self.preview_label.setText("跳转到：%s" % e["path"])
            self.detail_text.setPlainText(e["desc"])
            self.status.setText("已选页面：%s" % e["name"])
            self.btn_run.setText("▶ 跳转")
            self.btn_run.setEnabled(True)
            self.btn_copy.setEnabled(True)
            return
        self.btn_run.setText("▶ 执行")
        if e["kind"] == "terminal":
            funcs = e.get("funcs") or []
            self.func_combo.blockSignals(True)
            self.func_combo.clear()
            self.func_combo.addItems([f[0] for f in funcs])
            self.func_combo.setVisible(bool(funcs))
            if funcs:
                self.func_combo.setCurrentIndex(0)
            self.func_combo.blockSignals(False)
            self.args_edit.show()
            self.args_edit.setEnabled(True)
            self.args_edit.setPlaceholderText("参数（可编辑）")
            lines = []
            for fn in funcs:
                args = fn[1] if isinstance(fn[1], str) else " ".join(fn[1])
                lines.append("· %s  — %s%s" % (fn[0], fn[2],
                                               ("   [%s]" % args) if args else ""))
            self.detail_text.setPlainText("\n".join(lines) if lines else (e.get("desc") or ""))
            self._on_func(0 if funcs else -1)
        else:
            self.func_combo.hide()
            self.args_edit.hide()
            try:
                from ui.gui import tool_commands as tc
                from ui.gui import py_runner
                ph = tc.placeholders(self.args_edit.text())
                argv = tc.build_argv(e, ph)
                cwd = tc.expand(e.get("cwd") or "", ph) or (py_runner.repo_root() or "")
                self._pending_generic = (argv, cwd)
                self.preview_label.setText(" ".join(argv))
                self.detail_text.setPlainText("cwd: %s%s"
                                              % (cwd or "-",
                                                 "  ｜ shell=True" if e.get("shell") else ""))
            except Exception as ex:  # noqa: BLE001
                self.preview_label.setText("解析失败：%s" % ex)
                self.detail_text.setPlainText("")
                self._pending_generic = None
            self.status.setText("已选：%s" % e["name"])
        self.btn_run.setEnabled(not self._busy and self._cur is not None)
        self.btn_copy.setEnabled(self._cur is not None)

    def _on_func(self, idx):
        e = self._cur
        if not e or e.get("kind") != "terminal":
            return
        funcs = e.get("funcs") or []
        if not funcs or idx < 0 or idx >= len(funcs):
            self.args_edit.setText("")
            self._update_preview()
            return
        name, args, tip = funcs[idx]
        self.args_edit.setText(args if isinstance(args, str) else " ".join(args))
        self.status.setText("%s → %s：%s" % (e["name"], name, tip))
        self._update_preview()

    def _update_preview(self, *_):
        e = self._cur
        if not e:
            return
        if e["kind"] == "terminal":
            args = (self.args_edit.text() or "").strip()
            if e.get("script") is None:
                self.preview_label.setText(args or "（Gradle / shell 命令：执行=复制到剪贴板）")
            else:
                self.preview_label.setText(("python smalltools/%s %s" % (e["script"], args)).rstrip())
        else:
            try:
                from ui.gui import tool_commands as tc
                ph = tc.placeholders(self.args_edit.text())
                self._pending_generic = (tc.build_argv(e, ph),
                                         (self._pending_generic or (None, ""))[1])
                self.preview_label.setText(" ".join(self._pending_generic[0]))
            except Exception:  # noqa: BLE001
                if self._pending_generic:
                    self.preview_label.setText(" ".join(self._pending_generic[0]))

    # ── 执行 ──────────────────────────────────────────────────────
    def _full_terminal_cmd(self):
        e = self._cur or {}
        txt = (self.args_edit.text() or "").strip()
        if e.get("script") is None:
            return txt, None
        full = ("python smalltools/%s %s" % (e.get("script"), txt)).rstrip()
        try:
            return full, (e.get("script"), shlex.split(txt))
        except ValueError as ex:
            self.status.setText("参数引号不配对：%s" % ex)
            return full, None

    def _root_tabs(self):
        """向上找 APK 结构主 QTabWidget（命令中心自身也嵌在标签树里）。"""
        w = self.parent()
        while w is not None:
            if isinstance(w, QTabWidget) and w.count() >= 3:
                tops = [w.tabText(i) for i in range(w.count())]
                if "工作台" in tops or "股池" in tops:
                    return w
            w = w.parent()
        return None

    def _goto_page(self, path):
        """按「一级 → 二级 → 三级」路径逐级跳转（与 apk_layout.goto_deep 同源）。"""
        try:
            from ui.gui import apk_layout as AL
        except Exception as ex:  # noqa: BLE001
            self.status.setText("❌ 页面跳转不可用：%s" % ex)
            return False
        root = self._root_tabs()
        if root is None:
            self.status.setText("❌ 未找到主标签树，无法跳转")
            return False
        cur = root
        segs = [x.strip() for x in str(path).split("→") if x.strip()]
        for seg in segs:
            hit = None
            for i in range(cur.count()):
                if cur.tabText(i) == seg:
                    hit = i
                    break
            if hit is None:
                for i in range(cur.count()):
                    if seg in cur.tabText(i):
                        hit = i
                        break
            if hit is None:
                ok = AL.goto_deep(cur, seg)
                self.status.setText(("✅ 已跳转：%s" % path) if ok
                                    else ("❌ 未找到页面：%s" % path))
                return ok
            cur.setCurrentIndex(hit)
            w = cur.widget(hit)
            if isinstance(w, QTabWidget):
                cur = w
        self.status.setText("✅ 已跳转：%s" % path)
        return True

    def run_cur(self):
        if self._busy or not self._cur:
            return
        e = self._cur
        if e["kind"] == "page":
            self._goto_page(e["path"])
            return
        if e["kind"] == "generic":
            if not self._pending_generic:
                self.status.setText("命令不可用")
                return
            if e.get("danger"):
                r = QMessageBox.question(self, "确认执行", "高风险命令：\n%s"
                                         % " ".join(self._pending_generic[0]),
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if r != QMessageBox.Yes:
                    return
            argv, cwd = self._pending_generic
            self._start_process(argv[0], argv[1:], cwd, e["name"])
            return
        full, parsed = self._full_terminal_cmd()
        if e.get("script") is None:
            QApplication.clipboard().setText(full)
            self.log.appendPlainText("$ %s  [已复制，请在系统终端执行]" % full)
            self.status.setText("⧉ 已复制到剪贴板（构建/终端命令）")
            return
        if parsed is None:
            return
        script, args = parsed
        try:
            from ui.gui import py_runner
            st = py_runner.smalltools_dir()
            py = py_runner.python_exe() or "python"
        except Exception as ex:  # noqa: BLE001
            self.status.setText("❌ 路径不可用：%s" % ex)
            return
        if not st:
            self.status.setText("❌ 未找到 smalltools 目录")
            return
        path = os.path.join(st, script)
        if not os.path.isfile(path):
            self.status.setText("❌ 未找到脚本 %s" % path)
            return
        self._start_process(py, [path] + list(args), st, e["name"])

    def copy_cur(self):
        e = self._cur
        if not e:
            return
        if e["kind"] == "page":
            QApplication.clipboard().setText(e["path"])
            self.status.setText("⧉ 已复制页面路径：%s" % e["path"])
            return
        if e["kind"] == "generic":
            full = " ".join(self._pending_generic[0]) if self._pending_generic else ""
        else:
            full, _ = self._full_terminal_cmd()
            if not full and e.get("script"):
                full = "python smalltools/%s" % e["script"]
        if full:
            QApplication.clipboard().setText(full)
            self.status.setText("⧉ 已复制：%s" % full[:100])

    def _start_process(self, exe, args, cwd, label):
        if self._busy:
            self.status.setText("正在执行中，请稍候")
            return
        if not exe:
            self.status.setText("❌ 未找到可执行程序")
            return
        try:
            from ui.gui import py_runner
            penv = py_runner.make_env()
        except Exception:  # noqa: BLE001
            py_runner = None
            penv = {}
        self._busy = True
        self.btn_run.setEnabled(False)
        self.status.setStyleSheet("color:#E65100;font-size:15px;")
        self.status.setText("⏳ 运行中：%s" % label)
        self.log.appendPlainText("\n$ %s %s" % (exe, " ".join(str(a) for a in args)))
        proc = QProcess(self)
        if cwd and os.path.isdir(cwd):
            proc.setWorkingDirectory(cwd)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        try:
            if py_runner is not None:
                py_runner.hide_qprocess_window(proc)
        except Exception:  # noqa: BLE001
            pass
        if penv:
            env = QProcessEnvironment.systemEnvironment()
            for k, v in penv.items():
                env.insert(k, v)
            proc.setProcessEnvironment(env)
        proc.readyReadStandardOutput.connect(self._on_out)
        proc.finished.connect(self._on_finished)
        self._proc = proc
        proc.start(exe, [str(a) for a in args])

    def _on_out(self):
        if self._proc is None:
            return
        raw = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        if raw:
            self.log.appendPlainText(raw.rstrip())
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _on_finished(self, code, _status):
        self._busy = False
        self.btn_run.setEnabled(self._cur is not None)
        ok = (code == 0)
        self.status.setText(("✅ 完成（rc=%s）" % code) if ok else ("❌ 失败（rc=%s）" % code))
        self.status.setStyleSheet("color:%s;font-size:15px;"
                                  % ("#2ecc71" if ok else "#ff5252"))
        proc = self._proc
        self._proc = None
        if proc is not None:
            proc.deleteLater()

    def _parse_free(self, text):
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
            return text, None
        low = script.replace("\\", "/")
        try:
            from ui.gui import py_runner
            st = py_runner.smalltools_dir()
            root = py_runner.repo_root()
        except Exception:  # noqa: BLE001
            st, root = "", ""
        if os.path.isabs(script):
            path = script
        elif low.startswith("smalltools/") and root:
            path = os.path.join(root, script)
        else:
            path = os.path.join(st, script)
        return path, parts[1:]

    def _exec_free(self):
        text = (self.free_edit.text() or "").strip()
        if not text:
            self.status.setText("自定义命令为空")
            return
        path, args = self._parse_free(text)
        if args is None:
            QApplication.clipboard().setText(text)
            self.log.appendPlainText("$ %s  [非 .py 命令，已复制到剪贴板]" % text)
            self.status.setText("⧉ 已复制（Gradle / shell 请在系统终端运行）")
            return
        if not os.path.isfile(path):
            self.status.setText("❌ 未找到脚本 %s" % path)
            return
        try:
            from ui.gui import py_runner
            py = py_runner.python_exe() or "python"
            st = py_runner.smalltools_dir()
        except Exception:  # noqa: BLE001
            py, st = "python", os.path.dirname(path)
        self._start_process(py, [path] + args, st, "自定义命令")

    def _free_copy(self):
        text = (self.free_edit.text() or "").strip()
        if not text:
            self.status.setText("自定义命令为空")
            return
        QApplication.clipboard().setText(text)
        self.status.setText("⧉ 已复制：%s" % text[:100])

    def selfcheck(self):
        try:
            from ui.gui import tool_commands as tc
        except Exception as e:  # noqa: BLE001
            self.status.setText("❌ 模块不可用：%s" % e)
            return
        ph = tc.placeholders()
        lines = ["环境自检（占位符解析）"]
        for k in ("{python}", "{repo}", "{smalltools}", "{data}", "{adb}"):
            v = ph.get(k) or "(未解析)"
            ok = "" if v.startswith("(") else ("✅" if os.path.exists(v) or k == "{python}" else "⚠")
            lines.append("  %-12s %s %s" % (k, ok, v))
        lines.append("  命令条数 = %d" % len(self.entries))
        try:
            import sys
            lines.append("  frozen    = %s" % getattr(sys, "frozen", False))
            lines.append("  exe 目录  = %s" % os.path.dirname(sys.executable))
        except Exception:  # noqa: BLE001
            pass
        self.log.appendPlainText("\n" + "\n".join(lines))
        self.status.setText("✅ 环境自检完成")
        self.status.setStyleSheet("color:#2ecc71;font-size:15px;")
