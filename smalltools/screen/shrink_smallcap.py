# -*- coding: utf-8 -*-
"""「资金缩量 → 低市值优先 + 超跌反包涨停」短线信号源（2026-11-12 用户口径）。

## 背景 / 根因
2026-11-11 上证当日量 / 前 5 日均量 = 0.873（缩量）。当日两只「跌停后 3~4 日
反包涨停」的票 —— 剑桥科技 sh603083（452 亿）与 东山精密 sz002384（1791 亿）——
都没进 PC 选股主表：
  ① `_first_limit_gate.scan()` 只收 gap∈[6,20] 交易日的「二次启动首板」，
     这两只 gap=41/65（上次涨停太远）→ 被排除；
  ② `_fund_guard` 旧口径「剔 <100亿小票 + 行业内大市值龙头加权」在缩量环境方向相反：
     增量资金不足时拉大市值票更费力，应优先低市值。

## 本模块做什么
**新增信号源 + regime 分支**，不改既有打分链：
  - 判大盘缩量：`_fund_guard.volume_shrink()`（与 score_pool.market_vol_ratio 同口径）
  - 选股：asof 当日涨停（`_dragon_head.limit_thr`）且近 10 日内出现过 ≤-8% 大跌
    （超跌反包；两只目标票都是 11-06 跌停 → 11-11 涨停）
  - 缩量时按**总市值升序**给分（低市值分更高），正常量能整组不启用
  - 并入 groups["短线"] 最前，src=shrink_smallcap；关闭开关 = 零影响

⚠ 这是方向性候选补齐，**未做样本外回测，不承诺胜率**；全部判据只用 asof 及之前
数据（无未来函数）。市值取腾讯实时快照（只在命中票上请求，最多 5 只）。

## 双端（AGENTS.md §3.2）
PC 本模块是单一事实源，APK 默认优先消费 PC `push_latest.json`（src 前缀区分记账）。
APK 本地兜底已补一比一 Kotlin 镜像
`app/src/main/java/com/chin/stockanalysis/strategy/trade/ShrinkSmallCapGate.kt`
（读本机 `daily_snapshot.marketCap` / `sh000001` 量能，
source=`auto_local_shrink_smallcap`），由 `AutoPickScheduler.runRound()` 兜底分支调用，
开关 `AutoPickDaemon.isShrinkSmallCapEnabled()`（默认开）。**改任一端必须同步另一端。**

## 用法
  python smalltools/screen/shrink_smallcap.py                 # 扫描并打印
  python smalltools/screen/shrink_smallcap.py --json         # 机器可读
  python smalltools/screen/shrink_smallcap.py --publish      # 命中票追加到 push_latest.json 并上传 COS
  python smalltools/screen/shrink_smallcap.py --publish --no-upload   # 只改本地包
"""
from __future__ import annotations

import bisect
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

ROOT = ROOT
sys.path.insert(0, os.path.join(ROOT, "smalltools"))

from kline.kline_store import load_store        # noqa: E402
from dragon.dragon_head import limit_thr          # noqa: E402
from signals import fund_guard as fg # noqa: E402

MODE = os.environ.get("SHRINK_SMALLCAP", "on").strip().lower()  # on / report / off
MAX_PICKS = 10            # 候选补齐上限（不是建仓上限；建仓仍由 n_orders maxHoldings=5 控制）
CRASH_PCT = -8.0          # 近 10 日内出现过的单日大跌阈值
CRASH_WINDOW = 10
# 2026-12-19 修复：东方海洋(sz002086) 20日暴涨79%/pos60=98% 仍被误判「超跌反包」接盘。
# 超跌反包的前提是「还在低位」，加两道高位闸：20日累计涨幅上限 + 60日位置上限。
MAX_RET20 = 30.0          # 20 日累计涨幅 > 30% 视为已暴涨，排除（非低位反包）
MAX_POS60 = 0.70          # 距 60 日高位置 > 70% 视为高位，排除
BASE_SCORE = 70.0
CAP_SCORE_SPAN = 20.0     # 低市值最高加 20 分
OUT = os.path.join(ROOT, "data", "push_latest.json")


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def latest_date(st):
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


def chg_at(sn, i):
    """第 i 根相对前一根涨跌%（只看 i-1/i，无未来函数）；复权毛刺返回 None。"""
    if i < 1 or i >= len(sn):
        return None
    a, b = _f(sn[i - 1].get("close")), _f(sn[i].get("close"))
    if a <= 0 or b <= 0:
        return None
    c = (b / a - 1) * 100.0
    return c if abs(c) <= 32.0 else None   # 北交所 29.5% 涨停放行，>32% 视为复权毛刺


def scan(cache=None, asof=None, max_n=MAX_PICKS):
    """→ (rows, meta)。rows 按总市值升序（缩量时低市值优先），最多 max_n 只。"""
    st = cache or load_store()
    asof = str(asof or latest_date(st))[:10]
    vr, shrink = fg.volume_shrink(st)
    meta = {
        "asof": asof, "vol_ratio": vr, "shrink": shrink,
        "shrink_thr": fg.SHRINK_VOL_RATIO, "src": "shrink_smallcap",
        "crash_pct": CRASH_PCT, "crash_window": CRASH_WINDOW, "stocks": len(st),
    }
    if not shrink:
        meta.update(hits=0, final_hits=0,
                    skipped="大盘未缩量（正常量能仍走原基本面闸门/龙头加权）")
        return [], meta

    hits = []
    for code, v in st.items():
        if not isinstance(v, dict) or code.startswith(("sh000", "sz399")):
            continue
        name = str(v.get("name") or code)
        if "ST" in name.upper() or "退" in name:
            continue
        sn = v.get("snaps") or []
        ds = [str(s.get("date") or "")[:10] for s in sn]
        i = bisect.bisect_right(ds, asof) - 1
        if i < CRASH_WINDOW or i < 0 or ds[i] != asof:
            continue                       # 数据没到 asof 直接跳过，不用旧 K 线冒充
        c = chg_at(sn, i)
        if c is None or c < limit_thr(code) - 0.3:
            continue
        prior = [chg_at(sn, j) for j in range(i - CRASH_WINDOW, i)]
        if not any(x is not None and x <= CRASH_PCT for x in prior):
            continue
        # 2026-12-19：高位暴涨票排除（东方海洋 20日+79%/pos60 98% 反例）。
        # 超跌反包须仍在低位：20日累计涨幅 ≤ MAX_RET20 且距60日高位置 ≤ MAX_POS60。
        c20 = _f(sn[i].get("close"))
        base20 = _f(sn[i - 20].get("close")) if i >= 20 else 0.0
        ret20 = (c20 / base20 - 1) * 100 if base20 > 0 else 0.0
        if ret20 > MAX_RET20:
            continue
        win60 = sn[max(0, i - 59):i + 1]
        hi60 = max((_f(s.get("high")) or _f(s.get("close"))) for s in win60) or 0.0
        lo60 = min((_f(s.get("low")) or _f(s.get("close")))
                   for s in win60 if (_f(s.get("low")) or _f(s.get("close"))) > 0) or c20
        pos60 = (c20 - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.0
        if pos60 > MAX_POS60:
            continue
        deep = min(x for x in prior if x is not None)
        hits.append({
            "secid": code, "name": name, "date": asof,
            "close": round(_f(sn[i].get("close")), 2),
            "chg": round(c, 2), "deep_drop": round(deep, 2),
            "src": "shrink_smallcap",
        })
    meta["hits"] = len(hits)
    if not hits:
        meta["final_hits"] = 0
        return [], meta

    # 市值走腾讯实时，不吃 fund_cap.json 日缓存：2026-11-12 实测该缓存曾给出
    # 东山精密 3427 亿（实时 1791 亿）/ 剑桥科技 769 亿（实时 452 亿），
    # 用旧值会让「缩量低市值优先」排序完全失真。命中票最多 10 只，一批请求即可。
    from sector.sector_quote import quotes as _quotes
    try:
        q = _quotes([(h["secid"], h["secid"][2:], "") for h in hits]) or {}
        for h in hits:
            v = (q.get(h["secid"]) or {}).get("mcap_yi")
            h["mcap_yi"] = float(v) if v else None
    except Exception as e:                 # noqa: BLE001
        meta["cap_error"] = str(e)
        for h in hits:
            h["mcap_yi"] = None
    hits.sort(key=lambda x: (x["mcap_yi"] is None, x["mcap_yi"] or 1e18, x["secid"]))
    n = len(hits)
    for k, h in enumerate(hits):
        h["cap_rank"] = k + 1
        h["score"] = round(BASE_SCORE + CAP_SCORE_SPAN * (1 - k / max(1, n - 1)), 1)
        h["ratio"] = h["score"]
        cap_txt = ("%.0f亿" % h["mcap_yi"]) if h["mcap_yi"] else "市值未知"
        h["reason"] = "缩量低市值#%d·超跌反包涨停·%s" % (k + 1, cap_txt)
    rows = hits[:max_n]
    meta["final_hits"] = len(rows)
    meta["rank_rule"] = "总市值升序（缩量时低市值分更高）"
    return rows, meta


def merge_into(groups, cache=None, mode=None):
    """build_candidates ③ 之后调用：把命中票并入 groups['短线'] 最前。

    返回 (groups, note)；report/off 不改动候选池。
    """
    mode = (mode or MODE).lower()
    if mode == "off" or not isinstance(groups, dict):
        return groups, None
    try:
        rows, meta = scan(cache)
    except Exception as e:                 # noqa: BLE001
        return groups, "缩量低市值闸门不可用：%s" % e
    note = ("量比=%s 缩量=%s 命中=%d 可并入=%d"
            % (meta.get("vol_ratio"), meta.get("shrink"),
               meta.get("hits", 0), meta.get("final_hits", 0)))
    if meta.get("skipped"):
        return groups, note + "；" + meta["skipped"]
    if mode != "on" or not rows:
        return groups, "[%s 不生效] %s" % (mode, note)
    short = groups.setdefault("短线", [])
    have = {str(x.get("secid")) for x in short if isinstance(x, dict)}
    add = [{
        "secid": r["secid"], "name": r["name"], "ratio": r["score"],
        "signal_period": "短线", "src": "shrink_smallcap",
        "close": r["close"], "mcap_yi": r.get("mcap_yi"),
        "note": r["reason"],
    } for r in rows if r["secid"] not in have]
    groups["短线"] = add + short
    return groups, note + "；实际新增 %d 只：%s" % (
        len(add), "、".join("%s(%s)" % (a["name"], a["secid"]) for a in add))


def publish_today(upload=True, state="OSCILLATION"):
    """把当日命中票**追加**到 push_latest.json 的 19 列选股主表（保留原有行），并上传 COS。

    走既有「即时主表」通道，不重跑整轮选股、不伪造 DAG 共振来源（src=shrink_smallcap）。
    """
    rows, meta = scan()
    if not rows:
        print("[shrink_smallcap] 无命中，不发布：", meta.get("skipped"))
        return False
    picks = [{
        "secid": r["secid"], "name": r["name"], "src": "shrink_smallcap",
        "period": "短线", "price": r["close"], "close": r["close"],
        "score": r["score"], "reason": r["reason"],
    } for r in rows]
    from push import push_bundle as PB 
    from util import useful_cols as UC 
    old = {}
    if os.path.isfile(OUT):
        try:
            old = json.load(open(OUT, encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
    old_sec = (old.get("items") or {}).get("picks") or {}
    old_hdr, old_rows = old_sec.get("header") or [], old_sec.get("rows") or []
    tmp = {"asof": meta["asof"], "state": state, "picks": picks}
    hdr, new_rows = UC.project(tmp)
    if not (hdr and new_rows):
        print("[shrink_smallcap] 19 列投影失败，不发布")
        return False
    doc = PB.build(skip_picks=True)
    sec = doc["items"]["picks"]
    sec.update({
        "title": "当日选股主表（19列定稿 · 含缩量低市值补选）",
        "header": hdr,
        "rows": new_rows,
        "note": "K线基准=" + meta["asof"] + " 收盘；缩量低市值候选按总市值升序置顶，"
                "src=shrink_smallcap；原有候选见下方追加行；市值来自腾讯实时。",
    })
    if old_hdr == hdr:
        seen = {str(r[1]) for r in new_rows if len(r) > 1}
        sec["rows"] = new_rows + [r for r in old_rows
                                  if isinstance(r, list) and len(r) > 1
                                  and str(r[1]) not in seen]
    doc["sections"] = list(doc["items"].values())
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    ok = True
    if upload:
        ok = PB.upload()
        try:
            PB._save_push_state({"sig": PB._stable_sig(doc), "at": time.time(),
                                 "reason": "shrink_smallcap"})
        except Exception:                  # noqa: BLE001
            pass
    print("[shrink_smallcap] 已写入 %s：%s | 上传=%s"
          % (os.path.relpath(OUT, ROOT),
             "、".join("%s(%s,%.0f亿)" % (r["name"], r["secid"], r["mcap_yi"] or 0)
                      for r in rows), ok))
    return ok


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="缩量低市值 + 超跌反包涨停信号源")
    ap.add_argument("--asof", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--publish", action="store_true", help="并入 push_latest.json 并上传 COS")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--max", type=int, default=MAX_PICKS)
    a = ap.parse_args()
    if a.publish:
        raise SystemExit(0 if publish_today(upload=not a.no_upload) else 1)
    _rows, _meta = scan(asof=a.asof, max_n=a.max)
    if a.json:
        print(json.dumps({"meta": _meta, "rows": _rows}, ensure_ascii=False, indent=1))
    else:
        print("量比=%s 缩量=%s 命中=%d（asof=%s）%s"
              % (_meta["vol_ratio"], _meta["shrink"], _meta["hits"],
                 _meta["asof"], _meta.get("skipped") or ""))
        for r in _rows:
            print("  %-10s %-8s 市值=%-9s 收=%-8.2f 涨停=%+.1f%% 前期最深=%+.1f%% 分=%.1f %s"
                  % (r["secid"], r["name"],
                     ("%.0f亿" % r["mcap_yi"]) if r["mcap_yi"] else "—",
                     r["close"], r["chg"], r["deep_drop"], r["score"], r["reason"]))
