# -*- coding: utf-8 -*-
"""实盘监控页（exe 内页；2026-10-27 新增，参考 vnpy 自带交易终端的布局）

出处（UI 结构与数据来源都对齐 vnpy，命名沿用其对象名）：
- 交易终端布局：vnpy 自带 `vnpy/trader/ui/mainwindow.py :: MainWindow`
  （上=账户/连接状态，中=持仓/委托/成交 三张监控表，下=日志）
  → 本页保留「三表 + 状态 + 日志」，但不内嵌 vnpy 原生窗口（避免两套 QApplication）。
- 引擎/网关：`vnpy/trader/engine.py :: MainEngine` + `vnpy/gateway/ctp.py :: CtpGateway`
  → 封装在 `smalltools/live/vnpy_broker.py :: VnpyTrader`
  （同名接口来自我们已删的 `ui/vnpy_integration.py :: VnpyTrader`）
- 对象字段：`vnpy/trader/object.py` 的 OrderData / TradeData / PositionData / AccountData

**与「自动交易」页的分工**
- 「自动交易」= 策略层（选股→建仓计划→自动执行/模拟盘）
- 本页 = 执行层监控（真实柜台的持仓/委托/成交/撤单），两者互补、不重叠。

配置文件：`AutoQuant/data/_vnpy_cfg.json`（缺省不存在 → 未配置状态，不影响其它页面）。
"""
import json
import os
import sys

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                             QPushButton, QTableWidget, QTableWidgetItem, QTabWidget,
                             QTextEdit, QVBoxLayout, QWidget)

_HERE = os.path.dirname(os.path.abspath(__file__))
SMALLTOOLS = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "smalltools")
if SMALLTOOLS not in sys.path:
    sys.path.insert(0, SMALLTOOLS)


def vnpy_available():
    """模块级探测（供 app.py 决定要不要挂这一页）：vnpy 是否可用（未装不影响其它功能）。"""
    try:
        from live.vnpy_broker import available
        return bool(available())
    except Exception:  # noqa: BLE001
        return False


class _ConnectWorker(QThread):
    done = pyqtSignal(bool, str)

    def __init__(self, trader, parent=None):
        super().__init__(parent)
        self.trader = trader

    def run(self):
        try:
            ok = self.trader.connect()
            self.done.emit(bool(ok), self.trader.status)
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, "%s: %s" % (type(e).__name__, e))


class LiveTab(QWidget):
    """自动交易 → 实盘监控"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.trader = None
        self.worker = None
        self.timer = None
        self._build()

    # ── UI ──
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("实盘监控（期货 CTP 柜台 · vnpy MainEngine）")
        title.setStyleSheet("font-size:15px;font-weight:bold;")
        head.addWidget(title)
        head.addStretch()

        self.auto_chk = QCheckBox("自动刷新 3s")
        self.auto_chk.setChecked(True)
        self.auto_chk.clicked.connect(self._toggle_timer)
        head.addWidget(self.auto_chk)

        self.connect_btn = QPushButton("🔌 连接")
        self.connect_btn.clicked.connect(self.connect_broker)
        head.addWidget(self.connect_btn)

        self.disconnect_btn = QPushButton("⏏ 断开")
        self.disconnect_btn.setEnabled(False)
        self.disconnect_btn.clicked.connect(self.disconnect_broker)
        head.addWidget(self.disconnect_btn)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        head.addWidget(self.refresh_btn)

        self.cancel_btn = QPushButton("✖ 撤单（选中委托）")
        self.cancel_btn.clicked.connect(self.cancel_selected)
        head.addWidget(self.cancel_btn)
        root.addLayout(head)

        self.status = QLabel("状态：未连接")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(
            "background:#1e2530;color:#d7dee8;border-radius:6px;padding:8px;")
        root.addWidget(self.status)

        hint = QLabel("用途：**期货实盘监控**（后续实盘走这条 CTP 通道，不经过 vnpy 的图形终端，"
                      "只借它的 MainEngine + CtpGateway）。A 股实盘在 自动交易 → QMT 持仓/委托/成交。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#888;")
        root.addWidget(hint)

        self.tabs = QTabWidget()
        self.pos_table = self._make_table(
            ["合约", "方向", "持仓", "冻结", "均价", "昨仓", "浮动盈亏"])
        self.order_table = self._make_table(
            ["报单号", "合约", "方向", "开平", "价格", "数量", "已成交", "状态", "时间"])
        self.trade_table = self._make_table(
            ["成交号", "合约", "方向", "开平", "价格", "数量", "时间"])
        self.tabs.addTab(self.pos_table, "📦 持仓")
        self.tabs.addTab(self.order_table, "委托")
        self.tabs.addTab(self.trade_table, "🧾 成交")
        root.addWidget(self.tabs, 1)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.setFont(QFont("Consolas", 9))
        self.log.setPlainText(
            "说明：\n"
            "· 引擎 vnpy MainEngine + CtpGateway（期货柜台）；股票柜台需 vnpy_xtp / vnpy_tora 插件。\n"
            "· 配置文件 AutoQuant/data/_vnpy_cfg.json：\n"
            '  {"gateway":"ctp","setting":{"用户名":"","密码":"","经纪商代码":"9999",'
            '"交易服务器":"tcp://...","行情服务器":"tcp://...","产品名称":"","授权编码":""}}\n'
            "· 本页只做执行层监控；选股/建仓策略在「自动交易」页。")
        root.addWidget(self.log)

        # 2026-12-08 用户实测「本机没安装 vnpy」：不再等用户点「连接」才弹窗，
        # 进页直接给出常驻提示并禁用连接钮（A 股实盘走 QMT，不需要 vnpy）。
        if not self._vnpy_available():
            self.connect_btn.setEnabled(False)
            self.status.setText("状态：未安装 vnpy（本页暂不可用）")
            self.status.setStyleSheet(
                "background:#3a2f12;color:#f0c36d;border-radius:6px;padding:8px;")
            banner = QLabel(
                "⚠ 本机未安装 vnpy —— 本页只服务**期货 CTP 柜台**。A 股实盘请用"
                "「自动交易 → QMT 持仓/委托/成交」。如需启用本页：\n"
                "pip install vnpy vnpy_ctp，然后在 AutoQuant/data/_vnpy_cfg.json 填账户信息，重启 exe。")
            banner.setWordWrap(True)
            banner.setStyleSheet(
                "background:#1e2530;color:#c9d4e2;border-left:3px solid #f0c36d;padding:8px;")
            idx = root.indexOf(self.status)
            root.insertWidget(idx + 1, banner)

    def _vnpy_available(self):
        try:
            from live.vnpy_broker import available
            return bool(available())
        except Exception:  # noqa: BLE001
            return False

    def _make_table(self, headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setAlternatingRowColors(True)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(headers) - 1, QHeaderView.Stretch)
        return t

    def _append_log(self, s):
        self.log.append(str(s))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    # ── 连接 ──
    def connect_broker(self):
        try:
            from live.vnpy_broker import VnpyTrader, available, load_cfg, CFG_PATH
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "不可用", "vnpy 通道模块加载失败：%s" % e)
            return
        if not available():
            QMessageBox.information(
                self, "vnpy 未安装",
                "本机没装 vnpy：\n  pip install vnpy vnpy_ctp\n"
                "装好后重开本页即可连接 CTP 模拟/实盘柜台。")
            return
        cfg = load_cfg()
        if not (cfg.get("setting") or {}).get("用户名"):
            QMessageBox.information(
                self, "还没配置账户",
                "请先创建/填写：\n%s\n\n当前未配置账号，页面其它功能不受影响。" % CFG_PATH)
            if not os.path.exists(CFG_PATH):
                self._write_cfg_template(CFG_PATH)
            return
        self.connect_btn.setEnabled(False)
        self.status.setText("状态：正在连接 %s …" % (cfg.get("gateway") or "ctp"))
        self.trader = self.trader or VnpyTrader(log=self._append_log)
        self.worker = _ConnectWorker(self.trader, self)
        self.worker.done.connect(self._on_connected)
        self.worker.start()

    def _write_cfg_template(self, path):
        tpl = {"gateway": "ctp",
               "setting": {"用户名": "", "密码": "", "经纪商代码": "9999",
                           "交易服务器": "tcp://180.168.146.187:10130",
                           "行情服务器": "tcp://180.168.146.187:10131",
                           "产品名称": "", "授权编码": "", "柜台环境": "实盘"}}
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(tpl, f, ensure_ascii=False, indent=1)
            self._append_log("已生成配置模板：%s" % path)
        except OSError as e:
            self._append_log("生成配置模板失败: %s" % e)

    def _on_connected(self, ok, msg):
        self.connect_btn.setEnabled(True)
        self.disconnect_btn.setEnabled(bool(ok))
        self.status.setText("状态：%s" % msg)
        self._append_log(msg)
        if ok:
            self._toggle_timer(True)

    def disconnect_broker(self):
        if self.trader:
            try:
                self.trader.close()
            except Exception as e:  # noqa: BLE001
                self._append_log("断开失败: %s" % e)
        self.disconnect_btn.setEnabled(False)
        self.connect_btn.setEnabled(True)
        self.status.setText("状态：已断开")
        if self.timer:
            self.timer.stop()

    def _toggle_timer(self, on=None):
        if on is None:
            on = self.auto_chk.isChecked()
        if on:
            if self.timer is None:
                self.timer = QTimer(self)
                self.timer.timeout.connect(self.refresh)
            self.timer.start(3000)
        elif self.timer:
            self.timer.stop()

    # ── 刷新 ──
    def refresh(self):
        if not self.trader:
            return
        try:
            snap = self.trader.snapshot()
        except Exception as e:  # noqa: BLE001
            if self.timer:
                self.timer.stop()
            self._append_log("刷新失败（已停自动刷新）: %s" % e)
            self.status.setText("状态：刷新异常 %s: %s" % (type(e).__name__, e))
            return
        self.status.setText("状态：%s ｜ 网关 %s ｜ 更新 %s"
                            % (snap.get("status") or "—", snap.get("gateway") or "—",
                               snap.get("updated_at") or "—"))
        acc = snap.get("account") or {}
        if acc:
            self.status.setText(self.status.text() +
                                " ｜ 权益 %.0f 可用 %.0f 保证金 %.0f 盈亏 %.0f"
                                % (acc.get("balance", 0), acc.get("available", 0),
                                   acc.get("margin", 0), acc.get("pnl", 0)))
        self._fill(self.pos_table,
                   [[p.get("symbol"), p.get("direction"), "%.0f" % p.get("volume", 0),
                     "%.0f" % p.get("frozen", 0), "%.3f" % p.get("price", 0),
                     "%.0f" % p.get("yd_volume", 0), "%.0f" % p.get("pnl", 0)]
                    for p in snap.get("positions") or []])
        self._fill(self.order_table,
                   [[o.get("vt_orderid"), o.get("symbol"), o.get("direction"),
                     o.get("offset"), "%.3f" % o.get("price", 0), "%.0f" % o.get("volume", 0),
                     "%.0f" % o.get("traded", 0), o.get("status"), o.get("time")]
                    for o in snap.get("orders") or []])
        self._fill(self.trade_table,
                   [[t.get("tradeid"), t.get("symbol"), t.get("direction"), t.get("offset"),
                     "%.3f" % t.get("price", 0), "%.0f" % t.get("volume", 0), t.get("time")]
                    for t in snap.get("trades") or []])

    def _fill(self, table, rows):
        table.setRowCount(0)
        for r in rows:
            i = table.rowCount()
            table.insertRow(i)
            for j, v in enumerate(r):
                it = QTableWidgetItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                table.setItem(i, j, it)

    # ── 撤单 ──
    def cancel_selected(self):
        if not self.trader:
            return
        row = self.order_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "提示", "先在「委托」里选中一行")
            return
        item = self.order_table.item(row, 0)
        vt_orderid = item.text() if item else ""
        try:
            ok = self.trader.cancel_order(vt_orderid)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "撤单失败", str(e)[:300])
            return
        self._append_log("撤单 %s → %s" % (vt_orderid, "已提交" if ok else "失败"))

    def refreshWorkbench(self):
        if self.trader:
            self.refresh()

    # ── 退出 ──
    def closeEvent(self, ev):
        """先停轮询、等连接线程退出，再关引擎——否则 QThread 还在跑就析构会崩。"""
        try:
            if self.timer:
                self.timer.stop()
            if self.worker and self.worker.isRunning():
                self.worker.wait(2000)
        finally:
            self.disconnect_broker()
        ev.accept()
