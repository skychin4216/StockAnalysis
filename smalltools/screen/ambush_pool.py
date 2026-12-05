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
    os.path.join(ROOT, 'data', 'picks', '_ambush_top5.json'),
    os.path.join(ROOT, 'data', 'picks', '_ambush_live_picks.json'),
    os.path.join(ROOT, 'data', 'picks', '_resonance_ambush.json'),
    os.path.join(ROOT, 'data', 'picks', '_dip_universe_cache.json'),
    os.path.join(ROOT, 'data', 'picks', '_dividend_selection.json'),
    os.path.join(ROOT, 'data', 'picks', '_etf_ds_picks.json'),
    os.path.join(ROOT, 'data', 'picks', '_etf_live_picks.json'),
]


def _norm(c):
    c = str(c or '').strip()
    if len(c) > 6 and c[:2].lower() in ('sh', 'sz', 'bj'):
        return c[:2].lower() + c[2:]
    if len(c) == 6:
        return ('sh' if c[0] in '659' else 'sz') + c
    return c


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


def _n_ambush_pool(ctx, node, inputs):
    src = dict((inputs or {}).get('wbo_load') or {})
    store = src.get('store') or {}
    cfg = getattr(node, 'config', {}) or {}
    if os.environ.get('AMBUSH_POOL', '').strip().lower() in ('0', 'off', 'false'):
        return dict(src, pool_note='AMBUSH_POOL=off，全池')
    min_pool = int(cfg.get('minPool') or 3)
    codes = collect_codes()
    sub = {k: v for k, v in store.items() if k in codes}
    if len(sub) < min_pool:
        return dict(src, pool_note='埋伏池仅 %d 只 → 回落全池 %d' % (len(sub), len(store)))
    return dict(src, store=sub, pool_note='埋伏池前置 %d 只' % len(sub))
