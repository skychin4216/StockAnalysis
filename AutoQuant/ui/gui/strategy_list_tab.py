# -*- coding: utf-8 -*-
"""策略 —— 完全镜像 APK `ui/StrategyListFragment`（2026-11-05）。

## 为什么重写

旧的「策略列表」只是一个 `QListWidget`，内容来自 `ui/strategy.py` 里
**6 个硬编码玩具策略**（sma/macd/rsi/bollinger/crossover/multifactor），
和 APK 的「策略」页（真实选股链 + 分组折叠 + 执行/导出）完全对不上 ——
用户反馈「exe 的策略怎么只有几个」就是这个原因。

## 结构（与 APK 一一对应）

```
标题行：策略清单 · N 条 · 多维度综合打分 · 热门板块驱动      [日期]
控制条：热门[当日▾]  交易日[日期]  [重置]  [仅主板]
按钮行：[执行策略][+添加策略][🧹清空报告][导出策略报告][量化选股报告]
状态行 + 进度条
┌ 分组树：周期分组 ▸ 策略(usecase)                 ┐
└ 执行日志（QPlainTextEdit）                        ┘
```

数据源：`app/src/main/assets/usecases/*_usecase.xml`（与 APK/PC 选股同一条链的单一事实源），
不再自造策略。执行 = 调 `smalltools/workbench/quad_refresh.py --types 短线,中线,长线,基金`
（等价 APK 的 `runThreePeriodsAndEtf()`）。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

from PyQt5.QtCore import Qt, QDate, QProcess, QProcessEnvironment
from ui.gui import py_runner
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QLabel,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from PyQt5.QtGui import QColor


# 分组顺序与 APK 的 HoldingPeriod 一致
GROUPS = [
    ("短线", ("wbo", "short_term", "t_trade")),
    ("中线", ("mid_term",)),
    ("长线", ("long_term", "phase_")),
    ("基金/ETF", ("etf_", "fund")),
    ("抄底/事件", ("dip", "dividend", "sector", "swing")),
]


def _app_root() -> str:
    """仓库根（含 app/src/main/assets/usecases）；frozen 时多候选探测。"""
    cands = []
    try:
        r = py_runner.repo_root()
        if r:
            cands.append(r)
    except Exception:  # noqa: BLE001
        pass
    here = os.path.dirname(os.path.abspath(__file__))          # AutoQuant/ui/gui (or _internal/ui/gui)
    cands += [os.path.normpath(os.path.join(here, "..", "..", "..")),
              os.path.normpath(os.path.join(here, "..", "..", "..", "..")),
              os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                                            "..", "..", ".."))]
    for root in cands:
        if root and os.path.isdir(os.path.join(root, "app", "src", "main", "assets", "usecases")):
            return root
    return cands[0] if cands else os.path.normpath(os.path.join(here, "..", "..", ".."))


def _usecases_dir() -> str:
    """usecases 目录：源码/仓库优先，冻结包回退 _MEIPASS 内置副本。"""
    cands = [os.path.join(_app_root(), "app", "src", "main", "assets", "usecases")]
    try:
        from ui.paths import resource_path
        cands.append(os.path.join(resource_path(), "app", "src", "main", "assets", "usecases"))
    except Exception:  # noqa: BLE001
        pass
    mp = getattr(sys, "_MEIPASS", "")
    if mp:
        cands.append(os.path.join(mp, "app", "src", "main", "assets", "usecases"))
    for c in cands:
        if c and os.path.isdir(c):
            return os.path.normpath(c)
    return os.path.normpath(cands[0])


def _group_of(name: str) -> str:
    low = name.lower()
    for g, keys in GROUPS:
        for k in keys:
            if low.startswith(k) or (k in low):
                return g
    return "其他"


class StrategyListTab(QWidget):
    """镜像 APK「策略」页。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []          # [(group, usecase_id, path)]
        self._proc = None
        self._build()
        # 本地 XML 列表，进入即显示；右上角「🔄 刷新列表」可重读。
        self.reload_strategies()

    # ────────────────────────── UI ──────────────────────────
    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(4)

        # 标题行
        self.title = QLabel("策略清单")
        self.title.setStyleSheet("font-size:15px;font-weight:bold;color:#FFB74D;")
        v.addWidget(self.title)

        # 控制条：热门周期 | 交易日 | 重置 | 仅主板
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(QLabel("热门"))
        self.hot_combo = QComboBox()
        self.hot_combo.addItems(["当日", "近三日", "近10日", "近30日", "近50日", "近100日"])
        self.hot_combo.setMaximumWidth(110)
        self.hot_combo.currentIndexChanged.connect(self._on_hot_changed)
        row1.addWidget(self.hot_combo)

        row1.addWidget(QLabel("交易日"))
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setMaximumWidth(120)
        row1.addWidget(self.date_edit)

        self.reset_btn = QPushButton("重置")
        self.reset_btn.clicked.connect(self._on_reset)
        row1.addWidget(self.reset_btn)

        self.main_board_chk = QCheckBox("仅主板")
        self.main_board_chk.setChecked(True)
        row1.addWidget(self.main_board_chk)
        row1.addStretch(1)
        self.reload_list_btn = QPushButton("🔄 刷新列表")
        self.reload_list_btn.clicked.connect(self.reload_strategies)
        row1.addWidget(self.reload_list_btn)
        v.addLayout(row1)

        # 按钮行（与 APK 文案/顺序一致）
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.run_btn = self._btn("执行策略", "#E65100", self.run_selected)
        self.add_btn = self._btn("+添加策略", "#1565C0", self._on_add)
        self.clear_btn = self._btn("🧹清空报告", "#C62828", self._on_clear)
        self.export_btn = self._btn("导出策略报告", "#455A64", self._on_export)
        self.pick_report_btn = self._btn("量化选股报告", "#455A64", self._on_pick_report)
        for b in (self.run_btn, self.add_btn, self.clear_btn, self.export_btn, self.pick_report_btn):
            row2.addWidget(b)
        row2.addStretch(1)
        v.addLayout(row2)

        # 状态 + 进度
        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#8A8F98;font-size:15px;")
        v.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setMaximumHeight(6)
        self.progress.setTextVisible(False)
        self.progress.hide()
        v.addWidget(self.progress)

        # 分组树 + 日志
        split = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["策略 / 选股链", "分组", "类型", "启用"])
        self.tree.setColumnWidth(0, 260)
        self.tree.setColumnWidth(1, 70)
        self.tree.setColumnWidth(2, 90)
        self.tree.itemChanged.connect(self._on_item_changed)
        # 2026-12-23：点具体策略 → 像选股 Pipeline 那样显示该 usecase 对应的 pipeline 图
        self.tree.itemClicked.connect(self._on_item_clicked)
        split.addWidget(self.tree)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setStyleSheet("font-family:Consolas,monospace;font-size:15px;")
        split.addWidget(self.log)
        split.setSizes([420, 220])
        v.addWidget(split, 1)

    @staticmethod
    def _btn(text, color, slot):
        b = QPushButton(text)
        b.setStyleSheet(
            "QPushButton{background:%s;color:white;font-size:15px;padding:4px 10px;border-radius:6px;}"
            "QPushButton:hover{opacity:.9;}" % color
        )
        b.clicked.connect(slot)
        return b

    # ────────────────────── 数据 ──────────────────────
    def reload_strategies(self):
        """扫描 assets/usecases/*_usecase.xml —— 与 APK/PC 选股同一份事实源。"""
        usdir = _usecases_dir()
        found = []
        if os.path.isdir(usdir):
            for fn in sorted(os.listdir(usdir)):
                if not fn.endswith("_usecase.xml"):
                    continue
                name = fn[: -len("_usecase.xml")]
                found.append((_group_of(name), name, os.path.join(usdir, fn)))
        self._items = found
        self._fill_tree()
        self.title.setText(
            "策略清单 · %d 条 · 多维度综合打分 · 热门板块驱动      %s"
            % (len(found), time.strftime("%Y-%m-%d %a"))
        )
        self._log("扫描 usecase：%s" % (usdir if os.path.isdir(usdir) else "（目录不存在）"))
        self._log("共 %d 条选股链（=APK「策略」页同一份 XML 事实源）" % len(found))

    def _fill_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        by_group = {}
        for g, name, path in self._items:
            by_group.setdefault(g, []).append((name, path))
        order = [g for g, _ in GROUPS] + ["其他"]
        for g in order:
            rows = by_group.get(g)
            if not rows:
                continue
            top = QTreeWidgetItem([g, g, "分组", ""])
            top.setFirstColumnSpanned(False)
            top.setForeground(0, QColor("#FF8A50"))
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            self.tree.addTopLevelItem(top)
            for name, _path in rows:
                it = QTreeWidgetItem([name, g, "usecase", ""])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked)
                it.setForeground(0, QColor("#E0E0E0"))
                top.addChild(it)
            top.setExpanded(True)
        self.tree.blockSignals(False)

    def _on_item_clicked(self, item, _col):
        """点某个 usecase → 渲染其引用的 pipeline 流程图（HTML，系统浏览器打开）。"""
        if item is None or item.childCount() > 0:
            return
        name = str(item.text(0) or "").strip()
        if not name:
            return
        try:
            from ui.gui import pipeline_flow as PF
            usdir = _usecases_dir()
            # 找 <name>_usecase.xml
            up = os.path.join(usdir, name + "_usecase.xml")
            if not os.path.isfile(up):
                cands = [os.path.join(usdir, f) for f in os.listdir(usdir)
                         if f.endswith("_usecase.xml") and name in f]
                up = cands[0] if cands else ""
            if not up or not os.path.isfile(up):
                self._log("未找到 %s 对应的 usecase XML" % name)
                return
            import xml.etree.ElementTree as _ET
            root = _ET.parse(up).getroot()
            pipelines = []
            refs = [pl.get("ref") or "" for pl in root.iter("pipeline")]
            for ref in refs:
                rp = os.path.join(os.path.dirname(os.path.dirname(_usecases_dir())), ref)
                if not os.path.isfile(rp):
                    rp = os.path.join(_usecases_dir(), os.path.basename(ref))
                if os.path.isfile(rp):
                    pipelines.extend(PF.parse_pipeline(rp))
            if not pipelines:
                pipelines = PF.parse_pipeline(up)
            html, nn, ee = PF.build_usecase_html(pipelines, name)
            out = os.path.join(os.path.dirname(_usecases_dir()), "data", "cache", "strategy_pipeline_preview.html")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            open(out, "w", encoding="utf-8").write(html)
            import webbrowser
            webbrowser.open("file:///" + out.replace("\\", "/"))
            self._log("已展示 %s pipeline：%d 段 / %d 节点 / %d 连线"
                      % (name, len(pipelines), nn, ee))
        except Exception as e:  # noqa: BLE001
            self._log("展示 pipeline 失败：%s" % str(e)[:160])

    def _checked_usecases(self):
        out = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                ch = top.child(j)
                if ch.checkState(0) == Qt.Checked:
                    out.append(ch.text(0))
        return out

    # ────────────────────── 交互 ──────────────────────
    def _on_hot_changed(self, _idx):
        self._log("热门周期 = %s（影响板块池取数窗口）" % self.hot_combo.currentText())

    def _on_reset(self):
        self.hot_combo.setCurrentIndex(0)
        self.date_edit.setDate(QDate.currentDate())
        self.main_board_chk.setChecked(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                top.child(j).setCheckState(0, Qt.Checked)
        self._log("已重置：热门=当日 · 日期=今天 · 全部策略勾选")

    def _on_item_changed(self, item, _col):
        self._log("%s → %s" % (item.text(0), "启用" if item.checkState(0) == Qt.Checked else "停用"))

    def _on_add(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 usecase（策略）XML", _usecases_dir(), "UseCase (*_usecase.xml)")
        if not path:
            return
        name = os.path.basename(path)[: -len("_usecase.xml")]
        self._items.append((_group_of(name), name, path))
        self._fill_tree()
        self.title.setText("策略清单 · %d 条 · 多维度综合打分 · 热门板块驱动"
                           % len(self._items))
        self._log("+ 添加策略：%s" % name)

    def _on_clear(self):
        self.log.clear()
        self.progress.hide()
        self.status.setText("就绪")

    def _on_export(self):
        out_dir = os.path.join(_app_root(), "tmp", "review_tables")
        os.makedirs(out_dir, exist_ok=True)
        p = os.path.join(out_dir, "策略报告_%s.md" % time.strftime("%Y%m%d_%H%M%S"))
        lines = ["# 策略清单报告 %s" % time.strftime("%Y-%m-%d %H:%M:%S"), "",
                 "- 热门周期：%s" % self.hot_combo.currentText(),
                 "- 交易日：%s" % self.date_edit.date().toString("yyyy-MM-dd"),
                 "- 仅主板：%s" % self.main_board_chk.isChecked(), "",
                 "## 策略（usecase）", ""]
        for g, name, path in self._items:
            lines.append("- [%s] `%s`  ← %s" % (g, name, os.path.relpath(path, _app_root())))
        lines += ["", "## 本次执行日志", "", "```"]
        lines += self.log.toPlainText().splitlines()[-200:]
        lines.append("```")
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            self._log("已导出报告：%s" % p)
            QMessageBox.information(self, "导出完成", "已写入：\n%s" % p)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(e))

    def _on_pick_report(self):
        """量化选股报告：把最新的选股台账摘要打到日志（不重复跑扫描）。"""
        ledger = os.path.join(_app_root(), "data", "selection_records")
        newest = None
        for root, _dirs, files in os.walk(ledger):
            for fn in files:
                if fn.endswith(".jsonl"):
                    p = os.path.join(root, fn)
                    if newest is None or os.path.getmtime(p) > os.path.getmtime(newest):
                        newest = p
        if not newest:
            self._log("还没有选股台账（先点「执行策略」跑一轮）")
            return
        self._log("选股台账：%s（%s）" % (newest, time.strftime(
            "%m-%d %H:%M", time.localtime(os.path.getmtime(newest)))))
        shown = 0
        try:
            with open(newest, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        o = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    self._log("  %-6s %-8s %s %s" % (
                        str(o.get("code", ""))[-6:], o.get("name", ""),
                        o.get("period", ""), o.get("score", "")))
                    shown += 1
                    if shown >= 40:
                        self._log("  …（只列前 40 条）")
                        break
        except Exception as e:  # noqa: BLE001
            self._log("读取台账失败：%s" % e)

    # ────────────────── 执行（等价 APK runThreePeriodsAndEtf）──────────────────
    def run_selected(self):
        if self._proc is not None:
            self._log("已有任务在跑，等它结束")
            return
        picks = self._checked_usecases() or ["short_term", "mid_term", "long_term", "etf_five_condition"]
        # 把 usecase 名映射成 _quad_refresh 的 4 个类型（其余 usecase 单独跑不支持时忽略）
        types = []
        for n in picks:
            low = n.lower()
            if low.startswith("short_term"):
                types.append("短线")
            elif low.startswith("mid_term"):
                types.append("中线")
            elif low.startswith("long_term") or low.startswith("phase_"):
                types.append("长线")
            elif low.startswith("etf") or low.startswith("fund"):
                types.append("基金")
        types = list(dict.fromkeys(types)) or ["短线", "中线", "长线", "基金"]

        st_dir = os.path.join(_app_root(), "smalltools")
        script = os.path.join(st_dir, "workbench/quad_refresh.py")
        if not os.path.isfile(script):
            self._log("找不到 %s" % script)
            return
        py = py_runner.python_exe() or sys.executable or "python"
        args = [script, "--types", ",".join(types)]
        self._log("=" * 60)
        self._log("$ %s %s" % (py, " ".join(args)))
        self.status.setText("执行中… %s" % ",".join(types))
        self.progress.show()
        self.progress.setRange(0, 0)
        self.run_btn.setEnabled(False)

        self._proc = QProcess(self)
        self._proc.setWorkingDirectory(st_dir)
        self._proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self._proc)
        self._proc.readyReadStandardOutput.connect(self._drain)
        self._proc.finished.connect(self._on_finished)
        self._proc.errorOccurred.connect(
            lambda e: self._log("QProcess 错误: %s" % e))
        self._proc.start(py, args)

    def _drain(self):
        if not self._proc:
            return
        try:
            data = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return
        for ln in data.splitlines():
            if ln.strip():
                self._log(ln.rstrip())

    def _on_finished(self, code, _status):
        self._log("—— 结束（exit=%s）——" % code)
        self.status.setText("执行完成" if code == 0 else "执行失败（exit=%s）" % code)
        self.progress.hide()
        self.run_btn.setEnabled(True)
        self._proc = None

    def _log(self, text: str):
        self.log.appendPlainText(text)
