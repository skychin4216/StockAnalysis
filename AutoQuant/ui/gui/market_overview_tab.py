# -*- coding: utf-8 -*-
"""行情页（2026-12-17，镜像 APK `MarketOverviewFragment`，挂「工作台 → 行情」）。

内容与 APK 对齐：
  · A 股状态 + 时间（交易中 / 已收盘 / 未开盘 / 休市）
  · 沪深两市成交额（上证指数 + 深证综指成交额，腾讯实时；失败回落本地 index_market）
  · 全球指数卡片（东财 ulist：上证/深证/创业板/科创50/沪深300/韩/纳/道/标普/恒生）
  · 要闻：本地 `data/news_authoritative.json` 六类权威源筛选（机构 / 政经 / 财经）

只展示，不重写任何选股算法；网络失败全部静默降级到本地数据。
"""
from __future__ import annotations

import json
import os
import sys
import time

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ui.gui import py_runner

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

_EASTMONEY_ULIST = "https://push2.eastmoney.com/api/qt/ulist.np/get"
_INDEX_SECIDS = [
    ("1.000001", "上证指数"), ("0.399001", "深证成指"),
    ("0.399106", "深证综指"), ("0.399006", "创业板指"),
    ("1.000300", "沪深300"), ("1.000688", "科创50"),
    ("100.KS11", "韩国KOSPI"), ("100.NDX", "纳斯达克"),
    ("100.DJI", "道琼斯"), ("100.SPX", "标普500"),
    ("100.HSI", "恒生指数"),
]
_INDEX_NAME_BY_CODE = {
    "000001": "上证指数", "399001": "深证成指", "399106": "深证综指",
    "399006": "创业板指", "000300": "沪深300", "000688": "科创50",
    "KS11": "韩国KOSPI", "NDX": "纳斯达克", "DJI": "道琼斯",
    "SPX": "标普500", "HSI": "恒生指数",
}


def _data_dir():
    try:
        d = py_runner.data_dir()
        if d and os.path.isdir(d):
            return d
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "..", "..", "..", "data"))


def _market_status(now=None):
    """返回 (文字, 颜色, 刷新间隔ms)。"""
    now = now or time.localtime()
    wday, hm = now.tm_wday, now.tm_hour * 100 + now.tm_min
    if wday >= 5:
        return "休市", "#90A4AE", 60000
    if hm < 930:
        return "未开盘", "#90A4AE", 30000
    if 930 <= hm < 1130 or 1300 <= hm < 1500:
        return "交易中", "#4FC3F7", 10000
    if 1130 <= hm < 1300:
        return "午间休市", "#FFB74D", 30000
    return "已收盘", "#90A4AE", 60000


def _fmt_turnover(yuan):
    if not yuan or yuan <= 0:
        return "成交 --"
    if yuan >= 1e12:
        return "成交 %.2f万亿" % (yuan / 1e12)
    return "成交 %.0f亿" % (yuan / 1e8)


def _fetch_indices():
    """全球指数：优先东财 ulist（不读系统代理），失败回落本地 index_market / 腾讯实时。"""
    out = []
    try:
        import requests
        codes = ",".join(c for c, _ in _INDEX_SECIDS)
        r = requests.get(
            _EASTMONEY_ULIST,
            params={"fltt": 2, "invt": 2, "fields": "f2,f3,f4,f6,f12,f14", "secids": codes},
            headers={"User-Agent": "Mozilla/5.0",
                     "Referer": "https://quote.eastmoney.com/"},
            timeout=6, proxies={"http": None, "https": None})
        diff = ((r.json() or {}).get("data") or {}).get("diff") or []
        for it in diff:
            code = str(it.get("f12") or "")
            name = _INDEX_NAME_BY_CODE.get(code, str(it.get("f14") or code))
            try:
                price = float(it.get("f2") or 0)
                pct = float(it.get("f3") or 0)
            except (TypeError, ValueError):
                continue
            if price > 0:
                out.append({"name": name, "price": price, "chg_pct": pct,
                            "amount": float(it.get("f6") or 0)})
    except Exception:  # noqa: BLE001
        out = []
    if out:
        return out
    # 回落 1：本地 index_market.json 最新收盘
    try:
        p = os.path.join(_data_dir(), "index_market.json")
        with open(p, encoding="utf-8") as f:
            codes_d = (json.load(f) or {}).get("codes") or {}
        for k, v in codes_d.items():
            snaps = [s for s in (v.get("snaps") or []) if float(s.get("close") or 0) > 0]
            if not snaps:
                continue
            last = snaps[-1]
            out.append({"name": v.get("name") or k, "price": float(last.get("close") or 0),
                        "chg_pct": float(last.get("changePct") or 0), "amount": 0.0})
    except Exception:  # noqa: BLE001
        pass
    return out


def _fetch_turnover_yuan():
    """沪深成交额（元）= 上证指数(沪全量) + 深证综指(深市全量)。

    2026-12-23 用户口径「行情→成交实时显示」：先读 QMT 导出的成交额
    （market_snapshot.json 的 index_000001/399001 amount），QMT 未导出 amount 时
    用实时指数成交额兜底（腾讯 amount 已是元，深证综指口径与原逻辑一致）。
    """
    import json as _json
    import time as _time
    # ① QMT 优先：market_snapshot / tick_export 的指数 amount
    try:
        for nm in ("market_snapshot.json", "tick_export.json"):
            p = os.path.join(_data_dir(), "qmt_bridge", nm)
            if not os.path.isfile(p) or _time.time() - os.path.getmtime(p) > 300:
                continue
            d = _json.load(open(p, encoding="utf-8")) or {}
            src = d.get("ticks") if nm == "tick_export.json" else d
            src = src or {}
            sh = float(((src.get("index_000001") or src.get("sh000001") or {}).get("amount") or 0))
            sz = float(((src.get("index_399106") or src.get("sz399106") or {}).get("amount") or 0))
            if sh > 0 and sz > 0:
                return (sh + sz) if sh > 1e8 else (sh + sz) * 1e4
    except Exception:  # noqa: BLE001
        pass
    # ② 实时指数成交额兜底（QMT snapshot 未导出 amount 字段时，两市同走腾讯保持口径一致）
    try:
        from market import rt_quote as _RQ
        q = _RQ.rt_quote(["sh000001", "sz399106"]) or {}
        sh = float((q.get("sh000001") or {}).get("amount") or 0)
        sz = float((q.get("sz399106") or {}).get("amount") or 0)
        if sh <= 0:
            # sh000001 命中 QMT snapshot（无 amount）→ 单独取腾讯指数成交额
            try:
                import requests as _rq
                r = _rq.get("https://qt.gtimg.cn/q=s_sh000001,s_sz399106", timeout=3)
                r.encoding = "gbk"
                for line in r.text.strip().split(";"):
                    if "s_sh000001" in line:
                        sh = float(line.split("~")[7]) or 0   # 成交额(万元)
                    elif "s_sz399106" in line:
                        sz = float(line.split("~")[7]) or 0
            except Exception:  # noqa: BLE001
                pass
        if sh > 0 and sz > 0:
            return (sh + sz) * 1e4 if sh < 1e8 else (sh + sz)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def _load_headlines(limit=8):
    """要闻：读 data/news_authoritative.json 六类权威源（机构/政经/财经）。"""
    rows = []
    p = os.path.join(_data_dir(), "news_authoritative.json")
    if not os.path.isfile(p):
        p = os.path.join(_SMALLTOOLS, "news_authoritative.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:  # noqa: BLE001
        return rows
    for key, tag in (("us_agency", "🏦 美国机构"), ("cn_agency", "🏦 中国机构"),
                     ("us_finance", "🇺🇸 美国财经"), ("us_politics", "🇺🇸 美国政治"),
                     ("cn_finance", "🇨🇳 中国财经"), ("cn_politics", "🇨🇳 中国政治")):
        for it in (d.get(key) or []):
            title = str(it.get("title") or "").strip()
            if not title:
                continue
            rows.append({"title": title, "time": str(it.get("time") or ""),
                         "tag": tag, "url": str(it.get("url") or "")})
    rows.sort(key=lambda x: x["time"], reverse=True)
    if not rows:
        return rows
    # 机构与政经优先于普通财经
    pref = {"🏦 美国机构": 0, "🏦 中国机构": 0, "🇺🇸 美国政治": 1, "🇨🇳 中国政治": 1,
            "🇺🇸 美国财经": 2, "🇨🇳 中国财经": 2}
    rows.sort(key=lambda x: (pref.get(x["tag"], 3), -len(x["time"])), reverse=False)
    rows = sorted(rows, key=lambda x: (pref.get(x["tag"], 3), x["time"]))
    return rows[:limit]


class _QuoteWorker(QThread):
    done = pyqtSignal(object)

    def run(self):
        try:
            idx = _fetch_indices()
            turnover = _fetch_turnover_yuan()
            self.done.emit({"indices": idx, "turnover": turnover})
        except Exception:  # noqa: BLE001
            self.done.emit({"indices": [], "turnover": 0.0})


class MarketOverviewTab(QWidget):
    """工作台 → 行情。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        # 2026-12-22 用户口径：exe 页面不自动刷新；点「刷新」再执行。
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._indices = []
        self._last_auto_ts = 0.0
        self._build_ui()
        self._load_static()

    def showEvent(self, ev):
        super().showEvent(ev)
        # 行情指数/成交额是实时报价读取（非算法），进入即后台刷新；右上角可强制刷新。
        if self._worker is None or not self._worker.isRunning():
            if time.time() - self._last_auto_ts > 5:
                self._last_auto_ts = time.time()
                self.refresh()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        top = QHBoxLayout()
        self.status = QLabel("—")
        self.status.setStyleSheet("font-weight:bold;color:#455A64;font-size:15px;")
        top.addWidget(self.status)
        top.addStretch(1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        root.addLayout(top)

        self.turnover = QLabel("成交 --")
        self.turnover.setStyleSheet("font-weight:bold;font-size:22px;color:#1565C0;")
        root.addWidget(self.turnover)

        sec1 = QLabel("全球指数")
        sec1.setStyleSheet("font-weight:bold;font-size:15px;color:#FFB74D;")
        root.addWidget(sec1)

        self.index_scroll = QScrollArea()
        self.index_scroll.setWidgetResizable(True)
        self.index_scroll.setFrameShape(QFrame.NoFrame)
        self.index_scroll.setMaximumHeight(96)
        self.index_host = QWidget()
        self.index_row = QHBoxLayout(self.index_host)
        self.index_row.setContentsMargins(0, 0, 0, 0)
        self.index_row.setSpacing(6)
        self.index_scroll.setWidget(self.index_host)
        root.addWidget(self.index_scroll)

        sec2 = QLabel("要闻 · 投研机构 / 名人 / 政经")
        sec2.setStyleSheet("font-weight:bold;font-size:15px;color:#FFB74D;")
        root.addWidget(sec2)

        self.news_scroll = QScrollArea()
        self.news_scroll.setWidgetResizable(True)
        self.news_scroll.setFrameShape(QFrame.NoFrame)
        self.news_host = QWidget()
        self.news_box = QVBoxLayout(self.news_host)
        self.news_box.setContentsMargins(0, 0, 0, 0)
        self.news_box.setSpacing(4)
        self.news_scroll.setWidget(self.news_host)
        root.addWidget(self.news_scroll, 1)

    def _load_static(self):
        self._set_status_text()
        self._fill_headlines()

    def _set_status_text(self):
        label, color, interval = _market_status()
        self._interval = interval
        self.status.setText("%s  %s" % (label, time.strftime("%H:%M:%S")))
        self.status.setStyleSheet("font-weight:bold;color:%s;font-size:15px;" % color)

    def _fill_headlines(self):
        while self.news_box.count():
            it = self.news_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        rows = _load_headlines(8)
        if not rows:
            lbl = QLabel("暂无要闻")
            lbl.setStyleSheet("color:#90A4AE;font-size:15px;")
            self.news_box.addWidget(lbl)
            self.news_box.addStretch(1)
            return
        for r in rows:
            card = QFrame()
            card.setStyleSheet(
                "QFrame{background:#1A222C;border:1px solid #2A3642;border-radius:6px;}")
            v = QVBoxLayout(card)
            v.setContentsMargins(10, 6, 10, 6)
            v.setSpacing(2)
            t = QLabel(r["title"])
            t.setWordWrap(True)
            t.setTextInteractionFlags(Qt.TextSelectableByMouse)
            t.setStyleSheet("color:#D6DEE6;font-size:15px;border:none;")
            v.addWidget(t)
            meta = QLabel("%s · %s" % (r["tag"], r["time"]))
            meta.setStyleSheet("color:#90A4AE;font-size:15px;border:none;")
            v.addWidget(meta)
            self.news_box.addWidget(card)
        self.news_box.addStretch(1)

    def refresh(self):
        self._set_status_text()
        if self._worker is not None and self._worker.isRunning():
            return
        self.btn_refresh.setEnabled(False)
        w = _QuoteWorker(self)
        w.done.connect(self._on_quotes)
        w.finished.connect(lambda: setattr(self, "_worker", None))
        self._worker = w
        w.start()

    def _on_quotes(self, data):
        self.btn_refresh.setEnabled(True)
        try:
            self._indices = list(data.get("indices") or [])
            self._render_indices()
            self.turnover.setText(_fmt_turnover(float(data.get("turnover") or 0)))
        except Exception:  # noqa: BLE001
            pass

    def _render_indices(self):
        while self.index_row.count():
            it = self.index_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self._indices:
            lbl = QLabel("暂无指数数据")
            lbl.setStyleSheet("color:#90A4AE;font-size:15px;")
            self.index_row.addWidget(lbl)
            self.index_row.addStretch(1)
            return
        for idx in self._indices:
            card = QFrame()
            card.setStyleSheet(
                "QFrame{background:#1A222C;border:1px solid #2A3642;border-radius:6px;}")
            card.setMinimumWidth(112)
            v = QVBoxLayout(card)
            v.setContentsMargins(10, 6, 10, 6)
            v.setSpacing(1)
            nm = QLabel(str(idx.get("name") or ""))
            nm.setStyleSheet("color:#8A94A6;font-size:15px;border:none;")
            v.addWidget(nm)
            try:
                price = float(idx.get("price") or 0)
                pct = float(idx.get("chg_pct") or 0)
            except (TypeError, ValueError):
                price, pct = 0.0, 0.0
            pv = QLabel("%.0f" % price)
            pv.setStyleSheet("color:#E6EDF3;font-size:15px;font-weight:bold;border:none;")
            v.addWidget(pv)
            pct_lbl = QLabel("%s%.2f%%" % ("+" if pct >= 0 else "", pct))
            pct_lbl.setStyleSheet("color:%s;font-size:15px;border:none;"
                                  % ("#E53935" if pct >= 0 else "#43A047"))
            v.addWidget(pct_lbl)
            self.index_row.addWidget(card)
        self.index_row.addStretch(1)

    def showEvent(self, e):
        super().showEvent(e)  # 2026-12-22：不自动刷新（点「刷新」）

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)
