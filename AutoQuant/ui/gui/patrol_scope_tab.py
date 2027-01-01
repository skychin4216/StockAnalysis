# -*- coding: utf-8 -*-
"""「自动交易 → 巡诊」下的 paper / QMT 信号巡诊页（2026-12-30）。

口径统一（用户 2026-12-30）：
  · 巡诊 = 对**已发出的策略/选股/做T信号**做 D+0~D+5 前向效果展示（只读，不写账户）；
  · paper 巡诊 = paper 模拟盘选股信号（paper_pick_signals.jsonl）+ 模拟策略信号；
  · QMT 巡诊   = QMT 实盘委托/条件单/做T信号（orders.json + orders_history.jsonl）；
  · 工作台/选股/统计/策略仅展示与巡诊，不把信号写进账户持仓统计。

数据复用 qmt_monitor_tab._patrol_rows / _scope_patrol_rows（单一事实源），
不再把「巡诊」塞在「账户管理」的分段里。进入先显示上次缓存，右上角「🔄 刷新」
在后台线程重算前向收益（避免 GUI 主线程解析 K 线卡顿）。
"""
import json
import os
import time

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QButtonGroup, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui.gui import qmt_monitor_tab as _QMT
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # noqa: E402

HEAD = _QMT.PATROL_COMMON_HEAD
FWD0 = len(HEAD) - len(_QMT.PATROL_FWD_HEAD)   # D+0 涨跌% 起始列
CYCLES = ("短线", "中线", "长线", "ETF", "做T")


CACHE_VER = 3   # 2026-12-30：统一 19 列 + 五列标签回填后升版，旧缓存自动作废


def _cache_path(scope):
    return os.path.join(_QMT._REPO, "data", "records", "patrol_scope_%s.json" % scope)


def _load_cache(scope):
    p = _cache_path(scope)
    try:
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8"))
            if isinstance(d, dict) and d.get("ver") == CACHE_VER and isinstance(d.get("rows"), list):
                if not d["rows"] or len(d["rows"][0]) == len(HEAD):
                    return d
    except Exception:  # noqa: BLE001
        pass
    if scope == "qmt":
        obj = _QMT._load_mon_cache()
        rows = ((obj or {}).get("data") or {}).get("_patrol")
        if (obj or {}).get("ver") == CACHE_VER and isinstance(rows, list) \
                and (not rows or len(rows[0]) == len(HEAD)):
            return {"saved_at": obj.get("saved_at") or "", "rows": rows}
    # 列结构/标签口径改版后旧缓存作废，避免显示旧版空白
    return None


def _save_cache(scope, rows):
    try:
        p = _cache_path(scope)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ver": CACHE_VER, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "scope": scope, "rows": rows}, f, ensure_ascii=False, default=str)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass


def _compute_rows(scope):
    if scope == "paper":
        return _QMT._scope_patrol_rows("sim")
    return _QMT._patrol_rows()


class _PatrolWorker(QThread):
    done = pyqtSignal(object)

    def __init__(self, scope, parent=None):
        super().__init__(parent)
        self.scope = scope

    def run(self):
        try:
            self.done.emit((self.scope, _compute_rows(self.scope)))
        except Exception as e:  # noqa: BLE001
            self.done.emit((self.scope, {"error": str(e)}))


class PatrolScopeTab(QWidget):
    """只读信号巡诊页：scope='paper' 或 'qmt'。"""

    def __init__(self, scope="paper", parent=None):
        super().__init__(parent)
        self.scope = "qmt" if scope == "qmt" else "paper"
        self._worker = None
        self._rows = []
        self._group = "time"
        self._cycles = set()
        self._auto_tried = False
        self._init_ui()
        self._load_local()
        # 首次无缓存时后台算一次（不阻塞切页）
        if not self._rows and not self._auto_tried:
            self.refresh()

    def _init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        title = QLabel("🧪 paper 信号巡诊" if self.scope == "paper" else "⚡ QMT 信号巡诊")
        title.setStyleSheet("font-weight:bold;font-size:15px;color:#4FC3F7;")
        head.addWidget(title)
        chip = ("paper 选股/模拟策略信号 · 只读不写账户" if self.scope == "paper"
                else "QMT 委托/条件单/做T信号 · 只读不写账户")
        lab = QLabel(chip)
        lab.setStyleSheet("color:#8A9BAE;background:#141A24;border:1px solid #232B36;"
                          "border-radius:10px;padding:2px 9px;font-size:15px;")
        head.addWidget(lab)
        head.addStretch(1)
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setStyleSheet(
            "QPushButton{background:#1565C0;color:#FFFFFF;border:1px solid #3A4B5C;"
            "border-radius:6px;padding:4px 12px;font-size:15px;font-weight:600;}"
            "QPushButton:hover{background:#1976D2;}")
        self.btn_refresh.clicked.connect(self.refresh)
        head.addWidget(self.btn_refresh)
        lay.addLayout(head)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.grp = QButtonGroup(self)
        self.grp.setExclusive(True)
        self.grp_btns = {}
        for key, text in (("time", "按时间"), ("code", "按代码")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(key == self._group)
            b.setObjectName("patrolGrp")
            b.setStyleSheet(
                "QPushButton#patrolGrp{background:#1F2A33;color:#9AA6B4;border:1px solid #2A3742;"
                "border-radius:6px;padding:3px 10px;font-size:15px;}"
                "QPushButton#patrolGrp:checked{background:#123A4D;color:#4FC3F7;border-color:#4FC3F7;}")
            b.clicked.connect(lambda _=False, k=key: self._set_group(k))
            self.grp.addButton(b)
            self.grp_btns[key] = b
            bar.addWidget(b)
        bar.addSpacing(10)
        bar.addWidget(QLabel("周期/模式"))
        self.cycle_btns = {}
        for cyc in CYCLES:
            b = QPushButton(cyc)
            b.setCheckable(True)
            b.setStyleSheet(
                "QPushButton{background:#1F2A33;color:#9AA6B4;border:1px solid #2A3742;"
                "border-radius:6px;padding:3px 8px;font-size:15px;}"
                "QPushButton:checked{background:#123A4D;color:#4FC3F7;border-color:#4FC3F7;}")
            b.clicked.connect(lambda _=False, c=cyc: self._toggle_cycle(c))
            self.cycle_btns[cyc] = b
            bar.addWidget(b)
        bar.addStretch(1)
        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#8A9BAE;font-size:15px;")
        bar.addWidget(self.status)
        lay.addLayout(bar)

        self.table = QTableWidget(0, len(HEAD))
        self.table.setHorizontalHeaderLabels(HEAD)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setMinimumSectionSize(45)
        hh.setDefaultSectionSize(100)
        self.table.setStyleSheet(
            "QTableWidget{background:#141A24;alternate-background-color:#171E28;"
            "color:#E6EDF3;gridline-color:#2A3542;border:1px solid #232B36;font-size:15px;}"
            "QTableWidget::item{color:#E6EDF3;padding:4px;}"
            "QHeaderView::section{background:#1B2733;color:#DCE6F0;font-weight:bold;"
            "font-size:15px;padding:5px;border:1px solid #2A3542;}")
        enable_sort(self.table, 0, True)
        lay.addWidget(self.table, 1)

    def _set_group(self, key):
        self._group = key
        for k, b in self.grp_btns.items():
            b.setChecked(k == key)
        self._render()

    def _toggle_cycle(self, cyc):
        if cyc in self._cycles:
            self._cycles.discard(cyc)
        else:
            self._cycles.add(cyc)
        self.cycle_btns[cyc].setChecked(cyc in self._cycles)
        self._render()

    def _load_local(self):
        obj = _load_cache(self.scope)
        if obj:
            self._rows = list(obj.get("rows") or [])
            self.status.setText("缓存 %s · 点「🔄 刷新」重算" % (obj.get("saved_at") or "—"))
        else:
            self.status.setText("点「🔄 刷新」加载巡诊")
        self._render()

    def refresh(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self._auto_tried = True
        self.btn_refresh.setEnabled(False)
        self.status.setText("正在计算 D+0~D+5 前向效果…")
        self._worker = _PatrolWorker(self.scope, self)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, payload):
        scope, rows = payload
        self.btn_refresh.setEnabled(True)
        if isinstance(rows, dict):
            self.status.setText("计算失败：%s" % rows.get("error"))
            return
        self._rows = list(rows)
        _save_cache(scope, self._rows)
        self.status.setText("刷新 %s · %d 条信号（只读展示）" % (
            time.strftime("%H:%M:%S"), len(self._rows)))
        self._render()

    def _render(self):
        rows = list(self._rows)
        if self._group == "code" and rows:
            seen, out = set(), []
            for r in rows:
                key = (str(r[0]), str(r[1]))
                if key in seen:
                    continue
                seen.add(key)
                out.append(r)
            rows = out
        if self._cycles:
            rows = [r for r in rows if len(r) > 3 and any(c in str(r[3]) for c in self._cycles)]
        done = begin_fill(self.table)
        self.table.setRowCount(0)
        for r in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            for c, v in enumerate(r[:len(HEAD)]):
                it = NumItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if c == 3 and "做T" in str(v):
                    it.setForeground(Qt.yellow)
                elif 6 <= c < FWD0 and str(v) != "—":
                    if "✓" in str(v) or "多头" in str(v) or "翻红" in str(v) or "买" in str(v):
                        it.setForeground(QColor("#69F0AE"))
                elif FWD0 <= c < FWD0 + 6 and str(v).startswith(("+", "-")):
                    try:
                        val = float(str(v).rstrip("%"))
                        # 统一口径：涨=红、跌=绿
                        it.setForeground(QColor("#FF5252") if val > 0 else
                                         QColor("#69F0AE") if val < 0 else
                                         QColor("#8A9BAE"))
                    except ValueError:
                        pass
                elif c == FWD0 + 7 and str(v).startswith(("+", "-")):
                    try:
                        val = float(str(v).rstrip("%"))
                        it.setForeground(QColor("#69F0AE") if val < 0 else QColor("#8A9BAE"))
                    except ValueError:
                        pass
                self.table.setItem(i, c, it)
        done()
