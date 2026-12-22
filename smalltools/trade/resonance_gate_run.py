# -*- coding: utf-8 -*-
"""DAG 节点 `resonance_gate`：个股买共振闸（2026-11-17 用户需求，短线链专用）。

接线：三条三态短线 XML `n_d5gate -> n_resgate -> n_lc_boost`。

用户口径：短线只在「有买点共振、且买共振出现后还没有卖点共振」的票里选。
回测依据（smalltools/resonance_timing_bt.py，全市场 2018-）：
  - 买共振后未出卖共振的票 f5 +2.3~2.7%/胜率 59~62%，
    已出卖共振的票 +0.1~0.5%/47%（约等于基线）→ 用户的「未卖」过滤成立；
  - 强度越高越强（>=3/4 档 > >=2 档）；当日/次日买入最优，卖共振出现即失效。

config（XML 小写 `<param>`）：
  mode        = report(默认, 只记 notes) | boost(active_buy +bonus / 其它 -penalty)
              | filter(硬过滤, 空池自动回退) | off
  sourceNode  = n_d5gate
  minStrong   = 3   买共振最低档
  fresh       = 10  买共振保鲜期（交易日）
  resBuyBonus = 3   boost/filter 时 active_buy 加分
  resPenalty  = 0   boost 模式非 active_buy 减分（0=不罚）
  env RESONANCE_GATE 可全局覆盖 mode（回测 A/B 用）。

APK 镜像：strategy/gate/ResonanceGate.kt + NodeRegistry 注册（阈值/判据同步改）。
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

import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

from resonance.resonance_gate import state_from_store, text_of  # noqa: F401


def _code_of(item):
    if isinstance(item, (tuple, list)) and item:
        return str(item[0])
    if isinstance(item, dict):
        for k in ("code", "secid", "stock_code", "symbol", "stockCode"):
            if item.get(k):
                return str(item[k])
    return None


def run(ctx, node, inputs):
    cfg = dict(node.config or {})
    env_mode = str(os.environ.get("RESONANCE_GATE") or "").strip().lower()
    mode = str(cfg.get("mode") or "report").strip().lower()
    if env_mode in ("off", "report", "boost", "filter", "priority"):
        mode = env_mode
    src = str(cfg.get("sourceNode") or "n_d5gate")
    pool = ctx.get(src)
    if pool is None and isinstance(inputs, dict):
        pool = inputs.get(src)
    if mode == "off" or not isinstance(pool, (list, dict)) or not pool:
        return pool

    min_strong = int(cfg.get("minStrong") or 3)
    fresh = int(cfg.get("fresh") or 10)
    bonus = float(cfg.get("resBuyBonus") or 3)
    penalty = float(cfg.get("resPenalty") or 0)
    cache = getattr(ctx, "cache", None) or {}

    is_dict = isinstance(pool, dict)
    items = list(pool.items()) if is_dict else list(pool)
    out, hits, states = [], 0, {}
    for it in items:
        code = _code_of(it)
        st = None
        if code:
            try:
                st = state_from_store(cache, code, min_strong=min_strong, fresh=fresh)
            except Exception:  # noqa: BLE001
                st = None
        ok = bool(st and st.get("active_buy"))
        if ok:
            hits += 1
        if mode == "filter":
            if ok and isinstance(it, (tuple, list)):
                out.append((it[0], float(it[1]) + bonus))
            elif ok:
                out.append(it)
        elif mode == "boost":
            adj = bonus if ok else -penalty
            if isinstance(it, (tuple, list)):
                out.append((it[0], float(it[1]) + adj))
            else:
                out.append(it)
        elif mode == "priority":
            # 2026-11-17 40 锚点 A/B 结论：filter 删票伤 top3/5 覆盖，boost 加分不换排序。
            # priority = 不删票、只把 active_buy 票提到池首（内部仍按原分数降序），
            # 让 top1/top3 优先命中共振票，同时保留全量候选给下游。
            out.append((it, ok))
        else:  # report：不改池
            out.append(it)
        if code and st:
            states[code] = st

    if mode == "priority":
        # 稳定排序：active_buy 优先，组内保持原分数降序
        out.sort(key=lambda x: -int(x[1]))
        out = [x[0] for x in out]

    # filter 空池回退（避免整轮空仓——2026-10-25 空闸教训的反面应用：主动设计回退）
    if mode == "filter" and not out:
        out = items
        try:
            ctx.notes.append("[%s] ⚠ filter 后空池，回退原池 %d 只" % (node.id, len(items)))
        except Exception:  # noqa: BLE001
            pass

    try:
        detail = "; ".join(
            "%s %s" % (c[-6:], text_of(s)) for c, s in list(states.items())[:3])
        ctx.notes.append(
            "[%s] 买共振闸 mode=%s minStrong=%d fresh=%d 活跃买共振 %d/%d%s"
            % (node.id, mode, min_strong, fresh, hits, len(items),
               ("（" + detail + "）") if detail else ""))
    except Exception:  # noqa: BLE001
        pass
    try:
        ctx.stage(node.id, out)
    except Exception:  # noqa: BLE001
        pass
    return pool if mode == "report" else out
