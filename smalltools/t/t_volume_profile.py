# -*- coding: utf-8 -*-
"""日内分时量能/成交额画像 + 正T低吸量能自适应（2026-12-28 §272/§273）。

统计源：data/stats_archive/t_588170_intraday_volume_{5,10,30}m_20261228.json
（588170 246 交易日 1m 真实 bar，按每日总量/总额归一化后跨日平均）。

结论：量能与高低点高度集中在 09:30-10:00（30min 量占 30.3%、3.33x，高点 42.3%/低点 41.5%）、
10:00-10:30（14.8%）、14:30-15:00（10.9%、低点 19.1%）；11:30-13:00 地量。
5/10min 细化显示 09:30-09:35 单桶量占 9.4%（6.2x 均匀）、09:35-09:40 次之。
A/B 显示「放量瞬间硬闸」会伤正T（胜率 5.7%/net -4136），故量能只用于：
  ① 时段画像/展示；② 低吸限价下浮 tick 的自适应：缩量(vr<0.8)少下浮1tick买更近，
  放量(vr>1.3)多下浮1tick不接飞刀（87 低开日 net 5951→6230、胜率 62.1%→63.2%）。
"""
import argparse
import io
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ARCHIVE_DIR = os.path.join(ROOT, "data", "stats_archive")
MINUTE_PATH = os.path.join(ROOT, "data", "qmt_bridge", "minute_export.json")


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def stat_file(granularity=30, code="588170"):
    g = int(granularity)
    return os.path.join(ARCHIVE_DIR, "t_%s_intraday_volume_%dm_20261228.json" % (str(code)[-6:], g))


def bucket_of(hms, granularity=30):
    """HHMM/HHMMSS/HH:MM → '09:30-10:00'；非交易时段返回 None。"""
    s = str(hms or "").replace(":", "")
    if len(s) < 4:
        return None
    try:
        m = int(s[:2]) * 60 + int(s[2:4])
    except ValueError:
        return None
    if not (570 <= m < 900):
        return None
    step = max(1, int(granularity))
    st = ((m - 570) // step) * step + 570
    en = st + step
    return "%02d:%02d-%02d:%02d" % (st // 60, st % 60, en // 60, en % 60)


def profile(granularity=30, code="588170"):
    p = stat_file(granularity, code)
    if not os.path.isfile(p) and int(granularity) == 30:
        p = os.path.join(ARCHIVE_DIR, "t_588170_intraday_volume_20261228.json")
    return _load(p, {}) or {}


def today_bars(code="588170", minute_path=None):
    bars = (_load(minute_path or MINUTE_PATH, {}) or {}).get("bars") or {}
    seq = (bars.get(str(code)[-6:] + ".SH") or bars.get("sh" + str(code)[-6:])
           or bars.get(str(code)[-6:]) or [])
    today = time.strftime("%Y%m%d")
    return [b for b in seq if str(b.get("t") or "").startswith(today)]


def intraday_vr(code="588170", bars=None, n=5, minute_path=None):
    """最近 1m 成交量 / 前 n 根均量；无数据保守返回 1.0。"""
    seq = bars if bars is not None else today_bars(code, minute_path)
    if not seq or len(seq) < 2:
        return 1.0
    cur = float(seq[-1].get("v") or 0)
    prev = [float(b.get("v") or 0) for b in seq[-(n + 1):-1]]
    avg = sum(prev) / len(prev) if prev else 0.0
    return round(cur / avg, 2) if avg > 0 else 1.0


def adjust_offset(base_ticks, vr):
    """按 1m 量比自适应低吸挂单下浮 tick 数（§273 A/B，阈值单一事实源 t_common）。"""
    ticks = int(base_ticks)
    try:
        from t import t_common as _TC
        lo, hi = _TC.FWD_VR_SHRINK, _TC.FWD_VR_EXPAND
    except Exception:  # noqa: BLE001
        lo, hi = 0.8, 1.3
    if vr < lo:
        return max(1, ticks - 1), "缩量止跌(量比%.2f)买近1tick" % vr
    if vr > hi:
        return ticks + 1, "放量波动(量比%.2f)挂远1tick" % vr
    return ticks, "量比%.2f常态" % vr


def live_snapshot(code="588170", granularity=30):
    """当日累计成交额 + 当前时段历史量占比/放大倍数（只读，不写桥）。"""
    doc = profile(granularity, code)
    by = {r["bucket"]: r for r in (doc.get("buckets") or [])}
    now = time.strftime("%H:%M")
    bk = bucket_of(now, granularity)
    seq = today_bars(code)
    amount = sum(float(b.get("v") or 0) * float(b.get("c") or 0) for b in seq)
    ref = by.get(bk) or {}
    return {
        "code": str(code)[-6:], "granularity": int(granularity),
        "bucket": bk, "now": now,
        "amount_yi": round(amount / 1e8, 3),
        "bars_today": len(seq),
        "vr_1m": intraday_vr(code, seq),
        "hist_vol_share_pct": ref.get("vol_share_pct"),
        "hist_vol_mult": ref.get("vol_mult_vs_uniform"),
        "hist_high_pct": ref.get("day_high_pct"),
        "hist_low_pct": ref.get("day_low_pct"),
    }


def summary_line(code="588170", granularity=30):
    """一行中文画像，供操作参数/计划状态行展示。"""
    snap = live_snapshot(code, granularity)
    bk = snap["bucket"]
    if not bk:
        return "分时量能(%dmin)：非交易时段（历史高位量 09:30-10:00 30.3%% / 14:30-15:00 10.9%%）" % granularity
    return ("分时量能(%dmin)：%s 历史量占%s%%(%.2fx)·高%s%%/低%s%% ｜ 量比%.2f 当日成交额%.2f亿(%d根1m)"
            % (snap["granularity"], bk, snap["hist_vol_share_pct"],
               snap["hist_vol_mult"] or 0, snap["hist_high_pct"], snap["hist_low_pct"],
               snap["vr_1m"], snap["amount_yi"], snap["bars_today"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--granularity", type=int, default=30, choices=[5, 10, 30])
    ap.add_argument("--code", default="588170")
    a = ap.parse_args()
    print(summary_line(a.code, a.granularity))
    doc = profile(a.granularity, a.code)
    rows = doc.get("buckets") or []
    if rows:
        print("  样本 %d 日 / %d 桶 / 均匀占比 %.2f%%" % (
            doc.get("n_days"), len(rows), doc.get("uniform_share_pct") or 0))
        print("  TOP量: " + "、".join("%s(%.2f%%)" % (r["bucket"], r["vol_share_pct"])
                                    for r in sorted(rows, key=lambda x: -x["vol_share_pct"])[:5]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
