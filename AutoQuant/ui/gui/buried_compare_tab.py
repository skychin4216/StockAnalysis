# -*- coding: utf-8 -*-
"""埋伏对照（四源共振）—— APK `BuriedCompareFragment.kt` 的 exe 镜像（2027-01-01）。

四源并列：ETF持仓 / 高息 / 因子 / 信号低吸，顶部列出出现在 ≥2 个源的共振裸码。
纯本地 JSON 读取，无算法/无网络；点表头可排序（数值感知）。
"""
import json
import os

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from ui.gui.sort_item import NumItem, enable_sort, begin_fill

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOURCES = (
    ("ETF持仓", "data/etf_holdings.json", ("stocks",)),
    ("高息", "data/picks/dividend_watch.json", ("rows",)),
    ("因子", "data/factor_snap.jsonl", ()),
    ("信号低吸", "data/picks/etf_live_picks.json", ("signal_today", "approach")),
)


def _load(rel):
    p = os.path.join(ROOT, rel)
    if not os.path.isfile(p):
        return None
    try:
        if p.endswith(".jsonl"):
            lines = [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]
            return lines[-1] if lines else None
        return json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _c6(code):
    return "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]


def _rows_of(name, doc):
    """返回 [(name, code, note)]，与 APK BuriedCompareFragment 同口径。"""
    if not isinstance(doc, dict):
        return []
    out = []
    if name == "ETF持仓":
        st = doc.get("stocks") or {}
        if isinstance(st, dict):
            for k, v in st.items():
                if isinstance(v, dict) and float(v.get("pos60") or 0) <= -25:
                    out.append((str(v.get("name") or ""), _c6(k), "pos60 %.0f%%" % float(v.get("pos60") or 0)))
        elif isinstance(st, list):
            for v in st:
                if isinstance(v, dict) and float(v.get("pos60") or 0) <= -25:
                    out.append((str(v.get("name") or ""), _c6(v.get("code")), "pos60 %.0f%%" % float(v.get("pos60") or 0)))
    elif name == "高息":
        for r in (doc.get("rows") or []):
            if str(r.get("grade") or "") in ("S", "A") or "入场" in str(r.get("state") or ""):
                out.append((str(r.get("name") or ""), _c6(r.get("code")),
                            "息%.2f%% %s" % (float(r.get("div_yield") or 0), r.get("grade") or "")))
    elif name == "因子":
        for r in (doc.get("rows") or []):
            if isinstance(r, dict):
                out.append((str(r.get("name") or ""), _c6(r.get("code")),
                            "score %s" % r.get("score", "—")))
    else:
        for key in ("signal_today", "approach"):
            for r in (doc.get(key) or []):
                if isinstance(r, dict):
                    out.append((str(r.get("name") or ""), _c6(r.get("code")),
                                "dd60 %s" % r.get("dd60", "—")))
    return out


class BuriedCompareTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        top = QHBoxLayout()
        t = QLabel("🎯 埋伏对照（四源共振）")
        t.setStyleSheet("font-weight:bold;font-size:15px;color:#FFB74D;")
        top.addWidget(t)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#8A9BAE;font-size:15px;")
        top.addWidget(self.status, 1)
        btn = QPushButton("🔄 刷新")
        btn.setMaximumHeight(26)
        btn.clicked.connect(self.reload)
        top.addWidget(btn)
        lay.addLayout(top)
        self.res_lbl = QLabel("共振：—")
        self.res_lbl.setWordWrap(True)
        self.res_lbl.setStyleSheet("color:#69F0AE;font-size:15px;background:#141A24;padding:5px;")
        lay.addWidget(self.res_lbl)
        self.tables = []
        for name, rel, _ in SOURCES:
            h = QLabel("📋 %s" % name)
            h.setStyleSheet("color:#64B5F6;font-size:15px;")
            lay.addWidget(h)
            tb = QTableWidget(0, 3)
            tb.setHorizontalHeaderLabels(["名称", "代码", "备注"])
            tb.verticalHeader().setVisible(False)
            tb.setEditTriggers(QTableWidget.NoEditTriggers)
            tb.setSelectionBehavior(QTableWidget.SelectRows)
            hh = tb.horizontalHeader()
            hh.setSectionResizeMode(0, QHeaderView.Interactive)
            hh.setSectionResizeMode(1, QHeaderView.Interactive)
            hh.setSectionResizeMode(2, QHeaderView.Stretch)
            tb.setColumnWidth(0, 130)
            tb.setColumnWidth(1, 90)
            enable_sort(tb)
            lay.addWidget(tb, 1)
            self.tables.append(tb)
        self.reload()

    def reload(self):
        sets = {}
        counts = []
        for i, (name, rel, _) in enumerate(SOURCES):
            rows = _rows_of(name, _load(rel))
            tb = self.tables[i]
            done = begin_fill(tb)
            tb.setRowCount(len(rows))
            for r, (nm, code, note) in enumerate(rows):
                for c, v in enumerate((nm, code, note)):
                    tb.setItem(r, c, NumItem(str(v)))
            done()
            sets[name] = {x[1] for x in rows if x[1]}
            counts.append("%s %d" % (name, len(rows)))
        all_codes = set().union(*sets.values()) if sets else set()
        res = sorted([c for c in all_codes if sum(1 for s in sets.values() if c in s) >= 2])
        self.status.setText(" ｜ ".join(counts))
        self.res_lbl.setText("共振（≥2 源）：%s" % (
            "、".join("%s(%d源)" % (c, sum(1 for s in sets.values() if c in s)) for c in res[:30])
            if res else "暂无（下载四源数据后自动计算）"))
