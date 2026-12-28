# -*- coding: utf-8 -*-
"""日内分时量能/成交额画像（2026-12-28 §272）。

统计源：data/stats_archive/t_588170_intraday_volume_20261228.json
（588170 246 交易日 1m 真实 bar，按每日总量/总额归一化后跨日平均）。

结论：量能与高低点高度集中在 09:30-10:00（量占 30.3%、3.33x，高点 42.3%/低点 41.5%）、
10:00-10:30（14.8%）、14:30-15:00（10.9%、低点 19.1%）；11:30-13:00 地量。
但 A/B 显示「放量瞬间」不宜作为硬入场闸（spike13 胜率 5.7%/net -4136），
仅用于时段画像与展示，不改变下单逻辑。
"""
import io
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STAT = os.path.join(ROOT, "data", "stats_archive", "t_588170_intraday_volume_20261228.json")
MINUTE_PATH = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def bucket_of(hms):
    """HHMM/HHMMSS/HH:MM → '09:30-10:00'；非交易时段返回 None。"""
    s = str(hms or "").replace(":", "")
    if len(s) < 4:
        return None
    m = int(s[:2]) * 60 + int(s[2:4])
    if not (570 <= m < 900):
        return None
    st = ((m - 570) // 30) * 30 + 570
    return "%02d:%02d-%02d:%02d" % (st // 60, st % 60, (st + 30) // 60, (st + 30) % 60)


def profile():
    return _load(STAT, {}) or {}


def live_snapshot(code="588170"):
    """当日累计成交额 + 当前时段历史量占比/放大倍数（只读，不写桥）。"""
    doc = profile()
    rows = doc.get("buckets") or []
    by = {r["bucket"]: r for r in rows}
    now = time.strftime("%H:%M")
    bk = bucket_of(now)
    bars = (_load(MINUTE_PATH, {}) or {}).get("bars") or {}
    seq = (bars.get(str(code) + ".SH") or bars.get("sh" + str(code))
           or bars.get(str(code)) or [])
    today = time.strftime("%Y%m%d")
    seq = [b for b in seq if str(b.get("t") or "").startswith(today)]
    amount = sum(float(b.get("v") or 0) * float(b.get("c") or 0) for b in seq)
    ref = by.get(bk) or {}
    # 当前时段已走分钟内，量占比与历史全时段均值对比（>1=偏活跃）
    return {
        "code": str(code)[-6:], "bucket": bk, "now": now,
        "amount_yi": round(amount / 1e8, 3),
        "bars_today": len(seq),
        "hist_vol_share_pct": ref.get("vol_share_pct"),
        "hist_vol_mult": ref.get("vol_mult_vs_uniform"),
        "hist_high_pct": ref.get("day_high_pct"),
        "hist_low_pct": ref.get("day_low_pct"),
    }


def summary_line(code="588170"):
    """一行中文画像，供操作参数/计划状态行展示。"""
    snap = live_snapshot(code)
    bk = snap["bucket"]
    if not bk:
        return "分时量能：非交易时段（历史高位量 09:30-10:00 30.3% / 14:30-15:00 10.9%）"
    return ("分时量能：%s 历史量占%s%%(%.2fx)·高%s%%/低%s%% ｜ 当日成交额%.2f亿(%d根1m)"
            % (bk, snap["hist_vol_share_pct"], snap["hist_vol_mult"] or 0,
               snap["hist_high_pct"], snap["hist_low_pct"],
               snap["amount_yi"], snap["bars_today"]))


if __name__ == "__main__":
    print(summary_line())
