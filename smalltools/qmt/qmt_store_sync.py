# -*- coding: utf-8 -*-
"""QMT 当日实时 → 本地 kline_store 单一写回（2026-11-26 用户定稿架构）。

用户要求：
- 本地 kline_store 是唯一数据源（已有 777 只 × 2009 起完整历史）
- QMT 只负责更新「当日实时价」，合并后写回 kline_store
- 所有选股/回测只读 kline_store，不做双源判断，不做临时变量

流程（publish 每轮调用）：
  1. 读 QMT kline_export.json 的当日 bar（每只1根）
  2. 按 code 匹配 kline_store snaps 的末根：
     - 同日 → 覆盖（用QMT实时价）
     - 新日 → append
     - 无此票 → 新建（用QMT当日bar，历史后续由新浪补）
  3. 原子写回 kline_store.json
"""
from __future__ import print_function
import json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
STORE = os.path.join(ROOT, 'data', 'kline_store.json')
QMT = os.path.join(ROOT, 'data', 'qmt_bridge', 'kline_export.json')


def _bare(code):
    return ''.join(ch for ch in str(code or '') if ch.isdigit())[-6:]


def _fmt_date(d):
    d = str(d or '')
    return d[:4] + '-' + d[4:6] + '-' + d[6:8] if len(d) == 8 else d


def sync():
    """把QMT当日bar合并写回kline_store。返回 (更新票数, 新增票数)。"""
    try:
        qd = json.load(open(QMT, encoding='utf-8'))
    except Exception:
        return 0, 0
    # 新鲜度检查（5分钟内）
    if time.time() - float(qd.get('ts') or 0) > 300:
        return 0, 0
    bars = qd.get('bars') or {}
    if not bars:
        return 0, 0
    try:
        store = json.load(open(STORE, encoding='utf-8'))
    except Exception:
        return 0, 0
    updated, added = 0, 0
    for qcode, seq in bars.items():
        if not seq: continue
        b = seq[-1]
        px = float(b.get('close') or 0)
        if px <= 0: continue   # 脏数据跳过
        # 2026-11-27：盘中占位K线过滤。QMT 在非收盘时段导出的"当日K"是
        # close=昨收、open=high=low=close、volume=0 的占位，写回会污染 kline_store
        # （量比全0、WBO用假bar找买点）。只有收盘后有真实量的bar才写回。
        _vol = float(b.get('volume') or 0)
        _o = float(b.get('open') or 0); _h = float(b.get('high') or 0); _l = float(b.get('low') or 0)
        if _vol <= 0 and _o > 0 and abs(_o-px)<1e-6 and abs(_h-px)<1e-6 and abs(_l-px)<1e-6:
            continue  # 占位bar不写回
        if _vol <= 0:
            continue  # 无成交量一律不写（盘中实时量可能暂为0，收盘后才有真实量）
        if px <= 0: continue   # 脏数据跳过
        bare = _bare(qcode)
        date = _fmt_date(b.get('date'))
        if not date: continue
        full = ('sh' if bare.startswith(('6','5','9')) else
                'bj' if bare.startswith(('4','8')) else 'sz') + bare
        entry = store.get(full) or store.get(bare) or {'name': bare, 'snaps': []}
        snaps = entry.get('snaps') or []
        row = {'date': date, 'close': px,
               'open': float(b.get('open') or px), 'high': float(b.get('high') or px),
               'low': float(b.get('low') or px), 'volume': float(b.get('volume') or 0)}
        if snaps and snaps[-1].get('date') == date:
            snaps[-1] = row
            updated += 1
        elif not snaps or date > str(snaps[-1].get('date') or ''):
            snaps.append(row)
            updated += 1
        if full not in store:
            added += 1
        entry['snaps'] = snaps
        store[full] = entry
    if updated:
        tmp = STORE + '.tmp'
        # 2026-11-26 P2修：跨进程文件锁，防多守护并发写覆盖
        try:
            import fcntl
            lk = open(STORE + '.lock', 'w')
            fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
        except Exception:
            lk = None
        json.dump(store, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, STORE)
        if lk:
            try:
                fcntl.flock(lk.fileno(), fcntl.LOCK_UN); lk.close()
            except Exception:
                pass
        # 2026-12-12：同步刷新按票分片（否则 exe 合并持仓页会退回全量加载 8.6s）
        try:
            from kline.kline_store import refresh_shards
            refresh_shards(store, src=STORE, log=None)
        except Exception:
            pass
        print('[qmt_store_sync] 更新 %d 只 / 新增 %d 只 -> kline_store' % (updated, added))
    return updated, added


if __name__ == '__main__':
    print(sync())
