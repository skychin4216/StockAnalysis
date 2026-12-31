# -*- coding: utf-8 -*-
"""选股页（2026-12-18 对齐 APK 重构：取消「四周期刷新 / 选股建仓」两页区分）。

单页内容：
  · 工具栏：刷新 / 停止 / 清空日志
  · 选股结果表：读 `data/quad_refresh/<asof>.json`（支持之前的结果保留、重启后仍在）
  · 巡诊记录：历次选股结果入选后 D+1~D+5 最高涨幅 / D+5 收盘涨幅 / 判定
  · 执行日志：实时显示 `smalltools/workbench/quad_refresh.py` 输出，并持久化到
    `data/quad_refresh/run_log.txt`（清空日志会同时清文件）
算法全部在 smalltools（引擎 = `quad_refresh.py`，与 APK 同一份 XML usecase）。
"""
import json
import os
import sys
import time

from PyQt5.QtCore import QProcess, QProcessEnvironment, QThread, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFormLayout,
                             QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
                             QPushButton, QSpinBox, QSplitter, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from ui.gui import py_runner
from util.code_name import resolve_name  # 2026-12-13 统一补名
from ui.gui.sort_item import NumItem, autosize_columns, begin_fill, enable_sort  # noqa: E402

_TYPES = ["短线", "中线", "长线", "基金"]
_PATROL_KEEP = 120          # 巡诊表最多行数
_LOG_KEEP = 400            # 持久化日志最多保留行数


def _load_bars(code):
    """按票分片取日线（日线库缺失时返回 []）。"""
    key = str(code or "").strip()
    if not key:
        return []
    try:
        from kline.kline_store import load_store_for
        store = load_store_for([key], bars=400)
        item = store.get(key)
        if not item:
            for k, v in (store or {}).items():
                if str(k)[-6:] == key[-6:]:
                    item = v
                    break
        return (item or {}).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []


def _patrol_stats(code, asof, price=None):
    """单只票入选后走势：返回 dict(anchor, d1..d5, close5, days, verdict)。"""
    bars = _load_bars(code)
    if not bars:
        return None
    idx = -1
    for i, b in enumerate(bars):
        if str(b.get("date") or "")[:10] <= str(asof)[:10]:
            idx = i
        else:
            break
    if idx < 0:
        return None
    base = float(price or 0) or float(bars[idx].get("close") or 0)
    if base <= 0:
        return None
    fut = bars[idx + 1:]
    days = min(len(fut), 5)

    def _hi(n):
        if len(fut) < n:
            return None
        h = max(float(b.get("high") or 0) for b in fut[:n])
        return (h / base - 1) * 100 if h > 0 else None

    d5 = None
    close5 = None
    if days >= 5:
        c = float(fut[4].get("close") or 0)
        if c > 0:
            close5 = (c / base - 1) * 100
            d5 = _hi(5)
            if close5 >= 1.0:
                verdict = "✅ 走强"
            elif close5 <= -1.0:
                verdict = "❌ 走弱"
            else:
                verdict = "持平"
        else:
            verdict = "观察中"
    else:
        verdict = "观察中 %d/5" % days if days else "观察中 0/5"
    return {"anchor": base, "d1": _hi(1), "d2": _hi(2), "d3": _hi(3),
            "d4": _hi(4), "d5": d5, "close5": close5,
            "days": days, "verdict": verdict}


class _PatrolWorker(QThread):
    done = pyqtSignal(object)

    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self.folder = folder

    def run(self):
        rows = []
        summary = {"n": 0, "strong": 0, "flat": 0, "weak": 0, "watch": 0,
                   "hi_sum": 0.0, "hi_n": 0, "c5_sum": 0.0, "c5_n": 0}
        try:
            if os.path.isdir(self.folder):
                files = sorted((f for f in os.listdir(self.folder) if f.endswith(".json")),
                               reverse=True)
                for fn in files:
                    try:
                        with open(os.path.join(self.folder, fn), encoding="utf-8") as f:
                            doc = json.load(f)
                    except Exception:  # noqa: BLE001
                        continue
                    asof = str(doc.get("asof") or fn[:-5])
                    for ptype, picks in (doc.get("types") or {}).items():
                        for p in picks or []:
                            code = str(p.get("code") or "")
                            if not code:
                                continue
                            name = resolve_name(code, fallback=p.get("name"))
                            st = _patrol_stats(code, asof, p.get("price"))
                            summary["n"] += 1
                            if st is None:
                                summary["watch"] += 1
                                rows.append([asof, ptype, code, name, "—", "—", "—", "—", "—", "—",
                                             "—", "无行情"])
                                continue
                            if st["days"] >= 5:
                                c5 = st["close5"]
                                if c5 is not None:
                                    if c5 >= 1.0:
                                        summary["strong"] += 1
                                    elif c5 <= -1.0:
                                        summary["weak"] += 1
                                    else:
                                        summary["flat"] += 1
                                    summary["c5_sum"] += c5
                                    summary["c5_n"] += 1
                            else:
                                summary["watch"] += 1
                            if st["d5"] is not None:
                                summary["hi_sum"] += st["d5"]
                                summary["hi_n"] += 1
                            fmt = lambda v: ("%+.2f%%" % v) if v is not None else "—"  # noqa: E731
                            rows.append([asof, ptype, code, name, "%.2f" % st["anchor"],
                                         fmt(st["d1"]), fmt(st["d2"]), fmt(st["d3"]),
                                         fmt(st["d4"]), fmt(st["d5"]), fmt(st["close5"]),
                                         st["verdict"]])
                            if len(rows) >= _PATROL_KEEP:
                                break
                        if len(rows) >= _PATROL_KEEP:
                            break
                    if len(rows) >= _PATROL_KEEP:
                        break
        except Exception as e:  # noqa: BLE001
            summary["error"] = str(e)[:120]
        self.done.emit((rows, summary))


class RefreshTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self._last_asof = ""
        self._patrol_worker = None
        self._log_file = None
        self._data_dir = py_runner.data_dir() or ""
        self._patrol_payload = None
        if self._data_dir:
            self._log_file = os.path.join(self._data_dir, "quad_refresh", "run_log.txt")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)

        top = QHBoxLayout()
        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#666;")
        top.addWidget(self.status, 1)
        # 2026-12-27：选股生成参数（周期/每单股数/每轮与全天上限/分类日限）上移到工作台层
        self.param_btn = QPushButton("⚙ 下单参数")
        self.param_btn.setToolTip("选股周期 / 每单股数 / 每轮与全天上限 / ETF·股票日限")
        self.param_btn.clicked.connect(lambda: open_order_param_dialog(self))
        top.addWidget(self.param_btn)
        self.clear_btn = QPushButton("◻ 清空日志")
        self.clear_btn.clicked.connect(self.clear_log)
        top.addWidget(self.clear_btn)
        self.stop_btn = QPushButton("■ 停止")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        top.addWidget(self.stop_btn)
        self.run_btn = QPushButton("🔄 刷新")
        self.run_btn.setStyleSheet("background:#1565C0; color:white; font-weight:bold;")
        self.run_btn.clicked.connect(self.start)
        top.addWidget(self.run_btn)
        lay.addLayout(top)

        # 2026-12-26：四周期筛选（后台仍一次跑全四周期，此处按短/中/长/基金切换查看）
        frow = QHBoxLayout()
        frow.addWidget(QLabel("选股周期"))
        self.period_filter = "全部"
        self.period_btns = {}
        _pgrp = QButtonGroup(self)
        _pgrp.setExclusive(True)
        for _k in ("全部",) + tuple(_TYPES):
            _b = QPushButton(_k)
            _b.setCheckable(True)
            _b.setChecked(_k == self.period_filter)
            _b.clicked.connect(lambda _=False, k=_k: self._set_period_filter(k))
            _pgrp.addButton(_b)
            self.period_btns[_k] = _b
            frow.addWidget(_b)
        frow.addStretch(1)
        lay.addLayout(frow)

        split = QSplitter(Qt.Vertical)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["类型", "代码", "名称", "评分", "现价", "备注"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        enable_sort(self.table, 3, True)
        split.addWidget(self.table)

        patrol_box = QWidget()
        pl = QVBoxLayout(patrol_box)
        pl.setContentsMargins(0, 2, 0, 0)
        patrol_head = QHBoxLayout()
        self.patrol_status = QLabel("🩺 巡诊记录（点击刷新巡诊计算）")
        self.patrol_status.setStyleSheet("color:#444; font-weight:bold;")
        patrol_head.addWidget(self.patrol_status, 1)
        self.btn_patrol = QPushButton("刷新巡诊")
        self.btn_patrol.clicked.connect(self.refresh_patrol)
        patrol_head.addWidget(self.btn_patrol)
        pl.addLayout(patrol_head)
        self.patrol_table = QTableWidget(0, 12)
        self.patrol_table.setHorizontalHeaderLabels(
            ["选股日", "类型", "代码", "名称", "入选价", "D+1最高%", "D+2最高%",
             "D+3最高%", "D+4最高%", "D+5最高%", "D+5收盘%", "判定"])
        self.patrol_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        enable_sort(self.patrol_table, 0, True)
        pl.addWidget(self.patrol_table)
        split.addWidget(patrol_box)

        self.log = QPlainTextEdit()
        f = QFont("Consolas")
        f.setPointSize(9)
        self.log.setFont(f)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(_LOG_KEEP)
        split.addWidget(self.log)
        split.setSizes([240, 230, 160])
        lay.addWidget(split, 1)

        self._check_env()

    def showEvent(self, ev):
        super().showEvent(ev)
        # 2026-12-27：切页先让界面绘制完成再读盘（避免「持仓→股池」卡顿），并节流 3s
        now = time.time()
        if now - getattr(self, "_last_show_load", 0.0) < 3.0:
            return
        self._last_show_load = now
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(0, self._show_load)
        # 2026-12-23：进入即显示现价 + 巡诊数据（本地读取，无需点按钮）

    def _show_load(self):
        self.load_result("")
        self.refresh_patrol()

    # ────────────────────────── 环境 ──────────────────────────
    def _check_env(self):
        self.st_dir = py_runner.smalltools_dir()
        self.py = py_runner.python_exe()
        if not self.st_dir:
            self.status.setText("未找到 smalltools 目录（exe 需与仓库同级部署）")
            self.run_btn.setEnabled(False)
        elif not self.py:
            self.status.setText("未找到 python 解释器（exe 模式需要一个 python 在 PATH 里）")
            self.run_btn.setEnabled(False)
        else:
            self.status.setText("就绪")
        self._load_saved_log()
        self.load_result("")
        # 2026-12-22 用户口径：exe 不自动刷新/不自动计算；巡诊由按钮手动触发。

    # ────────────────────────── 日志持久化 ──────────────────────────
    def _log_append(self, line):
        self.log.appendPlainText(line)
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        try:
            if self._log_file:
                os.makedirs(os.path.dirname(self._log_file), exist_ok=True)
                # 超过上限时前移截断（保留最近 _LOG_KEEP 行）
                lines = []
                if os.path.isfile(self._log_file):
                    with open(self._log_file, encoding="utf-8", errors="replace") as f:
                        lines = f.read().splitlines()[-_LOG_KEEP:]
                lines.append(line)
                with open(self._log_file, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines[-_LOG_KEEP:]) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _load_saved_log(self):
        try:
            if self._log_file and os.path.isfile(self._log_file):
                with open(self._log_file, encoding="utf-8", errors="replace") as f:
                    txt = "\n".join(f.read().splitlines()[-_LOG_KEEP:])
                if txt.strip():
                    self.log.setPlainText(txt)
                    self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        except Exception:  # noqa: BLE001
            pass

    def clear_log(self):
        self.log.clear()
        try:
            if self._log_file:
                os.makedirs(os.path.dirname(self._log_file), exist_ok=True)
                with open(self._log_file, "w", encoding="utf-8") as f:
                    f.write("")
        except Exception:  # noqa: BLE001
            pass

    # ────────────────────────── 执行 ──────────────────────────
    def start(self):
        script = os.path.join(self.st_dir or "", "workbench/quad_refresh.py")
        if not self.st_dir or not os.path.isfile(script):
            self.status.setText("找不到引擎脚本: %s" % script)
            return
        if self.proc is not None and self.proc.state() != QProcess.NotRunning:
            self.status.setText("上一轮仍在运行")
            return
        args = [script, "--types", ",".join(_TYPES)]
        self._log_append("$ %s %s" % (self.py, " ".join(args)))
        self.status.setText("⏳ 选股运行中…")
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(self.st_dir)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        penv = QProcessEnvironment.systemEnvironment()
        for k, v in py_runner.make_env().items():
            penv.insert(k, v)
        self.proc.setProcessEnvironment(penv)
        # Windows：禁止子进程弹控制台/PowerShell 黑窗口
        if sys.platform == "win32":
            try:
                def _no_window(proc_args):
                    si = proc_args.startupInfo()
                    si.dwFlags |= 0x00000001  # STARTF_USESHOWWINDOW
                    si.wShowWindow = 0        # SW_HIDE
                    proc_args.setStartupInfo(si)
                self.proc.setCreateProcessArgumentsModifier(_no_window)
            except Exception:  # noqa: BLE001
                pass
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_done)

        def _on_proc_error(e):
            try:
                self.status.setText("QProcess 错误: %s" % e)
                self._log_append("✗ QProcess 错误: %s（解释器=%s）" % (e, self.py))
            except RuntimeError:
                pass
        self.proc.errorOccurred.connect(_on_proc_error)
        self.proc.start(self.py, args)
        self.run_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

    def stop(self):
        if self.proc is not None and self.proc.state() != QProcess.NotRunning:
            self.proc.kill()
            self._log_append("… 已停止")
            self.status.setText("已停止")

    def _on_out(self):
        if self.proc is None:
            return
        raw = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self._log_append(line.rstrip())

    def _on_done(self, code, _status):
        self.run_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status.setText("执行结束（exit=%s）" % code)
        self.load_result("")
        self.refresh_patrol()

    # ────────────────────────── 选股结果（保留上次） ──────────────────────────
    def load_result(self, _x=""):
        d = self._data_dir
        if not d:
            return
        folder = os.path.join(d, "quad_refresh")
        if not os.path.isdir(folder):
            return
        files = sorted((f for f in os.listdir(folder) if f.endswith(".json")), reverse=True)
        if not files:
            return
        path = os.path.join(folder, files[0])
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as e:  # noqa: BLE001
            self.status.setText("读结果失败: %r" % (e,))
            return
        rows = []
        codes = []
        for t, picks in (obj.get("types") or {}).items():
            if self.period_filter != "全部" and t != self.period_filter:
                continue
            for p in picks or []:
                codes.append(str(p.get("code") or ""))
                rows.append((t, p.get("code") or "", resolve_name(p.get("code"), fallback=p.get("name")),
                             p.get("score"), p.get("price"), p.get("reason") or ""))
        # 2026-12-29：现价优先 QMT 实时快照，连不上回落腾讯；同时把各周期选股信号
        # 落 paper 巡诊台账（不再写入 PC 账户），供「模拟盘 → 巡诊」按周期追踪。
        rt = {}
        if codes:
            try:
                from t import paper_data_source as PDS
                rt, _src = PDS.preferred_quotes(codes)
            except Exception:  # noqa: BLE001
                rt = {}
        rt6 = {str(k)[-6:]: v for k, v in rt.items() if not str(k).startswith("_")}
        try:
            from ui import auto_jobs as _AJ
            _AJ.record_paper_pick_signals(rows, obj.get("asof") or "", rt6)
        except Exception:  # noqa: BLE001
            pass
        _done = begin_fill(self.table)
        self.table.setRowCount(0)
        for r in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            q = rt6.get(str(r[1])[-6:]) or {}
            px = float(q.get("price") or 0)
            vals = [r[0], r[1], r[2], r[3],
                    ("%.3f" % px) if px > 0 else "⚠无实时价", r[5]]
            for c, v in enumerate(vals):
                it = NumItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if c == 0:
                    it.setForeground(QColor("#1565C0"))
                if c == 4 and px <= 0:
                    it.setForeground(QColor("#FF5252"))
                self.table.setItem(i, c, it)
        _done()
        autosize_columns(self.table, min_w=80, max_w=420)
        self._last_asof = obj.get("asof") or ""
        if self.proc is None or self.proc.state() == QProcess.NotRunning:
            self.status.setText("上次结果 %s · 大盘 %s · %d 条"
                                % (self._last_asof, obj.get("state"), len(rows)))

    # ────────────────────────── 巡诊记录 ──────────────────────────
    def refresh_patrol(self):
        if not self._data_dir:
            return
        if self._patrol_worker is not None and self._patrol_worker.isRunning():
            return
        folder = os.path.join(self._data_dir, "quad_refresh")
        self._patrol_worker = _PatrolWorker(folder, self)
        self._patrol_worker.done.connect(self._on_patrol_done)
        self._patrol_worker.start()

    def _set_period_filter(self, key):
        self.period_filter = key
        self.load_result()
        if self._patrol_payload is not None:
            self._render_patrol(self._patrol_payload)

    def _on_patrol_done(self, payload):
        self._patrol_payload = payload
        self._render_patrol(payload)

    def _render_patrol(self, payload):
        try:
            rows, s = payload
        except Exception:  # noqa: BLE001
            return
        if self.period_filter != "全部":
            rows = [r for r in rows if len(r) > 1 and r[1] == self.period_filter]
            s = {"n": len(rows), "strong": 0, "flat": 0, "weak": 0, "watch": 0,
                 "hi_sum": 0.0, "hi_n": 0, "c5_sum": 0.0, "c5_n": 0}
            for r in rows:
                v = str(r[11])
                if "走强" in v:
                    s["strong"] += 1
                elif "走弱" in v:
                    s["weak"] += 1
                elif "持平" in v:
                    s["flat"] += 1
                else:
                    s["watch"] += 1
                try:
                    s["hi_sum"] += float(str(r[9]).replace("%", "").replace("+", ""))
                    s["hi_n"] += 1
                except Exception:
                    pass
                try:
                    s["c5_sum"] += float(str(r[10]).replace("%", "").replace("+", ""))
                    s["c5_n"] += 1
                except Exception:
                    pass
        _done = begin_fill(self.patrol_table)
        self.patrol_table.setRowCount(0)
        for r in rows:
            i = self.patrol_table.rowCount()
            self.patrol_table.insertRow(i)
            for c, v in enumerate(r):
                it = NumItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if c == 11:
                    if "走强" in str(v):
                        it.setForeground(QColor("#C62828"))
                    elif "走弱" in str(v):
                        it.setForeground(QColor("#1B7A3D"))
                elif c in (5, 6, 7, 8, 9, 10):
                    try:
                        x = float(str(v).replace("%", "").replace("+", ""))
                        it.setForeground(QColor("#C62828" if x > 0 else ("#1B7A3D" if x < 0 else "#333")))
                    except Exception:  # noqa: BLE001
                        pass
                self.patrol_table.setItem(i, c, it)
        hi_avg = ("%+.2f%%" % (s["hi_sum"] / s["hi_n"])) if s.get("hi_n") else "—"
        c5_avg = ("%+.2f%%" % (s["c5_sum"] / s["c5_n"])) if s.get("c5_n") else "—"
        txt = ("🩺 巡诊记录 · %d 笔：走强 %d / 持平 %d / 走弱 %d / 观察中 %d ｜ D+5最高均 %s ｜ D+5收盘均 %s"
               % (s.get("n", 0), s.get("strong", 0), s.get("flat", 0), s.get("weak", 0),
                  s.get("watch", 0), hi_avg, c5_avg))
        if s.get("error"):
            txt += " ｜ " + s["error"]
        autosize_columns(self.patrol_table, min_w=76, max_w=360)
        self.patrol_status.setText(txt)


def open_order_param_dialog(parent=None):
    """工作台 → 选股 的「⚙ 下单参数」单一来源弹窗（2026-12-27）。

    职责边界：
      · 工作台→选股：打开哪些周期、每单股数、每轮/全天上限、ETF/股票日限（选股生成层）；
      · 自动交易→⚙自动选股配置：执行开关、执行通道、运行控制、日亏损熔断（执行层）；
      · 账户管理→持仓右键：单票条件单 / 做T参数（单票执行层）。
    写入同一份 data/qmt_bridge/auto_orders_config.json，后台 auto_orders 即时读取。
    """
    from ui.gui.auto_trade_tab import load_auto_orders_cfg, save_auto_orders_cfg
    import sys as _sys
    _small = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'smalltools'))
    if _small not in _sys.path:
        _sys.path.insert(0, _small)
    from util import order_params as OP
    cfg = load_auto_orders_cfg()
    sys_p, usr_p, eff = OP.system(), OP.user(), OP.effective()
    dlg = QDialog(parent)
    dlg.setWindowTitle("选股下单参数（系统参数 / 用户参数）")
    dlg.setMinimumWidth(440)
    lay = QVBoxLayout(dlg)

    def _spin(lo, hi, val, step=1, suffix="", special=None):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setValue(val)
        if suffix:
            s.setSuffix(suffix)
        if special:
            s.setSpecialValueText(special)
        return s

    # ① 系统参数（回测最优，只读）
    sg = QGroupBox("系统参数（回测给出，只读）")
    sl = QVBoxLayout(sg)
    sys_txt = ("全天上限 %s只 ｜ 单价≥%s元→%s股 / <%s元→%s股 ｜ 短线持有≤%s交易日(不做T不格局) ｜ 多源=%s\n来源：%s"
               % (sys_p["daily_max_orders"], sys_p["lot_price_threshold"], sys_p["lot_above"],
                  sys_p["lot_price_threshold"], sys_p["lot_below"], sys_p["short_max_hold_days"],
                  sys_p["multi_source_mode"], cfg.get("system_params", {}).get("source") or "回测默认"))
    sys_lbl = QLabel(sys_txt)
    sys_lbl.setWordWrap(True)
    sys_lbl.setStyleSheet("color:#90A4AE; font-size:13px;")
    sl.addWidget(sys_lbl)
    lay.addWidget(sg)

    # ② 用户参数（可编辑覆盖；1~2 手保证盈利覆盖费税与资金成本）
    ug = QGroupBox("用户参数（可修改，立即生效）")
    form = QFormLayout(ug)
    qty = _spin(0, 500000, int(float(cfg.get("qty") or 0)), 100, " 股", "按风险预算")
    max_o = _spin(1, 20, max(1, int(cfg.get("max_orders") or 2)), 1, " 只")
    etf = _spin(0, 5, max(0, int(cfg.get("daily_max_etf_orders", 1))), 1, " 只", "不限")
    stock = _spin(0, 5, max(0, int(cfg.get("daily_max_stock_orders", 1))), 1, " 只", "不限")
    daily = _spin(0, 50, int(eff.get("daily_max_orders", 3)), 1, " 只", "不限")
    by_price = QCheckBox("按单价分档股数（1~2手覆盖手续费/税费/资金成本）")
    by_price.setChecked(bool(eff.get("lot_by_price", True)))
    price_th = QDoubleSpinBox(); price_th.setRange(1, 10000); price_th.setDecimals(2)
    price_th.setValue(float(eff.get("lot_price_threshold", 20) or 20)); price_th.setSuffix(" 元")
    lot_lo = _spin(100, 100000, int(eff.get("lot_below", 200)), 100, " 股")
    lot_hi = _spin(100, 100000, int(eff.get("lot_above", 100)), 100, " 股")
    hold_days = _spin(1, 60, int(eff.get("short_max_hold_days", 5)), 1, " 交易日")
    no_t = QCheckBox("超短线不做T、不格局（5日内寻高点卖出）")
    no_t.setChecked(bool(eff.get("short_no_t", True)))
    src_mode = QComboBox()
    src_mode.addItems(["union（并集，保短线WBO+共振）", "input（中长线/基金替换输入）", "off（关闭多源）"])
    src_mode.setCurrentIndex({"union": 0, "input": 1, "off": 2}.get(
        str(eff.get("multi_source_mode") or "union").lower(), 0))
    reset_sys = QCheckBox("恢复系统默认（清空全部用户覆盖）")
    form.addRow("每单股数", qty)
    form.addRow("每轮上限", max_o)
    form.addRow("全天上限", daily)
    form.addRow("ETF 日限", etf)
    form.addRow("股票日限", stock)
    form.addRow(by_price)
    form.addRow("分档价格线", price_th)
    form.addRow("低于价格线", lot_lo)
    form.addRow("高于价格线", lot_hi)
    form.addRow("短线持有上限", hold_days)
    form.addRow(no_t)
    form.addRow("多源输入模式", src_mode)
    form.addRow(reset_sys)
    lay.addWidget(ug)

    note = QLabel("入口：工作台→选股「⚙ 下单参数」/ 自动交易→任务管理「⚙ 自动选股配置」。"
                  "短线固定由 WBO+信号共振+公共指标pipeline 生成，不并入雷达/抄底；"
                  "多源仅作用中长线（高息按周期）与基金（ETF）。周期开关在 QMT 栏。")
    note.setWordWrap(True)
    note.setStyleSheet("color:#8A8F98;")
    lay.addWidget(note)
    btns = QHBoxLayout()
    btns.addStretch(1)
    ok = QPushButton("💾 保存")
    ok.clicked.connect(dlg.accept)
    cancel = QPushButton("取消")
    cancel.clicked.connect(dlg.reject)
    btns.addWidget(cancel)
    btns.addWidget(ok)
    lay.addLayout(btns)
    if dlg.exec_() != QDialog.Accepted:
        return False
    updates = {
        "max_orders": max_o.value(),
        "daily_max_etf_orders": etf.value(),
        "daily_max_stock_orders": stock.value(),
    }
    if qty.value() > 0:
        updates["qty"] = max(100, (qty.value() // 100) * 100)
    if reset_sys.isChecked():
        OP.save_user(reset=True)
    else:
        OP.save_user({
            "daily_max_orders": daily.value(),
            "lot_by_price": bool(by_price.isChecked()),
            "lot_price_threshold": float(price_th.value()),
            "lot_below": max(100, (lot_lo.value() // 100) * 100),
            "lot_above": max(100, (lot_hi.value() // 100) * 100),
            "short_max_hold_days": int(hold_days.value()),
            "short_no_t": bool(no_t.isChecked()),
            "multi_source_mode": ("union", "input", "off")[src_mode.currentIndex()],
        })
    save_auto_orders_cfg(updates)
    # 同步「任务管理 → 自动选股配置」里的四周期勾选（同一份配置，避免两处显示不一致）
    try:
        w = parent
        while w is not None:
            if hasattr(w, "_refresh_auto_orders_cfg"):
                w._refresh_auto_orders_cfg(force=True)
                break
            w = w.parent()
    except Exception:  # noqa: BLE001
        pass
    return True
