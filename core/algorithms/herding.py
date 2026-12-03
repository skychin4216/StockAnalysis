"""主力抱团 vs 投机小票 判别 + 超跌弹性（core.algorithms.herding）。

用户观察：抱团票（如东山精密）7 月大跌后又能拉起来——机构难以一次性出货，
深套后自救/回补意愿强，超跌弹性大；而小票是机构短炒，获利即走，难有二次弹性。

思路：用**历史量价统计**区分两类行为，而非只看单日主力净额。
  · 累积强度 acc_ratio = 上涨日成交量 / (上涨+下跌日成交量)：抱团票长期 >0.55（持续吸筹/锁仓）
  · 换手稳定 turnover_cv：抱团票低（锁仓），投机票高（进出频繁）
  · 深跌后恢复 recovery：从区间最大回撤谷底到当前的恢复幅度：抱团票恢复快、投机票躺平
  · 筹码：_chip_dist 主力成本位置（主力在现价上方套牢 → 自救动机强）
输出 herding_score(0~1) 与 oversold_elasticity = herding_score × 近期回撤幅度。
"""
from __future__ import annotations

import os
import sys

_SMALL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)


def _norm(x, lo, hi):
    if hi <= lo:
        return 0.0
    return max(0.0, min(1.0, (x - lo) / (hi - lo)))


def analyze(snaps, chip=None):
    """snaps: 升序日线；chip: _chip_dist.compute() 结果（可 None）。"""
    if not snaps or len(snaps) < 40:
        return {"herding_score": 0.0, "label": "数据不足", "acc_ratio": 0.0,
                "turnover_cv": 0.0, "max_dd": 0.0, "recent_dd": 0.0,
                "recovery": 0.0, "oversold_elasticity": 0.0,
                "chip_profit": None, "main_above": None}
    sub = snaps[-120:]
    closes = [float(s["close"]) for s in sub]
    vols = [float(s.get("volume") or 0) for s in sub]
    ups = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    up_vol = sum(vols[i + 1] for i, d in enumerate(ups) if d > 0)
    dn_vol = sum(vols[i + 1] for i, d in enumerate(ups) if d <= 0)
    acc_ratio = up_vol / (up_vol + dn_vol) if (up_vol + dn_vol) > 0 else 0.5

    turns = [float(s.get("turnover") or 0) for s in sub if s.get("turnover") is not None]
    if len(turns) > 5:
        m = sum(turns) / len(turns)
        sd = (sum((t - m) ** 2 for t in turns) / len(turns)) ** 0.5
        turnover_cv = sd / m if m > 0 else 1.0
    else:
        turnover_cv = 1.0

    # 区间最大回撤 + 谷底恢复
    cur_peak = closes[0]
    trough = closes[0]
    max_dd = 0.0
    for c in closes:
        cur_peak = max(cur_peak, c)
        dd = (c / cur_peak - 1) if cur_peak > 0 else 0
        if dd < max_dd:
            max_dd = dd
        if c < trough:
            trough = c
    recovery = (closes[-1] / trough - 1) if trough > 0 else 0.0

    rec_peak = max(closes[-60:]) if len(closes) >= 60 else max(closes)
    recent_dd = (closes[-1] / rec_peak - 1) if rec_peak > 0 else 0.0

    chip_profit = chip.get("profit_ratio") if isinstance(chip, dict) else None
    main_above = chip.get("main_at_above_now") if isinstance(chip, dict) else None

    herding = (0.40 * _norm(acc_ratio, 0.50, 0.62)
               + 0.25 * _norm(recovery, 0.20, 0.80)
               + 0.20 * _norm(1 - turnover_cv, 0.0, 0.6)
               + 0.15 * _norm(-max_dd, 0.10, 0.45))
    if main_above:
        herding += 0.05   # 主力套牢中 → 自救动机
    herding = max(0.0, min(1.0, herding))

    oversold_elasticity = herding * max(0.0, -recent_dd)
    label = "抱团" if herding >= 0.55 else ("混合" if herding >= 0.35 else "投机")
    return {"herding_score": round(herding, 3), "label": label,
            "acc_ratio": round(acc_ratio, 3), "turnover_cv": round(turnover_cv, 3),
            "max_dd": round(max_dd * 100, 1), "recent_dd": round(recent_dd * 100, 1),
            "recovery": round(recovery * 100, 1),
            "oversold_elasticity": round(oversold_elasticity, 3),
            "chip_profit": chip_profit, "main_above": main_above}


def batch(secids, store, workers=4):
    """批量：secids → {secid: herding 结果}（含筹码）。"""
    try:
        from signals import chip_dist as _chip_dist 
    except Exception:  # noqa: BLE001
        _chip_dist = None
    out = {}
    for secid in secids:
        ent = store.get(secid)
        if not ent:
            continue
        snaps = (ent.get("snaps") or [])[-120:]
        chip = None
        if _chip_dist is not None:
            try:
                chip = _chip_dist.compute(snaps)
            except Exception:  # noqa: BLE001
                chip = None
        out[secid] = analyze(snaps, chip=chip)
    return out
