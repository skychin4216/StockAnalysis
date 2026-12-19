# -*- coding: utf-8 -*-
"""做T「高概率时段」条件概率算法（首次通过时间 / 风险率 hazard，2026-12-19）。

问题（用户）：10:30 拉升概率大，如果前面还没有拉升，能否等到这个时间再操作？有无参考算法？
方法（公开常用思路）：
  · **首次通过时间（First-Passage Time）+ 条件概率/风险率（Hazard Rate）**：
    把「自开盘起最大涨幅首次达到 +X%（默认 +1%）」视为事件；按 30 分钟时段统计：
      - 无条件：每个时段「首次达到 +X%」的占比（历史分布/时段季节性）；
      - 条件概率：在时点 t「尚未拉升」（到 t 的 running max 涨幅 < X）条件下，
        P(以后 30 分钟 / 60 分钟 / 当日剩余时间 达到 +X%)；
      - 条件期望：距首次达到的剩余中位分钟数。
    这正是生存分析（Kaplan-Meier / 寿命表）里的条件生存概率与离散风险率的离散版；
    交易上等价于「赛道/ORB(开盘区间突破) + VWAP/时段季节性」的量化版本：
    只有当「等待的条件概率 × 目标收益」期望 ≥ 当前操作 + 成本时，才值得等。
  · 叠加大盘：按所属板块指数当日涨跌分 走强(≥+0.3%)/震荡/走弱(≤-0.3%) 三态分别统计。
  · 决策规则 `should_wait()`：now 尚未拉升时，若剩余时段达成概率 ≥ threshold（默认 0.45）
    且高于「立即操作」对应的基准，则建议等到目标时段；否则立即操作/不等。

数据：持仓 + 巡诊股票（同 intraday_time_stats）近 21 交易日 5 分钟 K。
产物：data/stats/intraday_timing.json
用法：python -m smalltools.screen.intraday_timing [--n 1023] [--target 1.0]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats", "intraday_timing.json")
CHECKPOINTS = ["10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30"]


def _hm_to_min(hhmm):
    try:
        return int(str(hhmm)[:2]) * 60 + int(str(hhmm)[3:5])
    except (TypeError, ValueError):
        return 0


def _day_bars(bars):
    """5m bars → {date: [(hhmm, high, low, close)]} 升序。"""
    out = OrderedDict()
    for b in bars or []:
        day = str(b.get("day") or "")[:10]
        hhmm = str(b.get("day") or "")[11:16]
        if len(day) != 10 or not hhmm:
            continue
        try:
            hi, lo, cl, op = (float(b.get("high") or 0), float(b.get("low") or 0),
                              float(b.get("close") or 0), float(b.get("open") or 0))
        except (TypeError, ValueError):
            continue
        if hi <= 0 or cl <= 0:
            continue
        out.setdefault(day, []).append([hhmm, hi, lo, cl, op])
    for d in out:
        out[d].sort(key=lambda x: x[0])
    return out


def _path_stats(seq, target):
    """单日 5m 序列 → 各检查点条件事件 + 首次达到时段。"""
    if len(seq) < 5:
        return None
    op0 = seq[0][4] or seq[0][3]
    if op0 <= 0:
        return None
    # running max high%(t)
    rmax = []
    m = 0.0
    for _, hi, _lo, _cl, _o in seq:
        m = max(m, (hi / op0 - 1.0) * 100.0)
        rmax.append(m)
    # 首次达到 +target 的时段
    first_b = None
    first_idx = None
    for i, x in enumerate(rmax):
        if x >= target:
            first_b = i
            first_idx = i
            break
    out = {"hit": first_idx is not None,
           "first_bucket": None, "checkpoints": {}}
    if first_b is not None:
        from screen.intraday_time_stats import REGIONS, _bucket
        out["first_bucket"] = _bucket(seq[first_b][0])
        out["first_hhmm"] = seq[first_b][0]
    # 当日最高价（相对 open）与最高点时段
    hi_i = max(range(len(seq)), key=lambda i: seq[i][1])
    out["day_high_pct"] = round((seq[hi_i][1] / op0 - 1.0) * 100.0, 3)
    for cp in CHECKPOINTS:
        # 找到 <= cp 的最后一根 bar
        idx = None
        for i, x in enumerate(seq):
            if x[0] <= cp:
                idx = i
            else:
                break
        if idx is None or idx >= len(seq) - 1:
            continue
        not_yet = rmax[idx] < target
        fut = seq[idx + 1:]
        def _maxpct(bars):
            if not bars:
                return 0.0
            return (max(x[1] for x in bars) / op0 - 1.0) * 100.0
        # 时间窗：下一根起 30 分钟（6根）/ 60 分钟（12根）
        h30 = _maxpct(fut[:6]) >= target
        h60 = _maxpct(fut[:12]) >= target
        hrest = _maxpct(fut) >= target
        # 到首次达到的剩余分钟（若尚未达到）
        rem_min = None
        if not_yet:
            for j in range(idx + 1, len(seq)):
                if rmax[j] >= target:
                    rem_min = (_hm_to_min(seq[j][0]) - _hm_to_min(seq[idx][0]))
                    break
        out["checkpoints"][cp] = {"not_yet": bool(not_yet),
                                  "hit30": bool(h30), "hit60": bool(h60),
                                  "hit_rest": bool(hrest), "rem_min": rem_min}
    return out


APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "intraday_timing.json")
_PERIOD_DIR = os.path.join(ROOT, "data", "period_history")


def _to_qmt(code):
    c = str(code or "").strip()
    if "." in c:
        return c.upper()
    d = "".join(ch for ch in c if ch.isdigit())[-6:]
    if len(d) < 6:
        return c
    low = c.lower()
    if low.startswith(("sh", "sz", "bj")):
        return d + "." + low[:2].upper()
    mkt = "SH" if d[0] in "569" else ("BJ" if d[0] in "48" else "SZ")
    return d + "." + mkt


def _qmt_bars(code, period="5m"):
    """QMT 周期历史导出（data/period_history/{period}.json，qmt_period_history --build 产物）→ 5m bars 格式。"""
    fp = os.path.join(_PERIOD_DIR, period + ".json")
    if not os.path.isfile(fp):
        return []
    try:
        doc = json.load(open(fp, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return []
    bm = doc.get("bars") or {}
    q = _to_qmt(code)
    cands = [q, str(code).upper(), str(code).lower(), str(code), q.lower(),
             "".join(ch for ch in q if ch.isdigit()) + "." + q[-2:]]
    arr = None
    for k in cands:
        if k in bm:
            arr = bm[k]
            break
    out = []
    for b in arr or []:
        t = "".join(ch for ch in str(b.get("t") or "") if ch.isdigit())
        if len(t) < 12:
            continue
        day = "%s-%s-%s %s:%s:00" % (t[:4], t[4:6], t[6:8], t[8:10], t[10:12])
        try:
            out.append({"day": day, "open": float(b.get("o") or b.get("c") or 0),
                        "high": float(b.get("h") or b.get("c") or 0),
                        "low": float(b.get("l") or b.get("c") or 0),
                        "close": float(b.get("c") or 0),
                        "vol": float(b.get("v") or 0)})
        except (TypeError, ValueError):
            continue
    return out if len(out) >= 20 else []


def _fetch_bars(code, n, prefer_qmt=True):
    """优先 QMT 5m/1m 历史（样本可到 ~62 交易日/更长），无导出时回落新浪/腾讯 5m。"""
    if prefer_qmt:
        for per in ("5m", "1m"):
            bars = _qmt_bars(code, per)
            if bars:
                return bars
    from intraday import intraday as I
    return I.fetch_m5(code, n=n)


def build(n=1023, target=1.0, save=True, prefer_qmt=True):
    from screen import intraday_time_stats as ITS
    codes = ITS._load_codes()
    idx_days = {}
    qmt_n = 0
    for ic in ITS.INDEXES:
        bars = _fetch_bars(ic, n, prefer_qmt=prefer_qmt)
        if bars:
            idx_days[ic] = ITS._day_stats(bars)
            if _qmt_bars(ic, "5m"):
                qmt_n += 1
    # 聚合
    regimes = {r: {"n_days": 0, "hit_days": 0, "first_bucket": {},
                   "checkpoints": {cp: {"not_yet": 0, "hit30": 0, "hit60": 0,
                                        "hit_rest": 0, "rem_mins": []}
                                   for cp in CHECKPOINTS}}
               for r in ("走强", "震荡", "走弱")}
    n_stocks = 0
    missing = []
    for bare, meta in codes.items():
        bars = _fetch_bars(bare, n, prefer_qmt=prefer_qmt)
        if not bars:
            missing.append("%s(%s)" % (meta["name"], bare))
            continue
        n_stocks += 1
        days = _day_bars(bars)
        idx = ITS._board_index(bare)
        ids = idx_days.get(idx) or {}
        for day, seq in days.items():
            ich = (ids.get(day) or {}).get("chg")
            if ich is None:
                continue
            reg = ITS._regime(ich)
            if not reg:
                continue
            ps = _path_stats(seq, target)
            if not ps:
                continue
            R = regimes[reg]
            R["n_days"] += 1
            if ps["hit"]:
                R["hit_days"] += 1
                from screen.intraday_time_stats import REGIONS
                b = ps["first_bucket"]
                if b is not None:
                    R["first_bucket"][REGIONS[b]] = R["first_bucket"].get(REGIONS[b], 0) + 1
            for cp in CHECKPOINTS:
                c = ps["checkpoints"].get(cp)
                if not c:
                    continue
                C = R["checkpoints"][cp]
                if c["not_yet"]:
                    C["not_yet"] += 1
                    if c["hit30"]:
                        C["hit30"] += 1
                    if c["hit60"]:
                        C["hit60"] += 1
                    if c["hit_rest"]:
                        C["hit_rest"] += 1
                    if c["rem_min"] is not None:
                        C["rem_mins"].append(c["rem_min"])
    res = {"generated_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
           "source": "qmt_period_history 5m/1m（若存在）+ 新浪/腾讯 5m",
           "qmt_sources": qmt_n,
           "target_pct": target, "n_stocks": n_stocks, "missing": missing,
           "regimes": {}}
    for reg, R in regimes.items():
        n = R["n_days"]
        cp_out = {}
        for cp in CHECKPOINTS:
            C = R["checkpoints"][cp]
            k = C["not_yet"]
            rem = sorted(C["rem_mins"])
            cp_out[cp] = {
                "not_yet_n": k,
                "p_hit_next30": round(C["hit30"] * 100.0 / k, 1) if k else None,
                "p_hit_next60": round(C["hit60"] * 100.0 / k, 1) if k else None,
                "p_hit_rest": round(C["hit_rest"] * 100.0 / k, 1) if k else None,
                "rem_median_min": rem[len(rem) // 2] if rem else None,
            }
        # 首次达到直方图（占全部样本日比）+ 到各 cp 的未触发率（生存率）
        fb = {k: round(v * 100.0 / n, 1) if n else 0 for k, v in R["first_bucket"].items()}
        res["regimes"][reg] = {
            "n_days": n,
            "hit_days": R["hit_days"],
            "unconditional_hit_pct": round(R["hit_days"] * 100.0 / n, 1) if n else 0,
            "first_hit_bucket_pct": fb,
            "conditional": cp_out,
        }
    if save:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        tmp = OUT + ".tmp"
        json.dump(res, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, OUT)
        # 同步 APK 资产（APK 本机按条件概率做T择时门/提示，纯本机读取，不碰 PC 推送）
        try:
            os.makedirs(os.path.dirname(APK_ASSET), exist_ok=True)
            tmp2 = APK_ASSET + ".tmp"
            json.dump(res, open(tmp2, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            os.replace(tmp2, APK_ASSET)
        except Exception:  # noqa: BLE001
            pass
    return res


def should_wait(now_hhmm, cur_max_gain_pct, regime, target=1.0, min_prob=45.0):
    """运行期查询：在 t=now_hhmm、自开盘最大涨幅尚未达 target 时，是否值得等到后面时段。

    返回 {ok, wait, p_next30, p_rest, reason}；数据缺失 ok=False。
    规则：取 <= now 的最近检查点的条件概率；若 p_hit_rest ≥ min_prob 且 p_hit_next30 ≥ 15
    → 等待（高概率区域仍在后面）；若 p_hit_rest < 25 → 立即操作/不等。
    """
    try:
        doc = json.load(open(OUT, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"ok": False, "reason": "无 intraday_timing.json"}
    R = ((doc.get("regimes") or {}).get(regime) or {})
    cp = None
    for k in sorted((R.get("conditional") or {}).keys()):
        if k <= str(now_hhmm):
            cp = k
    if not cp or cur_max_gain_pct is None or float(cur_max_gain_pct) >= float(doc.get("target_pct") or target):
        return {"ok": False, "reason": "已拉升/无匹配时点"}
    c = R["conditional"][cp]
    p30, prest = c.get("p_hit_next30"), c.get("p_hit_rest")
    if p30 is None or prest is None:
        return {"ok": False, "reason": "样本不足"}
    wait = prest >= min_prob and p30 >= 15.0
    return {"ok": True, "wait": wait, "at": cp, "p_next30": p30, "p_rest": prest,
            "rem_median_min": c.get("rem_median_min"),
            "reason": ("尚未拉升：剩余时段达 +%g%% 概率 %.0f%%（后30分钟 %.0f%%）→ %s"
                       % (doc.get("target_pct", 1.0), prest, p30,
                          "可等后续高概率时段" if wait else "概率偏低，按现价/现规则操作"))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1023)
    ap.add_argument("--target", type=float, default=1.0)
    a = ap.parse_args()
    res = build(n=a.n, target=a.target)
    print("样本股票 %d 只（缺 %d：%s）｜目标 +%.1f%% 首次达到条件概率："
          % (res["n_stocks"], len(res["missing"]), ",".join(res["missing"][:6]),
             res["target_pct"]))
    for reg in ("走强", "震荡", "走弱"):
        R = res["regimes"][reg]
        print("\n[%s] n_days=%d 当日曾达+%.1f%%=%.1f%%｜首次达到时段占比=%s"
              % (reg, R["n_days"], res["target_pct"], R["unconditional_hit_pct"],
                 R["first_hit_bucket_pct"]))
        for cp in ("10:00", "10:30", "11:00", "13:30", "14:00", "14:30"):
            c = R["conditional"][cp]
            if c["not_yet_n"]:
                print("  %s 尚未拉升 n=%d：后30m %.1f%% / 后60m %.1f%% / 剩余时段 %.1f%%｜距达到中位 %s 分钟"
                      % (cp, c["not_yet_n"], c["p_hit_next30"] or 0, c["p_hit_next60"] or 0,
                         c["p_hit_rest"] or 0, c["rem_median_min"]))
    print("\n落盘:", OUT)


if __name__ == "__main__":
    main()
