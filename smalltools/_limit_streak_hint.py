# -*- coding: utf-8 -*-
"""连板高度 N 的**单一事实源**（2026-11-05，配合手册 §37）。

给两类消费者用：
  A 软标注：推送统一表 / 雷达 TOP5 / 复盘 → `hint_of(n)` 只出文案，不改打分。
  B 硬闸门：`smalltools/_streak_gate.py` → `gate_keep(n, feat, ...)` 按 §37.4 过滤。

口径与 `_limit_streak_bt.py` 完全一致：
  涨停 = 当日涨幅 ∈ [板块阈值, 阈值+1.2]（主板 9.8 / 创业板+科创 19.5 / 北交所 29），
  剔除 close<=0 与复权毛刺(|chg|>阈值*2.2)；N = 截至 asof 连续涨停的板数。
  大盘三态用 sh000001 同源日线（跌透 / 中线 / 强势），与 `_market_env.state3` 同阈值。

性能：store 用 `_kline_store.load_store()`（自带 pickle 缓存）且按 mtime+size 只加载一次；
      连板判定只对被查询的 code 做，不遍历全池。
"""
import bisect
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))

_CACHE = {'store': None, 'stamp': None, 'mkt': None}
_LOCK = threading.Lock()


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def th_of(secid):
    c6 = str(secid)[-6:]
    if c6.startswith(('300', '301', '688')):
        return 19.5
    if c6.startswith(('8', '4')):
        return 29.0
    return 9.8


def is_index(secid):
    s = str(secid)
    return s.startswith('sh000') or s.startswith('sz399') or s.startswith('sh880')


def _store_path():
    try:
        from _kline_store import store_path
        return store_path()
    except Exception:  # noqa: BLE001
        return os.path.join(ROOT, 'data', 'kline_store.json')


def store():
    from _kline_store import load_store
    p = _store_path()
    try:
        stamp = (os.path.getmtime(p), os.path.getsize(p))
    except OSError:
        stamp = None
    with _LOCK:
        if _CACHE['store'] is None or stamp != _CACHE['stamp']:
            _CACHE['store'] = load_store()
            _CACHE['stamp'] = stamp
            _CACHE['mkt'] = None
    return _CACHE['store']


def market_states():
    from _limit_streak_bt import market_states as _ms
    # ⚠ 不能在持 _LOCK 时调 store()：store() 内部也要拿同一把非重入锁 → 死锁。
    # 自检时 B 闸门卡在 features() → market_states() 就是踩了这个坑。
    st = store()
    with _LOCK:
        if _CACHE['mkt'] is None:
            _CACHE['mkt'] = _ms(st)
    return _CACHE['mkt']


def lu_flags(snaps, secid):
    """→ 涨停布尔数组（与 _limit_streak_bt.collect 同判据）。"""
    cl = [_f(s.get('close')) for s in snaps]
    th = th_of(secid)
    lu = [False] * len(snaps)
    for i in range(1, len(snaps)):
        if cl[i] <= 0 or cl[i - 1] <= 0:
            continue
        c = (cl[i] / cl[i - 1] - 1) * 100
        lu[i] = th <= c <= th + 1.2 and abs(c) <= th * 2.2
    return lu


def streak_of(secid, asof=None, st=None):
    """→ (连板高度 N, 对齐下标 i, snaps)。asof 支持 YYYY-MM-DD；None = 最新一根。"""
    st = st or store()
    snaps = (st.get(secid) or {}).get('snaps') or []
    if not snaps:
        return 0, None, snaps
    dates = [str(s.get('date') or '')[:10] for s in snaps]
    i = len(snaps) - 1 if not asof else bisect.bisect_right(dates, str(asof)[:10]) - 1
    if i < 0:
        return 0, None, snaps
    lu = lu_flags(snaps, secid)
    n, j = 0, i
    while j >= 0 and lu[j]:
        n += 1
        j -= 1
    return n, i, snaps


def hint_of(n):
    """§37.4 软标注文案（只提示，不改打分）。"""
    if n >= 4:
        return '⛔ ≥4板禁入'
    if n == 3:
        return '⚠ 3板仅低位小仓'
    if n == 2:
        return '⚠ 2板不新开仓'
    if n == 1:
        return '首板高抛不持有'
    return ''


def norm_code(code):
    """裸码 → secid（推送/台账里两种写法混用）。"""
    c = str(code or '').strip()
    if len(c) >= 8 and c[:2].lower() in ('sh', 'sz', 'bj'):
        return c.lower()
    if len(c) == 6 and c.isdigit():
        if c.startswith(('6', '9')):
            return 'sh' + c
        if c.startswith(('8', '4')):
            return 'bj' + c
        return 'sz' + c
    return c


def hints_for(codes, asof=None, st=None):
    """批量 → {原始 code: 文案}（只含有提示的票）。失败静默跳过，绝不阻断推送。"""
    st = st or store()
    out = {}
    for raw in codes or []:
        secid = norm_code(raw)
        if is_index(secid):        # 指数（sh000/sz399/sh880）不是个股，不参与连板标注
            continue
        try:
            n, _i, _s = streak_of(secid, asof, st)
        except Exception:  # noqa: BLE001
            continue
        h = hint_of(n)
        if h:
            out[str(raw)] = h
    return out


def features(snaps, secid, i, n, asof=None):
    """§37.3 归因特征（只用 t 及之前数据）：pos60 / 累计涨幅 / 换手 / 封板下影 / 量比 / 大盘三态。"""
    if i is None or n <= 0 or not snaps:
        return {}
    cl = [_f(s.get('close')) for s in snaps]
    hi = [_f(s.get('high')) for s in snaps]
    lo = [_f(s.get('low')) for s in snaps]
    vo = [_f(s.get('volume')) for s in snaps]
    to = [_f(s.get('turnover')) for s in snaps]
    i0 = i - n + 1
    if i0 - 1 < 0 or cl[i0 - 1] <= 0:
        return {}
    base = cl[i0 - 1]
    j0 = max(0, i0 - 60)
    hh = max(hi[j0:i0]) if i0 > j0 else base
    ll = min(lo[j0:i0]) if i0 > j0 else base
    v5 = [x for x in vo[i - 5:i] if x > 0]
    d = str(snaps[i].get('date') or '')[:10]
    return {
        'cum': (cl[i] / base - 1) * 100,
        'pos60': (base - ll) / (hh - ll) * 100 if hh > ll else 50.0,
        'turn': to[i],
        'seal': (cl[i] - lo[i]) / cl[i] * 100 if cl[i] > 0 else 0.0,
        'volr': vo[i] / (sum(v5) / len(v5)) if v5 and vo[i] > 0 else 0.0,
        'mkt': market_states().get(d, '中线'),
    }


def gate_keep(n, feat=None, allow_n3=True, hard_filter=True):
    """§37.4 硬闸门 → (keep, reason)。

    N=0 保留；N=1 保留（首板小仓）；N=2 剔除；N=3 仅「低位+累计≤45%+大盘不跌透」保留；
    N>=4 剔除；N>=1 另加硬剔除 pos60>60 / 累计>70% / 换手>15% / 换手板(下影>3%)。
    """
    if n <= 0:
        return True, ''
    if hard_filter and feat:
        if (feat.get('pos60', 0) > 60 or feat.get('cum', 0) > 70
                or feat.get('turn', 0) > 15 or feat.get('seal', 0) > 3):
            return False, '硬剔除(高位/过热/高换手/换手板)'
    if n >= 4:
        return False, '>=4板'
    if n == 2:
        return False, '2板'
    if n == 3:
        ok = bool(feat and allow_n3 and feat.get('pos60', 999) <= 40
                  and feat.get('cum', 999) <= 45 and feat.get('mkt') != '跌透')
        return ok, ('3板组合A' if ok else '3板非组合A')
    return True, '首板'


if __name__ == '__main__':
    for c in (sys.argv[1:] or ['sh603893', 'sh688018']):
        n, i, s = streak_of(c)
        print(c, 'N=%d' % n, 'date=%s' % (str(s[i].get('date')) if i is not None else '-'),
              'hint=%s' % (hint_of(n) or '-'), 'feat=%s' % features(s, c, i, n))
