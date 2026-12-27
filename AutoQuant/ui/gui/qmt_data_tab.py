# -*- coding: utf-8 -*-
"""QMT 数据浏览（2026-12-27，位于「QMT系统状态」右侧）。

10 类 QMT 桥接数据各占一个页签，不靠下拉菜单；日线/分时/持仓/成交/委托统一补「名称」列。
数据源全部是 data/qmt_bridge/ 下的本地桥接 JSON（进入/切换即显示，页内「🔄 刷新」强制刷新）。
内存纪律：只读 kline_export.json / minute_export.json（MB 级），绝不加载 90MB 的 qmt_kline_store.json。
"""
from __future__ import print_function
import io
import json
import os
import subprocess
import sys
import time

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ui.gui.qmt_status_tab import _BRIDGE, _fmt_size, _json_table

try:
    from util.code_name import resolve_name as _resolve_name
except Exception:  # noqa: BLE001
    def _resolve_name(code):
        return ""


def _name_of(code):
    s = str(code or "").strip()
    if not s:
        return "—"
    n = str(_resolve_name(s) or "").strip()
    return n or "—"


def _norm_code(raw):
    s = str(raw or "").strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) == 6:
        return ".".join((digits, "SH" if digits[0] in "569" else
                         ("BJ" if digits[0] in "48" else "SZ")))
    return s


def _fmt(v, limit=60):
    if v is None:
        return "—"
    if isinstance(v, (dict, list)):
        s = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    else:
        s = str(v)
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _load(path):
    try:
        st = os.stat(path)
        with io.open(path, "r", encoding="utf-8", errors="replace") as f:
            return json.load(f), st
    except Exception:  # noqa: BLE001
        return None, None


DATASETS = [
    ("日线 K线", "kline_export.json", "QMT 当日日线导出（双击行看该票全部日线）"),
    ("分时 1m", "minute_export.json", "QMT 1m 分时（持仓 60s / 其他 300s）"),
    ("实时快照", "tick_export.json", "QMT get_full_tick 逐票快照（持仓 5s / 其他 30s）"),
    ("指数行情", "market_snapshot.json", "指数 + 策略关注票快照"),
    ("账户资金", "account.json", "QMT 账户资金"),
    ("真实持仓", "positions_export.json", "QMT 真实持仓"),
    ("真实成交", "deals_export.json", "QMT 当日成交（空时自动回退历史成交）"),
    ("当前委托", "orders_export.json", "QMT 委托状态"),
    ("财务数据", "financial_export.json", "QMT 财务导出"),
    ("合约元数据", "contract_meta.json", "合约/状态/板块元数据"),
]

# 成交/委托字段候选（QMT 版本字段命名不一，按顺序取首个非空）
_TRADE_COLS = [
    ("时间", ("time", "trade_time", "order_time", "insert_time", "ts")),
    ("代码", ("stock_code", "code", "instrument_id", "order_stock_code", "symbol")),
    ("方向", ("side", "order_side", "bs_flag", "direction", "trd_side")),
    ("价格", ("price", "trade_price", "avg_price", "order_price", "m_dPrice")),
    ("数量", ("qty", "volume", "order_volume", "trade_volume", "m_nVolume")),
    ("状态", ("status", "order_status", "trade_type", "order_type", "m_nOrderStatus")),
]


def _pick(d, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _named_table(obj, max_rows=400, max_cols=16):
    """记录数组转表格，并把 code 列后面插入「名称」列。"""
    head, rows = _json_table(obj, max_rows=max_rows, max_cols=max_cols)
    if not head:
        return head, rows
    ci = next((i for i, h in enumerate(head)
               if str(h).lower() in ("code", "stock_code", "symbol", "instrument_id")), None)
    if ci is None:
        return head, rows
    head = list(head[:ci + 1]) + ["名称"] + list(head[ci + 1:])
    rows = [list(r[:ci + 1]) + [_name_of(r[ci])] + list(r[ci + 1:]) for r in rows]
    return head, rows


def _trade_table(obj, key, note=""):
    """成交/委托：统一列头，哪怕空记录也显示 代码/名称 列。"""
    doc = obj if isinstance(obj, dict) else {}
    recs = doc.get(key) or []
    if not isinstance(recs, list) or not recs:
        return [h for h, _ in _TRADE_COLS] + ["名称", "备注"], [
            ["—", "—", "—", "—", "—", "—", "—",
             ("%s无%s记录（ts=%s）" % (note, "成交" if key == "deals" else "委托",
                                      _fmt(doc.get("ts"))))]
        ]
    head = [h for h, _ in _TRADE_COLS] + ["名称", "原始字段" + ("·" + note if note else "")]
    rows = []
    for r in recs[:400]:
        if not isinstance(r, dict):
            continue
        vals = [_fmt(_pick(r, ks)) for _, ks in _TRADE_COLS]
        c = _pick(r, _TRADE_COLS[1][1])
        rows.append(vals + [_name_of(c), _fmt(r, 140)])
    return head, rows


class _DataSetView(QWidget):
    def __init__(self, label, fn, tip, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.tip = tip
        self._detail_code = None
        self._head = []
        self._rows = []
        self._last_auto_ts = 0.0
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.info_lbl = QLabel("—")
        self.info_lbl.setStyleSheet("color:#B0BEC5;font-size:15px;")
        head.addWidget(self.info_lbl)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("筛选代码 / 名称 / 关键字…")
        self.filter_edit.textChanged.connect(lambda _t: self._render())
        self.filter_edit.setFixedWidth(230)
        head.addWidget(self.filter_edit)
        self.back_btn = QPushButton("← 返回汇总")
        self.back_btn.setVisible(False)
        self.back_btn.clicked.connect(self._back)
        head.addWidget(self.back_btn)
        head.addStretch(1)
        b = QPushButton("🔄 刷新")
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self.refresh)
        head.addWidget(b)
        # 2026-12-27：刷新旁新增「打开文件夹」，直接定位数据所在目录
        br = QPushButton("📂 打开文件夹")
        br.setCursor(Qt.PointingHandCursor)
        br.setToolTip("在文件管理器中打开 " + _BRIDGE)
        br.clicked.connect(self._open_folder)
        head.addWidget(br)
        root.addLayout(head)
        self.tip_lbl = QLabel("")
        self.tip_lbl.setStyleSheet("color:#8A9BAE;font-size:15px;")
        root.addWidget(self.tip_lbl)
        self.tbl = QTableWidget()
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.horizontalHeader().setDefaultSectionSize(120)
        self.tbl.doubleClicked.connect(self._on_dbl)
        self.tbl.setStyleSheet(
            "QTableWidget{background:#0B1016;color:#E6F1FA;border:1px solid #1A2430;"
            "border-radius:8px;font-family:Consolas;font-size:15px;gridline-color:#1A2430;}"
            "QHeaderView::section{background:#152230;color:#9FE7FF;font-weight:bold;"
            "font-family:Consolas;font-size:15px;padding:5px 6px;border:1px solid #1A2430;}"
            "QTableWidget::item{padding:3px 6px;}"
            "QScrollBar:vertical{background:#0B1016;width:8px;}"
            "QScrollBar::handle:vertical{background:#25465C;border-radius:4px;}")
        root.addWidget(self.tbl, 1)

    def showEvent(self, ev):
        super().showEvent(ev)
        if time.time() - self._last_auto_ts > 3:
            self._last_auto_ts = time.time()
            self.refresh()

    def _back(self):
        self._detail_code = None
        self.back_btn.setVisible(False)
        self.refresh()

    def _open_folder(self):
        """打开当前数据集所在文件夹（data/qmt_bridge）。"""
        folder = _BRIDGE
        try:
            os.makedirs(folder, exist_ok=True)
            if os.name == "nt":
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as e:  # noqa: BLE001
            self.info_lbl.setText("打开文件夹失败：%s" % str(e)[:80])

    def _bars_summary(self, obj, time_key, px_keys):
        bars = (obj or {}).get("bars") or {}
        if not isinstance(bars, dict):
            return [], []
        head = ["代码", "名称", "最新时间", "收盘", "开盘", "最高", "最低", "成交量", "根数"]
        rows = []
        for code in sorted(bars.keys()):
            seq = bars[code] or []
            if not seq:
                continue
            last = seq[-1] or {}
            rows.append([code, _name_of(code), str(last.get(time_key) or "—")]
                        + [_fmt(last.get(k)) for k in px_keys]
                        + [_fmt(last.get("volume") if "volume" in last else last.get("v")),
                           str(len(seq))])
        return head, rows

    def _bars_detail(self, obj, code, time_key):
        seq = ((obj or {}).get("bars") or {}).get(code) or []
        head = [time_key, "收盘", "开盘", "最高", "最低", "成交量"]
        rows = [[str(b.get(time_key) or "—"),
                 _fmt(b.get("c") if "c" in b else b.get("close")),
                 _fmt(b.get("o") if "o" in b else b.get("open")),
                 _fmt(b.get("h") if "h" in b else b.get("high")),
                 _fmt(b.get("l") if "l" in b else b.get("low")),
                 _fmt(b.get("v") if "v" in b else b.get("volume"))]
                for b in seq]
        return head, rows

    def _build_rows(self, obj):
        fn = self.fn
        if fn == "kline_export.json":
            if self._detail_code:
                return self._bars_detail(obj, self._detail_code, "date")
            return self._bars_summary(obj, "date", ("close", "open", "high", "low"))
        if fn == "minute_export.json":
            if self._detail_code:
                return self._bars_detail(obj, self._detail_code, "t")
            return self._bars_summary(obj, "t", ("c", "o", "h", "l"))
        if fn == "tick_export.json":
            ticks = (obj or {}).get("ticks") or {}
            head = ["代码", "名称", "现价", "今开", "最高", "最低", "昨收", "成交量", "成交额", "时间"]
            rows = [[k, _name_of(k), _fmt((v or {}).get("price")),
                     _fmt((v or {}).get("open")), _fmt((v or {}).get("high")),
                     _fmt((v or {}).get("low")), _fmt((v or {}).get("pre_close")),
                     _fmt((v or {}).get("volume")), _fmt((v or {}).get("amount")),
                     _fmt((v or {}).get("time"))]
                    for k, v in sorted(ticks.items())]
            return head, rows
        if fn == "market_snapshot.json":
            head = ["字段", "名称", "现价/值", "开盘", "最高", "最低", "昨收", "成交量"]
            rows = [[k, _name_of(_norm_code(k)),
                     _fmt((v or {}).get("last") if isinstance(v, dict) else v),
                     _fmt((v or {}).get("open")), _fmt((v or {}).get("high")),
                     _fmt((v or {}).get("low")), _fmt((v or {}).get("pre_close")),
                     _fmt((v or {}).get("volume"))]
                    for k, v in sorted((obj or {}).items())
                    if isinstance(v, dict) and k.startswith(("index_", "stock_"))]
            return head, rows
        if fn == "deals_export.json":
            return _trade_table(obj, "deals")
        if fn == "orders_export.json":
            return _trade_table(obj, "orders")
        return _named_table(obj, max_rows=400, max_cols=16)

    def refresh(self):
        path = os.path.join(_BRIDGE, self.fn)
        obj, st = _load(path)
        extra = ""
        if self.fn in ("kline_export.json", "minute_export.json") and not self._detail_code:
            extra = "｜双击行看该票全部%s" % ("日线" if self.fn.startswith("kline") else "分时")
        self.tip_lbl.setText("%s · %s%s" % (self.fn, self.tip, extra))
        if st is None:
            self.info_lbl.setText("文件缺失")
            self._head, self._rows = [], []
            self._render()
            return
        age = max(0.0, time.time() - st.st_mtime)
        age_s = ("%ds" % int(age)) if age < 60 else ("%dm" % int(age / 60))
        self.info_lbl.setText("%s · %s · %s 前" % (_fmt_size(st.st_size), age_s,
                                                  time.strftime("%H:%M:%S", time.localtime(st.st_mtime))))
        # 2026-12-27：get_trade_detail_data('deal') 只返回当日成交，次日/周末 n=0；
        # 当日为空时回退 deals_history.json，避免 588170 这类真实成交被显示成「无记录」。
        if self.fn == "deals_export.json" and not (obj or {}).get("deals"):
            hist, hst = _load(os.path.join(_BRIDGE, "deals_history.json"))
            if hist and hist.get("deals"):
                obj = hist
                self.info_lbl.setText("当日无成交 · 历史成交 %d 条 · %s 前"
                                      % (len(hist["deals"]),
                                         ("%ds" % int(max(0.0, time.time() - hst.st_mtime)))
                                         if hst else "—"))
                self.tip_lbl.setText("%s · %s · 当日为空，显示历史成交" % (self.fn, self.tip))
        self._head, self._rows = self._build_rows(obj)
        self._render()

    def _render(self):
        kw = (self.filter_edit.text() or "").strip().lower()
        rows = [r for r in (self._rows or [])
                if not kw or any(kw in str(c).lower() for c in r)]
        self.tbl.setRowCount(0)
        self.tbl.setColumnCount(0)
        if not self._head:
            self.tbl.setColumnCount(1)
            self.tbl.setHorizontalHeaderLabels(["数据"])
            self.tbl.setRowCount(1)
            self.tbl.setItem(0, 0, QTableWidgetItem("（暂无数据）"))
            return
        self.tbl.setColumnCount(len(self._head))
        self.tbl.setHorizontalHeaderLabels(self._head)
        self.tbl.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                self.tbl.setItem(r, c, QTableWidgetItem(str(val)))
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setStretchLastSection(True)

    def _on_dbl(self, idx):
        if self.fn not in ("kline_export.json", "minute_export.json") or self._detail_code:
            return
        item = self.tbl.item(idx.row(), 0)
        if item is None:
            return
        code = str(item.text() or "").strip()
        if not code:
            return
        self._detail_code = code
        self.back_btn.setVisible(True)
        self.back_btn.setText("← 返回汇总（%s）" % code)
        self.refresh()


class QmtDataTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_auto_ts = 0.0
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(False)
        self.views = []
        for label, fn, tip in DATASETS:
            v = _DataSetView(label, fn, tip, self)
            self.tabs.addTab(v, label)
            self.views.append(v)
        root.addWidget(self.tabs, 1)

    def showEvent(self, ev):
        super().showEvent(ev)
        if time.time() - self._last_auto_ts > 3:
            self._last_auto_ts = time.time()
            cur = self.tabs.currentWidget()
            if cur is not None:
                cur.refresh()
