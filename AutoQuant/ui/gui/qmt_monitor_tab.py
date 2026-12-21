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
from PyQt5.QtWidgets import (QCheckBox, QFrame, QHBoxLayout,
                             QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
                             QButtonGroup, QDialog, QStackedWidget, QTextBrowser)
from util.code_name import resolve_name  # 2026-12-13 统一补名

# ── 委托单前向巡诊（2026-12-09）：D+1~D+5 最高盈利 / 1分钟维持 / 盈亏比 ──
_KL_CACHE = {"key": None, "store": None, "ts": 0.0}
_KL_CODE_CACHE = {}     # 2026-12-12：按票分片缓存（避免为 1 只票解析 400MB）


def _load_kl_code(code):
    """只取某一只票的日线（走分片缓存，毫秒级）。

    2026-12-12：原实现为算一只票的前向统计就 `load_store()` 整库
    （395MB / 8.6s / +1.5GB）→ 改为按票分片，内存与耗时都可忽略。
    """
    key = str(code or '').strip()
    if not key:
        return []
    hit = _KL_CODE_CACHE.get(key)
    if hit is not None:
        return hit
    bars = []
    try:
        from kline.kline_store import load_store_for  # noqa: E402
        store = load_store_for([key], bars=350)
        item = store.get(key) or {}
        if not item:
            for k, v in store.items():
                if str(k)[-6:] == key[-6:]:
                    item = v
                    break
        bars = item.get('snaps') or []
    except Exception:  # noqa: BLE001
        bars = []
    _KL_CODE_CACHE[key] = bars
    return bars


def _load_kl_store():
    """⚠ 全量加载（395MB / 8.6s / +1.5GB）——仅在确需整库时用。

    2026-12-12：按票统计已改走 `_load_kl_code()`（分片，毫秒级），
    本函数保留给将来需要整库的极少数场景，勿在刷新路径上调用。
    """
    p = os.path.join(_REPO, 'data', 'kline_store.json')
    key = (os.path.getmtime(p), os.path.getsize(p)) if os.path.isfile(p) else None
    now = time.time()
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
        bars = _load_kl_code(code)
        day = str(entry_time or '')[:10]
        idx = -1
        for i, b in enumerate(bars):
            if str(b.get('date') or '') < day:
                idx = i
        fut = bars[idx + 1: idx + 6]
        if not fut:
            return ['—'] * (6 if extended else 4)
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


_MIN_CACHE = {}


def _minute_bars(raw_code, day):
    """按 QMT 原始代码键（如 000034.SZ）取当日分钟线；兼容 minute_history 与 QMT 实时导出。"""
    key = (str(raw_code or ""), str(day or ""))
    if key in _MIN_CACHE:
        return _MIN_CACHE[key]
    bars = []
    d8 = str(day or "").replace("-", "")
    cands = [os.path.join(_REPO, 'data', 'minute_history', d8 + '.json'),
             os.path.join(_REPO, 'data', 'qmt_bridge', 'minute_export.json')]
    for p in cands:
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding='utf-8') as f:
                doc = json.load(f)
        except Exception:  # noqa: BLE001
            continue
        pool = (doc or {}).get('bars') or {}
        b = pool.get(raw_code) or []
        if not b:
            # 兼容 sh/sz 前缀 ↔ 点号后缀两种键名
            for k, v in pool.items():
                if str(k)[-6:] == str(raw_code)[-6:]:
                    b = v
                    break
        if b:
            bars = [x for x in b if str(x.get('t') or '').startswith(d8)]
            break
    _MIN_CACHE[key] = bars
    return bars


def _d0_stats(raw_code, when, price):
    """D+0：委托/信号之后的当日最高/最低（相对委托价）与发生时间 HH:MM。"""
    na = ["—", "—", "—", "—"]
    if not raw_code or not price or float(price) <= 0 or not when:
        return na
    try:
        day = str(when)[:10]
        t0 = str(when)[11:19].replace(":", "") if len(str(when)) >= 19 else "000000"
        bars = [b for b in _minute_bars(raw_code, day)
                if str(b.get('t') or '')[8:14] >= t0]
        if not bars:
            return na
        hi = max(bars, key=lambda b: float(b.get('h') or 0))
        lo = min(bars, key=lambda b: float(b.get('l') or 1e12))
        hp = (float(hi.get('h') or 0) / float(price) - 1) * 100
        lp = (float(lo.get('l') or 0) / float(price) - 1) * 100
        def _hm(b):
            t = str(b.get('t') or '')
            return t[8:10] + ":" + t[10:12] if len(t) >= 12 else "—"
        return ["%+.2f%%" % hp, _hm(hi), "%+.2f%%" % lp, _hm(lo)]
    except Exception:  # noqa: BLE001
        return na


def _patrol_rows():
    """历史委托巡诊：归档委托 + 今日委托合并，逐笔算 D+1~D+5 最高/收盘/回撤/盈亏比。

    2026-12-17：只读 orders_history.jsonl 会停在归档日（daemon 启动时才归档），
    必须合并 orders.json（今日委托）才是实时的。两种文件结构不同：
      · orders.json          —— 完整 JSON 对象 {"orders":[...]}
      · orders_history.jsonl —— 逐行一个 JSON 对象
    """
    br = os.path.join(_REPO, 'data', 'qmt_bridge')
    hist = os.path.join(br, 'orders_history.jsonl')
    today = os.path.join(br, 'orders.json')
    merged = {}   # id -> order（去重：同一笔既在归档又在今日时只留一条）

    # 归档文件：逐行 JSON
    try:
        if os.path.isfile(hist):
            with open(hist, encoding='utf-8') as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        o = json.loads(ln)
                    except Exception:  # noqa: BLE001
                        continue
                    if isinstance(o, dict):
                        merged[str(o.get('id') or id(o))] = o
    except Exception as e:  # noqa: BLE001
        print('[qmt patrol] 归档读取失败: %s' % e)

    # 今日文件：完整 JSON 对象
    try:
        if os.path.isfile(today):
            with open(today, encoding='utf-8') as f:
                obj = json.load(f)
            rows = ((obj or {}).get('orders') or []) if isinstance(obj, dict) else (obj or [])
            for o in rows:
                if isinstance(o, dict):
                    merged[str(o.get('id') or id(o))] = o
    except Exception as e:  # noqa: BLE001
        print('[qmt patrol] 今日委托读取失败: %s' % e)

    if not merged:
        return []

    # 按委托时间倒序（今日在前）
    docs = sorted(merged.values(),
                  key=lambda o: str(o.get('ts') or o.get('archived_at') or ''),
                  reverse=True)
    out = []
    for o in docs:
        raw = o.get('qmt_code') or o.get('secid') or o.get('code') or o.get('id') or ''
        code = _norm_kl_code(raw)
        px = float(o.get('price') or 0)
        when = str(o.get('ts') or o.get('archived_at') or '')[:19]
        stats = _forward_stats(code, px, when, extended=True)
        d0 = _d0_stats(raw, when, px)
        tag = str(o.get('tag') or o.get('id') or '')
        subject = ('可转债T+0' if tag.startswith('CB|') else
                   '远程命令' if 'FORCE' in tag else
                   '做T' if 'T_' in tag or '做T' in tag else '选股')
        out.append([when[:10], code[-6:], resolve_name(code, fallback=o.get('name')),
                    subject, ('%.3f' % px) if px else '—'] + d0 + stats)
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
_README_PATH = os.path.join(_REPO, 'docs', 'QMT监控页说明.md')
_README_FALLBACK = """QMT 交易监控 · 使用说明
════════════════════════════════════════

【数据源】
  smalltools/qmt/qmt_status.py（与命令行 qmt_status 同一事实源）
  QMT 策略 print 在 XtClient_FormulaOutput_*.log（不是 Formula.log）

【按钮】
  刷新　　　　　重取持仓 / 委托 / 成交 / 回执
  预览订单　　　按今日候选生成订单清单，只预览，不写盘不下单
  写入订单　　　写 data/qmt_bridge/orders.json 交给 QMT；仅交易日 09:25~15:05 放行
  清空委托/回执 只清界面列表；选「连本地记录一起清」会先备份到
  　　　　　　　tmp/qmt_clear_<时间>/ 再清 orders.json / fills.json
  请求全历史　　生成 830 只 QMT 全历史请求（status=pending）
  台账→PC银泰　 把 sim_positions.json 模拟成交桥接到 PC qmt_live 账户并推 APK

【五个视图】
  持仓　真实+模拟合并，成本 / 现价 / 浮盈 / 今日涨跌
  委托　orders.json，含 D+1~D+5 巡诊列
  成交　只列 DEAL 真成交；模拟盘为空正常
  回执　SENT/BLOCKED/EXPIRED/CANCEL_FAILED + 执行主体
  巡诊　orders_history.jsonl 逐笔 D+1~D+5 最高/收盘/1分钟确认/盈亏比/回撤

【重要区分】
  · QMT 策略在运行 ≠ PC 授权心跳新鲜；心跳停了新单会 BLOCKED
  · SENT ≠ 成交；成交页为空可能只是已报未成交，回执页看 SENT/BLOCKED
  · 清空默认只清界面；动磁盘前一定备份

完整说明见 docs/QMT监控页说明.md。
"""
# 2026-11-28：worker 线程里 import _qmt_status/_qmt_sim_audit 依赖 smalltools 在 sys.path，
# 必须在模块加载时就准备好（不能等 worker.run() 里才加，否则子线程首次 import 竞态失败）。
# ⚠ 2026-12-12：冻结包**不能**把仓库 smalltools 加进 sys.path —— 会和 PYZ 里的
# 同名模块混载，实测 exe 首帧渲染 Qt5Core 0xc0000409。冻结包模块全在 PYZ，直接 import。
_FROZEN = bool(getattr(sys, 'frozen', False))
if not _FROZEN:
    if os.path.isdir(_SMALL) and _SMALL not in sys.path:
        sys.path.insert(0, _SMALL)
    if os.path.isdir(_QMT) and _QMT not in sys.path:
        sys.path.insert(0, _QMT)


def _load_status():
    if not _FROZEN:
        if _SMALL not in sys.path:
            sys.path.insert(0, _SMALL)
        if _QMT not in sys.path:
            sys.path.insert(0, _QMT)
    from qmt import qmt_status as QS 
    return QS


def _load_signal_eval():
    """策略信号（QMT 委托）生成后涨跌效果统计（2026-12-18）。"""
    if not _FROZEN:
        if _SMALL not in sys.path:
            sys.path.insert(0, _SMALL)
        if _QMT not in sys.path:
            sys.path.insert(0, _QMT)
    from qmt import qmt_signal_eval as QE
    return QE


# 2026-12-18：切换页面立刻看到内容 → 上一轮结果落盘；切进 QMT 页先渲染缓存，再后台刷新。
_MON_CACHE = os.path.join(_REPO, 'data', 'qmt_monitor_last.json')


def _save_mon_cache(d):
    try:
        os.makedirs(os.path.dirname(_MON_CACHE), exist_ok=True)
        tmp = _MON_CACHE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'data': d},
                      f, ensure_ascii=False, default=str)
        os.replace(tmp, _MON_CACHE)
    except Exception:  # noqa: BLE001
        pass


def _load_mon_cache():
    try:
        if os.path.isfile(_MON_CACHE):
            with open(_MON_CACHE, encoding='utf-8') as f:
                obj = json.load(f)
            if isinstance(obj, dict) and isinstance(obj.get('data'), dict):
                return obj
    except Exception:  # noqa: BLE001
        pass
    return None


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


# 2026-12-12：动作按钮的执行中反馈（文案 + 恢复时的原文）
_ACTION_LABEL = {
    "orders_preview": "预览订单",
    "orders_write": "写入订单",
    "request": "请求全历史",
    "bridge": "台账→PC银泰",
}
_ACTION_ORIG_TEXT = {}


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
                try:
                    d['_signal_eval'] = _load_signal_eval().evaluate()
                except Exception as _e:  # noqa: BLE001
                    d['_signal_eval'] = {'error': str(_e)}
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


class QmtStatusDialog(QDialog):
    """系统状态：数据源/心跳/导出进度/桥接文件/关键日志（从主界面移到单独窗口）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("QMT 系统状态")
        self.resize(960, 660)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setMaximumBlockCount(120)
        self.info.setStyleSheet(
            "background:#121A24;color:#CFD8E3;font-family:Consolas;font-size:11px;")
        lay.addWidget(self.info, 2)

        cap = QLabel("📁 桥接文件新鲜度")
        cap.setStyleSheet("color:#4FC3F7;font-size:11px;")
        lay.addWidget(cap)
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["文件", "大小", "更新时间", "距今(分)"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.tbl, 1)

        cap2 = QLabel("📝 QMT 关键工作日志（KLINE_EXPORT / QMT_HIST / SUBMIT / PASSORDER / DEAL / BLOCKED）")
        cap2.setStyleSheet("color:#4FC3F7;font-size:11px;")
        lay.addWidget(cap2)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setStyleSheet(
            "background:#0E1116;color:#FFB74D;font-family:Consolas;font-size:11px;")
        lay.addWidget(self.log, 2)

        row = QHBoxLayout()
        row.addStretch(1)
        b = QPushButton("关闭")
        b.clicked.connect(self.close)
        row.addWidget(b)
        lay.addLayout(row)

    def update_data(self, d):
        hb = d.get('heartbeat') or {}
        hs = d.get('history') or {}
        sm = d.get('sim') or {}
        lg = d.get('log') or {}
        self.info.setPlainText(
            "数据源 DATA_SOURCE = %s\n"
            "策略版本 banner = %s\n"
            "日志 %s 更新于 %s (%.1f 分钟前)\n"
            "QMT 存活 %s：%s（age=%ss）\n"
            "PC 授权心跳 live=%s sim=%s account=%s age=%ss\n"
            "全历史导出 status=%s  %d/%d 只  中位 %d 根  %s ~ %s  文件=%s\n"
            "模拟盘 QMT日志 passorder %s 次 / 台账持仓 %s 只\n"
            "关键计数 %s"
            % (d.get('data_source'), lg.get('banner'), lg.get('file'), lg.get('last_mtime'),
               lg.get('age_min') or 0,
               (d.get('qmt_alive') or {}).get('source') or '-',
               (d.get('qmt_alive') or {}).get('time') or '-',
               (d.get('qmt_alive') or {}).get('age_sec'),
               hb.get('live'), hb.get('sim'), hb.get('account'), hb.get('age_sec'),
               hs.get('req_status') or '-', hs.get('exported') or 0,
               hs.get('req_total') or 0, hs.get('bars_median') or 0,
               hs.get('first_date') or '-', hs.get('last_date') or '-', hs.get('exists'),
               sm.get('passorder_total'), sm.get('sim_positions'),
               ', '.join('%s=%d' % (k, v) for k, v in sorted((lg.get('counts') or {}).items()))))
        files = d.get('bridge_files') or {}
        self.tbl.setRowCount(len(files))
        for i, (n, f) in enumerate(files.items()):
            cells = [n, '%d B' % f['size'], f['mtime'] or '-',
                     '%.1f' % f['age_min'] if f['age_min'] is not None else '-']
            for j, t in enumerate(cells):
                self.tbl.setItem(i, j, QTableWidgetItem(t))
        self.tbl.resizeColumnsToContents()
        self.log.setPlainText('\n'.join(lg.get('recent') or []) or '（暂无关键日志）')


class QmtMonitorTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self._on_timer)
        self._worker = None
        self._action_status = ""      # 2026-12-12：动作结果文案（refresh 后补回状态栏）
        self._last_refresh_ts = 0.0
        self._init_ui()
        # 2026-12-18 用户口径：切到本页立刻看到内容（先渲染磁盘缓存），后台持续自动更新
        self._load_cache_show()
        QTimer.singleShot(60, self.refresh)
        QTimer.singleShot(120, self._warm_segments)
        self._timer.start()

    def _warm_segments(self):
        """预热 QStackedWidget 各分段（2026-12-18：策略效果→持仓归因首切 73~227ms，
        预热后 <2ms）。不改变用户当前分段。"""
        try:
            cur = self.stack.currentIndex()
            for b in self.seg_btns:
                b.click()
                QApplication.processEvents()
            if 0 <= cur < len(self.seg_btns):
                self.seg_btns[cur].click()
                QApplication.processEvents()
        except Exception:  # noqa: BLE001
            pass

    def _on_timer(self):
        """可见时 15s 刷新；隐藏时降到 60s 后台更新（减少无谓网络/CPU，避免切页时抖动）。"""
        self._timer.setInterval(15000 if self.isVisible() else 60000)
        self.refresh()

    def _load_cache_show(self):
        obj = _load_mon_cache()
        if not obj:
            return
        d = obj.get('data') or {}
        if not d:
            return
        try:
            self._render(d)
            self._last = d
            # 缓存展示不算真正刷新：保持 _last_refresh_ts=0，showEvent 会立即补一次后台刷新
            self._last_refresh_ts = 0.0
            self.status.setText("缓存 %s ｜ 后台刷新中…" % (obj.get('saved_at') or '—'))
        except Exception as e:  # noqa: BLE001
            print('[qmt] 缓存渲染失败: %s' % e)

    def showEvent(self, e):
        super().showEvent(e)
        # 后台持续刷新（不因切走停表）；切回来时若距上次刷新超过 5s 立即补一次。
        if not self._timer.isActive():
            self._timer.start()
        if time.time() - float(getattr(self, "_last_refresh_ts", 0) or 0) > 5:
            QTimer.singleShot(0, self.refresh)

    # ── UI：扁平单页（2026-12-11 重设计）──────────────────────────
    def _init_ui(self):
        self._status_dlg = None
        self._last = None
        self._refreshed_at = '—'
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        lay.addLayout(self._build_header())
        lay.addLayout(self._build_kpis())
        lay.addWidget(self._build_actions())
        lay.addWidget(self._build_segments())
        self._build_views(lay)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#8A8F98; font-size:10px;")
        lay.addWidget(self.status)

    def _build_header(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        title = QLabel("QMT 交易监控")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FF8A50;")
        row.addWidget(title)
        self.chip_src = self._chip("数据源 —")
        self.chip_hb = self._chip("心跳 —")
        self.chip_log = self._chip("日志 —")
        for c in (self.chip_src, self.chip_hb, self.chip_log):
            row.addWidget(c)
        # 2026-12-20：实盘解锁/总闸+子闸提示从「完整任务管理」移到 QMT 页
        self.btn_live = self._btn("总实盘闸 —", "ghost")
        self.btn_live.setToolTip("全局 TRADE_LIVE 总闸与策略子闸状态（不是逐票开关；逐票开关在 持仓→逐票实盘）")
        self.btn_live.clicked.connect(self._show_live_gate)
        row.addWidget(self.btn_live)
        # 2026-12-21：选股实盘/模拟独立开关（默认模拟；与持仓逐票开关互不影响）
        self.btn_sel_live = self._btn("选股:模拟", "ghost")
        self.btn_sel_live.setToolTip("选股自动下单 实盘/模拟（默认模拟）；写 data/qmt_bridge/auto_orders_config.json 的 live")
        self.btn_sel_live.clicked.connect(self._toggle_sel_live)
        row.addWidget(self.btn_sel_live)
        row.addStretch(1)
        self.btn_readme = self._btn("📖 使用说明", "ghost")
        self.btn_readme.clicked.connect(self._show_readme)
        row.addWidget(self.btn_readme)
        self.btn_status = self._btn("⚙ 系统状态", "ghost")
        self.btn_status.clicked.connect(self._show_status)
        row.addWidget(self.btn_status)
        self.btn_refresh = self._btn("🔄 刷新", "primary")
        self.btn_refresh.clicked.connect(lambda: self.refresh(manual=True))
        row.addWidget(self.btn_refresh)
        return row

    def _chip(self, text):
        lab = QLabel(text)
        lab.setStyleSheet(self._chip_style(True))
        return lab

    def _chip_style(self, ok):
        color = "#69F0AE" if ok else "#FF8A80"
        return ("color:%s; background:#141A24; border:1px solid #232B36;"
                "border-radius:10px; padding:2px 9px; font-size:10px;" % color)

    def _btn(self, text, kind="ghost"):
        colors = {
            "primary": ("#1565C0", "#1976D2"),
            "success": ("#2E7D32", "#388E3C"),
            "warn": ("#EF6C00", "#FB8C00"),
            "danger": ("#B71C1C", "#C62828"),
            "ghost": ("#1F2A33", "#2A3742"),
        }
        bg, hover = colors.get(kind, colors["ghost"])
        b = QPushButton(text)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton{background:%s;color:#E6EDF3;border:1px solid #2E3B46;"
            "border-radius:6px;padding:4px 12px;font-size:11px;}"
            "QPushButton:hover{background:%s;border-color:#3C4C5A;}"
            "QPushButton:disabled{background:#151A21;color:#5A636D;border-color:#232B36;}"
            % (bg, hover))
        b.setMaximumHeight(28)
        return b

    def _build_kpis(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.kpi_mv, self.kpi_mv_v, self.kpi_mv_s = self._kpi("持仓市值")
        self.kpi_pnl, self.kpi_pnl_v, self.kpi_pnl_s = self._kpi("浮动盈亏")
        self.kpi_ord, self.kpi_ord_v, self.kpi_ord_s = self._kpi("委托")
        self.kpi_fill, self.kpi_fill_v, self.kpi_fill_s = self._kpi("今日成交")
        for w in (self.kpi_mv, self.kpi_pnl, self.kpi_ord, self.kpi_fill):
            row.addWidget(w, 1)
        return row

    def _kpi(self, title):
        f = QFrame()
        f.setObjectName("kpiCard")
        f.setStyleSheet("QFrame#kpiCard{background:#141A24;border:1px solid #232B36;"
                        "border-radius:8px;}")
        v = QVBoxLayout(f)
        v.setContentsMargins(10, 7, 10, 7)
        v.setSpacing(1)
        t = QLabel(title)
        t.setStyleSheet("color:#8A8F98;font-size:10px;")
        val = QLabel("—")
        val.setStyleSheet("color:#E6EDF3;font-size:18px;font-weight:bold;")
        sub = QLabel("")
        sub.setStyleSheet("color:#6E7683;font-size:10px;")
        v.addWidget(t)
        v.addWidget(val)
        v.addWidget(sub)
        return f, val, sub

    def _build_actions(self):
        bar = QFrame()
        bar.setObjectName("toolBar")
        bar.setStyleSheet("QFrame#toolBar{background:#101720;border:1px solid #232B36;"
                          "border-radius:8px;}")
        h = QHBoxLayout(bar)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(6)

        def group(label, buttons):
            lab = QLabel(label)
            lab.setStyleSheet("color:#5F6B7A;font-size:10px;")
            h.addWidget(lab)
            for b in buttons:
                h.addWidget(b)

        self.btn_prev = self._btn("👁 预览订单", "success")
        self.btn_prev.setToolTip("按今日候选生成 QMT 订单清单（只预览，不写盘不下单）")
        self.btn_prev.clicked.connect(lambda: self._start_action('orders_preview'))
        self.btn_write = self._btn("✅ 写入订单", "warn")
        self.btn_write.setToolTip("写入 orders.json 交给 QMT 执行（仅交易日 09:25~15:05 放行）")
        self.btn_write.clicked.connect(lambda: self._start_action('orders_write'))
        # 2026-12-16：策略信号执行记录（用户诉求「exe 能看到策略信号执行的记录么？
        # 虽然没有结果，也写一行具体的执行时间」）。
        self.btn_exec = self._btn("🕘 执行记录", "ghost")
        self.btn_exec.setToolTip("查看策略信号自动下单的执行台账：每轮的时间/候选数/下单数/跳过原因")
        self.btn_exec.clicked.connect(self._show_exec_log)
        group("订单", [self.btn_prev, self.btn_write, self.btn_exec])

        self.btn_clear_ord = self._btn("🧹 清空委托", "ghost")
        self.btn_clear_ord.setToolTip("清空委托列表；可选择连 orders.json 一起清（自动备份）")
        self.btn_clear_ord.clicked.connect(lambda: self._clear_target("orders"))
        self.btn_clear_fill = self._btn("🧾 清空回执", "ghost")
        self.btn_clear_fill.setToolTip("清空成交/回执列表；可选择连 fills.json 一起清（自动备份）")
        self.btn_clear_fill.clicked.connect(lambda: self._clear_target("fills"))
        group("记录", [self.btn_clear_ord, self.btn_clear_fill])

        self.btn_req = self._btn("📥 请求全历史", "ghost")
        self.btn_req.setToolTip("生成 830 只 QMT 全历史请求（status=pending）")
        self.btn_req.clicked.connect(self.request_history)
        self.btn_bridge = self._btn("🔗 台账→PC银泰", "ghost")
        self.btn_bridge.setToolTip("把 sim_positions.json 模拟成交桥接到 PC qmt_live 账户 + 推 APK")
        self.btn_bridge.clicked.connect(self.bridge_sim)
        group("数据", [self.btn_req, self.btn_bridge])

        # 2026-12-12：记录按钮原文，执行中改文案、结束后还原
        for b in (self.btn_prev, self.btn_write, self.btn_req, self.btn_bridge):
            _ACTION_ORIG_TEXT[id(b)] = b.text()

        h.addStretch(1)
        self.auto_chk = QCheckBox("自动刷新 15s")
        self.auto_chk.setStyleSheet("color:#8A8F98;font-size:10px;")
        self.auto_chk.setChecked(True)   # 2026-12-18：默认后台持续自动更新
        self.auto_chk.toggled.connect(self._on_auto)
        h.addWidget(self.auto_chk)
        return bar

    def _build_segments(self):
        bar = QFrame()
        bar.setObjectName("segBar")
        bar.setStyleSheet("QFrame#segBar{background:transparent;border-bottom:1px solid #232B36;}")
        h = QHBoxLayout(bar)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(2)
        self.seg_group = QButtonGroup(self)
        self.seg_group.setExclusive(True)
        self.seg_btns = []
        for i, label in enumerate(("📦 持仓", "📋 委托", "✅ 成交", "🧾 回执", "📈 巡诊", "🔎 持仓归因", "📊 策略效果", "💴 可转债T+0")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName("segBtn")
            b.setStyleSheet(
                "QPushButton#segBtn{background:transparent;color:#8A8F98;border:none;"
                "border-bottom:2px solid transparent;padding:6px 16px;font-size:12px;}"
                "QPushButton#segBtn:hover{color:#CFD8E3;}"
                "QPushButton#segBtn:checked{color:#4FC3F7;border-bottom:2px solid #4FC3F7;"
                "font-weight:bold;}")
            b.clicked.connect(lambda _=False, i=i: self.stack.setCurrentIndex(i))
            self.seg_group.addButton(b, i)
            self.seg_btns.append(b)
            h.addWidget(b)
        h.addStretch(1)
        self.seg_btns[0].setChecked(True)
        # 2026-12-13 用户口径：账户维度过滤 chips（真实账户 / 模拟信号 / 未成交台账）
        self.pos_row_filter = "all"
        self._pos_color_of = None
        self._pos_rows_cache = []
        self._attr_rows_cache = []
        self.filter_btns = []
        for key, label in (("all", "全部"), ("real", "真实账户"),
                           ("sim", "模拟信号"), ("pending", "未成交台账")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#1f242b;color:#9aa0a6;border:1px solid #2b3138;"
                "border-radius:9px;padding:2px 10px;font-size:11px;}"
                "QPushButton:checked{background:#123a4d;color:#4FC3F7;border-color:#4FC3F7;}")
            b.clicked.connect(lambda _=False, k=key: self._set_pos_filter(k))
            self.filter_btns.append(b)
            h.addWidget(b)
        return bar

    def _build_views(self, lay):
        self.stack = QStackedWidget()
        self.pos_tbl = self._mk_table(
            ["证券代码", "股票名称", "持仓", "可用", "成本", "现价", "市值",
             "浮动盈亏", "盈亏%", "今日涨跌", "来源"])
        self.ord_tbl = self._mk_table(
            ["委托时间", "证券代码", "股票名称", "买卖", "委托价", "委托量",
             "已成交", "委托金额", "状态", "标记", "备注",
             "D+1最高%", "D+5最高%", "1分钟确认", "盈亏比"])
        self.fill_tbl = self._mk_table(
            ["成交时间", "证券代码", "股票名称", "方向", "成交价", "数量", "触发方式", "执行主体"])
        self.receipt_tbl = self._mk_table(
            ["时间", "证券代码", "股票名称", "状态", "方向", "价格", "数量", "原因", "执行主体"])
        self.patrol_tbl = self._mk_table(
            ["委托日", "代码", "股票名称", "执行主体", "委托价",
             "D+0最高%", "D+0高时点", "D+0最低%", "D+0低时点",
             "D+1最高%", "D+5最高%", "1分钟确认", "盈亏比", "D+5收盘%", "最大回撤%"])
        # 2026-12-13 用户口径：每只持仓回答「什么时候/什么价买的、哪个周期选股、现在盈亏」
        self.attr_tbl = self._mk_table(
            ["代码", "股票名称", "真实/模拟", "买入时间", "买入价", "现价",
             "盈亏%", "持日", "选股周期", "信号来源", "委托标记", "说明"])
        # 2026-12-18：策略信号效果（QMT 委托 = 策略信号；生成后涨跌 + 中性区间 ±1% 忽略）
        self.ev_summary = QLabel("策略效果：等待统计…")
        self.ev_summary.setWordWrap(True)
        self.ev_summary.setStyleSheet("color:#CFD8E3;font-size:11px;")
        self.ev_tbl = self._mk_table(
            ["周期", "样本n", "涨(对)", "平(忽略)", "跌(错)", "有效胜率%",
             "均涨%", "均跌%", "盈亏比", "均值%", "期望%"])
        self.ev_side_tbl = self._mk_table(
            ["方向/执行主体", "n", "D+1有效胜率%", "D+1均值%", "D+5有效胜率%", "D+5均值%", "D+5盈亏比"])
        self.ev_code_tbl = self._mk_table(
            ["代码", "名称", "信号数", "买/卖", "D+1有效胜率%", "D+1均值%",
             "D+5有效胜率%", "D+5均值%", "D+5盈亏比", "D+1~5有利均%",
             "做T信号数", "做T成功率%", "选股次数", "选股成功率%"])
        self.ev_bucket_tbl = self._mk_table(["D+5 分桶", "只数", "占比%"])
        self._patrol_rows_cache = []
        self.patrol_group = "time"
        for t in (self.pos_tbl, self.ord_tbl, self.fill_tbl, self.receipt_tbl,
                  self.patrol_tbl, self.attr_tbl):
            page = QWidget()
            v = QVBoxLayout(page)
            v.setContentsMargins(0, 4, 0, 0)
            if t is self.patrol_tbl:
                grp = QHBoxLayout()
                self.patrol_time_btn = QPushButton("按时间")
                self.patrol_code_btn = QPushButton("按代码")
                for b, key in ((self.patrol_time_btn, "time"), (self.patrol_code_btn, "code")):
                    b.setCheckable(True)
                    b.setChecked(key == self.patrol_group)
                    b.clicked.connect(lambda _=False, k=key: self._set_patrol_group(k))
                    grp.addWidget(b)
                grp.addStretch(1)
                v.addLayout(grp)
            v.addWidget(t)
            self.stack.addWidget(page)
        ev_page = QWidget()
        ev = QVBoxLayout(ev_page)
        ev.setContentsMargins(0, 4, 0, 0)
        ev.addWidget(self.ev_summary)
        ev.addWidget(self.ev_tbl, 2)
        ev.addWidget(self.ev_side_tbl, 2)
        ev.addWidget(self.ev_code_tbl, 3)
        ev.addWidget(self.ev_bucket_tbl, 1)
        self.stack.addWidget(ev_page)
        # 2026-12-19：可转债 T+0 信号效果（WBO_CB）——止盈+2%/止损-3%，重点统计做T成功率与盈亏比
        cb_page = QWidget()
        cb = QVBoxLayout(cb_page)
        cb.setContentsMargins(0, 4, 0, 0)
        self.cb_summary = QLabel("可转债T+0：等待统计…")
        self.cb_summary.setWordWrap(True)
        self.cb_summary.setStyleSheet("color:#CFD8E3;font-size:11px;")
        self.cb_code_tbl = self._mk_table(
            ["代码", "名称", "信号数", "T+0成功率%", "T+0均值%", "T+0盈亏比", "D+1%", "D+5%"])
        self.cb_detail_tbl = self._mk_table(
            ["日期", "代码", "名称", "方向", "建仓价", "数量", "观察/实盘", "T+0结果", "有利%", "不利%"])
        cb.addWidget(self.cb_summary)
        cb.addWidget(self.cb_code_tbl, 2)
        cb.addWidget(self.cb_detail_tbl, 3)
        self.stack.addWidget(cb_page)
        lay.addWidget(self.stack, 1)

    def _readme_text(self):
        try:
            return io.open(_README_PATH, encoding="utf-8").read()
        except Exception:  # noqa: BLE001
            return _README_FALLBACK

    def _show_readme(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("QMT 交易监控 · 使用说明")
        dlg.resize(880, 640)
        v = QVBoxLayout(dlg)
        tb = QTextBrowser(dlg)
        tb.setOpenExternalLinks(True)
        text = self._readme_text()
        if hasattr(tb, "setMarkdown"):
            tb.setMarkdown(text)
        else:
            tb.setPlainText(text)
        tb.setStyleSheet("QTextBrowser{background:#0E1116;color:#CFD8E3;border:none;"
                         "font-size:12px;padding:6px;}")
        v.addWidget(tb, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = self._btn("关闭", "ghost")
        b.clicked.connect(dlg.accept)
        row.addWidget(b)
        v.addLayout(row)
        dlg.exec_()

    def _show_status(self):
        if self._status_dlg is None:
            self._status_dlg = QmtStatusDialog(self)
        if self._last:
            self._status_dlg.update_data(self._last)
        self._status_dlg.show()
        self._status_dlg.raise_()
        self._status_dlg.activateWindow()

    def _mk_table(self, headers):
        """QMT 终端风格表：只读、整行选中、列分隔线可自由拖动。"""
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setAlternatingRowColors(True)
        hh = t.horizontalHeader()
        # 2026-12-20：全部列 Interactive（可用鼠标拖动列分隔线）；
        # 首次填表时按内容给初值，之后保留用户拖出的列宽。
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        hh.setMinimumSectionSize(45)
        hh.setDefaultSectionSize(100)
        return t

    def _set_pos_filter(self, key):
        """账户维度过滤：只作用于「持仓」与「持仓归因」两张表。"""
        self.pos_row_filter = key
        for b in getattr(self, "filter_btns", []):
            b.setChecked(False)
        for b, k in zip(getattr(self, "filter_btns", []),
                        ("all", "real", "sim", "pending")):
            if k == key:
                b.setChecked(True)
        self._apply_pos_filter()

    @staticmethod
    def _kind_ok(kind, key):
        if key == "all":
            return True
        if key == "real":
            return "真实" in str(kind)
        if key == "sim":
            return "模拟" in str(kind)
        return "台账" in str(kind) and "未成交" in str(kind)

    def _apply_pos_filter(self):
        key = getattr(self, "pos_row_filter", "all")
        pos_rows = [r for r, k in self._pos_rows_cache if self._kind_ok(k, key)]
        attr_rows = [r for r, k in self._attr_rows_cache if self._kind_ok(k, key)]
        self._fill_table(self.pos_tbl, pos_rows,
                         getattr(self, "_pos_color_of", None))
        self._fill_table(self.attr_tbl, attr_rows,
                         getattr(self, "_attr_color_of", None))

    def _set_patrol_group(self, key):
        """巡诊按时间 / 按代码分组切换（同一只票的历史 D+0/D+5 放一起看）。"""
        self.patrol_group = key
        self.patrol_time_btn.setChecked(key == "time")
        self.patrol_code_btn.setChecked(key == "code")
        self._render_patrol()

    def _render_patrol(self):
        rows = list(getattr(self, "_patrol_rows_cache", []) or [])
        if self.patrol_group == "code" and rows:
            # 代码升序，同票内按委托日倒序
            rows.sort(key=lambda r: (str(r[1]), str(r[0])), reverse=False)
            grouped = {}
            for r in rows:
                grouped.setdefault(str(r[1]), []).append(r)
            out = []
            for code in sorted(grouped, key=lambda c: (-len(grouped[c]), c)):
                out.extend(sorted(grouped[code], key=lambda r: str(r[0]), reverse=True))
            rows = out
        self._fill_table(self.patrol_tbl, rows)

    def _toggle_sel_live(self):
        """切换选股自动下单 实盘/模拟（默认模拟）。"""
        try:
            AO = _load_auto_orders()
            cur = bool(AO.selection_live())
            new = not cur
            AO.set_selection_live(new)
            self._refresh_sel_live_btn(new)
            self.status.setText("选股自动下单已切到：%s" % ("实盘" if new else "模拟"))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "切换失败", str(e))

    def _refresh_sel_live_btn(self, val=None):
        try:
            if val is None:
                val = bool(_load_auto_orders().selection_live())
            self.btn_sel_live.setText("选股:实盘" if val else "选股:模拟")
            self.btn_sel_live.setStyleSheet(
                "color:#FF5252; font-weight:bold;" if val else "")
        except Exception:  # noqa: BLE001
            self.btn_sel_live.setText("选股:—")

    def _live_gate_status(self):
        try:
            from live import live_trade_switch as _lts
            return _lts.status()
        except Exception:  # noqa: BLE001
            env_live = (os.environ.get("TRADE_LIVE") or "").strip() in ("1", "true", "yes")
            return {"TRADE_LIVE": env_live, "sub": {}, "effective": {}, "note": ""}

    def _show_live_gate(self):
        st = self._live_gate_status()
        live = bool(st.get("TRADE_LIVE"))
        sub = st.get("sub") or {}
        eff = st.get("effective") or {}
        lines = [
            "总闸 TRADE_LIVE: %s" % ("已开启" if live else "未开启"),
            "策略子闸: %s" % ("、".join("%s=%s" % (k, "on" if v else "off")
                                       for k, v in sub.items()) or "无"),
            "实际生效: %s" % ("、".join("%s=%s" % (k, "live" if v else "dry")
                                       for k, v in eff.items()) or "无"),
        ]
        if not live:
            lines += ["", "开启方式：在系统终端设置 TRADE_LIVE=1 及对应策略子闸（双重确认）。",
                      "未解锁时实盘报单仍按 dry_run 执行（不真实下单）。"]
        QMessageBox.information(self, "实盘闸门", "\n".join(lines))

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
        if rows and not table.property("_col_width_init"):
            table.resizeColumnsToContents()
            table.setProperty("_col_width_init", True)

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
            self._action_done(action)
            self._set_action_status("操作失败：%s" % result)
            return
        if action == 'request':
            dt = self._action_done(action)
            # 2026-12-12：原来写死「830 只」（旧行情库票数），现在库是 856 只 →
            # 改成读实际请求文件里的 n，避免文案与实际不符。
            try:
                import json as _json
                _req = os.path.join(_REPO, 'data', 'qmt_bridge',
                                    'kline_history_request.json')
                with open(_req, encoding='utf-8') as _f:
                    _n = (_json.load(_f) or {}).get('n')
            except Exception:  # noqa: BLE001
                _n = None
            self._set_action_status(
                "已生成 %s 只全历史请求（status=pending），"
                "QMT 下轮开始拉（耗时 %.1fs）"
                % (_n if _n else "全池", dt))
            self.refresh()
            return
        if action == 'bridge':
            dt = self._action_done(action)
            self._set_action_status(
                "已桥接 %d 只模拟持仓到 PC 银泰账户（耗时 %.1fs）"
                % (len(result or []), dt))
            self.refresh()
            return
        if action == 'orders_preview':
            self._action_done(action)
            rows = result if isinstance(result, list) else []
            if not rows:
                # 2026-12-12：说清「为什么没有」——多半是非交易日/push 非今日，
                # 而不是程序出错。
                reasons = []
                asof = ""
                try:
                    AO = _load_auto_orders()
                    dg = AO.diagnose()
                    reasons = dg.get("reasons") or []
                    asof = dg.get("asof") or ""
                except Exception as e:  # noqa: BLE001
                    reasons = ["诊断失败：%s" % str(e)[:120]]
                txt = "当前没有可下单候选。\n\n原因：\n%s" % "\n".join("· " + r for r in reasons)
                if asof:
                    # ⚠ 2026-12-12 修：'%' 格式化只能作用于**同一个**字符串字面量。
                    #   原写法把 %s 放在上一行、% asof 放在下一行 → "not all arguments
                    #   converted during string formatting"，弹窗直接崩。
                    txt += ("\n\n（推送数据 asof=%s；非交易日不会产生当日候选，"
                            "下一个交易日守护会自动刷新）" % asof)
                QMessageBox.information(self, "预览订单", txt)
                return
            lines = ["%s %s  %s %d股 @ %.2f"
                     % (o.get('code'), resolve_name(o.get('code'), fallback=o.get('name')), o.get('side'), o.get('qty'), o.get('price'))
                     for o in rows]
            QMessageBox.information(self, "预览订单（未写盘、未下单）",
                                    "共 %d 笔：\n\n%s" % (len(rows), "\n".join(lines)))
            return
        if action == 'orders_write':
            dt = self._action_done(action)
            self._set_action_status("已写入 %s 笔订单到 orders.json，"
                                    "QMT 下轮轮询执行（耗时 %.1fs）" % (result, dt))
            self.refresh()
            return
        self._action_done(action)
        self._last_refresh_ts = time.time()
        self._render(result)

    def _render_signal_eval(self, ev):
        """渲染策略效果表（2026-12-18）：QMT 委托 = 策略信号 → 生成后涨跌效果。"""
        if not isinstance(ev, dict):
            return
        if ev.get("error"):
            self.ev_summary.setText("策略效果统计失败：%s" % str(ev.get("error"))[:160])
            return
        neut = ev.get("neutral_pct")
        sc = ev.get("side_counts") or {}
        win = ev.get("window") or {}
        self.ev_summary.setText(
            "QMT 委托 = 策略信号｜买入看涨 / 卖出（止损·做T）看跌；" 
            "中性区间 ±%.1f%% 忽略不计胜负｜样本 %d 笔（买入 %d / 卖出 %d）｜%s ~ %s｜生成 %s"
            % (float(neut or 1.0), int(ev.get("sample_n") or 0),
               int(sc.get("买入信号") or 0), int(sc.get("卖出信号") or 0),
               win.get("first") or "—", win.get("last") or "—",
               (ev.get("generated_at") or "—")[11:]))
        self.seg_btns[6].setText("📊 策略效果 %d" % int(ev.get("sample_n") or 0))

        def _n(v, fmt="%+.2f", none="—"):
            if v is None:
                return none
            try:
                return fmt % float(v)
            except Exception:  # noqa: BLE001
                return str(v)

        hz = ev.get("horizons") or {}
        rows = []
        for h in ("D+1", "D+3", "D+5", "D+10"):
            x = hz.get(h)
            if not isinstance(x, dict):
                rows.append([h, 0, "—", "—", "—", "—", "—", "—", "—", "—", "—"])
                continue
            rows.append([
                h, x.get("n"), x.get("up"),
                "%d(%.1f%%)" % (int(x.get("flat") or 0), float(x.get("flat_pct") or 0)),
                x.get("down"),
                _n(x.get("win_eff_pct"), "%.1f", "—"),
                _n(x.get("avg_up")), _n(x.get("avg_down")),
                _n(x.get("pl"), "%.2f"),
                _n(x.get("avg")), _n(x.get("expect")),
            ])
        self._fill_table(self.ev_tbl, rows)

        def _row(name, n, d1, d5):
            d1 = d1 if isinstance(d1, dict) else {}
            d5 = d5 if isinstance(d5, dict) else {}
            return [name, n, _n(d1.get("win_eff_pct"), "%.1f"), _n(d1.get("avg")),
                    _n(d5.get("win_eff_pct"), "%.1f"), _n(d5.get("avg")),
                    _n(d5.get("pl"), "%.2f")]
        srows = []
        bs = ev.get("by_side") or {}
        for cn in ("买入信号", "卖出信号"):
            y = bs.get(cn) or {}
            srows.append(_row(cn, y.get("n", 0), y.get("D+1"), y.get("D+5")))
        for subj, y in (ev.get("by_subject") or {}).items():
            if not isinstance(y, dict):
                continue
            srows.append(_row("· " + str(subj), y.get("n", 0), y.get("D+1"), y.get("D+5")))
        self._fill_table(self.ev_side_tbl, srows)

        # 逐票效果（同一策略对不同股票效果不同）：按 D+5 均值、D+1 均值排序
        crows = []
        for code, c in (ev.get("by_code") or {}).items():
            if not isinstance(c, dict):
                continue
            d1 = c.get("D+1") or {}
            d5 = c.get("D+5") or {}
            nm = resolve_name(code, fallback=c.get("name"), strict=False)
            crows.append((code, (nm if nm and nm != code else c.get("name") or code),
                          c.get("n", 0), "%d/%d" % (int(c.get("buy") or 0), int(c.get("sell") or 0)),
                          _n(d1.get("win_eff_pct"), "%.1f"), _n(d1.get("avg")),
                          _n(d5.get("win_eff_pct"), "%.1f"), _n(d5.get("avg")),
                          _n(d5.get("pl"), "%.2f"), _n(c.get("fav_avg")),
                          c.get("t_signal_n", 0), _n(c.get("t_success_rate"), "%.1f"),
                          c.get("pick_n", 0), _n(c.get("pick_success_rate"), "%.1f")))
        def _sort_key(row):
            def _num(x):
                try:
                    return float(str(x).replace("%", "").replace("+", ""))
                except Exception:  # noqa: BLE001
                    return -999.0
            return (_num(row[7]), _num(row[5]), int(row[2] or 0))
        crows.sort(key=_sort_key, reverse=True)
        self._fill_table(self.ev_code_tbl, crows)

        bk_h = next((h for h in (5, 3, 10, 1) if hz.get("buckets_D+%d" % h)), None)
        bk = hz.get("buckets_D+%d" % bk_h) if bk_h else {}
        self.ev_bucket_tbl.setHorizontalHeaderLabels(
            ["D+%d 分桶" % bk_h if bk_h else "分桶", "只数", "占比%"])
        brows = []
        for key, label in (("big_up_ge5", "大涨 ≥+5%"), ("small_up", "小涨 +1~5%"),
                           ("flat", "平 ±%.1f%%（忽略）" % float(neut or 1.0)),
                           ("small_down", "小跌 -5~-1%"), ("big_down_le_m5", "大跌 ≤-5%")):
            v = (bk or {}).get(key) or {}
            brows.append([label, v.get("count", 0) if bk else "—", _n(v.get("pct"), "%.1f")])
        self._fill_table(self.ev_bucket_tbl, brows)

    def _render_cb(self):
        """2026-12-19：可转债 T+0 信号效果（WBO_CB），读 cb_signal_eval 落盘结果。"""
        try:
            if not _FROZEN:
                if _SMALL not in sys.path:
                    sys.path.insert(0, _SMALL)
                if _QMT not in sys.path:
                    sys.path.insert(0, _QMT)
            from qmt import cb_signal_eval as CE
            res = CE.evaluate()
        except Exception as _e:  # noqa: BLE001
            self.cb_summary.setText("可转债T+0统计失败：%s" % str(_e)[:120])
            return
        t0 = res.get("t0_summary") or {}
        def _n(v, fmt="%+.2f", none="—"):
            return none if v is None else (fmt % float(v))
        self.cb_summary.setText(
            "可转债T+0（WBO_CB，止盈+2%%/止损-3%%）｜信号 %d 条（%s）｜分钟K覆盖 %d 只｜"
            "T+0成功率 %s%% ｜均值 %s%% ｜盈亏比 %s｜%s" %
            (res.get("sample_n") or 0, "观察" if not res.get("live") else "实盘",
             res.get("minute_codes") or 0, _n(t0.get("win"), "%.1f"),
             _n(t0.get("mean")), _n(t0.get("pl"), "%.2f"), res.get("daily_status") or ""))
        self.seg_btns[7].setText("💴 可转债T+0 %d" % int(res.get("sample_n") or 0))
        crows = []
        for code, row in (res.get("by_code") or {}).items():
            x = row.get("t0") or {}
            d1 = d5 = None
            for det in (res.get("detail") or []):
                if det.get("code") != code:
                    continue
                fw = det.get("d_forward") or {}
                if fw.get("D+1") is not None:
                    d1 = fw["D+1"]
                if fw.get("D+5") is not None:
                    d5 = fw["D+5"]
            crows.append([code, row.get("name") or code, row.get("n", 0),
                          _n(x.get("win"), "%.1f"), _n(x.get("mean")), _n(x.get("pl"), "%.2f"),
                          _n(d1), _n(d5)])
        self._fill_table(self.cb_code_tbl, crows)
        drows = []
        for det in (res.get("detail") or []):
            p = det.get("t0") or {}
            drows.append([det.get("asof") or "—", det.get("code") or "—", det.get("name") or "—",
                          det.get("side") or "—", _n(det.get("entry"), "%.3f"), det.get("qty") or "—",
                          "实盘" if det.get("live") else "观察", p.get("result") or "待数据",
                          _n(p.get("fav")), _n(p.get("adv"))])
        self._fill_table(self.cb_detail_tbl, drows)

    def _render(self, d):
        hb = d.get('heartbeat') or {}
        lg = d.get('log') or {}
        self._last = d
        self.chip_src.setText("数据源 %s" % (d.get('data_source') or '—'))
        age = hb.get('age_sec')
        try:
            fresh = age is not None and float(age) <= 90
        except (TypeError, ValueError):
            fresh = False
        self.chip_hb.setText("心跳 %ss" % age if age is not None else "心跳 —")
        self.chip_hb.setStyleSheet(self._chip_style(fresh))
        self.chip_log.setText("日志 %s" % (lg.get('last_mtime') or '—'))
        log_age = lg.get('age_min')
        self.chip_log.setStyleSheet(self._chip_style(
            log_age is not None and float(log_age) <= 10))
        try:
            _st = self._live_gate_status()
            _live = bool(_st.get("TRADE_LIVE"))
            _n = sum(1 for v in (_st.get("effective") or {}).values() if v)
            self.btn_live.setText("总实盘闸 %s%s" % (
                "已解锁" if _live else "未解锁", (" · 生效%d" % _n) if _live else ""))
        except Exception:  # noqa: BLE001
            self.btn_live.setText("总实盘闸 —")
        self._refresh_sel_live_btn()

        patrol = d.get('_patrol') or []
        self._patrol_rows_cache = patrol
        self._render_patrol()
        self.seg_btns[4].setText("📈 巡诊 %d" % len(patrol))
        attr = d.get('pos_patrol') or []
        self.seg_btns[5].setText("🔎 持仓归因 %d" % len(attr))
        self._attr_color_of = (
            # 2026-12-17 修：_fill_table 的 color_of 第三参是「行列表」而非 dict，
            # 第 2 列本身就是 真实/模拟 值（v），直接判 v 即可（原 rr.get 会抛 AttributeError）。
            lambda j, v, rr: ('#ff5252' if str(v) == '真实' else '#9aa0a6')
            if j == 2 else (None if j != 6 else
                            ('#ff5252' if str(v).startswith('+') else '#26a69a')))
        self._attr_rows_cache = [
            ([r['code'], r['name'], r.get('kind') or r['source'],
              r.get('buy_time') or '—', '%.3f' % r['buy_price'], '%.3f' % r['price'],
              '%+.2f' % r['pnl_pct'],
              '-' if r.get('hold_days') is None else r['hold_days'],
              r.get('period') or '—', r.get('pick_source') or '—',
              r.get('order_tag') or '—',
              ('' if r.get('has_order') else '无成交记录（QMT 未导出 deals_export.json 或非本策略下单）')],
             r.get('kind') or r['source'])
            for r in attr]
        self._refreshed_at = lg.get('last_mtime') or '—'
        self._render_ledger(d)
        try:
            self._render_signal_eval(d.get('_signal_eval'))
        except Exception as _e:  # noqa: BLE001
            print('[qmt] 策略效果渲染失败: %s' % _e)
        try:
            self._render_cb()
        except Exception as _e:  # noqa: BLE001
            print('[qmt] 可转债T+0渲染失败: %s' % _e)
        _save_mon_cache(d)
        if self._status_dlg is not None:
            self._status_dlg.update_data(d)

    def _render_ledger(self, d):
        """持仓 / 委托 / 成交三表（2026-12-01：列对齐 QMT 交易终端）。"""
        pos = d.get('positions') or []
        od = d.get('orders') or {}
        fl = d.get('fills') or {}
        orows = od.get('rows') or []
        frows = fl.get('rows') or []
        cnt = fl.get('counts') or {}
        # 2026-12-13：来源/新鲜度（解释「为什么只看到一只」）
        pm = d.get('positions_meta') or {}
        _src = pm.get('sources') or {}
        _src_txt = ' · '.join('%s%d' % (k, v) for k, v in sorted(_src.items())) or '—'
        _age_min = pm.get('snapshot_age_min')
        _stale = _age_min is not None and float(_age_min) > 180
        _meta_tip = ("QMT 账号 %s%s\n持仓快照 %s（%s）\n来源：%s"
                     % (pm.get('account') or '—',
                        '（模拟）' if pm.get('sim') else '',
                        pm.get('snapshot_ts') or '-',
                        ('%.0f 分钟前' % float(_age_min)) if _age_min is not None else '未知',
                        _src_txt))
        if _stale:
            _meta_tip = ("⚠ 该快照已 %.1f 天未更新（QMT 客户端/策略没在跑），"
                         "不是当前实盘持仓\n" % (float(_age_min) / 1440.0)) + _meta_tip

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
            _diag = ("今日诊断：已发出 %d 笔、DEAL 成交 0 笔（成交页为空是正常的：SENT=已报未成交，不是没发信号）"
                     % _today_sent)
        elif _today_deal:
            _diag = "今日诊断：已报 %d 笔，成交 %d 笔" % (_today_sent, _today_deal)

        deals_n = sum(1 for f in frows if str(f.get('status') or '').startswith('DEAL'))
        receipts_n = len(frows) - deals_n
        abnormal = sum(1 for f in frows
                       if str(f.get('status_cn') or f.get('status') or '') in
                       ('已拦截', '跨日过期', '下单失败', '异常', '被拒', '撤单失败'))
        pnl_color = "#FF8A80" if tot_pnl > 0 else ("#64B5F6" if tot_pnl < 0 else "#E6EDF3")
        self.kpi_mv_v.setText(_fmt_money(tot_mv))
        self.kpi_mv_s.setText("%d 只（%s）" % (len(pos), _src_txt) if pos else "0 只")
        self.kpi_mv_s.setToolTip(_meta_tip)
        if _stale:
            self.kpi_mv_s.setStyleSheet("color:#ffb74d;font-size:10px;")
        self.kpi_pnl_v.setText(_fmt_money(tot_pnl))
        self.kpi_pnl_v.setStyleSheet("color:%s;font-size:18px;font-weight:bold;" % pnl_color)
        self.kpi_pnl_s.setStyleSheet("color:%s;font-size:10px;" % pnl_color)
        self.kpi_pnl_s.setText(("%+.2f%%" % (tot_pnl / tot_cost * 100)) if tot_cost else "—")
        self.kpi_ord_v.setText(str(len(orows)))
        self.kpi_ord_s.setText("待执行 %d" % pend)
        self.kpi_fill_v.setText(str(_today_deal))
        self.kpi_fill_s.setText("累计成交 %d · 回执 %d" % (deals_n, receipts_n))
        self.kpi_fill_s.setToolTip(_diag + ("；异常回执 %d" % abnormal if abnormal else ""))
        self.seg_btns[0].setText("📦 持仓 %d" % len(pos))
        self.seg_btns[0].setToolTip(_meta_tip)
        self.seg_btns[1].setText("📋 委托 %d" % len(orows))
        self.seg_btns[2].setText("✅ 成交 %d" % deals_n)
        self.seg_btns[3].setText("🧾 回执 %d" % receipts_n)

        def _pos_color(j, v, r):
            if j in (7, 8, 9):
                try:
                    f = float(str(v).replace('%', '').replace('+', ''))
                except Exception:  # noqa: BLE001
                    return None
                return '#ff5252' if f > 0 else ('#26a69a' if f < 0 else None)
            return None

        self._pos_color_of = _pos_color
        self._pos_rows_cache = [
            ([p['code'], p['name'], p['qty'], p['can_use'],
              '%.3f' % p['avg'], '%.3f' % p['price'], '%.0f' % p['mkt_val'],
              '%+.2f' % p['pnl'], '%+.2f%%' % p['pnl_pct'], '%+.2f%%' % p['chg_pct'],
              p['source']], p.get('source') or '')
            for p in pos]
        self._apply_pos_filter()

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
            if j == 3:
                return '#ff5252' if v == 'buy' else (
                    '#26a69a' if v == 'sell' else None)
            if j == 6:
                return '#4FC3F7' if v == '策略触发' else '#ffb74d'
            return None

        self._fill_table(
            self.fill_tbl,
            [[f['time'], f['code'] or '—', resolve_name(f.get('code'), fallback=f.get('name'), strict=False), f['side'],
              ('%.3f' % f['price']) if f['price'] else '—',
              f['qty'] or '', f.get('origin') or '—', f.get('subject') or f.get('source') or '—']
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
            [[f['time'], f['code'] or '—', resolve_name(f.get('code'), fallback=f.get('name'), strict=False),
              f.get('status_cn') or f['status'], f['side'],
              ('%.3f' % f['price']) if f['price'] else '—',
              f['qty'] or '', f['reason'], f.get('source') or '—']
             for f in reversed(receipts)],
            _fill_color)
        # 2026-12-17：状态栏显示各数据源新鲜度（用户反馈"很多是12.16的数据"——
        # 根因是 fills.json / sim_positions.json 等桥接文件旧，但页面只显示日志 mtime，无法分辨）。
        _fresh = []
        _fresh.append("持仓快照 %s" % (("%.0f分钟前" % float(_age_min)) if _age_min is not None else (pm.get('snapshot_ts') or '—')))
        _px_time = ""
        for p in pos[:1]:
            _px_time = str(p.get('quote_time') or '')
        if _px_time:
            _fresh.append("现价 %s" % _px_time[:16].replace('T', ' '))
        for nm in ('fills.json', 'sim_positions.json'):
            f = (d.get('bridge_files') or {}).get(nm) or {}
            if f.get('mtime'):
                _fresh.append("%s %s%s" % (nm.replace('.json',''), f['mtime'][5:16],
                              "⚠旧" if (f.get('age_min') or 0) > 180 else ""))
        self.status.setText("刷新 %s ｜ %s%s" % (
            time.strftime('%H:%M:%S'), " · ".join(_fresh),
            (" ｜ " + _diag) if _diag else ""))
        # 2026-12-12：refresh 会覆盖状态栏 → 把「动作结果文案」补回去，
        # 否则用户点完「请求全历史」只看到刷新时间，看不到结果。
        if self._action_status:
            self.status.setText("%s ｜ 刷新于 %s"
                                % (self._action_status, time.strftime('%H:%M:%S')))

    def _set_action_status(self, text):
        """记录动作结果文案（refresh 完成后补回状态栏）。"""
        self._action_status = text
        self.status.setText(text)

    def _start_action(self, action):
        if self._worker is not None and self._worker.isRunning():
            self.status.setText("上一步仍在执行，请稍候")
            return
        # 2026-12-12：按钮加「执行中…」反馈 + 耗时统计。
        # 之前「请求全历史」「台账→PC银泰」点完毫无动静（可能跑几十秒），
        # 用户不知道是死了还是在跑。
        self._action_t0 = time.time()
        self._action_name = action
        self._set_action_buttons(True, action)
        self.status.setText("正在执行「%s」…" % _ACTION_LABEL.get(action, action))
        self._worker = _QmtWorker(action, self)
        self._worker.done.connect(self._on_worker_done)
        self._worker.start()

    def _set_action_buttons(self, busy, action=None):
        """执行中禁用相关按钮并改文案，避免重复点击。"""
        pairs = ((getattr(self, "btn_prev", None), "orders_preview"),
                 (getattr(self, "btn_write", None), "orders_write"),
                 (getattr(self, "btn_req", None), "request"),
                 (getattr(self, "btn_bridge", None), "bridge"))
        for btn, act in pairs:
            if btn is None:
                continue
            btn.setEnabled(not busy)
            if busy and act == action:
                btn.setText("⏳ %s…" % _ACTION_LABEL.get(act, act))
            else:
                btn.setText(_ACTION_ORIG_TEXT.get(id(btn), btn.text()))

    def _action_done(self, action):
        """收尾：恢复按钮 + 回报耗时。"""
        self._set_action_buttons(False)
        try:
            dt = time.time() - float(getattr(self, "_action_t0", 0) or 0)
        except Exception:
            dt = 0.0
        return dt

    def _show_exec_log(self):
        """策略信号执行记录（2026-12-16）。

        以前 auto_orders 只在成功下单时更新 sent 状态，0 单那一轮什么都不留；
        现在每轮都落 data/records/auto_orders_exec.jsonl（含**具体执行时间**），
        这里展示最近若干条：时间 / 模式 / 候选 / 下单 / 跳过原因。
        """
        rows = []
        try:
            AO = _load_auto_orders()
            rows = AO.exec_log(40)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "策略信号执行记录",
                                "读取执行台账失败：%s" % str(e)[:160])
            return
        if not rows:
            QMessageBox.information(
                self, "策略信号执行记录",
                "暂无执行记录。\n\n"
                "台账文件：data/records/auto_orders_exec.jsonl\n"
                "（守护每轮跑 auto_orders 后会追加一条；当前没有记录说明还没跑过）")
            return
        lines = []
        for r in rows:
            head = "%s  %s  候选%d → 下单%d" % (
                r.get("ts") or "?", r.get("mode") or "?",
                int(r.get("candidates") or 0), int(r.get("submitted") or 0))
            sk = r.get("skipped") or []
            if sk:
                head += "  跳过%d" % len(sk)
            lines.append(head)
            if r.get("reason"):
                lines.append("    └ %s" % r.get("reason"))
            for s in sk[:3]:
                lines.append("    · %s %s：%s" % (s[0], s[1], s[2]))
            for o in (r.get("orders") or [])[:5]:
                lines.append("    ✔ %s %s %s %s股 @%s" % (
                    o.get("code"), o.get("name"), o.get("side"),
                    o.get("qty"), o.get("price")))
        QMessageBox.information(
            self, "策略信号执行记录（最近 %d 条）" % len(rows),
            "\n".join(lines))

    def _clear_target(self, kind):
        """清空委托（orders）或成交/回执（fills）；可只清 UI，或备份后连本地一起清。"""
        is_orders = kind == "orders"
        target = "orders.json" if is_orders else "fills.json"
        title = "清空委托" if is_orders else "清空成交/回执"
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText("只清空当前界面，还是连本地 %s 一起清？" % target)
        box.setInformativeText("清本地记录会先备份到 tmp/qmt_clear_<时间>/。")
        b_ui = box.addButton("仅清空界面", QMessageBox.AcceptRole)
        b_all = box.addButton("连 %s 一起清" % target, QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is b_ui:
            if is_orders:
                self.ord_tbl.setRowCount(0)
                self.seg_btns[1].setText("📋 委托 0")
            else:
                self.fill_tbl.setRowCount(0)
                self.receipt_tbl.setRowCount(0)
                self.seg_btns[2].setText("✅ 成交 0")
                self.seg_btns[3].setText("🧾 回执 0")
            self.status.setText("已清空当前界面（磁盘记录未动）")
            return
        if clicked is not b_all:
            return
        try:
            import shutil
            br = os.path.join(_REPO, "data", "qmt_bridge")
            bak = os.path.join(_REPO, "tmp", "qmt_clear_%s_%s"
                               % (time.strftime("%Y%m%d_%H%M%S"), kind))
            os.makedirs(bak, exist_ok=True)
            p = os.path.join(br, target)
            if os.path.isfile(p):
                shutil.copy2(p, os.path.join(bak, target))
            if is_orders:
                old = {}
                if os.path.isfile(p):
                    try:
                        old = json.load(open(p, encoding="utf-8")) or {}
                    except Exception:  # noqa: BLE001
                        old = {}
                with open(p, "w", encoding="utf-8") as f:
                    json.dump({"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "meta": old.get("meta") or {},
                               "orders": []}, f, ensure_ascii=False, indent=1)
                self.ord_tbl.setRowCount(0)
                self.seg_btns[1].setText("📋 委托 0")
            else:
                with open(p, "w", encoding="utf-8") as f:
                    json.dump({"fills": []}, f, ensure_ascii=False, indent=1)
                self.fill_tbl.setRowCount(0)
                self.receipt_tbl.setRowCount(0)
                self.seg_btns[2].setText("✅ 成交 0")
                self.seg_btns[3].setText("🧾 回执 0")
            self.status.setText("已清空本地 %s；备份：%s" % (target, bak))
            self.refresh(manual=True)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "清空失败", str(e))

    def request_history(self):
        self._start_action('request')

    def bridge_sim(self):
        self._start_action('bridge')
