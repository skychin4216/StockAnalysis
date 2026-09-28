# -*- coding: utf-8 -*-
"""ETF 选股思路实验室 · exe 视图（2026-09-11 新增）

与 APK 侧 `EtfStrategyLabPanel.kt` 对应的 PC 版视图：由 ETF 页签「🧪 思路实验室」
按钮唤起，专门分析「如何选择 ETF」。五个区块：

  ① 参数        生效参数展示 + 编辑 / 恢复默认 / 重新运行
  ② 选股判定    13 只 ETF 五条件（RS/MACD/OBV/RSI/位置）命中明细 + 推荐分
  ③ 买卖/做T信号 底仓买入 / 底仓清仓 / 正T低吸 / 反T高抛
  ④ 回测        T+1 开盘成交、单仓状态机、大盘门控，胜率/盈亏比/收益/回撤
  ⑤ 网格拟合    搜索「信号口径 × 阈值 × 离场参数」最优组合，一键应用 → 修正选股思路

引擎：smalltools/_etf_strategy_lab.py（报告 data/_etf_lab_report.json）。
"""
import json
import os
import subprocess
import sys

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (QCheckBox, QDialog, QDoubleSpinBox, QFormLayout,
                             QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QSpinBox, QTableWidget, QTableWidgetItem,
                             QTabWidget, QTextEdit, QVBoxLayout, QWidget)

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..",
                 "smalltools"))
_SCRIPT = os.path.join(_SMALLTOOLS, "_etf_strategy_lab.py")
_PARAMS = os.path.join(_SMALLTOOLS, "data", "_etf_lab_params.json")

SIGNAL_LABEL = {"strict": "五条件全中", "core": "④⑤③+①或②", "rsi_pos": "④RSI+⑤回撤"}


class LabWorker(QThread):
    """后台跑 _etf_strategy_lab.py --json，返回报告 dict。"""
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, extra_args=None, parent=None):
        super().__init__(parent)
        self.extra_args = extra_args or ["--json", "--no-fetch"]

    def run(self):
        try:
            cmd = [sys.executable, _SCRIPT] + self.extra_args
            proc = subprocess.run(cmd, cwd=_SMALLTOOLS, capture_output=True,
                                  text=True, encoding="utf-8", timeout=600)
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "exit != 0")[-800:])
            # --json 输出夹在日志里，取首个 '{' 到最后一个 '}'
            out = proc.stdout
            s, e = out.find("{"), out.rfind("}")
            if s < 0 or e < 0:
                raise RuntimeError("脚本未输出 JSON：" + out[-400:])
            report = json.loads(out[s:e + 1])
            self.done_signal.emit(report)
        except Exception as exc:  # noqa: BLE001
            self.error_signal.emit(str(exc))


class ParamDialog(QDialog):
    """① 参数编辑（QDoubleSpinBox / QSpinBox / QCheckBox）。"""

    def __init__(self, params, parent=None):
        super().__init__(parent)
        self.setWindowTitle("📝 ETF 思路参数")
        self.setMinimumWidth(380)
        self.p = params
        form = QFormLayout(self)

        self.gate = QCheckBox("启用大盘门控（沪深300 close>MA20>MA60）")
        self.gate.setChecked(bool(params.get("use_gate", True)))
        form.addRow(self.gate)

        self.signal = None
        from PyQt5.QtWidgets import QComboBox
        self.signal = QComboBox()
        for k, v in SIGNAL_LABEL.items():
            self.signal.addItem(f"{k} · {v}", k)
        idx = self.signal.findData(params.get("signal", "strict"))
        self.signal.setCurrentIndex(max(idx, 0))
        form.addRow("信号口径", self.signal)

        def spin(v, lo, hi, dec=0, step=1.0):
            w = QDoubleSpinBox() if dec else QSpinBox()
            w.setRange(lo, hi)
            if dec:
                w.setDecimals(dec)
                w.setSingleStep(step)
                w.setValue(float(v))
            else:
                w.setValue(int(v))
            return w

        self.rsi_hi = spin(params["rsi_hi"], 20, 90)
        self.dd_lo = spin(params["dd_lo"], 0, 90)
        self.dd_hi = spin(params["dd_hi"], 0, 95)
        self.tp = spin(params["tp"], 0.5, 30, dec=1, step=0.5)
        self.sl = spin(params["sl"], -40, -0.5, dec=1, step=0.5)
        self.hold = spin(params["hold"], 3, 120)
        self.cool = spin(params["cool"], 1, 120)
        self.t_buy = spin(params["t_buy_rsi"], 5, 50)
        self.t_sell = spin(params["t_sell_rsi"], 50, 95)
        self.overbought = spin(params["rsi_overbought"], 55, 95)
        for label, w in [("选股 RSI6 上限（下限固定 30）", self.rsi_hi),
                         ("250日高回撤 下限 %", self.dd_lo),
                         ("250日高回撤 上限 %", self.dd_hi),
                         ("止盈 tp %", self.tp),
                         ("止损 sl %（负数）", self.sl),
                         ("时间离场 持有交易日", self.hold),
                         ("平仓后冷却交易日", self.cool),
                         ("正T低吸 RSI6 ≤", self.t_buy),
                         ("反T高抛 RSI6 ≥", self.t_sell),
                         ("底仓清仓超买线 RSI6 >", self.overbought)]:
            form.addRow(label, w)

        btns = QHBoxLayout()
        ok = QPushButton("保存并重跑")
        ok.clicked.connect(self.accept)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        btns.addStretch()
        btns.addWidget(ok)
        btns.addWidget(cancel)
        form.addRow(btns)

    def result_params(self):
        return dict(self.p,
                    use_gate=self.gate.isChecked(),
                    signal=self.signal.currentData(),
                    rsi_hi=self.rsi_hi.value(), dd_lo=self.dd_lo.value(),
                    dd_hi=self.dd_hi.value(), tp=self.tp.value(), sl=self.sl.value(),
                    hold=self.hold.value(), cool=self.cool.value(),
                    t_buy_rsi=self.t_buy.value(), t_sell_rsi=self.t_sell.value(),
                    rsi_overbought=self.overbought.value())


class EtfLabDialog(QDialog):
    """ETF 选股思路实验室主视图（五区块）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("🧪 ETF 选股思路实验室")
        self.resize(1180, 760)
        self.worker = None
        self.report = {}
        self._init_ui()
        self.rerun()

    # ---------------- UI ----------------
    def _init_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.status = QLabel("状态: —")
        top.addWidget(self.status)
        top.addStretch()
        self.edit_btn = QPushButton("📝 编辑参数")
        self.edit_btn.clicked.connect(self._edit_params)
        self.reset_btn = QPushButton("♻ 恢复默认")
        self.reset_btn.clicked.connect(self._reset_params)
        self.fit_btn = QPushButton("✅ 应用最佳拟合")
        self.fit_btn.clicked.connect(self._apply_best)
        self.refresh_btn = QPushButton("🔄 重新运行")
        self.refresh_btn.clicked.connect(self.rerun)
        self.fetch_btn = QPushButton("📈 刷新行情并重跑")
        self.fetch_btn.clicked.connect(lambda: self.rerun(fetch=True))
        for b in (self.edit_btn, self.reset_btn, self.fit_btn,
                  self.refresh_btn, self.fetch_btn):
            top.addWidget(b)
        root.addLayout(top)

        self.gate_label = QLabel("大盘门控: —")
        self.gate_label.setWordWrap(True)
        self.gate_label.setStyleSheet("font-size:13px;font-weight:bold;padding:2px 6px;")
        root.addWidget(self.gate_label)

        self.tabs = QTabWidget()
        self.tab_params = QTextEdit()
        self.tab_signals = QTextEdit()
        self.tab_backtest = QTextEdit()
        for t in (self.tab_params, self.tab_signals, self.tab_backtest):
            t.setReadOnly(True)
            t.setStyleSheet("font-family:Consolas,monospace;font-size:12px;")
        self.tab_picks = self._table(
            ["名称", "代码", "收盘", "回撤250%", "RSI6", "RS", "MACD", "OBV", "命中", "状态"])
        self.tab_fits = self._table(
            ["信号口径", "RSI≤", "回撤区间", "tp/sl/hold", "笔数", "胜率", "总收益", "评分"])
        self.tab_fits.cellDoubleClicked.connect(self._on_fit_double_click)

        self.tabs.addTab(self.tab_params, "① 参数")
        self.tabs.addTab(self.tab_picks, "② 选股判定")
        self.tabs.addTab(self.tab_signals, "③ 买卖/做T")
        self.tabs.addTab(self.tab_backtest, "④ 回测")
        self.tabs.addTab(self.tab_fits, "⑤ 网格拟合")
        root.addWidget(self.tabs, 1)

        self.foot = QLabel("提示：⑤ 拟合表双击某行即可把该组参数应用为生效参数。")
        self.foot.setWordWrap(True)
        root.addWidget(self.foot)

    @staticmethod
    def _table(headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        return t

    # ---------------- 运行 ----------------
    def rerun(self, fetch=False, extra_args=None):
        if self.worker is not None and self.worker.isRunning():
            return
        args = list(extra_args) if extra_args else (["--json"] if fetch else ["--json", "--no-fetch"])
        self.status.setText("状态: ⏳ 运行中（本地行情 + 全历史回测 + 网格拟合）…")
        for b in (self.edit_btn, self.reset_btn, self.fit_btn,
                  self.refresh_btn, self.fetch_btn):
            b.setEnabled(False)
        self.worker = LabWorker(args)
        self.worker.done_signal.connect(self._on_done)
        self.worker.error_signal.connect(self._on_error)
        self.worker.start()

    def _on_done(self, report):
        self.report = report
        for b in (self.edit_btn, self.reset_btn, self.fit_btn,
                  self.refresh_btn, self.fetch_btn):
            b.setEnabled(True)
        self._render(report)

    def _on_error(self, msg):
        for b in (self.edit_btn, self.reset_btn, self.fit_btn,
                  self.refresh_btn, self.fetch_btn):
            b.setEnabled(True)
        self.status.setText("状态: ⚠ 运行失败")
        self.foot.setText("错误: " + msg)

    # ---------------- 渲染 ----------------
    def _render(self, r):
        if r.get("error"):
            self.status.setText("状态: ⚠ " + str(r["error"]))
            return
        p = r.get("params", {})
        self.status.setText(
            f"状态: 数据截至 {r.get('as_of','-')} · 池 {r.get('pool_size',0)} 只 · "
            f"信号口径 {p.get('signal','-')}")
        ok = bool(r.get("gate_ok"))
        self.gate_label.setText("大盘门控: " + str(r.get("gate_note", "-")))
        self.gate_label.setStyleSheet(
            "font-size:13px;font-weight:bold;padding:2px 6px;background:%s;"
            % ("#1d3a1d" if ok else "#3a1d1d"))

        # ① 参数
        self.tab_params.setPlainText(
            f"大盘门控（沪深300 结构多头） : {'开启' if p.get('use_gate') else '关闭'}\n"
            f"信号口径                    : {p.get('signal')} · "
            f"{SIGNAL_LABEL.get(p.get('signal'), '-')}\n"
            f"选股 RSI6 区间              : {p.get('rsi_lo'):.0f} ~ {p.get('rsi_hi'):.0f}\n"
            f"选股 250日高回撤区间        : {p.get('dd_lo'):.0f}% ~ {p.get('dd_hi'):.0f}%\n"
            f"底仓清仓超买线              : RSI6 > {p.get('rsi_overbought'):.0f}"
            "（或 RS 转绿 / MACD 死叉）\n"
            f"做T阈值                     : 正T低吸 ≤ {p.get('t_buy_rsi'):.0f} · "
            f"反T高抛 ≥ {p.get('t_sell_rsi'):.0f}\n"
            f"离场参数                    : tp +{p.get('tp')}% / sl {p.get('sl')}% / "
            f"{p.get('hold')}日 · 冷却{p.get('cool')}日\n"
            f"\n选股五条件：①RS绿转红 ②MACD金叉/DIF拐头 ③OBV上行 ④RSI6区间 ⑤距250日高回撤区间\n"
            f"参数文件：{_PARAMS}\n"
            f"引擎口径与 _etf_buy.py v0.3 的离场/门控/评分一致（双端同源）。"
        )

        # ② 选股判定
        picks = r.get("picks") or []
        self.tab_picks.setRowCount(0)
        for row in picks:
            i = self.tab_picks.rowCount()
            self.tab_picks.insertRow(i)
            vals = [row["name"], row["code"], f'{row["close"]:.3f}',
                    f'{row["dd250"]:.0f}', f'{row["rsi6"]:.0f}', row["ras"],
                    row["macd"], row["obv"], row["hits"],
                    "★入选" if row["selected"] else f'{row["pass"]}/5']
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                item.setTextAlignment(Qt.AlignCenter)
                if row["selected"]:
                    item.setBackground(Qt.darkGreen)
                self.tab_picks.setItem(i, c, item)

        # ③ 买卖/做T
        sigs = r.get("signals") or []
        if not sigs:
            txt = "（今日无信号。底仓条件全中才买入 —— 空仓多数时间是正确行为）\n"
        else:
            txt = "\n".join(f"[{s['kind']}] {s['name']} {s['code']} 收{s['close']:.3f}\n"
                            f"      {s['detail']}" for s in sigs) + "\n"
        self.tab_signals.setPlainText(txt)

        # ④ 回测
        st = r.get("stats") or {}
        if not st.get("n"):
            bt = "（当前参数未产生完整回合。可放宽 RSI/回撤区间，或在 ⑤ 应用拟合结果）\n"
        else:
            bt = (f"回合数            : {st['n']} 笔\n"
                  f"胜率              : {st['win_rate']:.1f}%\n"
                  f"平均盈利/亏损     : +{st['avg_win']:.2f}% / {st['avg_loss']:.2f}%\n"
                  f"盈亏比            : {st['profit_factor']:.2f}\n"
                  f"累计收益          : {st['total_ret']:+.1f}%\n"
                  f"年化收益          : {st['cagr']:+.1f}%\n"
                  f"最大回撤          : {st['mdd']:.1f}%\n"
                  f"平均持有          : {st['avg_days']:.0f} 交易日\n\n最近回合：\n")
            for t in (r.get("recent_trades") or []):
                bt += (f"  {t['code']}  {t['entry_d']}→{t['exit_d']}  "
                       f"{t['days']}日  {t['pnl_pct']:+.2f}%\n")
        self.tab_backtest.setPlainText(bt)

        # ⑤ 拟合
        fits = r.get("fits") or []
        self.tab_fits.setRowCount(0)
        self._fits = fits
        for idx, f in enumerate(fits):
            i = self.tab_fits.rowCount()
            self.tab_fits.insertRow(i)
            vals = [f["signal"], f'{f["rsi_hi"]:.0f}',
                    f'{f["dd_lo"]:.0f}~{f["dd_hi"]:.0f}%',
                    f'{f["tp"]}/{f["sl"]}/{f["hold"]}',
                    str(f["stats"]["n"]), f'{f["stats"]["win_rate"]:.1f}%',
                    f'{f["stats"]["total_ret"]:+.1f}%', f'{f["score"]:.1f}']
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                item.setTextAlignment(Qt.AlignCenter)
                if idx == 0:
                    item.setBackground(Qt.darkGreen)
                self.tab_fits.setItem(i, c, item)

        if not self.tab_fits.rowCount():
            self.foot.setText("⑤ 无可应用拟合结果：历史样本不足以形成 ≥8 笔回合，"
                              "请点「📈 刷新行情并重跑」拉更长历史。")

    # ---------------- 交互 ----------------
    def _edit_params(self):
        cur = self.report.get("params")
        if not cur:
            self.foot.setText("参数未加载，请先重新运行。")
            return
        dlg = ParamDialog(cur, self)
        if dlg.exec_() == QDialog.Accepted:
            np = dlg.result_params()
            os.makedirs(os.path.dirname(_PARAMS), exist_ok=True)
            with open(_PARAMS, "w", encoding="utf-8") as fp:
                json.dump(np, fp, ensure_ascii=False, indent=1)
            self.foot.setText("✅ 参数已保存为生效参数，正在重跑…")
            self.rerun()

    def _reset_params(self):
        if os.path.exists(_PARAMS):
            os.remove(_PARAMS)
        self.foot.setText("♻ 已恢复默认参数，正在重跑…")
        self.rerun()

    def _apply_best(self):
        self.foot.setText("✅ 正在把拟合最佳参数写回生效参数并重跑…")
        self.rerun(extra_args=["--json", "--no-fetch", "--apply-best"])

    def _on_fit_double_click(self, row, _col):
        fits = getattr(self, "_fits", [])
        if row < 0 or row >= len(fits):
            return
        f = fits[row]
        args = ["--json", "--no-fetch",
                "--set", f"signal={f['signal']}",
                "--set", f"rsi_hi={f['rsi_hi']:.0f}",
                "--set", f"dd_lo={f['dd_lo']:.0f}",
                "--set", f"dd_hi={f['dd_hi']:.0f}",
                "--set", f"tp={f['tp']}",
                "--set", f"sl={f['sl']}",
                "--set", f"hold={int(f['hold'])}"]
        self.foot.setText(f"✅ 已应用第 {row + 1} 行拟合参数并重跑…")
        self.rerun(extra_args=args)
