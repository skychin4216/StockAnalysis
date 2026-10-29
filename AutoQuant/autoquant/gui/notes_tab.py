# -*- coding: utf-8 -*-
"""📒 经验笔记（2026-10-25 新增，与 APK 同源）

数据源与 APK「我的工作台 → 统计 → 📒 经验笔记」完全同一份：
    app/src/main/assets/data/experience_notes.json
（frozen 时由 build_exe_gui.bat 的 --add-data 打包进 exe；也可放 exe 同级 data/ 覆盖）

界面：下拉选条目 → 正文；**数据行渲染成真正的表格**（2026-10-26）。

正文里统计数据的两种写法都会被识别并转成 HTML 表格：
    ① 表头行 = 「【列1｜列2｜…】」，其后连续含 ｜ 的行 = 数据行（项目既有写法）
    ② 标准 Markdown 表格（| a | b | + |---|---|）
其余段落按原文等宽显示（保留换行，不破坏对齐）。
"""
import html
import json
import os
import re

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton,
                             QTextBrowser, QVBoxLayout, QWidget)

_SEP = re.compile(r"[｜|]")
_MD_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _split_row(line):
    """把一行「a｜b｜c」或「| a | b |」切成字段列表。"""
    s = line.strip()
    s = s.replace("【", "").replace("】", "")
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in _SEP.split(s)]


def _is_row(line):
    s = line.strip()
    if not s or s.startswith("【") or _MD_SEP.match(s):
        return False
    return len(_split_row(s)) >= 2 and bool(_SEP.search(s))


# 2026-10-29：经验笔记原来硬编码白底（#fff / #ffffff），但 exe 是深色主题，
# QTextBrowser 里的文字继承浅色 → 白底白字看不清。统一改成深色配色。
_TXT = "#D6DEE6"
_BORDER = "#2E3B46"


def _table_html(head, rows):
    """生成斑马纹 HTML 表格（深色）：首列左对齐，其余右对齐（数值列更易横比）。"""
    css_td = ("border:1px solid %s;padding:4px 9px;color:%s;"
              "font-family:Consolas,'Microsoft YaHei',monospace;font-size:12px;"
              % (_BORDER, _TXT))
    out = ['<table cellspacing="0" cellpadding="0" '
           'style="border-collapse:collapse;margin:8px 0;">']
    out.append("<tr>")
    for c in head:
        out.append('<th style="%sbackground:#1F2A33;color:#E8EEF4;'
                   'padding:5px 9px;font-size:12px;text-align:left;">%s</th>'
                   % (css_td, html.escape(c)))
    out.append("</tr>")
    for i, r in enumerate(rows):
        bg = "#12171D" if i % 2 == 0 else "#161D25"
        out.append('<tr style="background:%s;">' % bg)
        for k, c in enumerate(r):
            align = "left" if k == 0 else "right"
            out.append('<td style="%sbackground:%s;color:%s;text-align:%s;">%s</td>'
                       % (css_td, bg, _TXT, align, html.escape(c)))
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def render_note_html(content):
    """把笔记正文渲染成 HTML：表格转 <table>，其余段落等宽保留。"""
    text = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    out, para = [], []

    def flush():
        if not para:
            return
        body = html.escape("\n".join(para)).strip("\n")
        if body:
            out.append('<p style="color:%s;font-family:Consolas,\'Microsoft YaHei\',monospace;'
                       'font-size:12.5px;white-space:pre-wrap;line-height:1.55;'
                       'margin:6px 0;">%s</p>' % (_TXT, body))
        para.clear()

    i = 0
    while i < len(lines):
        ln = lines[i]
        # ①【列1｜列2…】表头 + 连续数据行
        m = re.match(r"^\s*【(.+?)】\s*$", ln)
        if m and _SEP.search(m.group(1)) and len(_split_row(m.group(1))) >= 2:
            head = _split_row(m.group(1))
            rows, j = [], i + 1
            while j < len(lines) and _is_row(lines[j]):
                rows.append(_split_row(lines[j]))
                j += 1
            if rows:
                flush()
                out.append(_table_html(head, rows))
                i = j
                continue
        # ② Markdown 表格（表头 + |---| 分隔 + 数据行）
        if _is_row(ln) and i + 1 < len(lines) and _MD_SEP.match(lines[i + 1].strip()):
            head = _split_row(ln)
            rows, j = [], i + 2
            while j < len(lines) and _is_row(lines[j]):
                rows.append(_split_row(lines[j]))
                j += 1
            flush()
            out.append(_table_html(head, rows))
            i = j
            continue
        para.append(ln)
        i += 1
    flush()
    return "".join(out)

try:
    from autoquant.paths import app_path, resource_path
except Exception:  # pragma: no cover - 独立运行时兜底
    def resource_path(rel=""):
        base = os.path.dirname(os.path.abspath(__file__))
        return os.path.join(base, rel) if rel else base

    def app_path(rel=""):
        return resource_path(rel)

_CANDIDATES = (
    os.path.join("app", "src", "main", "assets", "data", "experience_notes.json"),
    os.path.join("..", "app", "src", "main", "assets", "data", "experience_notes.json"),
    os.path.join("data", "experience_notes.json"),
)


def _notes_path():
    """按 frozen/源码两种布局依次探测经验笔记 JSON。"""
    for rel in _CANDIDATES:
        for fn in (resource_path, app_path):
            try:
                p = os.path.normpath(fn(rel))
            except Exception:
                continue
            if os.path.isfile(p):
                return p
    return ""


class NotesTab(QWidget):
    """经验笔记浏览页（只读；编辑请改 assets/data/experience_notes.json 或 APK 侧新增）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.notes = []
        self._path = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)

        top = QHBoxLayout()
        top.addWidget(QLabel("条目:"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(520)
        self.combo.currentIndexChanged.connect(self._show)
        top.addWidget(self.combo, 1)
        self.reload_btn = QPushButton("🔄 重新读取")
        self.reload_btn.clicked.connect(self.reload)
        top.addWidget(self.reload_btn)
        lay.addLayout(top)

        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#90A4AE;")
        lay.addWidget(self.hint)

        self.view = QTextBrowser()
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(10)
        self.view.setFont(f)
        # 2026-10-29：原来是白底（#fff）+ 继承深色主题的浅色字 → 看不清；改深色同色系
        self.view.setStyleSheet(
            "QTextBrowser{background:#12171D;color:%s;border:1px solid %s;padding:8px;}"
            % (_TXT, _BORDER))
        lay.addWidget(self.view, 1)

        self.reload()

    # ────────────────────────── 数据 ──────────────────────────
    def reload(self):
        self._path = _notes_path()
        if not self._path:
            self.notes = []
            self.combo.clear()
            self.hint.setText("⚠ 未找到 experience_notes.json"
                              "（源码模式应为 ../app/src/main/assets/data/）")
            self.view.setPlainText("")
            return
        try:
            with open(self._path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.notes = []
            self.combo.clear()
            self.hint.setText("⚠ 解析失败: %r" % (e,))
            self.view.setPlainText("")
            return
        self.notes = [x for x in data if isinstance(x, dict)]
        self.combo.blockSignals(True)
        self.combo.clear()
        for x in self.notes:
            date = str(x.get("date") or "")
            self.combo.addItem("%s  %s" % (date, x.get("title") or "(无标题)"))
        self.combo.blockSignals(False)
        self.hint.setText("共 %d 条 · 数据源: %s" % (len(self.notes), self._path))
        if self.notes:
            self.combo.setCurrentIndex(0)
            self._show(0)

    def _show(self, idx):
        if idx < 0 or idx >= len(self.notes):
            self.view.setHtml("")
            return
        x = self.notes[idx]
        head = (
            '<div style="font-size:15px;font-weight:bold;margin-bottom:2px;">%s</div>'
            '<div style="color:#888;font-size:12px;margin-bottom:6px;">%s</div>'
            '<hr style="border:none;border-top:1px solid #ddd;"/>'
            % (html.escape(str(x.get("title") or "")),
               html.escape(str(x.get("date") or ""))))
        self.view.setHtml(head + render_note_html(x.get("content")))
        self.view.verticalScrollBar().setValue(0)
