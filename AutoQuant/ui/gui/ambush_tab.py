# -*- coding: utf-8 -*-
"""雷达（2026-11-05）

对齐 APK「策略 → 雷达」页（`AmbushFragment`）：APK 把原先散在工作台的
抄底 / ETF / 高息 / 因子 / 指标 收拢成一页，并在最前面加「雷达 TOP10」。

PC 端在本就是多 Tab，不需要隐藏旧入口，本页做两件事：
1. **展示雷达 TOP10** —— 读 `data/picks/ambush_top5.json`（`smalltools/screen/ambush_rank.py` 产出，
   守护经 COS 下发到手机 `filesDir/ambush_top5.json`，两端同一份数据、同一套打分）；
2. **五路入口跳转** —— 抄底 / ETF / 高息 / 因子 / K线趋势（技术指标），
   等价于 APK 雷达页的二级页签。

只展示与跳转，不重写任何算法；TOP10 的打分口径全在 `ambush_rank.py` 里。
"""
from __future__ import annotations

import json
import os
import sys

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # noqa: E402
from ui.gui.gui_kit import DARK, apk_pool_bar
from ui import board_search as BS

_SMALLTOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

# 2026-11-05 #5：加「趋势」列（均线多头 12 / 均线向上 8 / 站上MA20 5，只加不扣）
_HEADER = ["#", "名称", "代码", "埋伏分", "趋势", "强势", "现价", "参考买区", "依据（命中来源）", "巡诊信号"]


class _LiveQuoteWorker(QThread):
    done = pyqtSignal(dict)

    def __init__(self, codes, parent=None):
        super().__init__(parent)
        self._codes = list(codes or [])

    def run(self):
        q = {}
        try:
            from market.rt_quote import rt_quote
            q = rt_quote(self._codes) or {}
        except Exception:  # noqa: BLE001
            q = {}
        self.done.emit(q)


def _patrol_text(t):
    """D+1~D+5 最高价巡诊：≥5% 达标 / ≥1% 尚可 / 否则未保本。"""
    if not t or not t.get("listed_date"):
        return "观察中"
    mx = (t.get("fwd") or {}).get("maxhi%")
    if mx is None:
        return "无后续数据"
    total = t.get("total_chg%")
    tag = "达标" if mx >= 5 else ("尚可" if mx >= 1 else "未保本")
    return "%s D+5最高%+.1f%% ｜现价%+.1f%%" % (tag, mx, float(total or 0))


def _data_dir():
    # 2026-12-22 冻结版修：优先仓库 data/（exe 同级 data 只有 kline_shards，缺 picks/ambush_top5.json）
    try:
        from ui.gui import py_runner
        d = py_runner.data_dir()
        if d and os.path.isdir(d):
            return d
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data"))


def _is_main_board(code):
    """薄包装：口径单一事实源 = `util.stock_filter.is_main_board`（2026-12-13 统一）。

    旧写法 `b[:3] in ('600',...)` 是白名单，裸码 300750 落在 "300" 会正确排除，
    但 sh000001 这类指数、43/83/87/92 北交裸码会漏判；统一后由公共函数归一化。
    """
    from util.stock_filter import is_main_board as _f
    return _f(code)


class AmbushTab(QWidget):
    """雷达：TOP10 列表 + 五路跳转。"""

    def __init__(self, root_getter=None, parent=None):
        super().__init__(parent)
        self._root_getter = root_getter
        self._build_ui()
        # 2026-12-22：雷达名单是本地 JSON 读取（非算法），进入即显示；右上角「刷新」可重读。
        self.reload()

    # ── UI ────────────────────────────────────────────────────────────
    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        # 2026-12-27：雷达页控制条严格对齐 APK：埋伏 | 持仓成分 | 仅主板 | pos120 | 搜索
        (bar, self.om_cb, self.p120_cb, _, self.search_row,
         self.search_et, self.toggles, _) = apk_pool_bar(
            p=DARK, toggles=[("持仓成分", False, lambda _s=0: self.reload())],
            search_submit=self._on_search, search_text_cb=self._on_search)
        lay.addWidget(bar)
        # 2026-12-31：雷达 TOP10 是全市场综合榜（今日命中常为创业板/科创），
        # 默认不套「仅主板」过滤，否则榜单被清空；用户可自行勾选仅主板。
        self.om_cb.setChecked(False)
        self._query = ""

        top = QHBoxLayout()
        title = QLabel("雷达 TOP10（抄底 × ETF持仓 × 高息 × ETF低吸）")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FFB74D;")
        top.addWidget(title)
        top.addStretch(1)
        self.radar_refresh = QPushButton("🔄 刷新")
        self.radar_refresh.setToolTip("重读雷达名单（本地 JSON）")
        self.radar_refresh.clicked.connect(lambda _=False: self.reload())
        top.addWidget(self.radar_refresh)
        self.btn_rank = QPushButton("重算")
        self.btn_rank.setToolTip("跑 smalltools/screen/ambush_rank.py 重新聚合打分并落盘 data/picks/ambush_top5.json")
        self.btn_rank.clicked.connect(self.rebuild)
        top.addWidget(self.btn_rank)
        lay.addLayout(top)
        self.om_cb.stateChanged.connect(lambda _s: self.reload())
        self.p120_cb.stateChanged.connect(lambda _s: self.reload())

        self.status = QLabel("")
        self.status.setStyleSheet("color:#90A4AE; font-size:15px;")
        lay.addWidget(self.status)

        # 2026-12-11：信号效益独立一行（原来写进 self.status，末尾被「生成时间…」覆盖看不见）
        self.eff = QLabel("")
        self.eff.setStyleSheet("color:#FFB74D; font-size:15px;")
        lay.addWidget(self.eff)

        self.table = QTableWidget(0, len(_HEADER))
        self.table.setHorizontalHeaderLabels(_HEADER)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(_HEADER) - 1, QHeaderView.Stretch)
        enable_sort(self.table, 3, True)
        lay.addWidget(self.table, 1)

        # 五路入口（与 APK 雷达页的二级页签对应）
        nav = QHBoxLayout()
        nav.addWidget(QLabel("进入："))
        for text, kw in (
            ("抄底", "抄底"),
            ("ETF", "ETF"),
            ("高息", "高息"),
            ("因子", "因子"),
            ("技术指标", "指标"),
        ):
            b = QPushButton(text)
            b.setMinimumWidth(0)
            b.clicked.connect(lambda _=False, k=kw: self.goto(k))
            nav.addWidget(b)
        nav.addStretch(1)
        lay.addLayout(nav)

        self.note = QLabel("打分口径：smalltools/screen/ambush_rank.py（展示层排序，不影响选股链）；"
                           "强势列＝APK WboShort 趋势标签（c>MA20>MA60 且 20 日涨幅≥3%）")
        self.note.setStyleSheet("color:#78909C; font-size:15px;")
        lay.addWidget(self.note)

    # ── 行为 ──────────────────────────────────────────────────────────
    def _on_search(self, q=None):
        """2026-11-12：与 APK 雷达页同口径 —— 代码 / 名称 / 板块名都能搜。"""
        self._query = (q or "").strip()
        self.reload()

    def goto(self, keyword: str):
        root = self._root_getter() if callable(self._root_getter) else None
        if root is None:
            self.status.setText("未取到主标签树，无法跳转")
            return
        try:
            from ui.gui.apk_layout import goto_deep
            if keyword == "指标":
                # 2026-12-17：指标已并入「股池 → 扫描 → 指标」（两层 LazyTab 后），goto_deep 不展开 LazyTab
                if self._goto_scan_indicator(root):
                    return
                self.status.setText("未找到页面：%s" % keyword)
                return
            if not goto_deep(root, keyword):
                self.status.setText("未找到页面：%s" % keyword)
        except Exception as e:  # noqa: BLE001
            self.status.setText("跳转失败：%s" % e)

    def _goto_scan_indicator(self, root):
        """切到 股池 → 扫描 → 指标。"""
        from PyQt5.QtWidgets import QTabWidget

        def walk(tw, path):
            for i in range(tw.count()):
                title = tw.tabText(i)
                if title == "股池":
                    tw.setCurrentIndex(i)
                    gp = tw.widget(i)
                    if not isinstance(gp, QTabWidget):
                        return False
                    for j in range(gp.count()):
                        if gp.tabText(j) == "扫描":
                            gp.setCurrentIndex(j)
                            w = gp.widget(j)
                            if hasattr(w, "_ensure_real"):
                                w = w._ensure_real()
                            inner = w.findChild(QTabWidget) if isinstance(w, QWidget) else None
                            if inner is None:
                                return False
                            for k in range(inner.count()):
                                if inner.tabText(k) == "指标":
                                    inner.setCurrentIndex(k)
                                    return True
                    return False
            return False

        return walk(root, [])

    def _strong_map(self, codes=None):
        """强势标记（APK `WboShort.kt` 趋势标签同判据）：c>MA20>MA60 且 20 日涨幅≥3%。

        2026-12-08 用户口径：APK 把「强势」放在埋伏结果页当一列，exe 不再单开一页。
        2026-12-13 性能修：原来无条件 `load_store()` 整库（395MB，实测雷达页首次打开
        **15.6s**）。现在只按当前表里的代码走分片读（`load_store_for`，约 0.1s）。
        """
        try:
            if codes:
                from kline.kline_store import load_store_for
                st = load_store_for(list(codes)) or {}
            else:
                from kline.kline_store import load_store
                st = load_store() or {}
        except Exception:  # noqa: BLE001
            return {}
        out = {}
        for code, ent in st.items():
            snaps = [x for x in (ent.get("snaps") or []) if float(x.get("close") or 0) > 0]
            if len(snaps) < 60:
                continue
            c = [float(x["close"]) for x in snaps]
            m20 = sum(c[-20:]) / 20.0
            m60 = sum(c[-60:]) / 60.0
            r20 = (c[-1] / c[-21] - 1) if len(c) > 21 else 0.0
            if c[-1] > m20 > m60 and r20 >= 0.03:
                out[code] = True
                out[code[-6:]] = True
        return out

    def _holdings_codes(self):
        """当前持仓 6 位代码集合（data/holdings.json，与 ETF/抄底页同口径）。"""
        for p in (os.path.join(_data_dir(), "holdings.json"),
                  os.path.join(_data_dir(), "holdings_accounts.json")):
            try:
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    d = d.get("holdings") or d.get("items") or d.get("accounts") or []
                codes = set()
                for r in d or []:
                    if isinstance(r, dict) and r.get("code"):
                        codes.add(str(r.get("code"))[-6:])
                    elif isinstance(r, dict):
                        for sub in (r.get("holdings") or r.get("items") or []):
                            if isinstance(sub, dict) and sub.get("code"):
                                codes.add(str(sub.get("code"))[-6:])
                if codes:
                    return codes
            except Exception:  # noqa: BLE001
                continue
        return set()

    def reload(self):
        path = os.path.join(_data_dir(), "picks", "ambush_top5.json")  # 2026-12-09：与 ambush_rank.OUT 对齐
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.status.setText("暂无雷达名单（点「重算」生成 %s）" % path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("读取失败：%s" % e)
            return
        items = list(data.get("items") or [])
        # 2026-12-22：先渲染本地名单（秒开），实时价放后台线程补，不阻塞进入页面。
        # 2026-12-09：现价走实时行情覆盖旧源价（与 APK 股池巡诊口径一致），取不到再回落表内价。
        # 2026-12-05：与 APK 雷达页同步 —— 顶部显示信号效益（D+1~D+5 最高价口径）
        _track = {}   # 外层 try 失败时也要有值，避免渲染行报 UnboundLocalError
        try:
            # 2026-12-11 修：原来插的是 AutoQuant 根目录再 import smalltools.*（ImportError 被吞），
            # 导致逐票巡诊列恒「观察中」、信号效益行也一直为空。_SMALLTOOLS 已在模块头加入 sys.path。
            from screen import ambush_rank as _ar
            _e = getattr(_ar, "_RADAR_EFF_CACHE", None) or _ar.radar_eff()
            _ar._RADAR_EFF_CACHE = _e
            # 逐票巡诊：入榜日/入榜价 + D+1~D+5 最高价判定（与 APK ResonanceAmbushKit 同阈值）
            try:
                _track = {t.get("code"): t for t in (_ar.track_stats(items) or [])}
            except Exception:  # noqa: BLE001
                _track = {}
            _h = (_e or {}).get("5") or (_e or {}).get("3")
            if _h and _h.get("n"):
                self.eff.setText("📈 信号效益 D+5（n=%d）：最高价胜率 %.0f%%｜均最高 %+.2f%%｜良好 %.0f%%｜优秀 %.0f%%｜收盘 %.0f%%"
                                 % (_h["n"], _h["high_win%"], _h["high_avg%"], _h["good%"], _h["best%"], _h["close_win%"]))
            else:
                self.eff.setText("")
        except Exception:  # noqa: BLE001
            self.eff.setText("")
        q = getattr(self, "_query", "")
        # 2026-11-12：与 APK 雷达页同口径的「仅主板 / pos120 / 搜索（含板块名）」
        if getattr(self, "om_cb", None) is not None and self.om_cb.isChecked():
            items = [r for r in items if _is_main_board(r.get("code", ""))]
        if getattr(self, "p120_cb", None) is not None and self.p120_cb.isChecked():
            items = [r for r in items if r.get("pos120") is None
                     or float(r.get("pos120") or 0) < 0.5]
        if self.toggles["持仓成分"].isChecked():
            _hold = self._holdings_codes()
            items = [r for r in items if str(r.get("code", ""))[-6:] in _hold]
        if q:
            items = BS.rank(q, items,
                            lambda r: [str(r.get("code", "")), str(r.get("name", ""))])
        _smap = self._strong_map({r.get('code') for r in items if r.get('code')})
        _done = begin_fill(self.table)
        self.table.setRowCount(len(items))
        for i, r in enumerate(items):
            _tb = float(r.get("trend_bonus") or 0)
            _tl = r.get("trend_label") or ""
            _strong = bool(_smap.get(r.get("code") or "") or _smap.get(str(r.get("code") or "")[-6:]))
            vals = [
                str(i + 1), r.get("name", ""), r.get("code", ""),
                "%.0f" % float(r.get("score") or 0),
                ("+%d %s" % (int(_tb), _tl)).strip() if _tb else "—",
                "🔥强势" if _strong else "—",
                ("%.2f" % float(r.get("price"))) if r.get("price") else "—",
                r.get("zone", "—"), r.get("reason", ""), _patrol_text(_track.get(r.get("code"))),
            ]
            for c, v in enumerate(vals):
                item = NumItem(v)
                if c == 3:
                    item.setForeground(QColor("#C62828") if float(r.get("score") or 0) >= 85 else QColor("#EF6C00"))
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 4:
                    item.setForeground(QColor("#2E7D32") if _tb else QColor("#90A4AE"))
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 5:
                    item.setForeground(QColor("#D81B60") if _strong else QColor("#90A4AE"))
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 0:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, item)
        _done()
        # 2026-11-05：把「各路输入文件的时间」也摊开 —— 回答用户「点重算是不是真的重算」：
        # 排序每次都会重算，但输入文件不刷新的话结果必然一样。
        _ins = data.get("inputs") or {}
        _ins_txt = ""
        if _ins:
            _ins_txt = " ｜ 输入: " + " · ".join(
                "%s %s" % (k.replace(".json", ""), v) for k, v in _ins.items() if v)
        sh = BS.sector_hint(q) if q else ""
        self.status.setText("生成时间 %s · %d 条 · %s%s%s"
                            % (data.get("generated_at", "—"), len(items),
                               data.get("note", ""), _ins_txt,
                               (" ｜ " + sh) if sh else ""))
        # 后台补实时价（更新「现价」列，不重排）
        codes = [str(r.get("code") or "") for r in items if r.get("code")]
        if codes:
            try:
                self._quote_worker = _LiveQuoteWorker(codes, self)
                self._quote_worker.done.connect(self._apply_live_quotes)
                self._quote_worker.start()
            except Exception:  # noqa: BLE001
                pass

    def _apply_live_quotes(self, q):
        if not isinstance(q, dict) or not q:
            return
        for i in range(self.table.rowCount()):
            it_code = self.table.item(i, 2)
            if it_code is None:
                continue
            d = q.get(it_code.text()) or {}
            px = float((d or {}).get("price") or 0)
            if px > 0:
                self.table.setItem(i, 6, NumItem("%.2f" % px))

    def rebuild(self):
        self.status.setText("正在重算雷达 TOP10…")
        self.btn_rank.setEnabled(False)
        try:
            from screen import ambush_rank as _ambush_rank # type: ignore
            _ambush_rank.main(["--save"])
            self.reload()
        except Exception as e:  # noqa: BLE001
            self.status.setText("重算失败：%s" % e)
        finally:
            self.btn_rank.setEnabled(True)
