# -*- coding: utf-8 -*-
"""抄底确认：指数定档(SSA) + 情绪分大盘化（2026-10-14）。

把「个股 RSI/WR 超跌」升级为「大盘情绪确认」：
  - 指数定档：对 上证/深证/创业板/科创50 做 SSA 趋势（上行/下行/震荡），
    取宽基多数投票 → 大盘定档。
  - 情绪分大盘化：用指数近况合成「大盘情绪分」∈[-1,1]：
      ① SSA 趋势多数投票（上行正/下行负）
      ② 大盘支撑位偏向 bias（_market_support，含破位惩罚）
    加权（0.55 趋势 + 0.45 偏向）。
    即原来「逐只票算 RSI/WR 超跌」的思维，改为「先看大盘情绪分」——
    大盘空头/破位时，个股再超跌也只是「谨慎」，不盲目抄底。
  - 抄底确认：每只候选叠加「大盘情绪分」给出 确认/中性/谨慎。

用法：
  python smalltools/dip/dip_confirm.py            # 打印大盘定档 + 情绪分 + 抄底口径
  python smalltools/dip/dip_confirm.py --json
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.normpath(os.path.join(HERE, ".."))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()

# 主要宽基指数（kline_store 代码）
IDX = [("sh000001", "上证"), ("sz399001", "深证"),
       ("sz399006", "创业板"), ("sh000688", "科创50")]


def _closes(store, code, limit=120):
    v = store.get(code)
    b = v.get("snaps") if isinstance(v, dict) else v
    if not b:
        for k, val in store.items():
            if str(k)[-6:] == code[-6:]:
                b = val.get("snaps") if isinstance(val, dict) else val
                if b:
                    break
    return [float(x.get("close") or 0) for x in (b or []) if x.get("close")][-limit:]


def index_tiers(store):
    """返回 {code: (name, last_str, direction)}，方向来自 SSA（失败回落 MA20/60）。"""
    try:
        from tools import ssa as _ssa 
    except Exception:
        _ssa = None
    out = {}
    for code, name in IDX:
        closes = _closes(store, code)
        if len(closes) < 12:
            out[code] = (name, "—", "样本不足")
            continue
        direction = "震荡"
        last = closes[-1]
        try:
            d, _, _ = _ssa.index_trend([{"close": c} for c in closes], code)
            direction = d
        except Exception:
            if len(closes) >= 60:
                m20 = sum(closes[-20:]) / 20
                m60 = sum(closes[-60:]) / 60
                direction = "上行" if m20 > m60 else ("下行" if m20 < m60 else "震荡")
        out[code] = (name, "%.0f" % last, direction)
    return out


def market_sentiment(store):
    """返回 (sentiment∈[-1,1], info{dict})。"""
    tiers = index_tiers(store)
    valid = [v for v in tiers.values() if v[2] != "样本不足"]
    n = len(valid) or 1
    up = sum(1 for v in valid if v[2] == "上行")
    dn = sum(1 for v in valid if v[2] == "下行")
    trend_score = (up - dn) / n                       # ∈[-1,1]
    # ② 支撑位偏向（贴近强支撑 +0.4；破位 -0.5；含 MA20/60 趋势微调）
    bias = 0.0
    try:
        from market import market_support as ms 
        mb = ms.market_bias(store)
        bias = mb.get("bias", 0.0)
    except Exception:
        pass
    sent = 0.55 * trend_score + 0.45 * bias
    sent = max(-1.0, min(1.0, sent))
    return sent, {"tiers": tiers, "bias": round(bias, 3), "trend_score": round(trend_score, 3)}


def confirm_label(sent):
    if sent >= 0.15:
        return "确认"
    if sent <= -0.15:
        return "谨慎"
    return "中性"


def index_gate(store=None, asof=None):
    """2026-12-26 用户口径（改版）：抄底前置闸改为三类买点任一成立——
    恐慌性买点 / 左侧共振买点（四指数连续3日不创新低+收阳止跌）/ 右侧确认买点（中阳放量）。
    单一事实源 `smalltools/market/buy_point_signal.py`，APK 镜像 `BuyPointGate.kt`。
    """
    try:
        from market import buy_point_signal as BPS
        ok, state = BPS.gate_ok(store=store, asof=asof)
        return bool(ok), state
    except Exception as e:  # noqa: BLE001
        return False, {"ok": False, "any_ok": False, "types": [], "label": "无数据",
                       "up": 0, "total": 0, "detail": {},
                       "note": "买点判定失败:%s" % str(e)[:80]}


def confirm_dips(rows, store):
    """给 rows 附加 mkt_sentiment / index_regime / confirm / dip_gate_ok。返回 (rows, sent, label, info)。"""
    sent, info = market_sentiment(store)
    lab = confirm_label(sent)
    gate_ok, idx = index_gate(store)
    info["buy_point"] = idx
    info["dip_gate_ok"] = bool(gate_ok)
    bp_label = str(idx.get("label") or "无买点")
    bp_types = idx.get("types") or []
    for r in rows:
        r["mkt_sentiment"] = round(sent, 2)
        r["index_regime"] = info["tiers"]
        # 深超跌（段跌≥18%）即便谨慎也给小仓机会
        r["confirm"] = (lab if not (lab == "谨慎" and r.get("drop", 0) >= 18)
                        else "谨慎(深超跌可小仓)")
        r["buy_point_types"] = bp_types
        r["buy_point_label"] = bp_label
        r["buy_point_note"] = str(idx.get("note") or "")
        r["dip_gate_ok"] = bool(gate_ok)
        if not gate_ok:
            r["confirm"] = "等待三类买点"
            r["advice"] = "仅观察·等恐慌/左侧共振/右侧确认买点"
        elif bp_label != "无买点":
            r["advice"] = "买点:%s·分批小仓" % bp_label
    return rows, sent, lab, info


def summary_text(rows, store):
    """顶部一行：指数定档 + 情绪分 + 抄底口径。"""
    sent, info = market_sentiment(store)
    lab = confirm_label(sent)
    gate_ok, idx = index_gate(store)
    tier_txt = "  ".join(
        "%s%s" % (name, ("↑" if d == "上行" else "↓" if d == "下行" else "—"))
        for (name, _, d) in info["tiers"].values())
    bp_label = str((idx or {}).get("label") or "无买点")
    bp_note = str((idx or {}).get("note") or "")
    return "大盘定档 %s ｜ 情绪分 %+.2f ｜ 抄底口径：%s ｜ 买点闸%s（%s）" % (
        tier_txt, sent, lab, "通过:" + bp_label if gate_ok else "未通过",
        bp_note[:90])


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        from kline.kline_store import load_store
        store = load_store()
    except Exception:
        store = {}
    sent, info = market_sentiment(store)
    if a.json:
        print(json.dumps({"sentiment": round(sent, 3), "label": confirm_label(sent),
                          "tiers": {c: list(v) for c, v in info["tiers"].items()},
                          "bias": info["bias"], "trend_score": info["trend_score"]},
                         ensure_ascii=False, indent=2))
        return
    print(summary_text([], store))
    print("  指数定档：")
    for c, (name, last, d) in info["tiers"].items():
        print("    %s %s  %s  %s" % (name, last, d, c))
    print("  trend_score=%.2f  bias=%.2f  → 情绪分=%.2f" % (info["trend_score"], info["bias"], sent))


if __name__ == "__main__":
    _main()
