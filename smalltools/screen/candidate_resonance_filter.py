# -*- coding: utf-8 -*-
"""DAG 候选 → 共振+趋势二次过滤（2026-11-18 用户Q3）。

用户口径：「PC 选出来的候选，再经过共振信号 + 上升趋势过滤看看效果，这选出来太多了」。
当前 `_push_main_candidates` 把三周期 17 只全推 APK，未做共振/趋势筛选。

本模块是**单一事实源**：
  - 信号日口径（2026-12-26 细化）：信号日当天 买共振 >= MIN_RES（默认3，同日不压缩，
    与 APK resonanceOf / _resonance_executor 同口径）且 当天无卖点（同日有卖点→买点失效）
  - 趋势必要条件：TrendGate（MA10 站上且不下行，与 APK TrendGate.kt 同口径）
不过滤时（无日线/数据不足）默认**保留**候选并标注 reason，避免误杀；
环境变量 CAND_RES_FILTER=0 可整体关闭（回退旧行为，供A/B对照）。

供 _publish_candidates._push_main_candidates 调用。
"""
from __future__ import print_function
import os

import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MIN_RES = 3


def enabled():
    return os.environ.get("CAND_RES_FILTER", "1").strip().lower() not in ("0", "false", "no", "off")


def _buy_sell_resonance(snaps):
    """末根买/卖共振数（raw 同日，与 _resonance_executor.candidates 同口径）。"""
    try:
        from resonance.resonance_signals import _signal_points
        sig = _signal_points(snaps[-80:])
        buy, sell = {}, {}
        for _name, (bs, ss) in sig.items():
            for i in bs:
                buy[i] = buy.get(i, 0) + 1
            for i in ss:
                sell[i] = sell.get(i, 0) + 1
        last = len(snaps[-80:]) - 1
        return buy.get(last, 0), sell.get(last, 0)
    except Exception:  # noqa: BLE001
        return 0, 0


def _trend_ok(snaps):
    try:
        from screen import trend_gate as _trend_gate 
        ok, label, _ma10, _ma20 = _trend_gate.evaluate(snaps[-80:])
        return bool(ok), label
    except Exception:  # noqa: BLE001
        return True, ""   # 无法判定不误杀


def filter_items(items, store=None, log=None):
    """对 items(list of dict with code) 做共振+趋势过滤。返回 (kept, stats)。

    kept: 通过的 items（每加 'res_filter' 字段说明）
    stats: {input, kept, by_reason}
    """
    if not enabled():
        return items, {"input": len(items), "kept": len(items), "disabled": True}
    if store is None:
        try:
            from kline.kline_store import load_store
            store = load_store()
        except Exception:  # noqa: BLE001
            store = {}
    kept = []
    by_reason = {}
    scored = []   # (res_count, item) 供降级用
    for it in items:
        # 2026-12-07：9:25 竞价直达龙头豁免共振+趋势二次过滤（用户口径：那是独立策略，
        # 不能被「DAG 候选降噪」闸误杀）。只有 apply_auction_direct 插入的票带此标记。
        if it.get("auction_direct"):
            kept.append(dict(it, res_filter="竞价直达豁免(%s)" % it.get("auction_direct")))
            by_reason["auction_direct"] = by_reason.get("auction_direct", 0) + 1
            continue
        code = it.get("code") or ""
        full = code if isinstance(code, str) and code.startswith(("sh", "sz", "bj")) \
            else _full_code(code)
        item = store.get(full) or {}
        raw_snaps = (item.get("snaps") or []) if isinstance(item, dict) else (item or [])
        snaps = [s for s in raw_snaps if isinstance(s, dict) and s.get("close")]
        if len(snaps) < 40:
            # 2026-11-19 审查修：数据不足不再直接放行（会绕过整个共振+趋势过滤目的）。
            # 改为按共振0分进 scored，只参与"降级top3"且标注清楚；整体数据全无时下方 fail-closed。
            scored.append((0, False, it))
            by_reason["nodata"] = by_reason.get("nodata", 0) + 1
            if log:
                log("  过滤 %s %s：数据不足(<40根)" % (code, it.get("name", "")))
            continue
        buy, sell = _buy_sell_resonance(snaps)
        trend_ok, trend_label = _trend_ok(snaps)
        # 2026-12-26 信号日细化：当天买>=MIN 且当天无卖点（同日卖点→买点失效）
        net = buy if sell == 0 else max(0, buy - sell)
        scored.append((net, trend_ok, it))
        if sell == 0 and buy >= MIN_RES and trend_ok:
            it2 = dict(it, res_filter="共振%d·趋势%s" % (buy, trend_label or "OK"))
            kept.append(it2)
            by_reason["pass"] = by_reason.get("pass", 0) + 1
        else:
            if sell > 0:
                why = "同日有卖点%d→买点失效" % sell
            elif buy < MIN_RES:
                why = "共振%d<%d" % (buy, MIN_RES)
            else:
                why = "趋势弱(%s)" % trend_label
            by_reason[why] = by_reason.get(why, 0) + 1
            if log:
                log("  过滤 %s %s：%s" % (code, it.get("name", ""), why))
    # 2026-11-18：若一个都没过（如今天17只全共振<3），不让 APK 精选全空——
    # 降级保留共振分最高的前3只（标注"共振不足·仅参考"），既收敛数量又不丢信息。
    degraded = False
    # 2026-11-19 审查修：若整体数据不可用（store空/全部<40根，scored全为0分），
    # fail-closed 返回空并明确告警——不能把"数据故障"伪装成"降级参考"推给用户。
    if scored and all(x[0] == 0 for x in scored):
        if log:
            log("⚠️ 共振过滤 fail-closed：全部 %d 只候选无日线数据，本轮不推送候选" % len(scored))
        return [], {"input": len(items), "kept": 0, "by_reason": by_reason,
                    "degraded": False, "fail_closed": "no_data"}
    if not kept and scored:
        degraded = True
        top = sorted(scored, key=lambda x: (-x[0], -int(x[1])))[:3]
        for buy, trend_ok, it in top:
            kept.append(dict(it, res_filter="降级参考·共振%d·趋势%s" % (
                buy, "OK" if trend_ok else "弱")))
        by_reason["degraded_top3"] = len(kept)
    return kept, {"input": len(items), "kept": len(kept), "by_reason": by_reason,
                  "degraded": degraded}


def _full_code(code):
    c = "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]
    if len(c) < 6:
        return ""
    if c[0] in ("6", "9"):
        return "sh" + c
    if c[0] in ("0", "3"):
        return "sz" + c
    if c[0] in ("4", "8"):
        return "bj" + c
    return "sh" + c


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=os.path.join(ROOT, "data", "last_publish.json"))
    a = ap.parse_args()
    import json
    import io
    d = json.load(io.open(a.file, encoding="utf-8"))
    groups = d.get("groups") or {}
    items = []
    for period, rows in groups.items():
        for r in rows or []:
            if isinstance(r, dict):
                items.append({"code": str(r.get("code") or r.get("secid") or "")[-6:],
                              "name": r.get("name", ""), "period": period})
    kept, stats = filter_items(items, log=print)
    print("STATS", stats)
    print("KEPT", [(x["code"], x["name"], x.get("res_filter")) for x in kept])
