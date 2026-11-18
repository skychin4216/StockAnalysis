# -*- coding: utf-8 -*-
"""共振候选「趋势 + 基本面」综合评分（2026-11-18 用户需求）——只做一只票时选最优。

用户口径：「只做一只票，一定要从候选中选到趋势和基本面最好的那只」。
PC 端无完整财报库，用**可得数据代理**基本面（明确标注，不冒充真实财报）：
  基本面代理 = 市值适中(100~2000亿) + 换手适中(0.5~8%) + 板块强度排名 + 行业景气
  趋势分     = MA10/MA20 排列 + 收盘位置 + 共振历史有效收益
最终 = 0.35*趋势 + 0.35*有效性 + 0.20*基本面代理 + 0.10*共振强度。

单一事实源，返回 score 0~100 + 各项拆分，供执行器排序与 GUI 展示。
"""
from __future__ import print_function
import json
import os
import time
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


def fundamental_proxy(code, item=None, snap=None, sector_rank=None):
    """基本面代理评分 0~100（市值/换手/板块强度）。缺数据返回中性 50。"""
    snap = snap or {}
    score = 50.0
    reasons = []
    mv = snap.get("mv_total_yi")
    if isinstance(mv, (int, float)) and mv > 0:
        if 100 <= mv <= 2000:
            score += 12; reasons.append("市值%.0f亿适中+12" % mv)
        elif mv < 50:
            score -= 12; reasons.append("市值%.0f亿偏微盘-12" % mv)
        elif mv > 5000:
            score -= 6; reasons.append("市值%.0f亿超大盘-6" % mv)
    to = snap.get("turnover")
    if isinstance(to, (int, float)) and to > 0:
        if 0.8 <= to <= 8:
            score += 10; reasons.append("换手%.1f%%适中+10" % to)
        elif to > 15:
            score -= 10; reasons.append("换手%.1f%%过热-10" % to)
    if sector_rank is not None:
        try:
            r = float(sector_rank)
            score += _clamp(20 - r * 2, -10, 20)
            reasons.append("板块排名%.0f" % r)
        except Exception:  # noqa: BLE001
            pass
    return _clamp(score), "; ".join(reasons) or "无基本面代理数据，按中性50"


def trend_score(snaps, trend_label=""):
    """趋势评分 0~100：MA10/MA20 排列 + 收盘离 MA20 位置 + 标签。"""
    vals = [float(s["close"]) for s in snaps if s.get("close")]
    if len(vals) < 20:
        return 50.0
    ma10 = sum(vals[-10:]) / 10.0
    ma20 = sum(vals[-20:]) / 20.0
    prev10 = sum(vals[-13:-3]) / 10.0 if len(vals) >= 13 else ma10
    c = vals[-1]
    s = 50.0
    if ma10 > ma20 > 0:
        s += 15
    if ma10 >= prev10 * 1.001:
        s += 12
    if c >= ma10:
        s += 10
    if "多头" in trend_label or "站上MA10·MA20" in trend_label:
        s += 10
    if "下行" in trend_label or "下跌" in trend_label:
        s -= 15
    return _clamp(s)


def effectiveness_score(eff_avg, eff_win, eff_n):
    """共振历史有效性评分：均收益/胜率/样本数。"""
    s = 50.0
    s += _clamp(float(eff_avg) * 10, -20, 25)
    s += (float(eff_win) - 50) * 0.4
    s += min(10, int(eff_n) * 2)
    return _clamp(s)


def score_candidate(code, snaps, item, trend_label, eff_avg, eff_win, eff_n,
                    resonance, snapshot=None, sector_rank=None):
    """综合评分与拆分。"""
    snap = (snapshot or {}).get(code) or {}
    fb, fb_reason = fundamental_proxy(code, item, snap, sector_rank)
    tr = trend_score(snaps, trend_label)
    ef = effectiveness_score(eff_avg, eff_win, eff_n)
    rs = _clamp(50 + (int(resonance) - 3) * 15)
    # 2026-11-18 审查修：基本面代理依赖的市值/换手快照若过期(>7天)，20%权重会误导排序
    # （当前 _market_snapshot 停留在 2026-09-02）。过期则基本面权重归零，其余三项按比例归一化。
    snap_asof = str((snapshot or {}).get("_asof") or (snapshot or {}).get("updated") or "")
    if snap_asof:
        stale = snap_asof[:10] < (dt.date.today() - dt.timedelta(days=7)).isoformat()
    else:
        # 无日期字段时兜底：用文件修改时间判断是否超过7天（当前 _market_snapshot 2026-09-02 陈旧）
        try:
            mt = os.path.getmtime(os.path.join(ROOT, "data", "_market_snapshot.json"))
            stale = (time.time() - mt) > 7 * 86400
            snap_asof = dt.datetime.fromtimestamp(mt).strftime("%Y-%m-%d") + "(文件时间)"
        except Exception:  # noqa: BLE001
            stale = False
    if stale:
        total = (0.35 * tr + 0.35 * ef + 0.10 * rs) / 0.80
        formula = "快照过期(%s)·基本面权重归零·其余归一化" % snap_asof[:10]
        fb_reason = "快照过期，不计基本面：" + fb_reason
    else:
        total = 0.35 * tr + 0.35 * ef + 0.20 * fb + 0.10 * rs
        formula = "0.35趋势+0.35有效性+0.20基本面代理+0.10共振强度"
    return {
        "score": round(total, 2),
        "trend_score": round(tr, 2),
        "eff_score": round(ef, 2),
        "fundamental_proxy": round(fb, 2),
        "fundamental_note": fb_reason,
        "resonance_score": round(rs, 2),
        "snapshot_stale": stale,
        "formula": formula,
    }


def load_snapshot():
    """读快照并附带时效标记（generator 自述每周更新，>7天视为过期）。"""
    d = _load(os.path.join(ROOT, "data", "_market_snapshot.json"))
    if isinstance(d, dict):
        d = dict(d)
        d.setdefault("_asof", "")
    return d


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("code", nargs="?", default="sh600188")
    a = ap.parse_args()
    from _kline_store import load_store
    st = load_store()
    snaps = [s for s in (st.get(a.code, {}).get("snaps") or []) if s.get("close")][-80:]
    print(json.dumps(score_candidate(a.code, snaps, st.get(a.code, {}), "",
                                     1.0, 55, 5, 3, load_snapshot()),
                     ensure_ascii=False, indent=2))
