# -*- coding: utf-8 -*-
"""高息埋伏（PC · 工作台内页；2026-10-29 由「高股息」更名「高息」与 APK 同步）

对应 PDF《高股息周期股埋伏策略》+ `dividend_cycle_bt.py` 的回测结论，落在
`smalltools/dividend/dividend_watch.py`（算法单一事实源），本页只做展示与动作：

    每日扫描（银行/煤炭/石油/钢铁/电力/高速/港口/建材/化工 + 消费高息）
    → 股息率 × 位置 × 深跌 × 分红连续性 打分
    → 剔除 ST / 高位 / 低息（<2%，2% ≈ 银行定存）；≥5% 高息线在上，2%~5% 排分隔线下方
    → 给建议买入金额、历史中位预期收益、预期持有期、做T提示
    → 一键把 S/A 级候选写成「自动交易」的单票条件买入任务（模拟盘先跑）

UI 参考 APK 卡片式：顶部结论卡（池/命中/等级分布/状态）+ 候选表 + 底部口径说明。
"""
import os
import sys
import time

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QCheckBox, QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                             QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QTextEdit,
                             QVBoxLayout, QWidget)

from ui.gui.gui_kit import DARK, apk_pool_bar
from ui import board_search as BS

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SMALL = os.path.join(ROOT, "..", "smalltools")

GRADE_COLOR = {"S": QColor(198, 40, 40), "A": QColor(230, 126, 34),
               "B": QColor(120, 144, 156), "观察": QColor(140, 140, 140)}
UP = QColor(229, 77, 66)
DOWN = QColor(45, 178, 76)

# 2026-10-29 用户口径（与 smalltools/dividend/dividend_watch.py、APK DividendScanner 同值）：
# HIGH_YIELD_LINE 5.0% = 高息线/表格分隔线（用户二次上调 4.0→5.0）；
# LOW_YIELD_LINE 2.0% = 入池底线 ≈ 银行定存利率
HIGH_YIELD_LINE = 5.0
LOW_YIELD_LINE = 2.0


def _dh():
    """惰性导入 smalltools/dividend/dividend_hold.py（持仓分红操盘卡）。"""
    p = os.path.abspath(SMALL)
    if p not in sys.path:
        sys.path.insert(0, p)
    from dividend import dividend_hold as DH 
    return DH


class _TextDialog(QDialog):
    """只读文本对话框（分红操盘卡这类多行中文最适合）。"""

    def __init__(self, title, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 620)
        lay = QVBoxLayout(self)
        box = QPlainTextEdit(self)
        box.setReadOnly(True)
        box.setPlainText(text)
        box.setFont(QFont("Consolas", 9))
        lay.addWidget(box)
        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("关闭", self)
        btn.clicked.connect(self.accept)
        row.addWidget(btn)
        lay.addLayout(row)


def _dw():
    """惰性导入 smalltools/dividend/dividend_watch.py（算法源）。"""
    p = os.path.abspath(SMALL)
    if p not in sys.path:
        sys.path.insert(0, p)
    from dividend import dividend_watch as DW 
    return DW


class _ScanThread(QThread):
    done = pyqtSignal(object)
    fail = pyqtSignal(str)

    def __init__(self, capital, parent=None):
        super().__init__(parent)
        self.capital = capital

    def run(self):
        try:
            self.done.emit(_dw().scan(capital=self.capital))
        except Exception as e:  # noqa: BLE001
            self.fail.emit("%s: %s" % (type(e).__name__, e))


class _PullThread(QThread):
    """取手机端自算结果（APK「高息 → 云同步」上传到 COS 的那份）。"""
    done = pyqtSignal(object)
    fail = pyqtSignal(str)

    def run(self):
        try:
            self.done.emit(_dw().pull_apk())
        except Exception as e:  # noqa: BLE001
            self.fail.emit("%s: %s" % (type(e).__name__, e))


class DividendTab(QWidget):
    """高息埋伏候选（工作台内页；2026-10-29 由「高股息」更名）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.pull_worker = None
        self.result = None
        self._build()
        self.load_cached_or_scan()

    # ── UI ──
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # 2026-12-27：对齐 APK：埋伏 | 持仓成分 | 仅主板 | pos120 | 搜索
        self.hold_btn = QPushButton("分红操作")
        self.hold_btn.setToolTip("对实仓（data/holdings.json）出一张分红操盘卡：下次除权日、"
                                 "每股派息、税后到手、除权参考价、填权概率、做T摊薄所需次数")
        self.hold_btn.clicked.connect(self.show_hold_plan)
        self.essence_btn = QPushButton("精选")
        self.essence_btn.setCheckable(True)
        self.essence_btn.setToolTip("只显示 S/A 级精选候选")
        self.essence_btn.toggled.connect(self._on_filter_change)
        (bar, self.om_cb, self.p120_cb, _, self.search_row, self.search_et,
         self.toggles, _) = apk_pool_bar(
            p=DARK,
            toggles=[("持仓成分", False, self._on_filter_change),
                     ("可以埋伏", False, self._on_filter_change)],
            extras=[self.essence_btn, self.hold_btn],
            search_submit=self._on_search, search_text_cb=self._on_search)
        root.addWidget(bar)
        self.om_cb.stateChanged.connect(self._on_filter_change)
        self.p120_cb.stateChanged.connect(self._on_filter_change)

        head = QHBoxLayout()
        title = QLabel("高息埋伏（股息率 × 位置 × 不漏雷）")
        title.setStyleSheet("font-size:15px;font-weight:bold;")
        head.addWidget(title)
        head.addStretch()
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.setToolTip("重新扫描高息池")
        self.refresh_btn.clicked.connect(self.scan)
        head.addWidget(self.refresh_btn)

        head.addWidget(QLabel("总资金:"))
        self.capital = QDoubleSpinBox()
        self.capital.setRange(10000, 100000000)
        self.capital.setDecimals(0)
        self.capital.setSingleStep(10000)
        self.capital.setValue(100000)
        self.capital.setSuffix(" 元")
        self.capital.setFixedWidth(120)
        head.addWidget(self.capital)

        self.buy_btn = QPushButton("生成自动交易任务")
        self.buy_btn.setToolTip("把 S/A 级候选写成「自动交易 → 单票条件买入」任务（paper 模拟盘）")
        self.buy_btn.clicked.connect(self.make_jobs)
        head.addWidget(self.buy_btn)

        # 把当前结果上传 COS → 手机「高息」页「拉取」
        self.upload_btn = QPushButton("上传手机")
        self.upload_btn.setToolTip("上传 COS stockanalysis/quant/dividend_watch.json（手机「高息 → 拉取」）")
        self.upload_btn.clicked.connect(self.upload_cloud)
        head.addWidget(self.upload_btn)

        # APK 也已能自算（DividendScanner.kt），手机「云同步」上传到 COS dividend_apk.json，这里取回
        self.pull_btn = QPushButton("取手机结果")
        self.pull_btn.setToolTip("取 APK「高息 → 云同步」上传的自算结果（COS dividend_apk.json）")
        self.pull_btn.clicked.connect(self.pull_phone)
        head.addWidget(self.pull_btn)

        self.daily_chk = QCheckBox("每日 08:10 自动扫描")
        self.daily_chk.setToolTip("注册 Windows 计划任务 StockAnalysis_DividendWatch")
        self.daily_chk.clicked.connect(self.toggle_daily)
        head.addWidget(self.daily_chk)
        root.addLayout(head)

        # 结论卡
        self.summary = QLabel("状态: 准备中…")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet(
            "background:#1e2530;color:#d7dee8;border-radius:6px;padding:8px;")
        root.addWidget(self.summary)

        # 候选表
        cols = ["级", "名称", "代码", "板块", "现价", "股息率", "pos60", "距52周高",
                "综合分", "状态", "建议买入", "预期(中位)", "预期持有", "做T提示"]
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        hh = self.table.horizontalHeader()
        # 2026-12-27：首列「级」只放 S/A/B 一字符。此前 ResizeToContents 会把跨列分隔带
        # 「✂ 高息线 …」算进第 0 列，导致级别列被撑到几百像素；固定 34px（约 2 字宽）。
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.resizeSection(0, 34)
        hh.setSectionResizeMode(len(cols) - 1, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(self._open_kline)
        root.addWidget(self.table, 1)

        self.note = QTextEdit()
        self.note.setReadOnly(True)
        self.note.setMaximumHeight(96)
        self.note.setFont(QFont("Microsoft YaHei", 9))
        self.note.setPlainText(
            "分组（2026-10-29）：高息线 5.0% —— ≥5.0% 排表格上方（合格，才给 S/A 与建议买入）；"
            "2.0%~5.0% 排分隔线下方仅作参考（最高 B 级）；2.0% ≈ 银行定存利率，低于它不入池。\n"
            "口径：股息率 = 近 12 个月「已除权」每股分红 / 现价（东财 datacenter）；"
            "位置 = kline_store 最近 60 日高低分位；预期收益/持有期来自 _dividend_cycle_bt 的历史中位"
            "（pos60≤0.45 + 出场 pos≥0.85 → 中位 +11.5%/62 日），非承诺。\n"
            "纪律：底仓不动吃趋势，pos60≥0.8 才分批减、回落 ≤0.4 再接回；"
            "回测显示「埋伏段做T 是负贡献」，做T 只用于高位横盘仓。")
        root.addWidget(self.note)

    # ── 扫描 ──
    def load_cached_or_scan(self):
        """2026-12-22：先显示本地缓存（即使不是今天），不自动跑扫描算法；
        用户点右上角「刷新」再重新扫描。"""
        try:
            DW = _dw()
            path = DW.CACHE
            if os.path.exists(path):
                import json
                with open(path, encoding="utf-8") as f:
                    res = self._apply_low_position(json.load(f))
                self.result = res
                self._render(res, cached=True)
                return
        except Exception:  # noqa: BLE001
            pass
        self.summary.setText("状态: 暂无缓存 · 点击右上角「🔄 刷新」扫描")

    def scan(self, force=False):
        if self.worker is not None and self.worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self.summary.setText("状态: 正在扫描（拉分红 + 实时价 + 计算位置，约 20~40 秒）…")
        self.worker = _ScanThread(self.capital.value(), self)
        self.worker.done.connect(self._on_done)
        self.worker.fail.connect(self._on_fail)
        self.worker.start()

    def _apply_low_position(self, res):
        """以 PC `cyclical_low_position.json` 分级覆盖周期高息票（含降级），标 S 级低位。"""
        try:
            import json
            p = os.path.join(ROOT, "..", "data", "picks", "cyclical_low_position.json")
            if not os.path.isfile(p):
                return res
            doc = json.load(open(p, encoding="utf-8")) or {}
            gmap = {str(r.get("code") or "")[-6:]: r for r in (doc.get("rows") or [])}
            if not gmap:
                return res
            # 整表重建，用 PC 分级覆盖（含降级）
            new_rows = []
            for r in (res.get("rows") or []):
                c6 = str(r.get("code") or "")[-6:]
                lp = gmap.get(c6)
                if not lp:
                    new_rows.append(r)
                    continue
                nr = dict(r)
                nr["grade"] = lp.get("grade") or r.get("grade")
                tag = ("🔴S级低位(PB10y%.0f%%/现金流覆盖%.2f/%s)" % (
                    lp.get("pb_pct_10y") or 0, lp.get("ocf_div_cover") or 0,
                    lp.get("cycle_stage") or "")) if lp.get("grade") == "S" else (
                    "非低位(PB10y%s%%/覆盖%s/%s)" % (
                        lp.get("pb_pct_10y"), lp.get("ocf_div_cover"), lp.get("cycle_stage")))
                nr["tt_hint"] = tag + "｜" + str(r.get("tt_hint") or "")
                nr["_low_pos"] = tag
                new_rows.append(nr)
            res = dict(res, rows=new_rows)
            res["_s_low_names"] = [r.get("name") for r in new_rows if r.get("grade") == "S"
                                   and str(r.get("code") or "")[-6:] in gmap]
        except Exception:  # noqa: BLE001
            pass
        return res

    def _on_done(self, res):
        self.refresh_btn.setEnabled(True)
        res = self._apply_low_position(res)
        self.result = res
        try:
            _dw().save(res)
        except Exception:  # noqa: BLE001
            pass
        self._render(res)

    def _on_fail(self, msg):
        self.refresh_btn.setEnabled(True)
        self.summary.setText("状态: 扫描失败（%s）" % msg[:120])

    def _render(self, res, cached=False):
        self._last_res = res
        rows = self._filter(res.get("rows") or [])
        cnt = {}
        for r in rows:
            cnt[r.get("grade")] = cnt.get(r.get("grade"), 0) + 1
        amt = sum(r.get("suggest_amount") or 0 for r in rows if r.get("grade") in ("S", "A"))
        n_high = sum(1 for r in rows if (r.get("div_yield") or 0) >= HIGH_YIELD_LINE)
        self.summary.setText(
            "扫描 %s%s ｜ 池 %d 只 → 命中 %d 只（≥%.1f%% 高息 %d 只 / %.1f%%~%.1f%% 参考 %d 只）"
            " ｜ S %d / A %d / B %d ｜ S+A 级建议投入 %.0f 元（总资金 %.0f）｜ 高位已剔除"
            % (res.get("generated_at", ""), "（缓存）" if cached else "",
               res.get("n_pool", 0), res.get("n_hit", 0),
               HIGH_YIELD_LINE, n_high, LOW_YIELD_LINE, HIGH_YIELD_LINE, len(rows) - n_high,
               cnt.get("S", 0), cnt.get("A", 0), cnt.get("B", 0), amt,
               res.get("capital", 0)) +
            (" ｜ 🔴S级低位候选 %d 只：%s（股息≥4%%+PB10年≤30%%+经营现金流覆盖分红+周期非顶部）"
             % (len(res.get("_s_low_names") or []), "、".join(res.get("_s_low_names") or []))
             if res.get("_s_low_names") else ""))

        t = self.table
        t.clearSpans()
        # 2026-10-29 用户口径：≥4.0%（高息线）在上，2.0%~4.0% 在下方，中间插一条分隔行
        high = [r for r in rows if (r.get("div_yield") or 0) >= HIGH_YIELD_LINE]
        low = [r for r in rows if (r.get("div_yield") or 0) < HIGH_YIELD_LINE]
        disp = list(high)
        if low:
            disp.append(None)          # None = 高息线分隔行
            disp.extend(low)
        ncol = t.columnCount()
        sep_text = ("✂ 高息线 %.1f%% ｜ 下方 %.1f%%~%.1f%% 仅参考（%.1f%% ≈ 银行定存利率）"
                    % (HIGH_YIELD_LINE, LOW_YIELD_LINE, HIGH_YIELD_LINE, LOW_YIELD_LINE))
        t.setRowCount(len(disp))
        for i, r in enumerate(disp):
            if r is None:
                it = QTableWidgetItem(sep_text)
                it.setForeground(QColor(255, 193, 7))
                it.setBackground(QColor(30, 37, 48))
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                t.setItem(i, 0, it)
                t.setSpan(i, 0, 1, ncol)
                t.setRowHeight(i, 22)
                continue
            vals = [
                r.get("grade", ""), r.get("name", ""), r.get("code", ""), r.get("sector", ""),
                "%.2f" % (r.get("price") or 0),
                "%.2f%%" % (r.get("div_yield") or 0),
                "—" if r.get("pos60") is None else "%.2f" % r["pos60"],
                "—" if r.get("dist52w") is None else "%.0f%%" % (r["dist52w"] * 100),
                "%.1f" % (r.get("grade_score") if r.get("grade_score") is not None
                          else (r.get("score") or 0)),
                r.get("state", ""),
                "%.0f" % (r.get("suggest_amount") or 0),
                "+%.1f%%" % (r.get("exp_ret_pct") or 0),
                "%d 日" % (r.get("exp_days") or 0),
                r.get("tt_hint", ""),
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c in (4, 5, 6, 7, 8, 10, 11, 12):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 0:
                    it.setForeground(GRADE_COLOR.get(r.get("grade"), QColor(200, 200, 200)))
                    it.setTextAlignment(Qt.AlignCenter)
                if c == 5 and (r.get("div_yield") or 0) >= HIGH_YIELD_LINE:
                    it.setForeground(UP)
                if c == 7 and r.get("dist52w") is not None:
                    it.setForeground(DOWN if r["dist52w"] <= -0.25 else QColor(200, 200, 200))
                t.setItem(i, c, it)

    # ── 过滤（APK §9 第二行：持仓成分 / 可以埋伏 / 精选）──
    def _holdings_codes(self):
        try:
            import json
            try:
                from ui.gui import py_runner as _pr
                base = _pr.data_dir() or os.path.normpath(os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))
            except Exception:  # noqa: BLE001
                base = os.path.normpath(os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))
            p = os.path.join(base, "holdings.json")
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                return set(str(r.get("code", "")) for r in d if isinstance(r, dict))
        except Exception:  # noqa: BLE001
            pass
        return set()

    def _on_search(self, q=None):
        self._query = (q or "").strip().lower()
        self._on_filter_change()

    def _on_filter_change(self, *_a):
        if getattr(self, "_last_res", None) is not None:
            self._render(self._last_res)

    def _filter(self, rows):
        q = getattr(self, "_query", "")
        holdings = self._holdings_codes() if self.toggles["持仓成分"].isChecked() else set()
        sa = self.toggles["可以埋伏"].isChecked() or self.essence_btn.isChecked()
        out = []
        for r in rows:
            if holdings and str(r.get("code", "")) not in holdings:
                continue
            if sa and r.get("grade") not in ("S", "A"):
                continue
            if self.om_cb.isChecked() and not r.get("main", True):
                continue
            if self.p120_cb.isChecked():
                pv = r.get("pos120")
                if pv is None or not (pv < 0.5):
                    continue
            if q and not BS.matches(q, str(r.get("code", "")), str(r.get("name", ""))):
                continue
            out.append(r)
        return out

    # ── 动作 ──
    def make_jobs(self):
        if not self.result:
            QMessageBox.information(self, "提示", "先扫描一次")
            return
        try:
            n = _dw().make_auto_jobs(self.result)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "生成失败", str(e)[-400:])
            return
        if n:
            QMessageBox.information(
                self, "已生成",
                "已把 %d 只 S/A 级候选写成「自动交易 → 单票条件买入」任务（模拟盘）。\n"
                "去「自动交易」页检查参数并点「启用」。" % n)
        else:
            QMessageBox.information(self, "无需生成",
                                    "没有新增的 S/A 级候选（可能都已存在对应任务）。")

    def upload_cloud(self):
        """把当前结果上传 COS，供手机「高息 → 拉取」使用。"""
        if not self.result:
            QMessageBox.information(self, "提示", "先扫描一次")
            return
        try:
            ok = _dw().upload(self.result)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "上传失败", str(e)[-400:])
            return
        if ok:
            self.summary.setText(self.summary.text() + "\n已上传 COS（手机「高息 → 拉取」可取）")
            QMessageBox.information(
                self, "已上传",
                "已上传 COS：手机「量化选股 → 高息 → 拉取」即可看到。")
        else:
            QMessageBox.warning(
                self, "上传跳过",
                "云端未配置或上传失败（检查 AutoQuant/cloud_config.json 的 bucket/secret）。\n"
                "即使不上传，PC 侧 15:20 复盘仍会自动扫描并上传。")

    def pull_phone(self):
        """取手机端 APK 自算结果（COS dividend_apk.json）。"""
        if self.pull_worker is not None and self.pull_worker.isRunning():
            return
        self.pull_btn.setEnabled(False)
        self.summary.setText("状态: 正在取手机端自算结果（APK「云同步」上传的那份）…")
        self.pull_worker = _PullThread(self)
        self.pull_worker.done.connect(self._on_pulled)
        self.pull_worker.fail.connect(self._on_pull_fail)
        self.pull_worker.start()

    def _on_pulled(self, res):
        self.pull_btn.setEnabled(True)
        if not res:
            self.summary.setText(
                "状态: 没取到手机结果（手机端先点「高息 → 云同步」，或云端未配置）")
            return
        self.result = res
        self._render(res)
        self.summary.setText(self.summary.text() + " ｜来源 = 手机 APK 自算")

    def _on_pull_fail(self, msg):
        self.pull_btn.setEnabled(True)
        self.summary.setText("状态: 取手机结果失败（%s）" % msg[:120])

    def show_hold_plan(self):
        """分红操盘：实仓逐只出「能拿多少分红 + 除权怎么应付 + 做T摊到成本要几次」。"""
        self.hold_btn.setEnabled(False)
        try:
            dh = _dh()
            doc = dh.run()
            text = dh.render(doc["cards"], doc.get("market_weak"))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "分红操盘", "生成失败：%s: %s" % (type(e).__name__, e))
            return
        finally:
            self.hold_btn.setEnabled(True)
        _TextDialog("持仓分红操盘", text, self).exec_()

    def toggle_daily(self, checked):
        try:
            DW = _dw()
            if checked:
                ok = DW.install_task()
                if not ok:
                    raise RuntimeError("schtasks 注册失败")
                QMessageBox.information(self, "已开启", "已注册每天 08:10 自动扫描（--daily --push）。")
            else:
                import subprocess
                subprocess.run(["schtasks", "/Delete", "/F", "/TN", DW.TASK_NAME],
                               capture_output=True, text=True, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000))
                QMessageBox.information(self, "已关闭", "已删除每日自动扫描任务。")
        except Exception as e:  # noqa: BLE001
            self.daily_chk.setChecked(False)
            QMessageBox.warning(self, "设置失败", str(e)[-300:])

    def _open_kline(self, row, _col):
        try:
            from ui.gui.stock_tab import KlineDialog, _load_kline
            code = self.table.item(row, 2).text() if self.table.item(row, 2) else ""
            if not code:
                return
            path = self._kline_path(code)
            if not path:
                QMessageBox.information(self, "无K线", "本地未缓存 %s 的日K" % code)
                return
            df = _load_kline(path)
            KlineDialog(df, "%s %s" % (code, self.table.item(row, 1).text()), self).exec_()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开失败", str(e)[-300:])

    def _kline_path(self, code):
        import glob
        bare = "".join(ch for ch in code if ch.isdigit())
        for folder in (os.path.join(ROOT, "data", "cache"), os.path.join(ROOT, "data")):
            for pat in ("%s*.csv" % bare, "%s*.csv" % code):
                hit = glob.glob(os.path.join(folder, pat))
                if hit:
                    return hit[0]
        return ""
