# -*- coding: utf-8 -*-
"""股池（备选池）埋伏巡诊（2026-12-11，exe 新增）

补齐 exe 对 APK「股池 → 备选池 → 埋伏」的巡诊统计 UI。本页只做展示：

  ① 读 `data/picks/resonance_ambush.json`（PC 每轮 publish 产出，算法
     `smalltools/resonance/resonance_ambush.py`，与 APK `ResonanceAmbushKit` 同口径：
     近5日 ≥3 买共振、买日后无 ≥2 卖共振、趋势闸、共振有效性过滤）；
  ② 逐只补 D+1~D+5（信号日收盘为基准，取 kline_store），给「高/低 + 后5最高/最低 + 结论」；
  ③ 汇总最高价胜率 / ≥1% / ≥3% / ≥5% / 均最高 / 均最低 / 期末收盘；
  ④ 观察区（自选/持仓里无 ≥3 买共振的票 + 原因）单独一张表；
  ⑤ 「重算全池」= 后台跑 `resonance_ambush.scan_and_save()`（与守护同一份算法）。

不重写任何算法；巡诊字段只读日线，落地口径与 APK 埋伏表一致。
"""
from __future__ import annotations

import json
import os
import sys

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ui.gui import py_runner
from ui.gui.gui_kit import DARK, table
from util.code_name import resolve_name  # 2026-12-13 统一补名

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

_HEAD = ["#", "信号日", "名称", "代码", "现价", "信号价", "信号日涨幅%", "共振", "趋势", "六维/D", "强势",
         "D+1", "D+2", "D+3", "D+4", "D+5", "后5最高%", "后5最低%", "收盘%", "结论"]
_W = [28, 74, 86, 72, 60, 64, 74, 40, 112, 56, 44, 88, 88, 88, 88, 88, 76, 76, 70, 72]
_HEAD_WATCH = ["名称", "代码", "现价", "当日涨幅%", "说明"]
_W_WATCH = [90, 74, 64, 84, 320]


def _data_dir():
    d = ""
    try:
        d = py_runner.data_dir()
    except Exception:  # noqa: BLE001
        d = ""
    if d and os.path.isdir(d):
        return d
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _pct(v, nd=1):
    return "—" if v is None else ("%+.*f%%" % (nd, v))


class _ScanWorker(QThread):
    """后台跑全池共振埋伏扫描（与守护同算法）。"""

    done = pyqtSignal(object)
    fail = pyqtSignal(str)

    def run(self):
        try:
            from resonance import resonance_ambush as RA
            res = RA.scan_and_save(quiet=True) or {}
            if not res:
                raise RuntimeError("扫描未返回结果（详见控制台/日志）")
            self.done.emit(res)
        except Exception as e:  # noqa: BLE001
            self.fail.emit("%s: %s" % (type(e).__name__, e))


class AmbushPatrolTab(QWidget):
    """股池（备选池）埋伏巡诊。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._build_ui()
        # 2026-12-22：本地台账 JSON + 分片读取，进入即显示；右上角「🔄 刷新巡诊」可重读。
        self.reload()

    # ── UI ──────────────────────────────────────────────────────────
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("🧲 股池（备选池）埋伏巡诊 · D+1~D+5")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FF8A50;")
        top.addWidget(title)
        self.meta = QLabel("")
        self.meta.setStyleSheet("color:#8A8F98; font-size:15px;")
        top.addWidget(self.meta)
        top.addStretch(1)
        self.btn_scan = QPushButton("重算全池")
        self.btn_scan.setMaximumHeight(26)
        self.btn_scan.setToolTip("后台跑 smalltools/resonance/resonance_ambush.py（全池 800+ 只，约 3~8 分钟）")
        self.btn_scan.clicked.connect(self.rescan)
        top.addWidget(self.btn_scan)
        self.btn_refresh = QPushButton("🔄 刷新巡诊")
        self.btn_refresh.setMaximumHeight(26)
        self.btn_refresh.clicked.connect(self.reload)
        top.addWidget(self.btn_refresh)
        lay.addLayout(top)

        self.sum = QLabel("读取中…")
        self.sum.setWordWrap(True)
        self.sum.setStyleSheet("color:#FFD54F; font-size:15px; background:#141A24; padding:5px;")
        lay.addWidget(self.sum)

        self.status = QLabel("")
        self.status.setStyleSheet("color:#8A8F98; font-size:15px;")
        lay.addWidget(self.status)

        self.main_host, self.main = table(_HEAD, _W, DARK)
        # 2026-12-27：序号列固定窄宽，其余列改为可拖动分隔线（gui_kit 默认 ResizeToContents 会忽略 setColumnWidth）
        _hh = self.main.horizontalHeader()
        _hh.setSectionResizeMode(0, QHeaderView.Fixed)
        for _i in range(1, len(_HEAD)):
            _hh.setSectionResizeMode(_i, QHeaderView.Interactive)
        self.main.setColumnWidth(0, 28)
        lay.addWidget(self.main_host, 4)

        self.watch_title = QLabel("👀 观察区")
        self.watch_title.setStyleSheet("color:#90A4AE; font-size:15px;")
        lay.addWidget(self.watch_title)
        self.watch_host, self.watch = table(_HEAD_WATCH, _W_WATCH, DARK)
        lay.addWidget(self.watch_host, 2)

        self.note = QLabel(
            "口径（与 APK 股池埋伏一致）：近 5 日出现卖=0 且 买-卖≥3 的共振买、买日及之后无 ≥2 卖共振、"
            "趋势闸通过、共振历史有效性通过；信号价=信号日收盘；D+k=之后第 k 根日线高/低，"
            "后续不足 5 根时只填有数据的档（期末收盘=最后一根）。"
            "结论阈值：最高≥5% 达标 / ≥1% 尚可 / 否则未保本。"
            "PC 侧为全池（kline_store 800+ 只）扫描，APK 备选池只扫本机池范围，命中名单可能更少。")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#6E7683; font-size:15px;")
        lay.addWidget(self.note)

    # ── 数据 ────────────────────────────────────────────────────────
    def reload(self):
        p = os.path.join(_data_dir(), "picks", "resonance_ambush.json")
        if not os.path.isfile(p):
            self.meta.setText("未找到 %s" % p)
            self.sum.setText("🕘 暂无埋伏名单：点「重算全池」生成（守护每轮也会自动刷新）")
            self._render_main([])
            self._render_watch([])
            return
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f) or {}
        except Exception as e:  # noqa: BLE001
            self.sum.setText("读取失败：%s" % e)
            return
        groups = list(doc.get("groups") or [])
        self.meta.setText("更新 %s · 扫描 %s 只 · 命中 %s 只 · %s 个交易日"
                          % (doc.get("updated") or "—", doc.get("scanned") or "—",
                             doc.get("hit_count") or 0, len(groups)))
        groups_out, dn_all, rows_n = self._collect(groups)
        self._render_main(groups_out)
        self.sum.setText(self._sum_text(dn_all, rows_n, doc))
        watch_rows = self._collect_watch(doc.get("watching") or [])
        self.watch_title.setText("👀 观察区（自选/持仓，近 5 日无 ≥3 买共振，%d 只）" % len(watch_rows))
        self._render_watch(watch_rows)
        self.status.setText("数据源 %s；重算请点「重算全池」" % p)

    def _collect(self, groups):
        from review import patrol_fwd as PF
        # 2026-12-13：按票分片读取（原 PF.load_store() 为几只票解析 400MB 全库，
        # 实测点开「巡诊」内存 +807MB、卡 20 秒）。只取这批命中票的日线。
        codes = [h.get("code") for g in groups for h in (g.get("hits") or [])]
        store = PF.load_store_for_codes(codes)
        out, dn_all, n = [], [], 0
        for g in groups:
            rows = []
            for h in g.get("hits") or []:
                snaps = PF.snaps_of(store, h.get("code"))
                dn = PF.dn_range(snaps, h.get("signal_date"))
                dn_all.append(dn)
                n += 1
                last = _f(snaps[-1].get("close")) if snaps else _f(h.get("price"))
                tags = []
                if h.get("d_type"):
                    tags.append("D型")
                if h.get("six_ok"):
                    tags.append("六维")
                rows.append({
                    "name": resolve_name(h.get("code"), fallback=h.get("name")), "code": str(h.get("code") or "")[-6:],
                    "price": last, "sig_price": (dn or {}).get("base"),
                    "gain": h.get("signal_gain_pct"), "buy": int(h.get("buy_count") or 0),
                    "trend": h.get("trend_label") or "—", "six": "/".join(tags) or "—",
                    "strong": "🔥" if h.get("strong") else "—",
                    "days": (dn or {}).get("days") or [],
                    "max_hi": (dn or {}).get("max_hi%"), "min_lo": (dn or {}).get("min_lo%"),
                    "close": (dn or {}).get("close%"),
                    "verdict": PF.verdict((dn or {}).get("max_hi%")),
                })
            out.append({"date": g.get("date") or "", "count": len(rows), "rows": rows})
        return out, dn_all, n

    def _collect_watch(self, watching):
        from review import patrol_fwd as PF
        # 2026-12-13：同上，按票分片（原 PF.load_store() 全量 400MB）
        store = PF.load_store_for_codes([w.get("code") for w in watching])
        rows = []
        for w in watching:
            snaps = PF.snaps_of(store, w.get("code"))
            price = _f(snaps[-1].get("close")) if snaps else _f(w.get("price"))
            gain = None
            if len(snaps) >= 2 and _f(snaps[-2].get("close")) > 0:
                gain = round((price / _f(snaps[-2].get("close")) - 1.0) * 100, 2)
            rows.append([resolve_name(w.get("code"), fallback=w.get("name")), str(w.get("code") or "")[-6:],
                         ("%.2f" % price) if price else "—", _pct(gain),
                         (w.get("bench") or "").replace("本机无日线·可补数", "本机无日线（下拉可补）")])
        return rows

    def _sum_text(self, dn_all, n, doc):
        try:
            from review import patrol_fwd as PF
            s = PF.summarize(dn_all)
        except Exception:  # noqa: BLE001
            return "📊 巡诊汇总：计算失败"
        if not s.get("n"):
            return "📊 命中 %d 只：暂无后续 K 线（信号日要等 D+1 收盘后才有巡诊结果）" % n
        return ("📊 命中 %d 只（有后续 %d 只 · 满5日 %d 只）：最高价胜率 %.0f%%｜≥1%% %.0f%%｜≥3%% %.0f%%｜"
                "≥5%% %.0f%%｜均最高 %s｜均最低 %s｜期末收盘 %.0f%% / %s｜最低≤-3%% %s"
                % (n, s["n"], s.get("full5") or 0, s.get("high_win%") or 0, s.get("ge1%") or 0,
                   s.get("ge3%") or 0, s.get("ge5%") or 0, _pct(s.get("high_avg%"), 2),
                   _pct(s.get("low_avg%"), 2), s.get("close_win%") or 0,
                   _pct(s.get("close_avg%"), 2),
                   ("%.0f%%" % s["lo_le3%"]) if s.get("lo_le3%") is not None else "—"))

    def _render_main(self, groups):
        self.main.clearSpans()
        total = sum(1 + len(g["rows"]) for g in groups)
        self.main.setRowCount(total)
        r = 0
        idx = 0
        for g in groups:
            sep = QTableWidgetItem("📅 %s · %d 只（≥3 买共振 / 无卖共振）" % (g["date"] or "—", g["count"]))
            sep.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            sep.setForeground(QColor(DARK.accent))
            sep.setBackground(QColor("#1C2A3A"))
            self.main.setItem(r, 0, sep)
            self.main.setSpan(r, 0, 1, len(_HEAD))
            r += 1
            for row in g["rows"]:
                idx += 1
                vals = [
                    str(idx), (g.get("date") or "")[-5:], row["name"], row["code"],
                    ("%.2f" % row["price"]) if row["price"] else "—",
                    ("%.2f" % row["sig_price"]) if row["sig_price"] else "—",
                    _pct(row["gain"], 2), str(row["buy"]), row["trend"], row["six"], row["strong"],
                ]
                days = row.get("days") or []
                for k in range(5):
                    day = days[k] if k < len(days) else None
                    if not day or day.get("hi%") is None:
                        vals.append("—")
                    else:
                        vals.append("高%s 低%s" % (_pct(day.get("hi%")), _pct(day.get("lo%"))))
                vals.append(_pct(row.get("max_hi")))
                vals.append(_pct(row.get("min_lo")))
                vals.append(_pct(row.get("close")))
                vals.append(row["verdict"])
                for ci, val in enumerate(vals):
                    it = QTableWidgetItem(str(val))
                    it.setTextAlignment(Qt.AlignCenter)
                    if ci in (11, 12, 13, 14, 15):
                        if str(val) != "—":
                            try:
                                hi = float(str(val).split("高")[1].split("%")[0].replace("+", ""))
                                it.setForeground(QColor(DARK.up if hi >= 5 else
                                                        DARK.warn if hi >= 1 else DARK.subText))
                            except Exception:  # noqa: BLE001
                                it.setForeground(QColor(DARK.tip))
                    elif ci == 19:
                        lab = str(val)
                        it.setForeground(QColor(DARK.ok if lab == "达标" else
                                                DARK.warn if lab == "尚可" else
                                                DARK.bad if lab == "未保本" else DARK.tip))
                    elif ci in (16, 17, 18) and str(val) != "—":
                        it.setForeground(QColor(DARK.up if str(val).startswith("+") else DARK.down))
                    elif ci == 7 and str(val) not in ("0", "—"):
                        it.setForeground(QColor(DARK.warn if int(row["buy"]) >= 3 else DARK.subText))
                    elif ci == 10 and str(val) == "🔥":
                        it.setForeground(QColor(DARK.up))
                    self.main.setItem(r, ci, it)
                r += 1
        for i, w in enumerate(_W):
            self.main.setColumnWidth(i, w)
        self.main.resizeRowsToContents()

    def _render_watch(self, rows):
        self.watch.setRowCount(len(rows))
        for r, vals in enumerate(rows):
            for ci, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                it.setTextAlignment(Qt.AlignCenter if ci < 4 else Qt.AlignLeft | Qt.AlignVCenter)
                if ci == 3 and str(val) != "—":
                    it.setForeground(QColor(DARK.up if str(val).startswith("+") else DARK.down))
                if ci == 4:
                    it.setForeground(QColor(DARK.subText))
                self.watch.setItem(r, ci, it)
        for i, w in enumerate(_W_WATCH):
            self.watch.setColumnWidth(i, w)
        self.watch.resizeRowsToContents()
        self.watch_host.setVisible(bool(rows))

    # ── 全池重算 ─────────────────────────────────────────────────────
    def rescan(self):
        if self._worker is not None and self._worker.isRunning():
            self.status.setText("已有全池扫描在跑，等它结束")
            return
        self.btn_scan.setEnabled(False)
        self.status.setText("正在扫描全池（800+ 只，约 3~8 分钟，完成后自动刷新）…")
        w = _ScanWorker(self)
        w.done.connect(self._on_scan_done)
        w.fail.connect(self._on_scan_fail)
        self._worker = w
        w.start()

    def _on_scan_done(self, res):
        self.btn_scan.setEnabled(True)
        self.reload()
        self.status.setText("全池扫描完成：扫描 %s 只 · 命中 %s 只"
                            % (res.get("scanned") or "—", res.get("hit_count") or 0))

    def _on_scan_fail(self, msg):
        self.btn_scan.setEnabled(True)
        self.status.setText("全池扫描失败：%s" % msg)
