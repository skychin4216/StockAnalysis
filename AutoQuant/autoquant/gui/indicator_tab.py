# -*- coding: utf-8 -*-
"""指标（K线趋势 / 六信号打分）—— 镜像 APK `TechIndicatorQuantFragment`。

APK 该页把一只票拆成 6 个维度打分：主力 / 动量 / 资金流 / 基本面 / 情绪 / 技术，
暗色卡片 + 综合分。exe 这边复用 PC 已有算法口径，单票实时计算，不重写选股链：

- 主力：smalltools/_main_force.detect（量价 + 筹码 + 资金流）
- 动量 / 资金流 / 情绪 / 技术：kline_store 离线算（RSI / BOLL / 60日位置 / 量比 / 涨停密度）
- 基本面：best-effort 联网（_sector_quote），取不到显示「—」

控制条用 APK §9 雷达统一模板（时间 / 仅主板 / pos120 / 搜索 / 刷新）+ 第二行本页专属
（代码输入 + 计算），视觉与雷达 TOP10 / 抄底 / 高息 一致。
"""
from __future__ import annotations

import os
import sys
from PyQt5.QtCore import QThread, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from autoquant.gui.gui_kit import DARK, radar_top_bar, radar_tab_row

_SMALLTOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "smalltools"))
if _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)


# ── 指标原语 ────────────────────────────────────────────────────────────
def _closes_vols(snaps):
    closes = [float(s.get("close") or 0) for s in snaps]
    vols = [float(s.get("volume") or 0) for s in snaps]
    return closes, vols


def _ma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def _rsi(closes, n=14):
    if len(closes) < n + 1:
        return 50.0
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    recent = deltas[-n:]
    up = sum(max(d, 0) for d in recent)
    down = sum(max(-d, 0) for d in recent)
    if down == 0:
        return 100.0 if up > 0 else 50.0
    rs = up / down
    return 100 - 100 / (1 + rs)


def _boll_pos(closes, n=20):
    if len(closes) < n:
        return 0.5
    m = sum(closes[-n:]) / n
    var = sum((c - m) ** 2 for c in closes[-n:]) / n
    sd = var ** 0.5
    if sd == 0:
        return 0.5
    return max(0.0, min(1.0, (closes[-1] - m) / (2 * sd) + 0.5))


def _pos60(closes):
    if len(closes) < 60:
        return None
    lo, hi = min(closes[-60:]), max(closes[-60:])
    if hi == lo:
        return 0.5
    return (closes[-1] - lo) / (hi - lo)


def _clamp(x):
    return max(0.0, min(100.0, x))


def _label_of(score):
    if score is None:
        return "—"
    if score >= 60:
        return "看多"
    if score <= 40:
        return "看空"
    return "中性"


# ── 六信号 ──────────────────────────────────────────────────────────────
def _sig_mainforce(snaps):
    try:
        from _main_force import detect, STAGE_CN
    except Exception:  # noqa: BLE001
        return (None, "—", "主力模块不可用")
    try:
        r = detect(snaps)
    except Exception as e:  # noqa: BLE001
        return (None, "—", "主力判定失败: %s" % e)
    stage = r.get("stage", "NONE")
    conf = float(r.get("conf") or 0.0)
    base, k = {
        "PULL": (65, 25), "BUILD": (55, 20), "WASH": (52, 15),
        "DUMP": (35, -20), "NONE": (50, 0),
    }.get(stage, (50, 0))
    score = _clamp(base + k * conf)
    reason = "%s | %s" % (STAGE_CN.get(stage, stage),
                           " / ".join(r.get("reasons", [])[:2]))
    return (score, _label_of(score), reason)


def _sig_momentum(closes):
    if len(closes) < 60:
        return (None, "—", "K线不足60根")
    c0 = closes[-1]
    c5 = closes[-5] if len(closes) >= 5 else closes[0]
    c20 = closes[-20]
    c60 = closes[-60]
    chg5 = (c0 / c5 - 1) * 100 if c5 else 0
    chg20 = (c0 / c20 - 1) * 100
    chg60 = (c0 / c60 - 1) * 100
    ma5, ma10, ma20, ma60 = (_ma(closes, n) for n in (5, 10, 20, 60))
    aligned = all(x and y and x > y for x, y in
                  [(ma5, ma10), (ma10, ma20), (ma20, ma60)])
    score = _clamp(50 + max(-25, min(30, chg20 * 1.5))
                   + (10 if aligned else 0) + (5 if chg5 > 0 else 0))
    return (score, _label_of(score),
            "20日 %.1f%% / 60日 %.1f%% · %s"
            % (chg20, chg60, "均线多头" if aligned else "均线非多头"))


def _sig_flow(closes, vols):
    if len(vols) < 20 or len(closes) < 20:
        return (None, "—", "量能不足")
    v5 = sum(vols[-5:]) / 5
    v20 = sum(vols[-20:]) / 20
    vr = (v5 / v20) if v20 else 1.0
    obv = 0
    obvs = []
    for i in range(1, len(closes)):
        obv += vols[i] if closes[i] > closes[i - 1] else -vols[i]
        obvs.append(obv)
    obv_now = obvs[-1]
    obv_20 = obvs[-20] if len(obvs) >= 20 else obvs[0]
    up = obv_now > obv_20
    score = _clamp(50 + max(-20, min(20, (vr - 1) * 40)) + (10 if up else -10))
    tag = "放大" if vr > 1.1 else ("萎缩" if vr < 0.9 else "持平")
    return (score, _label_of(score), "量比(5/20) %.2f · 量能%s" % (vr, tag))


def _sig_sentiment(snaps):
    recent = snaps[-10:]
    if not recent:
        return (None, "—", "无近期数据")
    limit = sum(1 for s in recent
                if float(s.get("changePct") or 0) >= 9.5)
    amps = [abs(float(s.get("changePct") or 0)) for s in recent]
    avg_amp = sum(amps) / len(amps)
    score = _clamp(50 + limit * 8 + max(-15, min(15, (avg_amp - 3) * 3)))
    return (score, _label_of(score),
            "近10日涨停 %d 次 · 均幅 %.1f%%" % (limit, avg_amp))


def _sig_tech(closes):
    rsi = _rsi(closes)
    bp = _boll_pos(closes)
    p60 = _pos60(closes)
    score = 50.0
    if rsi < 30:
        score += 18
    elif rsi > 70:
        score -= 18
    if p60 is not None:
        score += (p60 - 0.5) * 40
    score = _clamp(score)
    band = "高位" if bp > 0.7 else ("低位" if bp < 0.3 else "中区")
    return (score, _label_of(score),
            "RSI %.0f · 60日位置 %s%% · 布林%s"
            % (rsi, ("%.0f" % (p60 * 100)) if p60 is not None else "—", band))


def _sig_fundamental(code):
    """best-effort 联网基本面；取不到返回 (None, '—', reason)。"""
    try:
        import socket
        socket.setdefaulttimeout(8)
        from _sector_quote import quotes
        q = quotes([code]) or {}
        d = (q.get(code) or {})
        pe = d.get("pe") or d.get("pe_ttm") or d.get("PE静") or d.get("pe静")
        np_yoy = (d.get("netprofit_yoy") or d.get("净利润同比")
                  or d.get("net_profit_yoy"))
        try:
            pe = float(pe)
        except (TypeError, ValueError):
            pe = None
        try:
            np_yoy = float(np_yoy)
        except (TypeError, ValueError):
            np_yoy = None
        if pe is None:
            return (None, "—", "暂无基本面数据")
        # 埋伏视角：低 PE + 净利正增 = 偏多；高 PE / 净利下滑 = 偏空
        score = 50.0
        if 0 < pe < 30:
            score += 15
        elif pe > 50:
            score -= 15
        if np_yoy is not None:
            score += 10 if np_yoy > 0 else -10
        return (_clamp(score), _label_of(_clamp(score)),
                "PE %.1f · 净利同比 %s%%"
                % (pe, ("%.0f" % np_yoy) if np_yoy is not None else "—"))
    except Exception as e:  # noqa: BLE001
        return (None, "—", "联网取基本面失败(可离线)")


# ── 计算入口 ────────────────────────────────────────────────────────────
def compute_indicators(raw_code):
    """返回 dict：name/code/as_of/close/error?/signals[]/summary。"""
    from _kline_store import load_store
    bare = "".join(ch for ch in (raw_code or "") if ch.isdigit())[-6:]
    if not bare:
        return {"error": "请输入 6 位股票代码"}
    cands = [bare, "sh" + bare, "sz" + bare, "bj" + bare]
    store = load_store()
    ent = None
    for k in cands:
        ent = store.get(k)
        if ent and (ent.get("snaps") if isinstance(ent, dict) else None):
            break
    if not ent or not isinstance(ent, dict) or not ent.get("snaps"):
        return {"error": "未找到 %s 的 K 线（不在 kline_store 714 池内）" % bare}
    snaps = [s for s in ent["snaps"]
             if s.get("date") and s.get("close")]
    if len(snaps) < 25:
        return {"error": "%s K线不足 25 根" % bare}
    closes, vols = _closes_vols(snaps)
    secid = [k for k in cands if store.get(k) is ent][0]
    signals = [
        ("主力", *_sig_mainforce(snaps)),
        ("动量", *_sig_momentum(closes)),
        ("资金流", *_sig_flow(closes, vols)),
        ("基本面", *_sig_fundamental(secid)),
        ("情绪", *_sig_sentiment(snaps)),
        ("技术", *_sig_tech(closes)),
    ]
    nums = [s[1] for s in signals if s[1] is not None]
    summary = (sum(nums) / len(nums)) if nums else None
    return {
        "name": ent.get("name") or "",
        "code": bare,
        "as_of": snaps[-1].get("date", ""),
        "close": closes[-1],
        "signals": signals,
        "summary": summary,
    }


# ── 后台计算 ────────────────────────────────────────────────────────────
class _IndicatorWorker(QThread):
    done = pyqtSignal(dict)

    def __init__(self, code):
        super().__init__()
        self.code = code

    def run(self):
        try:
            self.done.emit(compute_indicators(self.code))
        except Exception as e:  # noqa: BLE001
            self.done.emit({"error": "计算异常: %s" % e})


# ── 暗色卡片 ────────────────────────────────────────────────────────────
def _color_of(label):
    return {"看多": "#2E7D32", "中性": "#EF6C00",
            "看空": "#C62828", "—": "#78909C"}.get(label, "#EF6C00")


def _card(title, score, label, reason):
    w = QWidget()
    w.setStyleSheet("background:#0E1116;border-radius:10px;padding:10px;")
    v = QVBoxLayout(w)
    v.setSpacing(4)
    t = QLabel(title)
    t.setStyleSheet("color:#FFB74D;font-weight:bold;font-size:13px;")
    v.addWidget(t)
    sc = QLabel("—" if score is None else "%.0f" % score)
    sc.setStyleSheet("color:%s;font-weight:bold;font-size:30px;" % _color_of(label))
    v.addWidget(sc)
    lb = QLabel(label)
    lb.setStyleSheet("color:%s;font-size:13px;" % _color_of(label))
    v.addWidget(lb)
    rs = QLabel(reason or "")
    rs.setStyleSheet("color:#90A4AE;font-size:10px;")
    rs.setWordWrap(True)
    v.addWidget(rs)
    return w


# ── 页面 ────────────────────────────────────────────────────────────────
class IndicatorTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._build_ui()
        # 预填一只持仓票，首显后延迟算一次（kline_store 有 pickle 缓存，约 3s）
        self.code_edit.setText("600188")
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(400, self._compute)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # 第一行（APK §9 雷达统一模板）：时间 | 仅主板 | pos120 | 搜索 | 刷新
        (bar, self.date_lbl, self.om_cb, self.p120_cb, self.search_row,
         self.search_et, _, self.refresh_btn) = radar_top_bar(
            p=DARK, refresh_cb=self._compute,
            search_submit=self._on_search, search_text_cb=self._on_search)
        root.addWidget(bar)
        # 第二行（APK §9）：本页专属 —— 代码输入 + 计算
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("输入 6 位代码，回车计算")
        self.code_edit.setMaximumWidth(160)
        self.code_edit.returnPressed.connect(self._compute)
        self.calc_btn = QPushButton("计算")
        self.calc_btn.clicked.connect(self._compute)
        row2, self.toggles = radar_tab_row(
            p=DARK, toggles=[], extras=[self.code_edit, self.calc_btn])
        root.addWidget(row2)

        self.header = QLabel("指标（六信号打分）")
        self.header.setStyleSheet("font-weight:bold;font-size:13px;color:#FFB74D;")
        root.addWidget(self.header)

        # 六信号卡片（3 列 × 2 行）
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        root.addLayout(self.grid, 1)

        self.note = QLabel(
            "口径：主力=_main_force.detect；动量/资金流/情绪/技术=kline_store 离线算；"
            "基本面=联网(_sector_quote)取不到显示「—」。打分为可视化参考，非买卖建议。")
        self.note.setStyleSheet("color:#78909C;font-size:10px;")
        self.note.setWordWrap(True)
        root.addWidget(self.note)

    # ── 行为 ──
    def _on_search(self, q=None):
        txt = (q or "").strip()
        if txt and "".join(ch for ch in txt if ch.isdigit())[-6:]:
            self.code_edit.setText("".join(ch for ch in txt if ch.isdigit())[-6:])
            self._compute()

    def _compute(self):
        raw = self.code_edit.text().strip()
        if not raw:
            self.header.setText("请输入代码")
            return
        if self._worker and self._worker.isRunning():
            return
        self.header.setText("正在计算 %s …" % raw)
        self.refresh_btn.setEnabled(False)
        self._worker = _IndicatorWorker(raw)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, res):
        self.refresh_btn.setEnabled(True)
        # 清旧卡片
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        if res.get("error"):
            self.header.setText(res["error"])
            return
        self.header.setText("%s(%s)  收盘 %.2f  %s  综合 %.0f"
                            % (res.get("name", ""), res.get("code", ""),
                               float(res.get("close") or 0),
                               res.get("as_of", ""),
                               float(res.get("summary") or 0)))
        for i, (name, score, label, reason) in enumerate(res.get("signals", [])):
            self.grid.addWidget(_card(name, score, label, reason),
                                i // 3, i % 3)
