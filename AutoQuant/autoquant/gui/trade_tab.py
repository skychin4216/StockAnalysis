# -*- coding: utf-8 -*-
"""做T / 解套 工作台标签页（exe 侧，2026-10-14 与 APK 同步）。

APK 对应实现：
  - com.chin.stockanalysis.strategy.trade.TTradeWorkbenchFragment   （做T tab）
  - com.chin.stockanalysis.strategy.trade.UnwindWorkbenchFragment    （解套 tab）
两端列口径一致：
  账户(持仓) | 做T/解套 | 持仓 | 成本 | 现价 | 盈亏% | 低吸 | 高抛 | 振幅% | 参数 | 备注
账户行显示「账户名   成功率 X%」（成功率点按可看历史记录），刷新按钮在顶部。

计算全部复用 smalltools/_trade_params.py（与 APK TradeTechExtras / localTRange 同口径）。
"""
import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QMessageBox, QApplication, QLabel
)

# 让 exe 也能 import 到 smalltools/_trade_params.py
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _trade_params as tp  # noqa: E402


HEAD_TT = ["账户(持仓)", "操作", "持仓", "成本", "现价", "盈亏%", "振幅%", "参数", "备注", "仓位建议"]
HEAD_UN = ["账户(持仓)", "操作", "持仓", "成本", "现价", "盈亏%", "振幅%", "参数", "备注", "仓位建议"]


class TradeWorkbenchTab(QWidget):
    """做T / 解套 工作台（exe）。"""

    def __init__(self, parent=None, mode="both", auto_refresh=True):
        super().__init__(parent)
        self.mode = mode  # "both" | "tt" | "un"
        self.store = None
        self.rows_tt = []
        self.rows_un = []
        self._loaded = False
        self._init_ui()
        if auto_refresh:
            self.refresh()
        else:
            # 2026-10-29：启动提速 —— 做T/解套首次 refresh 要 load_store()（首开 20s 级），
            # 放到页面首次被选中时再加载，别拖住主窗口。
            self.btn_refresh.setToolTip("本页首次打开时自动加载（约数秒）")

    def ensure_loaded(self):
        """懒加载入口：被选中/显示时调用，只加载一次。"""
        if not self._loaded:
            self._loaded = True
            self.refresh()

    # ───────────── UI ─────────────
    def _init_ui(self):
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedWidth(90)
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        # 大盘支撑位说明（与 APK/PC _market_support 同口径，每日计算）
        self.market_label = QLabel("大盘支撑：计算中…")
        top.addWidget(self.market_label)
        top.addStretch()
        root.addLayout(top)

        self.tabs = QTabWidget()
        self.table_tt = self._make_table(HEAD_TT)
        self.table_un = self._make_table(HEAD_UN)
        if self.mode in ("both", "tt"):
            self.tabs.addTab(self.table_tt, "做T")
        if self.mode in ("both", "un"):
            self.tabs.addTab(self.table_un, "解套")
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
    def refresh(self):
        self._loaded = True
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("刷新中…")
        QApplication.processEvents()
        try:
            self.store = tp.load_store()
            # 仓位建议用的大盘三态（2026-11-02）：跌透/中线/强势，决定"敢卖多狠"
            self._bench = ((self.store.get("sh000001") or {}).get("snaps") or [])
            try:
                import _market_env as _me
                self._mkt_label = _me.state3(self._bench).get("label") or "中线"
            except Exception:  # noqa: BLE001
                self._mkt_label = "中线"
            self._adv_cache = {}
            if self.mode in ("both", "tt"):
                self.rows_tt = tp.build_rows(True, self.store)
                self._fill(self.table_tt, self.rows_tt, HEAD_TT)
            if self.mode in ("both", "un"):
                self.rows_un = tp.build_rows(False, self.store)
                self._fill(self.table_un, self.rows_un, HEAD_UN)
            self._refresh_market_label()
        except Exception as e:  # noqa: BLE001
            # 2026-10-26：启动自动刷新失败不弹窗，悬浮提示原因
            self.btn_refresh.setToolTip("刷新失败: %s" % str(e)[-300:])
            self.setToolTip("刷新失败: %s" % str(e)[-300:])
        finally:
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("刷新")

    def _refresh_market_label(self):
        """顶部显示大盘支撑位与偏向（贴近强支撑→低吸可积极；破位→谨慎）。"""
        try:
            import _market_support as ms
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
        code = str(r.get("code") or "")
        cache = getattr(self, "_adv_cache", None)
        if cache is None:
            cache = self._adv_cache = {}
        if code in cache:
            return cache[code]
        txt = "—"
        try:
            import _t_position as tpos
            snaps = ((getattr(self, "store", {}) or {}).get(tp.full_code(code)) or {}).get("snaps") or []
            a = tpos.advice(snaps, price=float(r.get("cur") or 0) or None,
                            label=getattr(self, "_mkt_label", "中线"),
                            bench=getattr(self, "_bench", []), code=code)
            if a.get("ok"):
                txt = "%s %d成\n%s" % (a["action_cn"], round(a["sell_pct"] * 10),
                                       "；".join(a.get("reasons") or [])[:24])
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
            vals = [
                "%s(%s)" % (r["name"], r["code"]),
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
        rows = self.rows_tt if table is self.table_tt else self.rows_un
        if 0 <= row < len(rows) and rows[row].get("kind") == "account":
            self.show_account_history(rows[row]["label"], rows[row].get("codes") or [])

    def show_account_history(self, label, codes):
        """双击账户行 → 弹出该账户历史做T记录（与 APK 点「成功率」弹历史一致）。"""
        lines = []
        win = tot = 0
        try:
            import _trade_params as _tp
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
