# -*- coding: utf-8 -*-
"""短线链「埋伏池前置」节点（2026-12-05）。

问题：短线链 `wbo_load → wbo_scan → wbo_output` 只扫全池，埋伏页/雷达算出来的
高价值候选（共振/抄底/ETF低吸/高息/事件仓）根本没进选股链。

本节点在 wbo_load 之后、wbo_scan 之前，把 store 收窄到「埋伏池」候选：
  · data/picks 下的雷达/抄底/ETF/高息候选文件
  · 外加 `ambush_rank` 当日 TOP-N（若存在）
规则：池子不足 minPool 只 → 回落全池（不因数据缺失把选股卡死）。

开关：XML `enabled` / 环境变量 `AMBUSH_POOL=off` 关闭。
"""
import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

# 注意：data/picks 下保留历史下划线命名（根目录那批已去前缀，picks 目录未动）
CAND_FILES = [
    os.path.join(ROOT, 'data', 'picks', 'ambush_top5.json'),
    os.path.join(ROOT, 'data', 'picks', 'ambush_live_picks.json'),
    os.path.join(ROOT, 'data', 'picks', 'resonance_ambush.json'),
    os.path.join(ROOT, 'data', 'picks', '_dip_universe_cache.json'),
    os.path.join(ROOT, 'data', 'picks', 'dividend_selection.json'),
    os.path.join(ROOT, 'data', 'picks', 'etf_ds_picks.json'),
    os.path.join(ROOT, 'data', 'picks', 'etf_live_picks.json'),
]


def _norm(c):
    c = str(c or '').strip()
    if len(c) > 6 and c[:2].lower() in ('sh', 'sz', 'bj'):
        return c[:2].lower() + c[2:]
    if len(c) == 6:
        return ('sh' if c[0] in '659' else 'sz') + c
    return c


def reso_score(snaps, code=''):
    """共振分（与回测同口径）：MACD 多头 + RSI6<35 + MA5>MA10 + 阳包阴，命中数 0~4。"""
    c = [float(x.get('close') or 0) for x in snaps]
    i = len(c) - 1
    if i < 27:
        return 0
    n = 0

    def ema(arr, span):
        k = 2.0 / (span + 1)
        e = arr[0]
        for x in arr[1:]:
            e = x * k + e * (1 - k)
        return e

    if ema(c[i - 25:i + 1], 12) > ema(c[i - 25:i + 1], 26):
        n += 1
    g = l = 0.0
    for k in range(i - 5, i + 1):
        d = c[k] - c[k - 1]
        g += max(d, 0)
        l += max(-d, 0)
    rsi = 100.0 if l == 0 else 100 - 100 / (1 + (g / 6) / (l / 6))
    if rsi < 35:
        n += 1
    if sum(c[i - 4:i + 1]) / 5 > sum(c[i - 9:i + 1]) / 10:
        n += 1
    if c[i] > c[i - 1] and c[i - 2] > c[i - 1]:
        n += 1
    return n


def collect_codes():
    """从各埋伏候选文件里抽取代码（容错：任意层级 list/dict 都扫 'code'/'secid'）。"""
    codes = set()

    def walk(o):
        if isinstance(o, dict):
            for k in ('code', 'secid', 'stock_code', 'symbol'):
                v = o.get(k)
                if isinstance(v, str) and v.strip():
                    codes.add(_norm(v))
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for p in CAND_FILES:
        try:
            if os.path.isfile(p):
                walk(json.load(open(p, encoding='utf-8')))
        except Exception:  # noqa: BLE001
            continue
    codes.discard('')
    # 剔除 ETF / 基金（51/15/16/56/58 开头），短线链只做个股
    codes = {c for c in codes if c[2:4] not in ('51', '15', '16', '56', '58')}
    return codes


_AUCTION_CACHE = {'mtime': None, 'codes': set()}


def _auction_codes():
    """当日竞价龙头代码集合（QMT auction_leaders.json 的 leaders）。2026-12-13 豁免用。

    按 mtime 缓存 —— 这个函数在遍历 800+ 只票时每只都调，不缓存会反复读文件。
    """
    try:
        import json as _j
        p = os.path.join(ROOT, 'data', 'qmt_bridge', 'auction_leaders.json')
        mt = os.path.getmtime(p)
        if _AUCTION_CACHE['mtime'] == mt:
            return _AUCTION_CACHE['codes']
        d = _j.load(open(p, encoding='utf-8'))
        out = set()
        for it in (d.get('leaders') or []):
            c = str(it.get('code') or '')
            if c:
                out.add(c if len(c) > 6 else
                        ('sh' if c[0] in '569' else ('sz' if c[0] in '031' else 'bj')) + c)
        _AUCTION_CACHE.update(mtime=mt, codes=out)
        return out
    except Exception:  # noqa: BLE001
        return set()


def _is_leader(snaps, code=''):
    """龙头豁免：近 3 日有涨停（连板/首板）→ 不要求共振。"""
    try:
        from leader import leader_score as LS
        for j in range(max(1, len(snaps) - 3), len(snaps)):
            prev = float(snaps[j - 1].get('close') or 0)
            if prev > 0 and LS._is_limit(snaps[j], prev, code):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _n_ambush_pool(ctx, node, inputs):
    src = dict((inputs or {}).get('wbo_load') or {})
    store = src.get('store') or {}
    cfg = getattr(node, 'config', {}) or {}
    if os.environ.get('AMBUSH_POOL', '').strip().lower() in ('0', 'off', 'false'):
        return dict(src, pool_note='AMBUSH_POOL=off，全池')
    min_pool = int(cfg.get('minPool') or 3)
    codes = collect_codes()
    sub = {k: v for k, v in store.items() if k in codes}
    # 2026-12-05 用户口径：只保留「共振>=3」的票（龙头豁免），保证选出来的票永远有共振买点
    if str(cfg.get('requireResonance', 'true')).lower() != 'false':
        # 2026-12-13 用户口径（最终）：共振≥3 仍是必要条件，但**两类票豁免**：
        #   ① 竞价龙头（当日 9:25 竞价榜 leaders）；② 近 3 日有涨停（连板/首板）。
        # 原因：这两类本来就是情绪/资金最强的一档，卡共振会丢掉最好的票。
        _exempt = str(cfg.get('leaderExempt', 'true')).lower() != 'false'
        _kept, _drop = {}, 0
        for _c, _v in sub.items():
            _sn = (_v or {}).get('snaps') or []
            if (reso_score(_sn, _c) >= 3) or (
                    _exempt and (_is_leader(_sn, _c) or _c in _auction_codes())):
                _kept[_c] = _v
            else:
                _drop += 1
        sub = _kept
        if _drop:
            print('  [ambush_pool] 共振不足剔除 %d 只，保留 %d 只（含龙头豁免）' % (_drop, len(sub)))
    if len(sub) < min_pool:
        return dict(src, pool_note='埋伏池仅 %d 只 → 回落全池 %d' % (len(sub), len(store)))
    return dict(src, store=sub, pool_note='埋伏池前置 %d 只' % len(sub))
