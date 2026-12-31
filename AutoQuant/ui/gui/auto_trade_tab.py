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
import json
import os
import sys
import time

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea,
    QRadioButton, QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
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


def find_repo_root():
    """定位仓库根（含 core/qmt/WBO.py）：源码/onedir/多盘符通用。"""
    try:
        from ui.paths import _find_repo_root
        r = _find_repo_root()
        if r:
            return r
    except Exception:  # noqa: BLE001
        pass
    cands = [os.environ.get("STOCKANALYSIS_ROOT", "")]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [os.path.normpath(os.path.join(here, "..", "..", "..")),
              os.path.dirname(os.path.abspath(sys.executable)),
              os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                                            "..", "..", "..")),
              r"E:\Android\StockAnalysis", r"D:\StockAnalysis"]
    for root in cands:
        if root and os.path.isfile(os.path.join(root, "core", "qmt", "WBO.py")):
            return os.path.normpath(root)
    return os.path.normpath(os.path.join(here, "..", "..", ".."))


def auto_orders_cfg_path():
    """选股自动单配置文件（与后台 publish/auto_orders 读的同一份）。"""
    return os.path.join(find_repo_root(), "data", "qmt_bridge", "auto_orders_config.json")


def load_auto_orders_cfg():
    try:
        with open(auto_orders_cfg_path(), encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def save_auto_orders_cfg(updates):
    """原子写回 auto_orders_config.json（保留 note/since 等其它键）。"""
    p = auto_orders_cfg_path()
    cfg = load_auto_orders_cfg()
    cfg.update(updates or {})
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return p, cfg


class _QuoteWorker(QThread):
    """后台取实时价，避免 3/5s 超时阻塞 GUI 线程（2026-12-23 卡顿修复）。"""
    done = pyqtSignal(object, object, object)

    def __init__(self, code, parent=None):
        super().__init__(parent)
        self.code = code

    def run(self):
        try:
            q = AJ._rt_quote([self.code]) or {}
        except Exception as e:  # noqa: BLE001
            self.done.emit(None, None, "行情不可用: %s" % str(e)[:80])
            return
        if q.get("_err"):
            self.done.emit(None, None, "行情不可用: %s" % q["_err"])
            return
        if not q:
            self.done.emit(None, None, "查询无结果")
            return
        sym, d = list(q.items())[0]
        self.done.emit(float(d.get("price") or 0), sym, d)


class _QuoteBtn(QPushButton):
    """查现价按钮（腾讯实时，后台线程），供各表单复用。"""

    def __init__(self, get_code, on_price, parent=None):
        super().__init__("🔍 查现价", parent)
        self._get_code = get_code
        self._on_price = on_price
        self._worker = None
        self.setFixedWidth(96)
        self.clicked.connect(self._query)

    def _query(self):
        code = (self._get_code() or "").strip()
        if not code:
            self._on_price(None, None, "未填写代码")
            return
        self.setEnabled(False)
        self._worker = _QuoteWorker(code, self)

        def _finish(price, sym, d):
            self.setEnabled(True)
            self._on_price(price, sym, d)
            self._worker = None

        self._worker.done.connect(_finish)
        self._worker.start()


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

        # 2026-12-29：paper 模拟不再提供周期开关，恒跑全周期；周期开关只在 QMT 实盘栏
        self.periods = {}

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
        return ["短线", "中线", "长线", "基金"]

    def symbol_value(self):
        return ""

    def load(self, job):
        p = job.get("params") or {}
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
        self._channel = AJ.load_channel().get("channel", "paper")
        self._last_auto_ts = time.time()   # _init_engine() 已刷新一次，防止 showEvent 立即二次全量刷新
        self._build()
        self._init_engine()

    def showEvent(self, ev):
        super().showEvent(ev)
        # 本地任务/账户/配置读取（非算法），切换进入自动刷新显示；右上角「🔄 刷新」可强制刷新。
        if time.time() - self._last_auto_ts > 3:
            self._last_auto_ts = time.time()
            self.refresh_all()

    # ── 构建 ──
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # 2026-12-27 用户口径：删除任务管理顶部重复控制行（自动运行/手动跑一轮/全部急停/刷新），
        # 控件集中在「⚙ 自动选股配置」页；保留对象属性以免刷新/通道回调 AttributeError。
        self.mode_lbl = QLabel("任务管理")
        self.mode_lbl.hide()
        self.acct_lbl = QLabel("账户 —")
        self.acct_lbl.hide()
        self.run_chk = QCheckBox("⏱ 自动运行")
        self.run_chk.toggled.connect(self._toggle_run)
        self.tick_btn = QPushButton("⏭ 手动跑一轮")
        self.tick_btn.clicked.connect(lambda: self._tick(force=True))
        self.stop_btn = QPushButton("🛑 全部急停")
        self.stop_btn.clicked.connect(self._kill_switch)
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.clicked.connect(self.refresh_all)

        # ①0 交易通道（2026-12-25 实盘开关，最小风险）：
        #     默认 paper 模拟盘；切 QMT 实盘须 TRADE_LIVE + 交易闸门 + 二次确认，
        #     且只有勾选「允许实盘」的单票条件买入任务才会真实报单。
        chan_box = QGroupBox("交易通道（默认 paper 模拟盘；QMT 实盘需二次确认 + 逐任务「允许实盘」白名单）")
        chan_lay = QHBoxLayout(chan_box)
        chan_lay.setContentsMargins(8, 4, 8, 4)
        chan_lay.setSpacing(6)
        self.chan_group = QButtonGroup(self)
        self.chan_group.setExclusive(True)
        self.chan_btns = {}
        for _key, _label, _tip in (
            ("paper", "🧪 paper 模拟盘", "只落模拟账户 data/_paper_account.json，不发真单"),
            ("qmt", "⚡ QMT 实盘", "真实报单：须通过总闸/闸门校验 + 二次确认；仅勾选「允许实盘」的单票条件买入会执行"),
        ):
            _b = QPushButton(_label)
            _b.setCheckable(True)
            _b.setCursor(Qt.PointingHandCursor)
            _b.setToolTip(_tip)
            _b.setStyleSheet(
                "QPushButton{background:#1f242b;color:#9aa0a6;border:1px solid #2b3138;"
                "border-radius:9px;padding:2px 10px;font-size:15px;}"
                "QPushButton:checked{background:#123a4d;color:#4FC3F7;border-color:#4FC3F7;"
                "font-weight:bold;}")
            _b.clicked.connect(lambda _=False, k=_key: self._on_channel_click(k))
            self.chan_group.addButton(_b)
            self.chan_btns[_key] = _b
            chan_lay.addWidget(_b)
        chan_lay.addWidget(QLabel("实盘单日上限"))
        self.live_cap = QSpinBox()
        self.live_cap.setRange(1, 20)
        self.live_cap.setValue(1)
        self.live_cap.setSuffix(" 笔")
        self.live_cap.setToolTip("实盘通道每交易日最多提交的实盘笔数（默认 1，仅统计 result=submitted/filled 的实盘单）")
        self.live_cap.valueChanged.connect(self._on_live_cap_changed)
        chan_lay.addWidget(self.live_cap)
        self.chan_lbl = QLabel("🧪 当前：paper 模拟盘 · 不下真单")
        self.chan_lbl.setStyleSheet("color:#66BB6A; font-weight:bold;")
        chan_lay.addWidget(self.chan_lbl)
        chan_lay.addStretch()
        self.chan_box = chan_box
        chan_box.setParent(self)
        chan_box.hide()   # 2026-12-26 用户口径：删「交易通道」行（通道仍由 QMT系统状态页/回调维护）

        # ①a 2026-12-24 用户口径：默认不再显示 auto_jobs.json 里的「高息埋伏」任务，
        # 改为「雷达top10 / 备选池埋伏 / 选股结果」三互斥来源；点击股票后在右侧设置下单触发条件。
        src_row = QHBoxLayout()
        src_row.setContentsMargins(0, 0, 0, 0)
        src_row.setSpacing(6)
        src_row.addWidget(QLabel("候选来源"))
        self.cand_source = "radar"
        self.cand_group = QButtonGroup(self)
        self.cand_group.setExclusive(True)
        self.cand_btns = {}
        for key, label, tip in (
            ("radar", "雷达top10", "data/picks/ambush_top5.json（雷达 TOP10 综合分）"),
            ("ambush", "备选池埋伏", "data/picks/resonance_ambush.json（强共振埋伏）"),
            ("picks", "选股结果", "后台自动选股推送结果（pick_ledger.jsonl 最近一轮）"),
        ):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == self.cand_source)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.setStyleSheet(
                "QPushButton{background:#1f242b;color:#9aa0a6;border:1px solid #2b3138;"
                "border-radius:9px;padding:2px 12px;font-size:15px;}"
                "QPushButton:checked{background:#123a4d;color:#4FC3F7;border-color:#4FC3F7;"
                "font-weight:bold;}")
            b.clicked.connect(lambda _=False, k=key: self._set_cand_source(k))
            self.cand_group.addButton(b)
            self.cand_btns[key] = b
            src_row.addWidget(b)
        self.jobs_view_btn = QPushButton("📋 已存任务")
        self.jobs_view_btn.setCheckable(True)
        self.jobs_view_btn.setToolTip("切回原条件单任务列表（auto_jobs.json）")
        self.jobs_view_btn.clicked.connect(self._toggle_jobs_view)
        src_row.addWidget(self.jobs_view_btn)
        self.cand_meta = QLabel("")
        self.cand_meta.setStyleSheet("color:#8A8F98; font-size:15px;")
        src_row.addWidget(self.cand_meta)
        src_row.addStretch()
        root.addLayout(src_row)

        # ①b 实盘闸门（2026-12-22 四周期开关版）已迁至「QMT系统状态」页（2026-12-26 用户口径）
        #    本页只保留候选来源/任务模板/通道切换与下单任务设置。

        # ①c 选股自动单参数已迁至右侧平级 Tab「🎯 选股自动单」（2026-12-26 用户口径）
        # ② 主体
        split = QSplitter(Qt.Horizontal)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.left_stack = QStackedWidget()
        jobs_pane = QWidget()
        jv = QVBoxLayout(jobs_pane)
        jv.setContentsMargins(0, 0, 0, 0)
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
        jv.addLayout(toolbar)

        self.job_table = QTableWidget(0, 8)
        self.job_table.setHorizontalHeaderLabels(
            ["状态", "名称", "标的", "模板", "触发条件", "实盘", "今日/累计", "上次动作"])
        self.job_table.verticalHeader().setVisible(False)
        self.job_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.job_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.job_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.job_table.horizontalHeader().setStretchLastSection(True)
        self.job_table.itemSelectionChanged.connect(self._on_select)
        jv.addWidget(self.job_table, 1)
        self.left_stack.addWidget(jobs_pane)

        cand_pane = QWidget()
        cv = QVBoxLayout(cand_pane)
        cv.setContentsMargins(0, 0, 0, 0)
        self.cand_table = QTableWidget(0, 7)
        self.cand_table.setHorizontalHeaderLabels(
            ["代码", "名称", "参考价", "评分/共振", "周期/来源", "入选依据", "入选日"])
        self.cand_table.verticalHeader().setVisible(False)
        self.cand_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.cand_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cand_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.cand_table.horizontalHeader().setStretchLastSection(True)
        self.cand_table.itemSelectionChanged.connect(self._on_cand_select)
        cv.addWidget(self.cand_table, 1)
        tip = QLabel("点选中任意股票 → 右侧「任务设置」自动带入代码，设置下单触发条件后点「💾 保存任务」并「▶ 启用」")
        tip.setStyleSheet("color:#8A8F98; font-size:15px;")
        tip.setWordWrap(True)
        cv.addWidget(tip)
        self.left_stack.addWidget(cand_pane)
        self.left_stack.setCurrentIndex(1)
        lv.addWidget(self.left_stack, 1)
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
        # 2026-12-29 双轨重构：删除任务设置里的「⚡允许实盘」勾选框；
        # 实盘放行统一由「⚙自动选股配置 → QMT 栏」的每周期实盘勾选 + 总闸控制。
        # 保留隐藏对象兼容既有回调，不再参与任务保存。
        self.live_chk = QCheckBox("")
        self.live_chk.setChecked(False)
        self.live_chk.hide()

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
        # 2026-12-26 用户口径：选股自动单参数与「任务设置」平级，放右侧独立页面 Tab
        right.addTab(self._build_auto_order_box(), "⚙ 自动选股配置")

        # 流水（2026-12-27：补撤单/改单工具条）
        log_page = QWidget()
        log_v = QVBoxLayout(log_page)
        log_v.setContentsMargins(0, 0, 0, 0)
        log_bar = QHBoxLayout()
        self.log_view_btn = QPushButton("本地任务流水")
        self.log_view_btn.setCheckable(True)
        self.log_view_btn.setToolTip("切换「本地任务流水」/「QMT 实盘委托(orders_export.json)」")
        self.log_view_btn.clicked.connect(lambda: self._refresh_log())
        log_bar.addWidget(self.log_view_btn)
        self.log_bar_lbl = QLabel("选中「已报(submitted)」流水可撤单/改单；paper 为模拟成交，QMT 视图显示真实委托状态")
        self.log_bar_lbl.setStyleSheet("color:#8A8F98;")
        log_bar.addWidget(self.log_bar_lbl, 1)
        b_cancel = QPushButton("❌ 撤单")
        b_cancel.clicked.connect(self._on_cancel_order)
        b_amend = QPushButton("✏️ 改单")
        b_amend.clicked.connect(self._on_amend_order)
        log_bar.addWidget(b_cancel); log_bar.addWidget(b_amend)
        log_v.addLayout(log_bar)
        self.log_table = QTableWidget(0, 9)
        self.log_table.setHorizontalHeaderLabels(
            ["时间", "通道", "任务", "标的", "动作", "价格", "数量", "结果", "说明"])
        self.log_table.verticalHeader().setVisible(False)
        self.log_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.log_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.log_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.log_table.horizontalHeader().setStretchLastSection(True)
        log_v.addWidget(self.log_table, 1)
        right.addTab(log_page, "📜 执行流水")

        # 2026-12-27：按任务绩效归因（FIFO 已实现盈亏 / 胜率 / 触发次数；2026-12-29 增通道列）
        self.attr_job_table = QTableWidget(0, 8)
        self.attr_job_table.setHorizontalHeaderLabels(
            ["任务", "模板", "通道", "触发数", "平仓数", "胜率%", "已实现盈亏", "最近触发"])
        self.attr_job_table.verticalHeader().setVisible(False)
        self.attr_job_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.attr_job_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.attr_job_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.attr_job_table.horizontalHeader().setStretchLastSection(True)
        right.addTab(self.attr_job_table, "📊 任务绩效归因")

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
        ch = AJ.load_channel()
        self._channel = ch.get("channel") or "paper"
        # 2026-12-27：模拟盘跑每日选股，QMT 通道只跑持仓做T/条件单；幂等创建 paper pick_auto 任务
        try:
            _pk, _st = AJ.ensure_daily_pick_paper_job()
            jobs = AJ.load_jobs()
            self._log("分工就绪：模拟盘每日选股「%s」(%s，恒走 paper)；QMT 通道仅处理持仓做T/条件单"
                      % (_pk.get("name"), _st))
        except Exception as e:  # noqa: BLE001
            jobs = AJ.load_jobs()
            self._log("⚠ 模拟盘每日选股任务初始化失败：%s" % str(e)[:100])
        try:
            if self._channel == "qmt":
                try:
                    self.engine = AJ.JobEngine("qmt", dry_run=False, jobs=jobs)
                    self._log("交易网关就绪：⚡ QMT 实盘通道（单日上限 %d 笔，仅勾选「允许实盘」的单票条件买入会下真单）｜界面 v20261225a"
                              % int(ch.get("live_daily_max") or 1))
                except Exception as e:  # noqa: BLE001
                    AJ.save_channel({"channel": "paper"})
                    AJ.release_live_env()
                    self._channel = "paper"
                    self.engine = AJ.JobEngine("paper", dry_run=True, jobs=jobs)
                    self._log("⚠ 上次的 QMT 实盘通道恢复失败（%s）→ 已自动回退 paper 模拟盘" % str(e)[:120])
            else:
                self.engine = AJ.JobEngine("paper", dry_run=True, jobs=jobs)
                self._log("交易网关就绪：paper 模拟盘（%s）｜界面 v20261225a" % AJ.JOBS_PATH)
        except Exception as e:  # noqa: BLE001
            self.engine = None
            self._log("交易网关初始化失败：%s" % e)
            self.run_chk.setEnabled(False)
            self.tick_btn.setEnabled(False)
        self._refresh_channel_ui()
        self.refresh_all()

    # ── 交易通道（paper 模拟盘 / QMT 实盘）──
    def _live_preflight(self):
        """切 QMT 实盘前的硬校验：返回 (ok, blockers, notes)。任何一项不过 fail-closed。"""
        blockers, notes = [], []
        try:
            from live import live_trade_switch as _lts
            st = _lts.status()
        except Exception as e:  # noqa: BLE001
            return False, ["✗ 实盘开关模块不可用：%s" % e], []
        if not st.get("TRADE_LIVE"):
            blockers.append("✗ 总闸 TRADE_LIVE 未开启（data/live_trade_flags.json 或「QMT系统状态」页实盘闸门）")
        else:
            notes.append("✓ 总闸 TRADE_LIVE 已开启")
        try:
            from trade import trade_guard as _tg
            g = _tg.load()
        except Exception as e:  # noqa: BLE001
            g = None
            blockers.append("✗ 交易闸门 trade_guard 不可用：%s" % e)
        if g is not None:
            if not g.get("enabled"):
                blockers.append("✗ 交易闸门 enabled=false（总开关关闭，真单会被拒）")
            else:
                notes.append("✓ 交易闸门 enabled=true")
            if g.get("dryRun"):
                blockers.append("✗ 交易闸门仍为影子模式 dryRun=true（真单会被拦下只记审计）\n"
                                "   先运行：python smalltools/trade/trade_guard.py --set dryRun=false")
            else:
                notes.append("✓ 交易闸门 dryRun=false（真单放行，仍受单笔股数/金额/日笔数约束）")
            notes.append("   闸门约束：单笔≤%s股 · 单笔金额≤%s · 每日≤%s笔"
                         % (g.get("maxOrderQty"), g.get("maxOrderAmount") or "不限",
                            g.get("dailyMaxOrders")))
        try:
            from core.broker_api.qmt_channels import qmt_channels
            ch = qmt_channels() or {}
            notes.append("· QMT 执行路径：%s（%s）"
                         % (ch.get("preferred") or "—", str(ch.get("reason") or "")[:80]))
        except Exception:  # noqa: BLE001
            pass
        jobs = self.engine.jobs if self.engine else AJ.load_jobs()
        tpls = AJ.live_allowed_templates()
        n_live = sum(1 for j in jobs if j.get("enabled")
                     and j.get("template") in tpls and j.get("template") != "pick_auto")
        notes.append("· 已启用任务：可进 QMT 实盘白名单 %d 个（模板 %s；由 QMT 栏周期放行+总闸决定）"
                     % (n_live, "/".join(tpls)))
        notes.append("· 单日实盘上限：%d 笔（今日已下 %d 笔）"
                     % (int(AJ.load_channel().get("live_daily_max") or 1), AJ.live_orders_today()))
        return (not blockers), blockers, notes

    def _on_channel_click(self, key):
        if key == getattr(self, "_channel", "paper"):
            self._refresh_channel_ui()
            return
        if key == "paper":
            self._switch_channel("paper")
            return
        ok, blockers, notes = self._live_preflight()
        if not ok:
            QMessageBox.warning(self, "无法切换到 QMT 实盘",
                                "以下前置条件未满足：\n\n" + "\n".join(blockers + [""] + notes))
            self._refresh_channel_ui()
            return
        msg = ("确认切换到 QMT 实盘通道（真实报单）？\n\n" + "\n".join(notes) + "\n\n"
               "切换后：\n"
               "· 只有已启用且勾选「允许实盘」的单票条件买入任务会下真单\n"
               "· 其它任务触发会被拦截并记流水（不会报单）\n"
               "· 立即点「🛑 全部急停」= 暂停全部任务并切回 paper")
        if QMessageBox.question(self, "切换 QMT 实盘", msg,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) \
                != QMessageBox.Yes:
            self._refresh_channel_ui()
            return
        self._switch_channel("qmt")

    def _switch_channel(self, key):
        if self.engine:
            try:
                self.engine.save()
            except Exception:  # noqa: BLE001
                pass
        jobs = self.engine.jobs if self.engine else AJ.load_jobs()
        if key == "qmt":
            try:
                eng = AJ.JobEngine("qmt", dry_run=False, jobs=jobs)
            except Exception as e:  # noqa: BLE001
                AJ.save_channel({"channel": "paper"})
                AJ.release_live_env()
                QMessageBox.warning(self, "通道切换失败", str(e))
                self._log("⚠ 切换到 QMT 实盘失败（已保持 paper）：%s" % str(e)[:160])
                self._channel = "paper"
                self._refresh_channel_ui()
                return
            AJ.save_channel({"channel": "qmt"})
            self.engine = eng
            self._channel = "qmt"
            self._log("⚡ 已切换：QMT 实盘通道（单日上限 %d 笔；仅勾选「允许实盘」的单票条件买入会下真单）"
                      % int(AJ.load_channel().get("live_daily_max") or 1))
        else:
            AJ.release_live_env()
            AJ.save_channel({"channel": "paper"})
            try:
                self.engine = AJ.JobEngine("paper", dry_run=True, jobs=jobs)
            except Exception as e:  # noqa: BLE001
                self._log("⚠ 切回 paper 失败：%s" % str(e)[:160])
            self._channel = "paper"
            self._log("🧪 已切换：paper 模拟盘通道（不下真单）")
        self._refresh_channel_ui()
        self._refresh_jobs()
        self._refresh_account()

    def _on_live_cap_changed(self, v):
        if getattr(self, "_chan_syncing", False):
            return
        AJ.save_channel({"live_daily_max": int(v)})
        self._refresh_channel_ui()
        self._log("实盘单日上限 → %d 笔" % int(v))

    def _refresh_channel_ui(self):
        if not hasattr(self, "chan_btns"):
            return
        ch = getattr(self, "_channel", "paper")
        live = (ch == "qmt")
        cap = max(1, int(AJ.load_channel().get("live_daily_max") or 1))
        self._chan_syncing = True
        try:
            for k, b in self.chan_btns.items():
                b.blockSignals(True)
                b.setChecked(k == ch)
                b.blockSignals(False)
            if int(self.live_cap.value()) != cap:
                self.live_cap.blockSignals(True)
                self.live_cap.setValue(cap)
                self.live_cap.blockSignals(False)
        finally:
            self._chan_syncing = False
        if live:
            self.chan_lbl.setStyleSheet("color:#FF5252; font-weight:bold;")
            self.chan_lbl.setText("⚡ 当前：QMT 实盘 · 真实报单 · 单日上限 %d 笔 · 今日已下 %d 笔"
                                  % (cap, AJ.live_orders_today()))
        else:
            self.chan_lbl.setStyleSheet("color:#66BB6A; font-weight:bold;")
            self.chan_lbl.setText("🧪 当前：paper 模拟盘 · 不下真单")
        tip = ("当前 QMT 实盘通道（dry_run=False）：仅勾选「允许实盘」的单票条件买入会真实报单"
               if live else "当前 paper 模拟盘（dry_run）：不会写 QMT orders.json、不会真实报单")
        self.run_chk.setToolTip(tip)
        self.tick_btn.setToolTip(tip)

    def refresh_all(self):
        self._refresh_jobs()
        self._refresh_candidates()
        self._refresh_account()
        self._refresh_log()
        self._refresh_auto_orders_cfg()

    # ── 候选来源（雷达top10 / 备选池埋伏 / 选股结果）──
    def _set_cand_source(self, key):
        if key not in self.cand_btns:
            return
        self.cand_source = key
        for k, b in self.cand_btns.items():
            b.setChecked(k == key)
        self.jobs_view_btn.setChecked(False)
        self.left_stack.setCurrentIndex(1)
        self._refresh_candidates()

    def _toggle_jobs_view(self):
        show_jobs = self.jobs_view_btn.isChecked()
        self.left_stack.setCurrentIndex(0 if show_jobs else 1)
        if show_jobs:
            if not self.current_id and self.job_table.rowCount():
                self.job_table.selectRow(0)
        else:
            self._refresh_candidates()

    def _candidate_rows(self):
        root = find_repo_root()
        key = self.cand_source
        rows = []
        meta = ""
        if key == "radar":
            p = os.path.join(root, "data", "picks", "ambush_top5.json")
            if os.path.isfile(p):
                try:
                    d = json.load(open(p, encoding="utf-8")) or {}
                    items = d.get("items") or []
                    for o in items:
                        rows.append([o.get("code") or "", o.get("name") or "",
                                     _fmt(o.get("price"), 3),
                                     _fmt(o.get("score"), 1), "雷达TOP10",
                                     str(o.get("reason") or " / ".join(o.get("sources") or []))[:90],
                                     str(d.get("generated_at") or "")[:10]])
                    meta = "雷达TOP10 %d 只 · %s" % (len(rows), str(d.get("generated_at") or "")[:16])
                except Exception:  # noqa: BLE001
                    pass
        elif key == "ambush":
            p = os.path.join(root, "data", "picks", "resonance_ambush.json")
            if os.path.isfile(p):
                try:
                    d = json.load(open(p, encoding="utf-8")) or {}
                    for g in (d.get("groups") or []):
                        day = str(g.get("date") or "")
                        for o in (g.get("hits") or []):
                            rows.append([o.get("code") or "", o.get("name") or "",
                                         _fmt(o.get("price"), 3),
                                         ("共振%d" % int(o.get("buy_count") or 0)),
                                         "埋伏",
                                         str(o.get("trend_label") or o.get("bench") or "")[:90],
                                         day])
                    meta = "备选池埋伏 %d 只 · 更新 %s" % (len(rows), str(d.get("updated") or "")[:16])
                except Exception:  # noqa: BLE001
                    pass
        else:
            # 2026-12-25 修：原读 pick_ledger.jsonl 只有 短线 dag / dag+round。
            # 「选股结果」改为四周期（短线/中线/长线/基金）：优先取最新四周期
            # quad_refresh 或后台推送 last_publish（按 asof 选较新者），缺的周期补空。
            periods = ("短线", "中线", "长线", "基金")
            qdir = os.path.join(root, "data", "quad_refresh")
            qdoc, qasof = {}, ""
            try:
                cand_files = sorted(
                    [f for f in os.listdir(qdir) if f.endswith(".json") and f[:2] == "20"],
                    reverse=True) if os.path.isdir(qdir) else []
            except Exception:  # noqa: BLE001
                cand_files = []
            for fn in cand_files:
                try:
                    d = json.load(open(os.path.join(qdir, fn), encoding="utf-8")) or {}
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(d.get("types"), dict) and d.get("types"):
                    qdoc = d
                    qasof = str(d.get("asof") or fn[:10])
                    break
            lpub, lasof = {}, ""
            lp = os.path.join(root, "data", "last_publish.json")
            if os.path.isfile(lp):
                try:
                    d = json.load(open(lp, encoding="utf-8")) or {}
                    g = d.get("groups") or {}
                    if isinstance(g, dict) and g:
                        lpub = g
                        lasof = str(d.get("asof") or "")
                except Exception:  # noqa: BLE001
                    pass
            if qdoc and (not lpub or qasof >= lasof):
                groups = {k: ((qdoc.get("types") or {}).get(k) or []) for k in periods}
                asof, src_lbl = qasof, "四周期"
            elif lpub:
                groups = {k: (lpub.get(k) or []) for k in periods}
                asof, src_lbl = lasof, "后台推送"
            else:
                groups = {k: [] for k in periods}
                asof, src_lbl = "", "无"
            counts = {k: len(v) for k, v in groups.items()}
            seen = set()
            for pname in periods:
                for o in groups.get(pname) or []:
                    code = str(o.get("secid") or o.get("code") or "")
                    if not code or (pname, code) in seen:
                        continue
                    seen.add((pname, code))
                    nm = str(o.get("name") or "")
                    if not nm or nm == code:
                        try:
                            from util.code_name import resolve_name
                            nm = resolve_name(code, fallback=code, strict=False)
                        except Exception:  # noqa: BLE001
                            nm = code
                            if len(nm) > 8 and nm[:2].lower() in ("sh", "sz", "bj"):
                                nm = nm[2:8]
                    detail = []
                    if o.get("src_label"):
                        detail.append(str(o["src_label"]))
                    if o.get("wbo_flag"):
                        detail.append("WBO·%s" % o["wbo_flag"])
                    if o.get("board"):
                        detail.append(str(o["board"]))
                    if o.get("reason"):
                        detail.append(str(o["reason"]))
                    rows.append([code, nm,
                                 _fmt(o.get("close") or o.get("price"), 3),
                                 _fmt(o.get("score") or o.get("ratio"), 1),
                                 pname,
                                 " · ".join(detail)[:90], asof])
            meta = ("%s选股结果 %s · 短线%d 中线%d 长线%d 基金%d"
                    % (src_lbl, asof or "—", counts.get("短线", 0), counts.get("中线", 0),
                       counts.get("长线", 0), counts.get("基金", 0)))
        return rows, meta

    def _refresh_candidates(self):
        if not hasattr(self, "cand_table"):
            return
        rows, meta = self._candidate_rows()
        self.cand_meta.setText(meta or "暂无候选")
        self.cand_table.blockSignals(True)
        self.cand_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, v in enumerate(r):
                self.cand_table.setItem(i, c, QTableWidgetItem(str(v)))
        self.cand_table.clearSelection()
        self.cand_table.blockSignals(False)

    def _on_cand_select(self):
        sel = self.cand_table.selectionModel().selectedRows()
        if not sel:
            return
        row = sel[0].row()
        if row >= self.cand_table.rowCount():
            return
        code = (self.cand_table.item(row, 0).text() or "").strip()
        name = (self.cand_table.item(row, 1).text() or "").strip()
        price = (self.cand_table.item(row, 2).text() or "").strip()
        if not code:
            return
        frm = self.forms.get("single_buy")
        if frm is None:
            return
        # 2026-12-25：点候选股 = 新建草稿（不立刻落盘 auto_jobs.json），点保存才生成任务
        self.current_id = None
        self.stack.setCurrentWidget(frm)
        self.live_chk.setEnabled(True)
        self.live_chk.setChecked(False)
        frm.code.setText(code)
        try:
            if price and float(price) > 0:
                frm.target.setValue(float(price))
        except (TypeError, ValueError):
            pass
        frm.price_lbl.setText("参考 %s" % (price or "—"))
        self.name_edit.setText("条件单-%s" % (name or code))
        self.tpl_lbl.setText("已带入 %s %s｜在右侧设置下单触发条件后点「💾 保存任务」并「▶ 启用」"
                             % (code, name))
        self.tpl_lbl.setStyleSheet("color:#4FC3F7;")

    # ── 自动选股执行配置（auto_orders_config.json，与后台同一份）──
    def _build_auto_order_box(self):
        """2026-12-27：收敛为「执行 / 风控层」。

        选股生成参数（每单股数、每轮/全天上限、分类日限、打开哪些周期）上移到
        工作台 → 选股 →「⚙ 下单参数」，本页只管执行开关/通道/运行控制/日亏损熔断，
        单票条件单在「账户管理 → 持仓右键」。
        """
        box = QGroupBox("自动选股配置（双轨：paper 模拟 / QMT 实盘各自独立开关）")
        box.setToolTip("公共参数 + paper/QMT 双轨周期与实盘放行；下单金额参数在 工作台→选股→⚙ 下单参数")
        box_v = QVBoxLayout(box)
        box_v.setContentsMargins(8, 4, 8, 4)
        box_v.setSpacing(4)
        # ── 公共区：运行控制 + 下单参数 + 日亏损熔断 ──
        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        ctrl.addWidget(QLabel("公共："))
        self.ao_run_chk = QCheckBox("⏱ 自动运行")
        self.ao_run_chk.setToolTip(self.run_chk.toolTip())
        self.ao_run_chk.setChecked(bool(self.run_chk.isChecked()))
        self.ao_run_chk.toggled.connect(lambda on: self.run_chk.setChecked(on))
        self.run_chk.toggled.connect(lambda on: self.ao_run_chk.setChecked(on))
        b_tick = QPushButton("⏭ 手动跑一轮")
        b_tick.setToolTip(self.tick_btn.toolTip())
        b_tick.clicked.connect(lambda: self._tick(force=True))
        b_stop = QPushButton("🛑 全部急停")
        b_stop.setStyleSheet("QPushButton{background:#8b1a1a;}")
        b_stop.setToolTip(self.stop_btn.toolTip())
        b_stop.clicked.connect(self._kill_switch)
        b_ref = QPushButton("🔄 刷新")
        b_ref.clicked.connect(self.refresh_all)
        b_params = QPushButton("⚙ 下单参数")
        b_params.setToolTip("每单股数 / 每轮与全天上限 / ETF·股票日限，在「工作台 → 选股」层统一配置")
        b_params.clicked.connect(self._open_order_params)
        for _w in (self.ao_run_chk, b_tick, b_stop, b_ref, b_params):
            ctrl.addWidget(_w)
        ctrl.addStretch(1)
        box_v.addLayout(ctrl)
        # 2026-12-29 用户口径：删除「分工...才报真单」说明行
        self.pick_split_lbl = QLabel("")
        self.pick_split_lbl.hide()
        _periods = ("短线", "中线", "长线", "基金")

        # ── 🧪 paper 轨：只留总启用开关，不设周期（默认全周期本地统计） ──
        paper_group = QGroupBox("🧪 paper 模拟盘")
        pl = QHBoxLayout(paper_group)
        pl.setContentsMargins(8, 4, 8, 4)
        pl.setSpacing(8)
        self.pa_enabled = QCheckBox("启用")
        self.pa_enabled.setToolTip("关闭则模拟盘每日选股不触发（不影响 QMT 轨）")
        self.pa_enabled.toggled.connect(lambda _v: self._on_ao_changed())
        pl.addWidget(self.pa_enabled)
        b_pick = QPushButton("🎯 启用每日选股")
        b_pick.setToolTip("幂等启用 paper 模拟盘每日选股任务")
        b_pick.clicked.connect(self._enable_daily_pick_paper)
        pl.addWidget(b_pick)
        pl.addStretch(1)
        box_v.addWidget(paper_group)

        # ── ⚡ QMT 实盘：删除「启用/参与周期」行，默认全周期打开；
        #    只保留一行「QMT 实盘：总闸 短线 中线 长线 基金」五个勾选框，
        #    与「账户管理 → QMT系统状态」共用 live_trade_switch。 ──
        qmt_group = QGroupBox("")
        qmt_group.setStyleSheet("QGroupBox{border:0; margin:0; padding:0;}")
        ql = QHBoxLayout(qmt_group)
        ql.setContentsMargins(8, 2, 8, 2)
        ql.setSpacing(8)
        self.qmt_enabled = QCheckBox("")
        self.qmt_enabled.setChecked(True)
        self.qmt_enabled.hide()
        self.qmt_period_chks = {}
        ql.addWidget(QLabel("QMT 实盘 :"))
        self.ao_gate_chks = {}
        self._ao_gate_syncing = False
        _gate_map = (("TRADE_LIVE", "总闸", "全局实盘总闸：关=本地统计；开=按勾选周期发送到 QMT"),
                     ("LIVE_SHORT", "短线", "短线选股新开仓买单放行"),
                     ("LIVE_MID", "中线", "中线选股新开仓买单放行"),
                     ("LIVE_LONG", "长线", "长线选股新开仓买单放行"),
                     ("LIVE_FUND", "基金", "基金新开仓买单放行"))
        for _k, _label, _tip in _gate_map:
            _cb = QCheckBox(_label)
            _cb.setToolTip(_tip)
            _cb.toggled.connect(lambda on, k=_k: self._on_ao_gate_toggled(k, on))
            self.ao_gate_chks[_k] = _cb
            ql.addWidget(_cb)
        self.ao_gate_lbl = QLabel("")
        self.ao_gate_lbl.hide()
        ql.addStretch(1)
        box_v.addWidget(qmt_group)
        self._refresh_ao_gates()

        # 参数行 3：日亏损熔断（执行风控，留在本层）
        rk = QHBoxLayout()
        rk.setSpacing(8)
        rk.addWidget(QLabel("日亏损熔断"))
        self.ao_loss_limit = QDoubleSpinBox()
        self.ao_loss_limit.setRange(0, 100000)
        self.ao_loss_limit.setDecimals(0)
        self.ao_loss_limit.setValue(1000)
        self.ao_loss_limit.setSuffix(" 元(0=关)")
        self.ao_loss_limit.setToolTip("今日任务已实现亏损达到该值即熔断；次日自动恢复")
        rk.addWidget(self.ao_loss_limit)
        rk.addWidget(QLabel("四周期输入源"))
        self.ao_src_group = QButtonGroup(self)
        self.ao_src_group.setExclusive(True)
        self.ao_src_chain = QRadioButton("原选股链")
        self.ao_src_ambush = QRadioButton("备选池埋伏")
        self.ao_src_group.addButton(self.ao_src_chain, 0)
        self.ao_src_group.addButton(self.ao_src_ambush, 1)
        self.ao_src_chain.toggled.connect(lambda _v: self._on_ao_changed())
        rk.addWidget(self.ao_src_chain)
        rk.addWidget(self.ao_src_ambush)
        b_trip = QPushButton("🛑 手动熔断")
        b_trip.clicked.connect(self._on_trip_loss)
        b_reset = QPushButton("↺ 解除熔断")
        b_reset.clicked.connect(self._on_reset_loss)
        rk.addWidget(b_trip); rk.addWidget(b_reset)
        self.ao_risk_lbl = QLabel("—")
        self.ao_risk_lbl.setWordWrap(True)
        rk.addWidget(self.ao_risk_lbl, 1)
        box_v.addLayout(rk)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.ao_save_btn = QPushButton("💾 保存")
        self.ao_save_btn.setMinimumHeight(28)
        self.ao_save_btn.setCursor(Qt.PointingHandCursor)
        self.ao_save_btn.clicked.connect(self._save_auto_orders_cfg)
        row2.addWidget(self.ao_save_btn)
        self.ao_status = QLabel("—")
        self.ao_status.setStyleSheet("color:#8A8F98; font-size:15px;")
        self.ao_status.setToolTip("配置文件：" + auto_orders_cfg_path())
        row2.addWidget(self.ao_status, 1)
        box_v.addLayout(row2)
        self._ao_syncing = False
        self.ao_dirty = False
        self.ao_loss_limit.valueChanged.connect(lambda _v: self._on_ao_changed())
        self._refresh_auto_orders_cfg(force=True)
        return box

    def _open_order_params(self):
        """打开工作台→选股的「下单参数」同源弹窗（不在此页重复配置项）。"""
        try:
            from ui.gui.refresh_tab import open_order_param_dialog
            open_order_param_dialog(self)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "下单参数", "打开失败：%s" % str(e)[:120])

    def _on_ao_changed(self):
        if getattr(self, "_ao_syncing", False):
            return
        self.ao_dirty = True
        self.ao_status.setStyleSheet("color:#FFB74D; font-size:15px; font-weight:bold;")
        self.ao_save_btn.setStyleSheet(
            "QPushButton{background:#E65100;color:#fff;font-weight:bold;"
            "border:1px solid #FFB74D;border-radius:5px;padding:4px 12px;font-size:15px;}")
        self.ao_status.setText("⚠ 有未保存修改 —— 点「💾 保存」后立即生效")
        self.ao_save_btn.setText("💾 保存 *")

    def _ao_sent_today(self):
        try:
            sp = os.path.join(find_repo_root(), "data", "records", "auto_orders_state.json")
            with open(sp, encoding="utf-8") as f:
                st = json.load(f) or {}
            if str(st.get("date") or "") == time.strftime("%Y-%m-%d"):
                return len(st.get("sent") or [])
        except Exception:  # noqa: BLE001
            pass
        return 0

    def _ao_status_text(self):
        gates = self.ao_gate_chks
        live_on = bool(gates.get("TRADE_LIVE") and gates["TRADE_LIVE"].isChecked())
        pmap = {"LIVE_SHORT": "短", "LIVE_MID": "中", "LIVE_LONG": "长", "LIVE_FUND": "基"}
        live = "/".join(lbl for k, lbl in pmap.items()
                        if gates.get(k) and gates[k].isChecked()) or "无"
        return ("paper=%s(全周期本地)｜QMT实盘=%s[%s] · 今日已下%d只"
                % ("开" if self.pa_enabled.isChecked() else "关",
                   "开" if live_on else "关", live, self._ao_sent_today()))

    def _refresh_risk_status(self):
        if not hasattr(self, "ao_risk_lbl"):
            return
        try:
            cfg = AJ.load_channel()
            if not getattr(self, "ao_dirty", False):
                self._ao_syncing = True
                self.ao_loss_limit.setValue(float(cfg.get("daily_loss_limit") or 0))
                self._ao_syncing = False
            st = AJ.risk_status()
            lim = float(cfg.get("daily_loss_limit") or 0)
            txt = ("🛑 已熔断｜今日 %.2f 元 / 线 %.0f 元｜%s"
                   if st.get("tripped") else "今日已实现 %+.2f 元 / 熔断线 %s")
            if st.get("tripped"):
                self.ao_risk_lbl.setText(txt % (float(st.get("pnl") or 0), lim, st.get("reason") or ""))
                self.ao_risk_lbl.setStyleSheet("color:#FF5252;font-weight:bold;")
            else:
                self.ao_risk_lbl.setText(txt % (float(st.get("pnl") or 0),
                                                ("%.0f 元" % lim) if lim > 0 else "关闭"))
                self.ao_risk_lbl.setStyleSheet("color:#8A8F98;")
        except Exception as e:  # noqa: BLE001
            self.ao_risk_lbl.setText("熔断状态读失败：%s" % str(e)[:80])

    def _on_trip_loss(self):
        try:
            st = AJ.trip_daily_loss("人工熔断")
            self._log("🛑 已手动触发日亏损熔断（今日 %+.2f 元）" % float(st.get("pnl") or 0))
            self._refresh_risk_status()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "熔断失败", str(e)[:120])

    def _on_reset_loss(self):
        try:
            AJ.reset_daily_loss()
            self._log("↺ 已解除日亏损熔断")
            self._refresh_risk_status()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "解除失败", str(e)[:120])

    def _refresh_ao_gates(self):
        """与「账户管理 → QMT系统状态」共用 live_trade_switch 状态文件。"""
        if not hasattr(self, "ao_gate_chks"):
            return
        try:
            from live import live_trade_switch as _lts
            st = _lts.status()
        except Exception as e:  # noqa: BLE001
            self.ao_gate_lbl.setText("闸门读取失败：%s" % str(e)[:60])
            return
        periods = st.get("periods") or st.get("sub") or {}
        pm = {"LIVE_SHORT": "short", "LIVE_MID": "mid",
              "LIVE_LONG": "long", "LIVE_FUND": "fund"}
        self._ao_gate_syncing = True
        try:
            self.ao_gate_chks["TRADE_LIVE"].setChecked(bool(st.get("TRADE_LIVE")))
            for k, _cb in self.ao_gate_chks.items():
                if k != "TRADE_LIVE":
                    _cb.setChecked(bool(periods.get(pm.get(k))))
        finally:
            self._ao_gate_syncing = False
        eff = st.get("effective") or {}
        self.ao_gate_lbl.setText("总闸=%s｜%s" % (
            "开" if st.get("TRADE_LIVE") else "关",
            "、".join("%s=%s" % ({"short": "短", "mid": "中", "long": "长",
                                  "fund": "基"}.get(k, k), "实盘" if v else "模拟")
                      for k, v in eff.items()) or "—"))

    def _on_ao_gate_toggled(self, key, on):
        if getattr(self, "_ao_gate_syncing", False):
            return
        try:
            from live import live_trade_switch as _lts
            _lts.set_flags({key: bool(on)})
        except Exception as e:  # noqa: BLE001
            self.ao_gate_lbl.setText("闸门写入失败：%s" % str(e)[:60])
        self._refresh_ao_gates()

    def _refresh_auto_orders_cfg(self, force=False):
        self._refresh_risk_status()
        self._refresh_ao_gates()
        if not hasattr(self, "pa_enabled"):
            return
        if getattr(self, "ao_dirty", False) and not force:
            return  # 保留用户尚未保存的界面修改
        cfg = load_auto_orders_cfg()
        self._ao_syncing = True
        try:
            _def = ["短线", "中线", "长线", "基金"]
            def _periods(key):
                v = cfg.get(key, cfg.get("allowed_periods", _def))
                if isinstance(v, str):
                    v = [x.strip() for x in v.split(",") if x.strip()]
                return set(v if v is not None else _def)
            self.pa_enabled.setChecked(bool(cfg.get("paper_enabled", cfg.get("enabled", True))))
            self.ao_src_ambush.setChecked(str(cfg.get("usecase_input_source") or "chain").lower() == "ambush")
        finally:
            self._ao_syncing = False
        self.ao_dirty = False
        self.ao_save_btn.setText("💾 保存")
        self.ao_save_btn.setStyleSheet(
            "QPushButton{background:#1565C0;color:#E6EDF3;border:1px solid #2E3B46;"
            "border-radius:5px;padding:4px 12px;font-size:15px;}"
            "QPushButton:hover{background:#1976D2;}")
        self.ao_status.setStyleSheet("color:#8A8F98; font-size:15px;")
        self.ao_status.setText("已生效：%s" % self._ao_status_text())

    def _save_auto_orders_cfg(self):
        if getattr(self, "_ao_syncing", False):
            return
        try:
            pa_on = bool(self.pa_enabled.isChecked())
            _all = ["短线", "中线", "长线", "基金"]
            # QMT 选股四周期默认全开；真实报单由下方「QMT 实盘」总闸+分周期勾选决定
            updates = {
                "enabled": True, "selection_target": "both",
                "paper_enabled": pa_on, "paper_periods": _all,
                "qmt_enabled": True, "qmt_periods": _all,
                "allowed_periods": _all,
                "usecase_input_source": "ambush" if self.ao_src_ambush.isChecked() else "chain",
            }
            AJ.save_channel({"daily_loss_limit": float(self.ao_loss_limit.value())})
            save_auto_orders_cfg(updates)
            try:
                if pa_on:
                    AJ.ensure_daily_pick_paper_job()
                jobs = AJ.load_jobs()
                for job in jobs:
                    if job.get("template") == "pick_auto":
                        job["enabled"] = pa_on
                        job.setdefault("params", {})["periods"] = _all
                AJ.save_jobs(jobs)
                if self.engine is not None:
                    self.engine.jobs = jobs
            except Exception:  # noqa: BLE001
                pass
            self._log("双轨配置已保存：paper=%s(全周期本地) · QMT选股四周期全开(实盘放行看总闸+分周期) · 熔断线 %.0f 元"
                      % ("开" if pa_on else "关", float(self.ao_loss_limit.value())))
            self._refresh_auto_orders_cfg(force=True)
        except Exception as e:  # noqa: BLE001
            self.ao_status.setText("❌ 保存失败: %s" % str(e)[:80])

    def _enable_daily_pick_paper(self):
        """幂等启用「模拟盘每日选股」任务并同步引擎任务列表。"""
        try:
            job, st = AJ.ensure_daily_pick_paper_job()
            jobs = AJ.load_jobs()
            if self.engine is not None:
                self.engine.jobs = jobs
            self.refresh_all()
            msg = {"created": "已新建并启用", "updated": "已修复并启用",
                   "exists": "已启用（无需改动）"}.get(st, st)
            self._log("🎯 模拟盘每日选股：%s「%s」｜paper 全周期本地统计，每交易日一次；QMT 选股信号按总闸+周期放行"
                      % (msg, job.get("name")))
        except Exception as e:  # noqa: BLE001
            self._log("❌ 启用模拟盘每日选股失败：%s" % str(e)[:120])
            return
        self._refresh_auto_orders_cfg(force=True)
        self.ao_status.setStyleSheet("color:#66BB6A; font-size:15px; font-weight:bold;")
        self.ao_status.setText("✅ 已保存 %s · 即时生效｜%s"
                               % (time.strftime("%H:%M:%S"), self._ao_status_text()))

    # ── 实盘闸门（TRADE_LIVE + 四周期开关）──
    def _gate_status(self):
        try:
            from live import live_trade_switch as _lts
            return _lts.status()
        except Exception as e:  # noqa: BLE001
            return {"TRADE_LIVE": False, "periods": {}, "effective": {}, "flags": {},
                    "env_overrides": {}, "note": str(e)}

    def _refresh_gates(self):
        if not hasattr(self, "_gate_checks"):
            return
        st = self._gate_status()
        self._gate_syncing = True
        try:
            self._gate_checks["TRADE_LIVE"].setChecked(bool(st.get("TRADE_LIVE")))
            periods = st.get("periods") or st.get("sub") or {}
            for _k, _cb in self._gate_checks.items():
                if _k == "TRADE_LIVE":
                    continue
                _p = {"LIVE_SHORT": "short", "LIVE_MID": "mid",
                      "LIVE_LONG": "long", "LIVE_FUND": "fund"}.get(_k)
                _cb.setChecked(bool(periods.get(_p)))
        finally:
            self._gate_syncing = False
        eff = st.get("effective") or {}
        envs = st.get("env_overrides") or {}
        lbl = {"short": "短线", "mid": "中线", "long": "长线", "fund": "基金"}
        txt = "总闸=%s｜%s" % (
            "开" if st.get("TRADE_LIVE") else "关",
            "、".join("%s=%s" % (lbl.get(k, k), "实盘" if v else "模拟")
                     for k, v in eff.items()) or "—")
        if envs:
            txt += "｜⚠ 环境变量覆盖: " + ",".join(envs.keys())
        self.gate_lbl.setText(txt)
        self.gate_lbl.setStyleSheet(
            "color:#C62828; font-size:15px; font-weight:bold;" if st.get("TRADE_LIVE")
            else "color:#8A8F98; font-size:15px;")

    def _on_gate_toggled(self, key, on):
        if getattr(self, "_gate_syncing", False):
            return
        try:
            from live import live_trade_switch as _lts
            _lts.set_flags({key: bool(on)})
            self._log("实盘闸门 %s → %s" % (key, "开" if on else "关"))
        except Exception as e:  # noqa: BLE001
            self._log("实盘闸门写入失败: %s" % str(e)[:80])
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
                ("⚡QMT" if j.get("channel") == "qmt" or j.get("allow_live") else "🧪paper"),
                "%d / %d" % (int(st.get("fired_today") or 0), int(stats.get("fires") or 0)),
                st.get("last_action") or "—",
            ]
            for c, text in enumerate(items):
                it = QTableWidgetItem(text)
                if c == 0:
                    it.setForeground(QColor("#2ecc71" if enabled else "#888888"))
                elif c == 5 and "QMT" in text:
                    it.setForeground(QColor("#FFAB40"))
                self.job_table.setItem(i, c, it)
        self.job_table.blockSignals(False)
        n_en = sum(1 for j in jobs if j.get("enabled"))
        self.jobs_view_btn.setText("📋 已存任务 %d（启用 %d）" % (len(jobs), n_en))
        if jobs and not self.current_id and self.left_stack.currentIndex() == 0:
            # 仅在「已存任务」视角自动选中首条；默认候选来源视角不预填高息埋伏任务
            self.job_table.selectRow(0)
        self._update_toggle_text()

    def _focus_job(self, job_id):
        """切到「已存任务」视图并选中指定任务（保存/新建/复制后让用户直接看到记录）。"""
        self.jobs_view_btn.blockSignals(True)
        self.jobs_view_btn.setChecked(True)
        self.jobs_view_btn.blockSignals(False)
        self.left_stack.setCurrentIndex(0)
        jobs = self.engine.jobs if self.engine else []
        for i, j in enumerate(jobs):
            if j.get("id") == job_id:
                self.job_table.blockSignals(True)
                self.job_table.selectRow(i)
                self.job_table.blockSignals(False)
                try:
                    self.job_table.scrollToItem(self.job_table.item(i, 0))
                except Exception:  # noqa: BLE001
                    pass
                break
        self._update_toggle_text()

    def _refresh_account(self):
        if not self.engine:
            self.acct_lbl.setText("账户 —（网关不可用）")
            return
        live = getattr(self, "_channel", "paper") == "qmt"
        self.acct_lbl.setStyleSheet(
            "font-weight:bold; color:#FF5252;" if live else "font-weight:bold;")
        acc = self.engine.account()
        pos = self.engine.positions()
        mv = sum(float((p or {}).get("market_value") or 0) for p in pos.values())
        self.acct_lbl.setText(
            "总资产 %s ｜ 可用 %s ｜ 持仓 %d 只（成本市值 %s）｜ 组合浮亏 %s ｜ %s"
            % (_fmt(acc.get("total_value"), 0), _fmt(acc.get("cash"), 0), len(pos),
               _fmt(mv, 0), _fmt(float(acc.get("drawdown") or 0) * 100, 2) + "%",
               "⚡ QMT 实盘通道·真实报单" if live else "paper模拟盘·不下真单"))

    def _refresh_log(self):
        qmt_view = bool(getattr(self, "log_view_btn", None) and self.log_view_btn.isChecked())
        self.log_view_btn.setText("QMT 实盘委托" if qmt_view else "本地任务流水")
        if qmt_view:
            # QMT 真实委托视角：读 orders_export.json（与本地 paper 模拟流水严格分开）
            try:
                root = find_repo_root()
                doc = json.load(open(os.path.join(root, "data", "qmt_bridge", "orders_export.json"),
                                     encoding="utf-8")) or {}
                exp = list(doc.get("orders") or [])
            except Exception:  # noqa: BLE001
                exp = []
            self._log_recs = []   # QMT 视角不支持本地撤/改单入口
            rows = []
            _st = {50: "已报", 54: "已撤", 55: "部撤", 56: "已成", 57: "部成"}
            for o in reversed(exp[-200:]):
                try:
                    st = int(o.get("status"))
                except Exception:  # noqa: BLE001
                    st = 0
                t = str(o.get("time") or "")
                ts = ("%s-%s-%s %s:%s:%s" % (t[:4], t[4:6], t[6:8], t[8:10], t[10:12], t[12:14])
                      if len(t) >= 14 else str(o.get("ts") or ""))
                rows.append({"ts": ts, "channel": "⚡QMT", "job": "QMT委托",
                             "symbol": o.get("code") or "",
                             "side": "买入 ▲" if o.get("side") == "buy" else "卖出 ▼",
                             "price": o.get("price"), "qty": o.get("qty"),
                             "result": "%s(%s)" % (_st.get(st, st), st),
                             "detail": str(o.get("remark") or o.get("order_id") or "")})
        else:
            rows = AJ.read_log(200)
            self._log_recs = list(reversed(rows))
        self.log_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            sym = r.get("symbol") or ""
            side = {"buy": "买入 ▲", "sell": "卖出 ▼"}.get(r.get("side"), r.get("error") and "异常" or "—")
            res_txt = r.get("result") or ""
            if r.get("live"):
                res_txt = "⚡" + res_txt
            detail = r.get("note") or r.get("reason") or r.get("error") or r.get("detail") or ""
            if r.get("route"):
                detail = ("%s ｜route=%s" % (detail, r["route"])).strip(" ｜")
            ch = r.get("channel") or ("⚡QMT" if r.get("live") else "🧪paper")
            items = [r.get("ts") or "", ch, r.get("job") or "", sym, side,
                     _fmt(r.get("price")), str(r.get("qty") or ""), res_txt, detail]
            for c, text in enumerate(items):
                it = QTableWidgetItem(str(text))
                if c == 4:
                    it.setForeground(QColor("#e74c3c" if r.get("side") == "buy"
                                            else "#2ecc71" if r.get("side") == "sell" else "#888888"))
                elif c == 7 and r.get("live"):
                    it.setForeground(QColor("#FF5252" if res_txt in ("⚡submitted", "⚡filled")
                                            else "#FFAB40"))
                self.log_table.setItem(i, c, it)
        self._refresh_job_attribution()

    def _refresh_job_attribution(self):
        if not hasattr(self, "attr_job_table"):
            return
        items = AJ.job_attribution()
        self.attr_job_table.setRowCount(len(items))
        for i, (_jid, st) in enumerate(items):
            wr = ("%.0f%%" % (st["win"] / st["closed"] * 100)) if st["closed"] else "—"
            vals = [st["name"], st["template"], st.get("channel") or "—",
                    st["fires"], st["closed"], wr, "%+.2f" % st["pnl"], st["last"][:19]]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c == 6:
                    it.setForeground(QColor("#FF6B6B" if st["pnl"] > 0
                                            else "#4CD97B" if st["pnl"] < 0 else "#E6EDF3"))
                self.attr_job_table.setItem(i, c, it)

    # ── 撤单 / 改单 ──
    def _selected_log_rec(self):
        rows = self.log_table.selectionModel().selectedRows() if hasattr(self.log_table, "selectionModel") else []
        if not rows:
            QMessageBox.information(self, "撤单/改单", "请先在「📜 执行流水」选中一条委托记录")
            return None
        recs = getattr(self, "_log_recs", [])
        idx = rows[0].row()
        return recs[idx] if 0 <= idx < len(recs) else None

    def _on_cancel_order(self):
        if getattr(self, "log_view_btn", None) and self.log_view_btn.isChecked():
            QMessageBox.information(self, "撤单", "QMT 实盘委托视角只读；请切回「本地任务流水」撤改单")
            return
        rec = self._selected_log_rec()
        if not rec:
            return
        if rec.get("result") != "submitted":
            QMessageBox.information(self, "撤单", "仅「submitted（已报）」委托可撤；当前状态：%s"
                                    % (rec.get("result") or "—"))
            return
        ans = AJ.cancel_order(rec)
        self._log(("✅ " if ans.get("ok") else "⚠ ") + ans.get("reason", ""))
        if not ans.get("ok"):
            QMessageBox.information(self, "撤单", ans.get("reason", ""))
        self.refresh_all()

    def _on_amend_order(self):
        if getattr(self, "log_view_btn", None) and self.log_view_btn.isChecked():
            QMessageBox.information(self, "改单", "QMT 实盘委托视角只读；请切回「本地任务流水」撤改单")
            return
        rec = self._selected_log_rec()
        if not rec:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("改单（撤原单 + 新价/新量）")
        dlg.resize(380, 150)
        form = QFormLayout(dlg)
        ed_px = QDoubleSpinBox(); ed_px.setRange(0, 100000); ed_px.setDecimals(3)
        ed_px.setValue(float(rec.get("price") or 0))
        ed_qty = QSpinBox(); ed_qty.setRange(0, 1000000)
        ed_qty.setValue(int(rec.get("qty") or 0))
        form.addRow("新价格", ed_px); form.addRow("新数量", ed_qty)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec_() != QDialog.Accepted:
            return
        ans = AJ.amend_order(rec, price=ed_px.value(), qty=ed_qty.value())
        self._log("✏️ 改单：%s %s → %.3f × %d" % (
            rec.get("job") or "", rec.get("symbol") or "", ans["price"], ans["qty"]))
        self.refresh_all()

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
        self._focus_job(job["id"])
        self._log("＋ 已新建任务：%s（记得点「💾 保存任务」并「▶ 启用」）" % AJ.TEMPLATES[template]["label"])

    def _save_job(self):
        job = self._current()
        if not job:
            # 候选股点击后是「未保存草稿」：首次保存时才创建任务记录
            if not self.engine:
                return
            cur = self.stack.currentWidget()
            tmpl = None
            for k, f in self.forms.items():
                if f is cur:
                    tmpl = k
                    break
            tmpl = tmpl or "single_buy"
            job = AJ.new_job(tmpl)
            self.engine.jobs.append(job)
            self.current_id = job["id"]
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
        # 双轨口径：任务本身不持有实盘授权，由 QMT 栏周期实盘放行 + 总闸统一决定
        job["allow_live"] = False
        self.engine.save()
        self._refresh_jobs()
        self._focus_job(job["id"])
        self._log("💾 已保存：%s（实盘放行在「⚙自动选股配置 → QMT 栏」勾选）" % name)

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
        dup["allow_live"] = False   # 复制出的副本不继承实盘白名单，必须重新显式勾选+保存
        dup["state"] = AJ.new_job(job["template"])["state"]
        dup["stats"] = {"fires": 0, "buys": 0, "sells": 0}
        self.engine.add(dup)
        self.current_id = dup["id"]
        self._refresh_jobs()
        self._load_job(dup)
        self._focus_job(dup["id"])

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
        was_live = getattr(self, "_channel", "paper") == "qmt"
        msg = "把所有任务置为暂停？" + ("\n同时关闭 QMT 实盘通道，切回 paper 模拟盘。" if was_live else "")
        if QMessageBox.question(self, "全部急停", msg) != QMessageBox.Yes:
            return
        self.engine.pause_all()
        self.run_chk.setChecked(False)
        if was_live:
            self._switch_channel("paper")
        self._refresh_jobs()
        self._log("🛑 全部急停：所有任务已暂停" + ("，实盘通道已关闭（paper）" if was_live else ""))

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
            tag = "⚡实盘" if rec.get("live") else "paper"
            detail = rec.get("note") or rec.get("reason") or ""
            if rec.get("route"):
                detail = ("%s ｜route=%s" % (detail, rec["route"])).strip(" ｜")
            self._log("· %s [%s] %s %s %s股 @%s → %s ｜ %s"
                      % (rec.get("ts", ""), tag, rec.get("job", ""), rec.get("symbol", ""),
                         rec.get("qty"), _fmt(rec.get("price")),
                         rec.get("result"), detail))
        self._refresh_jobs()
        self._refresh_account()
        self._refresh_log()
        self._refresh_channel_ui()

    def _log(self, msg):
        from datetime import datetime
        self.run_log.append("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg))
