# -*- coding: utf-8 -*-
"""QMT 全景监控 Tab（2026-11-28）。

把此前要靠命令行/翻日志才能看到的信息集中到 exe：
  · 数据源 DATA_SOURCE 档位 / QMT 策略版本 banner / 日志心跳
  · QMT 策略关键工作日志（KLINE_EXPORT/QMT_HIST/SUBMIT/PASSORDER/DEAL...）
  · 全历史导出进度 qmt_kline_store.json（导出只数/日期范围）
  · 桥接文件新鲜度 + 心跳状态
  · 模拟盘对账（已报未成交 / 已成交）
  · 一键操作：请求全历史 / 查状态 / 台账桥接到 PC 银泰账户

数据全部来自 smalltools/qmt/qmt_status.py（与 CLI 单一事实源），不另写取数逻辑。
"""
import importlib.util
import io
import json
import os
import sys
import time

from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QTimer, QThread, pyqtSignal, Qt
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGroupBox, QHBoxLayout,
                             QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

# ── 委托单前向巡诊（2026-12-09）：D+1~D+5 最高盈利 / 1分钟维持 / 盈亏比 ──
_KL_CACHE = {"key": None, "store": None, "ts": 0.0}


def _load_kl_store():
    p = os.path.join(_REPO, 'data', 'kline_store.json')
    key = (os.path.getmtime(p), os.path.getsize(p)) if os.path.isfile(p) else None
    now = time.time()
    # 2026-12-11：保鲜线程每次回写都会改 mtime，但内容未变；10 分钟内复用缓存，
    # 避免 15s 自动刷新反复触发 395MB JSON 解析把 UI 抢死。
    if _KL_CACHE['key'] == key or (now - float(_KL_CACHE['ts'] or 0) < 600 and _KL_CACHE['store']):
        return _KL_CACHE['store'] or {}
    try:
        from kline.kline_store import load_store  # noqa: E402
        _KL_CACHE['store'] = load_store()
    except Exception:  # noqa: BLE001
        _KL_CACHE['store'] = {}
    _KL_CACHE['key'] = key
    _KL_CACHE['ts'] = time.time()
    return _KL_CACHE['store'] or {}


def _minute_confirm(code, day, target):
    """最高价能否维持 1 分钟：分钟收盘连续 2 根 >= 最高价×0.995。"""
    p = os.path.join(_REPO, 'data', 'minute_history', str(day).replace('-', '') + '.json')
    if not os.path.isfile(p):
        return '无分钟数据'
    try:
        with open(p, encoding='utf-8') as f:
            bars = ((json.load(f) or {}).get('bars') or {}).get(code) or []
    except Exception:  # noqa: BLE001
        return '无分钟数据'
    if not bars:
        return '无分钟数据'
    floor = float(target or 0) * 0.995
    streak = 0
    for b in bars:
        try:
            streak = streak + 1 if float(b.get('c') or 0) >= floor else 0
        except Exception:  # noqa: BLE001
            streak = 0
        if streak >= 2:
            return '是'
    return '否'


def _forward_stats(code, price, entry_time, extended=False):
    if not code or not price or price <= 0:
        return ['—'] * (6 if extended else 4)
    try:
        bars = (_load_kl_store().get(code) or {}).get('snaps') or []
        day = str(entry_time or '')[:10]
        idx = -1
        for i, b in enumerate(bars):
            if str(b.get('date') or '') < day:
                idx = i
        fut = bars[idx + 1: idx + 6]
        if not fut:
            return ['—'] * 4
        d1 = (float(fut[0].get('high') or 0) / price - 1) * 100
        best = max(fut, key=lambda b: float(b.get('high') or 0))
        hi = float(best.get('high') or 0)
        lo = min(float(b.get('low') or 0) for b in fut)
        d5 = (hi / price - 1) * 100
        loss = (lo / price - 1) * 100
        ratio = d5 / abs(loss) if loss < 0 else (99.99 if d5 > 0 else 0)
        out = ['%+.2f%%' % d1, '%+.2f%%' % d5,
               _minute_confirm(code, best.get('date'), hi), '%.2f' % ratio]
        if extended:
            close5 = float(fut[-1].get('close') or 0)
            out += ['%+.2f%%' % ((close5 / price - 1) * 100) if close5 else '—',
                    '%+.2f%%' % loss]
        return out
    except Exception:  # noqa: BLE001
        return ['—'] * (6 if extended else 4)


def _norm_kl_code(code):
    s = str(code or '').strip().lower()
    digits = ''.join(ch for ch in s if ch.isdigit())
    if len(digits) == 6:
        return ('sh' if digits[0] in '659' else 'bj' if digits[0] == '8' else 'sz') + digits
    return s


def _patrol_rows():
    """历史委托巡诊：读 orders_history.jsonl，逐笔算 D+1~D+5 最高/收盘/回撤/盈亏比。"""
    p = os.path.join(_REPO, 'data', 'qmt_bridge', 'orders_history.jsonl')
    if not os.path.isfile(p):
        return []
    out = []
    try:
        with open(p, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                raw = o.get('qmt_code') or o.get('secid') or o.get('code') or o.get('id') or ''
                code = _norm_kl_code(raw)
                px = float(o.get('price') or 0)
                when = str(o.get('ts') or o.get('archived_at') or '')[:19]
                stats = _forward_stats(code, px, when, extended=True)
                tag = str(o.get('tag') or o.get('id') or '')
                subject = ('可转债T+0' if tag.startswith('CB|') else
                           '远程命令' if 'FORCE' in tag else
                           '做T' if 'T_' in tag or '做T' in tag else '选股')
                out.append([when[:10], code[-6:], o.get('name') or code[-6:],
                            subject, ('%.3f' % px) if px else '—'] + stats)
    except Exception:  # noqa: BLE001
        return out
    return out


def _find_repo():
    """定位真实仓库根（frozen exe 时 __file__ 指向打包目录，必须多候选）。"""
    cands = [os.environ.get('STOCKANALYSIS_ROOT', '')]
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [os.path.normpath(os.path.join(here, '..', '..', '..')),
              os.path.dirname(os.path.abspath(sys.executable)),
              r'E:\Android\StockAnalysis', r'D:\StockAnalysis']
    for root in cands:
        if root and os.path.isfile(os.path.join(root, 'core', 'qmt', 'WBO.py')):
            return root
    # 找不到时退回源码推导路径（至少不崩）
    return os.path.normpath(os.path.join(here, '..', '..', '..'))


_REPO = _find_repo()
_SMALL = os.path.join(_REPO, 'smalltools')
_QMT = os.path.join(_SMALL, 'qmt')
WBO_PATH = os.path.join(_REPO, 'core', 'qmt', 'WBO.py')
# 2026-11-28：worker 线程里 import _qmt_status/_qmt_sim_audit 依赖 smalltools 在 sys.path，
# 必须在模块加载时就准备好（不能等 worker.run() 里才加，否则子线程首次 import 竞态失败）。
if os.path.isdir(_SMALL) and _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)
if os.path.isdir(_QMT) and _QMT not in sys.path:
    sys.path.insert(0, _QMT)


def _load_status():
    if _SMALL not in sys.path:
        sys.path.insert(0, _SMALL)
    if _QMT not in sys.path:
        sys.path.insert(0, _QMT)
    from qmt import qmt_status as QS 
    return QS


def _fmt_money(v):
    try:
        v = float(v)
    except Exception:  # noqa: BLE001
        return '—'
    if abs(v) >= 10000:
        return '%.2f万' % (v / 10000.0)
    return '%.2f' % v


def _load_auto_orders():
    """冻结 exe 里 `from live import auto_orders` 偶发解析失败时的直接文件兜底。"""
    try:
        from live import auto_orders as AO  # noqa: E402
        return AO
    except Exception:
        p = os.path.join(_REPO, "smalltools", "live", "auto_orders.py")
        if not os.path.isfile(p):
            raise ImportError("找不到 smalltools/live/auto_orders.py: %s" % p)
        spec = importlib.util.spec_from_file_location("sa_auto_orders_fallback", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


class _QmtWorker(QThread):
    """后台取数：collect / request_history / bridge_sim，避免主线程加载大JSON+COS网络假死。"""
    done = pyqtSignal(str, object)   # action, result

    def __init__(self, action, parent=None):
        super().__init__(parent)
        self.action = action

    def run(self):
        try:
            if self.action == 'refresh':
                QS = _load_status()
                d = QS.collect()
                d['_forward'] = {
                    o.get('code'): _forward_stats(o.get('code'), o.get('price'), o.get('time'))
                    for o in (d.get('orders') or {}).get('rows') or []
                }
                d['_patrol'] = _patrol_rows()
                self.done.emit('refresh', d)
            elif self.action == 'request':
                from qmt import qmt_history_sync as QH 
                QH.request(all_=True)
                self.done.emit('request', True)
            elif self.action == 'bridge':
                from qmt import qmt_sim_to_view as BR 
                self.done.emit('bridge', BR.bridge(dry=False, push=True))
            elif self.action == 'orders_preview':
                # 2026-12-01：按今日候选预览 QMT 订单（不写盘、不下单）
                AO = _load_auto_orders()
                self.done.emit('orders_preview', AO.generate(dry=True, return_orders=True))
            elif self.action == 'orders_write':
                AO = _load_auto_orders()
                self.done.emit('orders_write', AO.generate())
        except Exception as e:
            self.done.emit('error', str(e))


class QmtMonitorTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self.refresh)
        self._worker = None
        self._init_ui()
        QTimer.singleShot(1800, self.refresh)

    def showEvent(self, e):
        super().showEvent(e)
        # 只在页面可见时 15s 自动刷新，避免隐藏页抢 GIL/IO 拖慢页面切换。
        if getattr(self, "auto_chk", None) and self.auto_chk.isChecked():
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _init_ui(self):
        lay = QVBoxLayout(self)

        tip = QLabel(
            "QMT 全景监控（与命令行 `qmt/qmt_status.py` 共用一个事实源）\n"
            "· 数据源 DATA_SOURCE=QMT 走 QMT 全历史；OFFLINE/AUTO 走本地 kline_store（回测例外）\n"
            "· QMT 策略 print 输出在 XtClient_FormulaOutput_YYYYMMDD.log（非 Formula.log）\n"
            "· 「全历史导出」由 QMT 每轮拉 50 只写 qmt_kline_store.json（断点续传），勾选自动刷新可盯进度")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa0a6;")
        lay.addWidget(tip)

        ctl = QHBoxLayout()
        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.clicked.connect(lambda: self.refresh(manual=True))
        ctl.addWidget(self.refresh_btn)
        b_clear = QPushButton("🧹 清空委托/回执")
        b_clear.setToolTip("只清 UI，或连本地 orders.json/fills.json 一起清")
        b_clear.clicked.connect(self.clear_records)
        ctl.addWidget(b_clear)
        self.auto_chk = QCheckBox("自动刷新(15s)")
        self.auto_chk.toggled.connect(self._on_auto)
        ctl.addWidget(self.auto_chk)
        ctl.addStretch()
        b_prev = QPushButton("📝 预览订单")
        b_prev.setToolTip("按今日候选生成 QMT 订单清单（只预览，不写盘不下单）")
        b_prev.clicked.connect(lambda: self._start_action('orders_preview'))
        ctl.addWidget(b_prev)
        b_write = QPushButton("✅ 写入订单")
        b_write.setToolTip("写入 orders.json 交给 QMT 执行（仅交易日 09:25~15:05 放行）")
        b_write.clicked.connect(lambda: self._start_action('orders_write'))
        ctl.addWidget(b_write)
        b_req = QPushButton("📥 请求全历史")
        b_req.setToolTip("生成 830 只 QMT 全历史请求（status=pending）")
        b_req.clicked.connect(self.request_history)
        ctl.addWidget(b_req)
        b_bridge = QPushButton("🔗 台账→PC银泰")
        b_bridge.setToolTip("把 sim_positions.json 模拟成交桥接到 PC qmt_live 账户 + 推 APK")
        b_bridge.clicked.connect(self.bridge_sim)
        ctl.addWidget(b_bridge)
        lay.addLayout(ctl)

        # 2026-12-01 用户口径：QMT 持仓/委托/成交直接上 exe UI（不再用命令行自查）。
        #   布局改为 Tab：①持仓（默认）②概览 ③WBO.py 源码。
        self.tabs = QTabWidget()

        # 2026-12-10 用户口径：不再套一层子 Tab；持仓/委托/成交/执行回执/概览/三份源码全部同级。
        readme = QPlainTextEdit()
        readme.setReadOnly(True)
        readme.setPlainText(
            "QMT 全景监控 使用说明\n"
            "==================\n"
            "数据源：smalltools/qmt/qmt_status.py（与命令行 qmt_status 同一事实源）；QMT 策略 print 在 XtClient_FormulaOutput_*.log。\n\n"
            "📦 持仓：QMT 真实账户 + 模拟台账合并，成本/现价/浮盈/今日涨跌。现价取腾讯实时，取不到回落 K 线末收。\n"
            "📋 委托：orders.json 未消费/已消费指令，含 D+1~D+5 巡诊列；点「写入订单」才真的写盘（交易时段闸）。\n"
            "✅ 成交：只列 DEAL 真成交；模拟盘通常为空是正常的。\n"
            "🧾 执行回执：SENT/BLOCKED/EXPIRED/CANCEL_FAILED 等执行状态，含股票名称与执行主体（选股/做T/远程命令/可转债T+0）。\n"
            "📈 巡诊：读 orders_history.jsonl（跨日归档，不再丢历史），逐笔算 D+1~D+5 最高/收盘、1分钟确认、盈亏比、最大回撤。\n"
            "📊 概览：数据档位、QMT 存活、PC 授权心跳、桥接文件新鲜度、关键日志。\n\n"
            "重要区分：\n"
            "· QMT 策略在运行 ≠ PC 授权心跳新鲜。心跳由持仓守护每 ≤25s 续期；停守护会导致新单 BLOCKED。\n"
            "· 「🧹 清空委托/回执」可选只清界面，或备份到 tmp/qmt_clear_<时间>/ 后连 orders.json/fills.json 一起清。\n"
            "· 「🔄 刷新」点击后立即重取持仓/委托/成交；首次巡诊会加载 K 线缓存，可能十几秒。\n\n"
            "策略源码复制已移到「自动交易 → 交易与运维」首屏，不在本页重复。")
        readme.setStyleSheet("background:#121A24; color:#CFD8E3; font-family:Consolas; font-size:11px;")
        self.tabs.addTab(readme, "📖 README")
        self.pos_summary = QLabel("持仓：—")
        self.pos_summary.setStyleSheet(
            "background:#1e2530;color:#d7dee8;border-radius:5px;padding:6px;")
        lay.addWidget(self.pos_summary)
        self.pos_tbl = self._mk_table(
            ["证券代码", "股票名称", "持仓", "可用", "成本", "现价", "市值",
             "浮动盈亏", "盈亏%", "今日涨跌", "来源"])
        self.ord_tbl = self._mk_table(
            ["委托时间", "证券代码", "股票名称", "买卖", "委托价", "委托量",
             "已成交", "委托金额", "状态", "标记", "备注",
             "D+1最高%", "D+5最高%", "1分钟确认", "盈亏比"])
        self.fill_tbl = self._mk_table(
            ["成交时间", "证券代码", "股票名称", "方向", "成交价", "数量", "执行主体"])
        self.receipt_tbl = self._mk_table(
            ["时间", "证券代码", "股票名称", "状态", "方向", "价格", "数量", "原因", "执行主体"])
        self.patrol_tbl = self._mk_table(
            ["委托日", "代码", "股票名称", "执行主体", "买入价",
             "D+1最高%", "D+5最高%", "1分钟确认", "盈亏比", "D+5收盘%", "最大回撤%"])
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.pos_tbl, "📦 持仓")
        self.tabs.addTab(self.ord_tbl, "📋 委托")
        self.tabs.addTab(self.fill_tbl, "✅ 成交")
        self.tabs.addTab(self.receipt_tbl, "🧾 执行回执")
        self.tabs.addTab(self.patrol_tbl, "📈 巡诊")

        # ── Tab2：概览（状态文本 + 桥接文件 + 关键日志）──
        ov = QWidget()
        ol = QVBoxLayout(ov)
        ol.setContentsMargins(6, 6, 6, 6)

        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setMaximumBlockCount(120)
        self.info.setStyleSheet("background:#121A24; color:#CFD8E3; font-family:Consolas; font-size:11px;")
        ol.addWidget(self.info, 1)

        # 桥接文件表
        box = QGroupBox("📁 桥接文件新鲜度")
        bl = QVBoxLayout(box)
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["文件", "大小", "更新时间", "距今(分)"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        bl.addWidget(self.tbl)
        ol.addWidget(box, 1)

        # 关键日志
        logbox = QGroupBox("📝 QMT 关键工作日志（QMT_HIST/SUBMIT/PASSORDER/DEAL/BLOCKED）")
        ll = QVBoxLayout(logbox)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setStyleSheet("background:#0E1116; color:#FFB74D; font-family:Consolas; font-size:11px;")
        ll.addWidget(self.log, 1)
        ol.addWidget(logbox, 1)
        self.tabs.addTab(ov, "📊 概览")

        lay.addWidget(self.tabs, 1)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#9aa0a6;")
        lay.addWidget(self.status)

    def _mk_table(self, headers):
        """QMT 终端风格表：只读、整行选中、按内容自适应列宽。"""
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setAlternatingRowColors(True)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(headers) - 1, QHeaderView.Stretch)
        return t

    def _fill_table(self, table, rows, color_of=None):
        table.setRowCount(0)
        for r in rows:
            i = table.rowCount()
            table.insertRow(i)
            for j, v in enumerate(r):
                it = QTableWidgetItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if color_of:
                    c = color_of(j, v, r)
                    if c:
                        it.setForeground(QBrush(QColor(c)))
                table.setItem(i, j, it)

    def _source_tab(self, name, label):
        box = QGroupBox("📄 %s（core/qmt/%s · 可编辑后复制进 QMT 编辑器）" % (name, name))
        wl = QVBoxLayout(box)
        wrow = QHBoxLayout()
        wrow.addWidget(QLabel("文件："))
        path = os.path.join(_REPO, "core", "qmt", name)
        lab = QLabel(path)
        lab.setStyleSheet("color:#9aa0a6;")
        wrow.addWidget(lab, 1)
        edit = QPlainTextEdit()
        edit.setStyleSheet(
            "background:#0E1116; color:#CFD8E3; font-family:Consolas; font-size:11px;")
        for text, slot, tip_ in (
                ("📂 打开", lambda: self._src_open(name, edit), "从磁盘重新加载"),
                ("📋 复制全部", lambda: self._src_copy(edit), "复制源码到剪贴板"),
                ("💾 保存", lambda: self._src_save(name, edit), "保存到 core/qmt 明文源"),
                ("💾 另存为", lambda: self._src_saveas(edit), "另存到指定路径")):
            b = QPushButton(text)
            b.setToolTip(tip_)
            b.clicked.connect(slot)
            wrow.addWidget(b)
        wl.addLayout(wrow)
        wl.addWidget(edit, 2)
        self._src_edits[name] = edit
        self.tabs.addTab(box, label)
        self._src_open(name, edit)
        return edit

    def _src_open(self, name, edit):
        try:
            src = io.open(os.path.join(_REPO, "core", "qmt", name), encoding="utf-8").read()
            edit.setPlainText(src.replace("\r\n", "\n").replace("\r", "\n"))
        except Exception as e:  # noqa: BLE001
            self.status.setText("打开 %s 失败：%s" % (name, e))

    def _src_copy(self, edit):
        QApplication.clipboard().setText(edit.toPlainText())
        self.status.setText("已复制 %d 字符到剪贴板" % len(edit.toPlainText()))

    def _src_save(self, name, edit):
        try:
            path = os.path.join(_REPO, "core", "qmt", name)
            with io.open(path, "w", encoding="utf-8", newline="") as f:
                f.write(edit.toPlainText().replace("\r\n", "\n").replace("\r", "\n"))
            self.status.setText("已保存 %s" % path)
        except Exception as e:  # noqa: BLE001
            self.status.setText("保存 %s 失败：%s" % (name, e))

    def _src_saveas(self, edit):
        path, _ = QFileDialog.getSaveFileName(self, "另存为", "", "Python (*.py)")
        if not path:
            return
        try:
            io.open(path, "w", encoding="utf-8", newline="").write(
                edit.toPlainText().replace("\r\n", "\n").replace("\r", "\n"))
            self.status.setText("已另存为 %s" % path)
        except Exception as e:  # noqa: BLE001
            self.status.setText("另存为失败：%s" % e)

    # 兼容旧入口
    def wbo_open(self):
        self._src_open("WBO.py", self.wbo_edit)

    def wbo_copy(self):
        self._src_copy(self.wbo_edit)

    def wbo_save(self):
        self._src_save("WBO.py", self.wbo_edit)

    def wbo_saveas(self):
        self._src_saveas(self.wbo_edit)

    def _on_auto(self, on):
        if on:
            self._timer.start()
        else:
            self._timer.stop()

    def refresh(self, manual=False):
        if self._worker is not None and self._worker.isRunning():
            self.status.setText("刷新中…（上一轮尚未完成）")
            return
        self.status.setText("正在刷新持仓/委托/成交…")
        if manual:
            QApplication.processEvents()
        self._worker = _QmtWorker('refresh', self)
        self._worker.done.connect(self._on_worker_done)
        self._worker.start()

    def _on_worker_done(self, action, result):
        if action == 'error':
            self.status.setText("操作失败：%s" % result)
            return
        if action == 'request':
            self.status.setText("已生成 830 只全历史请求（status=pending），QMT 下轮开始拉")
            self.refresh()
            return
        if action == 'bridge':
            self.status.setText("已桥接 %d 只模拟持仓到 PC 银泰账户" % len(result or []))
            self.refresh()
            return
        if action == 'orders_preview':
            rows = result if isinstance(result, list) else []
            if not rows:
                QMessageBox.information(
                    self, "预览订单",
                    "当前没有可下单候选。\n\n检查：push_latest.json 是否为今日、"
                    "items.picks.rows 里是否有「短线」票、是否今日已下过同票。")
                return
            lines = ["%s %s  %s %d股 @ %.2f"
                     % (o.get('code'), o.get('name') or '', o.get('side'), o.get('qty'), o.get('price'))
                     for o in rows]
            QMessageBox.information(self, "预览订单（未写盘、未下单）",
                                    "共 %d 笔：\n\n%s" % (len(rows), "\n".join(lines)))
            return
        if action == 'orders_write':
            self.status.setText("已写入 %s 笔订单到 orders.json，QMT 下轮轮询执行" % result)
            self.refresh()
            return
        self._render(result)

    def _render(self, d):
        hb = d['heartbeat']
        hs = d['history']
        sm = d['sim']
        lg = d['log']
        info = (
            "数据源 DATA_SOURCE = %s\n"
            "策略版本 banner = %s\n"
            "日志 %s 更新于 %s (%.1f 分钟前)\n"
            "QMT 存活 %s：%s（age=%ss）\n"
            "PC 授权心跳 live=%s sim=%s account=%s age=%ss\n"
            "全历史导出 status=%s  %d/%d 只  中位 %d 根  %s ~ %s  文件=%s\n"
            "模拟盘 QMT日志 passorder %s 次 / 台账持仓 %s 只\n"
            "关键计数 %s"
        ) % (
            d['data_source'], lg['banner'], lg['file'], lg['last_mtime'], lg['age_min'] or 0,
            (d.get('qmt_alive') or {}).get('source') or '-',
            (d.get('qmt_alive') or {}).get('time') or '-',
            (d.get('qmt_alive') or {}).get('age_sec'),
            hb['live'], hb['sim'], hb['account'], hb['age_sec'],
            hs['req_status'], hs['exported'], hs['req_total'], hs['bars_median'],
            hs['first_date'], hs['last_date'], hs['exists'],
            sm.get('passorder_total'), sm.get('sim_positions'),
            ', '.join('%s=%d' % (k, v) for k, v in sorted(lg['counts'].items())))
        self.info.setPlainText(info)

        files = d['bridge_files']
        self.tbl.setRowCount(len(files))
        for i, (n, f) in enumerate(files.items()):
            cells = [n, '%d B' % f['size'], f['mtime'] or '-',
                     '%.1f' % f['age_min'] if f['age_min'] is not None else '-']
            for j, t in enumerate(cells):
                self.tbl.setItem(i, j, QTableWidgetItem(t))
        self.tbl.resizeColumnsToContents()

        self._fill_table(self.patrol_tbl, d.get('_patrol') or [])
        self.log.setPlainText('\n'.join(lg['recent']) or '（暂无关键日志）')
        self.status.setText("刷新于 %s" % lg['last_mtime'])
        self._render_ledger(d)

    def _render_ledger(self, d):
        """持仓 / 委托 / 成交三表（2026-12-01：列对齐 QMT 交易终端）。"""
        pos = d.get('positions') or []
        od = d.get('orders') or {}
        fl = d.get('fills') or {}
        orows = od.get('rows') or []
        frows = fl.get('rows') or []
        cnt = fl.get('counts') or {}

        tot_mv = sum(p['mkt_val'] for p in pos)
        tot_pnl = sum(p['pnl'] for p in pos)
        tot_cost = sum(p['avg'] * p['qty'] for p in pos)
        pend = sum(1 for o in orows if o.get('status') == '待执行')
        # 2026-12-11：明确区分「没发信号」和「发了但未成交」。
        _today = time.strftime("%Y-%m-%d")
        _today_sent = sum(1 for f in frows
                          if str(f.get('status') or '') == 'SENT'
                          and str(f.get('time') or '')[:10] == _today)
        _today_deal = sum(1 for f in frows
                          if str(f.get('status') or '').startswith('DEAL')
                          and str(f.get('time') or '')[:10] == _today)
        _diag = ""
        if _today_sent and not _today_deal:
            _diag = ("\n🔎 今日诊断：PASSORDER/委托已发出 %d 笔，但 DEAL 成交 0 笔 → "
                     "QMT「成交」页为空是正常的（SENT=已报未成交，不是没发信号）" % _today_sent)
        elif _today_deal:
            _diag = ("\n🔎 今日诊断：已报 %d 笔，成交 %d 笔" % (_today_sent, _today_deal))
        self.pos_summary.setText(
            "持仓 %d 只 ｜ 总市值 %s ｜ 总浮盈 %s（%s） ｜ 委托 %d 笔（待执行 %d）"
            " ｜ 成交回执 %d 条（DEAL %d / SENT %d / BLOCKED %d / EXPIRED %d）"
            % (len(pos), _fmt_money(tot_mv), _fmt_money(tot_pnl),
               ('%+.2f%%' % (tot_pnl / tot_cost * 100)) if tot_cost else '—',
               len(orows), pend, fl.get('n') or 0,
               cnt.get('DEAL', 0), cnt.get('SENT', 0),
               cnt.get('BLOCKED', 0), cnt.get('EXPIRED', 0)) + _diag)

        def _pos_color(j, v, r):
            if j in (7, 8, 9):
                try:
                    f = float(str(v).replace('%', '').replace('+', ''))
                except Exception:  # noqa: BLE001
                    return None
                return '#ff5252' if f > 0 else ('#26a69a' if f < 0 else None)
            return None

        self._fill_table(
            self.pos_tbl,
            [[p['code'], p['name'], p['qty'], p['can_use'],
              '%.3f' % p['avg'], '%.3f' % p['price'], '%.0f' % p['mkt_val'],
              '%+.2f' % p['pnl'], '%+.2f%%' % p['pnl_pct'], '%+.2f%%' % p['chg_pct'],
              p['source']] for p in pos],
            _pos_color)

        def _ord_color(j, v, r):
            if j == 8:
                return '#ffb74d' if v == '待执行' else '#9aa0a6'
            if j == 3:
                return '#ff5252' if v == '买入' else '#26a69a'
            if j == 6:      # 已成交：0 = 委托没成交，标红提醒
                try:
                    return '#ff5252' if float(v) <= 0 else '#26a69a'
                except Exception:  # noqa: BLE001
                    return None
            return None

        # 已成交量按代码从 DEAL 回执汇总（BLOCKED/EXPIRED 不算成交）
        dealt = {}
        for f in frows:
            if str(f.get('status') or '').startswith('DEAL') and f.get('code'):
                dealt[f['code']] = dealt.get(f['code'], 0) + int(f.get('qty') or 0)

        self._fill_table(
            self.ord_tbl,
            [[o['time'], o['code'], o['name'], o['side'], '%.3f' % o['price'],
              o['qty'], dealt.get(o['code'], 0), '%.0f' % o['amount'],
              o['status'], o['tag'], o['reason']]
             + (d.get('_forward') or {}).get(o['code'], ['—'] * 4)
             for o in orows],
            _ord_color)

        deals = [f for f in frows if str(f.get('status') or '').startswith('DEAL')]
        receipts = [f for f in frows if not str(f.get('status') or '').startswith('DEAL')]

        def _deal_color(j, v, r):
            return '#ff5252' if j == 3 and v == 'buy' else (
                '#26a69a' if j == 3 and v == 'sell' else None)

        self._fill_table(
            self.fill_tbl,
            [[f['time'], f['code'] or '—', f.get('name') or '—', f['side'],
              ('%.3f' % f['price']) if f['price'] else '—',
              f['qty'] or '', f.get('source') or '—']
             for f in reversed(deals)],
            _deal_color)

        def _fill_color(j, v, r):
            if j == 3:
                s = str(v)
                if s.startswith('已成交'):
                    return '#26a69a'
                if s in ('已报（待成交）', '提示'):
                    return '#ffb74d'
                if s in ('已拦截', '跨日过期', '下单失败', '异常', '被拒', '撤单失败'):
                    return '#ff5252'
            return None

        self._fill_table(
            self.receipt_tbl,
            [[f['time'], f['code'] or '—', f.get('name') or '—',
              f.get('status_cn') or f['status'], f['side'],
              ('%.3f' % f['price']) if f['price'] else '—',
              f['qty'] or '', f['reason'], f.get('source') or '—']
             for f in reversed(receipts)],
            _fill_color)

    def _start_action(self, action):
        if self._worker is not None and self._worker.isRunning():
            self.status.setText("上一步仍在执行，请稍候")
            return
        self._worker = _QmtWorker(action, self)
        self._worker.done.connect(self._on_worker_done)
        self._worker.start()

    def clear_records(self):
        """清空 UI 或连本地 orders/fills 一起清（2026-12-10 用户口径）。"""
        box = QMessageBox(self)
        box.setWindowTitle("清空委托/回执")
        box.setText("只清空当前界面，还是连本地 orders.json / fills.json 一起清？")
        box.setInformativeText("清本地记录会先备份到 tmp/qmt_clear_<时间>/。")
        b_ui = box.addButton("仅清空界面", QMessageBox.AcceptRole)
        b_all = box.addButton("连本地记录一起清", QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is b_ui:
            for t in (self.pos_tbl, self.ord_tbl, self.fill_tbl, self.receipt_tbl):
                t.setRowCount(0)
            self.status.setText("已清空当前界面（磁盘记录未动）")
            return
        if clicked is not b_all:
            return
        try:
            import shutil
            br = os.path.join(_REPO, "data", "qmt_bridge")
            bak = os.path.join(_REPO, "tmp", "qmt_clear_%s" % time.strftime("%Y%m%d_%H%M%S"))
            os.makedirs(bak, exist_ok=True)
            for name in ("orders.json", "fills.json"):
                p = os.path.join(br, name)
                if os.path.isfile(p):
                    shutil.copy2(p, os.path.join(bak, name))
            old_orders = {}
            op = os.path.join(br, "orders.json")
            if os.path.isfile(op):
                try:
                    old_orders = json.load(open(op, encoding="utf-8")) or {}
                except Exception:  # noqa: BLE001
                    old_orders = {}
            with open(op, "w", encoding="utf-8") as f:
                json.dump({"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "meta": old_orders.get("meta") or {},
                           "orders": []}, f, ensure_ascii=False, indent=1)
            with open(os.path.join(br, "fills.json"), "w", encoding="utf-8") as f:
                json.dump({"fills": []}, f, ensure_ascii=False, indent=1)
            for t in (self.pos_tbl, self.ord_tbl, self.fill_tbl, self.receipt_tbl):
                t.setRowCount(0)
            self.status.setText("已清空本地 orders/fills；备份：%s" % bak)
            self.refresh(manual=True)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "清空失败", str(e))

    def request_history(self):
        self._start_action('request')

    def bridge_sim(self):
        self._start_action('bridge')
