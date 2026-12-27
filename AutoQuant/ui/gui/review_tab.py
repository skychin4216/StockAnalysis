# -*- coding: utf-8 -*-
"""复盘工具台（2026-09-18 新增；核心引擎 = smalltools/review/review_tools.py）。

一键按钮 → 子进程运行 review_tools.py 对应子命令（--json）→ 渲染表格：
  选股复盘   近N日选股 T+1/T+3 胜率/超额 vs 上证 + 高PE/亏损占比（A2闸口径）
  信号票巡诊 近N日逐票：主力成本/PE静/PB/营收/净利/ROE/PEG/距60高 + 入选后
                1~5日/至今涨跌（涨红跌绿；统一表基本面口径，2026-09-18 需求）
  实仓扫描   持仓基本面8列+主力成本+浮盈+风险级（A2 杀估值口径）
  🏛 加息影响表 美联储加息核心结论 + 时间轴板块矩阵 + 实仓动态扫描
  埋伏扫描   XML DAG usecase（ETF全景/热门板块；含 KDJ/BOLL/均线粘合/换手/量比/VOL）

每个命令同时落盘 PNG 到 data/review_tables/（涨红跌绿同款渲染），
「🖼 打开图片」调系统看图，「推送企微」勾选后执行时同步推送。
"""
import json
from util.code_name import resolve_name  # 2026-12-13 统一补名
import os
import subprocess
import sys
import time

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QHBoxLayout,
                             QHeaderView, QLabel, QPushButton, QSpinBox,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

_SMALLTOOLS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..",
                 "smalltools"))
_TOOL = os.path.join(_SMALLTOOLS, "review/review_tools.py")


def _data_dir():
    """data/ 目录：优先仓库 data/（frozen 也能读到最新落盘数据），否则回退 exe 同级 data/。"""
    try:
        from ui.gui import py_runner
        d = py_runner.data_dir()
        if d and os.path.isdir(d):
            return d
    except Exception:  # noqa: BLE001
        pass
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
    """后台跑 review_tools.py 子命令，解析 __JSON__ 结果。"""
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, args, timeout=240):
        super().__init__()
        self.args = args
        self.timeout = timeout

    def _run_inproc(self):
        """frozen 态异步执行：直接调 review_tools 的命令函数拿 dict。

        2026-12-27 修复：旧实现在 QThread 里全局替换 sys.stdout/sys.argv 再跑 main()，
        既污染主线程日志/参数解析，也让「信号巡诊」看起来卡死；改为直接函数调用，
        与源码态子进程路径返回完全同形的 dict，且完全不碰全局状态。
        """
        from review import review_tools as rt
        args = list(self.args)
        cmd = args[0]
        kw = {}
        if "--days" in args:
            kw["days"] = int(args[args.index("--days") + 1])
        if "--push" in args:
            kw["push"] = True
        if "--xlsx" in args:
            kw["xlsx"] = True
        if "--universe" in args:
            kw["universe"] = args[args.index("--universe") + 1]
        fn_name = {"pick": "cmd_pick", "signal": "cmd_signal", "holdings": "cmd_holdings",
                   "fedhike": "cmd_fedhike", "ambush": "cmd_ambush"}.get(cmd)
        fn = getattr(rt, fn_name, None) if fn_name else None
        if fn is None:
            raise RuntimeError("未知复盘命令：%s" % cmd)
        t0 = time.time()
        res = fn(**kw)
        res["elapsed_s"] = round(time.time() - t0, 1)
        return res

    def run(self):
        try:
            # 2026-10-29：frozen(exe) 里没有独立 python 解释器，子进程调 review_tools.py 会失败
            #   → 直接在进程内跑（模块已打包进 exe），再把 __JSON__ 行解析出来。
            if getattr(sys, "frozen", False):
                self.done_signal.emit(self._run_inproc())
                return
            proc = subprocess.run(
                [sys.executable, _TOOL] + self.args,
                cwd=_SMALLTOOLS, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000))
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


class PostmortemWorker(QThread):
    """2026-11-14：多 Agent 深度复盘（进程内跑 smalltools/ai/postmortem_agents.py 的 main()）。"""
    done_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def run(self):
        try:
            import io
            from ai import postmortem_agents as pm 
            buf = io.StringIO()
            old_out, old_argv = sys.stdout, sys.argv
            sys.stdout = buf
            sys.argv = ["ai/postmortem_agents.py", "--days", "120"]
            try:
                pm.main()
            except SystemExit:
                pass
            finally:
                sys.stdout = old_out
                sys.argv = old_argv
            self.done_signal.emit(buf.getvalue())
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class ReviewTab(QWidget):
    """复盘工具台页签。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.last_png = ""
        self._start_ts = 0.0
        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.timeout.connect(self._tick_elapsed)
        self._init_ui()

    def showEvent(self, ev):
        super().showEvent(ev)
        # 2026-12-23 用户口径：复盘数据由守护在 11:31 午间 / 15:20 收盘自动生成，
        # 打开即显示最近一份，无需再点按钮。
        self._load_auto_review()

    def _load_auto_review(self):
        """读守护生成的复盘缓存（中午/下午收盘各一次），打开即显示。"""
        import json as _json
        p = os.path.join(_data_dir(), "stats", "review_auto.json")
        if not os.path.isfile(p):
            return
        try:
            d = _json.load(open(p, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            return
        rows = d.get("rows") or []
        if not rows:
            return
        cols = d.get("cols") or ["时间", "来源", "代码", "名称", "现价", "涨幅%", "盈亏%", "结论"]
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, v in enumerate(r):
                self.table.setItem(i, c, QTableWidgetItem("" if v is None else str(v)))
        self.status.setText("自动复盘 %s（%s）：%s ｜ %d 行"
                            % (d.get("generated_at") or "", d.get("session") or "",
                               d.get("summary") or "", len(rows)))
        self.note.setText("守护在 11:31 午间 / 15:20 收盘自动生成，打开即显示")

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
            ("pick_apk", "APK精选", self.run_apk_picks),
            ("pick", "PC精选", self.run_pick),
            ("holdings", "实仓镜像", self.run_holdings_apk),
            ("signal", "信号巡诊", self.run_signal),
            ("ambush", "埋伏", self.run_ambush_all),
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
        # 2026-11-14 用户口径：复盘 Tab 加「多Agent复盘」按钮（跑 _postmortem_agents，结果直接填表）
        self.pm_btn = QPushButton("🧠 多Agent复盘")
        self.pm_btn.setToolTip("跑一次多 Agent 深度复盘（择时/选股/风控/反事实 -> AQA -> SCL -> 进化提案）")
        self.pm_btn.clicked.connect(self.run_postmortem)
        top.addWidget(self.pm_btn)
        # 2026-11-14 用户需求：APK 本机自动复盘（收盘后上行 postmortem_local.json）→ PC 也能看
        self.apk_pm_btn = QPushButton("📱 APK本机复盘")
        self.apk_pm_btn.setToolTip("读 data/postmortem/apk_local.json（APK 收盘自动生成并上行，零 LLM）")
        self.apk_pm_btn.clicked.connect(self.show_apk_postmortem)
        top.addWidget(self.apk_pm_btn)
        # 2026-12-19：选股复盘（data/postmortem/picks_*.json 表格化，exe/apk 共用同一份）
        self.picks_pm_btn = QPushButton("🔍 选股复盘")
        self.picks_pm_btn.setToolTip("读 data/postmortem/picks_*.json（选股复盘表格：信号/走势/画像/结论）")
        self.picks_pm_btn.clicked.connect(self.show_picks_postmortem)
        top.addWidget(self.picks_pm_btn)
        # 2026-12-20：做T复盘（data/apk_picks/t_recs.jsonl + t_trades.jsonl）
        self.t_pm_btn = QPushButton("🔄 做T复盘")
        self.t_pm_btn.setToolTip("读 APK 做T推荐/成交台账，按时间或按股票统计做T成功率与盈亏")
        self.t_pm_btn.clicked.connect(self.show_t_postmortem)
        top.addWidget(self.t_pm_btn)
        # 2026-12-20：大盘量能 + W双底/放量突破板块（成交量预测文档落地）
        self.vol_btn = QPushButton("📊 量能择时")
        self.vol_btn.setToolTip("大盘成交量四态 + 10点量偏置 + 板块W双底/放量突破（volume_market_signal.json）")
        self.vol_btn.clicked.connect(self.show_volume_signal)
        top.addWidget(self.vol_btn)
        # 2026-11-06 用户口径：复盘工具台加「清空」小控件（只清显示，不删任何账本/统计）
        self.clear_btn = QPushButton("🧹 清空")
        self.clear_btn.setToolTip("只清当前表格显示，不删任何数据；点任意分段可重新加载")
        self.clear_btn.clicked.connect(self.clear_table)
        top.addWidget(self.clear_btn)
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
        # 2026-12-20：复盘分组维度（按时间/按股票），选股复盘与做T复盘共用
        row2.addWidget(QLabel("复盘分组"))
        self.group_by = QComboBox()
        self.group_by.addItems(["按时间", "按股票"])
        self.group_by.currentIndexChanged.connect(self._on_group_by_changed)
        row2.addWidget(self.group_by)
        row2.addStretch()
        layout.addLayout(row2)

        # ── 状态行（2026-12-27：异步执行计时 + 停止按钮，可随时切其它页）──
        row_status = QHBoxLayout()
        self.status = QLabel("状态: 待运行（数据=kline_store+腾讯行情+新浪兜底）")
        self.status.setWordWrap(True)
        row_status.addWidget(self.status, 1)
        self.stop_btn = QPushButton("⏹ 停止")
        self.stop_btn.setToolTip("中断正在后台运行的复盘/巡诊任务（不影响其它页面）")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop_worker)
        row_status.addWidget(self.stop_btn)
        layout.addLayout(row_status)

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

    def clear_table(self):
        """2026-11-06：只清当前页面显示，不删 workbench_stats / 任何台账。"""
        self.table.setRowCount(0)
        self.table.clearSpans()
        self.note.setText("")
        self.open_btn.setEnabled(False)
        self.status.setText("状态: 已清空（仅清显示，数据未删）· 点任意分段重新加载")

    # ── 执行 ──
    def run_pick(self):
        self._run(["pick", "--days", str(self.days.value())])

    def run_signal(self):
        self._run(["signal", "--days", str(self.days.value())])

    def run_ambush(self):
        u = "etf" if self.universe.currentText() == "ETF全景" else "hot_sector"
        self._run(["ambush", "--universe", u])

    def run_holdings_apk(self):
        """实仓镜像：**以 APK 上传的持仓为准**（records/cloud/phone_*/data.json → real_positions）。
        没找到手机镜像时回退 PC 侧 `review_tools.py holdings`（PC holdings.csv）。
        2026-10-29 用户口径：选股、持仓都以 APK 端为准，PC 只做展示/复盘。
        """
        self._set_busy(False, "holdings")
        pos, mirror = [], ""
        try:
            sys.path.insert(0, _SMALLTOOLS)
            from cloud import cloud_download as _cd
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
            # 2026-12-13：只为几只持仓票取现价 → 按票分片（原 load_store() 全量 400MB）
            # load_store_for 返回 {规范化secid:{snaps:[...]}}，用后 6 位匹配裸码。
            from kline.kline_store import load_store_for
            codes = [str(p.get("stock_code") or "") for p in pos]
            store = load_store_for(codes, bars=2)
            by_tail = {str(k)[-6:]: v for k, v in store.items()}
            for c0 in codes:
                ent = store.get(c0) or by_tail.get(str(c0)[-6:]) or {}
                snaps = ent.get("snaps") or [] if isinstance(ent, dict) else []
                if snaps:
                    close_map[c0] = float(snaps[-1].get("close") or 0)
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
        self._on_done({"ok": True, "title": "实仓镜像（APK 持仓为准）",
                       "header": header, "rows": rows, "color_cols": [4],
                       "note": "来源手机镜像 %s 的 real_positions；现价取 kline_store 最新收盘" % mirror})

    def _ledger_pick_fallback(self, days=7):
        """回退：PC 选股台账 `pick_ledger.jsonl`（{asof, picks:[{secid,name,period,close}]}）
        → APK精选同形行（stock_code / stock_name / buy_price / trade_date / quantity）。

        2026-10-30 修 bug：手机 `strategy_trade_orders` 近一个月为空（归档断流），
        `data/apk_picks/orders.jsonl` 一直停在 2026-09-21，用户看到「选股选到的票
        没更新到 APK 精选」。这里用 PC 台账兜底，保证 PC 选股也能出现在本段。
        """
        p = os.path.join(_data_dir(), "selection_records", "engine_live", "pick_ledger.jsonl")
        if not os.path.isfile(p):
            return {}, ""
        by_day = {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    d0 = str(r.get("asof") or "")[:10]
                    if d0:
                        by_day[d0] = [x for x in (r.get("picks") or []) if x.get("secid")]
        except Exception:  # noqa: BLE001
            return {}, ""
        # 只取「有票」的最近 N 天，避免空记录占用窗口
        days_list = [d for d in sorted(by_day) if by_day[d]][-days:]
        if not days_list:
            return {}, ""
        out = {}
        for d0 in days_list:
            for x in by_day[d0]:
                c0 = str(x.get("secid") or "")
                if not c0 or c0 in out:        # 同票取最早一次入选（成本更准）
                    continue
                out[c0] = {"stock_code": c0, "stock_name": resolve_name(c0, fallback=x.get("name")),
                           "buy_price": x.get("close") or 0, "trade_date": d0,
                           "quantity": x.get("qty") or x.get("quantity") or 0,
                           "order_type": x.get("period") or "", "src": "pc_ledger"}
        return out, ("PC 选股台账 pick_ledger.jsonl 近 %d 个有票交易日（%s~%s）"
                     % (len(days_list), days_list[0], days_list[-1]))

    def run_apk_picks(self):
        """APK精选：读 APK→PC 归档 data/apk_picks/orders.jsonl。
        2026-10-29 用户口径：选股以 APK 为准 —— PC 端复盘按 APK 实盘入选记录算盈亏。"""
        self._set_busy(False, "pick_apk")
        path = os.path.join(_data_dir(), "apk_picks", "orders.jsonl")
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.status.setText("状态: 无 APK 选股归档（data/apk_picks/orders.jsonl）")
            self.note.setText("APK 上传数据包后，PC 侧由 smalltools/cloud/apk_picks.py 自动归档")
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
            self.status.setText("状态: 读取失败 %r" % e)
            return
        # ★ 2026-11-06 用户口径：APK精选 只保留**当日入选**。
        #   近 5 日轨迹已由「信号巡诊」段负责，这里不再堆老票、不再回落近一周、
        #   不再用 PC 台账兜底 —— 「新希望/长江电力/海油发展」就是旧版这几层兜底搬出来的。
        today = _dt.date.today().strftime("%Y-%m-%d")
        latest = {}
        for o in all_recs:
            d0 = str(o.get("trade_date") or "")[:10]
            c0 = str(o.get("stock_code") or "")
            if d0 != today:
                continue
            if c0 not in latest:      # 同票取最早一次入选（成本更准）
                latest[c0] = o
        close_map = {}
        src_note = "data/apk_picks/orders.jsonl（APK 当日精选）"
        if not latest:
            self.table.setRowCount(0)
            self.status.setText("状态: 当日（%s）无 APK 精选入选记录" % today)
            self.note.setText("APK 选股后上传数据包，PC 侧由 smalltools/cloud/apk_picks.py 归档；"
                              "历史轨迹请看「信号巡诊」段")
            return
        # 价格视图统一走 smalltools/_review_tools._Bars（kline_store + 新浪兜底，两种 store 形态都吃）
        bars_view = None
        period_label = None
        try:
            sys.path.insert(0, _SMALLTOOLS)
            from review.review_tools import _Bars, period_label
            bars_view = _Bars()
        except Exception:  # noqa: BLE001
            bars_view = None
        if period_label is None:   # 兜底：模块不可用时至少不崩
            def period_label(raw):  # noqa: ANN001
                s = str(raw or "").strip()
                if not s:
                    return "—"
                low = s.lower()
                if "short" in low:
                    return "短线"
                if "mid" in low:
                    return "中线"
                if "long" in low:
                    return "长线"
                if "fund" in low or "etf" in low:
                    return "基金"
                return s
        try:
            from pick.pick_eval import max_high_window, reached_breakeven
        except Exception:  # noqa: BLE001
            max_high_window = reached_breakeven = None
        header = ["名称", "代码", "周期", "现价", "成本", "盈亏",
                  "5日最高%", "￥/手", "应对/提示"]
        rows = []
        for c0, o in latest.items():
            cost = float(o.get("buy_price") or 0)
            snaps = bars_view.snaps(c0) if bars_view else []
            cur = float(snaps[-1].get("close") or 0) if snaps else 0
            pnl = (cur / cost - 1) * 100 if cost > 0 and cur > 0 else None
            # 2026-10-30 用户口径：入选后 5 个交易日内最高点 vs 买入价（短线主指标）
            hi_pct, hi_amt = "—", "—"
            try:
                if snaps and cost > 0 and max_high_window:
                    d0 = str(o.get("trade_date") or "")
                    ds = [s.get("date") for s in snaps]
                    idx = ds.index(d0) if d0 in ds else -1
                    hs = max_high_window(snaps, idx, 5) if idx >= 0 else []
                    if hs:
                        hi = max(hs)
                        qty = int(o.get("quantity") or o.get("qty") or 100)
                        hi_pct = "%+.2f%%" % ((hi / cost - 1) * 100)
                        hi_amt = "%+.0f" % ((hi - cost) * qty)
                    elif reached_breakeven and idx >= 0 and reached_breakeven(snaps, idx, cost, 5) is False:
                        hi_pct, hi_amt = "未保本", "失败"
            except Exception:  # noqa: BLE001
                pass
            rows.append([
                o.get("stock_name") or "",
                c0[2:] if c0[:2] in ("sh", "sz") else c0,
                period_label(o.get("order_type")),
                ("%.2f" % cur) if cur else "—",
                ("%.2f" % cost) if cost else "—",
                ("%+.2f%%" % pnl) if pnl is not None else "—",
                hi_pct, hi_amt,
                _advice(pnl),
            ])
        n_fail = len([r for r in rows if r[6] == "未保本"])
        self._on_done({"ok": True,
                       "title": "APK当日精选（%d 只，其中 5 日未保本 %d 只）" % (len(rows), n_fail),
                       "header": header, "rows": rows, "color_cols": [5, 6],
                       "note": "来源 %s；现价取 kline_store 最新收盘；"
                               "「5日最高%」=入选后 5 个交易日内最高价 vs 入选价，"
                               "「￥/手」=(最高价−入选价)×股数（无股数按 1 手=100 股）；"
                               "标「未保本」=5 日内最高价从未超过入选价×1.001 → 选股失败"
                               % src_note})

    def run_ambush_all(self):
        """埋伏：ETF持仓 + 高息 + 低吸（本地文件聚合，秒出；不跑 DAG）。"""
        self._set_busy(False, "ambush")
        d = _data_dir()
        rows = []
        # ① ETF 持仓（取成分里 pos60 ≤ -25% 的低位票）
        p = os.path.join(d, "etf_holdings.json")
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
        p = os.path.join(d, "dividend_watch.json")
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
                                 "股息%.2f%% 综合分%.1f %s"
                                 % (float(r.get("div_yield") or 0),
                                    float(r.get("grade_score") if r.get("grade_score") is not None
                                          else r.get("score") or 0), st),
                                 "分批低吸"])
            except Exception:  # noqa: BLE001
                pass
        # ③ 低吸（ETF dip_buy 今日信号 + 观察池）
        p = os.path.join(d, "etf_live_picks.json")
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
        self._on_done({"ok": True, "title": "埋伏（ETF持仓 + 高息 + 低吸）",
                       "header": header, "rows": rows, "color_cols": [],
                       "note": "来源：etf_holdings.json / dividend_watch.json / etf_live_picks.json"
                               "（均在本机 data/ 下，缺失则该类为空）"})

    def run_dividend(self):
        """高息：直接读 PC 守护落盘的 data/picks/dividend_watch.json（不跑引擎，秒出）。"""
        self._set_busy(False, "dividend")
        path = os.path.join(_data_dir(), "dividend_watch.json")
        if not os.path.isfile(path):
            self.table.setRowCount(0)
            self.status.setText("状态: 没有高息结果（先跑 python smalltools/dividend/dividend_watch.py --daily）")
            self.note.setText("文件：%s" % path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("状态: 读取失败 %r" % e)
            return
        rows_in = d.get("rows") or []
        # 2026-11-11 用户需求⑥：PC 已按综合分降序写文件，exe 平铺展示即可；
        # 旧版按股息率 5% 分组会与综合分排序交错，分隔行来回插入。
        header = ["名称", "代码", "现价", "股息率", "综合分", "级", "建议买入", "状态"]
        rows = []
        for r in rows_in:
            amt = r.get("suggest_amount") or 0
            price = r.get("price")
            dy = r.get("div_yield")
            sc = r.get("grade_score") if r.get("grade_score") is not None else r.get("score")
            rows.append([
                r.get("name", ""), r.get("code", ""),
                ("%.2f" % price) if isinstance(price, (int, float)) and price else "—",
                ("%.2f%%" % dy) if isinstance(dy, (int, float)) else "—",
                ("%.1f" % sc) if isinstance(sc, (int, float)) else "—",
                r.get("grade", ""),
                ("%.0f元" % amt) if isinstance(amt, (int, float)) and amt else "—",
                r.get("state", ""),
            ])
        self._on_done({
            "ok": True, "title": "高息扫描", "header": header, "rows": rows,
            "color_cols": [3], "sep_rows": {},
            "note": "口径（2026-11-11）：按「派息概率25 + 股息率25 + 距低位20 + 距高位15 + "
                    "板块前景15」综合分降序；state 仅状态标签不参与排序。股息率≥2% 入池，"
                    "pos60≤0.45 且距 52 周高≤-25% 属入场区。文件 " + path,
        })

    def show_picks_postmortem(self):
        """2026-12-19：选股复盘表格（data/postmortem/picks_*.json）——exe/apk 共用同一份事实源。"""
        import glob as _glob
        d = os.path.join(_data_dir(), "postmortem")
        files = sorted(_glob.glob(os.path.join(d, "picks_*.json")), reverse=True)
        if not files:
            QMessageBox.information(self, "选股复盘", "还没有选股复盘数据（data/postmortem/picks_*.json）。")
            return
        try:
            with open(files[0], "r", encoding="utf-8") as f:
                doc = json.load(f)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "选股复盘", "读取失败: " + str(e))
            return
        tables = doc.get("tables") or {}
        header = ["项", "值", "说明"]
        rows, sep = [], {}
        for tname, t in tables.items():
            sep[len(rows)] = "━━ %s ━━" % (t.get("title") or tname)
            cols = t.get("columns") or []
            for r in (t.get("rows") or []):
                rows.append([str(r[i]) if i < len(r) else "" for i in range(min(len(cols), 3))])
        for fnd in (doc.get("findings") or []):
            sep[len(rows)] = "━━ 发现 %s ━━" % fnd.get("id", "")
            rows.append([fnd.get("topic", ""), fnd.get("severity", ""), fnd.get("detail", "")])
        by = self.group_by.currentText() if hasattr(self, "group_by") else "按时间"
        if by == "按股票":
            # 按股票：三票画像表 + 跟踪决策 + 每只票相关发现
            rows2, sep2 = [], {}
            t = tables.get("three_picks_12_16") or {}
            rows2.append(["", "", ""])
            sep2[0] = "━━ %s ━━" % (t.get("title") or "按股票")
            cols = t.get("columns") or []
            for r in (t.get("rows") or []):
                rows2.append([str(r[i]) if i < len(r) else "" for i in range(min(len(cols), 3))])
            td = doc.get("tracking_decision") or {}
            sep2[len(rows2)] = "━━ 跟踪决策 ━━"
            rows2.append(["保留", "、".join(td.get("keep") or []), "继续跟踪"])
            rows2.append(["剔除", "、".join(td.get("removed") or []), td.get("note", "")])
            rows, sep = rows2, sep2
        self._last_review_kind = "picks"
        self._on_done({
            "ok": True,
            "title": "🔍 选股复盘(%s) " % by + str(doc.get("generated_at", "")),
            "header": header, "rows": rows, "color_cols": [], "sep_rows": sep,
            "note": "文件 " + files[0] + "（表格化 json，exe/apk 共用）",
        })

    def _on_group_by_changed(self):
        """复盘分组维度切换：若当前正显示复盘，立即重绘。"""
        if hasattr(self, "_last_review_kind"):
            {"picks": self.show_picks_postmortem,
             "t": self.show_t_postmortem}.get(self._last_review_kind, lambda: None)()

    def show_t_postmortem(self):
        """2026-12-20：做T复盘（APK 做T推荐/成交台账），按时间/按股票分组。"""
        rec_f = os.path.join(_data_dir(), "apk_picks", "t_recs.jsonl")
        trd_f = os.path.join(_data_dir(), "apk_picks", "t_trades.jsonl")
        if not os.path.exists(rec_f):
            QMessageBox.information(self, "做T复盘", "还没有做T台账（data/apk_picks/t_recs.jsonl）。")
            return
        recs = []
        for fn in (rec_f, trd_f):
            if not os.path.exists(fn):
                continue
            for ln in open(fn, encoding="utf-8"):
                try:
                    r = json.loads(ln)
                except Exception:  # noqa: BLE001
                    continue
                r["_kind"] = "推荐" if fn == rec_f else "成交"
                recs.append(r)
        by = self.group_by.currentText() if hasattr(self, "group_by") else "按时间"
        header = ["日期/代码", "名称/信号", "状态/结果", "说明"]
        rows, sep = [], {}
        if by == "按股票":
            agg = {}
            for r in recs:
                code = r.get("stock_code") or ""
                g = agg.setdefault(code, {"name": r.get("stock_name") or code,
                                          "n": 0, "hit": 0, "exec": 0, "profit": 0.0})
                g["n"] += 1
                if "TARGET_HIT" in str(r.get("status") or ""):
                    g["hit"] += 1
                if r.get("_kind") == "成交" or "EXECUTED" in str(r.get("status") or ""):
                    g["exec"] += 1
                if r.get("profit") is not None:
                    g["profit"] += float(r.get("profit") or 0)
            rows.append(["", "", "", ""])
            sep[0] = "━━ 按股票汇总（推荐n / 目标命中 / 成交 / 累计盈亏） ━━"
            for code, g in sorted(agg.items(), key=lambda x: -x[1]["n"]):
                rows.append([code, g["name"], "%d / %d / %d" % (g["n"], g["hit"], g["exec"]),
                             "累计盈亏 %.2f" % g["profit"]])
        else:
            rows.append(["", "", "", ""])
            sep[0] = "━━ 按时间（推荐/成交逐条，日期升序） ━━"
            for r in sorted(recs, key=lambda x: str(x.get("trade_date") or "")):
                status = r.get("status") or ("成交" if r.get("_kind") == "成交" else "")
                rows.append([
                    "%s %s" % (r.get("trade_date") or "", r.get("stock_code") or ""),
                    "%s %s" % (r.get("stock_name") or "", r.get("signal_type") or r.get("trade_type") or ""),
                    status,
                    "建议%.2f 目标%.2f 置信%s" % (
                        float(r.get("suggested_price") or r.get("price") or 0),
                        float(r.get("target_price") or 0),
                        (str(r.get("reason") or "").split("置信度")[1][:3] if "置信度" in str(r.get("reason") or "") else "—")),
                ])
        self._last_review_kind = "t"
        self._on_done({
            "ok": True, "title": "🔄 做T复盘(%s)" % by,
            "header": header, "rows": rows, "color_cols": [], "sep_rows": sep,
            "note": "推荐 %d 条 / 成交 %d 条；源 t_recs.jsonl + t_trades.jsonl" %
                    (sum(1 for r in recs if r["_kind"] == "推荐"),
                     sum(1 for r in recs if r["_kind"] == "成交")),
        })

    def show_volume_signal(self):
        """2026-12-20：大盘量能四态 + 10点量偏置 + 板块W双底/放量突破。"""
        p = os.path.join(_data_dir(), "stats", "volume_market_signal.json")
        if not os.path.exists(p):
            QMessageBox.information(self, "量能择时", "还没有量能信号（先跑 python smalltools/signals/volume_market_signal.py）。")
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "量能择时", "读取失败: " + str(e))
            return
        mkt, v10, td = d.get("market") or {}, d.get("volume_10am") or {}, d.get("t_direction") or {}
        br, vt = d.get("breadth") or {}, d.get("volume_timing") or {}
        rows = [
            ["大盘量能", mkt.get("state", "—"), "bias=%s 仓位建议=%s" % (mkt.get("bias"), mkt.get("suggested_position")),
             "、".join(mkt.get("reasons") or [])],
            ["市场宽度", br.get("regime", "—") if br else "—",
             ("上涨占比 %s" % br.get("up_ratio")) if br.get("up_ratio") is not None else "",
             "冰点/沸点统计（ice_boil_stats_latest.json）" if br else "未生成 ice_boil_stats_latest.json"],
            ["10点量", v10.get("status", "—"), "ratio=%s bias=%s" % (v10.get("ratio"), v10.get("bias")),
             v10.get("note", "")],
            ["做T方向", td.get("action", "—"), td.get("reason", ""), td.get("note", "")],
        ]
        if vt:
            a = vt.get("sh000001") or {}
            if a:
                rows.append(["时段环境(上证)", "正T %s%% / 反T %s%%" % (a.get("正T环境%"), a.get("反T环境%")),
                             "日低在开盘30m %s%% · 日高在开盘30m %s%%" % (a.get("日低在开盘30m%"), a.get("日高在开盘30m%")),
                             "近 %s 个交易日 30m K 统计" % a.get("n_days")])
        rows.insert(0, ["", "", "", ""])  # 占位行，被 sep[0] 的分隔带替换
        sep = {0: "━━ 大盘量能 / 10点量 / 做T方向（偏置，缺口规则优先） ━━"}
        rows.append(["", "", "", ""])     # 占位行，被下面的分隔带替换
        sep[len(rows) - 1] = "━━ 板块 W双底 / 放量突破候选 ━━"
        for s in (d.get("sector_candidates") or []):
            w, b = s.get("w_bottom") or {}, s.get("breakout") or {}
            rows.append([s.get("sector", ""),
                         "W=%.2f" % w["score"] if w else "—",
                         "突破=%.2f" % b["score"] if b else "—",
                         "both" if s.get("both") else (w.get("target") or b.get("hh20") or "")])
        self._last_review_kind = "vol"
        self._on_done({
            "ok": True, "title": "📊 量能择时 " + str(d.get("ts", "")),
            "header": ["项/板块", "状态/W分", "偏置/突破分", "说明"],
            "rows": rows, "color_cols": [], "sep_rows": sep,
            "note": "参考文档：成交量预测大盘+W双底放量突破；板块成交量用资金流代理（限制见手册§217）",
        })

    def show_apk_postmortem(self):
        """2026-11-14：展示 APK 本机自动复盘（data/postmortem/apk_local.json）。

        APK 每天收盘后跑 LocalPostmortem（选股/做T台账 → 前向收益 → 分桶/反事实/归因），
        上行 COS `postmortem_local.json`；PC `cloud_download.sync_apk_postmortem()` 落到这里。
        """
        p = os.path.join(_data_dir(), "postmortem", "apk_local.json")
        if not os.path.exists(p):
            QMessageBox.information(
                self, "APK 本机复盘",
                "还没有 APK 本机复盘数据。\n\n"
                "APK 每天收盘后自动生成并上行；也可在 APK「对话」里说「复盘」立即生成。\n"
                "文件：" + p)
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "APK 本机复盘", "读取失败: " + str(e))
            return
        txt = str(d.get("text") or "").strip()
        if not txt:
            st = d.get("state") or {}
            txt = "tag=%s\n%s" % (d.get("tag", ""), json.dumps(st, ensure_ascii=False, indent=1)[:4000])
        box = QMessageBox(self)
        box.setWindowTitle("📱 APK 本机复盘（" + str(d.get("tag", "")) + "）")
        box.setText(txt)
        box.setDetailedText("文件：" + p + "\n生成时间戳：" + str(d.get("generatedAt", "")))
        box.exec_()

    def run_postmortem(self):
        """2026-11-14：多 Agent 复盘（后台线程；完成后把反事实对照填成表）。"""
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("状态: ⏳ 上一个任务还在跑…")
            return
        self._set_busy(True, "postmortem")
        self.status.setText("状态: ⏳ 多 Agent 复盘运行中（含 LLM 角色调用，约 10~60 秒）…")
        self.pm_worker = PostmortemWorker()
        self.pm_worker.done_signal.connect(self._on_postmortem_done)
        self.pm_worker.error_signal.connect(self._on_error)
        self.pm_worker.start()

    def _on_postmortem_done(self, out):
        self._set_busy(False)
        p = os.path.join(_data_dir(), "postmortem.json")
        d = {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:  # noqa: BLE001
            pass
        rows = []
        b0 = d.get("baseline") or {}
        if b0:
            rows.append(["基线（全部照做）", str(b0.get("n", "")),
                         "%.2f%%" % float(b0.get("mean5") or 0),
                         "%.1f%%" % float(b0.get("win5") or 0), "5 日前向，关闭任何附加条件"])
        for c in (d.get("counterfactual") or []):
            rows.append([c.get("label", ""), str(c.get("n", "")),
                         "%.2f%%" % float(c.get("mean5") or 0),
                         "%.1f%%" % float(c.get("win5") or 0),
                         "代码重算的反事实对照"])
        for h in (d.get("hypotheses") or []):
            rows.append(["假设·" + str(h.get("claim", ""))[:40], "—", "—",
                         "置信 %.2f" % float(h.get("confidence") or 0),
                         "，".join((h.get("evidence") or [])[:2])])
        for e in (d.get("experiments") or []):
            rows.append(["实验·" + str(e.get("param", "")), str(e.get("old", "")),
                         str(e.get("new", "")), "—",
                         "预期 " + str(e.get("expect", "")) + " ｜ 证伪 " + str(e.get("falsify", ""))])
        self._on_done({
            "ok": True, "title": "🧠 多Agent复盘 " + str(d.get("tag", "")),
            "header": ["方案 / 假设 / 实验", "n / 旧值", "5日均值 / 新值", "胜率 / 置信度", "说明"],
            "rows": rows, "color_cols": [],
            "note": "报告 " + str(d.get("report", "")) + " ｜ 账本 data/postmortem/ledger.jsonl"
                    + (" ｜ " + (out or "").strip().splitlines()[-1] if (out or "").strip() else ""),
        })

    def _run(self, args):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("状态: ⏳ 上一个任务还在后台跑…（可点「⏹ 停止」）")
            return
        if not getattr(sys, "frozen", False) and not os.path.isfile(_TOOL):
            self.status.setText(
                "状态: 找不到引擎 smalltools/review/review_tools.py"
                "（开发态需在仓库根目录运行；exe 版已内置引擎，不依赖该文件）")
            return
        if self.push_check.isChecked():
            args = args + ["--push"]
        self._set_busy(True, args[0])
        self.worker = ReviewWorker(args)
        self.worker.done_signal.connect(self._on_done)
        self.worker.error_signal.connect(self._on_error)
        self.worker.start()

    def _stop_worker(self):
        """异步中断：仅 terminate 本页 QThread，不卡 GUI；结果回到「已停止」。"""
        for attr in ("worker", "pm_worker"):
            w = getattr(self, attr, None)
            if w is not None and w.isRunning():
                w.terminate()
                w.wait(2000)
                setattr(self, attr, None)
        self._set_busy(False)
        self.status.setText("状态: ⏹ 已停止（可继续切其它分段或页签）")

    def _tick_elapsed(self):
        if not hasattr(self, "status") or self._start_ts <= 0:
            return
        el = int(time.time() - self._start_ts)
        txt = str(self.status.text() or "")
        mark = "（已用 %ds" % el
        if mark in txt:
            txt = txt.split("（已用 ", 1)[0].rstrip()
        self.status.setText("%s %s，可切其它页，点「⏹ 停止」中断）" % (txt, mark))

    def _set_busy(self, busy, cmd=""):
        for b in self.segs.values():
            b.setEnabled(not busy)
        seg = self.segs.get(cmd)
        if seg is not None:
            seg.setChecked(True)
        if hasattr(self, "stop_btn"):
            self.stop_btn.setEnabled(bool(busy))
        self._start_ts = time.time() if busy else 0.0
        if busy:
            self.elapsed_timer.start(1000)
        else:
            self.elapsed_timer.stop()
        if busy:
            hint = {"pick": "选股复盘（读台账+拉行情，约1~2分钟）",
                    "signal": "信号票巡诊（近N日逐票基本面+涨跌，约1~2分钟）",
                    "holdings": "实仓扫描（实时PE/PB+主力成本）",
                    "fedhike": "加息影响表生成",
                    "ambush": "埋伏扫描（XML DAG 引擎，约半分钟）"}.get(cmd, cmd)
            self.status.setText("状态: ⏳ 后台异步执行 %s（可切其它页，点「⏹ 停止」中断）" % hint)

    def _on_done(self, res):
        self._set_busy(False)
        if not res.get("ok"):
            self.status.setText("状态: " + str(res.get("error") or "执行失败"))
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
        self.status.setText("状态: %s · %d 行 · 耗时 %ss%s"
                            % (res.get("title", ""), len(rows),
                               res.get("elapsed_s", "?"),
                               " · 已推送企微" if res.get("pushed") else ""))

    def _on_error(self, msg):
        self._set_busy(False)
        self.status.setText("状态: 执行失败")
        self.note.setText(msg)

    def open_png(self):
        if self.last_png and os.path.isfile(self.last_png):
            try:
                os.startfile(self.last_png)  # noqa: S606 (Windows)
            except Exception as e:  # noqa: BLE001
                self.status.setText("状态: 打开图片失败: %r" % e)
