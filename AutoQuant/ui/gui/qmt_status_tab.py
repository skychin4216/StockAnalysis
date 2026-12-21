# -*- coding: utf-8 -*-
"""QMT 系统状态（独立页签，位于 QMT 页旁边；2026-12-22）。

用户口径：
  · 从 QMT 监控页内分段移出，作为 QMT 页面旁边的独立一级子页（自动交易组内）。
  · 不用下拉/分段滚动去选文件；整页实时显示全部关键桥接文件内容 + 关键日志。
  · 视觉精致：深色卡片网格、状态色点、全部 2 秒自动刷新（仅文件变化时重绘内容）。
"""
from __future__ import print_function
import glob
import io
import json
import os
import re
import sys
import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

_FROZEN = bool(getattr(sys, "frozen", False))

# 优先展示的关键桥接文件（顺序即卡片顺序）；其余小文件自动追加
PRIORITY_FILES = [
    "orders.json", "fills.json", "cancel_orders.json", "orders_export.json",
    "deals_export.json", "positions_export.json", "live_heartbeat.json",
    "sim_mode.flag", "sim_positions.json", "auto_orders_config.json",
    "market_snapshot.json", "data_source.flag", "short_t_exit_pending.json",
    "sim_audit.json", "extended_export.json", "financial_export.json",
    "meta_full_export.json", "cb_export.json", "cb_state.json", "cb_signals.json",
    "order_events.jsonl", "pool_export.json", "tick_request.json",
]
SKIP_SUBSTR = ("kline", "minute", "auction_snapshot", "probe_archive",
               "simtest", "strategy_selftest")
MAX_BYTES = 900 * 1024
MAX_CHARS = 9000
_LOG_DIR = "D:/QMT/userdata/log"


def _find_repo():
    cands = [os.environ.get("STOCKANALYSIS_ROOT", "")]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [os.path.normpath(os.path.join(here, "..", "..", "..")),
              os.path.dirname(os.path.abspath(sys.executable)),
              r"E:\Android\StockAnalysis", r"D:\StockAnalysis"]
    for root in cands:
        if root and os.path.isfile(os.path.join(root, "core", "qmt", "WBO.py")):
            return root
    return os.path.normpath(os.path.join(here, "..", "..", ".."))


_REPO = _find_repo()
_BRIDGE = os.path.join(_REPO, "data", "qmt_bridge")
_FLAGS = os.path.join(_REPO, "data", "live_trade_flags.json")


def _fmt_size(n):
    try:
        n = float(n)
    except Exception:  # noqa: BLE001
        return "—"
    if n >= 1024 * 1024:
        return "%.2f MB" % (n / 1024.0 / 1024.0)
    if n >= 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%d B" % int(n)


def _read_json(path, default=None):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


class _FileCard(QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        self._sig = None
        self.setObjectName("fileCard")
        self.setStyleSheet(
            "QFrame#fileCard{background:#111923;border:1px solid #223040;border-radius:10px;}"
            "QFrame#fileCard:hover{border-color:#2f8fbf;}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color:#69F0AE;font-size:10px;")
        head.addWidget(self.dot)
        self.title = QLabel(name)
        self.title.setStyleSheet("color:#9FE7FF;font-size:11px;font-weight:bold;"
                                 "font-family:Consolas;")
        head.addWidget(self.title, 1)
        self.meta = QLabel("")
        self.meta.setStyleSheet("color:#7E8D9F;font-size:9px;font-family:Consolas;")
        head.addWidget(self.meta)
        v.addLayout(head)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.body.setMinimumHeight(130)
        self.body.setMaximumHeight(240)
        self.body.setStyleSheet(
            "QPlainTextEdit{background:#0B1016;color:#CFE3F2;border:1px solid #1A2430;"
            "border-radius:6px;font-family:Consolas;font-size:10px;padding:4px;}"
            "QScrollBar:vertical{background:#0B1016;width:7px;}"
            "QScrollBar::handle:vertical{background:#25465C;border-radius:3px;}")
        v.addWidget(self.body, 1)

    def update_file(self, path):
        try:
            st = os.stat(path)
        except OSError:
            self._sig = None
            self.dot.setStyleSheet("color:#FF5252;font-size:10px;")
            self.meta.setText("缺失")
            self.body.setPlainText("（文件不存在）")
            return
        sig = (st.st_mtime_ns, st.st_size)
        age = max(0.0, time.time() - st.st_mtime)
        fresh_col = "#69F0AE" if age <= 120 else ("#FFB74D" if age <= 900 else "#FF8A80")
        self.meta.setText("%s · %s" % (_fmt_size(st.st_size),
                                      time.strftime("%H:%M:%S", time.localtime(st.st_mtime))))
        self.dot.setStyleSheet("color:%s;font-size:10px;" % fresh_col)
        if sig == self._sig:
            return
        self._sig = sig
        text = ""
        try:
            if st.st_size > MAX_BYTES:
                text = "（文件较大 %s，仅显示大小/更新时间）" % _fmt_size(st.st_size)
            else:
                with io.open(path, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read()
                raw_s = raw.strip()
                if path.endswith(".json") or raw_s[:1] in ("{", "["):
                    try:
                        obj = json.loads(raw_s)
                        raw = json.dumps(obj, ensure_ascii=False, indent=1)
                    except Exception:  # noqa: BLE001
                        pass
                if len(raw) > MAX_CHARS:
                    raw = raw[:MAX_CHARS] + "\n… （已截断，原文件 %d 字符）" % len(raw)
                text = raw
        except Exception as e:  # noqa: BLE001
            text = "读取失败: %s" % e
        self.body.setPlainText(text)


class QmtStatusTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._cards = {}
        self._order = []
        self._log_sig = None
        self._log_cache = {"lines": [], "banner": "—", "file": "—", "age": None}
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh)
        self._build_ui()
        QTimer.singleShot(30, self.refresh)
        self._timer.start()

    def _chip(self, text):
        w = QLabel(text)
        w.setStyleSheet(
            "color:#BFD8EA;background:#111923;border:1px solid #223040;"
            "border-radius:10px;padding:3px 10px;font-size:10px;font-family:Consolas;")
        return w

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("QMT 系统状态")
        title.setStyleSheet("font-weight:bold;font-size:16px;color:#4FC3F7;")
        head.addWidget(title)
        self.chip_src = self._chip("数据源 —")
        self.chip_banner = self._chip("版本 —")
        self.chip_hb = self._chip("心跳 —")
        self.chip_log = self._chip("日志 —")
        self.chip_acct = self._chip("账户 —")
        for c in (self.chip_src, self.chip_banner, self.chip_hb, self.chip_log, self.chip_acct):
            head.addWidget(c)
        head.addStretch(1)
        self.upd_lbl = QLabel("—")
        self.upd_lbl.setStyleSheet("color:#7E8D9F;font-size:10px;")
        head.addWidget(self.upd_lbl)
        self.auto_chk = QCheckBox("实时 2s")
        self.auto_chk.setChecked(True)
        self.auto_chk.setStyleSheet("color:#8A8F98;font-size:10px;")
        self.auto_chk.toggled.connect(self._on_auto)
        head.addWidget(self.auto_chk)
        b = QPushButton("刷新")
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton{background:#1565C0;color:#E6EDF3;border:1px solid #2E3B46;"
            "border-radius:6px;padding:4px 12px;font-size:11px;}"
            "QPushButton:hover{background:#1976D2;}")
        b.clicked.connect(self.refresh)
        head.addWidget(b)
        root.addLayout(head)

        # 页面纵向滚动只用于浏览全部卡片（不用于“选文件”）
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                             "QScrollBar:vertical{background:#0E1116;width:8px;}"
                             "QScrollBar::handle:vertical{background:#2A4154;border-radius:4px;}")
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 4, 4)
        v.setSpacing(8)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(8)
        v.addWidget(self.grid_host)

        log_cap = QLabel("QMT 关键工作日志（WBO_BUILD / SUBMIT / PASSORDER / DEAL / BLOCKED / ORDERS_EXPORT）")
        log_cap.setStyleSheet("color:#4FC3F7;font-size:11px;font-weight:bold;")
        v.addWidget(log_cap)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(600)
        self.log_box.setMinimumHeight(220)
        self.log_box.setStyleSheet(
            "QPlainTextEdit{background:#0B1016;color:#FFCF8A;border:1px solid #223040;"
            "border-radius:10px;font-family:Consolas;font-size:10px;padding:6px;}")
        v.addWidget(self.log_box)
        scroll.setWidget(host)
        root.addWidget(scroll, 1)

    def _on_auto(self, on):
        if on:
            self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        if self.auto_chk.isChecked() and not self._timer.isActive():
            self._timer.start()
        QTimer.singleShot(0, self.refresh)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._timer.stop()

    def _list_files(self):
        if not os.path.isdir(_BRIDGE):
            return []
        names = []
        for n in sorted(os.listdir(_BRIDGE)):
            low = n.lower()
            if low.endswith((".tmp", ".db", ".key", ".pklcache", ".enc")):
                continue
            if not low.endswith((".json", ".jsonl", ".flag")):
                continue
            if any(s in low for s in SKIP_SUBSTR):
                continue
            p = os.path.join(_BRIDGE, n)
            try:
                if os.path.getsize(p) > MAX_BYTES:
                    continue
            except OSError:
                continue
            names.append(n)
        ordered = [n for n in PRIORITY_FILES if n in names]
        ordered += [n for n in names if n not in ordered]
        return ordered

    def _sync_cards(self, names):
        if names == self._order:
            return
        # 重建网格（仅文件集合变化时）
        for i in reversed(range(self.grid.count())):
            w = self.grid.itemAt(i).widget()
            if w is not None:
                w.setParent(None)
        self._cards = {}
        cols = 3
        for idx, n in enumerate(names):
            card = _FileCard(n, self.grid_host)
            self.grid.addWidget(card, idx // cols, idx % cols)
            self._cards[n] = card
        for c in range(cols):
            self.grid.setColumnStretch(c, 1)
        self._order = list(names)

    def _read_log(self):
        try:
            cands = sorted(glob.glob(os.path.join(_LOG_DIR, "XtClient_FormulaOutput_*.log")),
                           key=os.path.getmtime)
            if not cands:
                self._log_cache = {"lines": [], "banner": "—", "file": "—", "age": None}
                return
            p = cands[-1]
            st = os.stat(p)
            sig = (st.st_mtime_ns, st.st_size)
            if sig == self._log_sig:
                self._log_cache["age"] = max(0.0, time.time() - st.st_mtime)
                return
            self._log_sig = sig
            with open(p, "rb") as f:
                try:
                    f.seek(max(0, st.st_size - 4 * 1024 * 1024))
                except Exception:  # noqa: BLE001
                    pass
                raw = f.read().decode("utf-8", "ignore")
            lines = [ln.strip() for ln in raw.splitlines() if "[StockAnalysis]" in ln]
            banner = "—"
            for ln in reversed(lines):
                m = re.search(r"\[WBO_BUILD\]\s*([^|]+)", ln)
                if m:
                    banner = m.group(1).strip()
                    break
            # 跨日后最新日志可能还没有 WBO_BUILD 行 → 回看前一个日志文件取最近版本
            if banner == "—":
                for pp in reversed(cands[:-1][-2:]):
                    try:
                        with open(pp, "rb") as f2:
                            st2 = os.stat(pp)
                            f2.seek(max(0, st2.st_size - 800 * 1024))
                            raw2 = f2.read().decode("utf-8", "ignore")
                        for ln in reversed(raw2.splitlines()):
                            m = re.search(r"\[WBO_BUILD\]\s*([^|]+)", ln)
                            if m:
                                banner = m.group(1).strip()
                                break
                        if banner != "—":
                            break
                    except Exception:  # noqa: BLE001
                        continue
            if len(lines) > 140:
                lines = lines[-140:]
            self._log_cache = {"lines": lines, "banner": banner, "file": os.path.basename(p),
                               "age": max(0.0, time.time() - st.st_mtime)}
        except Exception:  # noqa: BLE001
            self._log_cache = {"lines": [], "banner": "—", "file": "—", "age": None}

    @staticmethod
    def _set_chip(lab, text, ok=None, warn=False):
        col = "#BFD8EA"
        if ok is True:
            col = "#69F0AE"
        elif ok is False:
            col = "#FF8A80"
        elif warn:
            col = "#FFB74D"
        lab.setText(text)
        lab.setStyleSheet(
            "color:%s;background:#111923;border:1px solid #223040;"
            "border-radius:10px;padding:3px 10px;font-size:10px;font-family:Consolas;" % col)

    def refresh(self):
        try:
            self._read_log()
            lc = self._log_cache
            hb = _read_json(os.path.join(_BRIDGE, "live_heartbeat.json"), {}) or {}
            simflag = _read_json(os.path.join(_BRIDGE, "sim_mode.flag"), {}) or {}
            ds = (os.environ.get("DATA_SOURCE") or "").strip()
            if not ds:
                try:
                    with io.open(os.path.join(_BRIDGE, "data_source.flag"),
                                 encoding="utf-8", errors="ignore") as f:
                        _raw = f.read().strip()
                    try:
                        _ob = json.loads(_raw)
                        ds = str(_ob.get("mode") or _ob.get("data_source") or _raw)[:40]
                    except Exception:  # noqa: BLE001
                        ds = _raw[:40]
                except Exception:  # noqa: BLE001
                    ds = "—"
            hb_age = hb.get("age_sec")
            try:
                hb_age = max(0.0, time.time() - float(hb.get("ts") or 0))
            except Exception:  # noqa: BLE001
                hb_age = None
            hb_ok = bool(hb.get("live")) and hb_age is not None and hb_age <= 30
            self._set_chip(self.chip_src, "数据源 %s" % (ds or "—"))
            self._set_chip(self.chip_banner, "版本 %s" % (lc.get("banner") or "—"),
                           ok=lc.get("banner") not in (None, "—"))
            self._set_chip(self.chip_hb, "心跳 %s%s" % (
                "LIVE" if hb.get("live") else "OFF",
                (" · %ds" % int(hb_age)) if hb_age is not None else ""), ok=hb_ok)
            log_age = lc.get("age")
            log_txt = "—"
            if log_age is not None:
                log_txt = ("%d分" % int(log_age / 60)) if log_age >= 60 else ("%ds" % int(log_age))
            self._set_chip(self.chip_log, "日志 %s" % log_txt,
                           ok=(log_age is not None and log_age <= 600))
            try:
                acct = _read_json(os.path.join(_REPO, "data", "qmt_inner_config.json"), {}) or {}
                self._set_chip(self.chip_acct, "账户 %s · %s" % (
                    acct.get("account_id") or "—",
                    "模拟" if bool(acct.get("sim_account", False)) else "实盘"),
                    ok=not bool(acct.get("sim_account", False)),
                    warn=bool(acct.get("sim_account", False)))
            except Exception:  # noqa: BLE001
                self._set_chip(self.chip_acct, "账户 —")

            names = self._list_files()
            self._sync_cards(names)
            for n in names:
                self._cards[n].update_file(os.path.join(_BRIDGE, n))
            self.log_box.setPlainText("\n".join(lc.get("lines") or []) or "（暂无关键日志）")
            self.upd_lbl.setText("更新 %s" % time.strftime("%H:%M:%S"))
        except Exception as e:  # noqa: BLE001
            try:
                self.upd_lbl.setText("刷新异常: %s" % str(e)[:80])
            except Exception:  # noqa: BLE001
                pass
