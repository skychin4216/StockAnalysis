# -*- coding: utf-8 -*-
"""首板三闸「二次启动」单一事实源（2026-11-10 落地，依据手册 §58.4）。

统计证据（`data/_stats/first_limit_gap_bt.json`，E 视图 G 组）：
  全部事前特征 = ①距上一次涨停 gap∈[6,20] 交易日 ②滚动60日连板温度计<10%（冷期）
                 ③D+1 开盘溢价≤1%（不追高开）
  → 全历史 n=759 胜53.5%/均D5+3.80%/pf1.72；近5年 n=215 胜53.0%/+3.70%/pf2.07
    （基线 1.30 / 1.11，§58.3 冷+不追高开 1.67 / 1.57）。

**分层**（关键：③ 需要当日开盘价，T-1 选股层拿不到，不能塞进 DAG 冒充无未来函数）：
  T-1 / 选股层：`scan()` 扫全池 W5 首板 + gap∈[6,20] + 冷期 → 候选（新增短线信号源）
  T 日 9:25~9:45：`check_premium()` 用今日开盘/昨收判溢价 ≤1% → 放行/剔除
  `apply_first_limit()` 在 `_publish_candidates.build_candidates` 里调用（与 apply_auction_direct 同构）

**判据与 §58.4 完全一致**：涨停 = CHG ≥ 板阈值−0.3（`_dragon_head.limit_thr`），
  剔除 close<=0 与 |CHG|>21% 复权毛刺；W5 首板 = 当日涨停且前 5 个交易日无涨停；
  gap = 本次涨停距上一次涨停的交易日间隔（无前板=首秀，按 §58.4 近5年 pf0.67 排除）。

开关 `FIRST_LIMIT_GATE` = report(默认，只记录命中零风险观察) / on(并入短线建仓) / off。

**双端口径（AGENTS.md §3.2，2026-11-10 用户澄清）**：PC = 主算（优先、最主要算者），
  APK = 同算法独立实现。本模块是 PC / exe 的单一事实源；APK 在 `push_latest.json`
  缺失 / 非当日 / 解析失败时，由 `app/.../strategy/trade/FirstLimitGate.kt`
  用本机 `daily_snapshot` 跑完全同式三闸本地兜底（source=`auto_local_first_limit`，
  与 PC 的 `auto_pc_*` 分开记账，不污染胜率台账）。**改任一端必须同步另一端**。
  exe 直接 import 本模块（不重写）。

用法：python smalltools/_first_limit_gate.py [--asof YYYY-MM-DD] [--json]
"""
import bisect
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "smalltools"))

from _limit_streak_hint import store as _store  # noqa: E402
from _dragon_head import limit_thr                          # noqa: E402

GAP_MIN, GAP_MAX = 6, 20
COLD, HOT = 0.10, 0.12
PREM_MAX = 1.0              # 次日开盘溢价上限 %
THERMO_WIN, THERMO_MIN_N = 60, 20
LOOKBACK = 200              # 每票只取最近 200 根，gap 最大 20 足够
GATE_MODE = os.environ.get("FIRST_LIMIT_GATE", "report").lower()

# 生产候选打分：gap 越接近统计峰值 9~10 日分越高（只影响并入后的排序，不改既有候选）
BASE_SCORE = 70

_CACHE = {}
_LOCK = threading.Lock()


def _latest_date(st):
    """数据末根交易日（不是系统今天）——盘前/非交易日必须用数据日期当 asof。"""
    d = ""
    for v in st.values():
        if isinstance(v, dict):
            sn = v.get("snaps") or []
            if sn:
                x = str(sn[-1].get("date") or "")[:10]
                if x > d:
                    d = x
    return d or time.strftime("%Y-%m-%d")


def _stamp():
    try:
        from _kline_store import store_path
        p = store_path()
        return (os.path.getmtime(p), os.path.getsize(p))
    except Exception:  # noqa: BLE001
        return None


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _dates(snaps):
    return [str(s.get("date") or "")[:10] for s in snaps]


def lu_flags(snaps, code):
    """涨停布尔数组，口径 = `_dragon_head.Panel.LU`（§58.4 回测同源）。"""
    th = limit_thr(code)
    cl = [_f(s.get("close")) for s in snaps]
    lu = [False] * len(snaps)
    for i in range(1, len(snaps)):
        if cl[i] <= 0 or cl[i - 1] <= 0:
            continue
        c = (cl[i] / cl[i - 1] - 1) * 100.0
        # 2026-11-12：毛刺阈值必须与板块涨跌幅上限联动。北交所 29.5% 涨停
        # 此前会被 abs(c)>21 一律滤掉 → bj 首板闸恒不命中。
        if abs(c) > max(21.0, th + 1.0):
            continue
        lu[i] = c >= th - 0.3
    return lu


def gap_of(snaps, code, asof=None):
    """→ dict(is_first, gap, i, date, close, prev_close)。
    gap=None 表示「首秀」（最近 LOOKBACK 根内无前板），§58.4 近5年首秀 pf0.67 → 不采用。"""
    sn = snaps[-LOOKBACK:] if len(snaps) > LOOKBACK else snaps
    ds = _dates(sn)
    i = len(sn) - 1 if not asof else bisect.bisect_right(ds, str(asof)[:10]) - 1
    out = {"is_first": False, "gap": None, "i": i, "date": ds[i] if i >= 0 else "",
           "close": 0.0, "prev_close": 0.0}
    if i < 1:
        return out
    lu = lu_flags(sn, code)
    out["close"] = _f(sn[i].get("close"))
    out["prev_close"] = _f(sn[i - 1].get("close"))
    if not lu[i] or any(lu[max(0, i - 5):i]):
        return out
    last = None
    for j in range(i - 6, -1, -1):
        if lu[j]:
            last = j
            break
    out["is_first"] = True
    out["gap"] = (i - last) if last is not None else None
    return out


def thermo_rate(st, asof=None, window=THERMO_WIN, min_n=THERMO_MIN_N):
    """滚动 `window` 交易日「已完成 W5 首板事件的 D+1 涨停率」→ (rate, n)。

    严格无未来函数：只统计事件日 < asof（其 D+1 ≤ asof，结果已发生）。
    rate=None 表示样本不足 min_n，此时按「不确定」处理（不判冷、不判热）。
    """
    asof = str(asof or time.strftime("%Y-%m-%d"))[:10]
    all_dates = set()
    for v in st.values():
        if isinstance(v, dict):
            for s in (v.get("snaps") or [])[-LOOKBACK:]:
                d = str(s.get("date") or "")[:10]
                if d and d <= asof:
                    all_dates.add(d)
    dates = sorted(all_dates)
    if len(dates) < 8:
        return None, 0
    dpos = {d: k for k, d in enumerate(dates)}
    ai = dpos.get(asof)
    if ai is None:
        ai = len(dates) - 1
    lo = max(0, ai - window)

    events = []
    for code, v in st.items():
        if not isinstance(v, dict):
            continue
        sn = (v.get("snaps") or [])[-LOOKBACK:]
        if len(sn) < 8:
            continue
        lu = lu_flags(sn, code)
        ds = _dates(sn)
        for k, d in enumerate(ds):
            t = dpos.get(d)
            if t is None or t < lo or t >= ai or not lu[k]:
                continue
            if any(lu[max(0, k - 5):k]):
                continue
            d1 = bool(lu[k + 1]) if k + 1 < len(lu) else False
            events.append(d1)
    n = len(events)
    if n < min_n:
        return None, n
    return sum(events) / n, n


def _in_auction_window(now=None):
    """09:25~09:45：今日开盘价已定，溢价闸才有意义（与 _publish_candidates 同窗口）。"""
    import datetime as _dt
    now = now or _dt.datetime.now()
    hm = now.hour * 60 + now.minute
    return 9 * 60 + 25 <= hm <= 9 * 60 + 45


def check_premium(prev_close, open_px):
    """→ (premium%, 是否放行)。9:25 竞价层专用；无价格返回 (None, True) 不误杀。"""
    if not prev_close or not open_px or prev_close <= 0 or open_px <= 0:
        return None, True
    prem = (open_px / prev_close - 1) * 100.0
    return round(prem, 2), prem <= PREM_MAX


def scan(asof=None, st=None, require_cold=True):
    """T-1 选股层：扫全池符合「W5 首板 + gap∈[6,20] + 冷期」的二次启动候选。

    → (rows, meta)；rows 每项 {secid,name,gap,close,prev_close,asof,score,src}。
    """
    st = st or _store()
    asof = str(asof or _latest_date(st))[:10]
    key = (asof, _stamp(), bool(require_cold))
    with _LOCK:
        cached = _CACHE.get(key)
    if cached:
        return [dict(r) for r in cached[0]], dict(cached[1])
    rate, n = thermo_rate(st, asof)
    cold_ok = rate is not None and rate < COLD
    meta = {"asof": asof, "thermo_rate": None if rate is None else round(rate, 4),
            "thermo_n": n, "cold": cold_ok, "cold_thr": COLD,
            "gap_range": [GAP_MIN, GAP_MAX], "stocks": len(st),
            "premium_max": PREM_MAX, "src": "first_limit_gate"}
    if require_cold and not cold_ok:
        meta["hits"] = 0          # CLI / 下游统一读 hits，缺键会 KeyError
        meta["skipped"] = "温度计样本不足或非冷期（§58.4：热期追板 pf1.06）"
        with _LOCK:
            _CACHE.clear()
            _CACHE[key] = ([], dict(meta))
        return [], meta

    rows = []
    for code, v in st.items():
        if not isinstance(v, dict):
            continue
        sn = v.get("snaps") or []
        if len(sn) < 30:
            continue
        g = gap_of(sn, code, asof)
        if not g["is_first"] or g["gap"] is None:
            continue
        if not (GAP_MIN <= g["gap"] <= GAP_MAX):
            continue
        rows.append({
            "secid": code, "name": v.get("name") or code,
            "gap": g["gap"], "date": g["date"],
            "close": round(g["close"], 2), "prev_close": round(g["prev_close"], 2),
            "asof": asof, "src": "first_limit_gate",
            "score": round(BASE_SCORE + max(0, 10 - abs(g["gap"] - 9)), 1),
        })
    rows.sort(key=lambda x: (-x["score"], x["secid"]))
    meta["hits"] = len(rows)
    with _LOCK:
        _CACHE.clear()
        _CACHE[key] = ([dict(r) for r in rows], dict(meta))
    return rows, meta


def apply_first_limit(data, cache=None, mode=None, dry=False):
    """`_publish_candidates.build_candidates` 钩子（与 apply_auction_direct 同构）。

    report = 只把命中与温度计写进 data['first_limit_gate']（推送/日志可看），**不改候选池**；
    on     = 命中票并入 groups['短线'] 最前，若处于 9:25~9:45 窗口再用今日开盘价判溢价。
    """
    mode = (mode or GATE_MODE).lower()
    if mode == "off" or not isinstance(data, dict):
        return data
    try:
        rows, meta = scan()
    except Exception as e:  # noqa: BLE001
        # 下游统一读 hits/final_hits，异常分支缺键会 KeyError
        data["first_limit_gate"] = {"mode": mode, "error": str(e),
                                    "hits": 0, "final_hits": 0, "added": 0}
        return data
    meta["mode"] = mode
    meta["at"] = time.strftime("%H:%M:%S")

    # 9:25 竞价层：溢价闸（只在能拿到今日开盘价时生效，其余时段标 pending 不误杀）
    in_window = _in_auction_window()
    meta["in_auction_window"] = in_window
    meta["premium_checked"] = False
    if in_window and rows:
        # 竞价窗口内才向实时接口要今日开盘价；非窗口只做 T-1 扫描（零网络开销）
        try:
            import _auction as A
            gaps = A.gap_batch([r["secid"] for r in rows]) or {}
            kept = []
            for r in rows:
                g = gaps.get(r["secid"])
                if g is None:                       # 少数源返回裸码，兜底一次
                    g = gaps.get(str(r["secid"])[-6:])
                # gap_batch = 今开/昨收−1（%），昨收即首板当日收盘 → 与 §58.4 open_prem 同口径
                prem = None if g is None else float(g)
                r["premium"] = None if prem is None else round(prem, 2)
                if prem is not None and prem > PREM_MAX:
                    r["premium_block"] = True
                    continue
                if prem is None:
                    # 2026-11-12：拿不到开盘溢价时不能无条件放行，否则 mode=on 的
                    # 「开盘溢价≤1%」成本闸形同虚设。on 档跳过，report/off 档保留并标记。
                    r["premium_pending"] = True
                    if mode == "on":
                        continue
                kept.append(r)
            meta["premium_checked"] = True
            meta["premium_blocked"] = len(rows) - len(kept)
            rows = kept
        except Exception as e:  # noqa: BLE001
            meta["premium_error"] = str(e)
    meta["final_hits"] = len(rows)
    data["first_limit_gate"] = meta

    # on 模式只在 9:25~9:45 并入：溢价闸必须同窗口生效，否则 EOD 推送会绕过成本闸
    meta["on_requires_auction_window"] = not in_window
    if mode == "on" and rows and not dry and in_window:
        groups = data.setdefault("groups", {})
        short = groups.setdefault("短线", [])
        have = {str(x.get("secid")) for x in short if isinstance(x, dict)}
        add = []
        for r in rows:
            if r["secid"] in have:
                continue
            add.append({
                "secid": r["secid"], "name": r["name"], "ratio": r["score"],
                "signal_period": "短线", "src": "first_limit_gate",
                "close": r["close"], "limit_up": True,
                "note": "二次启动首板 gap=%d 冷期%.1f%%" % (r["gap"], (meta["thermo_rate"] or 0) * 100),
            })
        groups["短线"] = add + short
        meta["added"] = len(add)
    elif mode == "on" and rows:
        meta["added"] = 0
        meta["added_note"] = "仅 09:25~09:45 竞价窗口并入（溢价闸必须同窗口生效），当前轮只记录"
    return data


# ⚠ 不挂载 XML DAG 节点：本闸是「新增短线信号源」而不是「过滤既有候选池」，
#   挂到 n_streak_gate/n_orders 之间若 mode=on 会把非首板候选全杀光；挂 XML 还必须在
#   APK NodeRegistry 注册同名 module（否则三态链抛「未知模块」，见 2026-09-29
#   index_deviation 踩坑）；且溢价闸需要当日开盘价，不能塞进 T-1 DAG。
#   故 PC 侧走 build_candidates() 钩子；**APK 侧不是不改**：按 AGENTS.md §3.2
#   「PC 主算优先、APK 同算法独立实现」，本地 DAG 兜底分支由
#   app/.../strategy/trade/FirstLimitGate.kt 用 daily_snapshot 独立镜像同口径算法
#   （source=auto_local_first_limit 分开记账）。改任一端必须同步另一端。


if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser(description="首板三闸扫描（§58.4）")
    ap.add_argument("--asof", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true", help="忽略冷期条件，看全部 gap 命中")
    a = ap.parse_args()
    rows, meta = scan(a.asof, require_cold=not a.all)
    if a.json:
        print(json.dumps({"meta": meta, "rows": rows[:50]}, ensure_ascii=False, indent=1))
    else:
        print("温度计 rate=%s n=%d 冷期=%s 股票=%d 命中=%d（gap %d~%d）"
              % (meta["thermo_rate"], meta["thermo_n"], meta["cold"],
                 meta["stocks"], meta["hits"], GAP_MIN, GAP_MAX))
        for r in rows[:30]:
            print("  %-10s %-8s gap=%-3d 收=%-8.2f 分=%s %s"
                  % (r["secid"], r["name"], r["gap"], r["close"], r["score"], r["date"]))
        if meta.get("skipped"):
            print("  跳过：" + meta["skipped"])
