# -*- coding: utf-8 -*-
"""自动交易台（Auto Trading Desk · PC 专属，区别于 APK）

参考业界「条件单 / 智能委托 / 网格交易 / 策略任务」的通用范式，做成**任务驱动**的交易台：

    触发器（价格/涨跌幅/回踩均线/时间窗） + 委托约束（限价·滑点·股数·金额）
    + 风控（网关内置：单票30% / 前2大55% / 组合浮亏禁开仓 / 交易闸门）
    + 生命周期（草稿→启用→触发→执行→流水），可随时一键急停。

四类任务模板（引擎见 ui/auto_jobs.py）：
    单票条件买入 / 持仓止盈止损 / 持仓 T+0 网格 / 选股方案自动执行

安全默认：交易通道 = paper 模拟盘（`smalltools/trade/trade_gateway.py`，
落 `data/_paper_account.json`）；实盘需 QMT 网关 + TRADE_LIVE=1 双重确认。
"""
import os
import sys

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from ui import auto_jobs as AJ

STATUS_ON = "运行中"
STATUS_OFF = "⚪ 已暂停"


def _fmt(v, nd=2):
    try:
        return ("%." + str(nd) + "f") % float(v)
    except (TypeError, ValueError):
        return "—"


class _QuoteBtn(QPushButton):
    """查现价按钮（腾讯实时），供各表单复用。"""

    def __init__(self, get_code, on_price, parent=None):
        super().__init__("🔍 查现价", parent)
        self._get_code = get_code
        self._on_price = on_price
        self.setFixedWidth(96)
        self.clicked.connect(self._query)

    def _query(self):
        code = (self._get_code() or "").strip()
        if not code:
            self._on_price(None, None, "未填写代码")
            return
        q = AJ._rt_quote([code])
        if q.get("_err"):
            self._on_price(None, None, "行情不可用: %s" % q["_err"])
            return
        if not q:
            self._on_price(None, None, "查询无结果")
            return
        sym, d = list(q.items())[0]
        self._on_price(float(d.get("price") or 0), sym, d)


# ══════════════════════════════════════════════════════════════════════
# 任务表单（每个模板一个）
# ══════════════════════════════════════════════════════════════════════
class _FormBase(QWidget):
    template = ""
    TITLES = {}

    def __init__(self, tab, parent=None):
        super().__init__(parent)
        self.tab = tab
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(8, 8, 8, 8)

    def hint(self, text):
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color:#888;")
        self.root.addWidget(lbl)

    def symbol_value(self):
        return ""

    def load(self, job):
        raise NotImplementedError

    def dump(self):
        raise NotImplementedError


class SingleBuyForm(_FormBase):
    """单票条件买入：价格/涨跌幅/回踩MA20 触发 → 限股数金额买入。"""

    template = "single_buy"

    def __init__(self, tab, parent=None):
        super().__init__(tab, parent)
        self.hint("触发后自动买入；已持仓时默认不再加仓（可勾选允许加仓）。"
                  "委托按「现价 ± 滑点」限价，市价则用最新价。")
        form = QFormLayout()

        self.code = QLineEdit()
        self.code.setPlaceholderText("sh600036 或 600036")
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        self.price_lbl = QLabel("—")
        self.price_lbl.setStyleSheet("color:#4ec9b0;font-weight:bold;")
        row.addWidget(self.price_lbl)
        self.qbtn = _QuoteBtn(lambda: self.code.text(), self._on_price)
        row.addWidget(self.qbtn)
        form.addRow("股票代码:", row)

        self.trigger = QComboBox()
        for label, key in (("价格 ≤ 目标价（低吸）", "price_le"),
                           ("价格 ≥ 目标价（突破）", "price_ge"),
                           ("日内涨幅 ≤ 目标（%）", "chg_pct_le"),
                           ("回踩 MA20 容差（%）", "ma20_pullback")):
            self.trigger.addItem(label, key)
        self.trigger.currentIndexChanged.connect(self._on_trigger_changed)
        form.addRow("触发条件:", self.trigger)

        self.target = QDoubleSpinBox()
        self.target.setRange(0, 99999)
        self.target.setDecimals(2)
        form.addRow("目标值:", self.target)

        self.order_type = QComboBox()
        self.order_type.addItem("限价（现价 + 滑点）", "limit")
        self.order_type.addItem("市价（用最新价）", "market")
        form.addRow("委托方式:", self.order_type)

        self.slip = QDoubleSpinBox()
        self.slip.setRange(0, 5)
        self.slip.setDecimals(2)
        self.slip.setSuffix(" %")
        self.slip.setValue(0.2)
        form.addRow("买入滑点:", self.slip)

        self.max_qty = QSpinBox()
        self.max_qty.setRange(0, 1000000)
        self.max_qty.setSingleStep(100)
        self.max_qty.setValue(500)
        self.max_qty.setSuffix(" 股")
        form.addRow("最大股数:", self.max_qty)

        self.max_amount = QDoubleSpinBox()
        self.max_amount.setRange(0, 10000000)
        self.max_amount.setDecimals(0)
        self.max_amount.setSingleStep(1000)
        self.max_amount.setValue(20000)
        self.max_amount.setSuffix(" 元")
        form.addRow("最大金额:", self.max_amount)

        self.allow_add = QCheckBox("已持仓时仍允许加仓")
        form.addRow("", self.allow_add)

        self.valid_days = QSpinBox()
        self.valid_days.setRange(0, 365)
        self.valid_days.setValue(5)
        self.valid_days.setSuffix(" 天（0=长期）")
        form.addRow("有效期:", self.valid_days)

        self.max_per_day = QSpinBox()
        self.max_per_day.setRange(1, 20)
        self.max_per_day.setValue(1)
        self.max_per_day.setSuffix(" 次/日")
        form.addRow("每日最多:", self.max_per_day)

        self.cooldown = QSpinBox()
        self.cooldown.setRange(0, 1440)
        self.cooldown.setValue(30)
        self.cooldown.setSuffix(" 分钟")
        form.addRow("触发冷却:", self.cooldown)

        self.root.addLayout(form)
        self.root.addStretch()

    def _on_price(self, price, sym=None, data=None):
        if price:
            self.price_lbl.setText("现价 %.2f" % price)
            if self.target.value() <= 0:
                self.target.setValue(round(price, 2))
        else:
            self.price_lbl.setText(str(data or "—"))

    def _on_trigger_changed(self, *_):
        key = self.trigger.currentData()
        if key in ("price_le", "price_ge"):
            self.target.setDecimals(2)
        elif key == "chg_pct_le":
            self.target.setDecimals(2)
            self.target.setMinimum(-20.0)

    def symbol_value(self):
        return self.code.text().strip()

    def load(self, job):
        p = job.get("params") or {}
        self.code.setText(job.get("symbol") or "")
        idx = self.trigger.findData(p.get("trigger") or "price_le")
        self.trigger.setCurrentIndex(max(0, idx))
        self.target.setValue(float(p.get("target") or 0))
        self.order_type.setCurrentIndex(0 if (p.get("order_type") or "limit") == "limit" else 1)
        self.slip.setValue(float(p.get("slippage_pct") or 0))
        self.max_qty.setValue(int(p.get("max_qty") or 0))
        self.max_amount.setValue(float(p.get("max_amount") or 0))
        self.allow_add.setChecked(bool(p.get("allow_add")))
        self.valid_days.setValue(int(p.get("valid_days") or 0))
        self.max_per_day.setValue(int(p.get("max_per_day") or 1))
        self.cooldown.setValue(int(p.get("cooldown_min") or 0))

    def dump(self):
        return {"trigger": self.trigger.currentData(), "target": self.target.value(),
                "order_type": self.order_type.currentData(), "slippage_pct": self.slip.value(),
                "max_qty": self.max_qty.value(), "max_amount": self.max_amount.value(),
                "allow_add": self.allow_add.isChecked(),
                "valid_days": self.valid_days.value(),
                "max_per_day": self.max_per_day.value(),
                "cooldown_min": self.cooldown.value()}


class StopTakeForm(_FormBase):
    """持仓止盈止损：止损 / 止盈 / 移动止盈。"""

    template = "stop_take"

    def __init__(self, tab, parent=None):
        super().__init__(tab, parent)
        self.hint("针对已持仓标的：止损/止盈/移动止盈任一命中即卖出。"
                  "成本填 0 表示自动取模拟盘持仓成本。")
        form = QFormLayout()

        self.code = QComboBox()
        self.code.setEditable(True)
        self.code.setInsertPolicy(QComboBox.NoInsert)
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        self.load_pos_btn = QPushButton("带入持仓")
        self.load_pos_btn.setFixedWidth(100)
        self.load_pos_btn.clicked.connect(self._fill_from_positions)
        row.addWidget(self.load_pos_btn)
        form.addRow("持仓标的:", row)

        self.cost = QDoubleSpinBox()
        self.cost.setRange(0, 99999)
        self.cost.setDecimals(3)
        self.cost.setToolTip("0 = 自动使用模拟盘持仓成本")
        form.addRow("成本价:", self.cost)

        self.sl = QDoubleSpinBox()
        self.sl.setRange(-100, 0)
        self.sl.setDecimals(2)
        self.sl.setValue(-6)
        self.sl.setSuffix(" %")
        form.addRow("止损线:", self.sl)

        self.tp = QDoubleSpinBox()
        self.tp.setRange(0, 1000)
        self.tp.setDecimals(2)
        self.tp.setValue(10)
        self.tp.setSuffix(" %（0=不止盈）")
        form.addRow("止盈线:", self.tp)

        self.trail = QDoubleSpinBox()
        self.trail.setRange(0, 50)
        self.trail.setDecimals(2)
        self.trail.setSuffix(" %（0=关闭）")
        form.addRow("移动止盈回撤:", self.trail)

        self.frac = QComboBox()
        for label, v in (("全仓 100%", 1.0), ("半仓 50%", 0.5), ("三分之一", 0.34)):
            self.frac.addItem(label, v)
        form.addRow("卖出比例:", self.frac)

        self.pause_after = QCheckBox("触发后自动暂停本任务")
        self.pause_after.setChecked(True)
        form.addRow("", self.pause_after)

        self.root.addLayout(form)
        self.root.addStretch()

    def _fill_from_positions(self):
        self.code.clear()
        for p in (self.tab.engine.positions() if self.tab.engine else {}).values():
            if int(p.get("qty") or 0) > 0:
                self.code.addItem("%s (%d股 @%.2f)" % (p["symbol"], p["qty"], p.get("cost") or 0),
                                  p["symbol"])
        if self.code.count() == 0:
            QMessageBox.information(self, "无持仓", "模拟盘当前无持仓，可直接手输代码。")

    def symbol_value(self):
        text = self.code.currentText().strip()
        idx = self.code.currentIndex()
        data = self.code.currentData()
        # 用户手输时 currentData 仍是旧选项 → 只有文本与选项文本一致才采信 data
        if data and idx >= 0 and text == self.code.itemText(idx).strip():
            return str(data)
        return text.split(" ")[0]

    # 2026-12-09：此前本表单缺 load/dump，止盈止损模板一保存/加载就抛
    # NotImplementedError，等于整个模板不可用。参数键与 ui/auto_jobs.py:146 对齐。
    def load(self, job):
        p = job.get("params") or {}
        self.code.setCurrentText(job.get("symbol") or "")
        self.cost.setValue(float(p.get("cost") or 0))
        self.sl.setValue(float(p.get("stop_loss_pct") or -6))
        self.tp.setValue(float(p.get("take_profit_pct") or 10))
        self.trail.setValue(float(p.get("trailing_pct") or 0))
        idx = self.frac.findData(float(p.get("sell_frac") or 1.0))
        self.frac.setCurrentIndex(max(0, idx))
        self.pause_after.setChecked(bool(p.get("pause_after", True)))

    def dump(self):
        return {"cost": self.cost.value(), "stop_loss_pct": self.sl.value(),
                "take_profit_pct": self.tp.value(), "trailing_pct": self.trail.value(),
                "sell_frac": self.frac.currentData(), "pause_after": self.pause_after.isChecked()}


class TGridForm(_FormBase):
    """持仓 T+0 网格：底仓不动，区间分档低吸高抛。"""

    template = "t_grid"

    def __init__(self, tab, parent=None):
        super().__init__(tab, parent)
        self.hint("底仓保持不动：价格跌到低吸档买入、涨到高抛档卖出，日内限往返次数，"
                  "尾盘自动卖回当日买入量（A股 T+1，卖出的是底仓）。"
                  "「自动预测」= 用 smalltools/_t_range 的 T-1 区间（含大盘 regime 修正）。")
        form = QFormLayout()

        self.code = QLineEdit()
        self.code.setPlaceholderText("sh600036 或 600036")
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        self.price_lbl = QLabel("—")
        self.price_lbl.setStyleSheet("color:#4ec9b0;font-weight:bold;")
        row.addWidget(self.price_lbl)
        row.addWidget(_QuoteBtn(lambda: self.code.text(), self._on_price))
        form.addRow("股票代码:", row)

        self.mode = QComboBox()
        self.mode.addItem("自动预测（T-1 区间 + 分档）", "auto")
        self.mode.addItem("手动区间", "manual")
        self.mode.currentIndexChanged.connect(self._on_mode)
        form.addRow("区间来源:", self.mode)

        self.predict_btn = QPushButton("用 T-1 预测填充区间")
        self.predict_btn.clicked.connect(self._predict)
        form.addRow("", self.predict_btn)

        self.low = QDoubleSpinBox()
        self.low.setRange(0, 99999)
        self.low.setDecimals(2)
        form.addRow("区间下沿:", self.low)

        self.high = QDoubleSpinBox()
        self.high.setRange(0, 99999)
        self.high.setDecimals(2)
        form.addRow("区间上沿:", self.high)

        self.tiers = QSpinBox()
        self.tiers.setRange(1, 5)
        self.tiers.setValue(3)
        self.tiers.setSuffix(" 档")
        form.addRow("分档数:", self.tiers)

        self.qty_tier = QSpinBox()
        self.qty_tier.setRange(100, 100000)
        self.qty_tier.setSingleStep(100)
        self.qty_tier.setValue(200)
        self.qty_tier.setSuffix(" 股/档")
        form.addRow("每档股数:", self.qty_tier)

        self.max_rounds = QSpinBox()
        self.max_rounds.setRange(1, 20)
        self.max_rounds.setValue(2)
        self.max_rounds.setSuffix(" 次/日")
        form.addRow("日内最多往返:", self.max_rounds)

        self.min_amp = QDoubleSpinBox()
        self.min_amp.setRange(0, 30)
        self.min_amp.setDecimals(2)
        self.min_amp.setValue(2.0)
        self.min_amp.setSuffix(" %")
        form.addRow("最小振幅门槛:", self.min_amp)

        self.eod_flat = QCheckBox("尾盘归位（卖回当日买入量）")
        self.eod_flat.setChecked(True)
        form.addRow("", self.eod_flat)

        self.eod_time = QLineEdit("14:50")
        self.eod_time.setFixedWidth(80)
        form.addRow("归位时间:", self.eod_time)

        self.plan_lbl = QLabel("—")
        self.plan_lbl.setWordWrap(True)
        self.plan_lbl.setStyleSheet("color:#4ec9b0;")
        form.addRow("预测档位:", self.plan_lbl)

        self.root.addLayout(form)
        self.root.addStretch()

    def _on_mode(self, *_):
        manual = self.mode.currentData() == "manual"
        for w in (self.low, self.high, self.predict_btn):
            w.setEnabled(manual or w is self.predict_btn)

    def _on_price(self, price, *rest):
        if price:
            self.price_lbl.setText("现价 %.2f" % price)
        else:
            self.price_lbl.setText(str(rest[-1]) if rest else "—")

    def _predict(self):
        code = self.code.text().strip()
        if not code:
            QMessageBox.information(self, "提示", "先填股票代码")
            return
        plan = AJ._build_t_plan(code)
        if plan.get("error"):
            self.plan_lbl.setText("预测失败: %s" % plan["error"])
            return
        lo, hi = plan.get("pred_low"), plan.get("pred_high")
        if lo and hi:
            self.low.setValue(float(lo))
            self.high.setValue(float(hi))
            self.mode.setCurrentIndex(1)     # 切手动并用预测值填充
        self.plan_lbl.setText(
            "区间 %s~%s ｜ 振幅 %s%% ｜ 低吸档 %s ｜ 高抛档 %s %s"
            % (lo, hi, _fmt(plan.get("amp_pct")), plan.get("buy_tiers"),
               plan.get("sell_tiers"), plan.get("regime_note") or ""))

    def symbol_value(self):
        return self.code.text().strip()

    def load(self, job):
        p = job.get("params") or {}
        self.code.setText(job.get("symbol") or "")
        self.mode.setCurrentIndex(0 if (p.get("mode") or "auto") == "auto" else 1)
        self.low.setValue(float(p.get("low") or 0))
        self.high.setValue(float(p.get("high") or 0))
        self.tiers.setValue(int(p.get("tiers") or 3))
        self.qty_tier.setValue(int(p.get("qty_per_tier") or 200))
        self.max_rounds.setValue(int(p.get("max_rounds") or 2))
        self.min_amp.setValue(float(p.get("min_amp_pct") or 0))
        self.eod_flat.setChecked(bool(p.get("eod_flat", True)))
        self.eod_time.setText(str(p.get("eod_time") or "14:50"))
        self._on_mode()

    def dump(self):
        return {"mode": self.mode.currentData(), "low": self.low.value(),
                "high": self.high.value(), "tiers": self.tiers.value(),
                "qty_per_tier": self.qty_tier.value(),
                "max_rounds": self.max_rounds.value(),
                "min_amp_pct": self.min_amp.value(),
                "eod_flat": self.eod_flat.isChecked(),
                "eod_time": self.eod_time.text().strip() or "14:50",
                "auto_refresh": True}


class PickAutoForm(_FormBase):
    """选股方案自动执行：账本 Top N → 按单票金额买入。"""

    template = "pick_auto"

    def __init__(self, tab, parent=None):
        super().__init__(tab, parent)
        self.hint("读当日选股账本（data/selection_records/engine_live/pick_ledger.jsonl），"
                  "按评分排序取 Top N，跳过已持仓，按单票金额买入；可加大盘闸门与时间窗。")
        form = QFormLayout()

        self.source = QComboBox()
        self.source.addItem("引擎选股账本（engine_live）", "ledger")
        form.addRow("选股来源:", self.source)

        self.periods = {}
        prow = QHBoxLayout()
        for p in ("短线", "中线", "长线"):
            cb = QCheckBox(p)
            cb.setChecked(True)
            self.periods[p] = cb
            prow.addWidget(cb)
        prow.addStretch()
        form.addRow("参与周期:", prow)

        self.top_n = QSpinBox()
        self.top_n.setRange(1, 20)
        self.top_n.setValue(3)
        self.top_n.setSuffix(" 只/轮")
        form.addRow("每轮最多买入:", self.top_n)

        self.amount = QDoubleSpinBox()
        self.amount.setRange(0, 10000000)
        self.amount.setDecimals(0)
        self.amount.setSingleStep(1000)
        self.amount.setValue(10000)
        self.amount.setSuffix(" 元/只")
        form.addRow("单票金额:", self.amount)

        self.max_qty = QSpinBox()
        self.max_qty.setRange(0, 1000000)
        self.max_qty.setSingleStep(100)
        self.max_qty.setValue(500)
        self.max_qty.setSuffix(" 股")
        form.addRow("单票股数上限:", self.max_qty)

        self.mkt_ok = QCheckBox("大盘闸门（上证跌幅超阈值则本轮不买）")
        self.mkt_ok.setChecked(True)
        form.addRow("", self.mkt_ok)

        self.mkt_thr = QDoubleSpinBox()
        self.mkt_thr.setRange(-10, 5)
        self.mkt_thr.setDecimals(2)
        self.mkt_thr.setValue(-1.0)
        self.mkt_thr.setSuffix(" %")
        form.addRow("闸门阈值:", self.mkt_thr)

        wrow = QHBoxLayout()
        self.w_from = QLineEdit("09:35")
        self.w_from.setFixedWidth(70)
        self.w_to = QLineEdit("14:50")
        self.w_to.setFixedWidth(70)
        wrow.addWidget(self.w_from)
        wrow.addWidget(QLabel("→"))
        wrow.addWidget(self.w_to)
        wrow.addStretch()
        form.addRow("允许时段:", wrow)

        self.once = QCheckBox("每日只执行一次")
        self.once.setChecked(True)
        form.addRow("", self.once)

        self.preview_btn = QPushButton("预览当前账本 Top N")
        self.preview_btn.clicked.connect(self._preview)
        form.addRow("", self.preview_btn)
        self.preview_lbl = QLabel("—")
        self.preview_lbl.setWordWrap(True)
        self.preview_lbl.setStyleSheet("color:#4ec9b0;")
        form.addRow("预览:", self.preview_lbl)

        self.root.addLayout(form)
        self.root.addStretch()

    def _preview(self):
        rows = AJ._ledger_picks(self._periods(), limit=int(self.top_n.value()))
        if not rows:
            self.preview_lbl.setText("账本当前无候选（今日可能未选股，或周期被过滤）")
            return
        self.preview_lbl.setText(" ｜ ".join(
            "%s %s(%s %.2f)" % (r["name"], r["code"], r["period"], r["ratio"])
            for r in rows))

    def _periods(self):
        return [p for p, cb in self.periods.items() if cb.isChecked()]

    def symbol_value(self):
        return ""

    def load(self, job):
        p = job.get("params") or {}
        for name, cb in self.periods.items():
            cb.setChecked(not p.get("periods") or name in p.get("periods"))
        self.top_n.setValue(int(p.get("top_n") or 3))
        self.amount.setValue(float(p.get("amount_per") or 0))
        self.max_qty.setValue(int(p.get("max_qty") or 0))
        self.mkt_ok.setChecked(bool(p.get("require_market_ok", True)))
        self.mkt_thr.setValue(float(p.get("market_thr") or -1.0))
        self.w_from.setText(str(p.get("window_from") or "09:35"))
        self.w_to.setText(str(p.get("window_to") or "14:50"))
        self.once.setChecked(bool(p.get("once_per_day", True)))

    def dump(self):
        return {"source": self.source.currentData(), "periods": self._periods(),
                "top_n": self.top_n.value(), "amount_per": self.amount.value(),
                "max_qty": self.max_qty.value(),
                "require_market_ok": self.mkt_ok.isChecked(),
                "market_thr": self.mkt_thr.value(),
                "window_from": self.w_from.text().strip() or "09:35",
                "window_to": self.w_to.text().strip() or "14:50",
                "once_per_day": self.once.isChecked()}


_FORM_CLASSES = {
    "single_buy": SingleBuyForm,
    "stop_take": StopTakeForm,
    "t_grid": TGridForm,
    "pick_auto": PickAutoForm,
}


def _summary(job):
    """任务表里的条件摘要（一行说清它要做什么）。"""
    p = job.get("params") or {}
    t = job.get("template")
    if t == "single_buy":
        trig = {"price_le": "价≤", "price_ge": "价≥",
                "chg_pct_le": "涨幅≤", "ma20_pullback": "贴近MA20±"}.get(
            p.get("trigger"), "?")
        return "%s%s ｜ ≤%d股/≤%.0f元 ｜ %d次/日" % (
            trig, _fmt(p.get("target")), int(p.get("max_qty") or 0),
            float(p.get("max_amount") or 0), int(p.get("max_per_day") or 1))
    if t == "stop_take":
        return "止损%.1f%% ｜ 止盈%.1f%%%s ｜ 卖%.0f%%" % (
            float(p.get("stop_loss_pct") or 0), float(p.get("take_profit_pct") or 0),
            (" ｜ 回撤%.1f%%" % float(p.get("trailing_pct"))) if float(p.get("trailing_pct") or 0) > 0 else "",
            float(p.get("sell_frac") or 1) * 100)
    if t == "t_grid":
        src = "自动预测" if (p.get("mode") or "auto") == "auto" else "%.2f~%.2f" % (
            float(p.get("low") or 0), float(p.get("high") or 0))
        return "%s ｜ %d股/档 ｜ %d次/日 ｜ 振幅≥%.1f%%" % (
            src, int(p.get("qty_per_tier") or 0), int(p.get("max_rounds") or 0),
            float(p.get("min_amp_pct") or 0))
    return "Top%d ｜ %.0f元/只 ｜ %s" % (
        int(p.get("top_n") or 0), float(p.get("amount_per") or 0),
        "/".join(p.get("periods") or []) or "全部周期")


# ══════════════════════════════════════════════════════════════════════
# Tick 线程
# ══════════════════════════════════════════════════════════════════════
class _TickThread(QThread):
    done = pyqtSignal(object)

    def __init__(self, engine, force=False, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.force = force

    def run(self):
        try:
            res = self.engine.tick(force=self.force)
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "skipped": "%s: %s" % (type(e).__name__, e), "orders": []}
        self.done.emit(res)


# ══════════════════════════════════════════════════════════════════════
# 主面板
# ══════════════════════════════════════════════════════════════════════
class AutoTradeTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.engine = None
        self.current_id = None
        self.tick_thread = None
        self.running = False
        self._build()
        self._init_engine()

    # ── 构建 ──
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # ① 顶部：模式 + 账户 + 控制（2026-12-20：本页只跑模拟盘；实盘闸门在 QMT 页）
        head = QHBoxLayout()
        self.mode_lbl = QLabel("模拟盘")
        self.mode_lbl.setStyleSheet("font-weight:bold; color:#FFB74D;")
        self.mode_lbl.setFixedWidth(100)
        head.addWidget(self.mode_lbl)

        self.acct_lbl = QLabel("账户 —")
        self.acct_lbl.setStyleSheet("font-weight:bold;")
        head.addWidget(self.acct_lbl)
        head.addStretch()

        self.run_chk = QCheckBox("⏱ 自动运行（交易时段每 20 秒判一次）")
        self.run_chk.toggled.connect(self._toggle_run)
        head.addWidget(self.run_chk)

        self.tick_btn = QPushButton("⏭ 手动跑一轮")
        self.tick_btn.clicked.connect(lambda: self._tick(force=True))
        head.addWidget(self.tick_btn)

        self.stop_btn = QPushButton("🛑 全部急停")
        self.stop_btn.setStyleSheet("QPushButton{background:#8b1a1a;}")
        self.stop_btn.setToolTip("把所有任务置为暂停（Kill Switch）")
        self.stop_btn.clicked.connect(self._kill_switch)
        head.addWidget(self.stop_btn)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh_all)
        head.addWidget(self.refresh_btn)
        root.addLayout(head)

        # ①b 实盘闸门（2026-12-21 用户需求）：总闸 TRADE_LIVE + 5 个策略子闸，统一写 data/live_trade_flags.json
        gate_box = QGroupBox("实盘闸门（TRADE_LIVE 总闸 + 策略子闸；默认全关，开启前二次确认）")
        gate_lay = QHBoxLayout(gate_box)
        gate_lay.setContentsMargins(8, 4, 8, 4)
        gate_lay.setSpacing(10)
        self._gate_checks = {}
        self._gate_syncing = False
        for _key, _label, _tip in (
            ("TRADE_LIVE", "总闸 TRADE_LIVE", "全仓库唯一总闸：关闭时所有策略子闸都不生效（全模拟/dry_run）"),
            ("LIVE_STOCK", "选股 LIVE_STOCK", "三周期选股真单子闸"),
            ("LIVE_RESONANCE", "共振 LIVE_RESONANCE", "共振买卖真单子闸（同时是 QMT 桥接签发 token 的子闸）"),
            ("LIVE_FUND", "基金 LIVE_FUND", "基金策略真单子闸"),
            ("LIVE_DIVIDEND", "高息 LIVE_DIVIDEND", "高息策略真单子闸"),
            ("LIVE_DIP", "抄底 LIVE_DIP", "抄底策略真单子闸"),
        ):
            cb = QCheckBox(_label)
            cb.setToolTip(_tip)
            cb.toggled.connect(lambda on, k=_key: self._on_gate_toggled(k, on))
            self._gate_checks[_key] = cb
            gate_lay.addWidget(cb)
        self.gate_lbl = QLabel("实盘闸门：—")
        self.gate_lbl.setStyleSheet("color:#8A8F98; font-size:10px;")
        gate_lay.addWidget(self.gate_lbl)
        gate_lay.addStretch()
        root.addWidget(gate_box)

        # ② 主体
        split = QSplitter(Qt.Horizontal)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        self.new_btn = QToolButton()
        self.new_btn.setText("＋ 新建任务")
        self.new_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.new_btn)
        for key, meta in AJ.TEMPLATES.items():
            act = menu.addAction(meta["label"] + "  —— " + meta["desc"])
            act.triggered.connect(lambda _=False, k=key: self._new_job(k))
        self.new_btn.setMenu(menu)
        toolbar.addWidget(self.new_btn)

        self.toggle_btn = QPushButton("▶ 启用")
        self.toggle_btn.clicked.connect(self._toggle_job)
        toolbar.addWidget(self.toggle_btn)
        self.clone_btn = QPushButton("复制")
        self.clone_btn.clicked.connect(self._clone_job)
        toolbar.addWidget(self.clone_btn)
        self.del_btn = QPushButton("🗑 删除")
        self.del_btn.clicked.connect(self._del_job)
        toolbar.addWidget(self.del_btn)
        toolbar.addStretch()
        lv.addLayout(toolbar)

        self.job_table = QTableWidget(0, 7)
        self.job_table.setHorizontalHeaderLabels(
            ["状态", "名称", "标的", "模板", "触发条件", "今日/累计", "上次动作"])
        self.job_table.verticalHeader().setVisible(False)
        self.job_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.job_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.job_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.job_table.horizontalHeader().setStretchLastSection(True)
        self.job_table.itemSelectionChanged.connect(self._on_select)
        lv.addWidget(self.job_table, 1)
        split.addWidget(left)

        right = QTabWidget()
        # 任务设置页
        page = QWidget()
        pv = QVBoxLayout(page)
        top = QHBoxLayout()
        top.addWidget(QLabel("任务名称:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：招行回踩低吸 / 兖矿做T网格")
        top.addWidget(self.name_edit, 1)
        self.save_btn = QPushButton("💾 保存任务")
        self.save_btn.clicked.connect(self._save_job)
        top.addWidget(self.save_btn)
        pv.addLayout(top)

        self.stack = QStackedWidget()
        self.forms = {}
        for key, cls in _FORM_CLASSES.items():
            f = cls(self)
            self.forms[key] = f
            self.stack.addWidget(f)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.stack)
        pv.addWidget(scroll, 1)
        self.tpl_lbl = QLabel("新建或选择左侧任务开始配置")
        self.tpl_lbl.setStyleSheet("color:#888;")
        pv.addWidget(self.tpl_lbl)
        right.addTab(page, "任务设置")

        # 流水
        self.log_table = QTableWidget(0, 8)
        self.log_table.setHorizontalHeaderLabels(
            ["时间", "任务", "标的", "动作", "价格", "数量", "结果", "说明"])
        self.log_table.verticalHeader().setVisible(False)
        self.log_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.log_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.log_table.horizontalHeader().setStretchLastSection(True)
        right.addTab(self.log_table, "📜 执行流水")

        # 运行日志
        self.run_log = QTextEdit()
        self.run_log.setReadOnly(True)
        self.run_log.setFont(QFont("Consolas", 9))
        right.addTab(self.run_log, "🖥 运行日志")

        split.addWidget(right)
        split.setSizes([560, 720])
        root.addWidget(split, 1)

        # 定时器
        self.timer = QTimer(self)
        self.timer.setInterval(20000)
        self.timer.timeout.connect(lambda: self._tick(force=False))

    # ── 初始化 ──
    def _init_engine(self):
        try:
            self.engine = AJ.JobEngine("paper", dry_run=True)
            self._log("交易网关就绪：paper 模拟盘（%s）" % AJ.JOBS_PATH)
        except Exception as e:  # noqa: BLE001
            self.engine = None
            self._log("交易网关初始化失败：%s" % e)
            self.run_chk.setEnabled(False)
            self.tick_btn.setEnabled(False)
        self.refresh_all()

    def refresh_all(self):
        self._refresh_jobs()
        self._refresh_account()
        self._refresh_log()
        self._refresh_gates()

    # ── 实盘闸门（TRADE_LIVE + 子闸）──
    def _gate_status(self):
        try:
            from live import live_trade_switch as _lts
            return _lts.status()
        except Exception as e:  # noqa: BLE001
            return {"TRADE_LIVE": False, "sub": {}, "effective": {}, "flags": {},
                    "env_overrides": {}, "note": str(e)}

    def _refresh_gates(self):
        if not hasattr(self, "_gate_checks"):
            return
        st = self._gate_status()
        self._gate_syncing = True
        try:
            self._gate_checks["TRADE_LIVE"].setChecked(bool(st.get("TRADE_LIVE")))
            sub = st.get("sub") or {}
            for _k, _cb in self._gate_checks.items():
                if _k == "TRADE_LIVE":
                    continue
                _name = {"LIVE_STOCK": "stock", "LIVE_RESONANCE": "resonance",
                         "LIVE_FUND": "fund", "LIVE_DIVIDEND": "dividend",
                         "LIVE_DIP": "dip"}.get(_k)
                _cb.setChecked(bool(sub.get(_name)))
        finally:
            self._gate_syncing = False
        eff = st.get("effective") or {}
        envs = st.get("env_overrides") or {}
        txt = "总闸=%s｜生效: %s" % (
            "开" if st.get("TRADE_LIVE") else "关",
            "、".join("%s=%s" % (k, "live" if v else "dry") for k, v in eff.items()) or "—")
        if envs:
            txt += "｜⚠ 环境变量覆盖: " + ",".join(envs.keys())
        self.gate_lbl.setText(txt)
        self.gate_lbl.setStyleSheet(
            "color:#C62828; font-size:10px; font-weight:bold;" if st.get("TRADE_LIVE")
            else "color:#8A8F98; font-size:10px;")

    def _on_gate_toggled(self, key, on):
        if getattr(self, "_gate_syncing", False):
            return
        try:
            from live import live_trade_switch as _lts
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "实盘闸门不可用", str(e))
            self._refresh_gates()
            return
        if on:
            _what = ("总闸 TRADE_LIVE（所有策略真单总开关）" if key == "TRADE_LIVE"
                     else "策略子闸 %s" % key)
            _ans = QMessageBox.question(
                self, "确认开启实盘闸门",
                "确定要开启 %s 吗？\n\n开启后满足条件的订单会按真实券商通道报单（不是模拟）。" % _what,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if _ans != QMessageBox.Yes:
                self._refresh_gates()
                return
        try:
            _lts.set_flags({key: bool(on)})
            self._log("实盘闸门 %s → %s" % (key, "开" if on else "关"))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "写入失败", str(e))
        self._refresh_gates()

    def _refresh_jobs(self):
        jobs = self.engine.jobs if self.engine else AJ.load_jobs()
        self.job_table.blockSignals(True)      # 防止刷新触发 _on_select 覆盖正在编辑的表单
        self.job_table.setRowCount(len(jobs))
        for i, j in enumerate(jobs):
            st = j.get("state") or {}
            stats = j.get("stats") or {}
            enabled = bool(j.get("enabled"))
            items = [
                STATUS_ON if enabled else STATUS_OFF,
                j.get("name") or "",
                j.get("symbol") or "—",
                AJ.TEMPLATES.get(j.get("template"), {}).get("label", j.get("template")),
                _summary(j),
                "%d / %d" % (int(st.get("fired_today") or 0), int(stats.get("fires") or 0)),
                st.get("last_action") or "—",
            ]
            for c, text in enumerate(items):
                it = QTableWidgetItem(text)
                if c == 0:
                    it.setForeground(QColor("#2ecc71" if enabled else "#888888"))
                self.job_table.setItem(i, c, it)
        self.job_table.blockSignals(False)
        if jobs and not self.current_id:
            self.job_table.selectRow(0)      # 首次自动选中第一条，之后不打断正在编辑的项
        self._update_toggle_text()

    def _refresh_account(self):
        if not self.engine:
            self.acct_lbl.setText("账户 —（网关不可用）")
            return
        acc = self.engine.account()
        pos = self.engine.positions()
        mv = sum(float((p or {}).get("market_value") or 0) for p in pos.values())
        self.acct_lbl.setText(
            "总资产 %s ｜ 可用 %s ｜ 持仓 %d 只（成本市值 %s）｜ 组合浮亏 %s"
            % (_fmt(acc.get("total_value"), 0), _fmt(acc.get("cash"), 0), len(pos),
               _fmt(mv, 0), _fmt(float(acc.get("drawdown") or 0) * 100, 2) + "%"))

    def _refresh_log(self):
        rows = AJ.read_log(200)
        self.log_table.setRowCount(len(rows))
        for i, r in enumerate(reversed(rows)):
            sym = r.get("symbol") or ""
            side = {"buy": "买入 ▲", "sell": "卖出 ▼"}.get(r.get("side"), r.get("error") and "异常" or "—")
            items = [r.get("ts") or "", r.get("job") or "", sym, side,
                     _fmt(r.get("price")), str(r.get("qty") or ""),
                     r.get("result") or "", r.get("note") or r.get("reason") or r.get("error") or ""]
            for c, text in enumerate(items):
                it = QTableWidgetItem(text)
                if c == 3:
                    it.setForeground(QColor("#e74c3c" if r.get("side") == "buy"
                                            else "#2ecc71" if r.get("side") == "sell" else "#888888"))
                self.log_table.setItem(i, c, it)

    # ── 任务编辑 ──
    def _current(self):
        if not self.engine or not self.current_id:
            return None
        for j in self.engine.jobs:
            if j.get("id") == self.current_id:
                return j
        return None

    def _on_select(self):
        rows = self.job_table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        jobs = self.engine.jobs if self.engine else []
        if 0 <= idx < len(jobs):
            self.current_id = jobs[idx].get("id")
            self._load_job(jobs[idx])

    def _load_job(self, job):
        tpl = job.get("template")
        frm = self.forms.get(tpl)
        if frm is None:
            return
        self.stack.setCurrentWidget(frm)
        self.name_edit.setText(job.get("name") or "")
        frm.load(job)
        self.tpl_lbl.setText("%s —— %s" % (
            AJ.TEMPLATES.get(tpl, {}).get("label", tpl),
            AJ.TEMPLATES.get(tpl, {}).get("desc", "")))

    def _new_job(self, template):
        if not self.engine:
            return
        job = AJ.new_job(template)
        self.engine.add(job)
        self.current_id = job["id"]
        self._refresh_jobs()
        self._load_job(job)
        self._log("＋ 已新建任务：%s（记得点「💾 保存任务」并「▶ 启用」）" % AJ.TEMPLATES[template]["label"])

    def _save_job(self):
        job = self._current()
        if not job:
            QMessageBox.information(self, "提示", "先新建或选择左侧一个任务")
            return
        frm = self.forms.get(job.get("template"))
        if frm is None:
            return
        name = self.name_edit.text().strip() or AJ.TEMPLATES[job["template"]]["label"]
        sym = frm.symbol_value()
        if job["template"] in ("single_buy", "t_grid") and not sym:
            QMessageBox.warning(self, "缺少代码", "请填写股票代码，如 sh600036")
            return
        if job["template"] == "stop_take" and not sym:
            QMessageBox.warning(self, "缺少标的", "请选择或填写持仓标的")
            return
        job["name"] = name
        job["symbol"] = sym.lower()
        job["params"] = frm.dump()
        self.engine.save()
        self._refresh_jobs()
        self._log("💾 已保存：%s" % name)

    def _toggle_job(self):
        job = self._current()
        if not job or not self.engine:
            return
        on = not job.get("enabled")
        self.engine.set_enabled(job["id"], on)
        self._refresh_jobs()
        self._log(("%s 启用：" if on else "%s 暂停：") % ("▶" if on else "⏸") + (job.get("name") or ""))

    def _update_toggle_text(self):
        job = self._current()
        self.toggle_btn.setText("⏸ 暂停" if (job and job.get("enabled")) else "▶ 启用")

    def _clone_job(self):
        job = self._current()
        if not job or not self.engine:
            return
        import copy
        dup = copy.deepcopy(job)
        dup["id"] = AJ.new_job(job["template"])["id"]
        dup["name"] = (job.get("name") or "") + " 副本"
        dup["enabled"] = False
        dup["state"] = AJ.new_job(job["template"])["state"]
        dup["stats"] = {"fires": 0, "buys": 0, "sells": 0}
        self.engine.add(dup)
        self.current_id = dup["id"]
        self._refresh_jobs()
        self._load_job(dup)

    def _del_job(self):
        job = self._current()
        if not job or not self.engine:
            return
        if QMessageBox.question(self, "删除任务", "确认删除「%s」？" % job.get("name")) \
                != QMessageBox.Yes:
            return
        self.engine.remove(job["id"])
        self.current_id = None
        self._refresh_jobs()
        self._log("🗑 已删除：%s" % job.get("name"))

    # ── 运行控制 ──
    def _toggle_run(self, on):
        self.running = bool(on)
        if on:
            self.timer.start()
            self._log("⏱ 自动运行已开启（20 秒一轮，非交易时段自动跳过）")
        else:
            self.timer.stop()
            self._log("⏸ 自动运行已关闭")
        self._tick(force=False)

    def _kill_switch(self):
        if not self.engine:
            return
        if QMessageBox.question(self, "全部急停", "把所有任务置为暂停？") != QMessageBox.Yes:
            return
        self.engine.pause_all()
        self.run_chk.setChecked(False)
        self._refresh_jobs()
        self._log("🛑 全部急停：所有任务已暂停")

    def _tick(self, force=False):
        if not self.engine:
            return
        if self.tick_thread is not None and self.tick_thread.isRunning():
            return
        self.tick_btn.setEnabled(False)
        self.tick_thread = _TickThread(self.engine, force=force)
        self.tick_thread.done.connect(self._on_tick_done)
        self.tick_thread.start()

    def _on_tick_done(self, res):
        self.tick_btn.setEnabled(True)
        if res.get("skipped"):
            self._log("· %s" % res["skipped"])
        for rec in res.get("orders") or []:
            self._log("· %s %s %s %s股 @%s → %s ｜ %s"
                      % (rec.get("ts", ""), rec.get("job", ""), rec.get("symbol", ""),
                         rec.get("qty"), _fmt(rec.get("price")),
                         rec.get("result"), rec.get("note") or rec.get("reason") or ""))
        self._refresh_jobs()
        self._refresh_account()
        self._refresh_log()

    def _log(self, msg):
        from datetime import datetime
        self.run_log.append("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg))
