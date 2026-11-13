# -*- coding: utf-8 -*-
"""开盘立刻封板 →「全天没炸板」vs「当天炸板」两组，合格/盈利率对照（2026-11-10 用户需求）。

问题：
  A 某票开盘立刻封板且当天没有炸板 → 第二个交易日 9:30 买入 → 第三个交易日合格/盈利概率
  B 某票开盘立刻封板但当天炸板 → 当天炸板买入（第二个交易日判定）/ 或次日 9:30 买入（第三个交易日判定）

**盈利阈值（2026-11-10 用户口径修订）**：`WIN=0.5%`（投 1 万赚 50 元即算盈利），
  取代旧的 `_stats_workbench.WIN_T=1.0%`（投 1 万要赚 100 元）。保本线仍是 `QUA=0.1%`
  （`_pick_grade.QUA_T`，万1免五精确保本 0.072%、取整 0.1% 含微滑点）。
  0.5% ≈ 7 倍单边成本，既高于噪声又不至于把小止盈做 T 全判成「没赚」。
  报表中保留 `WIN_OLD=1.0%` 一列作新旧口径对照；**全局 `_stats_workbench.WIN_T` 未改**，
  避免破坏历史台账可比性（本次只改本统计脚本口径）。

口径（与 §58.4 / §58.5 / §50 一致）：
- 涨停阈值 = `_dragon_head.limit_thr`：主板 9.7 / 双创 19.5 / 北交 29.5，
  LU = CHG >= thr-0.3；剔除 close<=0 / prev_close<=0 / |CHG|>21% 复权毛刺。
- 「开盘立刻封板」= open/prev_close-1 >= thr-0.3（集合竞价一字/T 字开盘）。
- 「全天没炸板」(A) = low/prev_close-1 >= thr-0.3-0.5 且 close/prev_close-1 >= thr-0.3（全天锁板）。
- 「当天炸板」(B) = low 打开过 或 收盘没封住；再分「回封」(close 仍涨停) /「未回封」。
  ⚠ 日线无盘中逐笔：low 是全天最低成交价，故 low 明显低于涨停价即可确认「板被打开过」；
    但无法区分「炸板一次」还是「反复开板」，也无法知道炸板时的真实成交价。
- 买点 A2/B2 = T+1 9:30 = `snaps[i+1].open`；判定日 = T+2（第三个交易日）。
- 买点 B1 = T 日 `close`（炸板当日接飞刀，日线近似价；回封时该价=涨停价，偏乐观）。
- 买点 B1b = T 日 `(low+close)/2`（炸板区间中值，更贴近「炸板时买入」）；判定日 = T+1。
- 合格 = 卖价/买价-1 >= 0.1%；盈利 = >= 0.5%（用户口径）；另给 >0 裸胜率与 >=1% 旧口径。
- 两种判定：收盘时点 / 当日最高价（§50 区间命中口径，首板纪律=冲高兑现）。
- 基准 = 同一交易日全池等权、同买点同判定的合格/盈利率 → 报**超额**而非绝对合格率（§50 定稿）。
- 可买进率 = T+1 开盘未封涨停的占比（一字板 9:30 根本买不到，必须单列可执行子集）。

数据：`data/kline_store.json` 全历史 2008~2026，剔除指数/ETF、close<=0 与单日 |涨跌|>21% 坏点。
用法：python smalltools/_first_limit_open_bt.py [--since 2008-01-01]
"""
import json
import os
import sys
import time
from collections import defaultdict
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
OUT = os.path.join(ROOT, "data", "_stats", "first_limit_open_bt.json")

QUA = 0.1          # _pick_grade.QUA_T：合格（至少保本）
WIN = 0.5          # 2026-11-10 用户口径：盈利降到 ≥+0.5%（1 万赚 50）
WIN_OLD = 1.0      # 旧口径 _stats_workbench.WIN_T，留一列作对照
TOL = 0.5          # 炸板判定容差（百分点）
IDX_PREFIX = ("sh00", "sh39", "sz39", "sh51", "sh56", "sh58", "sz15", "sz16")


def thr_of(code):
    try:
        from _dragon_head import limit_thr
        return limit_thr(code)
    except Exception:
        c = code.lower()
        if c.startswith("bj"):
            return 29.5
        if c.startswith(("sz300", "sz301", "sh688", "sh689")):
            return 19.5
        return 9.7


def _pct(a, b):
    return (a / b - 1.0) * 100.0 if b > 0 else None


def _med(xs):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[len(s) // 2]


def _pl(rc):
    w = [x for x in rc if x > 0]
    l = [x for x in rc if x <= 0]
    if not w or not l or sum(l) == 0:
        return None
    return round((sum(w) / len(w)) / abs(sum(l) / len(l)), 2)


def main(since="2008-01-01"):
    import _kline_store as KS
    store = KS.load_store() or {}
    # 每日全池基准：[n, 合格收盘, 盈利收盘, 合格最高, 盈利最高, 收盘收益和]
    base_a = defaultdict(lambda: [0, 0, 0, 0, 0, 0.0])
    base_b1 = defaultdict(lambda: [0, 0, 0, 0, 0, 0.0])
    base_b2 = defaultdict(lambda: [0, 0, 0, 0, 0, 0.0])
    events = []
    n_stock = 0

    for code, b in store.items():
        if code.startswith(IDX_PREFIX):
            continue
        sn = b.get("snaps") or []
        if len(sn) < 30:
            continue
        n_stock += 1
        th = thr_of(code)
        lu = [False] * len(sn)
        for i in range(1, len(sn)):
            p = sn[i - 1]["close"]
            c = sn[i]["close"]
            if p > 0 and c > 0:
                ch = (c / p - 1.0) * 100.0
                lu[i] = (-21.0 <= ch <= 21.0) and ch >= th - 0.3

        for i in range(6, len(sn) - 2):
            s, s1, s2 = sn[i], sn[i + 1], sn[i + 2]
            prev = sn[i - 1]["close"]
            if prev <= 0 or s["open"] <= 0 or s["low"] <= 0 or s["close"] <= 0:
                continue
            if s1["open"] <= 0 or s1["close"] <= 0 or s1["high"] <= 0:
                continue
            if s2["close"] <= 0 or s2["high"] <= 0:
                continue
            chg_c = _pct(s["close"], prev)
            if chg_c is None or abs(chg_c) > 21.0:
                continue
            if since and s["date"] < since:
                continue
            d = s["date"]

            # ── 全池基准（同买点同判定）──
            ra_c = _pct(s2["close"], s1["open"])
            ra_h = _pct(s2["high"], s1["open"])
            rb_c = _pct(s1["close"], s["close"])
            rb_h = _pct(s1["high"], s["close"])
            buy2 = (s["low"] + s["close"]) / 2.0
            rb2_c = _pct(s1["close"], buy2)
            rb2_h = _pct(s1["high"], buy2)
            if ra_c is not None and abs(ra_c) <= 100.0:
                ba = base_a[d]
                ba[0] += 1
                ba[1] += ra_c >= QUA
                ba[2] += ra_c >= WIN
                ba[3] += ra_h >= QUA
                ba[4] += ra_h >= WIN
                ba[5] += ra_c
            for arr, rc, rh in ((base_b1, rb_c, rb_h), (base_b2, rb2_c, rb2_h)):
                if rc is None or abs(rc) > 100.0:
                    continue
                x = arr[d]
                x[0] += 1
                x[1] += rc >= QUA
                x[2] += rc >= WIN
                x[3] += rh >= QUA
                x[4] += rh >= WIN
                x[5] += rc

            # ── 事件判定：开盘立刻封板 ──
            chg_o = _pct(s["open"], prev)
            chg_l = _pct(s["low"], prev)
            if chg_o is None or chg_l is None or chg_o < th - 0.3:
                continue
            reseal = chg_c >= th - 0.3
            broken = (chg_l < th - 0.3 - TOL) or (not reseal)
            chg_o1 = _pct(s1["open"], s["close"])
            buyable = chg_o1 is not None and chg_o1 < th - 0.3
            first5 = not any(lu[j] for j in range(i - 5, i))
            if any(x is None for x in (ra_c, rb_c, rb2_c)):
                continue
            if max(abs(ra_c), abs(rb_c), abs(rb2_c)) > 100.0:
                continue
            events.append({
                "date": d, "year": d[:4], "code": code, "name": b.get("name", ""),
                "group": "B" if broken else "A", "reseal": reseal,
                "first5": first5, "buyable": buyable,
                "ra_c": ra_c, "ra_h": ra_h,
                "rb_c": rb_c, "rb_h": rb_h,
                "rb2_c": rb2_c, "rb2_h": rb2_h,
            })

    @lru_cache(maxsize=None)
    def bp(date, kind):
        arr = (base_a if kind == "a" else
               base_b1 if kind == "b1" else base_b2).get(date)
        if not arr or arr[0] == 0:
            return None
        n, qc, wc, qh, wh, sr = arr
        return (qc / n * 100.0, wc / n * 100.0, qh / n * 100.0,
                wh / n * 100.0, sr / n)

    KEYS = {"a": ("ra_c", "ra_h"), "b1": ("rb_c", "rb_h"), "b2": ("rb2_c", "rb2_h")}

    def stat(evs, kind="a"):
        n = len(evs)
        if not n:
            return None
        kc, kh = KEYS[kind]
        rc = [e[kc] for e in evs]
        rh = [e[kh] for e in evs]
        qc = sum(1 for x in rc if x >= QUA) / n * 100.0
        wc = sum(1 for x in rc if x >= WIN) / n * 100.0
        wc_old = sum(1 for x in rc if x >= WIN_OLD) / n * 100.0
        pos = sum(1 for x in rc if x > 0) / n * 100.0
        qh = sum(1 for x in rh if x >= QUA) / n * 100.0
        wh = sum(1 for x in rh if x >= WIN) / n * 100.0
        wh_old = sum(1 for x in rh if x >= WIN_OLD) / n * 100.0
        bs = [x for x in (bp(e["date"], kind) for e in evs) if x]
        bqc = sum(x[0] for x in bs) / len(bs) if bs else None
        bwc = sum(x[1] for x in bs) / len(bs) if bs else None
        bqh = sum(x[2] for x in bs) / len(bs) if bs else None
        bwh = sum(x[3] for x in bs) / len(bs) if bs else None
        return {
            "n": n,
            "可买进%": round(sum(1 for e in evs if e["buyable"]) / n * 100.0, 1),
            "合格%(收盘)": round(qc, 1),
            "盈利%(收盘≥0.5)": round(wc, 1),
            "盈利%(收盘≥1旧口径)": round(wc_old, 1),
            "裸胜%(收盘>0)": round(pos, 1),
            "合格%(最高)": round(qh, 1),
            "盈利%(最高≥0.5)": round(wh, 1),
            "盈利%(最高≥1旧口径)": round(wh_old, 1),
            "均值%": round(sum(rc) / n, 2),
            "中位%": round(_med(rc), 2),
            "盈亏比": _pl(rc),
            "基准合格%": round(bqc, 1) if bqc is not None else None,
            "基准盈利%": round(bwc, 1) if bwc is not None else None,
            "超额合格pp": round(qc - bqc, 1) if bqc is not None else None,
            "超额盈利pp": round(wc - bwc, 1) if bwc is not None else None,
            "超额合格pp(最高)": round(qh - bqh, 1) if bqh is not None else None,
            "超额盈利pp(最高)": round(wh - bwh, 1) if bwh is not None else None,
        }

    def group_of(evs, kind="a"):
        return {
            "A_全天未炸板": stat([e for e in evs if e["group"] == "A"], kind),
            "B_当天炸板": stat([e for e in evs if e["group"] == "B"], kind),
            "B_炸板后回封": stat([e for e in evs if e["group"] == "B" and e["reseal"]], kind),
            "B_炸板未回封": stat([e for e in evs if e["group"] == "B" and not e["reseal"]], kind),
        }

    views = {
        "全历史_次日9:30买_第三日判定": group_of(events),
        "W5首板_次日9:30买_第三日判定": group_of([e for e in events if e["first5"]]),
        "可执行(T+1开盘未涨停)_次日买": group_of([e for e in events if e["buyable"]]),
        "近5年(2022起)_次日买": group_of([e for e in events if e["year"] >= "2022"]),
        "全历史_当日炸板按收盘价买入_第二日判定": group_of(events, "b1"),
        "全历史_当日炸板按区间均价买入_第二日判定": group_of(events, "b2"),
    }
    by_year = {}
    for y in sorted({e["year"] for e in events}):
        by_year[y] = group_of([e for e in events if e["year"] == y])

    # 空分组（如 --since 切到样本外）填零，避免 conclusion 下标 None 崩溃
    _zero = {"n": 0, "合格%(收盘)": 0.0, "盈利%(收盘≥0.5)": 0.0,
             "盈利%(收盘≥1旧口径)": 0.0, "超额合格pp": 0.0, "超额盈利pp": 0.0,
             "可买进%": 0.0}
    for _v in views.values():
        for _k, _s in list(_v.items()):
            if _s is None:
                _v[_k] = dict(_zero)

    a = views["全历史_次日9:30买_第三日判定"]["A_全天未炸板"]
    b = views["全历史_次日9:30买_第三日判定"]["B_当天炸板"]
    ae = views["可执行(T+1开盘未涨停)_次日买"]["A_全天未炸板"]
    b1 = views["全历史_当日炸板按收盘价买入_第二日判定"]["B_当天炸板"]
    b2 = views["全历史_当日炸板按区间均价买入_第二日判定"]["B_当天炸板"]
    conclusion = (
        "盈利阈值降到 0.5%% 后：开盘立刻封板全历史 %d 次（未炸板 %d / 炸板 %d）。"
        "① T+1 9:30 买、T+2 收盘判定：未炸板 合格%.1f%%/盈利%.1f%%（旧1%%口径%.1f%%）"
        "（超额%+.1f/%+.1fpp），但 T+1 可买进率仅 %.1f%%，可执行子集降到 "
        "合格%.1f%%/盈利%.1f%%（超额%+.1fpp）→ 高合格率主要是买不到的一字板贡献；"
        "炸板 合格%.1f%%/盈利%.1f%%（超额%+.1f/%+.1fpp）。② 炸板当日买、T+1 判定："
        "按收盘价 合格%.1f%%/盈利%.1f%%，按炸板区间均价 合格%.1f%%/盈利%.1f%%（超额%+.1f/%+.1fpp）。"
        % (len(events), a["n"], b["n"], a["合格%(收盘)"], a["盈利%(收盘≥0.5)"],
           a["盈利%(收盘≥1旧口径)"], a["超额合格pp"], a["超额盈利pp"], a["可买进%"],
           ae["合格%(收盘)"], ae["盈利%(收盘≥0.5)"], ae["超额合格pp"],
           b["合格%(收盘)"], b["盈利%(收盘≥0.5)"], b["超额合格pp"], b["超额盈利pp"],
           b1["合格%(收盘)"], b1["盈利%(收盘≥0.5)"],
           b2["合格%(收盘)"], b2["盈利%(收盘≥0.5)"], b2["超额合格pp"], b2["超额盈利pp"])
    )

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "first_limit_open_bt",
        "cmd": "python smalltools/_first_limit_open_bt.py",
        "n": len(events),
        "stocks": n_stock,
        "since": since,
        "win_threshold": WIN,
        "win_old": WIN_OLD,
        "conclusion": conclusion,
        "caliber": {
            "涨停": "_dragon_head.limit_thr 9.7/19.5/29.5，LU=CHG≥阈值-0.3，剔除 |CHG|>21% 与 close<=0",
            "开盘封板": "open/prev_close-1 ≥ thr-0.3",
            "未炸板": "low ≥ thr-0.3-0.5pp 且 close ≥ thr-0.3",
            "炸板": "low 打开过 或 收盘未封住；回封=close 仍涨停",
            "首板": "W5，前 5 交易日无涨停",
            "买点": "A2/B2=T+1 open(9:30)→T+2 判定；B1=T 日 close→T+1 判定；"
                    "B1b=T 日 (low+close)/2（炸板区间均价）→T+1 判定",
            "合格": "收益≥+0.1%（_pick_grade.QUA_T，万1免五扣费后保本）",
            "盈利": "收益≥+0.5%（2026-11-10 用户口径，1万赚50）；保留 ≥+1.0% 旧口径列作对照；"
                    "另给 >0 裸胜率。全局 _stats_workbench.WIN_T 未改，只改本统计脚本",
            "判定": "收盘时点 / 当日最高价（§50 区间命中）两种",
            "基准": "同一交易日全池等权、同买点同判定；报超额 pp（§50 定稿：绝对合格率含口径红利）",
            "可买进": "T+1 开盘未封涨停；一字板 9:30 买不到，故单列可执行子集",
            "限制": "日线无盘中逐笔，无法区分炸板次数与炸板真实成交价；不辨 ST（5% 涨停会漏）；"
                    "T+1 开盘买入假设能成交；不含滑点/涨停封死；事件等权，同日多票相关性高；"
                    "各组基准按自身事件日加权，日期分布不同 → 只能比超额不能比绝对率",
        },
        "rows": views,
        "rows_by_year": by_year,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("样本：%d 只票 / %d 个开盘封板事件  盈利阈值=%.1f%%（旧口径 %.1f%% 作对照） → %s"
          % (n_stock, len(events), WIN, WIN_OLD, OUT))
    print("=" * 108)
    for label, groups in views.items():
        print("\n【%s】" % label)
        print("%-16s %6s %8s %9s %9s %9s %9s %9s %9s" % (
            "组", "n", "可买进%", "合格%", "盈利0.5", "盈利1旧", "均值%", "超额合格", "超额盈利"))
        for k, s in groups.items():
            if not s:
                print("%-16s %6s" % (k, "0"))
                continue
            print("%-16s %6d %8.1f %9.1f %9.1f %9.1f %9.2f %9.1f %9.1f" % (
                k, s["n"], s["可买进%"], s["合格%(收盘)"], s["盈利%(收盘≥0.5)"],
                s["盈利%(收盘≥1旧口径)"], s["均值%"], s["超额合格pp"], s["超额盈利pp"]))
    print("\n" + conclusion)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="开盘封板→未炸板/炸板 合格与盈利率对照（§58.6）")
    ap.add_argument("--since", default="2008-01-01")
    main(ap.parse_args().since)
