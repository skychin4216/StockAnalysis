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
import glob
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
                             QButtonGroup, QDialog, QStackedWidget, QTextBrowser, QMenu,
                             QTabWidget, QSplitter, QComboBox)
from util.code_name import resolve_name  # 2026-12-13 统一补名
from ui.gui.sort_item import NumItem, begin_fill, enable_sort  # 2026-12-31 列排序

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


# 2026-12-30 统一巡诊前向列（paper / QMT / 竞价龙头 / 备选埋伏共用）：
# D+0~D+5 均为「入选之后当日最高涨跌%」，无 1分钟确认 / D+5收盘。
PATROL_FWD_HEAD = ["D+0 涨跌%", "D+1 涨跌%", "D+2 涨跌%", "D+3 涨跌%",
                   "D+4 涨跌%", "D+5 涨跌%", "盈亏比", "最大回撤%"]

# 2026-12-30：四类巡诊（paper / QMT / 竞价龙头 / 备选埋伏）完全同一套公共列
try:
    from review import patrol_pipelines as _PP
    PATROL_COMMON_HEAD = (["日期", "代码", "名称", "执行主体", "信号价", "分时"]
                          + _PP.TAG_HEAD + PATROL_FWD_HEAD)
except Exception:  # noqa: BLE001
    _PP = None
    PATROL_COMMON_HEAD = (["日期", "代码", "名称", "执行主体", "信号价", "分时"]
                          + ["六维", "共振", "强势", "MACD", "D型"] + PATROL_FWD_HEAD)


def _entry_price(code, day, px):
    """入选价缺失时用信号日日线收盘回填（只用<=信号日数据，不取未来）。"""
    try:
        px = float(px or 0)
    except (TypeError, ValueError):
        px = 0.0
    if px > 0:
        return px
    try:
        for b in _load_kl_code(code):
            if str(b.get('date') or '')[:10] == day:
                c = float(b.get('close') or 0)
                if c > 0:
                    return c
                break
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def _signal_time(ts):
    """分时列：盘中保留 HH:mm，盘后/无时刻的日线信号标「收盘」。"""
    hm = str(ts or '')[11:16]
    return hm if (hm and hm < '15:00') else '收盘'


def _with_signal_tags(rows):
    """在「信号价/分时」与前向列之间插入 六维/共振/强势/MACD/D型（当前最新快照五条 pipeline）。"""
    if _PP is None:
        return [list(r[:6]) + ["—"] * 5 + list(r[6:]) for r in rows]
    tags = _PP.snapshot_tags([r[1] for r in rows])
    return [list(r[:6]) + _PP.tags_for(r[1], tags) + list(r[6:]) for r in rows]


def _forward_stats(code, price, entry_time, extended=False):
    """统一巡诊前向统计：D+0~D+5 入选后最高涨跌% + 盈亏比 + 最大回撤%。

    D+0：有当日分钟线取信号时刻之后的最高价；否则回落信号日日线最高价；
         盘后入选（>=15:00）无当日入选后行情，置「—」。
    D+1~D+5：之后每根日线最高价相对入选价的涨幅，固定 5 列。
    """
    na = ['—'] * len(PATROL_FWD_HEAD)
    if not code or not price or price <= 0:
        return na
    try:
        bars = _load_kl_code(code)
        day = str(entry_time or '')[:10]
        idx = next((i for i, b in enumerate(bars)
                    if str(b.get('date') or '')[:10] == day), None)
        if idx is None:
            # 信号日无日线（非交易日/未收录）：从之后第一根起算 D+1~D+5，D+0 留空
            idx = next((i for i, b in enumerate(bars)
                        if str(b.get('date') or '')[:10] > day), None)
            if idx is None:
                return na
            fut = bars[idx: idx + 5]
            d0 = '—'
        else:
            fut = bars[idx + 1: idx + 6]     # D+1 ~ D+5
            hm = str(entry_time or '')[11:16]
            d0 = '—'
            if (not hm or hm < '15:00'):
                t0 = str(entry_time or '')[11:19].replace(":", "") if hm else "000000"
                mb = [b for b in _minute_bars(code, day)
                      if str(b.get('t') or '')[8:14] >= t0]
                hi0 = max((float(b.get('h') or 0) for b in mb), default=0.0)
                if hi0 <= 0:
                    hi0 = float(bars[idx].get('high') or 0)
                if hi0 > 0:
                    d0 = '%+.2f%%' % ((hi0 / price - 1) * 100)
        if not fut:
            return [d0] + ['—'] * (len(PATROL_FWD_HEAD) - 1)
        ds = ['%+.2f%%' % ((float(b.get('high') or 0) / price - 1) * 100)
              if float(b.get('high') or 0) > 0 else '—'
              for b in fut]
        ds += ['—'] * (5 - len(ds))
        hi = max((float(b.get('high') or 0) for b in fut), default=0.0)
        los = [float(b.get('low') or 0) for b in fut if float(b.get('low') or 0) > 0]
        lo = min(los) if los else 0.0
        gain = (hi / price - 1) * 100 if hi > 0 else 0.0
        loss = (lo / price - 1) * 100 if lo > 0 else 0.0
        ratio = gain / abs(loss) if loss < 0 else (99.99 if gain > 0 else 0)
        return [d0] + ds + ['%.2f' % ratio, '%+.2f%%' % loss if lo > 0 else '—']
    except Exception:  # noqa: BLE001
        return na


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


_PATROL_CYCLE_CACHE = {}


def _patrol_cycle_map():
    """从 data/quad_refresh/*.json 建 code -> 选股周期（短线/中线/长线/基金）映射。"""
    sig = tuple(sorted((p, os.path.getmtime(p)) for p in glob.glob(
        os.path.join(_REPO, 'data', 'quad_refresh', '*.json'))))
    if _PATROL_CYCLE_CACHE.get('sig') == sig:
        return _PATROL_CYCLE_CACHE['map']
    cmap = {}
    for p in sorted(glob.glob(os.path.join(_REPO, 'data', 'quad_refresh', '*.json'))):
        try:
            with open(p, encoding='utf-8') as f:
                d = json.load(f)
            for cyc, items in ((d.get('types') or {}).items()):
                for it in (items or []):
                    c = str(it.get('code') or '')[-6:]
                    if len(c) == 6:
                        cmap[c] = 'ETF' if cyc == '基金' else cyc
        except Exception:  # noqa: BLE001
            continue
    _PATROL_CYCLE_CACHE['sig'] = sig
    _PATROL_CYCLE_CACHE['map'] = cmap
    return cmap


def _patrol_t_mode(order=None):
    """做T单按 reason/tag 判具体 mode（短T出场/ETF反T/个股滚动T/灾难止损/解套回本等）。"""
    o = order or {}
    text = ' '.join(str(o.get(k) or '') for k in ('tag', 'source', 'reason', 'id', 'note'))
    if not (any(x in text for x in ('STEXIT', 'T_', '短T', 'ETF反T', '个股滚动T', '做T'))
            or str(o.get('source') or '').startswith('short_t')):
        return ''
    for kw, mode in (('ETF反T', '做T·ETF反T'), ('个股滚动T', '做T·个股滚动T'),
                     ('EXIT_CAP', '做T·清仓上限'), ('清仓上限', '做T·清仓上限'),
                     ('灾难止损', '做T·灾难止损'), ('解套回本', '做T·解套回本'),
                     ('APITEST', '做T·API测试'), ('停手', '做T·停手'),
                     ('短T', '做T·短T出场'), ('NET_REDUCE', '做T·净减仓'),
                     ('REVT', '做T·滚动反T')):
        if kw in text:
            return mode
    return '做T·其他'


def _patrol_cycle_of(day, code, order=None):
    """判巡诊行所属策略周期/做T模式：短线 / 中线 / 长线 / ETF / 做T·<mode> / 未标注。"""
    t_mode = _patrol_t_mode(order)
    if t_mode:
        return t_mode
    c6 = str(code or '')[-6:]
    if len(c6) == 6 and (c6[0] in '515568' or c6.startswith('15') or c6.startswith('56')):
        return 'ETF'
    cmap = _patrol_cycle_map()
    if c6 in cmap:
        return cmap[c6]
    text = ' '.join(str((order or {}).get(k) or '') for k in ('tag', 'source', 'reason', 'id'))
    if 'ETF' in text or '基金' in text or 'FUND' in text.upper():
        return 'ETF'
    for kw, cyc in (('中线', '中线'), ('长线', '长线'), ('短线', '短线'),
                    ('MID', '中线'), ('LONG', '长线'), ('SHORT', '短线')):
        if kw in text:
            return cyc
    return '未标注'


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
        when = str(o.get('ts') or o.get('archived_at') or '')[:19]
        px = _entry_price(code, when[:10], float(o.get('price') or 0))
        stats = _forward_stats(code, px, when)
        # 2026-12-25：委托 remark/id 带 B|/S| 方向前缀，剥掉后再判 pipeline，
        # 让 STEXIT（做T/解套/波段）在巡诊页同样显示「做T」而非「选股」。
        tag = str(o.get('tag') or o.get('id') or o.get('remark') or '')
        for pfx in ('BS|', 'SS|', 'B|', 'S|'):
            if tag.startswith(pfx):
                tag = tag[len(pfx):]
                break
        subject = ('可转债T+0' if tag.startswith('CB|') else
                   '远程命令' if 'FORCE' in tag else
                   '做T' if tag.startswith('STEXIT') or 'STEXIT|' in tag
                   or 'T_' in tag or '做T' in tag or tag.startswith('T|') else '选股')
        cyc = _patrol_cycle_of(when[:10], code, o)
        who = cyc if (cyc in subject or subject in cyc or cyc == '未标注') else ("%s·%s" % (subject, cyc))
        out.append([when[:10], code[-6:], resolve_name(code, fallback=o.get('name')),
                    who, ('%.3f' % px) if px else '—',
                    _signal_time(when)] + stats)
    return _with_signal_tags(out)


def _scope_patrol_rows(scope):
    """模拟盘（paper）的巡诊行（与 QMT _patrol_rows 同 14 列格式）。"""
    out = []
    seen = set()
    if scope == 'sim':
        # 策略信号执行台账：AUTO| / WBO_AUTO 的选股信号
        p = os.path.join(_REPO, 'data', 'records', 'auto_orders_exec.jsonl')
        rows = []
        if os.path.isfile(p):
            try:
                with open(p, encoding='utf-8') as f:
                    for ln in f:
                        ln = ln.strip()
                        if ln:
                            try:
                                rows.append(json.loads(ln))
                            except Exception:  # noqa: BLE001
                                pass
            except Exception:  # noqa: BLE001
                pass
        for d in reversed(rows[-40:]):
            day = str(d.get('ts') or '')[:10]
            for o in (d.get('orders') or []):
                raw = o.get('code') or ''
                code = _norm_kl_code(raw)
                if not code or code in seen:
                    continue
                seen.add(code)
                ts = str(d.get('ts') or '')[:19]
                px = _entry_price(code, day, float(o.get('price') or 0))
                stats = _forward_stats(code, px, ts)
                out.append([day, code[-6:], resolve_name(code, fallback=o.get('name')),
                            '模拟·选股信号', ('%.3f' % px) if px else '—',
                            _signal_time(ts)] + stats)
        # 2026-12-29：按周期保留的手工/自动选股巡诊信号（不再写入 PC 账户）
        pp = os.path.join(_REPO, 'data', 'records', 'paper_pick_signals.jsonl')
        if os.path.isfile(pp):
            prows = []
            try:
                with open(pp, encoding='utf-8') as f:
                    for ln in f:
                        ln = ln.strip()
                        if ln:
                            try:
                                prows.append(json.loads(ln))
                            except Exception:  # noqa: BLE001
                                pass
            except Exception:  # noqa: BLE001
                pass
            for d in reversed(prows[-80:]):
                c6 = str(d.get('code') or '')[-6:]
                per = str(d.get('period') or '—')
                key = (str(d.get('date') or ''), per, c6)
                if not c6 or key in seen:
                    continue
                seen.add(key)
                day = str(d.get('date') or str(d.get('ts') or '')[:10])
                ts = str(d.get('ts') or '')[:19]
                code = _norm_kl_code(c6)
                px = _entry_price(code, day, float(d.get('price') or 0))
                stats = _forward_stats(code, px, ts or day)
                out.append([day, c6, resolve_name(code, fallback=d.get('name')),
                            '模拟·%s选股' % per, ('%.3f' % px) if px else '—',
                            _signal_time(ts)] + stats)
    return _with_signal_tags(out)


def _paper_position_details():
    """paper 模拟盘持仓与逐票信号归因（与推送 APK 的 paper_holdings_section 同源）。

    返回 (pos, meta)：
      pos  = {6位码: {qty, cost, name, secid}}
      meta = {6位码: {buy_time, buy_price, period, pick_source, order_tag}}
    只读纸面选股/条件单/模拟成交台账，不写任何账户文件。
    """
    import json as _json
    pos, meta = {}, {}

    def _c6(raw):
        s = "".join(ch for ch in str(raw or "") if ch.isdigit())
        return s[-6:] if len(s) >= 6 else ""

    def _touch(c6, ts, px, period=None, source=None, tag=None):
        m = meta.setdefault(c6, {"buy_time": "", "buy_price": 0.0,
                                 "period": "", "pick_source": "", "order_tag": ""})
        if ts and (not m["buy_time"] or str(ts) < m["buy_time"]):
            m["buy_time"] = str(ts)[:16]
        if px and not m["buy_price"]:
            try:
                m["buy_price"] = float(px)
            except (TypeError, ValueError):
                pass
        if period and not m["period"]:
            m["period"] = str(period)
        if source and not m["pick_source"]:
            m["pick_source"] = str(source)
        if tag and not m["order_tag"]:
            m["order_tag"] = str(tag)[:40]

    try:
        from push.push_bundle import paper_holdings_section as _ph
        for r in (_ph().get("rows") or []):
            c6 = _c6(r[0])
            if c6 and int(r[2] or 0) > 0:
                pos[c6] = {"qty": int(r[2] or 0), "cost": float(r[3] or 0.0),
                           "name": r[1] or "", "secid": r[4] or ""}
    except Exception:  # noqa: BLE001
        pass
    try:
        from ui.gui.paper_monitor_tab import PaperMonitorTab
        shadow, _logs = PaperMonitorTab._shadow_data(None)
        for full, p in (shadow or {}).items():
            c6 = _c6(full)
            if c6 and int(p.get("qty") or 0) > 0 and c6 not in pos:
                pos[c6] = {"qty": int(p.get("qty") or 0), "cost": float(p.get("cost") or 0.0),
                           "name": p.get("name") or "", "secid": full}
    except Exception:  # noqa: BLE001
        pass

    def _jsonl(path, limit=400):
        out = []
        try:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    out = [ln for ln in f.read().splitlines()[-limit:] if ln.strip()]
        except Exception:  # noqa: BLE001
            return []
        return out

    for ln in _jsonl(os.path.join(_REPO, "data", "records", "paper_pick_signals.jsonl")):
        try:
            d = _json.loads(ln)
            _touch(_c6(d.get("code")), d.get("ts") or d.get("date"), d.get("price"),
                   d.get("period"), d.get("source") or "paper选股", d.get("asof"))
        except Exception:  # noqa: BLE001
            pass
    for ln in _jsonl(os.path.join(_REPO, "data", "records", "auto_orders_exec.jsonl"), 200):
        try:
            d = _json.loads(ln)
            for o in (d.get("orders") or []):
                _touch(_c6(o.get("code")), d.get("ts"), o.get("price"),
                       o.get("period"), "策略信号", o.get("id") or o.get("tag"))
        except Exception:  # noqa: BLE001
            pass
    try:
        fp = os.path.join(_REPO, "data", "qmt_bridge", "fills.json")
        if os.path.isfile(fp):
            fills = (_json.load(open(fp, encoding="utf-8")) or {}).get("fills") or []
            for r in reversed(fills):
                rm = str(r.get("remark") or "")
                if not rm.startswith(("BS|", "SS|", "AUTO|")):
                    continue
                _touch(_c6(r.get("code") or rm), r.get("ts") or r.get("time"),
                       r.get("price"), None, "模拟成交", rm[:40])
    except Exception:  # noqa: BLE001
        pass
    return pos, meta


def _find_repo():
    """定位真实仓库根（frozen exe 时 __file__ 指向打包目录，必须多候选）。"""
    try:
        from ui.paths import _find_repo_root
        r = _find_repo_root()
        if r:
            return r
    except Exception:  # noqa: BLE001
        pass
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
_README_FALLBACK = """账户管理 · 使用说明
══════════════════

【顶部状态】
  心跳　　data/qmt_bridge/live_heartbeat.json 新鲜度（>90s 说明 QMT 策略未续期，新单会被 BLOCKED）
  日志　　XtClient_FormulaOutput_*.log 最后更新时间
  总实盘闸　点击可直接勾选编辑 TRADE_LIVE 与四周期开关（与「QMT系统状态」实盘闸门同源）
  刷新　　重取持仓 / 委托 / 成交 / 回执 / 巡诊 / 策略效果

【账户切换】
  QMT / 模拟盘 两互斥；持仓表与巡诊只显示当前所选账户（PC账户已移除）。

【分段】
  持仓　　操作方式 / 适宜度 / 参数 / 备注 + 右侧 6 列归因（买入时间/买入价/持日/选股周期/信号来源/委托标记）；
  　　　　右键「🎯 选股自动单」「⚙ 做T参数」；QMT 视角显示真实持仓归因
  委托　　orders.json + 条件单执行流水
  成交　　真成交 DEAL + 模拟做T成交
  回执　　SENT/BLOCKED/EXPIRED/CANCEL_FAILED（同类折叠）+ 执行主体
  巡诊　　已迁至「自动交易 → 巡诊」下的「paper 巡诊」「QMT 巡诊」（只读信号前向效果）
  策略效果　按天数 / 方向·主体·D+5分桶 / 逐票效果 三个 Tab，支持时间段与选股周期筛选
  可转债T+0　分「可转债做T」与「可转债选股」

【任务管理】
  自动交易 → 任务管理：条件单引擎、运行控制、撤单/改单、绩效归因、日亏损熔断；
  「⚙ 自动选股配置」管执行层，选股下单参数在「工作台 → 选股 → ⚙ 下单参数」。

【重要区分】
  · QMT 策略在运行 ≠ PC 授权心跳新鲜；心跳过期时新单 fail-closed
  · SENT ≠ 成交；成交为空可能只是已报未成交，看回执
  · 清空委托/回执默认只清界面；选连本地记录一起清会先备份到 tmp/qmt_clear_<时间>/
  · 账户口径（2026-12-30）：持仓/账户 = QMT实盘 + paper模拟盘；工作台/选股/统计/策略
    只作选股过程展示与巡诊，不写账户持仓统计；做T信号/做T巡诊针对 QMT实盘持仓；
    巡诊统一放「自动交易 → 巡诊」（paper 巡诊 / QMT 巡诊），只读不写账户。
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
            json.dump({'ver': 3, 'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'data': d},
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

    def __init__(self, action, parent=None, light=False):
        super().__init__(parent)
        self.action = action
        self.light = bool(light)

    def run(self):
        try:
            if self.action == 'refresh':
                QS = _load_status()
                d = QS.collect(light=self.light)
                d['_forward'] = {
                    o.get('code'): _forward_stats(o.get('code'), o.get('price'), o.get('time'))
                    for o in (d.get('orders') or {}).get('rows') or []
                }
                d['_patrol'] = (getattr(self.parent(), '_last', None) or {}).get('_patrol') \
                    if self.light else _patrol_rows()
                if d['_patrol'] is None:
                    d['_patrol'] = _patrol_rows()
                # paper 模拟盘持仓现价在后台线程取（QMT 优先→腾讯），主线程只渲染
                try:
                    _pcodes = list(_paper_position_details()[0].keys())
                    from t import paper_data_source as _PDS
                    d['_paper_quotes'], _pqsrc = _PDS.preferred_quotes(_pcodes)
                except Exception:  # noqa: BLE001
                    d['_paper_quotes'] = {}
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


class QmtMonitorTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._action_status = ""      # 2026-12-12：动作结果文案（refresh 后补回状态栏）
        self._last_refresh_ts = 0.0
        self.acct_scope = "qmt"
        self._scope_cache = {}
        self._init_ui()
        # 2026-12-22 用户口径：exe 页面不自动刷新/不自动加载；点「🔄 刷新」才取数。
        self.status.setText("就绪 · 点击「🔄 刷新」加载最新持仓/委托/成交")

    def _load_cache_show(self):
        obj = _load_mon_cache()
        if not obj:
            self.status.setText("就绪 · 点击「🔄 刷新」加载最新持仓/委托/成交")
            return
        d = obj.get('data') or {}
        if not d:
            return
        try:
            self._render(d)
            self._last = d
            self._last_refresh_ts = 0.0
            self.status.setText("缓存 %s ｜ 点「🔄 刷新」更新" % (obj.get('saved_at') or '—'))
        except Exception as e:  # noqa: BLE001
            print('[qmt] 缓存渲染失败: %s' % e)

    def showEvent(self, e):
        super().showEvent(e)
        # 2026-12-30 用户口径：先秒显缓存，再后台轻量刷新（不解析 90MB qmt_kline_store），
        # 完成后自动更新界面；右上角「🔄 刷新」仍做全量重算。
        if self._last is None:
            self._load_cache_show()
        if not getattr(self, '_auto_bg_done', False):
            self._auto_bg_done = True
            QTimer.singleShot(1200, self._auto_bg_refresh)

    def _auto_bg_refresh(self):
        try:
            obj = _load_mon_cache() or {}
            saved = str(obj.get('saved_at') or '')
            fresh = False
            try:
                import datetime as _dt
                fresh = (time.time() - _dt.datetime.strptime(saved, '%Y-%m-%d %H:%M:%S').timestamp()) < 300
            except Exception:  # noqa: BLE001
                fresh = False
            if fresh and self._last is not None:
                self.status.setText("缓存 %s ｜ 后台轻量复核中" % saved)
            self.refresh(light=True)
        except Exception:  # noqa: BLE001
            pass

    # ── UI：扁平单页（2026-12-11 重设计）──────────────────────────
    def _init_ui(self):
        self._last = None
        self._refreshed_at = '—'
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        lay.addLayout(self._build_header())
        # 2026-12-27 用户口径：删除账户金额/持仓市值等 KPI 卡行（保留属性防刷新报错）
        self._build_kpis()
        lay.addWidget(self._build_actions())
        lay.addWidget(self._build_segments())
        self._build_views(lay)

        self.status = QLabel("就绪")
        self.status.setStyleSheet("color:#B0BEC5; font-size:15px;")
        lay.addWidget(self.status)

    def _build_header(self):
        """2026-12-29 用户口径：QMT / 模拟盘 两视角 + 心跳 / 日志 / 总实盘闸 / 使用说明 / 刷新 同一行。"""
        row = self._build_account_scope()
        row.addSpacing(8)
        self.chip_src = self._chip("数据源 —")  # 保留属性，_render 仍可写
        self.chip_hb = self._chip("心跳 —")
        self.chip_log = self._chip("日志 —")
        for c in (self.chip_hb, self.chip_log):
            row.addWidget(c)
        # 点击可直接编辑总闸 TRADE_LIVE + 四周期开关
        self.btn_live = self._btn("总实盘闸 —", "ghost")
        self.btn_live.setToolTip("点击编辑总闸 TRADE_LIVE + 四周期开关（只拦新开仓买单）")
        self.btn_live.clicked.connect(self._show_live_gate)
        row.addWidget(self.btn_live)
        row.addStretch(1)
        self.btn_readme = self._btn("📖 使用说明", "ghost")
        self.btn_readme.clicked.connect(self._show_readme)
        row.addWidget(self.btn_readme)
        self.btn_refresh = self._btn("🔄 刷新", "primary")
        self.btn_refresh.clicked.connect(lambda: self.refresh(manual=True))
        row.addWidget(self.btn_refresh)
        return row

    def _build_account_scope(self):
        """2026-12-29 用户口径：PC账户已移除，只留 QMT / 模拟盘 两账户切换按钮。"""
        row = QHBoxLayout()
        row.setSpacing(6)
        if self.acct_scope == "pc":
            self.acct_scope = "sim"
        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        self.scope_btns = {}
        for key, label in (("qmt", "QMT"), ("sim", "模拟盘")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == self.acct_scope)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#1f242b;color:#9aa0a6;border:1px solid #2b3138;"
                "border-radius:9px;padding:2px 12px;font-size:15px;}"
                "QPushButton:checked{background:#123a4d;color:#4FC3F7;border-color:#4FC3F7;"
                "font-weight:bold;}")
            b.clicked.connect(lambda _=False, k=key: self._set_scope(k))
            self.scope_group.addButton(b)
            self.scope_btns[key] = b
            row.addWidget(b)
        # 保留属性兼容旧调用，但不显示任何账户文字说明
        self.scope_note = QLabel("")
        self.scope_note.setVisible(False)
        row.addWidget(self.scope_note)
        return row

    def _set_scope(self, key):
        if key not in self.scope_btns or key == self.acct_scope:
            return
        self.acct_scope = key
        for k, b in self.scope_btns.items():
            b.setChecked(k == key)
        if isinstance(getattr(self, "_last", None), dict):
            self._render_scope(self._last)

    def _chip(self, text):
        lab = QLabel(text)
        lab.setStyleSheet(self._chip_style(True))
        return lab

    def _chip_style(self, ok):
        color = "#69F0AE" if ok else "#FF8A80"
        return ("color:%s; background:#141A24; border:1px solid #232B36;"
                "border-radius:10px; padding:2px 9px; font-size:15px;" % color)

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
            "QPushButton{background:%s;color:#FFFFFF;border:1px solid #3A4B5C;"
            "border-radius:6px;padding:4px 12px;font-size:15px;font-weight:600;}"
            "QPushButton:hover{background:%s;border-color:#5A7085;}"
            "QPushButton:disabled{background:#151A21;color:#5A636D;border-color:#232B36;}"
            % (bg, hover))
        b.setMaximumHeight(30)
        return b

    def _build_kpis(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.kpi_amt, self.kpi_amt_v, self.kpi_amt_s = self._kpi("账户金额")
        self.kpi_mv, self.kpi_mv_v, self.kpi_mv_s = self._kpi("持仓市值")
        self.kpi_pnl, self.kpi_pnl_v, self.kpi_pnl_s = self._kpi("浮动盈亏")
        self.kpi_ord, self.kpi_ord_v, self.kpi_ord_s = self._kpi("委托")
        self.kpi_fill, self.kpi_fill_v, self.kpi_fill_s = self._kpi("今日成交")
        for w in (self.kpi_amt, self.kpi_mv, self.kpi_pnl, self.kpi_ord, self.kpi_fill):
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
        t.setStyleSheet("color:#A8B6C4;font-size:15px;")
        val = QLabel("—")
        val.setStyleSheet("color:#F2F6FA;font-size:18px;font-weight:bold;")
        sub = QLabel("")
        sub.setStyleSheet("color:#8A9BAE;font-size:15px;")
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
            lab.setStyleSheet("color:#C5D0DC;font-size:15px;font-weight:bold;")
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
        for i, label in enumerate(("📦 持仓", "📋 委托", "✅ 成交", "🧾 回执", "📊 策略效果", "💴 可转债T+0")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName("segBtn")
            b.setStyleSheet(
                "QPushButton#segBtn{background:transparent;color:#8A8F98;border:none;"
                "border-bottom:2px solid transparent;padding:6px 16px;font-size:15px;}"
                "QPushButton#segBtn:hover{color:#CFD8E3;}"
                "QPushButton#segBtn:checked{color:#4FC3F7;border-bottom:2px solid #4FC3F7;"
                "font-weight:bold;}")
            b.clicked.connect(lambda _=False, i=i: self.stack.setCurrentIndex(i))
            self.seg_group.addButton(b, i)
            self.seg_btns.append(b)
            h.addWidget(b)
        h.addStretch(1)
        self.seg_btns[0].setChecked(True)
        # 2026-12-29：账户维度过滤改由顶部「QMT / 模拟盘」两互斥控件统一承担，
        # 本行不再重复放 4 个 chips；保留属性以兼容旧调用。
        self.pos_row_filter = "all"
        self._pos_color_of = None
        self._pos_rows_cache = []
        self.filter_btns = []
        return bar

    def _build_views(self, lay):
        self.stack = QStackedWidget()
        # 2026-12-25 修：证券代码 / 股票名称 / 持仓 / 可用 / 成本 / 现价 … 各自独立成列，不合并
        self.pos_tbl = self._mk_table(
            ["证券代码", "股票名称", "持仓", "可用", "成本", "现价", "市值",
             "浮动盈亏", "盈亏%", "今日涨跌", "来源",
             "买入时间", "买入价", "持日", "选股周期", "信号来源", "委托标记"])
        self.ord_tbl = self._mk_table(
            ["委托时间", "证券代码", "股票名称", "买卖", "委托价", "委托量",
             "已成交", "委托金额", "状态", "标记", "备注"] + PATROL_FWD_HEAD)
        self.fill_tbl = self._mk_table(
            ["成交时间", "证券代码", "股票名称", "方向", "成交价", "数量", "触发方式", "执行主体"])
        self.receipt_tbl = self._mk_table(
            ["时间", "证券代码", "股票名称", "状态", "方向", "价格", "数量", "原因", "执行主体"])
        self.patrol_tbl = self._mk_table(PATROL_COMMON_HEAD)
        # 2026-12-25：账户管理双击股票 → 与持仓页一致的做T参数弹窗（含当天预测/走势/回溯）
        # 2026-12-31：持仓/委托/成交/回执/巡诊表均可点表头排序（数值列按数值、空值排后）
        for _t in (self.pos_tbl, self.ord_tbl, self.fill_tbl, self.receipt_tbl, self.patrol_tbl):
            enable_sort(_t)
        self.pos_tbl.setToolTip("点表头按价格/涨跌/盈亏/买入时间等排序；双击或右键打开做T参数 / 选股自动单")
        self.pos_tbl.itemDoubleClicked.connect(self._open_t_profile_row)
        # 2026-12-27 用户口径：账户管理→持仓表右键「选股自动单」（条件单）
        self.pos_tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.pos_tbl.customContextMenuRequested.connect(self._on_pos_context_menu)
        # 2026-12-18：策略信号效果（QMT 委托 = 策略信号；生成后涨跌 + 中性区间 ±1% 忽略）
        self.ev_tbl = self._mk_table(
            ["周期", "样本n", "涨(对)", "平(忽略)", "跌(错)", "有效胜率%",
             "均涨%", "均跌%", "盈亏比", "均值%", "期望%"])
        self.ev_side_tbl = self._mk_table(
            ["方向/执行主体", "n", "D+1有效胜率%", "D+1均值%", "D+5有效胜率%", "D+5均值%", "D+5盈亏比"])
        self.ev_code_tbl = self._mk_table(
            ["代码", "名称", "选股周期", "信号数", "买/卖", "D+1有效胜率%", "D+1均值%",
             "D+5有效胜率%", "D+5均值%", "D+5盈亏比", "D+1~5有利均%",
             "做T信号数", "做T成功率%", "选股次数", "选股成功率%"])
        self.ev_bucket_tbl = self._mk_table(["D+5 分桶", "只数", "占比%"])
        self._patrol_rows_cache = []
        self.patrol_group = "code"
        self.patrol_cycles = set()
        # 2026-12-30：巡诊迁至「自动交易→巡诊」，本页仅保留 持仓/委托/成交/回执 + 策略效果/可转债
        for t in (self.pos_tbl, self.ord_tbl, self.fill_tbl, self.receipt_tbl):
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
                grp.addSpacing(12)
                self.patrol_cycle_btns = {}
                for cyc in ("短线", "中线", "长线", "ETF"):
                    b = QPushButton(cyc)
                    b.setCheckable(True)
                    b.clicked.connect(lambda _=False, k=cyc: self._toggle_patrol_cycle(k))
                    self.patrol_cycle_btns[cyc] = b
                    grp.addWidget(b)
                b_all = QPushButton("全部策略")
                b_all.clicked.connect(lambda _=False: self._reset_patrol_cycles())
                grp.addWidget(b_all)
                grp.addStretch(1)
                v.addLayout(grp)
            if t is self.receipt_tbl:
                self.receipt_merge_chk = QCheckBox("合并同类回执")
                self.receipt_merge_chk.setChecked(True)
                self.receipt_merge_chk.stateChanged.connect(lambda _s: self._render(self._last or {}))
                v.addWidget(self.receipt_merge_chk)
            v.addWidget(t)
            self.stack.addWidget(page)
        # 2026-12-27：策略效果 4 表改为「分段 Tab + 可拖分隔线」，并加选股周期/时间段/删行/清空
        ev_page = QWidget()
        ev = QVBoxLayout(ev_page)
        ev.setContentsMargins(0, 4, 0, 0)
        self.ev_summary = QLabel("策略效果：等待统计…")
        self.ev_summary.setWordWrap(True)
        self.ev_summary.setStyleSheet("color:#CFD8E3;font-size:15px;")
        ev.addWidget(self.ev_summary)
        ev_ctrl = QHBoxLayout()
        ev_ctrl.setSpacing(6)
        ev_ctrl.addWidget(QLabel("时间段"))
        self.ev_range = QComboBox()
        self.ev_range.addItems(["全部", "近7日", "近30日", "近90日"])
        self.ev_range.currentIndexChanged.connect(lambda _i: self._render_signal_eval(self._ev_full))
        ev_ctrl.addWidget(self.ev_range)
        ev_ctrl.addWidget(QLabel("选股周期"))
        self.ev_cycle = QComboBox()
        self.ev_cycle.addItems(["全部", "短线", "中线", "长线", "ETF", "基金"])
        self.ev_cycle.currentIndexChanged.connect(lambda _i: self._render_signal_eval(self._ev_full))
        ev_ctrl.addWidget(self.ev_cycle)
        b_del = QPushButton("🗑 删除选中行")
        b_del.clicked.connect(self._ev_delete_selected)
        b_clr = QPushButton("🧹 清空")
        b_clr.clicked.connect(self._ev_clear)
        ev_ctrl.addWidget(b_del); ev_ctrl.addWidget(b_clr)
        ev_ctrl.addStretch(1)
        ev.addLayout(ev_ctrl)
        self.ev_tabs = QTabWidget()
        # ① 按天数（D+0..D+10）
        self.ev_tabs.addTab(self.ev_tbl, "📅 按天数 D+0~D+10")
        # ② 方向/执行主体 + D+5 分桶（可自由拖动分隔线）
        sp_side = QSplitter(Qt.Vertical)
        sp_side.addWidget(self.ev_side_tbl)
        sp_side.addWidget(self.ev_bucket_tbl)
        sp_side.setSizes([260, 200])
        self.ev_tabs.addTab(sp_side, "⚖ 方向·主体·D+5分桶")
        # ③ 逐票效果（含选股周期列，支持时间段/周期筛选与删行）
        self.ev_tabs.addTab(self.ev_code_tbl, "🔎 逐票效果（含周期）")
        ev.addWidget(self.ev_tabs, 1)
        self.stack.addWidget(ev_page)
        # 2026-12-19：可转债 T+0 信号效果（WBO_CB）——止盈+2%/止损-3%，重点统计做T成功率与盈亏比
        cb_page = QWidget()
        cb = QVBoxLayout(cb_page)
        cb.setContentsMargins(0, 4, 0, 0)
        self.cb_summary = QLabel("可转债T+0：等待统计…")
        self.cb_summary.setWordWrap(True)
        self.cb_summary.setStyleSheet("color:#CFD8E3;font-size:15px;")
        self.cb_code_tbl = self._mk_table(
            ["代码", "名称", "信号数", "T+0成功率%", "T+0均值%", "T+0盈亏比", "D+1%", "D+5%"])
        self.cb_detail_tbl = self._mk_table(
            ["日期", "代码", "名称", "方向", "建仓价", "数量", "观察/实盘", "T+0结果", "有利%", "不利%"])
        cb_tabs = QTabWidget()
        cb_t0 = QWidget()
        cb_t0_lay = QVBoxLayout(cb_t0)
        cb_t0_lay.setContentsMargins(0, 2, 0, 0)
        cb_t0_lay.addWidget(self.cb_summary)
        cb_t0_lay.addWidget(self.cb_code_tbl, 2)
        cb_t0_lay.addWidget(self.cb_detail_tbl, 3)
        cb_pick = QWidget()
        cb_pick_lay = QVBoxLayout(cb_pick)
        cb_pick_lay.setContentsMargins(0, 2, 0, 0)
        self.cb_pick_summary = QLabel("可转债选股：加载中…")
        self.cb_pick_summary.setWordWrap(True)
        self.cb_pick_summary.setStyleSheet("color:#CFD8E3;font-size:15px;")
        self.cb_pick_tbl = self._mk_table(
            ["日期", "代码", "名称", "环节", "状态", "触发方式", "说明"])
        cb_pick_lay.addWidget(self.cb_pick_summary)
        cb_pick_lay.addWidget(self.cb_pick_tbl, 1)
        cb_tabs.addTab(cb_t0, "⚡ 可转债做T（T+0）")
        cb_tabs.addTab(cb_pick, "🎯 可转债选股")
        cb.addWidget(cb_tabs)
        self.stack.addWidget(cb_page)
        lay.addWidget(self.stack, 1)

    def show_task_segment(self):
        """2026-12-27：任务管理已提升为「自动交易 → 任务管理」独立二级页，本页不再内嵌。"""
        return False

    def _open_t_profile_row(self, item):
        """账户管理持仓表双击 → 打开做T参数（复用持仓页弹窗：预测区间/走势/回溯）。"""
        try:
            tbl = item.tableWidget() if hasattr(item, "tableWidget") else None
            row = item.row() if hasattr(item, "row") else -1
            if tbl is None or row < 0 or tbl.item(row, 0) is None:
                return
            raw = str(tbl.item(row, 0).text() or "")
            code6 = "".join(ch for ch in raw if ch.isdigit())[-6:]
            if len(code6) != 6:
                return
            from ui.gui.holdings_merged_tab import open_t_profile_dialog
            open_t_profile_dialog(self, code6)
        except Exception as e:  # noqa: BLE001
            print("[qmt] 打开做T参数失败: %s" % e)

    def _on_pos_context_menu(self, pos):
        """账户管理持仓表右键：选股自动单（条件单）/ 做T参数。"""
        it = self.pos_tbl.itemAt(pos)
        if it is None or it.row() < 0:
            return
        row = it.row()
        raw = str(self.pos_tbl.item(row, 0).text() or "")
        c6 = "".join(ch for ch in raw if ch.isdigit())[-6:]
        if len(c6) != 6:
            return
        name = str(self.pos_tbl.item(row, 1).text() or "") if self.pos_tbl.columnCount() > 1 else ""
        menu = QMenu(self)
        a_order = menu.addAction("🎯 选股自动单（条件单）…")
        a_tprof = menu.addAction("⚙ 做T参数…")
        a_seek = menu.addAction("📤 寻找机会卖出（≥2% 拐点）…")
        act = menu.exec_(self.pos_tbl.viewport().mapToGlobal(pos))
        if act == a_seek:
            try:
                from t import seek_sell as _SS
                cur = _SS.active(c6)
                _SS.set_intent(c6, not bool(cur), float(cur.get("min_gain_pct") or 2.0))
                QMessageBox.information(self, "寻找机会卖出",
                                        _SS.status_line(c6) or "已解除寻找机会卖出意图")
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "设置失败", str(e)[:160])
        elif act == a_order:
            try:
                from ui.gui.holdings_merged_tab import open_holding_auto_order_dialog
                full = c6 + (".SH" if c6[0] in "569" else ".SZ")
                open_holding_auto_order_dialog(self, full, name)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "打开失败", str(e)[:160])
        elif act == a_tprof:
            try:
                from ui.gui.holdings_merged_tab import open_t_profile_dialog
                open_t_profile_dialog(self, c6)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "打开失败", str(e)[:160])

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
                         "font-size:15px;padding:6px;}")
        v.addWidget(tb, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = self._btn("关闭", "ghost")
        b.clicked.connect(dlg.accept)
        row.addWidget(b)
        v.addLayout(row)
        dlg.exec_()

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
        t.setStyleSheet(
            "QTableWidget{background:#141A24;alternate-background-color:#171E28;"
            "color:#E6EDF3;gridline-color:#2A3542;border:1px solid #232B36;font-size:15px;}"
            "QTableWidget::item{color:#E6EDF3;padding:4px;}"
            "QHeaderView::section{background:#1B2733;color:#DCE6F0;font-weight:bold;"
            "font-size:15px;padding:5px;border:1px solid #2A3542;}")
        return t

    def _set_pos_filter(self, key):
        """账户维度过滤：只作用于「持仓」表。"""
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
        sc = (getattr(self, "_scope_cache", {}) or {}).get(self.acct_scope) or {}
        pos_rows = sc.get("pos_rows") or []
        self._pos_rows_cache = pos_rows
        self._fill_table(self.pos_tbl, pos_rows,
                         getattr(self, "_pos_color_of", None))
        self.seg_btns[0].setText("📦 持仓 %d" % len(pos_rows))

    def _set_patrol_group(self, key):
        """巡诊按时间 / 按代码分组切换（同一只票的历史 D+0/D+5 放一起看）。"""
        self.patrol_group = key
        self.patrol_time_btn.setChecked(key == "time")
        self.patrol_code_btn.setChecked(key == "code")
        self._render_patrol()

    def _toggle_patrol_cycle(self, cyc):
        """短线/中线/长线/ETF 多选过滤（同时显示勾选的策略；全不选=全部）。"""
        if cyc in self.patrol_cycles:
            self.patrol_cycles.discard(cyc)
        else:
            self.patrol_cycles.add(cyc)
        for k, b in (getattr(self, "patrol_cycle_btns", {}) or {}).items():
            b.setChecked(k in self.patrol_cycles)
        self._render_patrol()

    def _reset_patrol_cycles(self):
        self.patrol_cycles.clear()
        for b in (getattr(self, "patrol_cycle_btns", {}) or {}).values():
            b.setChecked(False)
        self._render_patrol()

    def _render_patrol(self):
        sc = (getattr(self, "_scope_cache", {}) or {}).get(self.acct_scope) or {}
        rows = list(sc.get("patrol_rows") or getattr(self, "_patrol_rows_cache", []) or [])
        if self.patrol_group == "code" and rows:
            # 2026-12-24 用户口径：按入选日分隔，同一天同一只票只占一行，
            # D+1~D+5 列更新入选后的价格与涨跌幅，不再逐笔重复刷屏。
            seen = set()
            out = []
            for r in rows:
                key = (str(r[0]), str(r[1]))
                if key in seen:
                    continue
                seen.add(key)
                out.append(r)
            rows = out
        if getattr(self, "patrol_cycles", None) and rows:
            rows = [r for r in rows if len(r) > 5 and str(r[5]) in self.patrol_cycles]
        self._fill_table(self.patrol_tbl, rows)

    def _live_gate_status(self):
        try:
            from live import live_trade_switch as _lts
            return _lts.status()
        except Exception:  # noqa: BLE001
            env_live = (os.environ.get("TRADE_LIVE") or "").strip() in ("1", "true", "yes")
            return {"TRADE_LIVE": env_live, "periods": {}, "effective": {}, "note": ""}

    def _show_live_gate(self):
        """2026-12-27 用户口径：点击「总实盘闸」直接勾选编辑（与 QMT系统状态 同源）。"""
        st = self._live_gate_status()
        periods = st.get("periods") or st.get("sub") or {}
        dlg = QDialog(self)
        dlg.setWindowTitle("实盘闸门设置")
        dlg.resize(460, 260)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)
        checks = {}
        cb_all = QCheckBox("总闸 TRADE_LIVE（关闭时所有真实报单都不允许）")
        cb_all.setChecked(bool(st.get("TRADE_LIVE")))
        v.addWidget(cb_all)
        checks["TRADE_LIVE"] = cb_all
        for key, label in (("LIVE_SHORT", "短线"), ("LIVE_MID", "中线"),
                           ("LIVE_LONG", "长线"), ("LIVE_FUND", "基金")):
            c = QCheckBox("周期 %s" % label)
            c.setChecked(bool(periods.get(key[5:].lower())))
            v.addWidget(c)
            checks[key] = c
        v.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        b_ok = self._btn("💾 保存", "primary")
        b_cancel = self._btn("取消", "ghost")
        row.addWidget(b_ok)
        row.addWidget(b_cancel)
        v.addLayout(row)

        def _save():
            try:
                from live import live_trade_switch as _lts
                _lts.set_flags({k: c.isChecked() for k, c in checks.items()})
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "保存失败", str(e)[:160])
                return
            if isinstance(getattr(self, "_last", None), dict):
                self._render(self._last)
            dlg.accept()
        b_ok.clicked.connect(_save)
        b_cancel.clicked.connect(dlg.reject)
        dlg.exec_()

    def _fill_table(self, table, rows, color_of=None):
        # 2026-12-31：填表期间关排序防串行，填完恢复当前排序；NumItem 按数值排（价格/盈亏/涨跌/买入时间）
        done = begin_fill(table)
        table.setRowCount(0)
        for r in rows:
            i = table.rowCount()
            table.insertRow(i)
            for j, v in enumerate(r):
                it = NumItem("" if v is None else str(v))
                it.setTextAlignment(Qt.AlignCenter)
                if color_of:
                    c = color_of(j, v, r)
                    if c:
                        it.setForeground(QBrush(QColor(c)))
                table.setItem(i, j, it)
        done()
        if rows and not table.property("_col_width_init"):
            table.resizeColumnsToContents()
            table.setProperty("_col_width_init", True)

    def refresh(self, manual=False, light=False):
        if self._worker is not None and self._worker.isRunning():
            self.status.setText("刷新中…（上一轮尚未完成）")
            return
        self.status.setText("后台轻量刷新中…（已显示缓存）" if light else "正在刷新持仓/委托/成交…")
        # 2026-12-23 移除 processEvents() 嵌套事件循环（点击重入/卡顿来源）
        self._worker = _QmtWorker('refresh', self, light=light)
        self._worker._light = bool(light)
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
        if getattr(self._worker, '_light', False):
            self.status.setText("后台已更新 %s ｜ 点「🔄 刷新」全量重算" %
                                time.strftime('%H:%M:%S'))

    def _ev_delete_selected(self):
        """删除当前策略效果 Tab 中选中行（仅当前视图，刷新/筛选后恢复）。"""
        cur = getattr(self, "ev_tabs", None)
        w = cur.currentWidget() if cur else None
        tables = (([w] if isinstance(w, QTableWidget) else []) +
                  (list(w.findChildren(QTableWidget)) if w is not None else [])
                  or [self.ev_code_tbl])
        removed = 0
        for t in tables:
            rows = sorted({i.row() for i in t.selectedIndexes()}, reverse=True)
            for r in rows:
                t.removeRow(r)
            removed += len(rows)
        if removed:
            self._ev_deleted = int(getattr(self, "_ev_deleted", 0)) + removed
            self.ev_summary.setText((self.ev_summary.text() or "").split(" ｜已隐藏")[0]
                                    + " ｜已隐藏 %d 行（刷新恢复）" % self._ev_deleted)

    def _ev_clear(self):
        """清空当前策略效果 Tab（或全部策略效果表，刷新后恢复）。"""
        cur = getattr(self, "ev_tabs", None)
        w = cur.currentWidget() if cur else None
        tables = (([w] if isinstance(w, QTableWidget) else []) +
                  (list(w.findChildren(QTableWidget)) if w is not None else [])
                  or [self.ev_tbl, self.ev_side_tbl, self.ev_code_tbl, self.ev_bucket_tbl])
        for t in tables:
            t.setRowCount(0)
        self.ev_summary.setText("策略效果已清空（点页面「🔄 刷新」恢复统计）")

    def _render_signal_eval(self, ev):
        """渲染策略效果表（2026-12-27：分段 Tab + 时间段/选股周期筛选 + 删行/清空）。"""
        if not isinstance(ev, dict):
            return
        self._ev_full = ev
        if ev.get("error"):
            self.ev_summary.setText("策略效果统计失败：%s" % str(ev.get("error"))[:160])
            return
        neut = ev.get("neutral_pct")
        sc = ev.get("side_counts") or {}
        win = ev.get("window") or {}
        # 时间段 + 选股周期筛选（基于 samples 明细）
        rng = getattr(self, "ev_range", None)
        cyc = getattr(self, "ev_cycle", None)
        rkey = rng.currentText() if rng else "全部"
        ckey = cyc.currentText() if cyc else "全部"
        samples = list(ev.get("samples") or [])
        if rkey != "全部" and samples:
            import datetime as _dt
            days = sorted({str(s.get("day") or "")[:10] for s in samples if s.get("day")})
            n_day = {"近7日": 7, "近30日": 30, "近90日": 90}.get(rkey, 0)
            if days and n_day:
                end = _dt.date.fromisoformat(days[-1])
                lo = (end - _dt.timedelta(days=n_day)).isoformat()
                samples = [s for s in samples if str(s.get("day") or "")[:10] >= lo]
        if ckey != "全部" and samples:
            samples = [s for s in samples if s.get("cycle") == ckey]
        code_cycles = {}
        for s in samples:
            cc = s.get("cycle") or "未标注"
            code_cycles.setdefault(s.get("code"), set()).add(cc)
        self.ev_summary.setText(
            "QMT 委托 = 策略信号｜买入看涨 / 卖出看跌；中性 ±%.1f%% 忽略｜"
            "全量 %d 笔（买 %d / 卖 %d）｜筛选[%s / %s] %d 笔｜%s ~ %s｜生成 %s"
            % (float(neut or 1.0), int(ev.get("sample_n") or 0),
               int(sc.get("买入信号") or 0), int(sc.get("卖出信号") or 0),
               rkey, ckey, len(samples),
               win.get("first") or "—", win.get("last") or "—",
               (ev.get("generated_at") or "—")[11:]))
        self.seg_btns[4].setText("📊 策略效果 %d" % int(ev.get("sample_n") or 0))

        def _n(v, fmt="%+.2f", none="—"):
            if v is None:
                return none
            try:
                return fmt % float(v)
            except Exception:  # noqa: BLE001
                return str(v)

        hz = ev.get("horizons") or {}
        rows = []
        for h in ("D+0", "D+1", "D+2", "D+3", "D+4", "D+5", "D+10"):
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

        # 逐票效果（含选股周期列）：按 D+5 均值、D+1 均值排序，支持时间段/周期筛选
        crows = []
        allowed = {s.get("code") for s in samples} if (rkey != "全部" or ckey != "全部") else None
        for code, c in (ev.get("by_code") or {}).items():
            if not isinstance(c, dict):
                continue
            if allowed is not None and code not in allowed:
                continue
            d1 = c.get("D+1") or {}
            d5 = c.get("D+5") or {}
            nm = resolve_name(code, fallback=c.get("name"), strict=False)
            cyc_txt = "/".join(sorted(code_cycles.get(code) or ())) or "未标注"
            crows.append((code, (nm if nm and nm != code else c.get("name") or code),
                          cyc_txt,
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
            return (_num(row[8]), _num(row[6]), int(row[3] or 0))
        crows.sort(key=_sort_key, reverse=True)
        self._fill_table(self.ev_code_tbl, crows)

        bk_h = next((h for h in (5, 3, 10, 1) if hz.get("buckets_D+%d" % h)), None)
        bk = hz.get("buckets_D+%d" % bk_h) if bk_h else {}
        self.ev_bucket_tbl.setHorizontalHeaderLabels(
            ["D+%d 分桶" % (bk_h or 5), "只数", "占比%"])
        # 四张表统一列宽基线，视觉上对齐（用户拖动后保留各自宽度）
        for _t in (self.ev_tbl, self.ev_side_tbl, self.ev_code_tbl, self.ev_bucket_tbl):
            _t.horizontalHeader().setDefaultSectionSize(110)
        brows = []
        for key, label in (("big_up_ge5", "大涨 ≥+5%"), ("small_up", "小涨 +1~5%"),
                           ("flat", "平 ±%.1f%%（忽略）" % float(neut or 1.0)),
                           ("small_down", "小跌 -5~-1%"), ("big_down_le_m5", "大跌 ≤-5%")):
            v = (bk or {}).get(key) or {}
            brows.append([label, v.get("count", 0) if bk else "—", _n(v.get("pct"), "%.1f")])
        self._fill_table(self.ev_bucket_tbl, brows)
        self._align_eval_widths()

    def _align_eval_widths(self):
        """策略效果 4 张表总宽度对齐（避免长短不一、分桶文字被截断）。"""
        tabs = [self.ev_tbl, self.ev_side_tbl, self.ev_code_tbl, self.ev_bucket_tbl]
        specs = []
        for t in tabs:
            hh = t.horizontalHeader()
            ws = [max(95, hh.sectionSize(i)) for i in range(t.columnCount())]
            specs.append((t, ws))
        if not specs:
            return
        total = max(sum(ws) for _, ws in specs)
        total = max(1300, min(total, 2200))
        for t, ws in specs:
            hh = t.horizontalHeader()
            cur = float(sum(ws)) or 1.0
            for i, w in enumerate(ws):
                hh.resizeSection(i, max(95, int(round(w * total / cur))))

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
        self.seg_btns[5].setText("💴 可转债T+0 %d" % int(res.get("sample_n") or 0))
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
        self._render_cb_picks()

    def _render_cb_picks(self):
        """可转债选股记录：cb_export.json 候选池 + cb_state.json 已买 + cb_signals.json 信号。"""
        try:
            br = os.path.join(_REPO, 'data', 'qmt_bridge')
            def _jload(name):
                p = os.path.join(br, name)
                if os.path.isfile(p):
                    with io.open(p, encoding='utf-8') as f:
                        return json.load(f) or {}
                return {}
            exp = _jload('cb_export.json')
            state = _jload('cb_state.json')
            sig = _jload('cb_signals.json')
            asof = str(exp.get('asof') or state.get('day') or '—')[:10]
            codes = exp.get('codes') or {}
            bought = state.get('last_ts') or {}
            sigs = sig.get('signals') or []
            rows = []
            for code, obj in codes.items():
                det = (obj.get('get_instrument_detail') or {}) if isinstance(obj, dict) else {}
                nm = det.get('InstrumentName') or (obj.get('name') if isinstance(obj, dict) else '') or code
                rows.append([asof, code, nm, '选股候选',
                             '已买' if code in bought else '候选',
                             'QMT CB_EXPORT', '可转债池 %d/%d 只' %
                             (int(exp.get('count') or 0), int(exp.get('total_codes') or 0))])
            for s in sigs:
                if isinstance(s, dict):
                    rows.append([str(s.get('asof') or asof)[:10], s.get('code') or '—',
                                 s.get('name') or '—', '选股信号',
                                 s.get('live') and '实盘' or '观察',
                                 s.get('source') or 'WBO_CB', str(s.get('reason') or '')[:80]])
            if not rows:
                rows.append(['—', '—', '—', '无记录', '—', '—',
                             'WBO_CB 暂未产出选股信号（cb_export/cb_signals 为空）'])
            self.cb_pick_summary.setText(
                "可转债选股｜候选池 %d 只、已买 %d 只、信号 %d 条｜asof %s｜"
                "与「可转债做T（T+0）」分开统计" %
                (len(codes), len(bought), len(sigs), asof))
            self._fill_table(self.cb_pick_tbl, rows)
        except Exception as _e:  # noqa: BLE001
            self.cb_pick_summary.setText("可转债选股读取失败：%s" % str(_e)[:120])

    def _scope_payloads(self, d, ctx):
        """按 QMT / 模拟盘 分别组装持仓、巡诊与金额。"""
        all_pos = d.get('positions') or []
        all_attr = d.get('pos_patrol') or []
        is_qmt = lambda r: bool(r.get('real')) or 'QMT' in str(r.get('source') or '')
        qmt_pos = [p for p in all_pos if is_qmt(p)]
        qmt_attr = [r for r in all_attr if is_qmt(r)]
        pm = d.get('positions_meta') or {}

        def _attr_map(rows):
            m = {}
            for r in rows:
                c = str(r.get('code') or '')[-6:]
                if c:
                    m[c] = r
            return m
        qmt_amap = _attr_map(qmt_attr)

        def pos_row(p, src=None, amap=None):
            a = (amap or {}).get(str(p.get('code') or '')[-6:]) or {}
            return ([p['code'], p['name'], p['qty'], p['can_use'],
                     '%.3f' % p['avg'], '%.3f' % p['price'], '%.0f' % p['mkt_val'],
                     '%+.2f' % p['pnl'], '%+.2f%%' % p['pnl_pct'], '%+.2f%%' % p['chg_pct'],
                     src or p['source'],
                     a.get('buy_time') or '—',
                     ('%.3f' % a['buy_price']) if a.get('buy_price') else '—',
                     '-' if a.get('hold_days') is None else a['hold_days'],
                     a.get('period') or '—', a.get('pick_source') or '—',
                     a.get('order_tag') or '—'], p.get('source') or '')

        out = {
            'qmt': {
                'pos_rows': [pos_row(p, amap=qmt_amap)[0] for p in qmt_pos],
                'patrol_rows': list(d.get('_patrol') or []),
                'amount': sum(float(p.get('mkt_val') or 0) for p in qmt_pos),
                'amount_sub': "QMT %s · 现金未导出" % (pm.get('account') or '—'),
                'mv': sum(float(p.get('mkt_val') or 0) for p in qmt_pos),
                'pnl': sum(float(p.get('pnl') or 0) for p in qmt_pos),
                'cost': sum(float(p.get('avg') or 0) * float(p.get('qty') or 0) for p in qmt_pos),
                'ord_n': len(ctx['orows']), 'ord_sub': "待执行 %d" % ctx['pend'],
                'fill_n': ctx['today_deal'], 'fill_sub': "累计成交 %d · 回执 %d" % (ctx['deals_n'], ctx['receipts_n']),
                'note': "QMT 账户",
                'meta_tip': ctx['_meta_tip'],
            },
        }
        # 模拟账户：paper 纸面持仓（与 APK 推送同源）+ 实时价/盈亏/信号归因
        sim_pos, sim_meta = _paper_position_details()
        pq = (ctx or {}).get('_paper_quotes') or {}
        if not pq:
            try:
                from t import paper_data_source as _PDS
                pq = _PDS.qmt_quotes(list(sim_pos.keys())) or {}
            except Exception:  # noqa: BLE001
                pq = {}

        def _paper_quote(code, secid):
            for k in (code, secid, ('sh' + code if code[0] in '569' else 'sz' + code)):
                v = pq.get(k)
                if isinstance(v, dict) and float(v.get('price') or 0) > 0:
                    return v
            return {}

        srows, smv, spnl, scost = [], 0.0, 0.0, 0.0
        for code, p in sorted(sim_pos.items()):
            qty = int(p.get('qty') or 0)
            cost = float(p.get('cost') or 0)
            if qty <= 0:
                continue
            q = _paper_quote(code, p.get('secid') or '')
            cur = float(q.get('price') or 0) or cost
            mv = qty * cur
            pnl = (cur - cost) * qty
            smv += mv
            scost += qty * cost
            spnl += pnl
            m = sim_meta.get(code) or {}
            bt = str(m.get('buy_time') or '')
            bp = float(m.get('buy_price') or 0) or cost
            try:
                hd = int((time.mktime(time.strptime(time.strftime('%Y-%m-%d'), '%Y-%m-%d')) -
                          time.mktime(time.strptime(bt[:10], '%Y-%m-%d'))) / 86400) if bt else '-'
            except Exception:  # noqa: BLE001
                hd = '-'
            nm = resolve_name(code, fallback=p.get('name') or code, strict=False)
            srows.append([code, nm, qty, qty, '%.3f' % cost, '%.3f' % cur,
                          '%.0f' % mv, '%+.2f' % pnl,
                          ('%+.2f%%' % ((cur / cost - 1) * 100)) if cost > 0 else '—',
                          ('%+.2f%%' % float(q['chg_pct'])) if q.get('chg_pct') else '—',
                          '模拟盘·paper', bt or '—',
                          ('%.3f' % bp) if bp > 0 else '—', hd,
                          m.get('period') or '—', m.get('pick_source') or '—',
                          m.get('order_tag') or '—'])
        try:
            from ui import auto_jobs as AJ
            acc = AJ.JobEngine('paper', dry_run=True).account() or {}
            base_cash = float(acc.get('cash') or 0) or 200000.0
        except Exception:  # noqa: BLE001
            base_cash = 200000.0
        sim_cash = max(0.0, base_cash - scost)
        sim_total = sim_cash + smv
        try:
            from ui.gui.paper_monitor_tab import PaperMonitorTab
            _shadow_pos, sim_logs = PaperMonitorTab._shadow_data(None)
        except Exception:  # noqa: BLE001
            sim_logs = []
        out['sim'] = {
            'pos_rows': srows,
            'patrol_rows': _scope_patrol_rows('sim'),
            'amount': sim_total,
            'amount_sub': "可用 %s" % _fmt_money(sim_cash),
            'mv': smv, 'pnl': spnl, 'cost': scost,
            'ord_n': len(sim_logs), 'ord_sub': "策略信号",
            'fill_n': sum(1 for r in sim_logs if str(r.get('side') or '') == 'buy'),
            'fill_sub': "买入信号 %d" % sum(1 for r in sim_logs if str(r.get('side') or '') == 'buy'),
            'note': "模拟盘·paper",
            'meta_tip': "paper 模拟账户：选股信号纸面持仓（与 APK 同源，QMT 实时价优先），与 QMT 真账户分离。",
        }
        return out

    def _render_scope(self, d, ctx=None):
        """按当前三账户视角渲染金额 / 市值 / 持仓 / 巡诊。"""
        d = d if isinstance(d, dict) else {}
        if ctx is None:
            orows = ((d.get('orders') or {}).get('rows') or [])
            frows = ((d.get('fills') or {}).get('rows') or [])
            pm = d.get('positions_meta') or {}
            _today = time.strftime("%Y-%m-%d")
            ctx = {
                'orows': orows, 'frows': frows, 'pend': sum(1 for o in orows if o.get('status') == '待执行'),
                'today_deal': sum(1 for f in frows if str(f.get('status') or '').startswith('DEAL')
                                  and str(f.get('time') or '')[:10] == _today),
                'deals_n': sum(1 for f in frows if str(f.get('status') or '').startswith('DEAL')),
                'receipts_n': sum(1 for f in frows if not str(f.get('status') or '').startswith('DEAL')),
                'diag': '', '_meta_tip': 'QMT 账户', '_stale': False,
            }
        self._scope_cache = self._scope_payloads(d, ctx)
        sc = self._scope_cache.get(self.acct_scope) or self._scope_cache['qmt']
        mv, pnl, cost = float(sc['mv'] or 0), float(sc['pnl'] or 0), float(sc['cost'] or 0)
        pnl_color = "#FF8A80" if pnl > 0 else ("#64B5F6" if pnl < 0 else "#E6EDF3")
        self.kpi_amt_v.setText(_fmt_money(sc['amount']))
        self.kpi_amt_s.setText(str(sc['amount_sub']))
        self.kpi_mv_v.setText(_fmt_money(mv))
        self.kpi_mv_s.setText("%d 只" % len(sc['pos_rows']))
        self.kpi_mv_s.setToolTip(sc['meta_tip'])
        self.kpi_mv_s.setStyleSheet("color:#ffb74d;font-size:15px;" if ctx.get('_stale')
                                    else "color:#8A9BAE;font-size:15px;")
        self.kpi_pnl_v.setText(_fmt_money(pnl))
        self.kpi_pnl_v.setStyleSheet("color:%s;font-size:18px;font-weight:bold;" % pnl_color)
        self.kpi_pnl_s.setStyleSheet("color:%s;font-size:15px;" % pnl_color)
        self.kpi_pnl_s.setText(("%+.2f%%" % (pnl / cost * 100)) if cost else "—")
        self.kpi_ord_v.setText(str(sc['ord_n']))
        self.kpi_ord_s.setText(str(sc['ord_sub']))
        self.kpi_fill_v.setText(str(sc['fill_n']))
        self.kpi_fill_s.setText(str(sc['fill_sub']))
        self.kpi_fill_s.setToolTip(ctx.get('diag') or "")
        # 2026-12-27：点击账户不显示文字描述
        self.scope_note.setText("")
        self.seg_btns[0].setToolTip(sc['meta_tip'])
        self._apply_pos_filter()
        self._render_patrol()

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
        def _age_human(sec):
            sec = int(float(sec))
            if sec < 3600:
                return "%d分钟" % max(1, sec // 60)
            if sec < 86400:
                return "%.1f小时" % (sec / 3600.0)
            return "%.1f天" % (sec / 86400.0)
        hb_txt = (("心跳正常 %ds" % int(float(age)))) if fresh and age is not None else (
            ("心跳过期 %s·QMT未运行" % _age_human(age)) if age is not None else "心跳异常·无心跳")
        self.chip_hb.setText(hb_txt)
        hb_ts = (hb.get('ts') or hb.get('last_ts') or '')
        try:
            hb_ts = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(float(hb_ts)))
        except (TypeError, ValueError):
            pass
        self.chip_hb.setToolTip(
            "QMT 授权心跳（data/qmt_bridge/live_heartbeat.json）新鲜度阈值 90 秒；\n"
            "最后心跳：%s\n过期说明 QMT 客户端/策略未在运行，新单会被 fail-closed 拦截（BLOCKED），"
            "重新启动 QMT 策略后自动恢复。" % (hb_ts or '—'))
        self.chip_hb.setStyleSheet(self._chip_style(fresh))
        self.chip_log.setText("日志 %s" % (lg.get('last_mtime') or '—'))
        log_age = lg.get('age_min')
        self.chip_log.setStyleSheet(self._chip_style(
            log_age is not None and float(log_age) <= 10))
        try:
            _st = self._live_gate_status()
            _live = bool(_st.get("TRADE_LIVE"))
            _p = _st.get("periods") or _st.get("sub") or {}
            _n = sum(1 for v in _p.values() if v)
            self.btn_live.setText("总实盘闸 %s · 周期%d/4" % (
                "已解锁" if _live else "未解锁", _n))
        except Exception:  # noqa: BLE001
            self.btn_live.setText("总实盘闸 —")

        self._patrol_rows_cache = d.get('_patrol') or []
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

    @staticmethod
    def _job_order_rows(limit=200):
        """任务管理条件单执行记录（auto_jobs_log.jsonl）→ 委托表行，对齐 19 列。"""
        try:
            from ui import auto_jobs as AJ
            p = AJ.LOG_PATH
            if not os.path.isfile(p):
                return []
            with io.open(p, encoding='utf-8') as f:
                lines = f.readlines()[-limit:]
            out = []
            for ln in lines:
                try:
                    r = json.loads(ln)
                except Exception:  # noqa: BLE001
                    continue
                sym = str(r.get('symbol') or '')
                if not sym or sym.startswith(('_', 'sh000', 'sz399')):
                    continue
                side = str(r.get('side') or '').lower()
                if side not in ('buy', 'sell'):
                    continue
                px = float(r.get('price') or 0)
                qty = int(r.get('qty') or 0)
                res = str(r.get('result') or '')
                st = ('已成交' if res == 'filled' else
                      '已报' if res == 'submitted' else
                      '被拒' if res == 'rejected' else '条件单')
                out.append([
                    r.get('ts') or '', sym, r.get('job') or '',
                    '买入' if side == 'buy' else '卖出',
                    '%.3f' % px if px else '—', qty,
                    qty if res == 'filled' else 0, '%.0f' % (px * qty),
                    st, '条件单',
                    str(r.get('note') or r.get('reason') or '')[:60],
                ] + ['—'] * 8)
            return out
        except Exception:  # noqa: BLE001
            return []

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

        pend = sum(1 for o in orows if o.get('status') == '待执行')
        # 2026-12-11：明确区分「没发信号」和「发了但未成交」。
        _today = time.strftime("%Y-%m-%d")
        _today_sent = sum(1 for f in frows
                          if str(f.get('status') or '') == 'SENT'
                          and str(f.get('time') or '')[:10] == _today)
        _today_deal = sum(1 for f in frows
                          if str(f.get('status') or '').startswith('DEAL')
                          and str(f.get('time') or '')[:10] == _today)
        _sim_today = sum(1 for f in frows
                         if str(f.get('status') or '') == 'DEAL_SIM'
                         and str(f.get('time') or '')[:10] == _today)
        _diag = ""
        if _today_sent and not _today_deal:
            _diag = ("今日诊断：已发出 %d 笔、QMT DEAL 0 笔（SENT=已报未成交）"
                     % _today_sent)
        elif _today_deal:
            _diag = "今日诊断：已报 %d 笔，QMT 成交 %d 笔" % (_today_sent, _today_deal)
        if _sim_today:
            _diag += ("；模拟盘做T/条件单成交 %d 笔（已并入成交页）" % _sim_today)

        deals_n = sum(1 for f in frows if str(f.get('status') or '').startswith('DEAL'))
        receipts_n = len(frows) - deals_n
        abnormal = sum(1 for f in frows
                       if str(f.get('status_cn') or f.get('status') or '') in
                       ('已拦截', '跨日过期', '下单失败', '异常', '被拒', '撤单失败'))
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
        # 2026-12-27：同类回执折叠（488 条同文案 CANCEL_FAILED 合并成 1 行 ×488，避免刷屏）
        receipts = [f for f in frows if not str(f.get('status') or '').startswith('DEAL')]
        agg_receipts = []
        for f in receipts:
            key = (f.get('status'), f.get('reason'))
            if (agg_receipts and getattr(self, 'receipt_merge_chk', None) is not None
                    and self.receipt_merge_chk.isChecked()
                    and agg_receipts[-1][0] == key):
                agg_receipts[-1][1]['_dup'] = int(agg_receipts[-1][1].get('_dup') or 1) + 1
            else:
                agg_receipts.append((key, dict(f)))
        receipts = [x[1] for x in agg_receipts]
        _receipts_shown = len(receipts)
        self._render_scope(d, {
            'orows': orows, 'frows': frows, 'pend': pend, 'today_deal': _today_deal,
            'deals_n': deals_n, 'receipts_n': _receipts_shown,
            'diag': _diag + ("；异常回执 %d" % abnormal if abnormal else ""),
            '_meta_tip': _meta_tip, '_stale': _stale,
            '_paper_quotes': d.get('_paper_quotes') or {},
        })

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

        # 2026-12-27：任务管理里添加的「条件单」委托也并入委托页（来源标「条件单」）
        job_rows = self._job_order_rows()
        all_ord = [[o['time'], o['code'], o['name'], o['side'], '%.3f' % o['price'],
                    o['qty'], dealt.get(o['code'], 0), '%.0f' % o['amount'],
                    o['status'], o['tag'], o['reason']]
                   + (d.get('_forward') or {}).get(o['code'], ['—'] * 8)
                   for o in orows]
        all_ord += job_rows
        all_ord.sort(key=lambda r: str(r[0] or ''), reverse=True)
        self.seg_btns[1].setText("📋 委托 %d" % len(all_ord))
        self._fill_table(self.ord_tbl, all_ord, _ord_color)

        deals = [f for f in frows if str(f.get('status') or '').startswith('DEAL')]

        def _deal_color(j, v, r):
            if j == 3:
                return '#ff5252' if v == 'buy' else (
                    '#26a69a' if v == 'sell' else None)
            if j == 6:
                return '#4FC3F7' if v == '策略触发' else '#ffb74d'
            return None

        self._fill_table(
            self.fill_tbl,
            [[f['time'], f['code'] or '—',
              resolve_name(f.get('code'), fallback=f.get('name'), strict=False), f['side'],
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
            [[f['time'], f['code'] or '—',
              resolve_name(f.get('code'), fallback=f.get('name'), strict=False),
              f.get('status_cn') or f['status'], f['side'] or '—',
              ('%.3f' % f['price']) if f['price'] else '—',
              f['qty'] or '',
              ('%s%s' % (('×%d ' % f['_dup']) if f.get('_dup') else '',
                         f.get('reason') or '—')),
              f.get('subject') or f.get('source') or '—']
             for f in reversed(receipts)],
            _fill_color)
        self.seg_btns[2].setText("✅ 成交 %d" % deals_n)
        self.seg_btns[3].setText("🧾 回执 %d" % _receipts_shown)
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
