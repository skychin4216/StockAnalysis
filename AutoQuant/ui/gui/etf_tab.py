# -*- coding: utf-8 -*-
"""ETF 低位选股工作台（v0.3 dip_buy 引擎）。

数据源: smalltools 生成的 data/picks/etf_live_picks.json
（引擎 = etf_buy.py v0.3: 距60日高回撤-25%~-12% + RSI6<30 + 年线上方 +
 收阳/RSI拐头 + 非5日新低 + 沪深300结构多头门控, 离场 +2%/-6%/30日, OOS 11/11 全胜）

提供:
- 今日可低吸名单(signal_today) / 接近低位观察池(approach)
- 大盘门控状态卡片
- 一键刷新: 子进程运行 python etf_buy.py --live 重新生成后载入
"""
import json
import os
import subprocess
import sys

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # noqa: E402

from ui.gui.gui_kit import DARK, radar_top_bar, radar_tab_row
from ui.gui import py_runner
from ui import board_search as BS
from util.code_name import resolve_name  # 2026-12-13 统一补名

try:
    _SMALLTOOLS = py_runner.smalltools_dir() or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
except Exception:  # noqa: BLE001
    _SMALLTOOLS = os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
_LIVE_JSON = ""
try:
    _d = py_runner.data_dir()
    if _d:
        _LIVE_JSON = os.path.join(_d, "picks", "etf_live_picks.json")
except Exception:  # noqa: BLE001
    _LIVE_JSON = ""
if not _LIVE_JSON:
    _LIVE_JSON = os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data", "picks", "etf_live_picks.json"))


class EtfRefreshWorker(QThread):
    """后台刷新：跑 etf_buy.py --live 并重新读盘。"""
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def run(self):
        try:
            cmd = [py_runner.python_exe() or sys.executable,
                   os.path.join(_SMALLTOOLS, "screen/etf_buy.py"), "--live"]
            proc = subprocess.run(cmd, cwd=_SMALLTOOLS, capture_output=True,
                                  text=True, encoding="utf-8", timeout=120, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000))
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "exit != 0")[-500:])
            with open(_LIVE_JSON, encoding="utf-8") as f:
                self.done_signal.emit(json.load(f))
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class EtfTab(QWidget):
    """ETF 低位选股页签。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self._init_ui()
        # 2026-12-22：etf_live_picks.json 是本地缓存，进入即显示；缺文件才后台生成。
        self.refresh()

    def _deferred_refresh(self):
        return

    def showEvent(self, ev):
        super().showEvent(ev)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        # 第一行（APK §9 雷达统一模板）：时间 | 仅主板 | pos120 | 搜索 | 刷新
        (bar, self.date_lbl, self.om_cb, self.p120_cb, self.search_row, self.search_et,
         _, self.refresh_btn) = radar_top_bar(
            p=DARK, refresh_cb=self.refresh,
            search_submit=self._on_search, search_text_cb=self._on_search)
        layout.addWidget(bar)
        # 第二行（APK §9）：持仓成分 | 可以埋伏 + 页专属 extras
        self.search_btn = QPushButton("票↔ETF")
        self.search_btn.setToolTip("票 ↔ ETF 互查（与 APK ETF 页搜索同源：data/etf_holdings.json）")
        self.search_btn.clicked.connect(self.open_search)
        self.lab_btn = QPushButton("思路实验室")
        self.lab_btn.setToolTip("打开「ETF 选股思路实验室」")
        self.lab_btn.clicked.connect(self.open_lab)
        row2, self.toggles = radar_tab_row(
            p=DARK,
            toggles=[("持仓成分", False, self._on_filter_change),
                     ("可以埋伏", False, self._on_filter_change)],
            extras=[self.lab_btn, self.search_btn])
        layout.addWidget(row2)
        self.om_cb.stateChanged.connect(self._on_filter_change)
        self.p120_cb.stateChanged.connect(self._on_filter_change)

        self.gate_label = QLabel("大盘门控: —")
        self.gate_label.setStyleSheet(
            "font-size:14px;font-weight:bold;padding:2px 8px;")
        layout.addWidget(self.gate_label)
        self.status = QLabel("状态: —")
        layout.addWidget(self.status)

        layout.addWidget(QLabel("今日可低吸（dip_buy v0.3 信号，次日开盘可买，止盈+2%/止损-6%/30日）"))
        self.sig_table = self._make_table()
        layout.addWidget(self.sig_table, 3)

        layout.addWidget(QLabel("接近低吸区观察池（dd60≤-8% 且 RSI6<45，供提前跟踪）"))
        self.watch_table = self._make_table()
        layout.addWidget(self.watch_table, 2)

        self.foot = QLabel("")
        self.foot.setWordWrap(True)
        layout.addWidget(self.foot)
        self._last = None
        self._query = ""

    def _make_table(self) -> QTableWidget:
        t = QTableWidget(0, 7)
        t.setHorizontalHeaderLabels(["名称", "代码", "信号日", "收盘", "回撤60日%",
                                     "RSI6", "状态"])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        enable_sort(t, 0, True)
        return t

    def _fill(self, table: QTableWidget, rows, sig=True):
        rows = self._filter(rows, sig)
        _done = begin_fill(table)
        table.setRowCount(0)
        for r in rows:
            i = table.rowCount()
            table.insertRow(i)
            name = resolve_name(r.get("code") or "", fallback=r.get("name"))
            vals = [name, r.get("code", ""), r.get("date", ""),
                    f'{r.get("close", 0):.3f}', f'{r.get("dd60", 0):.1f}',
                    f'{r.get("rsi6", 0):.1f}']
            ok = bool(r.get("dip")) if sig else True
            vals.append("信号" if ok else "观察")
            for c, v in enumerate(vals):
                item = NumItem(str(v))
                item.setTextAlignment(Qt.AlignCenter)
                table.setItem(i, c, item)
        _done()

    def refresh(self):
        if self.worker is not None and self.worker.isRunning():
            return
        if os.path.exists(_LIVE_JSON):
            try:
                with open(_LIVE_JSON, encoding="utf-8") as f:
                    self._render(json.load(f))
                return
            except Exception:  # noqa: BLE001
                pass
        # 不存在或解析失败：尝试一键生成
        self.status.setText("状态: 正在运行 smalltools/screen/etf_buy.py --live 生成名单…")
        self.refresh_btn.setEnabled(False)
        self.worker = EtfRefreshWorker()
        self.worker.done_signal.connect(self._on_done)
        self.worker.error_signal.connect(self._on_error)
        self.worker.start()

    def _render(self, data):
        self._last = data
        gate = data.get("gate") or {}
        ok = bool(gate.get("ok"))
        self.gate_label.setText(
            f"大盘门控: {'结构多头（可低吸）' if ok else '空头（暂停低吸）'}  {gate.get('date', '')}")
        self.gate_label.setStyleSheet(
            "font-size:14px;font-weight:bold;padding:2px 8px;background:%s;"
            % ("#1d3a1d" if ok else "#3a1d1d"))
        self.status.setText(f"状态: 数据截至 {data.get('as_of', '-')} "
                            f"({data.get('generated_at', '')} 生成)")
        self._fill(self.sig_table, data.get("signal_today") or [], sig=True)
        self._fill(self.watch_table, data.get("approach") or [], sig=False)
        self.foot.setText("引擎: " + data.get("strategy", "") + "   |   离场: "
                          + json.dumps(data.get("exit", {}), ensure_ascii=False))

    def _on_done(self, data):
        self.refresh_btn.setEnabled(True)
        self._render(data)

    def _on_error(self, msg):
        self.refresh_btn.setEnabled(True)
        self.status.setText("状态: 生成失败")
        self.foot.setText(f"错误: {msg}\n提示: 请先确认 smalltools 缓存可用 "
                          "(python smalltools/screen/etf_buy.py --fetch-only 拉数据一次)")

    def _holdings_codes(self):
        try:
            base = py_runner.data_dir() or os.path.normpath(os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))
            with open(os.path.join(base, "holdings.json"), encoding="utf-8") as f:
                d = json.load(f)
            return set(str(r.get("code", "")) for r in d if isinstance(r, dict))
        except Exception:  # noqa: BLE001
            return set()

    def _on_search(self, q=None):
        self._query = (q or "").strip().lower()
        self._on_filter_change()

    def _on_filter_change(self, *_a):
        if self._last is not None:
            self._render(self._last)

    def _filter(self, rows, sig):
        q = self._query
        holdings = (self._holdings_codes()
                    if self.toggles["持仓成分"].isChecked() else set())
        out = []
        for r in rows:
            if sig and self.toggles["可以埋伏"].isChecked() and not r.get("dip"):
                continue
            if holdings and str(r.get("code", "")) not in holdings:
                continue
            if self.om_cb.isChecked() and not r.get("main", True):
                continue
            if self.p120_cb.isChecked():
                pv = r.get("pos120")
                if pv is None or not (pv < 0.5):
                    continue
            if q and not BS.matches(q, str(r.get("code", "")), str(r.get("name", ""))):
                continue
            out.append(r)
        return out

    def open_search(self):
        """票 ↔ ETF 互查（与 APK ETF 页搜索同源：data/etf_holdings.json）。"""
        try:
            from ui.gui.etf_search_dialog import EtfSearchDialog
        except ImportError:  # 独立运行时兜底
            from etf_search_dialog import EtfSearchDialog  # type: ignore
        EtfSearchDialog(self).exec_()

    def open_lab(self):
        """打开「ETF 选股思路实验室」（五条件选股 + 买卖/做T + 回测 + 网格拟合）。"""
        try:
            from ui.gui.etf_lab_dialog import EtfLabDialog
        except ImportError:  # 独立运行时兜底
            from etf_lab_dialog import EtfLabDialog  # type: ignore
        EtfLabDialog(self).exec_()
