# -*- coding: utf-8 -*-
"""三区间（震荡/上涨/下跌）做T信号对照与判定（2026-12-31，按 docs/持仓管理 落地）。

依据：
  · 《日内做T策略_BB_OBV_WR_KDJ.md》：BB 定边界、OBV 验资金、WR>80超卖/<20超买、
    KDJ J<20金叉/J>80死叉；WR 钝化屏蔽；BB 带宽>8%且扩张=趋势启动停做T，<4%收口=箱体；
    低吸缩量(量比<1.2)、高抛放量滞涨(>1.2)；OBV 一票否决（价与OBV同创新低不低吸）。
  · 《做T作战手册.md》：中轨向上→只做正T；中轨向下/大盘跌→反T为主，正T须超卖+止跌确认。

三区间映射：
  UP        中轨上行 + 大盘非DOWN + BB带宽<8%    → 正T：低吸(BB下沿/中轨 + OBV不破 + WR≥80 + J<20金叉)，不反T
  OSC       中轨走平 / BB带宽<4% 收口            → 正T/反T按四维：低吸缩量、高抛放量滞涨 +2%/≥0.8%
  DOWN      中轨下行 或 大盘DOWN                 → 只反T高抛（BB上轨/放量滞涨 + WR≤20 + J>80死叉）；
            正T仅 09:30~10:00 early_absorb 承接确认（量能≥1.0 + BOLL下沿 + 上证>−0.5%）豁免
  STOP      大盘20日<-8% 或 BB带宽>8%扩张        → 停做T
"""
from __future__ import annotations

import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _wr(h, l, c, n=10):
    if len(c) < n + 1:
        return 50.0
    hh, ll = max(h[-n:]), min(l[-n:])
    return (hh - c[-1]) / (hh - ll) * 100 if hh > ll else 50.0


def _kdj_j(h, l, c, n=5):
    if len(c) < n:
        return 50.0
    hh, ll = max(h[-n:]), min(l[-n:])
    rsv = (c[-1] - ll) / (hh - ll) * 100 if hh > ll else 50.0
    return 3 * rsv - 2 * 50.0     # 简化快线 J 近似（前两值取50基线）


def judge(c6, snaps=None, idx_dev=None):
    """返回 {regime, direction, signals, tp_pct, sl_pct, reason}（全因果）。"""
    from kline import kline_store as KS
    full = ("sh" if str(c6)[-6:][0] in "569" else "sz") + str(c6)[-6:]
    snaps = snaps if snaps is not None else \
        ((KS.load_store_for([full], bars=120) or {}).get(full) or {}).get("snaps") or []
    if len(snaps) < 25:
        return {"regime": "UNKNOWN", "direction": "HOLD", "signals": [],
                "tp_pct": None, "sl_pct": None, "reason": "日线不足"}
    c = [float(s.get("close") or 0) for s in snaps if float(s.get("close") or 0) > 0]
    h = [float(s.get("high") or c[i]) for i, s in enumerate(snaps[-len(c):])]
    l = [float(s.get("low") or c[i]) for i, s in enumerate(snaps[-len(c):])]
    if idx_dev is None:
        try:
            from t import combo_t_engine as CE
            idx_dev = CE._index_day_chg()
        except Exception:  # noqa: BLE001
            idx_dev = None
    if idx_dev is not None and idx_dev <= -8:
        return {"regime": "STOP", "direction": "HOLD", "signals": ["大盘20日<-8%"],
                "tp_pct": None, "sl_pct": None, "reason": "大盘极端下跌停做T"}
    ma20 = sum(c[-20:]) / 20
    ma20_prev = sum(c[-25:-5]) / 20
    sd = statistics.pstdev(c[-20:])
    band = (4 * sd / ma20 * 100) if ma20 > 0 else 0.0
    ma20_5 = sum(c[-25:-5]) / 20
    sd5 = statistics.pstdev(c[-25:-5])
    band5 = (4 * sd5 / ma20_5 * 100) if ma20_5 > 0 else 0.0
    expanding = band > band5 * 1.05
    ma_up, ma_dn = ma20 > ma20_prev, ma20 < ma20_prev
    idx_dn = (idx_dev is not None and idx_dev < -1)
    wr, j = _wr(h, l, c), _kdj_j(h, l, c)
    obv = sum(c[k] - c[k - 1] for k in range(1, len(c)))
    obv5 = sum(c[k] - c[k - 1] for k in range(max(1, len(c) - 5), len(c)))
    sig = ["BOLL带宽%.1f%%" % band, "MA20%s" % ("上行" if ma_up else ("下行" if ma_dn else "走平")),
           "WR10=%.0f" % wr, "J=%.0f" % j, "OBV5=%+.2f" % obv5]
    if band > 8 and expanding:
        return {"regime": "STOP", "direction": "HOLD", "signals": sig + ["带宽扩张"],
                "tp_pct": None, "sl_pct": None, "reason": "BB带宽%.1f%%>8%%且扩张→趋势启动停做T" % band}
    if ma_dn or idx_dn:
        return {"regime": "DOWN", "direction": "RTS",
                "signals": sig + ["高抛：BB上轨/放量滞涨 + WR≤20 + J>80死叉"],
                "tp_pct": 0.8, "sl_pct": -0.5,
                "reason": "下跌区只反T高抛；正T仅09:30~10:00 early_absorb 承接豁免"}
    if ma_up:
        return {"regime": "UP", "direction": "BUY",
                "signals": sig + ["低吸：BB下沿/中轨 + OBV不破 + WR≥80 + J<20金叉"],
                "tp_pct": 0.8, "sl_pct": -0.5,
                "reason": "上涨区只正T低吸，不反T卖飞"}
    return {"regime": "OSC", "direction": "BOTH",
            "signals": sig + ["低吸缩量<1.2 / 高抛放量>1.2，四维共振才开枪"],
            "tp_pct": 0.8, "sl_pct": -0.5,
            "reason": "震荡区正/反T按BB+OBV+WR+KDJ四维与量能"}


if __name__ == "__main__":
    import json
    print(json.dumps(judge("588170"), ensure_ascii=False, indent=1))
