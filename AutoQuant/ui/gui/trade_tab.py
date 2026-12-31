# -*- coding: utf-8 -*-
"""做T / 解套 工作台标签页（exe 侧，2026-10-14 与 APK 同步）。

APK 对应实现：
  - com.chin.stockanalysis.strategy.trade.TTradeWorkbenchFragment   （做T tab）
  - com.chin.stockanalysis.strategy.trade.UnwindWorkbenchFragment    （解套 tab）
两端列口径一致：
  账户(持仓) | 做T/解套 | 持仓 | 成本 | 现价 | 盈亏% | 低吸 | 高抛 | 振幅% | 参数 | 备注
账户行显示「账户名   成功率 X%」（成功率点按可看历史记录），刷新按钮在顶部。

计算全部复用 smalltools/trade/trade_params.py（与 APK TradeTechExtras / localTRange 同口径）。
"""
import datetime
import os
import sys
import time

from PyQt5.QtCore import Qt, QObject, QTimer, QTime, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QMessageBox, QApplication, QLabel,
    QCheckBox, QPlainTextEdit,
)

# 2026-12-15：持仓/做T/解套页自动刷新间隔（毫秒）。只在本页可见时计时器才跑。
AUTO_REFRESH_MS = 30000
# 2026-12-20：做T/波段/解套三个子页共用一份 store+全 mode rows 缓存，
# 避免每次切换都各自 load_store_slim + build_rows + advice（首次约数秒）。
_BUNDLE_CACHE = {"key": None, "payload": None, "ts": 0.0}
_BUNDLE_TTL = 60.0     # 缓存新鲜期：期内切页直接复用，不重复起线程


def reset_bundle_cache():
    _BUNDLE_CACHE.update({"key": None, "payload": None, "ts": 0.0})


def _bundle_key():
    """持仓/QMT 实盘快照 mtime（2026-12-31 修切页延迟）。

    原键含 orders_export.json mtime，而 qmt_order_monitor 每 5s 重写它，
    导致每次切页都判缓存陈旧 → 反复起后台线程全量算 trade_params + t_position，
    表现为「波段/解套/通知/做T/账户来回切有延迟」。改为只看持仓/QMT 实盘快照。
    """
    try:
        hm = os.path.getmtime(tp.HOLDINGS)
    except OSError:
        hm = 0.0
    qm = 0.0
    try:
        from qmt import qmt_live as _ql
        qm = os.path.getmtime(_ql.EXPORT)
    except Exception:  # noqa: BLE001
        try:
            qm = os.path.getmtime(os.path.join(os.path.dirname(tp.HOLDINGS), "_qmt_live_positions.json"))
        except OSError:
            qm = 0.0
    return (hm, qm)

# 让 exe 也能 import 到 smalltools/trade/trade_params.py
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trade import trade_params as tp # noqa: E402


# 2026-12-19 用户口径：逐票 做T/解套/波段 三模式
HEAD_TT = ["账户(持仓)", "操作", "持仓", "成本", "现价", "盈亏%", "振幅%", "参数", "备注", "仓位建议"]
HEAD_UN = ["账户(持仓)", "操作", "持仓", "成本", "现价", "盈亏%", "振幅%", "参数", "备注", "仓位建议"]
HEAD_SWING = ["账户(持仓)", "操作", "持仓", "成本", "现价", "盈亏%", "振幅%", "参数", "备注", "仓位建议"]


def _timing_day_gain(snaps, cur):
    """日内自开盘最大涨幅%（做T条件概率择时输入）：有今日日K用 high/open，否则用 现价/昨收。"""
    try:
        import datetime as _dt
        if snaps:
            last = snaps[-1]
            d = str(last.get("date") or "")[:10]
            if d == _dt.date.today().isoformat():
                op = float(last.get("open") or 0)
                hi = float(last.get("high") or 0) or float(cur or 0)
                if op > 0 and hi > 0:
                    return max(0.0, (hi / op - 1.0) * 100.0)
            if len(snaps) >= 2:
                pc = float(snaps[-2].get("close") or last.get("close") or 0)
                if pc > 0 and cur:
                    return max(0.0, (float(cur) / pc - 1.0) * 100.0)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


class _TradeRefreshThread(QThread):
    """后台算做T/解套行 + 仓位建议（2026-12-18 切页卡顿修复）。

    原 refresh() 同步跑 load_store_slim + build_rows + 每行 t_position.advice，
    从做T切解套（或自动刷新）时主线程卡住数秒。这里把取数与建议全放后台线程，
    主线程只接结果回填表格。
    """
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, mode, parent=None):
        super().__init__(parent)
        self.mode = mode

    @staticmethod
    def _adv_text(snaps, r, mkt_label, bench, code, mode="manual", cost=0.0, store=None):
        try:
            from t import t_position as tpos
            a = tpos.advice(snaps, price=float(r.get("cur") or 0) or None,
                            label=mkt_label, bench=bench, code=code, mode=mode,
                            cost=cost, store=store,
                            now_hhmm=datetime.datetime.now().strftime("%H:%M"),
                            day_max_gain_pct=_timing_day_gain(snaps, r.get("cur")))
            if a.get("ok"):
                pct = float(a.get("sell_pct") or 0)
                leg = ("卖%d成" % round(pct * 10)) if pct > 0 else "不动"
                _ex = ""
                try:
                    _eh = tpos.exit_high_plan(snaps, price=float(r.get("cur") or 0) or None,
                                              qty=int(r.get("qty") or 0), mkt_snaps=bench,
                                              code=code)
                    if _eh.get("ok"):
                        _ex = "\n" + _eh.get("line", "")
                except Exception:  # noqa: BLE001
                    pass
                return "%s %s\n%s%s" % (a["action_cn"], leg,
                                       a.get("t_plan", {}).get("line", "") or
                                       "；".join(a.get("reasons") or [])[:24], _ex)
        except Exception:  # noqa: BLE001
            pass
        return "—"

    def run(self):
        try:
            store = tp.load_store_slim(tp.needed_codes())
            bench = ((store.get("sh000001") or {}).get("snaps") or [])
            try:
                from market import market_env as _me
                mkt_label = _me.state3(bench).get("label") or "中线"
            except Exception:  # noqa: BLE001
                mkt_label = "中线"
            # 一次算全三种 mode，三个子页共享；切换时不再各自重复读分片/算建议
            rows_tt = tp.build_rows(True, store, only_mode="tt")
            rows_un = tp.build_rows(False, store, only_mode="un")
            rows_sw = tp.build_rows(True, store, only_mode="swing")
            adv_map = {}
            for r in rows_tt + rows_un + rows_sw:
                code = str(r.get("code") or "")
                if not code or code in adv_map or r.get("kind") == "account":
                    continue
                full = tp.full_code(code)
                snaps = ((store.get(full) or {}).get("snaps") or [])
                adv_map[code] = self._adv_text(snaps, r, mkt_label, bench, code,
                                               mode=str(r.get("mode") or "manual"),
                                               cost=float(r.get("cost") or 0),
                                               store=store)
            mkt_txt = ""
            try:
                from market import market_support as ms
                rs = ms.current(store) or {}
                if rs.get("nearest_support"):
                    mkt_txt = ("大盘 %.0f｜最近强支撑 %.0f（%s）距 %.1f%%｜偏向 %+.2f｜%s"
                               % (rs["cur"], rs["nearest_support"], rs["support_type"],
                                  rs["dist_pct"], rs["bias"], rs.get("trend", "")))
                else:
                    mkt_txt = ("大盘 %.0f｜下方无支撑（破位）｜偏向 %+.2f"
                               % (rs["cur"], rs["bias"]))
            except Exception:  # noqa: BLE001
                mkt_txt = ""
            payload = {"store": store, "bench": bench, "mkt_label": mkt_label,
                       "rows_tt": rows_tt, "rows_un": rows_un, "rows_swing": rows_sw,
                       "adv_map": adv_map, "mkt_txt": mkt_txt}
            self.done.emit(payload)
        except Exception as e:  # noqa: BLE001
            self.failed.emit("%s: %s" % (type(e).__name__, e))


class _BundleBus(QObject):
    """主线程总线：后台算完一次，广播给三个子页（做T/波段/解套共用一份）。"""
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.thread = None

    def publish(self, payload):
        _BUNDLE_CACHE.update({"key": _bundle_key(), "payload": payload,
                              "ts": time.time()})
        self.thread = None
        self.done.emit(payload)

    def publish_failed(self, msg):
        self.thread = None
        self.failed.emit(msg)


_BUS = None


def _bus():
    global _BUS
    if _BUS is None:
        _BUS = _BundleBus()
    return _BUS


def _start_bundle():
    """启动/复用一个后台加载线程（三页共享，避免并发重复计算）。"""
    bus = _bus()
    th = bus.thread
    if th is not None and th.isRunning():
        return
    t = _TradeRefreshThread("both")
    bus.thread = t
    t.done.connect(bus.publish)
    t.failed.connect(bus.publish_failed)
    t.start()


class TradeWorkbenchTab(QWidget):
    """做T / 解套 工作台（exe）。"""

    def __init__(self, parent=None, mode="both", auto_refresh=False, show_refresh=True):
        super().__init__(parent)
        self.mode = mode  # "both" | "tt" | "un"
        self.store = None
        self.rows_tt = []
        self.rows_un = []
        self.rows_swing = []
        self._loaded = False
        self._show_refresh = show_refresh
        self._last_auto_ts = 0.0
        self._loading = False
        self._rows_loaded = False
        self._init_ui()
        _bus().done.connect(self._apply_refresh)
        _bus().failed.connect(self._apply_failed)
        self.btn_refresh.setToolTip("重新计算本页（手动刷新）")

    def ensure_loaded(self):
        """切到本页时：缓存新鲜直接套用；否则先立刻填本地持仓再后台更新。"""
        if not self._loaded:
            self.refresh()

    def showEvent(self, ev):
        super().showEvent(ev)
        # 2026-12-25：切页立刻显示（走缓存/本地持仓占位 + 后台线程），不再空白等结果
        self.ensure_loaded()

    # ───────────── UI ─────────────
    def _init_ui(self):
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedWidth(90)
        self.btn_refresh.clicked.connect(lambda *_: self.refresh(force=True))
        # 大盘支撑位说明（与 APK/PC _market_support 同口径，每日计算；点刷新后更新）
        self.market_label = QLabel("大盘支撑：—")
        top.addWidget(self.market_label)
        self.lbl = QLabel("最近刷新 —")
        self.lbl.setStyleSheet("color:#8A8F98; font-size:15px;")
        top.addWidget(self.lbl)
        top.addStretch()
        if self._show_refresh:
            top.addWidget(self.btn_refresh)
        root.addLayout(top)

        self.tabs = QTabWidget()
        self.table_tt = self._make_table(HEAD_TT)
        self.table_un = self._make_table(HEAD_UN)
        self.table_swing = self._make_table(HEAD_SWING)
        if self.mode in ("both", "tt"):
            self.tabs.addTab(self.table_tt, "做T")
        if self.mode in ("both", "un"):
            self.tabs.addTab(self.table_un, "解套")
        if self.mode in ("both", "swing"):
            self.tabs.addTab(self.table_swing, "波段")
        root.addWidget(self.tabs)

    def _make_table(self, head):
        t = QTableWidget(0, len(head))
        t.setHorizontalHeaderLabels(head)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setWordWrap(True)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        t.itemDoubleClicked.connect(self._on_item_double_clicked)
        t.setSpan(0, 0, 0, 0)
        return t

    # ───────────── 数据 ─────────────
    def refresh(self, force=False):
        """切页/刷新：缓存或本地持仓先出表（毫秒级），再后台补算建议（2026-12-25）。"""
        self._loaded = True
        key = _bundle_key()
        payload = _BUNDLE_CACHE.get("payload")
        same = payload is not None and _BUNDLE_CACHE.get("key") == key
        if not force and same:
            self._apply_refresh(payload)
            if time.time() - float(_BUNDLE_CACHE.get("ts") or 0) < _BUNDLE_TTL:
                return
        elif not self._rows_loaded:
            self._quick_fill()
        if getattr(self, "_loading", False) and not force:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("刷新中…")
        _start_bundle()

    def _quick_rows(self):
        """本地 holdings.json 直接出股票行（不联网、不算建议）——切页首帧立即有内容。"""
        out = {"tt": [], "un": [], "swing": []}
        try:
            hs = tp.load_holdings() or []
        except Exception:  # noqa: BLE001
            hs = []
        by_acc = {}
        for h in hs:
            if not isinstance(h, dict) or not str(h.get("code") or ""):
                continue
            by_acc.setdefault(h.get("account") or "main", []).append(h)
        for m in ("tt", "un", "swing"):
            for acc, arr0 in by_acc.items():
                arr = [h for h in arr0
                       if str(h.get("mode") or "").strip().lower() == m]
                if not arr:
                    continue
                try:
                    lab = tp.account_label(acc)
                except Exception:  # noqa: BLE001
                    lab = acc
                out[m].append({"kind": "account", "label": lab, "count": len(arr),
                               "rate": "—", "codes": [x.get("code") for x in arr]})
                for h in arr:
                    out[m].append({
                        "kind": "row", "name": h.get("name") or h.get("code"),
                        "code": h.get("code"),
                        "qty": int(float(h.get("qty") or 0)),
                        "cost": float(h.get("avg") or 0), "cur": 0.0, "pnl": 0.0,
                        "amp": "…", "action": "…", "params": "…", "note": "…",
                        "live": bool(h.get("live")), "mode": m, "_quick": True})
        return out

    def _quick_fill(self):
        try:
            qr = self._quick_rows()
            if self.mode in ("both", "tt"):
                self.rows_tt = qr["tt"]
                self._fill(self.table_tt, self.rows_tt, HEAD_TT)
            if self.mode in ("both", "un"):
                self.rows_un = qr["un"]
                self._fill(self.table_un, self.rows_un, HEAD_UN)
            if self.mode in ("both", "swing"):
                self.rows_swing = qr["swing"]
                self._fill(self.table_swing, self.rows_swing, HEAD_SWING)
        except Exception:  # noqa: BLE001
            pass

    def _apply_refresh(self, payload):
        self._loading = False
        self._rows_loaded = True
        try:
            self.store = payload.get("store") or {}
            self._bench = payload.get("bench") or []
            self._mkt_label = payload.get("mkt_label") or "中线"
            self._adv_cache = dict(payload.get("adv_map") or {})
            if self.mode in ("both", "tt"):
                self.rows_tt = payload.get("rows_tt") or []
                self._fill(self.table_tt, self.rows_tt, HEAD_TT)
            if self.mode in ("both", "un"):
                self.rows_un = payload.get("rows_un") or []
                self._fill(self.table_un, self.rows_un, HEAD_UN)
            if self.mode in ("both", "swing"):
                self.rows_swing = payload.get("rows_swing") or []
                self._fill(self.table_swing, self.rows_swing, HEAD_SWING)
            txt = payload.get("mkt_txt")
            if txt:
                self.market_label.setText(txt)
            self.lbl.setText("最近刷新 %s" % QTime.currentTime().toString("HH:mm:ss"))
        except Exception as e:  # noqa: BLE001
            self._apply_failed(str(e))
            return
        finally:
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("刷新")

    def _apply_failed(self, msg):
        """失败保留旧表，仅提示原因（不弹窗）。"""
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText("刷新")
        self.btn_refresh.setToolTip("刷新失败: %s" % str(msg)[-300:])
        self.setToolTip("刷新失败: %s" % str(msg)[-300:])

    def _refresh_market_label(self):
        """顶部显示大盘支撑位与偏向（贴近强支撑→低吸可积极；破位→谨慎）。"""
        try:
            from market import market_support as ms 
            r = ms.current(self.store)
            if r.get("nearest_support"):
                self.market_label.setText(
                    "大盘 %.0f｜最近强支撑 %.0f（%s）距 %.1f%%｜偏向 %+.2f｜%s"
                    % (r["cur"], r["nearest_support"], r["support_type"],
                       r["dist_pct"], r["bias"], r.get("trend", "")))
            else:
                self.market_label.setText("大盘 %.0f｜下方无支撑（破位）｜偏向 %+.2f"
                                         % (r["cur"], r["bias"]))
        except Exception as e:  # noqa: BLE001
            self.market_label.setText("大盘支撑：—（%s）" % e)

    def _adv_text(self, r):
        """仓位建议（2026-11-02）：高位大胆多卖 / 下跌趋势不长期持有 / 确定上涨少卖防踏空。"""
        if r.get("_quick"):
            return "…"
        code = str(r.get("code") or "")
        cache = getattr(self, "_adv_cache", None)
        if cache is None:
            cache = self._adv_cache = {}
        if code in cache:
            return cache[code]
        txt = "—"
        try:
            from t import t_position as tpos 
            snaps = ((getattr(self, "store", {}) or {}).get(tp.full_code(code)) or {}).get("snaps") or []
            a = tpos.advice(snaps, price=float(r.get("cur") or 0) or None,
                            label=getattr(self, "_mkt_label", "中线"),
                            bench=getattr(self, "_bench", []), code=code,
                            mode=str(r.get("mode") or "manual"),
                            cost=float(r.get("cost") or 0),
                            store=getattr(self, "store", None),
                            now_hhmm=datetime.datetime.now().strftime("%H:%M"),
                            day_max_gain_pct=_timing_day_gain(snaps, r.get("cur")))
            if a.get("ok"):
                pct = float(a.get("sell_pct") or 0)
                leg = ("卖%d成" % round(pct * 10)) if pct > 0 else "不动"
                _ex = ""
                try:
                    _eh = tpos.exit_high_plan(snaps, price=float(r.get("cur") or 0) or None,
                                              qty=int(r.get("qty") or 0),
                                              mkt_snaps=getattr(self, "_bench", None), code=code)
                    if _eh.get("ok"):
                        _ex = "\n" + _eh.get("line", "")
                except Exception:  # noqa: BLE001
                    pass
                txt = "%s %s\n%s%s" % (a["action_cn"], leg,
                                       a.get("t_plan", {}).get("line", "") or
                                       "；".join(a.get("reasons") or [])[:24], _ex)
        except Exception:  # noqa: BLE001
            pass
        cache[code] = txt
        return txt

    def _fill(self, table, rows, head):
        table.setRowCount(len(rows))
        table.clearSpans()
        for i, r in enumerate(rows):
            if r.get("kind") == "account":
                item = QTableWidgetItem("%s　(%d只)　　做T成功率 %s"
                                        % (r["label"], r["count"], r["rate"]))
                item.setBackground(QColor("#FFF3E0"))
                f = QFont()
                f.setBold(True)
                item.setFont(f)
                table.setItem(i, 0, item)
                table.setSpan(i, 0, 1, len(head))
                table.setRowHeight(i, 28)
                continue
            action = r["action"]
            _live_tag = " ·实盘" if r.get("live") else ""
            if r.get("_quick"):
                vals = [
                    "%s(%s)%s" % (r["name"], r["code"], _live_tag),
                    "…", str(r["qty"]), "%.2f" % r["cost"],
                    "…", "…", "…", "…", "…", "…",
                ]
            else:
                vals = [
                    "%s(%s)%s" % (r["name"], r["code"], _live_tag),
                    action,
                    str(r["qty"]),
                    "%.2f" % r["cost"],
                    "%.2f" % r["cur"],
                    "%.2f" % r["pnl"],
                    r["amp"],
                    r["params"],
                    r["note"],
                    self._adv_text(r),
                ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 5:  # 盈亏%：涨红跌绿
                    try:
                        it.setForeground(QColor("#D32F2F" if float(v) >= 0 else "#2E7D32"))
                    except Exception:
                        pass
                table.setItem(i, c, it)

    # ───────────── 交互 ─────────────
    def _on_item_double_clicked(self, item):
        """双击「参数」或「备注」列 → 复制全文；双击**账户行** → 弹该账户历史做T记录。"""
        if item is None:
            return
        col = item.column()
        if col in (7, 8):
            QApplication.clipboard().setText(item.text() or "")
            return
        table = item.tableWidget()
        row = item.row()
        rows = (self.rows_tt if table is self.table_tt else
                (self.rows_swing if table is getattr(self, "table_swing", None) else self.rows_un))
        if 0 <= row < len(rows) and rows[row].get("kind") == "account":
            self.show_account_history(rows[row]["label"], rows[row].get("codes") or [])

    def show_account_history(self, label, codes):
        """双击账户行 → 弹出该账户历史做T记录（与 APK 点「成功率」弹历史一致）。"""
        lines = []
        win = tot = 0
        try:
            from trade import trade_params as _tp 
            for c in codes:
                recs = _tp.trade_records(c)
                for r in recs:
                    if r.get("status") != "CLOSED":
                        continue
                    pf = r.get("profit") or r.get("pnl") or 0
                    tot += 1
                    if (pf or 0) > 0:
                        win += 1
                    lines.append("%s %s(%s) %s %s股@%s → 配对%s 盈亏%+.2f"
                                 % (r.get("tradeDate") or r.get("date") or "",
                                    r.get("stockName") or "", str(c)[-6:],
                                    r.get("tradeType") or "T",
                                    r.get("quantity") or "", r.get("price") or "",
                                    r.get("pairedPrice") or "", pf or 0))
        except Exception as e:  # noqa: BLE001
            lines.append("（读取失败: %s）" % e)
        rate = ("%.0f%%(n=%d)" % (win * 100.0 / tot, tot)) if tot >= 3 else ("样本不足(n=%d)" % tot) if tot else "—"
        box = QMessageBox(self)
        box.setWindowTitle("%s · 做T成功率明细" % label)
        box.setText("%s：已配对 %d 笔，盈利 %d 笔，做T成功率 %s" % (label, tot, win, rate))
        box.setDetailedText("\n".join(lines[:300]) if lines else "（暂无已配对记录）")
        box.exec_()
