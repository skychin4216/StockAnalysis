# -*- coding: utf-8 -*-
"""📝 复盘工具台（2026-09-18 新增；核心引擎 = smalltools/_review_tools.py）。

一键按钮 → 子进程运行 _review_tools.py 对应子命令（--json）→ 渲染表格：
  📋 选股复盘   近N日选股 T+1/T+3 胜率/超额 vs 上证 + 高PE/亏损占比（A2闸口径）
  🩺 信号票巡诊 近N日逐票：主力成本/PE静/PB/营收/净利/ROE/PEG/距60高 + 入选后
                1~5日/至今涨跌（涨红跌绿；统一表基本面口径，2026-09-18 需求）
  💼 实仓扫描   持仓基本面8列+主力成本+浮盈+风险级（A2 杀估值口径）
  🏛 加息影响表 美联储加息核心结论 + 时间轴板块矩阵 + 实仓动态扫描
  🎯 埋伏扫描   XML DAG usecase（ETF全景/热门板块；含 KDJ/BOLL/均线粘合/换手/量比/VOL）

每个命令同时落盘 PNG 到 data/review_tables/（涨红跌绿同款渲染），
「🖼 打开图片」调系统看图，「推送企微」勾选后执行时同步推送。
"""
import json
import os
import subprocess
import sys

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QHBoxLayout,
                             QHeaderView, QLabel, QPushButton, QSpinBox,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..",
                 "smalltools"))
_TOOL = os.path.join(_SMALLTOOLS, "_review_tools.py")


def _data_dir():
    """data/ 目录：开发态=仓库 data/；frozen=exe 同级 data/（与 _kline_store 同口径）。"""
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data"))

_UP_RED = QColor("#C62828")      # A股口径：涨红
_DN_GREEN = QColor("#1B7A3D")    # 跌绿
_HI_RED = QColor("#E53935")
_LO_GREEN = QColor("#43A047")


def _advice(pnl):
    """盈亏% → 应对/提示（与 APK 复盘同一套纪律口径）。"""
    if pnl is None:
        return "成本/现价缺失"
    if pnl <= -12:
        return "破位风险，优先减仓"
    if pnl <= -8:
        return "减仓警戒，反弹减"
    if pnl <= -5:
        return "回调应对，观察20日线"
    if pnl >= 12:
        return "浮盈较厚，可分批止盈"
    if pnl <= -3:
        return "小幅回撤，破位即走"
    return "持有观察"


def _pct_val(v):
    """'+5.9%' / '-0.7' / '—' → float / None。"""
    try:
        return float(str(v).strip().rstrip("%").replace("+", ""))
    except ValueError:
        return None


class ReviewWorker(QThread):
    """后台跑 _review_tools.py 子命令，解析 __JSON__ 结果。"""
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, args, timeout=240):
        super().__init__()
        self.args = args
        self.timeout = timeout

    def _run_inproc(self):
        """frozen 态：进程内调用 _review_tools.main()（读 sys.argv、打印 __JSON__）。"""
        import io
        import _review_tools as rt
        buf = io.StringIO()
        old_out, old_argv = sys.stdout, sys.argv
        sys.stdout = buf
        sys.argv = ["_review_tools.py"] + list(self.args)
        try:
            rt.main()
        except SystemExit:
            pass
        finally:
            sys.stdout = old_out
            sys.argv = old_argv
        for line in buf.getvalue().splitlines():
            if line.startswith("__JSON__"):
                return json.loads(line[len("__JSON__"):])
        tail = buf.getvalue()[-400:]
        raise RuntimeError("未解析到 __JSON__ 输出:\n" + tail)

    def run(self):
        try:
            # 2026-10-29：frozen(exe) 里没有独立 python 解释器，子进程调 _review_tools.py 会失败
            #   → 直接在进程内跑（模块已打包进 exe），再把 __JSON__ 行解析出来。
            if getattr(sys, "frozen", False):
                self.done_signal.emit(self._run_inproc())
                return
            proc = subprocess.run(
                [sys.executable, _TOOL] + self.args,
                cwd=_SMALLTOOLS, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout)
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "exit != 0")[-600:])
            payload = None
            for line in (proc.stdout or "").splitlines():
                if line.startswith("__JSON__"):
                    payload = json.loads(line[len("__JSON__"):])
            if payload is None:
                raise RuntimeError("未解析到 __JSON__ 输出:\n"
                                   + (proc.stdout or "")[-400:])
            self.done_signal.emit(payload)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class ReviewTab(QWidget):
    """复盘工具台页签。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.last_png = ""
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # ── 分段栏（2026-10-29 用户口径：和 APK 复盘对齐成「分段」而不是一堆按钮，
        #    顺序：选股复盘 / 信号巡诊 / 实仓扫描 / 高息 / 加息影响 / 埋伏扫描）──
        top = QHBoxLayout()
        self.segs = {}
        self.seg_group = QButtonGroup(self)
        self.seg_group.setExclusive(True)
        # 2026-10-29 用户口径：两端统一成 5 段
        #   APK精选 / PC精选 / 实仓镜像 / 信号巡诊 / 埋伏（ETF持仓+高息+低吸）
        for key, label, fn in [
            ("pick_apk", "📱 APK精选", self.run_apk_picks),
            ("pick", "☁ PC精选", self.run_pick),
            ("holdings", "💼 实仓镜像", self.run_holdings_apk),
            ("signal", "🩺 信号巡诊", self.run_signal),
            ("ambush", "🎯 埋伏", self.run_ambush_all),
        ]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setStyleSheet(
                "QPushButton{border:1px solid #2E3B46;border-radius:0;padding:4px 10px;}"
                "QPushButton:checked{background:#1F2A33;color:#4FC3F7;font-weight:bold;}"
                "QPushButton:hover{background:#161D25;}")
            b.clicked.connect(fn)
            self.seg_group.addButton(b)
            self.segs[key] = b
            top.addWidget(b)
        top.addStretch()
        self.push_check = QCheckBox("推送企微")
        top.addWidget(self.push_check)
        layout.addLayout(top)

        # ── 参数行 ──
        row2 = QHBoxLayout()
        self.days = QSpinBox()
        self.days.setRange(3, 30)
        self.days.setValue(6)
        row2.addWidget(QLabel("近N日"))
        row2.addWidget(self.days)
        self.universe = QComboBox()
        self.universe.addItems(["ETF全景", "热门板块"])
        row2.addWidget(self.universe)
        row2.addStretch()
        layout.addLayout(row2)

        # ── 状态行 ──
        self.status = QLabel("状态: 待运行（数据=kline_store+腾讯行情+新浪兜底）")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # ── 结果表 ──
        self.table = QTableWidget(0, 8)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.table, 1)

        # ── 底部 ──
        bottom = QHBoxLayout()
        self.note = QLabel("")
        self.note.setWordWrap(True)
        bottom.addWidget(self.note, 1)
        self.open_btn = QPushButton("🖼 打开图片")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self.open_png)
        bottom.addWidget(self.open_btn)
        layout.addLayout(bottom)

    # ── 执行 ──
    def run_pick(self):
        self._run(["pick", "--days", str(self.days.value())])

    def run_signal(self):
        self._run(["signal", "--days", str(self.days.value())])

    def run_ambush(self):
        u = "etf" if self.universe.currentText() == "ETF全景" else "hot_sector"
        self._run(["ambush", "--universe", u])

    def run_holdings_apk(self):
        """💼 实仓镜像：**以 APK 上传的持仓为准**（_records/cloud/phone_*/data.json → real_positions）。
        没找到手机镜像时回退 PC 侧 `_review_tools.py holdings`（PC holdings.csv）。
        2026-10-29 用户口径：选股、持仓都以 APK 端为准，PC 只做展示/复盘。
        """
        self._set_busy(False, "holdings")
        pos, mirror = [], ""
        try:
            sys.path.insert(0, _SMALLTOOLS)
            import cloud_download as _cd
            mirror = _cd.latest_local_mirror() or ""
            if mirror:
                pos = _cd._positions_of(mirror) or []
        except Exception:  # noqa: BLE001
            pos = []
        if not pos:
            self._run(["holdings"])      # 回退：PC 本地 holdings.csv
            return
        close_map = {}
        try:
            from _kline_store import load_store
            store = load_store()
            codes = [str(p.get("stock_code") or "") for p in pos]
            for c0 in codes:
                bars = store.get(c0) or store.get(c0[2:]) or []
                if bars:
                    close_map[c0] = float(bars[-1].get("close") or 0)
        except Exception:  # noqa: BLE001
            pass
        header = ["名称", "代码", "现价", "成本", "盈亏", "应对/提示"]
        rows = []
        for p in pos:
            c0 = str(p.get("stock_code") or "")
            cost = float(p.get("avg_buy_price") or 0)
            cur = close_map.get(c0) or float(p.get("current_price") or 0)
            pnl = (cur / cost - 1) * 100 if cost > 0 and cur > 0 else None
            rows.append([p.get("stock_name") or "",
                         c0[2:] if c0[:2] in ("sh", "sz") else c0,
                         ("%.2f" % cur) if cur else "—",
                         ("%.2f" % cost) if cost else "—",
                         ("%+.2f%%" % pnl) if pnl is not None else "—",
                         _advice(pnl)])
        self._on_done({"ok": True, "title": "💼 实仓镜像（APK 持仓为准）",
                       "header": header, "rows": rows, "color_cols": [4],
                       "note": "来源手机镜像 %s 的 real_positions；现价取 kline_store 最新收盘" % mirror})

    def run_apk_picks(self):
        """📱 APK精选：读 APK→PC 归档 data/apk_picks/orders.jsonl。
        2026-10-29 用户口径：选股以 APK 为准 —— PC 端复盘按 APK 实盘入选记录算盈亏。"""
        self._set_busy(False, "pick_apk")
        path = os.path.join(_data_dir(), "apk_picks", "orders.jsonl")
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.status.setText("状态: ⚠ 无 APK 选股归档（data/apk_picks/orders.jsonl）")
            self.note.setText("APK 上传数据包后，PC 侧由 smalltools/_apk_picks.py 自动归档")
            return
        import datetime as _dt
        all_recs = []
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        o = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    if o.get("stock_code"):
                        all_recs.append(o)
        except Exception as e:  # noqa: BLE001
            self.status.setText("状态: ⚠ 读取失败 %r" % e)
            return
        cut = (_dt.date.today() - _dt.timedelta(days=7)).strftime("%Y-%m-%d")
        used_cut = cut
        latest = {}
        for o in all_recs:
            d0 = str(o.get("trade_date") or "")
            c0 = str(o.get("stock_code") or "")
            if d0 < cut:
                continue
            if c0 not in latest:      # 同票取最早一次入选（成本更准）
                latest[c0] = o
        if not latest and all_recs:
            # 归档不是最新的（APK 近期没上传新包）→ 回落到「最近有数据的那一周」
            maxd = max(str(o.get("trade_date") or "") for o in all_recs)
            try:
                used_cut = (_dt.datetime.strptime(maxd, "%Y-%m-%d").date()
                            - _dt.timedelta(days=6)).strftime("%Y-%m-%d")
            except Exception:  # noqa: BLE001
                used_cut = cut
            for o in all_recs:
                d0 = str(o.get("trade_date") or "")
                c0 = str(o.get("stock_code") or "")
                if d0 < used_cut:
                    continue
                if c0 not in latest:
                    latest[c0] = o
        close_map = {}
        try:
            from _kline_store import load_store
            store = load_store()
            for c0 in latest:
                bars = store.get(c0) or store.get(c0[2:]) or []
                if bars:
                    close_map[c0] = float(bars[-1].get("close") or 0)
        except Exception:  # noqa: BLE001
            pass
        header = ["名称", "代码", "现价", "成本", "盈亏", "应对/提示"]
        rows = []
        for c0, o in latest.items():
            cost = float(o.get("buy_price") or 0)
            cur = close_map.get(c0) or 0
            pnl = (cur / cost - 1) * 100 if cost > 0 and cur > 0 else None
            rows.append([
                o.get("stock_name") or "",
                c0[2:] if c0[:2] in ("sh", "sz") else c0,
                ("%.2f" % cur) if cur else "—",
                ("%.2f" % cost) if cost else "—",
                ("%+.2f%%" % pnl) if pnl is not None else "—",
                _advice(pnl),
            ])
        self._on_done({"ok": True, "title": "📱 APK精选（近5交易日入选）",
                       "header": header, "rows": rows, "color_cols": [4],
                       "note": "来源 data/apk_picks/orders.jsonl（APK 实盘选股归档，选股以 APK 为准）；"
                               "现价取 kline_store 最新收盘"})

    def run_ambush_all(self):
        """🎯 埋伏：ETF持仓 + 高息 + 低吸（本地文件聚合，秒出；不跑 DAG）。"""
        self._set_busy(False, "ambush")
        d = _data_dir()
        rows = []
        # ① ETF 持仓（取成分里 pos60 ≤ -25% 的低位票）
        p = os.path.join(d, "_etf_holdings.json")
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    j = json.load(f)
                for code, v in (j.get("stocks") or {}).items():
                    pos60 = float(v.get("pos60") or 0)
                    if pos60 > -25:
                        continue
                    rows.append(["ETF持仓", v.get("name", ""), code, "—",
                                 "距60高%.1f%% n=%d 合计%.1f%%"
                                 % (pos60, int(v.get("n") or 0), float(v.get("sum_ratio") or 0)),
                                 "低位·等企稳"])
            except Exception:  # noqa: BLE001
                pass
        # ② 高息（2026-10-29：≥5.0% 高息线才给 S/A，故这里只收 S/A 或入场区；2%~5% 参考票不进埋伏）
        p = os.path.join(d, "_dividend_watch.json")
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    j = json.load(f)
                for r in (j.get("rows") or []):
                    g = str(r.get("grade") or "")
                    st = str(r.get("state") or "")
                    if g not in ("S", "A") and "入场" not in st:
                        continue
                    price = r.get("price")
                    rows.append(["高息", r.get("name", ""), r.get("code", ""),
                                 ("%.2f" % price) if isinstance(price, (int, float)) and price else "—",
                                 "股息%.2f%% 得分%.0f %s"
                                 % (float(r.get("div_yield") or 0), float(r.get("score") or 0), st),
                                 "分批低吸"])
            except Exception:  # noqa: BLE001
                pass
        # ③ 低吸（ETF dip_buy 今日信号 + 观察池）
        p = os.path.join(d, "_etf_live_picks.json")
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    j = json.load(f)
                for r in (j.get("signal_today") or []):
                    rows.append(["低吸·信号", r.get("name", ""), r.get("code", ""),
                                 ("%.3f" % float(r.get("close") or 0)),
                                 "回撤60日%.1f%% RSI6=%.1f"
                                 % (float(r.get("dd60") or 0), float(r.get("rsi6") or 0)),
                                 "次日开盘可低吸·+2%/-6%/30日"])
                for r in (j.get("approach") or [])[:15]:
                    rows.append(["低吸·观察", r.get("name", ""), r.get("code", ""),
                                 ("%.3f" % float(r.get("close") or 0)),
                                 "回撤60日%.1f%% RSI6=%.1f"
                                 % (float(r.get("dd60") or 0), float(r.get("rsi6") or 0)),
                                 "接近低吸区·跟踪"])
            except Exception:  # noqa: BLE001
                pass
        header = ["分类", "名称", "代码", "现价", "依据", "建议"]
        self._on_done({"ok": True, "title": "🎯 埋伏（ETF持仓 + 高息 + 低吸）",
                       "header": header, "rows": rows, "color_cols": [],
                       "note": "来源：_etf_holdings.json / _dividend_watch.json / _etf_live_picks.json"
                               "（均在本机 data/ 下，缺失则该类为空）"})

    def run_dividend(self):
        """💰 高息：直接读 PC 守护落盘的 data/_dividend_watch.json（不跑引擎，秒出）。"""
        self._set_busy(False, "dividend")
        path = os.path.join(_data_dir(), "_dividend_watch.json")
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.status.setText("状态: ⚠ 没有高息结果（先跑 python smalltools/_dividend_watch.py --daily）")
            self.note.setText("文件：%s" % path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("状态: ⚠ 读取失败 %r" % e)
            return
        rows_in = d.get("rows") or []
        header = ["名称", "代码", "现价", "股息率", "得分", "级", "建议买入", "状态"]
        rows = []
        sep_rows = {}
        sep_done = False
        for r in rows_in:
            amt = r.get("suggest_amount") or 0
            price = r.get("price")
            dy = r.get("div_yield")
            sc = r.get("score")
            # 2026-10-29 用户口径：≥5.0%（高息线，二次上调 4.0→5.0）在上，2.0%~5.0% 在下，中间插分隔行
            if not sep_done and isinstance(dy, (int, float)) and rows and dy < 5.0:
                sep_rows[len(rows)] = ("✂ 高息线 5.0% ｜ 下方 2.0%~5.0% 仅参考"
                                       "（2.0% ≈ 银行定存利率）")
                rows.append([""] * len(header))     # 占位，渲染时整行合并成分隔带
                sep_done = True
            rows.append([
                r.get("name", ""), r.get("code", ""),
                ("%.2f" % price) if isinstance(price, (int, float)) and price else "—",
                ("%.2f%%" % dy) if isinstance(dy, (int, float)) else "—",
                ("%.0f" % sc) if isinstance(sc, (int, float)) else "—",
                r.get("grade", ""),
                ("%.0f元" % amt) if isinstance(amt, (int, float)) and amt else "—",
                r.get("state", ""),
            ])
        self._on_done({
            "ok": True, "title": "💰 高息扫描", "header": header, "rows": rows,
            "color_cols": [3], "sep_rows": sep_rows,
            "note": "口径（2026-10-29）：股息率≥2% 入池（2% ≈ 银行定存利率）；≥5% 为高息线（合格，"
                    "才给 S/A 与建议买入），2%~5% 排分隔线下方仅参考；pos60≤0.45 且距 52 周高≤-25% 属入场区。文件 "
                    + path,
        })

    def _run(self, args):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("状态: ⏳ 上一个任务还在跑…")
            return
        if not getattr(sys, "frozen", False) and not os.path.isfile(_TOOL):
            self.status.setText(
                "状态: ⚠ 找不到引擎 smalltools/_review_tools.py"
                "（开发态需在仓库根目录运行；exe 版已内置引擎，不依赖该文件）")
            return
        if self.push_check.isChecked():
            args = args + ["--push"]
        self._set_busy(True, args[0])
        self.worker = ReviewWorker(args)
        self.worker.done_signal.connect(self._on_done)
        self.worker.error_signal.connect(self._on_error)
        self.worker.start()

    def _set_busy(self, busy, cmd=""):
        for b in self.segs.values():
            b.setEnabled(not busy)
        seg = self.segs.get(cmd)
        if seg is not None:
            seg.setChecked(True)
        if busy:
            hint = {"pick": "选股复盘（读台账+拉行情，约1~2分钟）",
                    "signal": "信号票巡诊（近N日逐票基本面+涨跌，约1~2分钟）",
                    "holdings": "实仓扫描（实时PE/PB+主力成本）",
                    "fedhike": "加息影响表生成",
                    "ambush": "埋伏扫描（XML DAG 引擎，约半分钟）"}.get(cmd, cmd)
            self.status.setText("状态: ⏳ 正在运行 %s …" % hint)

    def _on_done(self, res):
        self._set_busy(False)
        if not res.get("ok"):
            self.status.setText("状态: ⚠ " + str(res.get("error") or "执行失败"))
            return
        header = res.get("header") or []
        rows = res.get("rows") or []
        color_cols = set(res.get("color_cols") or [])
        # sep_rows: {行号: 分隔文字} —— 整行合并成一条分隔带（高息线 5.0% 分组用）
        sep_rows = dict(res.get("sep_rows") or {})
        self.table.setColumnCount(max(len(header), 1))
        self.table.setRowCount(0)
        self.table.clearSpans()
        if header:
            self.table.setHorizontalHeaderLabels([str(h) for h in header])
        for ri, r in enumerate(rows):
            i = self.table.rowCount()
            self.table.insertRow(i)
            if ri in sep_rows:
                item = QTableWidgetItem(str(sep_rows[ri]))
                item.setForeground(QColor(255, 193, 7))
                item.setBackground(QColor(30, 37, 48))
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(i, 0, item)
                self.table.setSpan(i, 0, 1, max(len(header), 1))
                continue
            for c in range(len(header)):
                v = str(r[c]) if c < len(r) and r[c] is not None else ""
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c in color_cols:
                    x = _pct_val(v)
                    if x is not None:
                        item.setForeground(_UP_RED if x > 0 else _DN_GREEN)
                elif "高风险" in v:
                    item.setForeground(_HI_RED)
                elif "低风险" in v:
                    item.setForeground(_LO_GREEN)
                self.table.setItem(i, c, item)
        png = res.get("png") or ""
        self.last_png = png if png and os.path.isfile(png) else ""
        self.open_btn.setEnabled(bool(self.last_png))
        self.note.setText(res.get("note") or "")
        self.status.setText("状态: ✅ %s · %d 行 · 耗时 %ss%s"
                            % (res.get("title", ""), len(rows),
                               res.get("elapsed_s", "?"),
                               " · 已推送企微" if res.get("pushed") else ""))

    def _on_error(self, msg):
        self._set_busy(False)
        self.status.setText("状态: ⚠ 执行失败")
        self.note.setText(msg)

    def open_png(self):
        if self.last_png and os.path.isfile(self.last_png):
            try:
                os.startfile(self.last_png)  # noqa: S606 (Windows)
            except Exception as e:  # noqa: BLE001
                self.status.setText("状态: ⚠ 打开图片失败: %r" % e)
