# -*- coding: utf-8 -*-
"""统计与信号（2026-10-26 新增，exe 为主）

三个子页，全部读 smalltools 落的文件 / 用 smalltools 跑，exe 只做展示：
  ① 正确率基线：`data/backtest/accuracy/history.jsonl`（每次 usecase 回测一行，
     三周期+基金 n/正确率/均收益/盈亏比/累计/回撤，并与上一次对比 Δ）
  ② 低位大阳线：`data/big_yang_scan.json`（`big_yang_low_pos.py --scan` 的当日扫描：
     涨≥7% + 量比<1.8 + pos60≤-15% = 历史胜率最高档）
  ③ 中线选股回测：`data/stats/mid_select_bt.json`（`mid_select_bt.py` 的产物：
     按大盘牛/震荡/熊/崩跌分组，对比五种中线选股思路的 f20 胜率与均收益）
"""
import json
import os

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                             QPlainTextEdit, QPushButton, QSpinBox, QTabWidget,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ui.gui import py_runner
from util.code_name import resolve_name  # 2026-12-13 统一补名

_UP = QColor("#C62828")
_DN = QColor("#1B7A3D")


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class StatsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.inner = QTabWidget()
        self.inner.addTab(self._build_baseline(), "2008-2026基线")
        self.inner.addTab(self._build_bt(), "正确率基线")
        self.inner.addTab(self._build_scan(), "低位大阳线")
        self.inner.addTab(self._build_mid(), "三周期选股回测")
        self.inner.addTab(self._build_signal_eff(), "策略信号效率")
        # 2026-12-23 用户口径：QMT 持仓已有独立 QMT 页，统计与信号只保留选股正确率/盈亏比/算法效率
        self.inner.addTab(self._build_archive(), "统计档案")
        lay.addWidget(self.inner)
        self.st_dir = py_runner.smalltools_dir()
        self.py = py_runner.python_exe()
        self.data = py_runner.data_dir()
        # 2026-12-22：统计页只读本地 stats_archive JSON，进入即显示（各子页仍有重载按钮）。
        self.reload_baseline()
        self.reload_bt()
        self.reload_scan()
        self.reload_mid()
        self.reload_signal_eff()
        self.reload_archive()

    # ══════════════════════ 子页0：2008-2026 基线（2026-12-21 重置）══════════════════════
    # 汇总近期落盘的 2008~2026 长周期回测基线：四周期全量（225 锚点/946 笔）、
    # 最新引擎抽样（19 锚点 step=12）、专项统计结论。全部只读 data/stats_archive。
    def _sec_label(self, text):
        lb = QLabel(text)
        lb.setStyleSheet("color:#1565C0;font-weight:bold;padding:2px 0;")
        return lb

    def _prep_table(self, t):
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setAlternatingRowColors(True)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        hh.setDefaultSectionSize(64)
        hh.setMinimumSectionSize(38)

    def _fit_cols(self, table, caps=None, stretch_col=None):
        """列宽按【表头字数】+内容自适应（2026-12-23：峰值合格率/最大回撤/峰值等标题不能被截断）。"""
        try:
            hh = table.horizontalHeader()
            hh.blockSignals(True)   # 初始化列宽不触发两表列宽联动（避免构造期递归/崩溃）
            try:
                hh.setSectionResizeMode(QHeaderView.Interactive)
                hh.setStretchLastSection(False)
                hh.setMinimumSectionSize(56)
                table.resizeColumnsToContents()
                for c in range(table.columnCount()):
                    hw = table.horizontalHeaderItem(c)
                    title = str(hw.text() if hw else "")
                    tw = sum(15 if ord(ch) > 127 else 8.5 for ch in title) + 18
                    content = table.columnWidth(c) + 10
                    cap = max((caps or {}).get(c, 130), tw)
                    table.setColumnWidth(c, int(max(56, min(max(tw, content), max(cap, 160)))))
                if stretch_col is not None:
                    hh.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
            finally:
                hh.blockSignals(False)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _f1(v):
        try:
            return "%.1f" % float(v)
        except (TypeError, ValueError):
            return "—"

    @staticmethod
    def _f2(v):
        try:
            return "%.2f" % float(v)
        except (TypeError, ValueError):
            return "—"

    def _load_json_rel(self, *rels):
        for rel in rels:
            p = os.path.join(self.data or "", rel)
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        return json.load(f) or {}
                except Exception:  # noqa: BLE001
                    return {}
        return {}

    def _mk_bt_table(self):
        cols = ["周期", "n", "收盘正确率%", "均收益%", "盈亏比", "峰值合格率%",
                "峰值≥3%", "峰值>5%", "均最高%", "累计%", "最大回撤%", "均持日", "中位持日",
                "每锚点笔数", "收益/回撤", "调整胜率%", "持仓效率%/日", "峰值命中n"]
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels(cols)
        self._prep_table(t)
        return t

    def _build_baseline(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(4)
        top = QHBoxLayout()
        self.bl_status = QLabel("读 data/stats_archive/bt_2008_full_merged.json 等")
        self.bl_status.setStyleSheet("color:#666;")
        self.bl_status.setWordWrap(True)
        top.addWidget(self.bl_status, 1)
        self.bl_reload = QPushButton("重载")
        self.bl_reload.clicked.connect(self.reload_baseline)
        top.addWidget(self.bl_reload)
        v.addLayout(top)

        v.addWidget(self._sec_label("① 四周期全量基线（2008-02-14 ~ 2026-12-14 · 225 锚点 · 946 笔）"))
        self.bl_full = self._mk_bt_table()
        v.addWidget(self.bl_full, 3)

        v.addWidget(self._sec_label("② 最新引擎抽样基线（2008-01-01 ~ 2026-12-18 · 19 锚点 · step=12）"))
        self.bl_engine = self._mk_bt_table()
        v.addWidget(self.bl_engine, 3)
        # 2026-12-23：两张基线表横向拖动分隔线联动
        self._sync_hscroll(self.bl_full, self.bl_engine)

        v.addWidget(self._sec_label("③ 近期专项统计基线（2026-12-19 ~ 12-21 落盘）"))
        self.bl_spec = QTableWidget(0, 4)
        self.bl_spec.setHorizontalHeaderLabels(["专项", "窗口/样本", "核心结果", "结论/备注"])
        self._prep_table(self.bl_spec)
        v.addWidget(self.bl_spec, 4)

        self.bl_note = QPlainTextEdit()
        self.bl_note.setReadOnly(True)
        self.bl_note.setMaximumHeight(78)
        _f = QFont("Consolas")
        _f.setPointSize(9)
        self.bl_note.setFont(_f)
        v.addWidget(self.bl_note)
        return w

    def _sync_hscroll(self, a, b):
        """两张表横向滚动条 + 列宽分隔线双向联动（拖动任一分隔线，另一张跟随）。"""
        ba, bb = a.horizontalScrollBar(), b.horizontalScrollBar()
        ba.valueChanged.connect(lambda v: bb.setValue(v) if bb.value() != v else None)
        bb.valueChanged.connect(lambda v: ba.setValue(v) if ba.value() != v else None)
        self._col_sync_busy = False
        # 槽里不访问 QWidget 闭包参数（PyQt5 在 sectionResized 栈内访问会段错误），只记源表序号
        a.horizontalHeader().sectionResized.connect(lambda i, o, n: self._queue_col_sync(0))
        b.horizontalHeader().sectionResized.connect(lambda i, o, n: self._queue_col_sync(1))

    def _queue_col_sync(self, src_idx):
        if getattr(self, "_col_sync_busy", False):
            return
        self._col_sync_busy = True
        src = (self.bl_full if src_idx == 0 else self.bl_engine).horizontalHeader()
        dst_idx = 1 - src_idx
        sizes = [src.sectionSize(i) for i in range(src.count())]
        QTimer.singleShot(0, lambda: self._apply_col_sync(dst_idx, sizes))

    def _apply_col_sync(self, dst_idx, sizes):
        try:
            dst = (self.bl_full if dst_idx == 0 else self.bl_engine).horizontalHeader()
            dst.blockSignals(True)
            try:
                for i, w in enumerate(sizes[:dst.count()]):
                    if dst.sectionSize(i) != w:
                        dst.resizeSection(i, w)
            finally:
                dst.blockSignals(False)
        finally:
            self._col_sync_busy = False

    def _fill_bl_table(self, table, rows, peak_types=None, anchors=None):
        table.setRowCount(0)
        for s in rows:
            if not isinstance(s, dict):
                continue
            t = s.get("type") or ""
            if not t:
                continue
            pk = (peak_types or {}).get(t) or {}

            def g(k):
                v = s.get(k)
                return pk.get(k) if v is None else v

            def _num(x):
                try:
                    return float(x)
                except (TypeError, ValueError):
                    return None

            n_v, wr_v, pf_v = _num(s.get("n")), _num(g("wr")), _num(g("pf"))
            cum_v, mdd_v, days_v = _num(g("cum")), _num(g("mdd")), _num(g("avg_days"))
            anch = _num(anchors)
            per_anchor = round(n_v / anch, 2) if (n_v is not None and anch and anch > 0) else None
            ret_dd = round(cum_v / abs(mdd_v), 2) if (cum_v is not None and mdd_v and abs(mdd_v) > 1e-9) else None
            adj_wr = round(wr_v - (100 - wr_v) / pf_v, 1) if (wr_v is not None and pf_v and pf_v > 0) else None
            eff_day = round(cum_v / days_v, 2) if (cum_v is not None and days_v and days_v > 0) else None
            vals = [t, s.get("n"),
                    self._f1(g("wr")), self._f2(g("avg")), self._f2(g("pf")),
                    self._f1(g("qual_peak")), self._f1(g("peak3")), self._f1(g("peak5")),
                    self._f2(g("avg_hi")), self._f2(g("cum")), self._f1(g("mdd")),
                    self._f1(g("avg_days")), self._f1(g("median_days")),
                    per_anchor if per_anchor is not None else "—",
                    ret_dd if ret_dd is not None else "—",
                    adj_wr if adj_wr is not None else "—",
                    eff_day if eff_day is not None else "—", s.get("peak_n", "—")]
            i = table.rowCount()
            table.insertRow(i)
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                it.setTextAlignment(Qt.AlignCenter)
                try:
                    x = float(val)
                    if c == 2:
                        it.setForeground(QColor("#C62828" if x < 60 else "#1B7A3D"))
                    elif c == 4:
                        it.setForeground(QColor("#C62828" if x > 1 else ("#1B7A3D" if x < 1 else "#333333")))
                    elif c in (3, 5, 6, 7, 8, 9):
                        it.setForeground(QColor("#C62828" if x > 0 else ("#1B7A3D" if x < 0 else "#333333")))
                except (TypeError, ValueError):
                    pass
                table.setItem(i, c, it)
        self._fit_cols(table, {0: 56, 1: 48, 2: 86, 3: 66, 4: 56, 5: 86,
                               6: 64, 7: 64, 8: 66, 9: 70, 10: 80, 11: 56, 12: 64,
                               13: 80, 14: 78, 15: 80, 16: 90, 17: 72})

    def reload_baseline(self):
        if not hasattr(self, "bl_full"):
            return
        full = self._load_json_rel("stats_archive/bt_2008_full_merged.json",
                                   "stats/bt_2008_full_merged.json")
        peak = self._load_json_rel("stats_archive/peak_bucket_2008.json",
                                   "stats/peak_bucket_2008.json")
        eng = self._load_json_rel("stats_archive/usecase_bt_2008_20261218.json")
        peak_types = peak.get("types") or {}
        self._fill_bl_table(self.bl_full, full.get("rows") or [], peak_types, full.get("anchors"))
        eng_rows = [dict(v, type=k) for k, v in (eng.get("types") or {}).items()
                    if isinstance(v, dict)]
        self._fill_bl_table(self.bl_engine, eng_rows, None, eng.get("anchors"))

        # ③ 近期专项统计
        spec = []
        t3 = self._load_json_rel("stats_archive/t_3y_20261221.json")
        if t3:
            g = t3.get("groups") or {}
            etf = (g.get("etf") or {}).get("base_all") or {}
            stk = (g.get("stock") or {}).get("base_all") or {}
            macd = (g.get("etf") or {}).get("macd_trim") or {}
            pos = (g.get("stock") or {}).get("macd_position") or {}
            win = t3.get("window") or {}
            spec.append((
                "做T 3年", "%s~%s" % (win.get("start"), win.get("end")),
                "ETF n=%s 胜%s%% 均%+.2f%% PF%s；股票 n=%s 胜%s%% 均%+.2f%% PF%s；ETF MACD减仓 n=%s 胜%s%% PF%s"
                % (etf.get("n", "—"), self._f1(etf.get("win")), etf.get("mean") or 0.0, self._f2(etf.get("pf")),
                   stk.get("n", "—"), self._f1(stk.get("win")), stk.get("mean") or 0.0, self._f2(stk.get("pf")),
                   macd.get("n", "—"), self._f1(macd.get("win")), self._f2(macd.get("pf"))),
                "MACD择时 中位累计 策略%s%% vs 持有%s%%（回撤%s%% vs %s%%）"
                % (self._f1(pos.get("strat_median_cum")), self._f1(pos.get("hold_median_cum")),
                   self._f1(pos.get("strat_median_mdd")), self._f1(pos.get("hold_median_mdd")))))

        fl = self._load_json_rel("stats_archive/first_limit_window_5v10_20261219.json")
        if fl:
            dd = fl.get("data") or {}
            parts = []
            for k in ("5", "10"):
                v = dd.get(k) or {}
                fwd = v.get("fwd") or {}
                d5 = fwd.get("5") or {}
                parts.append("%s日 n=%s D5 %+.2f%% 胜%s%%" % (
                    k, v.get("signals", "—"), d5.get("mean") or 0.0, self._f1(d5.get("win"))))
            spec.append(("涨停回调 5日vs10日", "557只×近180日", "；".join(parts),
                         fl.get("conclusion") or ""))

        ls = self._load_json_rel("stats_archive/limit_star_bt_20261219.json")
        if ls:
            by = ls.get("by_star") or {}
            parts = []
            for k in sorted(by.keys(), key=lambda x: int(x) if str(x).isdigit() else 99):
                v = by.get(k) or {}
                d5 = v.get("d5") or {}
                hi = v.get("hi5") or {}
                parts.append("%s星 n=%s D5 %+.2f%% 5日最高%+.2f%%(胜%s%%)" % (
                    k, v.get("n", "—"), d5.get("mean") or 0.0, hi.get("mean") or 0.0, self._f1(hi.get("win"))))
            sel = ls.get("selection") or {}
            allsig = sel.get("all_signals_d5") or {}
            top2 = sel.get("multi_day_top2_by_date_d5") or {}
            spec.append(("涨停回调星级", "1817信号/840只",
                         "；".join(parts),
                         "全信号 D5 均%+.2f%% PF%s；多日Top2 n=%s 均%+.2f%% 胜%s%%"
                         % (allsig.get("mean") or 0.0, self._f2(allsig.get("pf")),
                            top2.get("n", "—"), top2.get("mean") or 0.0, self._f1(top2.get("win")))))

        eh = self._load_json_rel("stats_archive/exit_high_bt_20261219.json")
        if eh:
            modes = eh.get("modes") or {}
            parts = []
            for k, v in modes.items():
                if isinstance(v, dict):
                    parts.append("%s 均%+.2f%% 胜%s%% PF%s" % (
                        k, v.get("mean") or 0.0, self._f1(v.get("win")), self._f2(v.get("pf"))))
            so = eh.get("score_out") or {}
            spec.append(("出场高点 A/B", "843只×51633笔",
                         "；".join(parts),
                         "tier1命中%s%% 模型均%+.2f%% vs 收盘卖%+.2f%% vs 最高点%+.2f%%"
                         % (self._f1(so.get("tier1_hit_pct")), so.get("model_433_mean_pct") or 0.0,
                            so.get("close_sell_mean_pct") or 0.0, so.get("oracle_high_mean_pct") or 0.0)))

        ew = self._load_json_rel("stats_archive/etf_wbo_low_20261220.json")
        if ew:
            vs = ew.get("variants") or {}
            best = vs.get("wbo_low_dd30_osc_bull_tp5_sl-8_h60") or {}
            spec.append(("ETF五条件+WBO低位", "13只ETF 2015~2026",
                         "WBO低位(非熊) n=%s 胜%s%% PF%s 累计%+.1f%% MDD%s%%"
                         % (best.get("n", "—"), self._f1(best.get("wr")), self._f2(best.get("pf")),
                            best.get("total_ret") or 0.0, self._f1(best.get("mdd"))),
                         "；".join(ew.get("limitations") or [])))

        se = self._load_json_rel("stats_archive/short_term_sector_eval_20261219.json")
        if se:
            spec.append(("短线板块评估", "%s（%s个锚点）" % (
                se.get("asof") or "—", len(se.get("anchors") or [])),
                "%d 个入选事件" % len(se.get("picks") or []), se.get("note") or ""))

        la = self._load_json_rel("stats_archive/loss_attribution_2008.json")
        if la:
            ov = la.get("overall") or {}
            spec.append(("选到跌的票归因", "%s / %s笔" % (la.get("window") or "—", la.get("n") or "—"),
                         "全样本 胜%s%% 均%+.2f%% PF%s" % (
                             self._f1(ov.get("win")), ov.get("mean") or 0.0, self._f2(ov.get("pf"))),
                         la.get("conclusion") or ""))

        self.bl_spec.setRowCount(0)
        for name, win, core, note in spec:
            i = self.bl_spec.rowCount()
            self.bl_spec.insertRow(i)
            for c, val in enumerate((name, win, core, note)):
                it = QTableWidgetItem(str(val))
                it.setTextAlignment(Qt.AlignCenter if c < 2 else (Qt.AlignLeft | Qt.AlignVCenter))
                it.setToolTip(str(val))
                self.bl_spec.setItem(i, c, it)
        self._fit_cols(self.bl_spec, {0: 130, 1: 120, 2: 360, 3: 420})

        self.bl_note.setPlainText(
            "全量基线结论：%s\n说明：峰值合格率=D+1~D+5 最高价≥买入+0.2%%；峰值≥3%%=区间最高≥+3%%；"
            "收盘正确率=到期/破5日线卖出盈亏>0。2008-2015 短线 PF 仅 0.57（负期望），2015 后转正。"
            % (full.get("conclusion") or "—"))
        fw = full.get("window") or {}
        f_start = fw.get("start") or "—"
        if "2008" in str(full.get("name") or "") and str(f_start).startswith("2020"):
            f_start = "2008-02-14"
        ew = eng.get("window") or {}
        self.bl_status.setText(
            "全量基线：%s~%s ｜ %s 锚点 ｜ %s 笔 ｜ 引擎 %s ｜ 最新引擎抽样：%s~%s / %s 锚点"
            % (f_start, fw.get("end") or "—",
               full.get("anchors", "—"), full.get("n", "—"),
               str(full.get("engine_fp") or "—")[:8],
               ew.get("start") or "—", ew.get("end") or "—", eng.get("anchors", "—")))

    # ══════════════════════ 子页1：正确率基线（2026-12-18 操作与查看重做）══════════════════════
    # 旧版：状态/日期/摘要表/分桶表全挤在一行，主表 11 列流水缩在下面，日期切换不显眼。
    # 新版：顶部 快照日下拉 + 重载 + 回测 一条操作栏；四周期 KPI 卡一眼看核心；
    #       详情收进页签（按周期 / 按 pipeline / 持仓天数 / 历史流水 / 运行日志）。
    def _build_bt(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)

        top = QHBoxLayout()
        top.addWidget(QLabel("快照日"))
        self.bt_day = QComboBox()
        self.bt_day.setMinimumWidth(120)
        self.bt_day.setToolTip("按数据截止交易日选择历史基线快照；每个交易日独立归档")
        self.bt_day.currentTextChanged.connect(self._on_bt_day_changed)
        top.addWidget(self.bt_day)
        self.bt_reload = QPushButton("重载")
        self.bt_reload.clicked.connect(self.reload_bt)
        top.addWidget(self.bt_reload)
        self.bt_run = QPushButton("▶ 跑一次回测")
        self.bt_run.setToolTip("2020→今 / step=2 全量基线回测（约 25~40 分钟，后台运行，日志见「运行日志」页）")
        self.bt_run.clicked.connect(self.run_bt)
        top.addWidget(self.bt_run)
        top.addStretch(1)
        v.addLayout(top)

        self.bt_status = QLabel("读 data/backtest/accuracy/history.jsonl")
        self.bt_status.setStyleSheet("color:#666;")
        self.bt_status.setWordWrap(True)
        v.addWidget(self.bt_status)

        # 四周期摘要卡（核心指标一眼看）
        self.bt_card_host = QWidget()
        self.bt_cards = QHBoxLayout(self.bt_card_host)
        self.bt_cards.setContentsMargins(0, 0, 0, 0)
        self.bt_cards.setSpacing(8)
        v.addWidget(self.bt_card_host)

        self.bt_tabs = QTabWidget()
        self.bt_summary = QTableWidget(0, 11)
        self.bt_summary.setHorizontalHeaderLabels(
            ["周期", "样本n", "合格率(峰值)%", "峰值≥3%", "收盘正确率%",
             "均收益%", "盈亏比", "累计%", "最大回撤%", "均持日", "中位持日"])
        self._prep_table(self.bt_summary)
        self.bt_summary.setToolTip(
            "合格率(峰值)=D+1~D+5 最高价≥买入+0.2% 占比；收盘正确率=到期/破5日线卖出盈亏>0 占比")
        t1 = QWidget(); l1 = QVBoxLayout(t1); l1.setContentsMargins(0, 4, 0, 0)
        l1.addWidget(self.bt_summary)
        self.bt_tabs.addTab(t1, "按周期")

        self.pl_table = QTableWidget(0, 5)
        self.pl_table.setHorizontalHeaderLabels(["pipeline", "样本n", "胜率%", "均收益%", "盈亏比"])
        self._prep_table(self.pl_table)
        t2 = QWidget(); l2 = QVBoxLayout(t2); l2.setContentsMargins(0, 4, 0, 0)
        l2.addWidget(self.pl_table)
        self.bt_tabs.addTab(t2, "按 pipeline")

        self.hd_table = QTableWidget(0, 7)
        self.hd_table.setHorizontalHeaderLabels(["类型", "样本n", "均持日", "中位", "P90", "最长", "离场原因"])
        self._prep_table(self.hd_table)
        t3 = QWidget(); l3 = QVBoxLayout(t3); l3.setContentsMargins(0, 4, 0, 0)
        l3.addWidget(self.hd_table)
        self.bt_tabs.addTab(t3, "持仓天数")

        self.bt_table = QTableWidget(0, 5)
        self.bt_table.setHorizontalHeaderLabels(["时间", "来源", "窗口", "周期摘要", "引擎"])
        self._prep_table(self.bt_table)
        t4 = QWidget(); l4 = QVBoxLayout(t4); l4.setContentsMargins(0, 4, 0, 0)
        l4.addWidget(self.bt_table)
        self.bt_tabs.addTab(t4, "历史流水")

        self.bt_log = QPlainTextEdit()
        f = QFont("Consolas")
        f.setPointSize(9)
        self.bt_log.setFont(f)
        self.bt_log.setReadOnly(True)
        self.bt_log.setMaximumBlockCount(2000)
        self.bt_log.setPlaceholderText("回测运行日志")
        t5 = QWidget(); l5 = QVBoxLayout(t5); l5.setContentsMargins(0, 4, 0, 0)
        l5.addWidget(self.bt_log)
        self.bt_tabs.addTab(t5, "运行日志")

        v.addWidget(self.bt_tabs, 1)
        self.bt_proc = None
        return w

    def reload_bt(self):
        path = os.path.join(self.data or "", "backtest", "accuracy", "history.jsonl")
        if not os.path.isfile(path):
            self.bt_status.setText("未找到 %s（点「▶ 跑一次回测」）" % path)
            self._fill_bt_summary({})
            self.bt_table.setRowCount(0)
            return
        entries = []
        try:
            with open(path, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if ln:
                        entries.append(json.loads(ln))
        except Exception as e:  # noqa: BLE001
            self.bt_status.setText("解析失败: %r" % (e,))
            return

        self._bt_daily_dir = os.path.join(self.data or "", "backtest", "accuracy", "daily")
        days = sorted((x[:-5] for x in os.listdir(self._bt_daily_dir) if x.endswith(".json")),
                      reverse=True) if os.path.isdir(self._bt_daily_dir) else []
        old_day = self.bt_day.currentText() if hasattr(self, "bt_day") else ""
        self.bt_day.blockSignals(True)
        self.bt_day.clear()
        self.bt_day.addItems(days or ["最新"])
        if old_day in days:
            self.bt_day.setCurrentText(old_day)
        self.bt_day.blockSignals(False)

        latest = self._load_bt_day(self.bt_day.currentText() if days else "")
        self._fill_bt_summary(latest)

        # 历史流水：每次回测一行，周期摘要压缩，长表格变短表
        self.bt_table.setRowCount(0)
        for e in reversed(entries[-60:]):
            win = e.get("window") or {}
            parts = []
            for t, st in (e.get("types") or {}).items():
                if not isinstance(st, dict):
                    continue
                qp = st.get("qual_peak")
                qs = ("%.1f%%" % qp) if isinstance(qp, (int, float)) else "—"
                pf = ("%.2f" % st["pf"]) if isinstance(st.get("pf"), (int, float)) else "—"
                avg = float(st.get("avg")) if isinstance(st.get("avg"), (int, float)) else 0.0
                parts.append("%s n%s 合格%s 均%+.2f%% 盈亏%s"
                             % (str(t), st.get("n", "—"), qs, avg, pf))
            i = self.bt_table.rowCount()
            self.bt_table.insertRow(i)
            vals = [str(e.get("ts") or "")[:16].replace("T", " "),
                    str(e.get("source") or "—"),
                    "%s→%s step=%s" % (win.get("start"), win.get("end"), win.get("step")),
                    " | ".join(parts),
                    str(e.get("engine_fp") or "—")[:8]]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c != 3:
                    it.setTextAlignment(Qt.AlignCenter)
                if c == 3:
                    it.setToolTip(str(val))
                self.bt_table.setItem(i, c, it)
        self._fit_cols(self.bt_table, {0: 120, 1: 76, 2: 150, 3: 460, 4: 64})

        last = entries[-1] if entries else {}
        fb = latest.get("_fallback_periods") or []
        fb_txt = (" ｜ %s 本期无数据，已按 latest.json 补齐"
                  % "、".join(str(x) for x in fb)) if fb else ""
        self.bt_status.setText(
            "共 %d 次回测 ｜ 最近 %s（%s）｜ 引擎 %s ｜ 快照日 %d 天 ｜ 当前查看 %s%s"
            % (len(entries), str(last.get("ts") or "")[:16].replace("T", " "),
               last.get("source") or "—", str(last.get("engine_fp") or "—")[:16],
               len(days), self.bt_day.currentText() or "—", fb_txt))

    def _load_bt_day(self, day):
        """按交易日读基线快照；无归档或单周期空数据（如短线 n=0）逐周期回落 latest.json。

        2026-12-27 修复：每日快照可能是仅跑部分周期的回测（长线/基金有值、短线/中线 n=0），
        旧逻辑只看整个 doc 是否为空，导致短线/中线卡片空白。改为按周期逐项补缺。
        """
        doc = {}
        if day:
            p = os.path.join(getattr(self, "_bt_daily_dir", ""), day + ".json")
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        doc = json.load(f) or {}
                except Exception:  # noqa: BLE001
                    doc = {}
        lp = os.path.join(self.data or "", "backtest", "accuracy", "latest.json")
        latest = {}
        if os.path.isfile(lp):
            try:
                with open(lp, encoding="utf-8") as f:
                    latest = json.load(f) or {}
            except Exception:  # noqa: BLE001
                latest = {}
        if not isinstance(latest, dict):
            latest = {}
        if not doc:
            return latest
        if not isinstance(doc, dict):
            return latest
        lt = latest.get("types") or {}
        types = dict(doc.get("types") or {})
        filled = []
        for k, v in lt.items():
            cur = types.get(k)
            empty = (not isinstance(cur, dict) or not cur.get("n")
                     or (cur.get("wr") is None and cur.get("qual_peak") is None))
            if empty and isinstance(v, dict) and v.get("n"):
                types[k] = v
                filled.append(k)
        if filled:
            doc = dict(doc)
            doc["types"] = types
            doc["_fallback_periods"] = filled
        return doc

    def _on_bt_day_changed(self, day):
        """切换快照日 → 重填卡片与明细表。"""
        if not hasattr(self, "bt_cards"):
            return
        self._fill_bt_summary(self._load_bt_day(day))

    def _fill_bt_summary(self, latest):
        """把一份基线快照填进 4 张摘要卡 + 按周期/分桶/持仓天数表。"""
        latest = latest if isinstance(latest, dict) else {}
        while self.bt_cards.count():
            it = self.bt_cards.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        types = latest.get("types") or {}
        if not isinstance(types, dict) or not types:
            lab = QLabel("暂无基线快照（点「▶ 跑一次回测」或检查 data/backtest/accuracy/daily）")
            lab.setStyleSheet("color:#888; padding:8px;")
            self.bt_cards.addWidget(lab)
            self.bt_summary.setRowCount(0)
            self.pl_table.setRowCount(0)
            self.hd_table.setRowCount(0)
            self._fit_cols(self.bt_summary, {0: 56, 1: 48, 2: 86, 3: 64, 4: 80,
                                             5: 66, 6: 56, 7: 64, 8: 76, 9: 56, 10: 64})
            return
        for t, s in types.items():
            if not isinstance(s, dict):
                continue
            card = QFrame()
            card.setFrameShape(QFrame.StyledPanel)
            card.setStyleSheet("QFrame{border:1px solid #CFD8DC; border-radius:6px; background:#FAFAFA;}")
            cv = QVBoxLayout(card)
            cv.setContentsMargins(10, 6, 10, 6)
            cv.setSpacing(2)
            ttl = QLabel("%s · n=%s" % (t, s.get("n", "—")))
            ttl.setStyleSheet("color:#555; font-size:15px; font-weight:bold; border:none;")
            qp = s.get("qual_peak")
            if isinstance(qp, (int, float)):
                main_txt = "合格率 %.1f%%" % qp
                col = "#C62828" if qp < 60 else "#1B7A3D"
            else:
                main_txt = "收盘正确率 %s%%" % s.get("wr", "—")
                col = "#333333"
            main = QLabel(main_txt)
            main.setStyleSheet("color:%s; font-size:16px; font-weight:bold; border:none;" % col)
            sub_lines = []
            if isinstance(qp, (int, float)):
                pk3 = ("%.1f%%" % s["peak3"]) if isinstance(s.get("peak3"), (int, float)) else "—"
                sub_lines.append("收盘正确率 %.1f%% · 峰值≥3%% %s"
                                 % (float(s.get("wr") or 0), pk3))
            avg = float(s.get("avg")) if isinstance(s.get("avg"), (int, float)) else 0.0
            pf = ("%.2f" % s["pf"]) if isinstance(s.get("pf"), (int, float)) else "—"
            sub_lines.append("均收益 %+.2f%% · 盈亏比 %s · 持有 %s 天"
                             % (avg, pf, s.get("avg_days", "—")))
            sub = QLabel("\n".join(sub_lines))
            sub.setStyleSheet("color:#555; font-size:15px; border:none;")
            cv.addWidget(ttl)
            cv.addWidget(main)
            cv.addWidget(sub)
            card.setToolTip("合格率(峰值)=D+1~D+5 最高≥买入+0.2%% 占比；收盘正确率=到期/破5日线卖出盈亏>0；"
                            "\n累计/最大回撤来自该期基线回测")
            self.bt_cards.addWidget(card, 1)

        # 按周期明细
        self.bt_summary.setRowCount(0)
        keys = ["qual_peak", "peak3", "wr", "avg", "pf", "cum", "mdd", "avg_days", "median_days"]
        for t, s in types.items():
            if not isinstance(s, dict):
                continue
            i = self.bt_summary.rowCount()
            self.bt_summary.insertRow(i)
            raw = [t, s.get("n")] + [s.get(k) for k in keys]
            for c, val in enumerate(raw):
                if c == 0:
                    txt = str(val)
                elif c == 1:
                    txt = "—" if val is None else str(val)
                elif val is None:
                    txt = "—"
                elif c in (2, 3, 4, 9):          # qual_peak / peak3 / wr / avg_days
                    txt = "%.1f" % float(val)
                elif c in (5, 6, 7):             # avg / pf / cum
                    txt = "%.2f" % float(val)
                elif c == 8:                     # mdd
                    txt = "%.1f" % float(val)
                else:
                    txt = str(val)
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter)
                if c in (2, 4, 5, 7, 8):
                    try:
                        x = float(val)
                        if c == 2:
                            it.setForeground(QColor("#C62828" if x < 60 else "#1B7A3D"))
                        else:
                            it.setForeground(QColor("#C62828" if x > 0 else ("#1B7A3D" if x < 0 else "#333333")))
                    except Exception:  # noqa: BLE001
                        pass
                self.bt_summary.setItem(i, c, it)

        # 按 pipeline 分桶
        self.pl_table.setRowCount(0)
        bs = latest.get("by_scheme") or {}
        items = [(k, v) for k, v in bs.items() if isinstance(v, dict)] if isinstance(bs, dict) else []
        for k, v in sorted(items, key=lambda kv: -(kv[1].get("n") or 0)):
            i = self.pl_table.rowCount()
            self.pl_table.insertRow(i)
            vals = [str(k), v.get("n", "—"),
                    ("%.1f" % v["wr"]) if isinstance(v.get("wr"), (int, float)) else "—",
                    ("%+.2f" % v["avg"]) if isinstance(v.get("avg"), (int, float)) else "—",
                    ("%.2f" % v["pf"]) if isinstance(v.get("pf"), (int, float)) else "—"]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                it.setTextAlignment(Qt.AlignCenter)
                self.pl_table.setItem(i, c, it)

        # 持仓天数分布（最新一份 holding_days_*.json）
        self.hd_table.setRowCount(0)
        acc = os.path.join(self.data or "", "backtest", "accuracy")
        hds = sorted([x for x in os.listdir(acc) if x.startswith("holding_days_")
                      and x.endswith(".json")]) if os.path.isdir(acc) else []
        if hds:
            try:
                hd_doc = json.load(open(os.path.join(acc, hds[-1]), encoding="utf-8")) or {}
                for t, s in (hd_doc.get("by_type") or {}).items():
                    if not isinstance(s, dict):
                        continue
                    i = self.hd_table.rowCount()
                    self.hd_table.insertRow(i)
                    reasons = s.get("reasons") or {}
                    why = ", ".join("%s:%s" % (k, v) for k, v in
                                    sorted(reasons.items(), key=lambda kv: -kv[1])[:3])
                    vals = [t, s.get("n"), s.get("avg"), s.get("median"),
                            s.get("p90"), s.get("max"), why]
                    for c, val in enumerate(vals):
                        it = QTableWidgetItem("" if val is None else str(val))
                        it.setTextAlignment(Qt.AlignCenter)
                        if c == 6:
                            it.setToolTip(str(val))
                        self.hd_table.setItem(i, c, it)
            except Exception:  # noqa: BLE001
                pass
        self._fit_cols(self.bt_summary, {0: 56, 1: 48, 2: 86, 3: 64, 4: 80,
                                         5: 66, 6: 56, 7: 64, 8: 76, 9: 56, 10: 64})
        self._fit_cols(self.pl_table, {0: 110, 1: 52, 2: 62, 3: 70, 4: 58})
        self._fit_cols(self.hd_table, {0: 56, 1: 52, 2: 52, 3: 52, 4: 52, 5: 52, 6: 220})

    def run_bt(self):
        if not self.st_dir or not self.py:
            self.bt_status.setText("需要 smalltools 目录 + python 解释器")
            return
        script = os.path.join(self.st_dir, "bt/usecase_bt_accuracy.py")
        self.bt_log.clear()
        self.bt_tabs.setCurrentIndex(4)
        self.bt_status.setText("⏳ 回测中（41 个锚点，约 25~40 分钟）…")
        self.bt_proc = QProcess(self)
        self.bt_proc.setWorkingDirectory(self.st_dir)
        self.bt_proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self.bt_proc)
        _penv = QProcessEnvironment.systemEnvironment()
        for k, v in py_runner.make_env().items():
            _penv.insert(k, v)
        self.bt_proc.setProcessEnvironment(_penv)
        self.bt_proc.readyReadStandardOutput.connect(self._bt_out)
        self.bt_proc.finished.connect(lambda c, s: (self.bt_status.setText(
            "回测结束 exit=%s" % c), self.reload_bt()))
        self.bt_proc.start(self.py, [script, "--start", "2020-01-01", "--step", "2"])

    def _bt_out(self):
        raw = bytes(self.bt_proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self.bt_log.appendPlainText(line.rstrip())
        self.bt_log.verticalScrollBar().setValue(self.bt_log.verticalScrollBar().maximum())

    # ══════════════════════ 子页6：统计档案（8 项已落盘stats_archive）══════════════════════
    # 2026-12-13：统一渲染各类回测 JSON 的 rows + conclusion/limits，
    # 不为每项新建 Tab（页面太挤），用文件下拉切换。
    ARCHIVE_FILES = [
        ("基金专项 227 锚点", "stats_archive/usecase_fund_bt_20261206.json"),
        ("三周期 19 锚点", "stats_archive/usecase_bt_20261206.json"),
        ("长线放开行业 A/B", "stats/long_cycle_pos_bt_allind.json"),
        ("做T出场 A/B", "stats_archive/t_exit_guard_bt.json"),
        ("竞价龙头 53104 样本", "stats_archive/auction_leader_bt_20261206.json"),
        ("订单动态风控闸", "stats_archive/order_dynamic_bt.json"),
        ("四相 vs 三态（短）", "stats/phase_vs_3state_short.json"),
        ("中线选股回测", "stats/mid_select_bt.json"),
    ]

    def _build_archive(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        top.addWidget(QLabel("统计档案"))
        self.ar_file = QComboBox()
        self.ar_file.addItems([n for n, _ in self.ARCHIVE_FILES])
        self.ar_file.currentIndexChanged.connect(self.reload_archive)
        top.addWidget(self.ar_file, 1)
        self.ar_reload = QPushButton("重载")
        self.ar_reload.clicked.connect(self.reload_archive)
        top.addWidget(self.ar_reload)
        v.addLayout(top)

        self.ar_status = QLabel("")
        self.ar_status.setStyleSheet("color:#666;")
        v.addWidget(self.ar_status)

        self.ar_table = QTableWidget(0, 6)
        self._prep_table(self.ar_table)
        self.ar_table.setMinimumHeight(220)
        v.addWidget(self.ar_table, 3)

        self.ar_text = QPlainTextEdit()
        self.ar_text.setReadOnly(True)
        self.ar_text.setPlaceholderText("结论 / 口径限制 / 数据来源")
        f = QFont("Consolas")
        f.setPointSize(9)
        self.ar_text.setFont(f)
        v.addWidget(self.ar_text, 2)
        return w

    def reload_archive(self):
        if not hasattr(self, "ar_table"):
            return
        idx = self.ar_file.currentIndex()
        if idx < 0 or idx >= len(self.ARCHIVE_FILES):
            return
        name, rel = self.ARCHIVE_FILES[idx]
        path = os.path.join(self.data or "", rel)
        # 兼容 stats_archive / stats 两种落盘目录
        if not os.path.isfile(path):
            alt = path.replace(os.sep + "stats_archive" + os.sep, os.sep + "stats" + os.sep) \
                      .replace(os.sep + "stats" + os.sep, os.sep + "stats_archive" + os.sep)
            if os.path.isfile(alt):
                path = alt
        if not os.path.isfile(path):
            self.ar_status.setText("未找到 %s（先跑对应回测脚本）" % path)
            self.ar_table.setRowCount(0)
            self.ar_text.setPlainText("")
            return
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f) or {}
        except Exception as e:  # noqa: BLE001
            self.ar_status.setText("解析失败: %r" % e)
            return

        # rows → 表格（列取所有行 key 的并集，最多 12 列避免过宽）
        rows = doc.get("rows") or []
        if isinstance(rows, dict):
            rows = list(rows.values())
        cols = []
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict):
                for k in r.keys():
                    if k not in cols:
                        cols.append(k)
        cols = cols[:12]
        self.ar_table.setColumnCount(max(1, len(cols)))
        self.ar_table.setHorizontalHeaderLabels(cols or ["(无 rows)"])
        self.ar_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r.get(c) if isinstance(r, dict) else r for c in cols]
            for c, val in enumerate(vals):
                it = QTableWidgetItem("" if val is None else str(val))
                it.setTextAlignment(Qt.AlignCenter)
                it.setToolTip("" if val is None else str(val))
                self.ar_table.setItem(i, c, it)
        self._fit_cols(self.ar_table, caps={c: 150 for c in range(len(cols))})

        # conclusion / limits / note / window → 文本
        parts = []
        for k in ("window", "conclusion", "limits", "note", "cmd"):
            val = doc.get(k)
            if val:
                parts.append("%s: %s" % (k, json.dumps(val, ensure_ascii=False)
                                        if isinstance(val, (dict, list)) else val))
        self.ar_text.setPlainText("\n\n".join(parts))
        self.ar_status.setText("%s · %d 行 · %s" % (name, len(rows), os.path.basename(path)))

    # ══════════════════════ 子页2：低位大阳线扫描 ══════════════════════
    def _build_scan(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        top.addWidget(QLabel("涨幅≥"))
        self.sp_pct = QDoubleSpinBox()
        self.sp_pct.setRange(3, 20)
        self.sp_pct.setValue(7.0)
        self.sp_pct.setSuffix(" %")
        top.addWidget(self.sp_pct)
        top.addWidget(QLabel("量比<"))
        self.sp_vr = QDoubleSpinBox()
        self.sp_vr.setRange(0.5, 5.0)
        self.sp_vr.setSingleStep(0.1)
        self.sp_vr.setValue(1.8)
        top.addWidget(self.sp_vr)
        top.addWidget(QLabel("距60日高≤"))
        self.sp_pos = QDoubleSpinBox()
        self.sp_pos.setRange(-80, 0)
        self.sp_pos.setValue(-15)
        self.sp_pos.setSuffix(" %")
        top.addWidget(self.sp_pos)
        self.scan_btn = QPushButton("🔍 扫描当日")
        self.scan_btn.clicked.connect(self.run_scan)
        top.addWidget(self.scan_btn)
        top.addStretch(1)
        self.scan_reload = QPushButton("重载结果")
        self.scan_reload.clicked.connect(self.reload_scan)
        top.addWidget(self.scan_reload)
        v.addLayout(top)

        self.scan_status = QLabel("历史口径：低位(≤-15%)+缩量+非涨停 f5 涨率 57.8%；"
                                 "深跌(≤-30%) 60.6%、盈亏比 1.79；放量≥1.8 降到 49%")
        self.scan_status.setStyleSheet("color:#666;")
        v.addWidget(self.scan_status)

        self.scan_table = QTableWidget(0, 8)
        self.scan_table.setHorizontalHeaderLabels(
            ["代码", "名称", "涨幅", "量比", "距60高", "距250高", "振幅", "备注"])
        self._prep_table(self.scan_table)
        v.addWidget(self.scan_table, 1)
        self.scan_proc = None
        return w

    def run_scan(self):
        if not self.st_dir or not self.py:
            self.scan_status.setText("需要 smalltools 目录 + python 解释器")
            return
        script = os.path.join(self.st_dir, "select/big_yang_low_pos.py")
        self.scan_status.setText("⏳ 扫描中（加载 kline_store 约 20s）…")
        self.scan_proc = QProcess(self)
        self.scan_proc.setWorkingDirectory(self.st_dir)
        self.scan_proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self.scan_proc)
        _penv = QProcessEnvironment.systemEnvironment()
        for k, v in py_runner.make_env().items():
            _penv.insert(k, v)
        self.scan_proc.setProcessEnvironment(_penv)
        self.scan_proc.finished.connect(lambda c, s: self.reload_scan())
        self.scan_proc.start(self.py, [script, "--scan",
                                       "--min-pct", str(self.sp_pct.value()),
                                       "--max-vr", str(self.sp_vr.value()),
                                       "--max-pos", str(self.sp_pos.value())])

    def reload_scan(self):
        path = os.path.join(self.data or "", "big_yang_scan.json")
        if not os.path.isfile(path):
            self.scan_status.setText("未找到 %s（点「🔍 扫描当日」）" % path)
            return
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.scan_status.setText("解析失败: %r" % (e,))
            return
        rows = obj.get("rows") or []
        p = obj.get("params") or {}
        self.scan_table.setRowCount(0)
        for r in rows:
            deep = (r.get("dd250") or 0) <= -30
            note = "深跌档(60.6%)" if deep else "低位档(57.8%)"
            vals = [r.get("code"), r.get("name"), "%.2f%%" % (r.get("pct") or 0),
                    "%.2f" % (r.get("vr") or 0), "%.1f%%" % (r.get("pos60") or 0),
                    "%.1f%%" % (r.get("dd250") or 0), "%.2f%%" % (r.get("amp") or 0), note]
            i = self.scan_table.rowCount()
            self.scan_table.insertRow(i)
            for c, v in enumerate(vals):
                it = QTableWidgetItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if c == 2:
                    it.setForeground(_UP)
                if c == 7 and "深跌" in str(v):
                    it.setForeground(QColor("#E53935"))
                self.scan_table.setItem(i, c, it)
        self.scan_status.setText(
            "锚点 %s · 命中 %d 只 · 参数 涨≥%.0f%% / 量比<%.1f / pos60≤%.0f%%"
            % (obj.get("asof"), len(rows), p.get("min_pct") or 0,
               p.get("max_vr") or 0, p.get("max_pos") or 0))
        self._fit_cols(self.scan_table, {0: 70, 1: 86, 2: 62, 3: 54, 4: 64, 5: 70, 6: 58, 7: 104})

    # ══════════════════ 子页3：中线选股回测 ══════════════════
    _STATE_CN = {"BULLISH": "牛市", "OSCILLATION": "震荡",
                 "BEARISH": "熊市", "CRASH": "崩跌"}

    def _build_mid(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        self.mid_status = QLabel("读 data/stats/period_select_bt.json（兼容旧 mid_select_bt.json）")
        self.mid_status.setStyleSheet("color:#666;")
        top.addWidget(self.mid_status, 1)
        top.addWidget(QLabel("步长"))
        self.mid_step = QSpinBox()
        self.mid_step.setRange(1, 12)
        self.mid_step.setValue(4)
        self.mid_step.setSuffix(" 月")
        top.addWidget(self.mid_step)
        top.addWidget(QLabel("每种思路取"))
        self.mid_k = QSpinBox()
        self.mid_k.setRange(1, 10)
        self.mid_k.setValue(3)
        self.mid_k.setSuffix(" 只")
        top.addWidget(self.mid_k)
        self.mid_run = QPushButton("▶ 跑回测（2008→今）")
        self.mid_run.clicked.connect(self.run_mid)
        top.addWidget(self.mid_run)
        self.mid_reload = QPushButton("重载")
        self.mid_reload.clicked.connect(self.reload_mid)
        top.addWidget(self.mid_reload)
        v.addLayout(top)

        self.mid_note = QLabel(
            "口径：候选级 收盘→收盘 f5/f20/f60，每锚点只跑一次 DAG 再重算五种思路；"
            "持仓窗口含脏 K 线的样本整笔剔除。不可与 §140.12「次开买入+做T」逐笔口径横减。")
        self.mid_note.setStyleSheet("color:#888;")
        self.mid_note.setWordWrap(True)
        v.addWidget(self.mid_note)

        v.addWidget(QLabel("① 五种思路总表（f20 为主口径）"))
        self.mid_table = QTableWidget(0, 8)
        self.mid_table.setHorizontalHeaderLabels(
            ["思路", "说明", "n", "f20 胜率", "f20 均收益", "f20 盈亏比",
             "f5 均收益", "f60 均收益"])
        self._prep_table(self.mid_table)
        v.addWidget(self.mid_table, 2)

        v.addWidget(QLabel("② 按行情状态分组（牛市/震荡/熊市/崩跌 × 五种思路）"))
        self.mid_state_table = QTableWidget(0, 6)
        self.mid_state_table.setHorizontalHeaderLabels(
            ["行情", "思路", "n", "胜率", "均收益", "盈亏比"])
        self._prep_table(self.mid_state_table)
        v.addWidget(self.mid_state_table, 3)

        self.mid_log = QPlainTextEdit()
        f = QFont("Consolas")
        f.setPointSize(9)
        self.mid_log.setFont(f)
        self.mid_log.setReadOnly(True)
        self.mid_log.setMaximumBlockCount(2000)
        self.mid_log.setPlaceholderText("跑回测时的输出会显示在这里（每锚点要跑完整 DAG + 联网取数，"
                                        "全量很慢；建议缩步长或后台跑）")
        v.addWidget(self.mid_log, 1)
        self.mid_proc = None
        return w

    def run_mid(self):
        if not self.st_dir or not self.py:
            self.mid_status.setText("需要 smalltools 目录 + python 解释器")
            return
        script = os.path.join(self.st_dir, "term/mid_select_bt.py")
        self.mid_log.clear()
        self.mid_status.setText("⏳ 回测中（step=%d 月 / 每种思路取 %d 只）…"
                                % (self.mid_step.value(), self.mid_k.value()))
        self.mid_proc = QProcess(self)
        self.mid_proc.setWorkingDirectory(self.st_dir)
        self.mid_proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self.mid_proc)
        _penv = QProcessEnvironment.systemEnvironment()
        for k, v in py_runner.make_env().items():
            _penv.insert(k, v)
        self.mid_proc.setProcessEnvironment(_penv)
        self.mid_proc.readyReadStandardOutput.connect(self._mid_out)
        self.mid_proc.finished.connect(lambda c, s: (self.mid_status.setText(
            "回测结束 exit=%s" % c), self.reload_mid()))
        self.mid_proc.start(self.py, [script,
                                      "--start", "2008-01-01",
                                      "--step", str(self.mid_step.value()),
                                      "--k", str(self.mid_k.value()),
                                      "--periods", "short,mid,long"])

    def _mid_out(self):
        raw = bytes(self.mid_proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self.mid_log.appendPlainText(line.rstrip())
        self.mid_log.verticalScrollBar().setValue(self.mid_log.verticalScrollBar().maximum())

    def reload_mid(self):
        # 2026-12-24：优先读三周期产物，兼容旧中线五臂产物
        path = os.path.join(self.data or "", "stats", "period_select_bt.json")
        if not os.path.isfile(path):
            for alt in (os.path.join(self.data or "", "stats_archive", "mid_select_bt.json"),
                        os.path.join(self.data or "", "stats", "mid_select_bt.json")):
                if os.path.isfile(alt):
                    path = alt
                    break
        if not os.path.isfile(path):
            self.mid_status.setText("未找到 %s（点「▶ 跑回测」）" % path)
            self.mid_table.setRowCount(0)
            self.mid_state_table.setRowCount(0)
            return
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.mid_status.setText("解析失败: %r" % (e,))
            return
        arms = obj.get("arms") or {}
        by_state = obj.get("by_state") or {}
        if obj.get("periods"):
            pn = {"short": "短线", "mid": "中线", "long": "长线"}
            arms, by_state = {}, {}
            for p, pod in (obj.get("periods") or {}).items():
                for k, v in (pod.get("arms") or {}).items():
                    arms["%s·%s" % (pn.get(p, p), k)] = v
                for st, sub in (pod.get("by_state") or {}).items():
                    by_state.setdefault(st, {}).update(
                        {"%s·%s" % (pn.get(p, p), k): v for k, v in sub.items()})

        def _cell(txt, val=None, center=True):
            it = QTableWidgetItem("" if txt is None else str(txt))
            if center:
                it.setTextAlignment(Qt.AlignCenter)
            if val is not None:
                it.setForeground(_UP if val > 0 else (_DN if val < 0 else QColor("#333")))
            return it

        # ① 总表
        self.mid_table.setRowCount(0)
        order = sorted(arms.keys())
        for arm in order:
            st = (arms[arm].get("stat") or {})
            s5, s20, s60 = st.get("f5") or {}, st.get("f20") or {}, st.get("f60") or {}
            i = self.mid_table.rowCount()
            self.mid_table.insertRow(i)
            self.mid_table.setItem(i, 0, _cell(arm, None, False))
            self.mid_table.setItem(i, 1, _cell(arms[arm].get("desc") or "", None, False))
            self.mid_table.setItem(i, 2, _cell(s20.get("n") or 0))
            self.mid_table.setItem(i, 3, _cell("%.1f%%" % ((s20.get("win") or 0) * 100),
                                               (s20.get("win") or 0) - 0.5))
            self.mid_table.setItem(i, 4, _cell("%+.2f%%" % (s20.get("avg") or 0),
                                               s20.get("avg") or 0))
            self.mid_table.setItem(i, 5, _cell("%.2f" % (s20.get("pf") or 0),
                                               (s20.get("pf") or 0) - 1))
            self.mid_table.setItem(i, 6, _cell("%+.2f%%" % (s5.get("avg") or 0),
                                               s5.get("avg") or 0))
            self.mid_table.setItem(i, 7, _cell("%+.2f%%" % (s60.get("avg") or 0),
                                               s60.get("avg") or 0))

        # ② 分状态表
        self.mid_state_table.setRowCount(0)
        for state in ("BULLISH", "OSCILLATION", "BEARISH", "CRASH"):
            sub = by_state.get(state) or {}
            for arm in order:
                s = sub.get(arm)
                if not s or not s.get("n"):
                    continue
                i = self.mid_state_table.rowCount()
                self.mid_state_table.insertRow(i)
                self.mid_state_table.setItem(i, 0, _cell(self._STATE_CN.get(state, state)))
                self.mid_state_table.setItem(i, 1, _cell(arm))
                self.mid_state_table.setItem(i, 2, _cell(s.get("n")))
                self.mid_state_table.setItem(i, 3, _cell("%.1f%%" % ((s.get("win") or 0) * 100),
                                                        (s.get("win") or 0) - 0.5))
                self.mid_state_table.setItem(i, 4, _cell("%+.2f%%" % (s.get("avg") or 0),
                                                        s.get("avg") or 0))
                self.mid_state_table.setItem(i, 5, _cell("%.2f" % (s.get("pf") or 0),
                                                        (s.get("pf") or 0) - 1))

        self.mid_status.setText(
            "产物 %s · 锚点 %d 个 · 每种思路取 %s 只 · %s"
            % (os.path.basename(path), obj.get("anchors") or 0, obj.get("k") or 0,
               "含分状态汇总" if by_state else "旧产物无分状态（点「▶ 跑回测」重出）"))
        self._fit_cols(self.mid_table, {0: 110, 1: 280, 2: 48, 3: 76, 4: 78, 5: 78, 6: 78, 7: 78})
        self._fit_cols(self.mid_state_table, {0: 66, 1: 110, 2: 48, 3: 66, 4: 78, 5: 64})

    # ══════════════════════ 子页4：策略信号效率（2026-12-07 用户需求） ══════════════════════
    def _build_signal_eff(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.se_status = QLabel("读 data/stats/pick_accuracy_real.json")
        self.se_status.setStyleSheet("color:#666;")
        top.addWidget(self.se_status, 1)
        self.se_reload = QPushButton("重载")
        self.se_reload.clicked.connect(self.reload_signal_eff)
        top.addWidget(self.se_reload)
        self.se_run = QPushButton("▶ 重新计算（实际推送票）")
        self.se_run.clicked.connect(self.run_signal_eff)
        top.addWidget(self.se_run)
        v.addLayout(top)
        self.se_table = QTableWidget(0, 6)
        self.se_table.setHorizontalHeaderLabels(
            ["周期", "n", "合格率%", "胜率%", "盈亏比", "均值%"])
        self._prep_table(self.se_table)
        v.addWidget(self.se_table, 3)
        self.se_month = QTableWidget(0, 6)
        self.se_month.setHorizontalHeaderLabels(
            ["周期", "月份", "n", "合格率%", "盈亏比", "均值%"])
        self._prep_table(self.se_month)
        v.addWidget(self.se_month, 2)
        self.se_log = QPlainTextEdit()
        _f = QFont("Consolas")
        _f.setPointSize(9)
        self.se_log.setFont(_f)
        self.se_log.setReadOnly(True)
        self.se_log.setMaximumBlockCount(2000)
        self.se_log.setPlaceholderText("重新计算的输出会显示在这里")
        v.addWidget(self.se_log, 1)
        self.se_proc = None
        return w

    def _se_cell(self, val, pct=False):
        if val is None:
            return QTableWidgetItem("")
        if isinstance(val, float) and pct:
            it = QTableWidgetItem("%+.2f" % val)
            it.setForeground(_UP if val > 0 else (_DN if val < 0 else QColor("#333")))
            return it
        return QTableWidgetItem(str(val))

    def reload_signal_eff(self):
        path = os.path.join(self.data or "", "stats", "pick_accuracy_real.json")
        if not os.path.isfile(path):
            self.se_status.setText("未找到 %s（点「▶ 重新计算」生成）" % path)
            return
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f) or {}
        except Exception as e:  # noqa: BLE001
            self.se_status.setText("解析失败: %r" % (e,))
            return
        p = d.get("pushed") or {}
        win = d.get("window") or {}
        self.se_status.setText(
            "生成 %s｜窗口 %s ~ %s｜去重 %s 只｜口径 %s"
            % (d.get("generated_at"), win.get("start"), win.get("end"),
               p.get("unique_picks"), d.get("caliber")))
        rows = []
        for k, s in sorted((p.get("by_horizon") or {}).items()):
            if not isinstance(s, dict):
                continue
            rows.append((k, s.get("n"), s.get("qual%"), s.get("win%"),
                         s.get("pl"), s.get("avg")))
        # 2026-12-07 用户口径：D+1~D+5 区间最高/最低（不只看持有期末尾）
        sp = p.get("span_d1_d5") or {}
        if sp:
            rows.append(("D+1~5最高", sp.get("n"),
                         "≥1%%:%.1f" % (sp.get("hi_ge1") or 0),
                         "≥3%%:%.1f" % (sp.get("hi_ge3") or 0),
                         None, sp.get("hi_avg")))
            rows.append(("D+1~5最低", sp.get("n"),
                         "≤-3%%:%.1f" % (sp.get("lo_le_m3") or 0),
                         "≤-5%%:%.1f" % (sp.get("lo_le_m5") or 0),
                         None, sp.get("lo_avg")))
        at = d.get("apk_orders") or {}
        for k, s in sorted((at.get("by_horizon") or {}).items()):
            if not isinstance(s, dict):
                continue
            rows.append(("APK " + k, s.get("n"), s.get("qual%"), s.get("win%"),
                         s.get("pl"), s.get("avg")))
        self.se_table.setRowCount(len(rows))
        for r, tup in enumerate(rows):
            for c, val in enumerate(tup):
                self.se_table.setItem(r, c, self._se_cell(val, pct=(c == 5)))
        mrows = []
        for h in ("D+3", "D+5"):
            for mon, s in sorted(((p.get("by_month") or {}).get(h) or {}).items()):
                if not isinstance(s, dict):
                    continue
                mrows.append((h, mon, s.get("n"), s.get("qual%"), s.get("pl"), s.get("avg")))
        self.se_month.setRowCount(len(mrows))
        for r, tup in enumerate(mrows):
            for c, val in enumerate(tup):
                self.se_month.setItem(r, c, self._se_cell(val, pct=(c == 5)))
        self._fit_cols(self.se_table, {0: 110, 1: 60, 2: 86, 3: 86, 4: 66, 5: 70})
        self._fit_cols(self.se_month, {0: 66, 1: 70, 2: 60, 3: 78, 4: 66, 5: 70})

    def run_signal_eff(self):
        if getattr(self, "se_proc", None) and self.se_proc.state() != QProcess.NotRunning:
            self.se_log.appendPlainText("已有计算在跑，等它结束")
            return
        script = os.path.join(self.st_dir or "", "pick", "pick_accuracy_real.py")
        self.se_proc = QProcess(self)
        # 2026-12-16：本文件其余 QProcess 都调了 hide_qprocess_window，唯独这里漏了
        # → 点击「▶ 重新计算（实际推送票）」会弹一个黑色 cmd 窗口。
        try:
            py_runner.hide_qprocess_window(self.se_proc)
        except Exception:  # noqa: BLE001
            pass
        self.se_proc.setProcessChannelMode(QProcess.MergedChannels)
        self.se_proc.readyReadStandardOutput.connect(
            lambda: self.se_log.appendPlainText(
                bytes(self.se_proc.readAllStandardOutput()).decode("utf-8", "replace").strip()))
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        self.se_proc.setProcessEnvironment(env)
        self.se_proc.finished.connect(self.reload_signal_eff)
        self.se_proc.start(self.py or "python", [script])
        self.se_status.setText("正在计算实际推送票的合格率/盈亏比…")

    # ══════════════════════ 子页5：QMT 持仓统计（2026-12-07 用户需求） ══════════════════════
    def _build_qmt_pos(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.qm_status = QLabel("读 data/holdings.json（含 QMT 真实持仓）")
        self.qm_status.setStyleSheet("color:#666;")
        top.addWidget(self.qm_status, 1)
        self.qm_reload = QPushButton("重载")
        self.qm_reload.clicked.connect(self.reload_qmt_pos)
        top.addWidget(self.qm_reload)
        v.addLayout(top)
        self.qm_table = QTableWidget(0, 9)
        self.qm_table.setHorizontalHeaderLabels(
            ["代码", "名称", "账户", "数量", "可用", "可用口径", "成本", "成本缺失", "备注"])
        self._prep_table(self.qm_table)
        v.addWidget(self.qm_table, 3)
        self.qm_log = QPlainTextEdit()
        _f2 = QFont("Consolas")
        _f2.setPointSize(9)
        self.qm_log.setFont(_f2)
        self.qm_log.setReadOnly(True)
        self.qm_log.setMaximumBlockCount(2000)
        self.qm_log.setPlaceholderText("按 code 去重的组合汇总；同码多账户在这里核对")
        v.addWidget(self.qm_log, 2)
        return w

    def reload_qmt_pos(self):
        hp = os.path.join(self.data or "", "holdings.json")
        try:
            with open(hp, encoding="utf-8") as f:
                arr = json.load(f) or []
        except Exception as e:  # noqa: BLE001
            self.qm_status.setText("读持仓失败: %r" % (e,))
            return
        if not isinstance(arr, list):
            arr = []
        cnt = {}
        for h in arr:
            c6 = str(h.get("code") or "")[-6:]
            cnt[c6] = cnt.get(c6, 0) + 1
        self.qm_table.setRowCount(len(arr))
        total, miss = {}, 0
        for i, h in enumerate(arr):
            c6 = str(h.get("code") or "")[-6:]
            qty = int(h.get("qty") or 0)
            cost = h.get("cost") or h.get("avg") or 0
            can = int(h.get("can_use") or 0)
            mode = h.get("available_mode") or ("T+0" if h.get("t0_ready") else "T+1")
            total[c6] = total.get(c6, 0) + qty
            if not cost:
                miss += 1
            note = "多账户持有" if cnt.get(c6, 0) > 1 else ""
            vals = [c6, resolve_name(c6, fallback=h.get("name")), h.get("account") or "", qty, can, mode,
                    ("%.3f" % cost) if cost else "—",
                    "是" if (h.get("cost_missing") or not cost) else "否", note]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c in (3, 4):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.qm_table.setItem(i, c, it)
        dup = [c for c, n in cnt.items() if n > 1]
        self.qm_status.setText(
            "持仓 %d 行｜去重后 %d 只｜成本缺失 %d 行｜同码多账户 %d 个%s"
            % (len(arr), len(total), miss, len(dup),
               ("（" + "、".join(dup[:6]) + "）") if dup else ""))
        self.qm_log.setPlainText(
            "组合汇总（按 code 去重合计，避免跨账户重复计算）：\n"
            + "\n".join("%s 合计 %d 股" % (c, q) for c, q in sorted(total.items()))
            + ("\n\n⚠ 成本缺失行盈亏按「不可用」处理，不是 0。" if miss else ""))
        self._fit_cols(self.qm_table, {0: 62, 1: 96, 2: 86, 3: 70, 4: 70,
                                       5: 66, 6: 62, 7: 62, 8: 130})
