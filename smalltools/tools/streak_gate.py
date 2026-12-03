# -*- coding: utf-8 -*-
"""DAG 节点 `streak_gate`：按手册 §37.4 的连板规则过滤短线候选池（2026-11-05）。

接线：三条三态短线 XML 里 `n_ai → n_streak_gate → n_orders`，
      `n_orders` 用 `<param name="sourceNode" value="n_streak_gate" />` 取筛后池
      （PC `generate_orders` 与 APK `GenerateOrdersNode` 都支持 sourceNode）。

口径（与 `_limit_streak_hint.gate_keep` 单一事实源一致）：
  N=0/1 保留；N=2 剔除；N=3 仅「低位 pos60<=40 + 累计<=45% + 大盘不跌透」保留；
  N>=4 剔除；N>=1 另加硬剔除 pos60>60 / 累计>70% / 换手>15% / 换手板(下影>3%)。

config（XML 小写 `<param>`）：
  mode        = on(默认, 真过滤) | report(只记 notes 不筛) | off(完全不跑)
  sourceNode  = n_ai（上游候选池 stage key）
  allowN3     = true（N=3 组合 A 放行）
  hardFilter  = true（硬剔除四条件）
⚠ 覆盖率实测（§37.7）：实盘短线候选里连板票仅 2.8%，本闸门命中率很低；
  默认仍为 on（用户要求生效），但可用 mode=report 观察、mode=off 关闭。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

from collections import Counter


def _bool(v, default=True):
    if v is None:
        return default
    return str(v).strip().lower() not in ('0', 'false', 'no', 'off', '')


def _code_of(item):
    if isinstance(item, (tuple, list)) and item:
        return str(item[0])
    if isinstance(item, dict):
        for k in ('code', 'secid', 'stock_code', 'symbol', 'stockCode'):
            if item.get(k):
                return str(item[k])
    return None


def run(ctx, node, inputs):
    cfg = dict(node.config or {})
    mode = str(cfg.get('mode') or 'on').strip().lower()
    src = str(cfg.get('sourceNode') or 'n_ai')
    pool = ctx.get(src)
    if pool is None and isinstance(inputs, dict):
        pool = inputs.get(src)
    if mode == 'off' or not isinstance(pool, (list, dict)) or not pool:
        return pool

    from first_limit.limit_streak_hint import streak_of, features, gate_keep, norm_code
    asof = cfg.get('asof') or getattr(ctx, 'asof', None)
    allow_n3 = _bool(cfg.get('allowN3'), True)
    hard_filter = _bool(cfg.get('hardFilter'), True)

    is_dict = isinstance(pool, dict)
    items = list(pool.items()) if is_dict else list(pool)
    kept, reasons = [], Counter()
    for it in items:
        raw = it[0] if is_dict else it
        code = _code_of(raw)
        if not code:
            kept.append(it)
            continue
        try:
            secid = norm_code(code)
            n, i, snaps = streak_of(secid, asof)
            feat = features(snaps, secid, i, n, asof)
        except Exception:  # noqa: BLE001
            kept.append(it)
            continue
        keep, why = gate_keep(n, feat, allow_n3=allow_n3, hard_filter=hard_filter)
        if keep:
            kept.append(it)
        else:
            reasons[why] += 1

    out = dict(kept) if is_dict else kept
    try:
        detail = '/'.join('%s×%d' % (k, v) for k, v in reasons.most_common(4))
        ctx.notes.append(
            '[%s] 连板闸门 mode=%s 池%d→保留%d 剔除%d%s'
            % (node.id, mode, len(items), len(kept), len(items) - len(kept),
               ('（' + detail + '）') if detail else ''))
    except Exception:  # noqa: BLE001
        pass
    # report 档只记录命中量，绝不改变传给 n_orders 的候选池
    return pool if mode == 'report' else out
