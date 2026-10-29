# -*- coding: utf-8 -*-
"""合并持仓页（PyQt 镜像 APK HoldingsMergedFragment，2026-10-23）。

APK 对应实现：com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment
  （账户 / 做T / 解套 / 账户管理 四合一，2026-10-22 把原 持仓 / 做T / 解套 / 账户管理
   四个独立页面收敛为一个页，顶部 Tab 切换）。

本页把 PyQt 既有的 做T/解套工作台 + 账户概览 + 账户管理 收敛为一个 QTabWidget，与 APK
「合并持仓页」对齐：
  - 账户    ：账户概览（账户名 / 持仓数 / 成功率），双击账户行弹历史做T记录
  - 做T    ：复用 TradeWorkbenchTab(mode="tt")
  - 解套    ：复用 TradeWorkbenchTab(mode="un")
  - 账户管理：编辑 holdings.csv（手动录入持仓）

计算口径全部复用 smalltools/_trade_params.py（与 APK TradeTechExtras / localTRange 同口径）。
"""
import os
import sys

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QMessageBox, QTextEdit, QLabel,
)

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..", "..", "..", "smalltools")),
           os.path.normpath(os.path.join(_HERE, "..", ".."))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _trade_params as tp  # noqa: E402
from autoquant.paths import app_path  # noqa: E402


class AccountOverviewTab(QWidget):
    """账户概览（对应 APK 账户 tab）：账户名 / 持仓数 / 成功率。"""

    def __init__(self, parent=None, auto_refresh=True):
        super().__init__(parent)
        self.rows = []
        self._on_goto_manage = None
        self._loaded = False
        self._init_ui()
        if auto_refresh:
            self.refresh()
        else:
            # 2026-10-29：refresh() 要 tp.load_store()（首开 20s 级），延后到事件循环/切页时再算
            self.table.setRowCount(0)
            self.setToolTip("本页首次打开时自动加载（约数秒）")

    def ensure_loaded(self):
        if not self._loaded:
            self._loaded = True
            self.refresh()

    def _init_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.btn_refresh = QPushButton("⟳ 刷新")
        self.btn_refresh.setFixedWidth(90)
        self.btn_refresh.clicked.connect(self.refresh)
        top.addWidget(self.btn_refresh)
        self.btn_manage = QPushButton("✏ 账户管理")
        self.btn_manage.setFixedWidth(100)
        self.btn_manage.clicked.connect(self._goto_manage)
        top.addWidget(self.btn_manage)
        top.addStretch()
        root.addLayout(top)

        head = ["账户", "持仓数", "成功率"]
        self.table = QTableWidget(0, len(head))
        self.table.setHorizontalHeaderLabels(head)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.itemDoubleClicked.connect(self._on_double)
        root.addWidget(self.table)

    def refresh(self):
        self._loaded = True
        try:
            store = tp.load_store()
            rows = tp.build_rows(False, store)  # 解套侧即可拿到账户分组
            self.rows = [r for r in rows if r.get("kind") == "account"]
        except Exception as e:  # noqa: BLE001
            # 2026-10-26：启动时会自动 refresh，失败不再弹模态框（会挡住主界面）
            self.setToolTip("刷新失败: %s" % str(e)[-300:])
            self.rows = []
        self._fill()

    def _fill(self):
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            self.table.setItem(i, 0, QTableWidgetItem(str(r.get("label", ""))))
            self.table.setItem(i, 1, QTableWidgetItem(str(r.get("count", 0))))
            self.table.setItem(i, 2, QTableWidgetItem(str(r.get("rate", "—"))))

    def _on_double(self, item):
        if item is None:
            return
        row = item.row()
        if 0 <= row < len(self.rows):
            self._show_history(self.rows[row].get("label", ""),
                              self.rows[row].get("codes") or [])

    def _show_history(self, label, codes):
        """双击账户行 → 弹出该账户历史做T记录（与 APK 点「成功率」弹历史一致）。"""
        lines = []
        win = tot = 0
        try:
            for c in codes:
                recs = tp.trade_records(c)
                for rr in recs:
                    if rr.get("status") not in ("CLOSED", None, ""):
                        continue
                    pf = rr.get("profit") or rr.get("pnl") or 0
                    tot += 1
                    if (pf or 0) > 0:
                        win += 1
                    lines.append("%s %s(%s) %s %s股@%s → 配对%s 盈亏%+.2f"
                                 % (rr.get("tradeDate") or rr.get("date") or "",
                                    rr.get("stockName") or "", str(c)[-6:],
                                    rr.get("tradeType") or "T",
                                    rr.get("quantity") or "", rr.get("price") or "",
                                    rr.get("pairedPrice") or "", pf or 0))
        except Exception as e:  # noqa: BLE001
            lines.append("（读取失败: %s）" % e)
        rate = ("%.0f%%" % (win * 100.0 / tot)) if tot else "—"
        box = QMessageBox(self)
        box.setWindowTitle("%s · 成功率明细" % label)
        box.setText("%s：已配对 %d 笔，盈利 %d 笔，成功率 %s" % (label, tot, win, rate))
        box.setDetailedText("\n".join(lines[:300]) if lines else "（暂无已配对记录）")
        box.exec_()

    def _goto_manage(self):
        if callable(self._on_goto_manage):
            self._on_goto_manage()


class AccountManageTab(QWidget):
    """账户管理（对应 APK 账户管理 tab）：编辑 holdings.csv。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()
        self._load()

    def _init_ui(self):
        root = QVBoxLayout(self)
        hint = QLabel("每行一条持仓，格式：代码,数量,成本价[,买入日期YYYY-MM-DD][,名称]\n"
                      "示例：sh600519,100,1500.00,2026-01-15,贵州茅台")
        hint.setStyleSheet("color:#888;")
        root.addWidget(hint)
        self.edit = QTextEdit()
        root.addWidget(self.edit, 1)
        self.status = QLabel("")
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.btn_save = QPushButton("💾 保存")
        self.btn_save.setFixedWidth(90)
        self.btn_save.clicked.connect(self.save)
        row.addWidget(self.btn_save)
        row.addStretch()
        root.addLayout(row)

    def _load(self):
        p = app_path("holdings.csv")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as fh:
                    self.edit.setPlainText(fh.read())
            except Exception as e:  # noqa: BLE001
                self.status.setText("读取失败: %s" % e)
        else:
            self.edit.setPlainText("")

    def save(self):
        p = app_path("holdings.csv")
        text = self.edit.toPlainText()
        try:
            with open(p, "w", encoding="utf-8-sig") as fh:
                fh.write(text)
            self.status.setText("已保存到 %s" % p)
            QMessageBox.information(self, "已保存", "已写入 %s" % p)
        except Exception as e:  # noqa: BLE001
            self.status.setText("保存失败: %s" % e)
            QMessageBox.warning(self, "保存失败", str(e))


class HoldingsMergedTab(QTabWidget):
    """合并持仓页（PyQt 镜像 APK HoldingsMergedFragment）：账户 / 做T / 解套 / 账户管理。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lazy_done = set()
        self._init_ui()
        self.currentChanged.connect(self._on_tab_changed)
        # 默认停在「账户」页（不会触发 currentChanged）→ 稍后再补加载，
        # 让主窗口先完整画出来（加载要 tp.load_store()，首开 20s 级）。
        QTimer.singleShot(7000, lambda: self._ensure(self.overview))

    def _init_ui(self):
        # 账户概览（同样懒加载：构造时只搭 UI）
        self.overview = AccountOverviewTab(auto_refresh=False)
        self.addTab(self.overview, "账户")

        # 做T / 解套（复用既有 TradeWorkbenchTab，单模式）
        # 2026-10-29：auto_refresh=False —— 首次 refresh 会 load_store()（kline_store 20s 级），
        # 构造时不做，等用户真正切到该页再加载（见 _on_tab_changed）。
        from autoquant.gui.trade_tab import TradeWorkbenchTab
        self.tt_tab = TradeWorkbenchTab(mode="tt", auto_refresh=False)
        self.un_tab = TradeWorkbenchTab(mode="un", auto_refresh=False)
        self.addTab(self.tt_tab, "做T")
        self.addTab(self.un_tab, "解套")

        # 账户管理
        self.manage = AccountManageTab()
        self.addTab(self.manage, "账户管理")

        # 账户概览的「账户管理」按钮 → 跳到账户管理 tab
        self.overview._on_goto_manage = lambda: self.setCurrentWidget(self.manage)

    def _ensure(self, w):
        if w is None or id(w) in self._lazy_done:
            return
        self._lazy_done.add(id(w))
        fn = getattr(w, "ensure_loaded", None)
        if callable(fn):
            fn()

    def _on_tab_changed(self, idx):
        """2026-10-29 懒加载：某页首次被选中时才加载它的数据（首开要 load_store）。"""
        QTimer.singleShot(0, lambda: self._ensure(self.widget(idx)))  # 先画页面再加载

    def refresh_all(self):
        for w in (self.overview, self.tt_tab, self.un_tab):
            try:
                if hasattr(w, "_loaded"):
                    w._loaded = True
                w.refresh()
            except Exception:  # noqa: BLE001
                pass
