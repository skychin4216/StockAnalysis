# -*- coding: utf-8 -*-
"""抄底标签页（exe 侧，2026-10-14，与 APK 抄底 tab 同口径）。

四路来源合并：连跌榜(连跌≥8) / 超跌(连跌≥4+段跌≥12%+RSI6≤25+WR10≥80)
              / ETF低吸(etf_dip) / 埋伏(sector_ambush)
扫描池 = ETF持仓 ∪ 近一年成交额Top（_hot_sector_pool），不扩全市场。
每行标注 ETF持有(基金代码) 或 无ETF持有。

计算全部复用 smalltools/dip/dip_scan.py（与 APK 同口径）。
"""
import json
import os
import sys

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QPushButton, QHeaderView, QCheckBox, QMessageBox, QApplication, QLabel
)
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # noqa: E402
from ui.gui.gui_kit import DARK, apk_pool_bar
from ui.gui import py_runner
from ui import board_search as BS


class _DipScanWorker(QThread):
    """后台扫描线程（2026-10-29）：_dip_scan.scan 是联网+全池计算（首跑 20s 级），
    放主线程会把整个窗口卡死 —— 挪到线程里，算完用信号回主线程填表。"""

    done = pyqtSignal(object)     # list[dict] 或 Exception

    def __init__(self, with_usecases: bool, parent=None):
        super().__init__(parent)
        self._wu = with_usecases

    def run(self):
        try:
            self.done.emit(_dip_scan.scan(with_usecases=self._wu, notify=True))
        except Exception as e:  # noqa: BLE001
            self.done.emit(e)

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dip import dip_scan as _dip_scan # noqa: E402

HEAD = ["来源", "确认", "ETF", "名称", "代码", "连跌", "段跌%", "RSI6", "WR10",
        "成交额(亿)", "低吸", "高抛", "振幅%", "板块", "建议"]

_STAT_JSON = os.path.normpath(os.path.join(_HERE, "..", "..", "..", "data", "stats", "left_low_bt.json"))


def _stat_text():
    """左侧低吸统计结论（数据源 smalltools/left_low_bt.py → data/stats/left_low_bt.json）。

    2026-10-29 用户需求：「今天的低点买入，未来几个工作日上涨 0.5% 的概率」——
    结论放抄底页顶部，避免每次口头重复。数值随脚本重跑自动刷新。
    """
    try:
        with open(_STAT_JSON, "r", encoding="utf-8") as f:
            d = json.load(f)
        b, a, m = d["B_close"], d["A_intraday"], d["MAE"]
        mon = b["month"]["5"]
        return ("📐 低吸统计（2015 起，n=%.0f 万，买在当日最低价）：持到收盘 ≥+0.5%% 概率 "
                "1 日 %.1f%% / 3 日 %.1f%% / 5 日 %.1f%%；冰点日(指数≤-1.5%%) 5 日 %.1f%%、"
                "破低 %.1f%%、中位浮亏 %.1f%%；弱势期(指数5日≤-4%%) 5 日 %.1f%%、中位利差 +%.1f%% 最优。"
                "→ 跌透再买(T+1~T+3 出)，别在冰点当天抢；本月(2026-10) 5 日仅 %.1f%%。"
                % (b["base"]["5"]["n"] / 1e4,
                   b["base"]["1"]["hit"]["0.5"], b["base"]["3"]["hit"]["0.5"],
                   b["base"]["5"]["hit"]["0.5"],
                   b["panic"]["5"]["hit"]["0.5"], a["panic"]["5"]["breach"],
                   m["panic"]["5"]["median"],
                   b["weak"]["5"]["hit"]["0.5"], b["weak"]["5"]["median"],
                   mon["hit"]["0.5"]))
    except Exception:  # noqa: BLE001
        return "📐 低吸统计：未生成（跑 python smalltools/left_low_bt.py）"


class DipTab(QWidget):
    """抄底工作台（exe）。"""

    def __init__(self, parent=None, auto_refresh=False):
        super().__init__(parent)
        self._worker = None
        self._init_ui()
        # 2026-12-22：扫描是算法（联网+全池计算）不自动跑；先显示上次扫描缓存，
        # 用户点右上角「刷新」再重新扫描。
        self._load_cache_show()
        if auto_refresh:
            self.refresh()

    def _cache_path(self):
        d = py_runner.data_dir() or os.path.normpath(os.path.join(_HERE, "..", "..", "..", "data"))
        return os.path.join(d, "cache", "dip_scan_last.json")

    def _load_cache_show(self):
        try:
            p = self._cache_path()
            if not os.path.isfile(p):
                self.market_label.setText("大盘定档：点击「刷新」扫描（含联网，约 10~20 秒）")
                return
            with open(p, encoding="utf-8") as f:
                obj = json.load(f)
            rows = obj.get("rows") or []
            self._last_rows = rows
            self._fill(rows)
            self.market_label.setText(
                "上次扫描 %s · %d 条 · 点「刷新」更新" % (obj.get("ts") or "—", len(rows)))
        except Exception:  # noqa: BLE001
            self.market_label.setText("大盘定档：点击「刷新」扫描（含联网，约 10~20 秒）")

    def _save_cache(self, rows):
        try:
            p = self._cache_path()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
                           "rows": rows}, f, ensure_ascii=False)
            os.replace(tmp, p)
        except Exception:  # noqa: BLE001
            pass

    def _deferred_refresh(self):
        return

    def showEvent(self, ev):
        super().showEvent(ev)  # 2026-12-22：扫描需算法，不自动刷新（显示缓存）

    def _init_ui(self):
        root = QVBoxLayout(self)
        # 2026-12-27：对齐 APK：埋伏 | 持仓成分 | 仅主板 | pos120 | 搜索
        (bar, self.om_cb, self.p120_cb, _, self.search_row,
         self.search_et, self.toggles, _) = apk_pool_bar(
            p=DARK,
            toggles=[("持仓成分", False, self._on_filter_change),
                     ("可以埋伏", False, self._on_filter_change)],
            search_submit=self._on_search, search_text_cb=self._on_search)
        root.addWidget(bar)
        self.om_cb.stateChanged.connect(self._on_filter_change)
        self.p120_cb.stateChanged.connect(self._on_filter_change)

        # 大盘定档 / 情绪分 / 抄底口径（与 APK MarketSupport.dipConfirm 同口径）
        mk = QHBoxLayout()
        self.market_label = QLabel("大盘定档：计算中…")
        mk.addWidget(self.market_label, 1)
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.setToolTip("重新扫描抄底（含联网）")
        self.refresh_btn.clicked.connect(self.refresh)
        mk.addWidget(self.refresh_btn)
        root.addLayout(mk)

        # 2026-10-29：左侧低吸统计结论（smalltools/left_low_bt.py 落 data/stats/left_low_bt.json）
        self.stat_label = QLabel(_stat_text())
        self.stat_label.setWordWrap(True)
        self.stat_label.setStyleSheet("color:#8A9BA8;font-size:15px;")
        root.addWidget(self.stat_label)

        self.table = QTableWidget(0, len(HEAD))
        self.table.setHorizontalHeaderLabels(HEAD)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        enable_sort(self.table)
        root.addWidget(self.table)

        self._last_rows = []
        self._query = ""

    def refresh(self):
        """扫描放后台线程（2026-10-29）：联网扫全池要 10~20s，主线程做会把窗口卡死。"""
        if self._worker is not None and self._worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("扫描中…")
        # 始终带全来源（含 ETF低吸/埋伏），是否过滤由「可以埋伏」开关决定
        w = _DipScanWorker(True, self)
        w.done.connect(self._on_scan_done)
        self._worker = w
        w.start()

    def _on_scan_done(self, result):
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("刷新")
        if isinstance(result, Exception):
            # 2026-10-26：启动自动扫描失败不弹窗，悬浮提示原因
            self.refresh_btn.setToolTip("扫描失败: %s" % str(result)[-300:])
            self.setToolTip("扫描失败: %s" % str(result)[-300:])
            rows = []
        else:
            rows = result or []
            self._save_cache(rows)
        self._last_rows = rows
        self._refresh_market_label()
        self._fill(rows)

    def _on_search(self, q=None):
        self._query = (q or "").strip().lower()
        self._on_filter_change()

    def _on_filter_change(self, *_a):
        if self._last_rows is not None:
            self._fill(self._last_rows)

    def _holdings_codes(self):
        try:
            import json
            base = py_runner.data_dir() or os.path.normpath(os.path.join(_HERE, "..", "..", "..", "data"))
            p = os.path.join(base, "holdings.json")
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                return set(str(r.get("code", "")) for r in d if isinstance(r, dict))
        except Exception:  # noqa: BLE001
            pass
        return set()

    def _filter(self, rows):
        q = self._query
        holdings = self._holdings_codes() if self.toggles["持仓成分"].isChecked() else set()
        out = []
        for r in rows:
            if self.om_cb.isChecked() and not r.get("main", True):
                continue
            if self.p120_cb.isChecked():
                pv = r.get("pos120")
                if pv is None or not (pv < 0.5):
                    continue
            if self.toggles["持仓成分"].isChecked() and str(r.get("code", "")) not in holdings:
                continue
            if self.toggles["可以埋伏"].isChecked() and "埋伏" not in ("+".join(r.get("sources") or [])):
                continue
            if q and not BS.matches(q, str(r.get("code", "")), str(r.get("name", ""))):
                continue
            out.append(r)
        return out

    def _refresh_market_label(self):
        """顶部显示大盘定档 / 情绪分 / 抄底口径（与 APK MarketSupport.dipConfirm 同口径）。"""
        try:
            from kline import kline_store as _kline_store 
            from dip import dip_confirm as dc 
            store = _kline_store.load_store()
            self.market_label.setText(dc.summary_text([], store))
        except Exception as e:  # noqa: BLE001
            self.market_label.setText("大盘定档：—（%s）" % e)

    def _fill(self, rows):
        rows = self._filter(rows)
        _done = begin_fill(self.table)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            etf = ("有ETF持有:" + "·".join(r["etf_funds"])) if r["etf_funds"] else "无ETF持有"
            confirm = r.get("confirm", "—")
            vals = [
                "+".join(r["sources"]),
                confirm,
                etf,
                r["name"],
                r["code"],
                str(r["streak"]),
                "%.1f" % r["drop"],
                "%.1f" % r["rsi"],
                "%.1f" % r["wr"],
                "%.2f" % r["amt_yi"],
                r["low"],
                r["high"],
                "%.2f" % r["amp"],
                "·".join(r["sectors"]) if r["sectors"] else "—",
                r["advice"],
            ]
            for c, v in enumerate(vals):
                it = NumItem(v)
                if c == 2:
                    it.setForeground(QColor("#2E7D32" if r["etf_funds"] else "#999999"))
                if c == 5:
                    it.setForeground(QColor("#D32F2F"))
                if c == 1:  # 确认：绿=确认 / 橙=中性 / 红=谨慎
                    it.setForeground(QColor(
                        "#2E7D32" if confirm == "确认"
                        else "#EF6C00" if confirm == "中性" else "#C62828"))
                self.table.setItem(i, c, it)
        _done()

    def _on_double_click(self, item):
        """双击 来源/确认/ETF 列复制，便于贴到别处核对。"""
        if item is None:
            return
        if item.column() in (0, 1, 2):
            QApplication.clipboard().setText(item.text() or "")
