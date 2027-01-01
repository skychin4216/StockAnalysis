# -*- coding: utf-8 -*-
"""备选埋伏巡诊（2026-12-11 新增，2026-12-30 改名并对齐 APK 口径）

补齐 exe 对 APK「股池 → 备选池 → 埋伏」的巡诊统计 UI。本页只做展示：

  ① 读 `data/picks/resonance_ambush.json`（PC 每轮 publish 产出，算法
     `smalltools/resonance/resonance_ambush.py`，与 APK `ResonanceAmbushKit` 同口径：
     近5日 ≥3 买共振、买日后无 ≥2 卖共振、趋势闸、共振有效性过滤）；
  ② 逐只补 D+0~D+5 入选后最高涨跌%（与 paper / QMT / 竞价龙头巡诊统一列）与 APK 达标结论；
  ③ APK RadarLocalStats 同口径信号效益：最高价胜率 / 均 / 良好(≥2%) / 优秀(≥5%) / 收盘对照；
  ④ 观察区（自选/持仓里无 ≥3 买共振的票 + 原因）单独一张表；
  ⑤ 「重算全池」= 后台跑 `resonance_ambush.scan_and_save()`（与守护同一份算法）。

不重写任何算法；巡诊字段只读日线，落地口径与 APK 埋伏表一致。
"""
from __future__ import annotations

import json
import os
import sys
import time

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ui.gui import py_runner
from ui.gui import qmt_monitor_tab as _QMT
from ui.gui.gui_kit import DARK, table
from util.code_name import resolve_name  # 2026-12-13 统一补名

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

# 2026-12-30：改名「备选埋伏巡诊」，表格与 paper / QMT / 竞价龙头完全同一套公共列；
# 汇总行仍对齐 APK RadarLocalStats（最高价胜率/均值/良好≥2%/优秀≥5%/收盘对照）。
_HEAD = _QMT.PATROL_COMMON_HEAD
_W = [74, 72, 86, 92, 64, 48, 60, 76, 68, 52, 52, 80, 80, 80, 80, 80, 80, 66, 78]
FWD0 = len(_HEAD) - len(_QMT.PATROL_FWD_HEAD)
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
        title = QLabel("🧲 备选埋伏巡诊 · D+0~D+5（与 APK 同口径）")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FF8A50;")
        top.addWidget(title)
        self.meta = QLabel("")
        self.meta.setStyleSheet("color:#8A8F98; font-size:15px;")
        top.addWidget(self.meta)
        top.addStretch(1)
        from PyQt5.QtWidgets import QCheckBox
        from ui.gui.sort_item import enable_sort
        self.sort_cb = QCheckBox("排序（平铺）")
        self.sort_cb.setToolTip("勾选后取消日期分隔行并开启点表头数值排序（日期/执行主体/信号价/分析/强势/MACD/D型）")
        self.sort_cb.stateChanged.connect(self.reload)
        top.addWidget(self.sort_cb)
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
        # 2026-12-30：选股侧引用当日 3m 分时作只读脉冲参考（不改变选股打分）
        self.intraday_ref = QLabel("")
        self.intraday_ref.setWordWrap(True)
        self.intraday_ref.setStyleSheet("color:#93C5FD; font-size:15px;")
        lay.addWidget(self.intraday_ref)

        self.main_host, self.main = table(_HEAD, _W, DARK)
        # 2026-12-27：序号列固定窄宽，其余列改为可拖动分隔线（gui_kit 默认 ResizeToContents 会忽略 setColumnWidth）
        _hh = self.main.horizontalHeader()
        _hh.setSectionResizeMode(0, QHeaderView.Fixed)
        for _i in range(1, len(_HEAD)):
            _hh.setSectionResizeMode(_i, QHeaderView.Interactive)
        self.main.setColumnWidth(0, _W[0])
        # 2026-12-31：表头分隔线可见 + 鼠标可拖动调列宽（gui_kit 原 border:none 隐藏把手）
        _hh.setStyleSheet(
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:none;"
            "border-right:1px solid #3A4654;}"
            "QHeaderView::handle{background:#3A4654;width:5px;}")
        _hh.setCursor(Qt.SplitHCursor)
        lay.addWidget(self.main_host, 4)

        self.watch_title = QLabel("👀 观察区")
        self.watch_title.setStyleSheet("color:#90A4AE; font-size:15px;")
        lay.addWidget(self.watch_title)
        self.watch_host, self.watch = table(_HEAD_WATCH, _W_WATCH, DARK)
        _wh = self.watch.horizontalHeader()
        for _i in range(len(_HEAD_WATCH)):
            _wh.setSectionResizeMode(_i, QHeaderView.Interactive)
        _wh.setStyleSheet(
            "QHeaderView::section{background:#141A24;color:#CFE3F2;border:none;"
            "border-right:1px solid #3A4654;}"
            "QHeaderView::handle{background:#3A4654;width:5px;}")
        _wh.setCursor(Qt.SplitHCursor)
        enable_sort(self.watch)
        lay.addWidget(self.watch_host, 2)

        self.note = QLabel(
            "口径（与 APK 备选埋伏一致）：近 5 日卖=0 且 买-卖≥3 的共振买、买日及之后无 ≥2 卖共振；"
            "命中价=信号日收盘，故 D+0 无入选后行情；D+1~D+5 为之后每日最高价相对命中价的涨跌%。"
            "信号效益按 APK 口径：最高价胜率 / 均 / 良好(≥2%) / 优秀(≥5%) / 收盘对照；"
            "结论：最高≥5% 达标 / ≥1% 尚可 / 否则未保本。")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#6E7683; font-size:15px;")
        lay.addWidget(self.note)

    # ── 数据 ────────────────────────────────────────────────────────
    def reload(self):
        p = os.path.join(_data_dir(), "picks", "resonance_ambush.json")
        # 2026-12-31：PC 分时巡诊优先（1m 买点 + D+1~D+5 纯最高价口径，不含收盘价）
        pm = os.path.join(_data_dir(), "picks", "resonance_ambush_minute.json")
        if os.path.isfile(pm):
            try:
                if os.path.getmtime(pm) >= os.path.getmtime(p):
                    p = pm
            except Exception:  # noqa: BLE001
                pass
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
        try:
            from t import intraday_ref as _IR
            _today = time.strftime("%Y-%m-%d")
            _codes = [str(h.get("code") or "")[-6:] for g in groups
                      if str(g.get("date") or "")[:10] == _today
                      for h in (g.get("hits") or [])]
            self.intraday_ref.setText(_IR.selection_ref(_codes, bar_min=3, max_codes=8)["text"])
        except Exception:  # noqa: BLE001
            pass

    def _collect(self, groups):
        from review import patrol_fwd as PF
        # 2026-12-13：按票分片读取（原 PF.load_store() 为几只票解析 400MB 全库，
        # 实测点开「巡诊」内存 +807MB、卡 20 秒）。只取这批命中票的日线。
        codes = [h.get("code") for g in groups for h in (g.get("hits") or [])]
        store = PF.load_store_for_codes(codes)
        try:
            from review import patrol_pipelines as _PP
            tags_map = _PP.snapshot_tags(codes)
        except Exception:  # noqa: BLE001
            _PP, tags_map = None, {}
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
                if h.get("close_only"):
                    tags.append("收盘")
                m = h.get("minute") or {}
                if m.get("fill"):
                    # 分时口径：买入价=分时确认/信号价限价；D+1~D+5 只用最高价相对买入价，不含收盘价
                    dn_fwd = [_pct(v) if isinstance(v, (int, float)) else "—"
                              for v in (m.get("d1~d5_hi_pct") or [])[:5]]
                    dn_fwd += ["—"] * (5 - len(dn_fwd))
                    mx = m.get("max_hi_pct")
                    lo, ratio = None, "—"
                    stats = ["—"] + dn_fwd + [ratio, "—"]
                elif dn:
                    days = dn.get("days") or []
                    dn_fwd = [_pct(d.get("hi%")) if d and d.get("hi%") is not None else "—"
                              for d in days[:5]]
                    dn_fwd += ["—"] * (5 - len(dn_fwd))
                    mx, lo = dn.get("max_hi%"), dn.get("min_lo%")
                    if mx is not None and lo is not None and lo < 0:
                        ratio = "%.2f" % (mx / abs(lo))
                    elif mx is not None and mx > 0:
                        ratio = "99.99"
                    else:
                        ratio = "—"
                    # 命中价=信号日收盘 → D+0 无入选后行情；D+1~D+5 每日最高涨跌% + 盈亏比/最大回撤
                    stats = ["—"] + dn_fwd + [ratio, _pct(lo, 2)]
                else:
                    # 无 dn_range 时用统一前向 pipeline 按信号日回填（不取未来数据）
                    base = _f(h.get("price"))
                    stats = (_QMT._forward_stats(_QMT._norm_kl_code(h.get("code")), base,
                                                 h.get("signal_date")) if base > 0 else ["—"] * 8)
                    mx, lo = None, None
                rows.append({
                    "name": resolve_name(h.get("code"), fallback=h.get("name")), "code": str(h.get("code") or "")[-6:],
                    "price": last, "sig_price": (m.get("buy_px") if m.get("fill")
                                                 else (dn or {}).get("base") or _f(h.get("price"))),
                    "gain": h.get("signal_gain_pct"), "buy": int(h.get("buy_count") or 0),
                    "trend": h.get("trend_label") or "—", "six": "/".join(tags) or "—",
                    "tags": (_PP.tags_for(str(h.get("code") or "")[-6:], tags_map)
                             if _PP is not None else ["—"] * 5),
                    "stats": stats,
                    "max_hi": mx, "min_lo": lo,
                    "verdict": PF.verdict(mx),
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
        """与 APK RadarLocalStats.lineOf 同口径（最高价胜率/均/良好≥2%/优秀≥5%/收盘对照）。"""
        hi = [d["max_hi%"] for d in dn_all if d and d.get("max_hi%") is not None]
        cl = [d["close%"] for d in dn_all if d and d.get("close%") is not None]
        if not hi:
            return "📈 信号效益：命中 %d 只，暂无后续 K 线（等 D+1 收盘）" % n
        good = sum(1 for x in hi if x >= 2.0) * 100.0 / len(hi)
        best = sum(1 for x in hi if x >= 5.0) * 100.0 / len(hi)
        cwin = sum(1 for x in cl if x > 0) * 100.0 / len(cl) if cl else 0.0
        cavg = sum(cl) / len(cl) if cl else 0.0
        return ("📈 信号效益（D+5 · n=%d）：最高价胜率 %.0f%%｜均 %+.2f%%｜"
                "良好(≥2%%) %.0f%%｜优秀(≥5%%) %.0f%%｜收盘 %.0f%% / %+.2f%%"
                % (len(hi), sum(1 for x in hi if x > 0) * 100.0 / len(hi),
                   sum(hi) / len(hi), good, best, cwin, cavg))

    def _render_main(self, groups):
        from ui.gui.sort_item import NumItem, begin_fill, enable_sort
        flat_sort = bool(getattr(self, "sort_cb", None) and self.sort_cb.isChecked())
        if flat_sort:
            done = begin_fill(self.main)
        else:
            self.main.setSortingEnabled(False)
            done = lambda: None
        self.main.clearSpans()
        total = sum((0 if flat_sort else 1) + len(g["rows"]) for g in groups)
        self.main.setRowCount(total)
        r = 0
        idx = 0
        for g in groups:
            if not flat_sort:
                sep = QTableWidgetItem("📅 %s · %d只" % ((g["date"] or "—")[5:], g["count"]))
                sep.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                sep.setForeground(QColor(DARK.accent))
                sep.setBackground(QColor("#1C2A3A"))
                self.main.setItem(r, 0, sep)
                self.main.setSpan(r, 0, 1, len(_HEAD))
                self.main.setRowHeight(r, 26)
                r += 1
            for row in g["rows"]:
                idx += 1
                vals = [
                    (g.get("date") or "—"), row["code"], row["name"],
                    "备选·共振",
                    ("%.3f" % row["sig_price"] if row["sig_price"] and row["sig_price"] < 1
                     else ("%.2f" % row["sig_price"]) if row["sig_price"] else "—"),
                    "收盘",
                ] + list(row.get("tags") or ["—"] * 5) + list(row.get("stats") or ["—"] * 8)
                for ci, val in enumerate(vals):
                    it = (NumItem if flat_sort else QTableWidgetItem)(str(val))
                    it.setTextAlignment(Qt.AlignCenter)
                    if 6 <= ci < FWD0 and str(val) != "—":
                        it.setForeground(QColor(DARK.ok if any(k in str(val) for k in
                                                               ("✓", "多头", "翻红", "买"))
                                                else DARK.subText))
                    elif FWD0 <= ci < FWD0 + 6 and str(val) != "—":
                        try:
                            hi = float(str(val).rstrip("%"))
                            it.setForeground(QColor(DARK.up if hi > 0 else
                                                    DARK.down if hi < 0 else DARK.subText))
                        except Exception:  # noqa: BLE001
                            it.setForeground(QColor(DARK.tip))
                    elif ci == len(_HEAD) - 1 and str(val) != "—":
                        it.setForeground(QColor(DARK.down))
                    self.main.setItem(r, ci, it)
                self.main.setRowHeight(r, 28)
                r += 1
        for i, w in enumerate(_W):
            self.main.setColumnWidth(i, w)
        if flat_sort:
            enable_sort(self.main, 0, True)
            done()

    def _render_watch(self, rows):
        from ui.gui.sort_item import NumItem, begin_fill
        dw = begin_fill(self.watch)
        self.watch.setRowCount(len(rows))
        for r, vals in enumerate(rows):
            for ci, val in enumerate(vals):
                it = NumItem(str(val))
                it.setTextAlignment(Qt.AlignCenter if ci < 4 else Qt.AlignLeft | Qt.AlignVCenter)
                if ci == 3 and str(val) != "—":
                    it.setForeground(QColor(DARK.up if str(val).startswith("+") else DARK.down))
                if ci == 4:
                    it.setForeground(QColor(DARK.subText))
                self.watch.setItem(r, ci, it)
        for i, w in enumerate(_W_WATCH):
            self.watch.setColumnWidth(i, w)
        self.watch.resizeRowsToContents()
        dw()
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
