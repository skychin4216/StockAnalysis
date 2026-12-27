# -*- coding: utf-8 -*-
"""因子研究页（exe 内页；2026-10-27 新增）

移植自 Qlib 的方法论（**不是** import qlib）：
- 因子集：microsoft/qlib → `qlib/contrib/data/loader.py :: Alpha158DL.get_feature_config()`（158 个）
  本仓库实现：`smalltools/ai/alpha158.py`（纯 pandas，数据用 `data/kline_store.json`）
- 因子体检：`qlib/contrib/report/analysis_position/score_ic.py :: IC` +
  `qlib/contrib/evaluate.py :: pred_ic / pred_icir` → `smalltools/factor_ic.py`
- ML 排序选股：`qlib/contrib/model/gbdt.py :: LGBModel` +
  `qlib/contrib/strategy/signal_strategy.py :: TopkDropoutStrategy` → `smalltools/ai/lgb_rank.py`

本页只做展示与触发，算法全部在 smalltools（与守护/CLI 同一份实现）。
"""
import os
import sys
import traceback

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
                             QSpinBox, QComboBox, QTableWidget, QTableWidgetItem,
                             QTabWidget, QTextEdit, QVBoxLayout, QWidget)
from ui.gui.gui_kit import DARK, apk_pool_bar
from ui import board_search as BS

SMALLTOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "smalltools")
if SMALLTOOLS not in sys.path:
    sys.path.insert(0, SMALLTOOLS)
try:
    from util import bootstrap as _bs_path 
    _bs_path.ensure_path()
except Exception:
    pass


class _ICWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, sample, label, start, parent=None):
        super().__init__(parent)
        self.sample, self.label, self.start = sample, label, start

    def run(self):
        try:
            from bt import factor_ic as FIC 
            rep, meta = FIC.run(
                sample=self.sample, label=self.label, start=self.start,
                log=lambda s: self.progress.emit(s),
                out_md=os.path.join("docs", "选股思路", "02_量化模型与系统",
                                    "Alpha158因子体检.md"))
            self.done.emit({"rep": rep, "meta": meta})
        except Exception as e:  # noqa: BLE001
            self.failed.emit("%s: %s\n%s" % (type(e).__name__, e, traceback.format_exc(limit=4)))


class _MLWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, sample, label, topk, n_drop, rebalance, parent=None):
        super().__init__(parent)
        self.args = dict(sample=sample, label=label, topk=topk,
                         n_drop=n_drop, rebalance=rebalance)

    def run(self):
        try:
            from ai import lgb_rank as ML 
            res = ML.run(log=lambda s: self.progress.emit(s), **self.args)
            self.done.emit(res)
        except Exception as e:  # noqa: BLE001
            self.failed.emit("%s: %s\n%s" % (type(e).__name__, e, traceback.format_exc(limit=4)))


class FactorTab(QWidget):
    """量化选股 → 我的工作台 → 因子研究"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ic_worker = None
        self.ml_worker = None
        self._rep = None
        self._build()

    # ── UI ──
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # 2026-12-27：对齐 APK：埋伏 | 持仓成分 | 仅主板 | pos120 | 搜索
        (bar, self.om_cb, self.p120_cb, _, self.search_row,
         self.search_et, self.toggles, _) = apk_pool_bar(
            p=DARK,
            toggles=[("持仓成分", False, lambda _s=0: None)],
            search_submit=self._on_search, search_text_cb=self._on_search)
        root.addWidget(bar)
        self._query = ""

        head = QHBoxLayout()
        title = QLabel("因子研究（Alpha158 + LightGBM，方法论出处 Qlib）")
        title.setStyleSheet("font-size:15px;font-weight:bold;")
        head.addWidget(title)
        head.addStretch()
        self.radar_refresh = QPushButton("🔄 刷新")
        self.radar_refresh.setToolTip("刷新因子页")
        self.radar_refresh.clicked.connect(lambda _=False: self.refreshWorkbench())
        head.addWidget(self.radar_refresh)

        head.addWidget(QLabel("样本"))
        self.sample = QSpinBox()
        self.sample.setRange(20, 721)
        self.sample.setValue(150)
        self.sample.setSuffix(" 只")
        self.sample.setFixedWidth(90)
        head.addWidget(self.sample)

        head.addWidget(QLabel("标签"))
        self.label = QComboBox()
        self.label.addItems(["1 日", "3 日", "5 日", "10 日", "20 日"])
        self.label.setCurrentIndex(2)          # 默认 5 日
        self.label.setFixedWidth(80)
        head.addWidget(self.label)

        self.ic_btn = QPushButton("跑因子体检（IC/ICIR/分层）")
        self.ic_btn.clicked.connect(self.run_ic)
        head.addWidget(self.ic_btn)

        head.addWidget(QLabel("topk"))
        self.topk = QSpinBox()
        self.topk.setRange(5, 100)
        self.topk.setValue(30)
        self.topk.setFixedWidth(70)
        head.addWidget(self.topk)

        self.ml_btn = QPushButton("LGBM + TopkDropout 回测")
        self.ml_btn.clicked.connect(self.run_ml)
        head.addWidget(self.ml_btn)
        root.addLayout(head)

        self.status = QLabel("状态：就绪（因子体检 250 只约 2 分钟；ML 回测 150 只约 3 分钟）")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(
            "background:#1e2530;color:#d7dee8;border-radius:6px;padding:8px;")
        root.addWidget(self.status)

        self.tabs = QTabWidget()
        # ① 因子体检表
        self.ic_table = QTableWidget(0, 8)
        self.ic_table.setHorizontalHeaderLabels(
            ["因子", "IC均值", "ICIR", "t值", "IC>0占比", "分层单调性", "Q9-Q0", "样本日"])
        self.ic_table.verticalHeader().setVisible(False)
        self.ic_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.ic_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.ic_table.setAlternatingRowColors(True)
        hh = self.ic_table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        self.ic_table.setSortingEnabled(True)
        self.tabs.addTab(self.ic_table, "因子体检（158 个）")
        # ② ML 结果
        self.ml_table = QTableWidget(0, 3)
        self.ml_table.setHorizontalHeaderLabels(["项目", "策略", "等权基准"])
        self.ml_table.verticalHeader().setVisible(False)
        self.ml_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.ml_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.ml_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.ml_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tabs.addTab(self.ml_table, "LGBM + TopkDropout")
        root.addWidget(self.tabs, 1)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(120)
        self.log.setFont(QFont("Consolas", 9))
        self.log.setPlainText(
            "口径与出处：\n"
            "· 因子：Qlib `Alpha158DL.get_feature_config()`（158 个，命名完全沿用 Qlib）\n"
            "· 体检：Qlib `score_ic.py::IC` / `evaluate.py::pred_ic, pred_icir`（RankIC + ICIR）\n"
            "· ML：Qlib `gbdt.py::LGBModel` + `signal_strategy.py::TopkDropoutStrategy`\n"
            "· 数据：data/kline_store.json（未复权 → 已剔除 |日涨跌|>25% 的除权假跳空）")
        root.addWidget(self.log)

    # ── 动作 ──
    def _on_search(self, q=None):
        """2026-11-12：与 APK 因子页同口径 —— 搜索时明确显示命中板块。"""
        self._query = (q or "").strip()
        if not self._query:
            self.status.setText("状态：就绪")
            return
        sh = BS.sector_hint(self._query)
        self.status.setText(("命中 " + sh) if sh else ("搜索：" + self._query))

    def _set_busy(self, busy, text=None):
        self.ic_btn.setEnabled(not busy)
        self.ml_btn.setEnabled(not busy)
        if text:
            self.status.setText(text)

    def _append_log(self, s):
        self.log.append(str(s))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def run_ic(self):
        if self.ic_worker and self.ic_worker.isRunning():
            return
        days = [1, 3, 5, 10, 20][self.label.currentIndex()]
        self._set_busy(True, "状态：正在跑 Alpha158 因子体检（%d 只 / 标签前向 %d 日）…"
                       % (self.sample.value(), days))
        self.ic_worker = _ICWorker(self.sample.value(), days, "2019-01-01", self)
        self.ic_worker.progress.connect(self._append_log)
        self.ic_worker.done.connect(self._on_ic_done)
        self.ic_worker.failed.connect(self._on_failed)
        self.ic_worker.start()

    def run_ml(self):
        if self.ml_worker and self.ml_worker.isRunning():
            return
        days = [1, 3, 5, 10, 20][self.label.currentIndex()]
        self._set_busy(True, "状态：正在训练 LGBModel + TopkDropout 回测（%d 只）…"
                       % self.sample.value())
        self.ml_worker = _MLWorker(self.sample.value(), days, self.topk.value(), 3, 5, self)
        self.ml_worker.progress.connect(self._append_log)
        self.ml_worker.done.connect(self._on_ml_done)
        self.ml_worker.failed.connect(self._on_failed)
        self.ml_worker.start()

    def _on_failed(self, msg):
        self._set_busy(False, "状态：失败（见下方日志）")
        self._append_log(msg)
        QMessageBox.warning(self, "失败", msg[:500])

    def _on_ic_done(self, payload):
        rep = payload.get("rep")
        meta = payload.get("meta") or {}
        self._rep = rep
        self.ic_table.setSortingEnabled(False)
        self.ic_table.setRowCount(0)
        if rep is not None and len(rep):
            for _, r in rep.iterrows():
                row = self.ic_table.rowCount()
                self.ic_table.insertRow(row)
                mono = r["decile_monotonic"]
                spread = r["decile_spread"]
                vals = [r["factor"], "%.4f" % r["ic_mean"], "%.3f" % r["icir"],
                        "%.2f" % r["t"], "%.1f%%" % (r["ic_pos_ratio"] * 100),
                        "—" if mono != mono else "%.2f" % mono,
                        "—" if spread != spread else "%.2f%%" % (spread * 100),
                        str(int(r["n_days"]))]
                for j, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    it.setTextAlignment(Qt.AlignCenter if j else Qt.AlignLeft | Qt.AlignVCenter)
                    if j == 1:
                        it.setForeground(Qt.darkRed if r["ic_mean"] > 0 else Qt.darkGreen)
                    self.ic_table.setItem(row, j, it)
        self.ic_table.setSortingEnabled(True)
        self._set_busy(False, "状态：因子体检完成 %d 个（样本 %s 只 / %s 行）｜报告 data/factor_ic_report.csv"
                       % (len(rep) if rep is not None else 0,
                          meta.get("codes"), meta.get("rows")))
        self.tabs.setCurrentIndex(0)

    def _on_ml_done(self, res):
        self.ml_table.setRowCount(0)
        if res.get("error"):
            self._on_failed(res["error"])
            return
        s, b = res.get("strategy") or {}, res.get("benchmark") or {}
        rows = [
            ("累计收益", "%.2f%%" % (s.get("total_return", 0) * 100),
             "%.2f%%" % (b.get("total_return", 0) * 100)),
            ("年化收益", "%.2f%%" % (s.get("annual_return", 0) * 100),
             "%.2f%%" % (b.get("annual_return", 0) * 100)),
            ("夏普", "%.2f" % s.get("sharpe", 0), "%.2f" % b.get("sharpe", 0)),
            ("最大回撤", "%.2f%%" % (s.get("max_drawdown", 0) * 100),
             "%.2f%%" % (b.get("max_drawdown", 0) * 100)),
            ("日胜率", "%.1f%%" % (s.get("win_rate_daily", 0) * 100),
             "%.1f%%" % (b.get("win_rate_daily", 0) * 100)),
            ("平均换手", "%.1f%%" % ((s.get("avg_turnover") or 0) * 100), "—"),
            ("超额（vs 等权）", "%.2f%%" % ((res.get("excess_return") or 0) * 100), "—"),
        ]
        for k, v, ref in rows:
            r = self.ml_table.rowCount()
            self.ml_table.insertRow(r)
            for j, val in enumerate((k, v, ref)):
                it = QTableWidgetItem(val)
                if j:
                    it.setTextAlignment(Qt.AlignCenter)
                self.ml_table.setItem(r, j, it)
        # 特征重要性
        imp = res.get("feature_importance_top20") or {}
        if imp:
            r = self.ml_table.rowCount()
            self.ml_table.insertRow(r)
            self.ml_table.setItem(r, 0, QTableWidgetItem("特征重要性 Top10"))
            self.ml_table.setItem(r, 1, QTableWidgetItem(
                "  ".join(list(imp)[:10])))
            self.ml_table.setItem(r, 2, QTableWidgetItem(""))
        self._set_busy(False, "状态：LGBM 回测完成 ｜ 落盘 data/ml_rank_result.json")
        self.tabs.setCurrentIndex(1)

    # 供外部（工作台首页）调用
    def refreshWorkbench(self):
        pass
