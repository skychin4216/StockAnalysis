# -*- coding: utf-8 -*-
"""做T巡诊（2026-12-18 用户新增，2026-12-25 升级）。

把「做T」与「巡诊」结合，专门服务反复做T的票：
  · 顶部四大指数卡：上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001
  · 左侧每只票：做T信号数、已配对笔数、胜率、盈亏（统计做T盈亏数额）、最近T时间
    （复选框支持勾选一只或多只 → 「🗑 清空选中」；先备份再删）
  · 右侧：日期按钮条 + 走势/分时时间轴 + 做T时刻/价格明细（明细也可勾选单条清除）
    · 全览图按**日期**定位买卖点（旧实现按价格找最近点，导致买点被画在波峰）
    · 点击具体日期 → 切当天分时时间轴，标出当天做T时刻在图上的位置
    · 非当日T也统计：按时间顺序用相邻反向买卖点配对，算盈亏并标「PAIRED(非当日)」
  · 统计落盘 data/stats/t_patrol.json（单一事实源：apk_picks/t_recs.jsonl + t_trades.jsonl + QMT 委托）

exe 单独页；APK 对应页后续镜像（本轮先落 PC 口径）。
"""
import json
import os
import sys
import time

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel,
                             QMenu, QMessageBox, QPushButton, QSplitter,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

HERE = os.path.dirname(os.path.abspath(__file__))
from ui.gui import py_runner  # noqa: E402

# 冻结 exe 内 __file__ 指向 _MEI，必须用 py_runner.repo_root() 定位仓库
ROOT = py_runner.repo_root() or os.environ.get("STOCKANALYSIS_ROOT", "") or \
    os.path.normpath(os.path.join(HERE, "..", "..", ".."))
SMALL = os.path.join(ROOT, "smalltools")
for path_item in (SMALL, ROOT):
    if path_item and path_item not in sys.path:
        sys.path.insert(0, path_item)

from util.code_name import resolve_name  # noqa: E402

IDX = [("上证", "sh000001"), ("科创50", "sh000688"),
       ("创业板", "sz399006"), ("深证成指", "sz399001")]
OUT = os.path.join(ROOT, "data", "stats", "t_patrol.json")
BASE = os.path.join(ROOT, "data", "apk_picks")
LEDGERS = [os.path.join(BASE, "t_recs.jsonl"),
           os.path.join(BASE, "t_trades.jsonl"),
           os.path.join(ROOT, "data", "qmt_bridge", "orders_history.jsonl")]


def jload(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def load_rows(path):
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


def norm_code(raw):
    """统一 sh/sz/bj + 6 位（信号=sh600246、委托=000593.SZ 原口径不一致）。"""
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


class TrendWidget(QWidget):
    """走势/分时时间轴 + 做T买卖点标记（QPainter，不引入 matplotlib）。

    2026-12-25：
      · overview 模式按**日期**定位买卖点（不再按价格找最近点误画在波峰）；
      · day 模式按**时间**定位当天做T时刻；点击图上的日期/时间轴发出 date_clicked。
    """
    date_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = []
        self.marks = []
        self.labels = []
        self.mode = "overview"
        self.day = ""
        self.setMinimumHeight(170)
        self.setAutoFillBackground(True)
        self.setCursor(Qt.PointingHandCursor)

    def set_data(self, points, marks, labels=None, mode="overview", day=""):
        self.points = points or []
        self.marks = marks or []
        self.labels = labels or [str(p[0]) for p in self.points]
        self.mode = mode
        self.day = day
        self.update()

    def mousePressEvent(self, ev):
        if self.points and len(self.labels) > 1:
            w = max(1, self.width() - 12)
            idx = int((ev.x() - 6) / w * (len(self.labels) - 1))
            idx = max(0, min(len(self.labels) - 1, idx))
            self.date_clicked.emit(str(self.labels[idx]))

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QBrush(QColor("#141A24")))
        p.setRenderHint(QPainter.Antialiasing)
        if len(self.points) < 2:
            p.setPen(QColor("#6E7683"))
            p.drawText(self.rect(), Qt.AlignCenter, "暂无走势数据")
            return
        ys = [v for _, v in self.points]
        lo, hi = min(ys), max(ys)
        span = max(hi - lo, 1e-6)
        w, h = self.width() - 12, self.height() - 42

        def xy(i, y):
            return (6 + i * w / max(1, len(self.points) - 1),
                    20 + (hi - y) / span * h)

        p.setPen(QPen(QColor("#37474F"), 1))
        for k in range(4):
            y = 20 + k * h / 3
            p.drawLine(6, int(y), 6 + w, int(y))
            p.setPen(QColor("#78909C"))
            p.drawText(6, int(y) - 2, "%.3f" % (hi - k * span / 3))
            p.setPen(QPen(QColor("#37474F"), 1))
        p.setPen(QPen(QColor("#4FC3F7"), 2))
        for i in range(1, len(self.points)):
            x0, y0 = xy(i - 1, self.points[i - 1][1])
            x1, y1 = xy(i, self.points[i][1])
            p.drawLine(int(x0), int(y0), int(x1), int(y1))
        # 时间轴刻度
        p.setPen(QColor("#8A8F98"))
        for frac, txt in ((0.0, self.labels[0]), (0.25, self.labels[len(self.labels) // 4]),
                          (0.5, self.labels[len(self.labels) // 2]),
                          (0.75, self.labels[len(self.labels) * 3 // 4]),
                          (1.0, self.labels[-1])):
            p.drawText(int(6 + frac * w) - 20, self.height() - 18, str(txt))
        # 做T标记：按日期（全览）或时刻（当天）定位；找不到对应日期/时刻就跳过，
        # 绝不按价格找最近点（那会把买点画在波峰上，见「西部矿业」误判）。
        for t, price, side, approx in self.marks:
            idx = -1
            if self.mode == "day":
                for i, lab in enumerate(self.labels):
                    if str(lab)[:5] == str(t)[:5]:
                        idx = i
                        break
            else:
                d5 = str(t)[5:10]
                for i, lab in enumerate(self.labels):
                    if str(lab)[:5] == d5:
                        idx = i
                        break
            if idx < 0 or idx >= len(self.points):
                continue
            x, y = xy(idx, self.points[idx][1])
            col = QColor("#FF5252") if side == "BUY" else QColor("#26A69A")
            p.setBrush(QBrush(col))
            p.setPen(QPen(col))
            p.drawEllipse(int(x) - 4, int(y) - 4, 8, 8)
            p.setPen(QColor("#E6EDF3"))
            tag = ("≈" if approx else "") + str(t)[-5:] + " %.3f" % price
            p.drawText(int(x) + 6, int(y) - 6, tag)
        title = ("%s 分时时间轴 · 红=买入/绿=卖点 · 无时刻信号不画点"
                 % self.day if self.mode == "day" else
                 "近60日走势 · 按日期定位买卖点 · 点击图上日期看当天时间轴")
        p.setPen(QColor("#8A8F98"))
        p.drawText(6, 13, title)


class TPatrolTab(QWidget):
    def __init__(self, parent=None, show_refresh=True):
        super().__init__(parent)
        self.rows = []
        self.cur_code = ""
        self.cur_day = ""
        self.cur_recs = []
        self.detail_records = []
        self.show_refresh_btn = show_refresh
        self.init_ui()
        # 2026-12-22：本地台账+分片读取，进入即显示；右上角「🔄 刷新」可重算。
        self.refresh()

    def init_ui(self):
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
        scope = QLabel("⚡ 针对 QMT 实盘持仓的做T委托/信号（不含 paper 模拟盘、工作台选股展示）")
        scope.setStyleSheet("color:#F48FB1;background:#141A24;border:1px solid #47243E;"
                            "border-radius:10px;padding:2px 9px;font-size:15px;")
        top.addWidget(scope)
        self.status = QLabel("")
        top.addWidget(self.status, 1)
        self.btn_clear = QPushButton("🗑 清空选中")
        self.btn_clear.clicked.connect(self.clear_selected)
        top.addWidget(self.btn_clear)
        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        if self.show_refresh_btn:
            top.addWidget(self.btn_refresh)
        v.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        self.summary = QTableWidget(0, 8)
        self.summary.setStyleSheet(
            "QTableWidget{background:#0F141B;color:#E6EDF3;gridline-color:#232B36;}"
            "QTableWidget::item:selected{background:#1E3A5F;color:#FFFFFF;}"
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:1px solid #232B36;}")
        self.summary.setHorizontalHeaderLabels(
            ["选", "代码", "名称", "T信号", "已配对", "胜率%", "盈亏", "最近T时间"])
        self.summary.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.summary.setEditTriggers(QTableWidget.NoEditTriggers)
        self.summary.setSelectionBehavior(QTableWidget.SelectRows)
        self.summary.itemClicked.connect(self.select_row)
        # 2026-12-31：右键空白/行弹「清空选中 / 刷新」；右键某行再弹「选股自动单 / 做T参数」
        for tbl in (self.summary, getattr(self, "detail", None)):
            if tbl is not None:
                tbl.setContextMenuPolicy(Qt.CustomContextMenu)
                tbl.customContextMenuRequested.connect(
                    lambda pos, t=tbl: self._on_context_menu(t, pos))
        split.addWidget(self.summary)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)

        day_row = QHBoxLayout()
        self.btn_all = QPushButton("📅 全览")
        self.btn_all.clicked.connect(lambda: self.show_day(""))
        day_row.addWidget(self.btn_all)
        self.date_host = QHBoxLayout()
        day_row.addLayout(self.date_host, 1)
        rv.addLayout(day_row)

        self.trend = TrendWidget()
        self.trend.date_clicked.connect(self.on_date_clicked)
        rv.addWidget(self.trend, 1)
        self.detail = QTableWidget(0, 8)
        self.detail.setHorizontalHeaderLabels(
            ["选", "时间", "方向", "价格", "数量", "配对价", "盈亏", "状态"])
        self.detail.setStyleSheet(
            "QTableWidget{background:#0F141B;color:#E6EDF3;gridline-color:#232B36;}"
            "QTableWidget::item:selected{background:#1E3A5F;color:#FFFFFF;}"
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:1px solid #232B36;}")
        self.detail.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.detail.setEditTriggers(QTableWidget.NoEditTriggers)
        self.detail.setContextMenuPolicy(Qt.CustomContextMenu)
        self.detail.customContextMenuRequested.connect(
            lambda pos: self._on_context_menu(self.detail, pos))
        rv.addWidget(self.detail, 1)
        split.addWidget(right)
        split.setSizes([520, 520])
        v.addWidget(split, 1)

    def showEvent(self, e):
        super().showEvent(e)
        try:
            self.refresh()
        except Exception:  # noqa: BLE001
            pass

    def hideEvent(self, e):
        super().hideEvent(e)

    def index_cards(self):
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

    @staticmethod
    def pair_records(records):
        """按时间顺序把反向买卖点配对（含非当日T），计算盈亏。

        2026-12-26 回测修复（smalltools/bt/t_patrol_bt.py，t_recs n=85）：
          · 同一天反向信号优先配（真实日内 T），避免旧 FIFO 把多月前旧买单配到后来卖单；
          · 其余取时间最近的未配对反向信号（LIFO），不再 FIFO 先开先配虚增亏损。
          · t_recs 口径：旧 FIFO 20 对 +1138.79 元（胜15）→ 同日后 LIFO +1620.35 元（胜16，+481.56）。
        """
        events = []
        for r in sorted(records, key=lambda x: str(x.get("trade_date") or "")):
            t = str(r.get("trade_type") or r.get("signal_type") or "").upper()
            side = "BUY" if ("BUY" in t or "买" in t) else (
                "SELL" if ("SELL" in t or "卖" in t) else "")
            px = float(r.get("price") or r.get("suggested_price") or 0)
            if not side or px <= 0:
                continue
            qty = int(float(r.get("quantity") or 100))
            events.append({"rec": r, "side": side, "px": px, "qty": qty,
                           "date": str(r.get("trade_date") or "")[:10]})
        opens = []
        pairs = []
        for ev in events:
            rec = ev["rec"]
            # t_trades 已结算的 CLOSED 行不重复配对
            if (str(rec.get("status") or "").upper() == "CLOSED"
                    and float(rec.get("profit") or 0) != 0):
                continue
            opposite = [x for x in opens if x["side"] != ev["side"]]
            if opposite:
                same_day = [x for x in opposite if x["date"] == ev["date"]]
                prior = same_day[-1] if same_day else opposite[-1]
                opens.remove(prior)
                buy = prior if prior["side"] == "BUY" else ev
                sell = ev if prior["side"] == "BUY" else prior
                qty = min(buy["qty"], sell["qty"])
                pf = (sell["px"] - buy["px"]) * qty
                pct = (sell["px"] / buy["px"] - 1) * 100 if buy["px"] else 0
                same_day = prior["date"] == ev["date"]
                status = "PAIRED(当日)" if same_day else "PAIRED(非当日)"
                pairs.append({"buy": prior, "sell": ev, "profit": pf, "pct": pct,
                              "qty": qty, "same_day": same_day, "date": ev["date"]})
                prior["rec"]["paired_price"] = ev["px"]
                prior["rec"]["profit"] = pf
                prior["rec"]["status"] = status
                rec["paired_price"] = prior["px"]
                rec["profit"] = pf
                rec["status"] = status
            else:
                opens.append(ev)
        return pairs, opens

    def refresh(self):
        self.index_cards()
        signals = load_rows(os.path.join(BASE, "t_recs.jsonl"))
        trades = load_rows(os.path.join(BASE, "t_trades.jsonl"))
        orders = load_rows(os.path.join(ROOT, "data", "qmt_bridge", "orders_history.jsonl"))
        agg = {}
        today = time.strftime("%Y-%m-%d")

        for r in signals:
            code = norm_code(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
            if not code or code in [c for _, c in IDX] or "指数" in str(r.get("stock_name") or ""):
                continue
            # 2026-12-26：指数误标成 sz000001（平安银行）的 3600+ 价格不进入个股配对
            try:
                _px_raw = r.get("suggested_price") or r.get("price")
                if code == "sz000001" and _px_raw and float(_px_raw) > 100:
                    continue
            except (TypeError, ValueError):
                pass
            d = agg.setdefault(code, {"code": code, "name": r.get("stock_name") or r.get("name") or "",
                                      "signals": 0, "closed": 0, "win": 0, "profit": 0.0,
                                      "today": 0.0, "last": "", "records": []})
            td = str(r.get("trade_date") or r.get("ts") or "")[:19]
            d["last"] = max(d["last"], td)
            d["signals"] += 1
            d["records"].append({
                "trade_date": td,
                "trade_type": str(r.get("signal_type") or r.get("trade_type") or "SIGNAL"),
                "price": r.get("suggested_price") or r.get("price"),
                "quantity": r.get("quantity"),
                "paired_price": r.get("target_price"),
                "profit": 0.0,
                "status": str(r.get("status") or "SIGNAL"),
                "kind": "signal",
            })
        for r in orders:
            code = norm_code(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
            if not code or code in [c for _, c in IDX] or "指数" in str(r.get("stock_name") or ""):
                continue
            d = agg.setdefault(code, {"code": code, "name": r.get("stock_name") or r.get("name") or "",
                                      "signals": 0, "closed": 0, "win": 0, "profit": 0.0,
                                      "today": 0.0, "last": "", "records": []})
            td = str(r.get("trade_date") or r.get("ts") or "")[:19]
            d["last"] = max(d["last"], td)
            d["signals"] += 1
            d["records"].append({
                "trade_date": td,
                "trade_type": str(r.get("side") or r.get("trade_type") or "ORDER").upper(),
                "price": r.get("price"),
                "quantity": r.get("qty") or r.get("quantity"),
                "paired_price": "",
                "profit": 0.0,
                "status": ("ORDER:" + str(r.get("source") or r.get("reason") or ""))[:36],
                "kind": "order",
            })
        for r in trades:
            code = norm_code(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
            if not code or code in [c for _, c in IDX] or "指数" in str(r.get("stock_name") or ""):
                continue
            d = agg.setdefault(code, {"code": code, "name": r.get("stock_name") or "",
                                      "signals": 0, "closed": 0, "win": 0, "profit": 0.0,
                                      "today": 0.0, "last": "", "records": []})
            d["signals"] += 1
            pf = float(r.get("profit") or 0)
            d["last"] = max(d["last"], str(r.get("trade_date") or "")[:19])
            rec = dict(r)
            rec["kind"] = "trade"
            d["records"].append(rec)
        # 2026-12-25：相邻反向买卖点配对（含非当日T），汇总盈亏/胜率
        for d in agg.values():
            pairs, opens = self.pair_records(d["records"])
            d["pairs"] = pairs
            d["opens"] = len(opens)
            d["closed"] = len(pairs)
            d["win"] = sum(1 for x in pairs if x["profit"] > 0)
            d["profit"] = sum(x["profit"] for x in pairs)
            d["today"] = sum(x["profit"] for x in pairs if x["date"] == today)
        self.rows = sorted(agg.values(), key=lambda x: (-x["closed"], -x["signals"]))
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "indices": [{"name": n, "code": c} for n, c in IDX],
                       "rows": [{k: v for k, v in r.items()
                                 if k not in ("records", "pairs", "opens")} for r in self.rows]},
                      f, ensure_ascii=False, indent=1)
        self.fill_table()

    def fill_table(self):
        self.summary.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Unchecked)
            self.summary.setItem(i, 0, chk)
            vals = [r["code"][-6:],
                    resolve_name(r["code"], fallback=r["name"]),
                    r["signals"], r["closed"],
                    ("%.0f%%" % (r["win"] / r["closed"] * 100)) if r["closed"] else "待配对",
                    "%+.2f" % r["profit"], r["last"][:16]]
            for c, x in enumerate(vals, start=1):
                it = QTableWidgetItem(str(x))
                it.setTextAlignment(Qt.AlignCenter)
                if c in (6, 7):
                    try:
                        f = float(str(x))
                        it.setForeground(QColor("#FF6B6B" if f > 0 else ("#4CD97B" if f < 0 else "#E6EDF3")))
                    except ValueError:
                        pass
                self.summary.setItem(i, c, it)
        self.status.setText("做T巡诊 %d 只（信号 %d｜已配对 %d，含非当日T）｜统计 %s"
                            % (len(self.rows), sum(r["signals"] for r in self.rows),
                               sum(r["closed"] for r in self.rows), OUT))
        if self.rows and not self.cur_code:
            self.select_row(self.summary.item(0, 1))

    def select_row(self, item):
        if item is None or item.row() >= len(self.rows):
            return
        r = self.rows[item.row()]
        self.cur_code = r["code"]
        self.cur_day = ""
        self.cur_recs = r["records"]
        self.render_date_buttons()
        self.render_detail_and_chart()

    def render_date_buttons(self):
        while self.date_host.count():
            it = self.date_host.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        dates = sorted({str(x.get("trade_date") or "")[:10] for x in self.cur_recs
                        if str(x.get("trade_date") or "")[:10]}, reverse=True)
        for d in dates:
            b = QPushButton(d[5:])
            b.setCheckable(True)
            b.setChecked(d == self.cur_day)
            b.setStyleSheet("padding:2px 8px;" if d != self.cur_day else
                            "padding:2px 8px;background:#E65100;color:#FFFFFF;")
            b.clicked.connect(lambda _=False, day=d: self.show_day(day))
            self.date_host.addWidget(b)
        self.date_host.addStretch(1)

    def show_day(self, day):
        if not self.cur_code:
            return
        self.cur_day = day
        self.render_date_buttons()
        self.render_detail_and_chart()

    def on_date_clicked(self, label):
        """点击走势图上的日期/时间轴 → 切到对应日期的分时时间轴。"""
        lab = str(label or "")
        if self.cur_day and self.trend.mode == "day":
            return
        if len(lab) == 5 and "-" in lab:
            year = time.strftime("%Y")
            matches = [str(x.get("trade_date") or "")[:10] for x in self.cur_recs
                       if str(x.get("trade_date") or "")[5:10] == lab]
            if matches:
                self.show_day(max(matches))
            else:
                self.show_day("%s-%s" % (year, lab))
        elif ":" in lab:
            return

    def render_detail_and_chart(self):
        recs = [x for x in self.cur_recs
                if not self.cur_day or str(x.get("trade_date") or "")[:10] == self.cur_day]
        recs = sorted(recs, key=lambda x: str(x.get("trade_date") or ""), reverse=True)
        self.detail_records = recs
        self.detail.setRowCount(len(recs))
        for i, x in enumerate(recs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Unchecked)
            self.detail.setItem(i, 0, chk)
            vals = [str(x.get("trade_date") or "")[:16].replace("T", " "),
                    str(x.get("trade_type") or ""), x.get("price"),
                    x.get("quantity"), x.get("paired_price"),
                    "%+.2f" % float(x.get("profit") or 0), str(x.get("status") or "")]
            for c, val in enumerate(vals, start=1):
                self.detail.setItem(i, c, QTableWidgetItem(str(val)))
        self.draw_trend(self.cur_code, recs)

    def draw_trend(self, code, records):
        points, marks, labels = [], [], []
        mode = "day" if self.cur_day else "overview"
        try:
            from kline.kline_store import load_store_for
            store = load_store_for([code], bars=400)
            snaps = (store.get(code) or {}).get("snaps") or []
            points = [(str(b.get("date") or "")[5:], float(b.get("close") or 0))
                      for b in snaps[-60:] if b.get("close")]
            labels = [str(p[0]) for p in points]
            # 只有切到具体日期（day 模式）才读分钟线；全览始终用近60日日线，
            # 避免分钟线把 x 轴换成 HH:MM 后日期买卖点错位画到波峰。
            if mode == "day":
                day = self.cur_day or (str(snaps[-1].get("date") or "")[:10] if snaps else "")
                d8 = day.replace("-", "")
                mfile = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")
                hist = os.path.join(ROOT, "data", "minute_history", d8 + ".json")
                for p in (hist, mfile):
                    doc = jload(p)
                    if not doc:
                        continue
                    bars = ((doc.get("bars") or {}).get(code)
                            or (doc.get("bars") or {}).get(code[-6:]) or [])
                    if bars:
                        points = []
                        for b in bars:
                            t = str(b.get("t") or "")
                            points.append((t[8:10] + ":" + t[10:12], float(b.get("c") or 0)))
                        labels = [str(p[0]) for p in points]
                        break
        except Exception:  # noqa: BLE001
            pass
        for r in records or []:
            px = float(r.get("price") or 0)
            if px > 0:
                td = str(r.get("trade_date") or "")
                t = td[11:16] if mode == "day" else td[:16]
                side = "BUY" if "BUY" in str(r.get("trade_type") or "").upper() else "SELL"
                marks.append((t, px, side, len(td) < 16))
        self.trend.set_data(points, marks, labels=labels, mode=mode, day=self.cur_day)

    def _on_context_menu(self, tbl, pos):
        """右键空白→清空选中/刷新；右键某行→再附选股自动单 / 做T参数（同持仓表）。"""
        it = tbl.itemAt(pos)
        row = it.row() if it is not None else -1
        menu = QMenu(self)
        a_clear = menu.addAction("🗑 清空选中")
        a_del = None
        a_refresh = menu.addAction("🔄 刷新")
        a_order = a_tprof = None
        if row >= 0:
            a_del = menu.addAction("❌ 删除此行")
        if tbl is self.summary and row >= 0 and row < len(self.rows):
            a_order = menu.addAction("🎯 选股自动单（条件单）…")
            a_tprof = menu.addAction("⚙ 做T参数…")
        act = menu.exec_(tbl.viewport().mapToGlobal(pos))
        if act == a_del:
            self._delete_one(tbl, row)
        elif act == a_clear:
            # 右键行未勾选时，直接把该行纳入本次清空
            if row >= 0:
                if tbl is self.summary:
                    chk = self.summary.item(row, 0)
                    if chk is not None:
                        chk.setCheckState(Qt.Checked)
                else:
                    chk = self.detail.item(row, 0)
                    if chk is not None:
                        chk.setCheckState(Qt.Checked)
            self.clear_selected()
        elif act == a_refresh:
            self.refresh()
        elif act == a_order and row >= 0:
            try:
                from ui.gui.holdings_merged_tab import open_holding_auto_order_dialog
                c6 = str(self.rows[row].get("code") or "")[-6:]
                full = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
                open_holding_auto_order_dialog(self, full, str(self.rows[row].get("name") or ""))
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "打开失败", str(e)[:160])
        elif act == a_tprof and row >= 0:
            try:
                from ui.gui.holdings_merged_tab import open_t_profile_dialog
                open_t_profile_dialog(self, str(self.rows[row].get("code") or "")[-6:])
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "打开失败", str(e)[:160])

    def _delete_one(self, tbl, row):
        """右键「删除此行」：仅勾选/选中该行后走同一套备份+台账清除。"""
        for t in (self.summary, self.detail):
            for i in range(t.rowCount()):
                chk = t.item(i, 0)
                if chk is not None:
                    chk.setCheckState(Qt.Unchecked)
            t.clearSelection()
        target = tbl if row >= 0 and row < tbl.rowCount() else None
        if target is None:
            return
        chk = target.item(row, 0)
        if chk is not None:
            chk.setCheckState(Qt.Checked)
        target.selectRow(row)
        self.clear_selected()

    def clear_selected(self):
        """勾选或点选一只或多只（或明细单条）→ 备份后从台账清除。"""
        codes = set()
        for i in range(self.summary.rowCount()):
            it = self.summary.item(i, 0)
            sel_row = any(ix.row() == i for ix in self.summary.selectionModel().selectedRows())
            if (it is not None and it.checkState() == Qt.Checked) or sel_row:
                c = self.summary.item(i, 1)
                if c is not None:
                    codes.add(str(c.text())[-6:])
        detail_idx = [i for i in range(self.detail.rowCount())
                      if ((self.detail.item(i, 0) is not None
                           and self.detail.item(i, 0).checkState() == Qt.Checked)
                          or any(ix.row() == i for ix in self.detail.selectionModel().selectedRows()))]
        if not codes and not detail_idx:
            QMessageBox.information(self, "清空选中", "请先勾选或点选左侧股票/右侧明细行")
            return
        if QMessageBox.question(
                self, "清空选中", "确认从做T台账删除所选记录？删除前会自动备份。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        backup = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "codes": sorted(codes),
                  "detail_rows": [dict(self.detail_records[i]) for i in detail_idx if i < len(self.detail_records)],
                  "ledgers": {}}
        for path in LEDGERS:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    backup["ledgers"][os.path.basename(path)] = f.read()
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        bpath = os.path.join(ROOT, "data", "stats",
                             "t_patrol_clear_backup_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
        with open(bpath, "w", encoding="utf-8") as f:
            json.dump(backup, f, ensure_ascii=False, indent=1)
        key_rows = set()
        for i in detail_idx:
            if i < len(self.detail_records):
                r = self.detail_records[i]
                key_rows.add((norm_code(r.get("stock_code") or r.get("code")),
                              str(r.get("trade_date") or "")[:16],
                              str(r.get("price") or r.get("suggested_price") or "")))
        for path in LEDGERS:
            if not os.path.isfile(path):
                continue
            kept = []
            for ln in open(path, encoding="utf-8"):
                if not ln.strip():
                    continue
                try:
                    r = json.loads(ln)
                except ValueError:
                    kept.append(ln)
                    continue
                c = norm_code(r.get("stock_code") or r.get("qmt_code") or r.get("code"))
                pk = (c, str(r.get("trade_date") or r.get("ts") or "")[:16],
                      str(r.get("price") or r.get("suggested_price") or ""))
                if (c and c[-6:] in codes) or pk in key_rows:
                    continue
                kept.append(ln)
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(kept)
        self.status.setText("已清除并备份至 %s" % bpath)
        self.refresh()
