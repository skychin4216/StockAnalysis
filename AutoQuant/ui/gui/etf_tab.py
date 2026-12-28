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

from ui.gui.gui_kit import DARK, apk_pool_bar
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
        self._last = None
        self._query = ""
        # 2026-12-27：对齐 APK：埋伏 | 持仓成分 | 仅主板 | pos120 | 搜索
        (bar, self.om_cb, self.p120_cb, _, self.search_row, self.search_et,
         self.toggles, _) = apk_pool_bar(
            p=DARK,
            toggles=[("持仓成分", False, self._on_filter_change),
                     ("可以埋伏", False, self._on_filter_change)],
            search_submit=lambda q: self._on_search(q, auto_add=True),
            search_text_cb=self._on_search)
        layout.addWidget(bar)
        self.om_cb.stateChanged.connect(self._on_filter_change)
        self.p120_cb.stateChanged.connect(self._on_filter_change)

        self.gate_label = QLabel("大盘门控: —")
        self.gate_label.setStyleSheet(
            "font-size:15px;font-weight:bold;padding:2px 8px;")
        gate_row = QHBoxLayout()
        gate_row.addWidget(self.gate_label, 1)
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.setToolTip("一键刷新 ETF 低吸数据")
        self.refresh_btn.clicked.connect(self.refresh)
        gate_row.addWidget(self.refresh_btn)
        layout.addLayout(gate_row)
        self.status = QLabel("状态: —")
        layout.addWidget(self.status)

        # 2026-12-28：搜索 ETF 代码/前缀（如 588170 / 588）→ 直接列基金 + 前十大重仓
        self.search_lbl = QLabel("")
        self.search_lbl.setStyleSheet("font-weight:bold;padding:2px 6px;")
        self.search_lbl.hide()
        layout.addWidget(self.search_lbl)
        self.search_table = QTableWidget(0, 5)
        self.search_table.setHorizontalHeaderLabels(["类型", "代码", "名称", "主题 / 占净值%", "主要持仓 / 说明"])
        self.search_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.search_table.verticalHeader().setVisible(False)
        self.search_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.search_table.hide()
        layout.addWidget(self.search_table, 2)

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
            "font-size:15px;font-weight:bold;padding:2px 8px;background:%s;"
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

    def _on_search(self, q=None, auto_add=False):
        self._query = (q or "").strip().lower()
        # 2026-12-28：回车/点搜索时自动在线发现并补充缺失 ETF（不依赖静态基金名单）
        if auto_add and self._query:
            try:
                sys.path.insert(0, py_runner.smalltools_dir() or _SMALLTOOLS)
                from screen import etf_holdings as _EH
                _added = _EH.ensure_etf_query(self._query, max_add=3)
                if _added:
                    self.status.setText("状态: 自动发现并补充 %d 只 ETF（%s）" % (
                        len(_added), "、".join(x["code"] for x in _added)))
            except Exception:  # noqa: BLE001
                pass
        self._on_filter_change()

    def _on_filter_change(self, *_a):
        self._render_search(self._query)
        if self._last is not None:
            self._render(self._last)

    def _holdings_data(self):
        try:
            base = py_runner.data_dir() or os.path.normpath(os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))
            p = os.path.join(base, "etf_holdings.json")
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    return json.load(f)
        except Exception:  # noqa: BLE001
            pass
        return {}

    def _add_search_row(self, vals):
        i = self.search_table.rowCount()
        self.search_table.insertRow(i)
        for c, v in enumerate(vals):
            item = NumItem(str(v))
            item.setTextAlignment(Qt.AlignCenter)
            self.search_table.setItem(i, c, item)

    def _render_search(self, q):
        """ETF 代码/前缀/名称 或 个股 → 列基金与其主要持仓（数据源 data/etf_holdings.json）。"""
        if not q:
            self.search_table.hide()
            self.search_lbl.hide()
            return
        doc = self._holdings_data()
        funds = doc.get("funds") or []
        stocks = doc.get("stocks") or {}
        fund_by_code = {str(f.get("code")): f for f in funds}
        self.search_table.setRowCount(0)
        q_up = q.upper()
        _digit = q_up.isdigit()
        hit_funds = [f for f in funds
                     if (str(f.get("code", "")).startswith(q_up) if _digit else
                         (q in str(f.get("name", "")).lower()
                          or q in str(f.get("theme", "")).lower()
                          or q_up in str(f.get("code", "")).upper()))]
        lines = []
        for f in hit_funds[:8]:
            tops = f.get("top") or []
            brief = "、".join("%s %.1f%%" % (t.get("name", ""), float(t.get("ratio") or 0))
                              for t in tops[:3])
            self._add_search_row(["基金", f.get("code", ""), f.get("name", ""),
                                  f.get("theme", "") or "—", brief or "暂无重仓披露"])
            for t in tops:
                self._add_search_row(["重仓股", t.get("code", ""), t.get("name", ""),
                                      "%.2f%%" % float(t.get("ratio") or 0),
                                      "%s %+.2fpp" % (t.get("chg_type", ""),
                                                      float(t.get("chg_pct") or 0))])
            lines.append("%s %s(%d持仓)" % (f.get("code", ""), f.get("name", ""), len(tops)))
        # 个股反查：被哪些 ETF 持有
        hit_stocks = [(c, v) for c, v in stocks.items()
                      if (str(c).startswith(q_up) if _digit else
                          (q in str(v.get("name", "")).lower() or q_up in str(c).upper()))]
        for c, v in hit_stocks[:6]:
            for fc in (v.get("funds") or [])[:8]:
                f = fund_by_code.get(str(fc)) or {}
                self._add_search_row(["被持有", c, v.get("name", ""),
                                      "%s %s" % (fc, f.get("name", "")),
                                      "合计%.1f%%" % float(v.get("sum_ratio") or 0)])
            lines.append("%s %s(被%d只ETF持有)" % (c, v.get("name", ""), int(v.get("n") or 0)))
        if not lines:
            self._add_search_row(["未命中", q_up, "—", "—",
                                  "已载入 %d 只ETF / %d 只股票" % (len(funds), len(stocks))])
        self.search_lbl.setText("🔍 「%s」搜索结果（%d 只基金 / %d 只个股）"
                                % (q_up, len(hit_funds), len(hit_stocks)))
        self.search_lbl.show()
        self.search_table.show()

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

