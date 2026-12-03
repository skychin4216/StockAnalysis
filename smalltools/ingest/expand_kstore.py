"""候选池缺 K 线时的扩池工具（2026-11-11，用户口径）。

数据链路：
  累积池 data/hot_stock_pool.json —— 只从 龙头/行业/概念 三源新增、永不删除（越来越大）
    → 短线只取其中近 N 天热门（按 last_seen）
    → 热门代码映射 small_pool 拿 industry/mv（small_pool 无 K 线）
    → 本脚本按需拉 K 线，落进独立短线库 kline_store_short.json
  中线 / 长线仍用 kline_store + 基金，完全不碰。

默认 --universe hot（近 5 天，1天≈55只 / 5天≈101只）。
--universe pool_all = 累积池全量盘点；--universe full = 静态 midcap 2617（仅供审计）。

用法：
  python smalltools/screen/hot_stock_pool.py --sync --stat     # 先更新累积池
  python smalltools/ingest/expand_kstore.py --store data/kline_store_short.json --days 5
  python smalltools/ingest/expand_kstore.py --days 1           # 只取当天热门
"""
import os, sys, json, time, datetime, re, requests, argparse
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):   # 2026-11-19：去硬编码路径 + 让 core.trading.instrument 可 import
    if _p not in sys.path:
        sys.path.insert(0, _p)
from kline import kline_store as _kline_store 
from ingest.cybc_cache import probe_end
try:
    from core.trading.instrument import to_secid as _to_secid  # noqa: E402
except ImportError:  # noqa: BLE001
    _to_secid = None

CAND = os.path.join(_ROOT, 'data', 'candidate_universe.json')
PROX = {'http': None, 'https': None}
HDR = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 'Referer': 'https://gu.qq.com/'}
A_RE = re.compile(r'^(sh|sz)\d{6}$')


def secid_of(b):
    """2026-11-19：收敛到 core.trading.instrument（可转债/北交所/ETF 市场判定更准）。"""
    if _to_secid is not None:
        try:
            return _to_secid(b)
        except Exception:  # noqa: BLE001
            pass
    return ('sh' if b.startswith('6') else 'sz') + b


def _dedupe(snaps):
    seen = set()
    out = []
    for s in snaps:
        if s['date'] not in seen:
            seen.add(s['date'])
            out.append(s)
    out.sort(key=lambda x: x['date'])
    return out


def fetch_via_proxy(secid, beg, end):
    url = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get'
    snaps = []
    e = end
    for _ in range(14):
        r = requests.get(url, params={'param': '%s,day,%s,%s,640,qfq' % (secid, beg, e)}, timeout=15, headers=HDR, proxies=PROX)
        if r.status_code != 200:
            return []
        node = (r.json().get('data') or {}).get(secid) or {}
        rows = node.get('qfqday') or node.get('day') or []
        if not rows:
            break
        for p in rows:
            snaps.append({'date': p[0], 'open': float(p[1]), 'close': float(p[2]), 'high': float(p[3]), 'low': float(p[4]), 'volume': float(p[5])})
        if snaps[0]['date'].replace('-', '') <= beg or len(rows) < 640:
            break
        d0 = datetime.date.fromisoformat(snaps[0]['date']) - datetime.timedelta(days=1)
        e = d0.strftime('%Y%m%d')
    return _dedupe(snaps)


def fetch_via_east(secid, beg, end):
    url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
    em = ('1.' if secid.startswith('sh') else '0.') + secid
    r = requests.get(url, params={'secid': em, 'fields1': 'f1,f2,f3,f4,f5,f6', 'fields2': 'f51,f52,f53,f54,f55,f56', 'klt': 101, 'fqt': 1, 'beg': 0, 'end': '20500101'}, timeout=15, headers=HDR, proxies=PROX)
    if r.status_code != 200:
        return []
    k = (r.json() or {}).get('data')
    if not k or not k.get('klines'):
        return []
    snaps = []
    for ln in k['klines']:
        p = ln.split(',')
        if len(p) < 6:
            continue
        snaps.append({'date': p[0], 'open': float(p[1]), 'close': float(p[2]), 'high': float(p[3]), 'low': float(p[4]), 'volume': float(p[5])})
    return _dedupe(snaps)


def fetch_via_sina(secid, beg, end):
    url = 'https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketDataService.getKLineData'
    r = requests.get(url, params={'symbol': secid, 'scale': 240, 'ma': 'no', 'datalen': 3000}, timeout=15, headers=HDR, proxies=PROX)
    if r.status_code != 200 or '__ERROR' in r.text:
        return []
    rows = r.json()
    snaps = []
    for p in rows:
        snaps.append({'date': p['day'], 'open': float(p['open']), 'close': float(p['close']), 'high': float(p['high']), 'low': float(p['low']), 'volume': float(p['volume'])})
    return _dedupe(snaps)


def fetch_k(secid, beg, end):
    for fn in (fetch_via_proxy, fetch_via_east, fetch_via_sina):
        for attempt in range(3):
            try:
                snaps = fn(secid, beg, end)
                if snaps:
                    return snaps
            except Exception:
                pass
            time.sleep(1.5)
    return []


def fetch_names(secids):
    out = {}
    for i in range(0, len(secids), 50):
        part = secids[i:i + 50]
        try:
            r = requests.get('https://qt.gtimg.cn/q=' + ','.join(part), timeout=20, headers=HDR, proxies=PROX)
            r.encoding = 'gbk'
            for m in re.finditer(r'v_(\w+)=([^,\n]+)', r.text):
                f = m.group(2).strip(chr(34)).split('~')
                if len(f) > 1:
                    out[m.group(1)] = f[1]
        except Exception:
            pass
        time.sleep(0.1)
    return out


def load_store_at(path):
    if not os.path.exists(path):
        return {}
    try:
        return json.load(open(path, encoding='utf-8'))
    except Exception:
        return {}


def save_store_at(path, cache):
    d = os.path.dirname(path) or '.'
    os.makedirs(d, exist_ok=True)
    json.dump(cache, open(path, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--store', default=None,
                    help='目标 kline store 路径；默认=主库 data/kline_store.json')
    ap.add_argument('--universe', default='hot',
                    choices=['hot', 'pool_all', 'small_pool', 'leaders_etf', 'full'],
                    help='hot=累积池近N天热门(默认,短线用,主库已有就不拉); '
                         'pool_all=累积池全量(只增不减,盘点用); '
                         'small_pool=给清理后的800只中小市值票全量做K线(可选,较慢); '
                         'leaders_etf=龙头+行业ETF+extra(静态); '
                         'full=静态midcap 2617+龙头+行业ETF(仅全量盘点用,不推荐)')
    ap.add_argument('--days', type=int, default=5,
                    help='hot 模式取近 N 天（1=只取当天，默认 5）')
    ap.add_argument('--include-pool', action='store_true',
                    help='兼容旧参数（累积池已含热门板块成分，无需重复并入）')
    ap.add_argument('--extra', default='sh605488')
    ap.add_argument('--dry', action='store_true',
                    help='只统计目标/缺失数，不联网拉取（外网被墙时预演用）')
    args = ap.parse_args()

    cu = json.load(open(CAND, encoding='utf-8'))
    tgt = {}

    if args.universe in ('hot', 'pool_all'):
        # 2026-11-11 用户口径：新建累积池（只从 龙头/行业/概念 三源新增、永不删除），
        # 短线只取近 N 天热门；K 线按热门代码映射到 small_pool 后按需拉取。
        from screen import hot_stock_pool as P 
        P.sync()
        if args.universe == 'hot':
            codes = P.recent(args.days)
        else:
            codes = list(P.load_pool())
        for c in codes:
            if A_RE.match(c):
                tgt[c] = True
        print('[累积池] universe=%s days=%s pool=%d -> 目标 %d 只'
              % (args.universe, args.days if args.universe == 'hot' else 'ALL',
                 len(P.load_pool()), len(codes)))
    elif args.universe == 'small_pool':
        # 可选：给清理后的 800 只中小市值票全量做 K 线（用户问「要不要做一个 K 线给它」）。
        # 默认不走这条路：热门票 99/101 主库已有 K 线，全量拉 800 只既慢又受外网限制。
        sp = os.path.join(os.path.dirname(CAND), '_small_pool.json')
        for e in (json.load(open(sp, encoding='utf-8')).get('pool') or []):
            c = e.get('secid')
            if c and A_RE.match(c):
                tgt[c] = True
        print('[small_pool] 全量建 K 线目标 %d 只（独立库模式下主库已有的会自动跳过）'
              % len(tgt))
    else:
        for b in cu.get('leaders') or []:
            for c in b.get('codes') or []:
                if A_RE.match(c):
                    tgt[c] = True
        for st in (cu.get('etf_top10') or {}).values():
            for c in st:
                sc = secid_of(c)
                if A_RE.match(sc):
                    tgt[sc] = True
        if args.universe == 'full':
            for c in cu.get('midcap') or []:
                if A_RE.match(c):
                    tgt[c] = True
    for c in (args.extra or '').replace(' ', '').split(','):
        if c and A_RE.match(c):
            tgt[c] = True

    if args.store:
        store_path = os.path.abspath(args.store)
        cache = load_store_at(store_path)
        saver = lambda: save_store_at(store_path, cache)
        # 独立短线库：主库已有全历史 K 线的票无需重复拉。
        # 实测近5天热门 101 只里 99 只在主库 → 不跳过会全量白发 99 次请求。
        try:
            main_codes = set(_kline_store.load_store().keys())
        except Exception:
            main_codes = set()
        skip_main = [c for c in tgt if c in main_codes]
        for c in skip_main:
            tgt.pop(c, None)
        print('[独立库] 主库已有 %d 只跳过，剩余 %d 只待检查'
              % (len(skip_main), len(tgt)))
    else:
        store_path = _kline_store.store_path()
        # raw=True：这是写盘路径（load→改→save），必须看到原始数据，
        # 否则会把清洗层的结果写回源文件。
        cache = _kline_store.load_store(raw=True)
        saver = lambda: _kline_store.save_store(cache)

    have = set(cache.keys())
    missing = [c for c in tgt if c not in have or len(cache[c].get('snaps', [])) < 20]
    print('store=%s targets=%d present=%d missing=%d universe=%s'
          % (store_path, len(tgt), len(tgt) - len(missing), len(missing), args.universe))
    if args.dry:
        print('[dry] 仅预演，未联网、未写盘；需拉取 %d 只' % len(missing))
        return
    end = probe_end()
    beg = '20080101'
    names = fetch_names(missing)
    done = 0
    for c in missing:
        nm = names.get(c, c)
        if any(x in nm for x in ('ST', '退', '北交')):
            continue
        snaps = fetch_k(c, beg, end)
        if snaps:
            cache[c] = {'name': nm, 'industry': '', 'snaps': snaps, 'src': 'multi'}
            done += 1
            print('  ok', c, nm, len(snaps))
        else:
            print('  fail', c)
        time.sleep(0.1)
    saver()
    print('DONE fetch=%d -> %s' % (done, store_path))


if __name__ == '__main__':
    main()
