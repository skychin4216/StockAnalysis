# -*- coding: utf-8 -*-
"""板块热度页签：对应 APK「热门行情/龙头图谱」（MarketHot + SectorLeaderMap）。

数据源 = 东财 push2 实时板块行情（与 APK EastMoneySectorSource 同源）：
- 行业/概念板块实时榜：涨跌幅 + 主力净流入 + 上涨/下跌家数 + 领涨股
- 点击板块 → 该板块成分龙头 Top（按涨跌幅）
- 双击成分股 → 本地缓存有 K 线则打开 KlineDialog 全景图

无 GUI 依赖外部时数据层独立（autoquant/stock 板块），纯 requests 直连，失败友好提示。
"""
import os
import threading
import time

import requests

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLabel,
                             QMessageBox, QPushButton, QSplitter,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

# 与 app.py 相同的中文环境约定：红涨绿跌（收盘>开盘为红，东方财富口径）
UP = QColor(229, 77, 66)      # 红涨
DOWN = QColor(45, 178, 76)    # 绿跌
FLAT = QColor(200, 200, 200)

# 东财 clist 多域名（push2 主站有时被网络重置，push2delay 延迟镜像稳定；两者数据同源）
_API_HOSTS = (
    "https://push2delay.eastmoney.com/api/qt/clist/get",
    "https://push2.eastmoney.com/api/qt/clist/get",
)
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0 Safari/537.36"),
    "Referer": "https://quote.eastmoney.com/center/boardlist.html",
}
_TIMEOUT = 8

# 列定义: (header, key) —— diff 字段见东财 clist 接口
BOARD_FIELDS = ["f12", "f13", "f14", "f3", "f8", "f62", "f104", "f105", "f128"]
STOCK_FIELDS = ["f12", "f13", "f14", "f2", "f3", "f8", "f62", "f184"]


def _fetch_board(fs: str, fields: str, pz: int = 60) -> list:
    """东财 clist 实时榜。返回 diff 数组（每项为 dict，缺省给 None）。

    直连东财不走系统代理（exe 数据层同惯例：系统代理常为本地调试端口，未启动会阻塞）。
    多域名回退：push2delay 不通自动切 push2 主站。
    """
    params = {
        "pn": 1, "pz": pz, "po": 1, "np": 1, "fltt": 2, "invt": 2,
        "fid": "f3", "fs": fs, "fields": fields,
    }
    last_err = None
    for api in _API_HOSTS:
        try:
            resp = requests.get(api, params=params, headers=_HEADERS,
                                timeout=_TIMEOUT,
                                proxies={"http": None, "https": None})
            data = resp.json().get("data") or {}
            diff = data.get("diff") or []
            if diff:
                return diff
        except Exception as e:  # noqa: BLE001
            last_err = e
    if last_err:
        raise last_err
    return []


def fetch_board_list(concept: bool) -> list:
    """行业/概念板块实时榜。概念=t:3，行业=t:2。"""
    fs = "m:90+t:3+f:!50" if concept else "m:90+t:2+f:!50"
    return _fetch_board(fs, ",".join(BOARD_FIELDS))


def fetch_board_stocks(board_code: str, pz: int = 30) -> list:
    """板块成分股榜（b:BKxxxx，f3 涨跌幅排序 Top）。"""
    fs = "b:%s+f:!50" % board_code
    return _fetch_board(fs, ",".join(STOCK_FIELDS), pz=pz)


def _num(row, key, default=None):
    v = row.get(key)
    if v in (None, "-", ""):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ── 后台线程 ────────────────────────────────────────────────────────────
class BoardWorker(QThread):
    """拉板块榜。"""
    done_signal = pyqtSignal(list)
    error_signal = pyqtSignal(str)

    def __init__(self, concept: bool, parent=None):
        super().__init__(parent)
        self.concept = concept

    def run(self):
        try:
            self.done_signal.emit(fetch_board_list(self.concept))
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class StocksWorker(QThread):
    """拉板块成分龙头。"""
    done_signal = pyqtSignal(list)
    error_signal = pyqtSignal(str)

    def __init__(self, board_code: str, parent=None):
        super().__init__(parent)
        self.board_code = board_code

    def run(self):
        try:
            self.done_signal.emit(fetch_board_stocks(self.board_code))
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class MarketHotTab(QWidget):
    """板块热度（对齐 APK 热门行情 + 龙头图谱）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._board_worker = None
        self._stocks_worker = None
        self._init_ui()
        self.refresh()

    # ── UI ──────────────────────────────────────────────────────────
    def _init_ui(self):
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("板块类型:"))
        self.type_combo = QComboBox()
        self.type_combo.addItem("🏭 行业板块", False)
        self.type_combo.addItem("💡 概念板块", True)
        self.type_combo.currentIndexChanged.connect(lambda *_: self.refresh())
        top.addWidget(self.type_combo)
        self.status = QLabel("状态: 加载中…")
        top.addWidget(self.status, 1)
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.refresh_btn)
        lay.addLayout(top)

        split = QSplitter(Qt.Vertical)

        # 上：板块榜
        lay.addWidget(QLabel("📊 板块实时热度（涨跌幅 ↓ 领涨股）"))
        self.board_table = self._make_table(
            ["名称", "代码", "涨跌幅%", "换手%", "主力净流入(万)", "上涨", "下跌", "领涨股"])
        self.board_table.cellClicked.connect(self._on_board_clicked)
        split.addWidget(self.board_table)

        # 下：成分龙头
        lbl2 = QLabel("🏆 点击上方板块 → 成分龙头 Top（双击行开K线）")
        lay.addWidget(lbl2)
        self.stock_table = self._make_table(
            ["名称", "代码", "最新", "涨跌幅%", "换手%", "主力净流入(万)", "主力净占比%"])
        self.stock_table.cellDoubleClicked.connect(self._on_stock_double_clicked)
        split.addWidget(self.stock_table)

        split.setSizes([420, 260])
        lay.addWidget(split, 1)

        foot = QLabel("数据源: 东财 push2 实时 · 红涨绿跌 · 双击成分股可开本地K线全景图")
        lay.addWidget(foot)

    def _make_table(self, headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        return t

    # ── 刷新 ────────────────────────────────────────────────────────
    def refresh(self):
        if self._board_worker is not None and self._board_worker.isRunning():
            return
        concept = bool(self.type_combo.currentData())
        self.status.setText("状态: 正在拉取板块行情…")
        self.refresh_btn.setEnabled(False)
        self._board_worker = BoardWorker(concept)
        self._board_worker.done_signal.connect(self._on_board_done)
        self._board_worker.error_signal.connect(self._on_error)
        self._board_worker.start()

    def _on_board_done(self, rows):
        self.refresh_btn.setEnabled(True)
        self.status.setText("状态: 已更新 (%s)" % time.strftime("%H:%M:%S"))
        self._fill_boards(rows)

    def _on_error(self, msg):
        self.refresh_btn.setEnabled(True)
        self.status.setText("状态: ⚠ 获取失败")
        self._msg("获取板块行情失败", msg)

    def _msg(self, title, detail):
        QMessageBox.warning(self, title, str(detail)[-400:] +
                            "\n\n提示: 请检查网络后点「🔄 刷新」。")

    # ── 填充 ────────────────────────────────────────────────────────
    def _fill_boards(self, rows):
        t = self.board_table
        t.setRowCount(0)
        for r in rows:
            name = r.get("f14") or "-"
            code = r.get("f12") or "-"
            pct = _num(r, "f3")
            turn = _num(r, "f8")
            net = _num(r, "f62")
            up = r.get("f104")
            down = r.get("f105")
            leader = r.get("f128") or "-"
            if code == "-" or name == "-":
                continue
            i = t.rowCount()
            t.insertRow(i)
            vals = [name, code,
                    "-" if pct is None else "%.2f" % pct,
                    "-" if turn is None else "%.2f" % turn,
                    "-" if net is None else "%.0f" % (net / 1e4),
                    "-" if up is None else str(up),
                    "-" if down is None else str(down),
                    leader]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c in (2, 3, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == 2 and pct is not None:
                        item.setForeground(UP if pct >= 0 else DOWN)
                if c == 4 and net is not None:
                    item.setForeground(UP if net >= 0 else DOWN)
                t.setItem(i, c, item)
        self.status.setText("状态: 已更新 (%s) · %d 个板块"
                            % (time.strftime("%H:%M:%S"), t.rowCount()))

    # ── 板块点击 → 成分 ──────────────────────────────────────────────
    def _on_board_clicked(self, row, _col):
        if row < 0 or self._stocks_worker is not None and self._stocks_worker.isRunning():
            return
        code_item = self.board_table.item(row, 1)
        if code_item is None:
            return
        code = code_item.text()
        self.status.setText("状态: 正在加载板块成分 %s…" % code)
        self._stocks_worker = StocksWorker(code)
        self._stocks_worker.done_signal.connect(self._on_stocks_done)
        self._stocks_worker.error_signal.connect(self._on_error)
        self._stocks_worker.start()

    def _on_stocks_done(self, rows):
        self.status.setText("状态: 成分已加载 (%s)" % time.strftime("%H:%M:%S"))
        t = self.stock_table
        t.setRowCount(0)
        for r in rows:
            name = r.get("f14") or "-"
            code = r.get("f12") or "-"
            price = _num(r, "f2")
            pct = _num(r, "f3")
            turn = _num(r, "f8")
            net = _num(r, "f62")
            ratio = _num(r, "f184")
            if code == "-":
                continue
            i = t.rowCount()
            t.insertRow(i)
            vals = [name, code,
                    "-" if price is None else "%.2f" % price,
                    "-" if pct is None else "%.2f" % pct,
                    "-" if turn is None else "%.2f" % turn,
                    "-" if net is None else "%.0f" % (net / 1e4),
                    "-" if ratio is None else "%.1f" % ratio]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c in (2, 3):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == 3 and pct is not None:
                        item.setForeground(UP if pct >= 0 else DOWN)
                if c == 5 and net is not None:
                    item.setForeground(UP if net >= 0 else DOWN)
                t.setItem(i, c, item)

    # ── 双击成分 → 本地 K 线 ────────────────────────────────────────
    def _on_stock_double_clicked(self, row, _col):
        if row < 0:
            return
        t = self.stock_table
        code = t.item(row, 1).text() if t.item(row, 1) else ""
        name = t.item(row, 0).text() if t.item(row, 0) else code
        if not code:
            return
        try:
            from autoquant.gui.stock_tab import KlineDialog, _load_kline
        except Exception as e:  # noqa: BLE001
            self.status.setText("无法打开K线: %s" % e)
            return
        # 本地 csv 命名形如: cache/600519.SH_贵州茅台.csv 或 cache/600519_SH.csv
        root = os.path.abspath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", ".."))
        want_syms = {code, "%s.SH" % code, "%s.SZ" % code,
                     "%s_SH" % code, "%s_SZ" % code}
        df = None
        for folder in (os.path.join(root, "data", "cache"),
                       os.path.join(root, "data")):
            if not os.path.isdir(folder):
                continue
            for fn in sorted(os.listdir(folder)):
                if not fn.lower().endswith(".csv"):
                    continue
                base = fn[:-4]
                if base in want_syms or base.split("_")[0] == code:
                    try:
                        df = _load_kline(os.path.join(folder, fn))
                        if df is not None and len(df) >= 30:
                            break
                    except Exception:  # noqa: BLE001
                        df = None
            if df is not None:
                break
        if df is None:
            self.status.setText("本地无 %s 日K缓存（≥30根）；请先在「📊 股票」扫描/缓存后双击查看。"
                                % code)
            return
        KlineDialog(df, "%s %s" % (code, name), self).exec_()
