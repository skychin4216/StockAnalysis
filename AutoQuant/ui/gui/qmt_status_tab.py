# -*- coding: utf-8 -*-
"""QMT 系统状态（独立页签，位于 QMT 页旁边；2026-12-22）。

用户口径：
  · 从 QMT 监控页内分段移出，作为 QMT 页面旁边的独立一级子页（自动交易组内）。
  · 不用下拉/分段滚动去选文件；整页实时显示全部关键桥接文件内容 + 关键日志。
  · 视觉精致：深色卡片网格、状态色点；2026-12-22 起手动点「刷新」才读取（不自动刷新）。
"""
from __future__ import print_function
import glob
import io
import json
import os
import re
import sys
import time

from PyQt5.QtCore import Qt, QEvent, QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QScrollArea, QSplitter, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

_FROZEN = bool(getattr(sys, "frozen", False))

# 优先展示的关键桥接文件（顺序即卡片顺序）；其余小文件自动追加
PRIORITY_FILES = [
    "orders.json", "fills.json", "cancel_orders.json", "orders_export.json",
    "deals_export.json", "positions_export.json", "live_heartbeat.json",
    "sim_mode.flag", "sim_positions.json", "auto_orders_config.json",
    "market_snapshot.json", "data_source.flag", "short_t_exit_pending.json",
    "sim_audit.json", "extended_export.json", "financial_export.json",
    "meta_full_export.json", "cb_export.json", "cb_state.json", "cb_signals.json",
    "order_events.jsonl", "pool_export.json", "tick_request.json",
]
SKIP_SUBSTR = ("kline", "minute", "auction_snapshot", "probe_archive",
               "simtest", "strategy_selftest")
MAX_BYTES = 900 * 1024
MAX_CHARS = 9000
try:
    from ui.paths import qmt_root as _qmt_root
    _LOG_DIR = os.path.join(_qmt_root(), "userdata", "log")
except Exception:  # noqa: BLE001
    _LOG_DIR = "D:/QMT/userdata/log"


def _find_repo():
    try:
        from ui.paths import _find_repo_root
        r = _find_repo_root()
        if r:
            return r
    except Exception:  # noqa: BLE001
        pass
    cands = [os.environ.get("STOCKANALYSIS_ROOT", "")]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [os.path.normpath(os.path.join(here, "..", "..", "..")),
              os.path.dirname(os.path.abspath(sys.executable)),
              r"E:\Android\StockAnalysis", r"D:\StockAnalysis"]
    for root in cands:
        if root and os.path.isfile(os.path.join(root, "core", "qmt", "WBO.py")):
            return root
    return os.path.normpath(os.path.join(here, "..", "..", ".."))


_REPO = _find_repo()
_BRIDGE = os.path.join(_REPO, "data", "qmt_bridge")
_FLAGS = os.path.join(_REPO, "data", "live_trade_flags.json")


def _fmt_size(n):
    try:
        n = float(n)
    except Exception:  # noqa: BLE001
        return "—"
    if n >= 1024 * 1024:
        return "%.2f MB" % (n / 1024.0 / 1024.0)
    if n >= 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%d B" % int(n)


def _read_json(path, default=None):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _fmt_ts(v):
    try:
        f = float(v)
    except Exception:  # noqa: BLE001
        return str(v or "—")
    if f > 1e12:
        f /= 1000.0
    if f > 1e9:
        return time.strftime("%m-%d %H:%M:%S", time.localtime(f))
    return str(v)


def _sec_age(v):
    try:
        f = float(v)
    except Exception:  # noqa: BLE001
        return None
    if f > 1e12:
        f /= 1000.0
    if f <= 0:
        return None
    return max(0.0, time.time() - f)


def _count_items(obj):
    if isinstance(obj, list):
        return len(obj)
    if isinstance(obj, dict):
        for k in ("rows", "items", "orders", "deals", "positions", "data", "list",
                  "symbols", "codes"):
            v = obj.get(k)
            if isinstance(v, (list, dict)):
                return len(v)
        return len(obj)
    return 0


def _summarize(name, obj, raw=""):
    """把桥接文件压成一句可读的状态摘要（显示在卡片第一行/放大窗第一行）。"""
    low = str(name or "").lower()
    try:
        if low == "orders.json" and isinstance(obj, dict):
            orders = obj.get("orders") or []
            meta = obj.get("meta") or {}
            tail = []
            if meta.get("live"):
                tail.append("实盘单已解锁")
            if meta.get("token"):
                tail.append("token已签")
            if obj.get("updated"):
                tail.append("更新 " + str(obj.get("updated")))
            return "订单 %d 笔 · live=%s · token=%s%s" % (
                len(orders), "开" if meta.get("live") else "关",
                "有" if meta.get("token") else "无",
                (" · " + " · ".join(tail)) if tail else "")
        if low == "fills.json" and isinstance(obj, dict):
            fills = obj.get("fills") or []
            cnt = {}
            for it in fills:
                st = str((it or {}).get("status") or "?")
                cnt[st] = cnt.get(st, 0) + 1
            top = " ".join("%s×%d" % (k, v)
                           for k, v in sorted(cnt.items(), key=lambda kv: -kv[1])[:3])
            last = fills[-1] if fills else {}
            return "成交回报 %d 条 · 最新 %s %s%s" % (
                len(fills), last.get("ts") or "—", last.get("status") or "—",
                (" · " + top) if top else "")
        if low == "live_heartbeat.json" and isinstance(obj, dict):
            age = _sec_age(obj.get("ts"))
            return "心跳 %s%s" % ("LIVE" if obj.get("live") else "OFF",
                                 (" · %ds 前" % int(age)) if age is not None else " · ts=—")
        if low == "sim_mode.flag" and isinstance(obj, dict):
            return "模拟模式 %s" % ("开" if obj.get("sim") else "关（实盘账号）")
        if low == "sim_positions.json" and isinstance(obj, dict):
            ps = obj.get("positions")
            n = len(ps) if isinstance(ps, (dict, list)) else 0
            return "模拟持仓 %d 只 · %s" % (n, _fmt_ts(obj.get("ts")))
        if low == "auto_orders_config.json" and isinstance(obj, dict):
            q = obj.get("qty")
            dm = obj.get("daily_max_orders")
            return ("选股自动单 %s · 通道 %s · 每轮上限 %s 只 · 每单 %s" % (
                "开" if obj.get("enabled") else "关",
                {"paper": "paper模拟盘", "both": "双轨(paper+QMT)"}.get(
                    str(obj.get("selection_target") or "").lower(), "QMT桥"),
                obj.get("max_orders") or "—",
                ("%s 股" % q) if q else "按风险预算")
                + ((" · 全天上限 %s 只" % dm) if dm else "")
                + ((" · ETF日限 %s" % obj.get("daily_max_etf_orders"))
                   if obj.get("daily_max_etf_orders") is not None else "")
                + ((" · 股票日限 %s" % obj.get("daily_max_stock_orders"))
                   if obj.get("daily_max_stock_orders") is not None else ""))
        if low == "data_source.flag" and isinstance(obj, dict):
            return "数据源 %s" % (obj.get("mode") or obj.get("data_source") or "—")
        if low == "market_snapshot.json" and isinstance(obj, dict):
            def _p(k):
                x = obj.get(k) or {}
                return x.get("last") or x.get("price") or "—"
            return "行情快照 %s · 上证 %s · 深成 %s · 创业板 %s" % (
                obj.get("time") or _fmt_ts(obj.get("ts")), _p("index_000001"),
                _p("index_399001"), _p("index_399006"))
        if low == "sim_audit.json" and isinstance(obj, dict):
            rows = obj.get("rows") or []
            fs = obj.get("fills_status") or {}
            return "审计 %d 条 · 成交回报 %s · %s" % (
                len(rows), fs or "—", _fmt_ts(obj.get("ts")))
        if low == "short_t_exit_pending.json":
            n = len(obj) if isinstance(obj, (list, dict)) else 0
            return "待回补/待退出 %d 项" % n
        if low in ("orders_export.json", "deals_export.json", "positions_export.json",
                   "extended_export.json", "financial_export.json", "cb_export.json",
                   "meta_full_export.json", "pool_export.json",
                   "period_history_export.json"):
            n = _count_items(obj)
            tm = ""
            if isinstance(obj, dict):
                tm = obj.get("time") or obj.get("updated") or obj.get("ts")
            return "导出 %s 条%s" % (n, (" · " + _fmt_ts(tm)) if tm else "")
        if low == "cancel_orders.json":
            return "撤单队列 %s 条" % _count_items(obj)
        if low == "order_events.jsonl":
            n = len([x for x in (raw or "").splitlines() if x.strip()])
            return "订单事件 %d 行" % n
        if low in ("cb_state.json", "cb_signals.json"):
            return "可转债信号 %s 条" % _count_items(obj)
    except Exception:  # noqa: BLE001
        pass
    if isinstance(obj, dict):
        keys = list(obj.keys())
        return "JSON %d 键 · %s" % (len(keys), "、".join(str(k) for k in keys[:6]))
    if isinstance(obj, list):
        return "JSON 数组 %d 项" % len(obj)
    txt = (raw or "").strip()
    return "文本 %d 字符" % len(txt)


def _cell_text(v, limit=90):
    if v is None:
        return "—"
    if isinstance(v, (dict, list, tuple)):
        s = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    else:
        s = str(v)
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _json_table(obj, max_rows=200, max_cols=12):
    """把桥接 JSON 转成 (表头, 行) 供卡片表格显示；无结构化记录时回落键值表。"""
    if not isinstance(obj, (dict, list)):
        return None, None
    rows = None
    if isinstance(obj, list):
        rows = obj
    elif isinstance(obj, dict):
        for k in ("orders", "fills", "positions", "rows", "items", "deals",
                  "data", "list", "ticks", "bars", "records", "events", "reports"):
            v = obj.get(k)
            if isinstance(v, list) and v and isinstance(v[0], dict):
                rows = v
                break
            if isinstance(v, dict) and v and isinstance(next(iter(v.values())), dict):
                # 如 bars: {"588170.SH": [...]} 由下方原样键值表显示更清晰
                continue
    if rows:
        recs = [r for r in rows[:max_rows] if isinstance(r, dict)]
        if recs:
            keys = []
            for r in recs[:40]:
                for k in r.keys():
                    if k not in keys:
                        keys.append(k)
            keys = keys[:max_cols]
            head = [str(k) for k in keys]
            body = [[_cell_text(r.get(k)) for k in keys] for r in recs]
            return head, body
    if isinstance(obj, dict):
        return ["字段", "值"], [[str(k), _cell_text(v, 180)]
                                for k, v in list(obj.items())[:max_rows]]
    return None, None


class _DblLabel(QLabel):
    """支持双击回调的 QLabel（卡片摘要/标题点两下即可放大）。"""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.on_double = None

    def mousePressEvent(self, e):
        # 必须接收按下事件，否则事件冒泡给滚动区，双击不会回到本控件
        if callable(self.on_double) and e.button() == Qt.LeftButton:
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if callable(self.on_double) and e.button() == Qt.LeftButton:
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if callable(self.on_double):
            self.on_double()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)


class _OpenText(QPlainTextEdit):
    """只读文本框：双击触发回调（放大查看）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_double = None
        self.viewport().installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.MouseButtonDblClick and callable(self.on_double):
            self.on_double()
            return True
        return super().eventFilter(obj, ev)


class _FileCard(QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        self._sig = None
        self.on_open = None
        self._summary = "—"
        self.setObjectName("fileCard")
        self.setToolTip("双击放大查看")
        self.setStyleSheet(
            "QFrame#fileCard{background:#111923;border:1px solid #223040;border-radius:10px;}"
            "QFrame#fileCard:hover{border-color:#2f8fbf;}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color:#69F0AE;font-size:15px;")
        head.addWidget(self.dot)
        self.title = _DblLabel(name)
        self.title.on_double = self._open
        self.title.setStyleSheet("color:#9FE7FF;font-size:15px;font-weight:bold;"
                                 "font-family:Consolas;")
        head.addWidget(self.title, 1)
        self.meta = QLabel("")
        self.meta.setStyleSheet("color:#B0BEC5;font-size:15px;font-family:Consolas;")
        head.addWidget(self.meta)
        v.addLayout(head)
        # 第一行状态摘要（人话），原始 JSON 在下方
        self.summary = _DblLabel("状态读取中…")
        self.summary.on_double = self._open
        self.summary.setStyleSheet("color:#F2F8FF;font-size:15px;font-weight:bold;"
                                   "font-family:Consolas;")
        self.summary.setWordWrap(True)
        v.addWidget(self.summary)
        # 2026-12-27：JSON 结构化内容以表格展示，双击卡片/表行再显示原 JSON 文本
        self.view_stack = QStackedWidget()
        self.tbl = QTableWidget()
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.horizontalHeader().setDefaultSectionSize(110)
        self.tbl.setMinimumHeight(120)
        self.tbl.setMaximumHeight(230)
        self.tbl.doubleClicked.connect(self._open)
        self.tbl.setStyleSheet(
            "QTableWidget{background:#0B1016;color:#E6F1FA;border:1px solid #1A2430;"
            "border-radius:6px;font-family:Consolas;font-size:15px;gridline-color:#1A2430;}"
            "QHeaderView::section{background:#152230;color:#9FE7FF;font-weight:bold;"
            "font-family:Consolas;font-size:15px;padding:4px 6px;border:1px solid #1A2430;}"
            "QTableWidget::item{padding:2px 6px;}"
            "QScrollBar:vertical{background:#0B1016;width:7px;}"
            "QScrollBar::handle:vertical{background:#25465C;border-radius:3px;}")
        self.view_stack.addWidget(self.tbl)
        self.body = _OpenText()
        self.body.setReadOnly(True)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.body.setMinimumHeight(120)
        self.body.setMaximumHeight(230)
        self.body.on_double = self._open
        self.body.setStyleSheet(
            "QPlainTextEdit{background:#0B1016;color:#E6F1FA;border:1px solid #1A2430;"
            "border-radius:6px;font-family:Consolas;font-size:15px;padding:6px;}"
            "QScrollBar:vertical{background:#0B1016;width:7px;}"
            "QScrollBar::handle:vertical{background:#25465C;border-radius:3px;}")
        self.view_stack.addWidget(self.body)
        self.view_stack.setCurrentWidget(self.body)
        v.addWidget(self.view_stack, 1)

    def _fill_table(self, head, body):
        self.tbl.setRowCount(0)
        self.tbl.setColumnCount(0)
        if not head:
            return False
        self.tbl.setColumnCount(len(head))
        self.tbl.setHorizontalHeaderLabels(head)
        self.tbl.setRowCount(len(body))
        for r, row in enumerate(body):
            for c, val in enumerate(row):
                self.tbl.setItem(r, c, QTableWidgetItem(str(val)))
        return True

    def _open(self):
        if callable(self.on_open):
            self.on_open(self.name)

    def mouseDoubleClickEvent(self, e):
        self._open()
        super().mouseDoubleClickEvent(e)

    def update_file(self, path):
        try:
            st = os.stat(path)
        except OSError:
            self._sig = None
            self.dot.setStyleSheet("color:#FF5252;font-size:15px;")
            self.meta.setText("缺失")
            self._summary = "文件不存在"
            self.summary.setText(self._summary)
            self.view_stack.setCurrentWidget(self.body)
            self.body.setPlainText("（文件不存在）")
            return
        sig = (st.st_mtime_ns, st.st_size)
        age = max(0.0, time.time() - st.st_mtime)
        fresh_col = "#69F0AE" if age <= 120 else ("#FFB74D" if age <= 900 else "#FF8A80")
        self.meta.setText("%s · %s" % (_fmt_size(st.st_size),
                                      time.strftime("%H:%M:%S", time.localtime(st.st_mtime))))
        self.dot.setStyleSheet("color:%s;font-size:15px;" % fresh_col)
        if sig == self._sig:
            return
        self._sig = sig
        text = ""
        obj = None
        raw_s = ""
        try:
            if st.st_size > MAX_BYTES:
                text = "（文件较大 %s，仅显示大小/更新时间）" % _fmt_size(st.st_size)
            else:
                with io.open(path, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read()
                raw_s = raw.strip()
                if path.endswith(".json") or raw_s[:1] in ("{", "["):
                    try:
                        obj = json.loads(raw_s)
                        raw = json.dumps(obj, ensure_ascii=False, indent=1)
                    except Exception:  # noqa: BLE001
                        pass
                if len(raw) > MAX_CHARS:
                    raw = raw[:MAX_CHARS] + "\n… （已截断，原文件 %d 字符）" % len(raw)
                text = raw
        except Exception as e:  # noqa: BLE001
            text = "读取失败: %s" % e
        self.body.setPlainText(text)
        head, body_rows = _json_table(obj) if obj is not None else (None, None)
        if head and self._fill_table(head, body_rows):
            self.view_stack.setCurrentWidget(self.tbl)
            self.setToolTip("双击行/标题放大查看原 JSON")
        else:
            self.view_stack.setCurrentWidget(self.body)
            self.setToolTip("双击放大查看")
        self._summary = _summarize(self.name, obj, raw_s)
        self.summary.setText(self._summary)
        self.summary.setToolTip("双击查看原 JSON · %s" % self._summary)


class QmtStatusTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._cards = {}
        self._order = []
        self._log_sig = None
        self._log_cache = {"lines": [], "banner": "—", "file": "—", "age": None}
        # 2026-12-22 用户口径修正：QMT 系统状态是本地桥接文件读取（非算法），
        # 进入/切换即自动刷新显示；右上角「🔄 刷新」可强制刷新。
        self._last_auto_ts = 0.0
        self._build_ui()
        self.refresh()

    def showEvent(self, ev):
        super().showEvent(ev)
        if time.time() - self._last_auto_ts > 3:
            self._last_auto_ts = time.time()
            self.refresh()

    def _chip(self, text):
        w = QLabel(text)
        w.setStyleSheet(
            "color:#E6F1FA;background:#111923;border:1px solid #2E4A60;"
            "border-radius:12px;padding:8px 16px;font-size:15px;font-weight:700;"
            "font-family:Consolas;")
        w.setMinimumHeight(36)
        return w

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # 2026-12-27 用户口径：删首行大标题，路径设置与「更新/刷新」同放第一行
        head = QHBoxLayout()
        head.setSpacing(6)
        from ui import paths as _up
        self.repo_edit = QLineEdit(_up._find_repo_root() or "")
        self.repo_edit.setPlaceholderText(r"仓库根目录（含 core\qmt\WBO.py + data\）")
        self.repo_edit.setStyleSheet("background:#111923;color:#E6F1FA;border:1px solid #2A3A4C;"
                                     "border-radius:6px;padding:4px 8px;font-size:15px;")
        self.repo_edit.setMinimumWidth(220)
        head.addWidget(QLabel("仓库:"))
        head.addWidget(self.repo_edit, 1)
        b_repo = QPushButton("📁")
        b_repo.setToolTip("选择仓库根目录")
        b_repo.clicked.connect(self._browse_repo)
        head.addWidget(b_repo)
        self.qmt_edit = QLineEdit(_up.qmt_root() or "")
        self.qmt_edit.setPlaceholderText(r"QMT 安装目录（如 D://QMT）")
        self.qmt_edit.setStyleSheet(self.repo_edit.styleSheet())
        self.qmt_edit.setMinimumWidth(150)
        head.addWidget(QLabel("QMT:"))
        head.addWidget(self.qmt_edit, 1)
        b_qmt = QPushButton("📁")
        b_qmt.setToolTip("选择 QMT 安装目录")
        b_qmt.clicked.connect(self._browse_qmt)
        head.addWidget(b_qmt)
        self.btn_save_paths = QPushButton("💾 保存路径")
        self.btn_save_paths.setStyleSheet(
            "QPushButton{background:#1565C0;color:#E6EDF3;border:1px solid #2E3B46;"
            "border-radius:6px;padding:5px 12px;font-size:15px;font-weight:600;}"
            "QPushButton:hover{background:#1976D2;}")
        self.btn_save_paths.clicked.connect(self._save_paths)
        head.addWidget(self.btn_save_paths)
        head.addStretch(1)
        self.upd_lbl = QLabel("未刷新")
        self.upd_lbl.setStyleSheet("color:#B0BEC5;font-size:15px;")
        head.addWidget(self.upd_lbl)
        b = QPushButton("🔄 刷新")
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton{background:#1565C0;color:#E6EDF3;border:1px solid #2E3B46;"
            "border-radius:6px;padding:6px 16px;font-size:15px;font-weight:600;}"
            "QPushButton:hover{background:#1976D2;}")
        b.clicked.connect(self.refresh)
        head.addWidget(b)
        root.addLayout(head)
        self.path_status = QLabel("")
        self.path_status.setStyleSheet("color:#69F0AE;font-size:15px;")
        self.path_status.setVisible(False)
        self.hint = QLabel("")
        self.hint.setVisible(False)

        # 2026-12-23 用户口径：数据源/版本/心跳/日志/账户/闸门是核心状态，单独 3×2 大字号网格，不再挤在一行
        chips_grid = QGridLayout()
        chips_grid.setHorizontalSpacing(8)
        chips_grid.setVerticalSpacing(6)
        self.chip_src = self._chip("数据源 —")
        self.chip_banner = self._chip("版本 —")
        self.chip_hb = self._chip("心跳 —")
        self.chip_log = self._chip("日志 —")
        self.chip_acct = self._chip("账户 —")
        self.chip_flow = self._chip("闸门 —")
        for idx, c in enumerate((self.chip_src, self.chip_banner, self.chip_hb,
                                 self.chip_log, self.chip_acct, self.chip_flow)):
            chips_grid.addWidget(c, idx // 3, idx % 3)
        for col in range(3):
            chips_grid.setColumnStretch(col, 1)
        root.addLayout(chips_grid)

        # 2026-12-26 用户口径：实盘闸门（总闸 TRADE_LIVE + 四周期开关）移到 QMT 系统状态
        self._build_gate_box(root)

        # 页面纵向滚动只用于浏览全部卡片（不用于“选文件”）
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                             "QScrollBar:vertical{background:#0E1116;width:8px;}"
                             "QScrollBar::handle:vertical{background:#2A4154;border-radius:4px;}")
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 4, 4)
        v.setSpacing(8)

        # 2026-12-27 用户口径：卡片列分隔线可拖动（QSplitter 三列，替代等宽 QGridLayout）
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self.splitter.setStyleSheet("QSplitter::handle{background:#1B2A38;}")
        self._cols = []
        for _ in range(3):
            col_host = QWidget()
            col_host.setStyleSheet("background:transparent;")
            hl = QVBoxLayout(col_host)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(8)
            hl.addStretch(1)
            self.splitter.addWidget(col_host)
            self._cols.append(hl)
        self.splitter.setSizes([1, 1, 1])
        v.addWidget(self.splitter, 1)

        log_cap = QLabel("QMT 关键工作日志（WBO_BUILD / SUBMIT / PASSORDER / DEAL / BLOCKED / ORDERS_EXPORT）")
        log_cap.setStyleSheet("color:#4FC3F7;font-size:15px;font-weight:bold;")
        v.addWidget(log_cap)
        self.log_box = _OpenText()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(600)
        self.log_box.setMinimumHeight(220)
        self.log_box.on_double = self._open_log_big
        self.log_box.setStyleSheet(
            "QPlainTextEdit{background:#0B1016;color:#FFCF8A;border:1px solid #223040;"
            "border-radius:10px;font-family:Consolas;font-size:15px;padding:8px;}")
        self.log_box.setToolTip("双击放大查看")
        v.addWidget(self.log_box)
        scroll.setWidget(host)
        root.addWidget(scroll, 1)

    def _build_gate_box(self, root):
        """实盘闸门（仅对 QMT 实盘报单生效；模拟盘/选股统计始终运行；只拦新开仓买单）。"""
        box = QFrame()
        box.setStyleSheet(
            "QFrame{background:#101720;border:1px solid #2A3A4C;border-radius:8px;}"
            "QCheckBox{color:#E6F1FA;font-size:15px;}"
            "QLabel{color:#8A9BAE;font-size:15px;}")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(10)
        lay.addWidget(QLabel("实盘闸门"))
        self._gate_checks = {}
        self._gate_syncing = False
        for key, label, tip in (
            ("TRADE_LIVE", "总闸 TRADE_LIVE", "全局唯一总闸：关闭时所有真实报单都不允许（全模拟统计）"),
            ("LIVE_SHORT", "短线 LIVE_SHORT", "短线选股新开仓买单放行"),
            ("LIVE_MID", "中线 LIVE_MID", "中线选股新开仓买单放行"),
            ("LIVE_LONG", "长线 LIVE_LONG", "长线选股新开仓买单放行"),
            ("LIVE_FUND", "基金 LIVE_FUND", "基金新开仓买单放行"),
        ):
            cb = QCheckBox(label)
            cb.setToolTip(tip)
            cb.toggled.connect(lambda on, k=key: self._on_gate_toggled(k, on))
            self._gate_checks[key] = cb
            lay.addWidget(cb)
        self.gate_lbl = QLabel("实盘闸门：—")
        lay.addWidget(self.gate_lbl)
        lay.addStretch(1)
        root.addWidget(box)

    def _gate_status(self):
        try:
            from live import live_trade_switch as _lts
            return _lts.status()
        except Exception as e:  # noqa: BLE001
            return {"TRADE_LIVE": False, "periods": {}, "effective": {},
                    "flags": {}, "env_overrides": {}, "note": str(e)}

    def _refresh_gates(self):
        if not hasattr(self, "_gate_checks"):
            return
        st = self._gate_status()
        self._gate_syncing = True
        try:
            self._gate_checks["TRADE_LIVE"].setChecked(bool(st.get("TRADE_LIVE")))
            periods = st.get("periods") or st.get("sub") or {}
            for _k, _cb in self._gate_checks.items():
                if _k == "TRADE_LIVE":
                    continue
                _p = {"LIVE_SHORT": "short", "LIVE_MID": "mid",
                      "LIVE_LONG": "long", "LIVE_FUND": "fund"}.get(_k)
                _cb.setChecked(bool(periods.get(_p)))
        finally:
            self._gate_syncing = False
        eff = st.get("effective") or {}
        envs = st.get("env_overrides") or {}
        lbl = {"short": "短线", "mid": "中线", "long": "长线", "fund": "基金"}
        txt = "总闸=%s｜%s" % (
            "开" if st.get("TRADE_LIVE") else "关",
            "、".join("%s=%s" % (lbl.get(k, k), "实盘" if v else "模拟")
                     for k, v in eff.items()) or "—")
        if envs:
            txt += "｜⚠ 环境变量覆盖: " + ",".join(envs.keys())
        self.gate_lbl.setText(txt)
        self.gate_lbl.setStyleSheet(
            "color:#FF8A80;font-size:15px;font-weight:bold;" if st.get("TRADE_LIVE")
            else "color:#8A9BAE;font-size:15px;")

    def _on_gate_toggled(self, key, on):
        if getattr(self, "_gate_syncing", False):
            return
        try:
            from live import live_trade_switch as _lts
            _lts.set_flags({key: bool(on)})
        except Exception as e:  # noqa: BLE001
            self.upd_lbl.setText("实盘闸门写入失败: %s" % str(e)[:60])
        self._refresh_gates()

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

    def _save_paths(self):
        from PyQt5.QtWidgets import QMessageBox
        from ui import paths as _up
        repo = os.path.normpath(self.repo_edit.text().strip()) if self.repo_edit.text().strip() else ""
        qmt = os.path.normpath(self.qmt_edit.text().strip()) if self.qmt_edit.text().strip() else ""
        if repo and (not os.path.isfile(os.path.join(repo, "core", "qmt", "WBO.py"))
                     or not os.path.isdir(os.path.join(repo, "data"))):
            QMessageBox.warning(self, "仓库目录无效", "所选目录缺少 core\\qmt\\WBO.py 或 data\\：\n" + repo)
            return
        if qmt and not os.path.isdir(qmt):
            QMessageBox.warning(self, "QMT 目录无效", "目录不存在：\n" + qmt)
            return
        p = _up.save_user_paths({"repo_root": repo, "qmt_dir": qmt})
        if repo:
            os.environ["STOCKANALYSIS_ROOT"] = repo
        if qmt:
            os.environ["QMT_HOME"] = qmt
            global _LOG_DIR
            _LOG_DIR = os.path.join(qmt, "userdata", "log")
        try:
            self.path_status.setText("已保存：%s（重启 exe 后生效）" % p)
            self.path_status.setVisible(True)
        except Exception:  # noqa: BLE001
            pass
        QMessageBox.information(self, "路径已保存", "已保存到：\n%s\n\n重启 exe 后全部页面生效。" % p)
        self.refresh()

    def _list_files(self):
        if not os.path.isdir(_BRIDGE):
            return []
        names = []
        for n in sorted(os.listdir(_BRIDGE)):
            low = n.lower()
            if low.endswith((".tmp", ".db", ".key", ".pklcache", ".enc")):
                continue
            if not low.endswith((".json", ".jsonl", ".flag")):
                continue
            if any(s in low for s in SKIP_SUBSTR):
                continue
            p = os.path.join(_BRIDGE, n)
            try:
                if os.path.getsize(p) > MAX_BYTES:
                    continue
            except OSError:
                continue
            names.append(n)
        ordered = [n for n in PRIORITY_FILES if n in names]
        ordered += [n for n in names if n not in ordered]
        return ordered

    def _sync_cards(self, names):
        if names == self._order:
            return
        # 仅文件集合变化时重建三列卡片
        for hl in self._cols:
            for i in reversed(range(hl.count())):
                w = hl.itemAt(i).widget()
                if w is not None:
                    w.setParent(None)
        self._cards = {}
        cols = len(self._cols)
        for idx, n in enumerate(names):
            hl = self._cols[idx % cols]
            card = _FileCard(n, hl.parent())
            card.on_open = self._open_file_big
            hl.insertWidget(hl.count() - 1, card)
            self._cards[n] = card
        self._order = list(names)

    def _read_log(self):
        try:
            cands = sorted(glob.glob(os.path.join(_LOG_DIR, "XtClient_FormulaOutput_*.log")),
                           key=os.path.getmtime)
            if not cands:
                self._log_cache = {"lines": [], "banner": "—", "file": "—", "age": None}
                return
            p = cands[-1]
            st = os.stat(p)
            sig = (st.st_mtime_ns, st.st_size)
            if sig == self._log_sig:
                self._log_cache["age"] = max(0.0, time.time() - st.st_mtime)
                return
            self._log_sig = sig
            with open(p, "rb") as f:
                try:
                    f.seek(max(0, st.st_size - 4 * 1024 * 1024))
                except Exception:  # noqa: BLE001
                    pass
                raw = f.read().decode("utf-8", "ignore")
            lines = [ln.strip() for ln in raw.splitlines() if "[StockAnalysis]" in ln]
            banner = "—"
            for ln in reversed(lines):
                m = re.search(r"\[WBO_BUILD\]\s*([^|]+)", ln)
                if m:
                    banner = m.group(1).strip()
                    break
            # 跨日后最新日志可能还没有 WBO_BUILD 行 → 回看前一个日志文件取最近版本
            if banner == "—":
                for pp in reversed(cands[:-1][-2:]):
                    try:
                        with open(pp, "rb") as f2:
                            st2 = os.stat(pp)
                            f2.seek(max(0, st2.st_size - 800 * 1024))
                            raw2 = f2.read().decode("utf-8", "ignore")
                        for ln in reversed(raw2.splitlines()):
                            m = re.search(r"\[WBO_BUILD\]\s*([^|]+)", ln)
                            if m:
                                banner = m.group(1).strip()
                                break
                        if banner != "—":
                            break
                    except Exception:  # noqa: BLE001
                        continue
            if len(lines) > 140:
                lines = lines[-140:]
            self._log_cache = {"lines": lines, "banner": banner, "file": os.path.basename(p),
                               "age": max(0.0, time.time() - st.st_mtime)}
        except Exception:  # noqa: BLE001
            self._log_cache = {"lines": [], "banner": "—", "file": "—", "age": None}

    @staticmethod
    def _set_chip(lab, text, ok=None, warn=False):
        col = "#BFD8EA"
        if ok is True:
            col = "#69F0AE"
        elif ok is False:
            col = "#FF8A80"
        elif warn:
            col = "#FFB74D"
        lab.setText(text)
        lab.setStyleSheet(
            "color:%s;background:#111923;border:1px solid #2E4A60;"
            "border-radius:12px;padding:8px 16px;font-size:15px;font-weight:700;"
            "font-family:Consolas;" % col)

    def _show_big(self, title, summary, text, table=None):
        """放大查看窗口：默认原 JSON 文本，可一键切到完整表格。"""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(1180, 820)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        lab = QLabel(summary)
        lab.setStyleSheet("color:#E6F1FA;font-size:15px;font-weight:bold;"
                          "font-family:Consolas;")
        lab.setWordWrap(True)
        lay.addWidget(lab)
        stack = QStackedWidget()
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setLineWrapMode(QPlainTextEdit.NoWrap)
        box.setPlainText(text)
        box.setStyleSheet(
            "QPlainTextEdit{background:#0B1016;color:#CFE3F2;border:1px solid #223040;"
            "border-radius:8px;font-family:Consolas;font-size:15px;padding:8px;}"
            "QScrollBar:vertical{background:#0B1016;width:8px;}"
            "QScrollBar::handle:vertical{background:#25465C;border-radius:4px;}")
        stack.addWidget(box)
        if table and table[0]:
            head, body_rows = table
            tbl = QTableWidget()
            tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
            tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
            tbl.setAlternatingRowColors(True)
            tbl.verticalHeader().setVisible(False)
            tbl.horizontalHeader().setStretchLastSection(True)
            tbl.horizontalHeader().setDefaultSectionSize(130)
            tbl.setColumnCount(len(head))
            tbl.setHorizontalHeaderLabels(head)
            tbl.setRowCount(len(body_rows))
            for r, row in enumerate(body_rows):
                for c, val in enumerate(row):
                    tbl.setItem(r, c, QTableWidgetItem(str(val)))
            stack.addWidget(tbl)
        lay.addWidget(stack, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        if stack.count() > 1:
            bt = QPushButton("📋 表格视图")
            def _toggle():
                to_tbl = stack.currentWidget() is box
                stack.setCurrentWidget(stack.widget(1) if to_tbl else box)
                bt.setText("📄 原 JSON" if to_tbl else "📋 表格视图")
            bt.clicked.connect(_toggle)
            row.addWidget(bt)
        bc = QPushButton("复制内容")
        bc.clicked.connect(lambda: QApplication.clipboard().setText(text))
        row.addWidget(bc)
        bclose = QPushButton("关闭")
        bclose.clicked.connect(dlg.accept)
        row.addWidget(bclose)
        lay.addLayout(row)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        self._big_dlg = dlg
        dlg.show()

    def _open_file_big(self, name):
        path = os.path.join(_BRIDGE, name)
        text = ""
        obj = None
        try:
            if os.path.isfile(path):
                with io.open(path, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read(2000000)
                raw_s = raw.strip()
                if name.endswith(".json") or raw_s[:1] in ("{", "["):
                    try:
                        obj = json.loads(raw_s)
                        raw = json.dumps(obj, ensure_ascii=False, indent=2)
                    except Exception:  # noqa: BLE001
                        pass
                text = raw[:400000]
            else:
                text = "（文件不存在）"
        except Exception as e:  # noqa: BLE001
            text = "读取失败: %s" % e
        summ = _summarize(name, obj, text)
        table = _json_table(obj, max_rows=1000, max_cols=24) if obj is not None else (None, None)
        self._show_big("%s · 放大查看" % name, "状态：%s" % summ, text, table=table)

    def _open_log_big(self):
        lc = self._log_cache
        lines = lc.get("lines") or []
        text = "\n".join(lines) or "（暂无关键日志）"
        summ = "版本 %s · 日志文件 %s · %d 行" % (
            lc.get("banner") or "—", lc.get("file") or "—", len(lines))
        self._show_big("QMT 关键日志 · 放大查看", summ, text)

    def refresh(self):
        try:
            self._refresh_gates()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._read_log()
            lc = self._log_cache
            hb = _read_json(os.path.join(_BRIDGE, "live_heartbeat.json"), {}) or {}
            simflag = _read_json(os.path.join(_BRIDGE, "sim_mode.flag"), {}) or {}
            ds = (os.environ.get("DATA_SOURCE") or "").strip()
            if not ds:
                try:
                    with io.open(os.path.join(_BRIDGE, "data_source.flag"),
                                 encoding="utf-8", errors="ignore") as f:
                        _raw = f.read().strip()
                    try:
                        _ob = json.loads(_raw)
                        ds = str(_ob.get("mode") or _ob.get("data_source") or _raw)[:40]
                    except Exception:  # noqa: BLE001
                        ds = _raw[:40]
                except Exception:  # noqa: BLE001
                    ds = "—"
            hb_age = hb.get("age_sec")
            try:
                hb_age = max(0.0, time.time() - float(hb.get("ts") or 0))
            except Exception:  # noqa: BLE001
                hb_age = None
            hb_ok = bool(hb.get("live")) and hb_age is not None and hb_age <= 30
            self._set_chip(self.chip_src, "数据源 %s" % (ds or "—"))
            self._set_chip(self.chip_banner, "版本 %s" % (lc.get("banner") or "—"),
                           ok=lc.get("banner") not in (None, "—"))
            self._set_chip(self.chip_hb, "心跳 %s%s" % (
                "LIVE" if hb.get("live") else "OFF",
                (" · %ds" % int(hb_age)) if hb_age is not None else ""), ok=hb_ok)
            log_age = lc.get("age")
            log_txt = "—"
            if log_age is not None:
                log_txt = ("%d分" % int(log_age / 60)) if log_age >= 60 else ("%ds" % int(log_age))
            self._set_chip(self.chip_log, "日志 %s" % log_txt,
                           ok=(log_age is not None and log_age <= 600))
            try:
                acct = _read_json(os.path.join(_REPO, "data", "qmt_inner_config.json"), {}) or {}
                self._set_chip(self.chip_acct, "账户 %s · %s" % (
                    acct.get("account_id") or "—",
                    "模拟" if bool(acct.get("sim_account", False)) else "实盘"),
                    ok=not bool(acct.get("sim_account", False)),
                    warn=bool(acct.get("sim_account", False)))
            except Exception:  # noqa: BLE001
                self._set_chip(self.chip_acct, "账户 —")

            names = self._list_files()
            self._sync_cards(names)
            for n in names:
                self._cards[n].update_file(os.path.join(_BRIDGE, n))
            self.log_box.setPlainText("\n".join(lc.get("lines") or []) or "（暂无关键日志）")
            # 总闸/四周期 + 订单/成交一行摘要（页面第一行 chips 内）
            try:
                flags = _read_json(_FLAGS, {}) or {}
                order_obj = _read_json(os.path.join(_BRIDGE, "orders.json"), {}) or {}
                fills_obj = _read_json(os.path.join(_BRIDGE, "fills.json"), {}) or {}
                p_open = sum(1 for k in ("LIVE_SHORT", "LIVE_MID", "LIVE_LONG", "LIVE_FUND")
                             if flags.get(k))
                gate_on = bool(flags.get("TRADE_LIVE"))
                n_orders = len(order_obj.get("orders") or []) \
                    if isinstance(order_obj, dict) else 0
                fl = (fills_obj.get("fills") or [{}]) if isinstance(fills_obj, dict) else [{}]
                f_last = fl[-1] if fl else {}
                ftxt = "实盘闸 %s·周期%d/4 · 订单 %d · 成交%s" % (
                    "开" if gate_on else "关", p_open, n_orders,
                    f_last.get("status") or "—")
                if gate_on:
                    self._set_chip(self.chip_flow, ftxt, warn=True)
                elif n_orders:
                    self._set_chip(self.chip_flow, ftxt, ok=False)
                else:
                    self._set_chip(self.chip_flow, ftxt, ok=True)
            except Exception:  # noqa: BLE001
                self._set_chip(self.chip_flow, "闸门 —")
            self.upd_lbl.setText("更新 %s" % time.strftime("%H:%M:%S"))
        except Exception as e:  # noqa: BLE001
            try:
                self.upd_lbl.setText("刷新异常: %s" % str(e)[:80])
            except Exception:  # noqa: BLE001
                pass
