# -*- coding: utf-8 -*-
"""做T巡诊（2026-12-18 用户新增页面）。

把「做T」与「巡诊」结合，专门服务反复做T的票：
  · 顶部四大指数卡：上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001
  · 左侧每只票：做T信号数、已配对笔数、胜率、累计盈亏、今日盈亏、最近T时间
  · 右侧：该票做T时刻/价格明细 + 当日价格走势（分钟线，画买卖点）
  · 统计落盘 data/stats/t_patrol.json（单一事实源：apk_picks/t_recs.jsonl + t_trades.jsonl + QMT 委托）

exe 单独页；APK 对应页后续镜像（本轮先落 PC 口径）。
"""
import json
import os
import sys
import time

from PyQt5.QtCore import Qt, QTimer, QTime
from PyQt5.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QPushButton,
                             QSplitter, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

_HERE = os.path.dirname(os.path.abspath(__file__))
from ui.gui import py_runner  # noqa: E402

# 冻结 exe 内 __file__ 指向 _MEI，必须用 py_runner.repo_root() 定位仓库
_ROOT = py_runner.repo_root() or os.environ.get("STOCKANALYSIS_ROOT", "") or \
    os.path.normpath(os.path.join(_HERE, "..", "..", ".."))
_SMALL = os.path.join(_ROOT, "smalltools")
for _p in (_SMALL, _ROOT):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)

from util.code_name import resolve_name  # noqa: E402

IDX = [("上证", "sh000001"), ("科创50", "sh000688"),
       ("创业板", "sz399006"), ("深证成指", "sz399001")]
OUT = os.path.join(_ROOT, "data", "stats", "t_patrol.json")


def _jload(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _load_rows(path):
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


class _TrendWidget(QWidget):
    """轻量当日走势：折线 + 做T买卖点标记（QPainter，不引入 matplotlib）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = []
        self.marks = []
        self.setMinimumHeight(150)
        self.setAutoFillBackground(True)

    def set_data(self, points, marks):
        self.points = points or []
        self.marks = marks or []
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QBrush(QColor("#141A24")))
        p.setRenderHint(QPainter.Antialiasing)
        if len(self.points) < 2:
            p.setPen(QColor("#6E7683"))
            p.drawText(self.rect(), Qt.AlignCenter, "暂无当日分钟走势")
            return
        ys = [v for _, v in self.points]
        lo, hi = min(ys), max(ys)
        span = max(hi - lo, 1e-6)
        w, h = self.width() - 12, self.height() - 24
        def xy(i, y):
            return (6 + i * w / max(1, len(self.points) - 1),
                    18 + (hi - y) / span * h)
        p.setPen(QPen(QColor("#37474F"), 1))
        for k in range(4):
            y = 18 + k * h / 3
            p.drawLine(6, int(y), 6 + w, int(y))
        p.setPen(QPen(QColor("#4FC3F7"), 2))
        for i in range(1, len(self.points)):
            x0, y0 = xy(i - 1, self.points[i - 1][1])
            x1, y1 = xy(i, self.points[i][1])
            p.drawLine(int(x0), int(y0), int(x1), int(y1))
        # 做T标记：按价格找最近分钟点
        for t, price, side in self.marks:
            idx = min(range(len(self.points)), key=lambda i: abs(self.points[i][1] - price))
            x, y = xy(idx, self.points[idx][1])
            col = QColor("#FF5252") if side == "BUY" else QColor("#26A69A")
            p.setBrush(QBrush(col))
            p.setPen(QPen(col))
            p.drawEllipse(int(x) - 4, int(y) - 4, 8, 8)
        p.setPen(QColor("#8A8F98"))
        p.drawText(6, 13, "高 %.3f  低 %.3f  ·  红=买入 / 绿=卖出" % (hi, lo))


class TPatrolTab(QWidget):
    def __init__(self, parent=None, show_refresh=True):
        super().__init__(parent)
        self.rows = []
        self.cur_code = ""
        self._show_refresh = show_refresh
        self._init_ui()
        # 2026-12-22：本地台账+分片读取，进入即显示；右上角「🔄 刷新」可重算。
        self.refresh()

    def _init_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)

        self.idx_labels = {}
        row = QHBoxLayout()
        for name, code in IDX:
            lab = QLabel("%s —" % name)
            lab.setStyleSheet("background:#141A24; border:1px solid #232B36; "
                              "border-radius:8px; padding:4px 12px; color:#E6EDF3;")
            lab.setMinimumWidth(150)
            row.addWidget(lab)
            self.idx_labels[code] = lab
        row.addStretch(1)
        v.addLayout(row)

        top = QHBoxLayout()
        self.status = QLabel("")
        top.addWidget(self.status, 1)
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        if self._show_refresh:
            top.addWidget(self.btn_refresh)
        v.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        self.summary = QTableWidget(0, 8)
        self.summary.setStyleSheet(
            "QTableWidget{background:#0F141B;color:#E6EDF3;gridline-color:#232B36;}"
            "QTableWidget::item:selected{background:#1E3A5F;color:#FFFFFF;}"
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:1px solid #232B36;}")
        self.summary.setHorizontalHeaderLabels(
            ["代码", "名称", "T信号", "已配对", "胜率%", "累计盈亏", "今日盈亏", "最近T时间"])
        self.summary.horizontalHeader().setSectionResizeMode(3, 1)
        self.summary.setEditTriggers(QTableWidget.NoEditTriggers)
        self.summary.setSelectionBehavior(QTableWidget.SelectRows)
        self.summary.itemClicked.connect(self._select)
        split.addWidget(self.summary)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.trend = _TrendWidget()
        rv.addWidget(self.trend, 1)
        self.detail = QTableWidget(0, 7)
        self.detail.setHorizontalHeaderLabels(
            ["时间", "方向", "价格", "数量", "目标价/配对价", "盈亏", "状态"])
        self.detail.setStyleSheet(
            "QTableWidget{background:#0F141B;color:#E6EDF3;gridline-color:#232B36;}"
            "QTableWidget::item:selected{background:#1E3A5F;color:#FFFFFF;}"
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:1px solid #232B36;}")

        self.detail.setEditTriggers(QTableWidget.NoEditTriggers)
        rv.addWidget(self.detail, 1)
        split.addWidget(right)
        split.setSizes([520, 520])
        v.addWidget(split, 1)

    def showEvent(self, e):
        super().showEvent(e)
        # 本地台账+分片读取，切换进入即刷新显示。
        try:
            self.refresh()
        except Exception:  # noqa: BLE001
            pass

    def hideEvent(self, e):
        super().hideEvent(e)

    def _index_cards(self):
        try:
            from kline.kline_store import load_store_for
            store = load_store_for([c for _, c in IDX], bars=30)
        except Exception:
            store = {}
        for name, code in IDX:
            snaps = (store.get(code) or {}).get("snaps") or []
            if len(snaps) < 2:
                continue
            cur = float(snaps[-1].get("close") or 0)
            prev = float(snaps[-2].get("close") or 0)
            chg = (cur / prev - 1) * 100 if prev else 0
            self.idx_labels[code].setText("%s %.2f  %+.2f%%" % (name, cur, chg))
            self.idx_labels[code].setStyleSheet(
                "background:#141A24; border:1px solid #232B36; border-radius:8px; "
                "padding:4px 12px; color:%s;" % ("#FF5252" if chg >= 0 else "#26A69A"))

    def refresh(self):
        self._index_cards()
        base = os.path.join(_ROOT, "data", "apk_picks")
        signals = _load_rows(os.path.join(base, "t_recs.jsonl"))
        trades = _load_rows(os.path.join(base, "t_trades.jsonl"))
        orders = [o for o in _load_rows(os.path.join(_ROOT, "data", "qmt_bridge",
                                                    "orders_history.jsonl"))]
        agg = {}
        today = time.strftime("%Y-%m-%d")

        def _norm_c(raw):
            """统一 sh/sz/bj + 6 位（信号=sh600246、委托=000593.SZ 原口径不一致）"""
            s = str(raw or "").strip().lower()
            d = "".join(ch for ch in s if ch.isdigit())[-6:]
            if len(d) != 6:
                return ""
            if s.startswith("sh") or s.endswith(".sh"):
                return "sh" + d
            if s.startswith("sz") or s.endswith(".sz"):
                return "sz" + d
            if s.startswith("bj") or s.endswith(".bj"):
                return "bj" + d
            return ("sh" if d[0] in "569" else ("bj" if d[0] in "48" else "sz")) + d

        for r in signals:
            code = _norm_c(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
            if not code:
                continue
            d = agg.setdefault(code, {"code": code, "name": r.get("stock_name") or r.get("name") or "",
                                      "signals": 0, "closed": 0, "win": 0, "profit": 0.0,
                                      "today": 0.0, "last": "", "records": []})
            d["signals"] += 1
            _td = str(r.get("trade_date") or r.get("ts") or "")[:19]
            d["last"] = max(d["last"], _td)
            # 2026-12-23：信号也要进明细（原来只统计 t_trades，导致除万通发展外点开全是空）
            d["records"].append({
                "trade_date": _td,
                "trade_type": str(r.get("signal_type") or r.get("trade_type") or "SIGNAL"),
                "price": r.get("suggested_price") or r.get("price"),
                "quantity": r.get("quantity"),
                "paired_price": r.get("target_price"),
                "profit": 0.0,
                "status": str(r.get("status") or "SIGNAL"),
                "_kind": "signal",
            })
        for r in orders:
            code = _norm_c(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
            if not code:
                continue
            d = agg.setdefault(code, {"code": code, "name": r.get("stock_name") or r.get("name") or "",
                                      "signals": 0, "closed": 0, "win": 0, "profit": 0.0,
                                      "today": 0.0, "last": "", "records": []})
            d["signals"] += 1
            _td = str(r.get("trade_date") or r.get("ts") or "")[:19]
            d["last"] = max(d["last"], _td)
            d["records"].append({
                "trade_date": _td,
                "trade_type": str(r.get("side") or r.get("trade_type") or "ORDER").upper(),
                "price": r.get("price"),
                "quantity": r.get("qty") or r.get("quantity"),
                "paired_price": "",
                "profit": 0.0,
                "status": ("ORDER:" + str(r.get("source") or r.get("reason") or ""))[:36],
                "_kind": "order",
            })
        for r in trades:
            code = _norm_c(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
            if not code:
                continue
            d = agg.setdefault(code, {"code": code, "name": r.get("stock_name") or "",
                                      "signals": 0, "closed": 0, "win": 0, "profit": 0.0,
                                      "today": 0.0, "last": "", "records": []})
            pf = float(r.get("profit") or 0)
            d["closed"] += 1
            d["win"] += 1 if pf > 0 else 0
            d["profit"] += pf
            if str(r.get("trade_date") or "")[:10] == today:
                d["today"] += pf
            d["last"] = max(d["last"], str(r.get("trade_date") or "")[:19])
            rec = dict(r)
            rec["_kind"] = "trade"
            d["records"].append(rec)
        self.rows = sorted(agg.values(), key=lambda x: (-x["closed"], -x["signals"]))
        # 落盘供回测/统计消费
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "indices": [{"name": n, "code": c} for n, c in IDX],
                       "rows": [{k: v for k, v in r.items() if k != "records"} for r in self.rows]},
                      f, ensure_ascii=False, indent=1)
        self._fill()

    def _fill(self):
        self.summary.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            vals = [r["code"][-6:],
                    resolve_name(r["code"], fallback=r["name"]),
                    r["signals"], r["closed"],
                    ("%.0f%%" % (r["win"] / r["closed"] * 100)) if r["closed"] else (
                        "待配对" if r["records"] else "—"),
                    "%+.2f" % r["profit"], "%+.2f" % r["today"], r["last"][:16]]
            for c, x in enumerate(vals):
                it = QTableWidgetItem(str(x))
                it.setTextAlignment(Qt.AlignCenter)
                if c in (5, 6):
                    try:
                        f = float(str(x))
                        it.setForeground(QColor("#FF6B6B" if f > 0 else ("#4CD97B" if f < 0 else "#E6EDF3")))
                    except ValueError:
                        pass
                self.summary.setItem(i, c, it)
        self.status.setText("做T巡诊 %d 只（信号 %d｜已配对 %d）｜统计 %s"
                            % (len(self.rows), sum(r["signals"] for r in self.rows),
                               sum(r["closed"] for r in self.rows), OUT))
        if self.rows and not self.cur_code:
            self._select(self.summary.item(0, 0))

    def _select(self, item):
        if item is None or item.row() >= len(self.rows):
            return
        r = self.rows[item.row()]
        self.cur_code = r["code"]
        recs = sorted(r["records"], key=lambda x: str(x.get("trade_date") or ""), reverse=True)
        self.detail.setRowCount(len(recs))
        for i, x in enumerate(recs):
            vals = [str(x.get("trade_date") or "")[:16].replace("T", " "),
                    str(x.get("trade_type") or ""), x.get("price"),
                    x.get("quantity"), x.get("paired_price"),
                    "%+.2f" % float(x.get("profit") or 0), str(x.get("status") or "")]
            for c, val in enumerate(vals):
                self.detail.setItem(i, c, QTableWidgetItem(str(val)))
        self._draw_trend(r["code"], r["records"])

    def _draw_trend(self, code, records):
        points, marks = [], []
        try:
            from kline.kline_store import load_store_for
            store = load_store_for([code], bars=400)
            snaps = (store.get(code) or {}).get("snaps") or []
            points = [(str(b.get("date") or "")[5:], float(b.get("close") or 0))
                      for b in snaps[-60:] if b.get("close")]
            day = str(snaps[-1].get("date") or "")[:10] if snaps else ""
            d8 = day.replace("-", "")
            mfile = os.path.join(_ROOT, "data", "qmt_bridge", "minute_export.json")
            hist = os.path.join(_ROOT, "data", "minute_history", d8 + ".json")
            for p in (hist, mfile):
                doc = _jload(p)
                if not doc:
                    continue
                bars = ((doc.get("bars") or {}).get(code) or [])
                if bars:
                    points = []
                    for b in bars:
                        t = str(b.get("t") or "")
                        points.append((t[8:10] + ":" + t[10:12], float(b.get("c") or 0)))
                    break
        except Exception:  # noqa: BLE001
            pass
        for r in records or []:
            px = float(r.get("price") or 0)
            if px > 0:
                marks.append((str(r.get("trade_date") or "")[11:16], px,
                              "BUY" if "BUY" in str(r.get("trade_type") or "").upper() else "SELL"))
        self.trend.set_data(points, marks)
