# -*- coding: utf-8 -*-
"""自然语言做T计划解析（2026-12-21，exe 输入用）。

把用户的自然语言描述解析成逐票结构化计划（时间窗 + 数量上限 + 单票强制接回），
并结合技术面给出仓位/回补比例建议，最后写入 data/holdings.json（逐票 mode）与
data/t_plans/user_<日期>.json（供 exe/APK/守护读取）。

示例输入：
  「明天开盘大概在早上10点钟的时候可能会冲高，需要你帮忙把华为的几个标的进行冲高减仓，
   （神州数码，拓维信息），然后再下午2点左右大概可能到低点，再接回，卖N，但是买小于等于N
   （如果你觉得趋势还可能向下，就买小于N，但是如果只有一只票，当天需要在低位接回来）」

解析结果（plan）：
  date / order(sell_first|buy_first) / sell_time / buy_time /
  sell_qty(股|null) / sell_pct(0~1|null) / buy_max_ratio(=1.0) /
  trend_down_buy_less(bool) / single_stock_must_buyback(bool) /
  stocks[{code,name,mode,tech,buy_cap_ratio,must_buyback_today,...}] / notes[]

CLI:
  python smalltools/t/nl_t_plan.py "明天10点冲高减仓神州数码、拓维信息，下午2点低点接回，卖N买<=N"
  python smalltools/t/nl_t_plan.py --apply "……"
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
try:
    from util import bootstrap as _bs_root
    _r = _bs_root.repo_root()
    if _r and os.path.isdir(os.path.join(_r, "data")):
        _ROOT = _r
except Exception:  # noqa: BLE001
    pass
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from trade import trade_params as tp  # noqa: E402

PLAN_DIR = os.path.join(_ROOT, "data", "t_plans")


# ── 名称 → 代码 ──────────────────────────────────────────────────────
def name_index():
    """{中文名: 6位码}：持仓 + QMT 实盘 + 候选宇宙。"""
    idx = {}
    try:
        for h in tp.load_holdings():
            c6 = str(h.get("code") or "")[-6:]
            nm = str(h.get("name") or "").strip()
            if len(c6) == 6 and nm:
                idx[nm] = c6
    except Exception:  # noqa: BLE001
        pass
    for p in (os.path.join(_ROOT, "data", "_qmt_live_positions.json"),
              os.path.join(_ROOT, "data", "picks", "candidate_universe.json")):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if p.endswith("candidate_universe.json"):
            for k, nm in (d.get("names") or {}).items():
                c6 = str(k)[-6:]
                if len(c6) == 6 and nm:
                    idx.setdefault(str(nm).strip(), c6)
        else:
            for pos in (d.get("positions") or []):
                c6 = str(pos.get("code") or "")[-6:]
                nm = str(pos.get("name") or "").strip()
                if len(c6) == 6 and nm:
                    idx.setdefault(nm, c6)
    return idx


def _fmt_hm(hh, mm=0):
    return "%02d:%02d" % (hh, mm)


def _time_of(prefix, hh, mm):
    hh = int(hh)
    mm = int(mm or 0)
    if prefix in ("下午", "晚上", "尾盘") and hh < 12:
        hh += 12
    if prefix in ("中午",) and hh < 11:
        hh += 12
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return _fmt_hm(hh, mm)


def parse_text(text, today=None, name_idx=None):
    """自然语言 → 结构化做T计划（不落盘）。"""
    raw = str(text or "").strip()
    t = raw.replace("：", ":").replace("，", ",").replace("（", "(").replace("）", ")")
    t = t.replace("　", " ")

    # 1) 时间窗：找所有「时间 + 动作」片段
    sell_t, buy_t = None, None
    pat = re.compile(
        r"(早上|上午|中午|下午|晚上|尾盘|开盘)?\s*(\d{1,2})\s*(?:点|:|时)\s*(?:(\d{1,2})\s*分?)?"
        r"(.{0,18})")
    for m in pat.finditer(t):
        hm = _time_of(m.group(1) or "", m.group(2), m.group(3))
        if not hm:
            continue
        tail = m.group(4) or ""
        # 先看该时间后面紧跟的动作词；没有则看前面 12 字
        head = t[max(0, m.start() - 12):m.start()]
        seg = tail + " " + head
        if any(k in tail for k in ("冲高", "高抛", "减仓", "卖出", "卖", "高点")):
            sell_t = sell_t or hm
        elif any(k in tail for k in ("低点", "低吸", "接回", "买回", "买入", "买")):
            buy_t = buy_t or hm
        elif any(k in seg for k in ("冲高", "高抛", "减仓", "高点")):
            sell_t = sell_t or hm
        elif any(k in seg for k in ("低点", "低吸", "接回", "买回")):
            buy_t = buy_t or hm
    if not sell_t:
        sell_t = "10:00" if any(k in t for k in ("冲高", "高抛", "减仓")) else ""
    if not buy_t:
        buy_t = "14:00" if any(k in t for k in ("接回", "低吸", "低点", "买回")) else ""

    # 2) 先卖还是先买（默认先高抛后低吸）
    order = "sell_first"
    i_sell = min([t.find(k) for k in ("冲高", "高抛", "减仓", "卖出") if t.find(k) >= 0] or [10**9])
    i_buy = min([t.find(k) for k in ("接回", "低吸", "买回", "低点") if t.find(k) >= 0] or [10**9])
    if i_buy < i_sell:
        order = "buy_first"

    # 3) 标的：先 6 位码，再名称匹配（持仓/实盘/候选宇宙）
    idx = name_idx if name_idx is not None else name_index()
    stocks, seen = [], set()
    for c6 in re.findall(r"(?<!\d)(\d{6})(?!\d)", t):
        if c6 in seen:
            continue
        nm = ""
        for k, v in idx.items():
            if v == c6:
                nm = k
                break
        seen.add(c6)
        stocks.append({"code": c6, "name": nm or c6})
    # 名称按在文本中出现位置排序，长名优先避免「神州」误配
    hits = []
    for nm, c6 in idx.items():
        if not nm or nm in seen:
            continue
        p = t.find(nm)
        if p >= 0 and c6 not in seen:
            hits.append((p, nm, c6))
    for _p, nm, c6 in sorted(hits):
        if c6 in seen:
            continue
        seen.add(c6)
        stocks.append({"code": c6, "name": nm})
    # 文本出现「持仓/全部/所有」且没点名 → 取全部持仓（含 qmt_live）
    if not stocks and any(k in t for k in ("持仓", "全部", "所有", "几只标的")):
        for h in tp.load_holdings():
            c6 = str(h.get("code") or "")[-6:]
            if len(c6) == 6 and c6 not in seen:
                seen.add(c6)
                stocks.append({"code": c6, "name": h.get("name") or c6})

    # 4) 数量：卖 N 股/手/成/%；买<=N / 买小于N
    sell_qty, sell_pct, sell_qty_text = None, None, ""
    m = re.search(r"卖\s*(\d+(?:\.\d+)?)\s*(股|手|成|%)", t)
    if not m:
        m = re.search(r"减仓\s*(\d+(?:\.\d+)?)\s*(成|%|股|手)", t)
    if m:
        val = float(m.group(1))
        unit = m.group(2)
        sell_qty_text = m.group(0)
        if unit == "股":
            sell_qty = int(val)
        elif unit == "手":
            sell_qty = int(val * 100)
        elif unit == "成":
            sell_pct = max(0.0, min(1.0, val / 10.0))
        elif unit == "%":
            sell_pct = max(0.0, min(1.0, val / 100.0))
    elif re.search(r"卖\s*[Nn]", t):
        sell_qty_text = "N"

    buy_max_ratio = 1.0
    if re.search(r"买\s*(?:小于等于|<=|≤|不大于|不超过)", t):
        buy_max_ratio = 1.0
    elif re.search(r"买\s*(?:小于|<|少于)", t):
        buy_max_ratio = 1.0  # 上限仍是 N，是否小于 N 由趋势决定
    trend_down_buy_less = bool(re.search(r"趋势.{0,6}(?:向下|转弱|弱|跌)", t)
                               or "买小于" in t or "买<N" in t)
    single_stock_must_buyback = bool(re.search(r"只有一只|单只|只有一只票|一只票", t)
                                     and re.search(r"当天|低位|接回", t))

    plan = {
        "raw": raw,
        "date": (today or datetime.date.today().strftime("%Y-%m-%d")),
        "order": order,
        "sell_time": sell_t,
        "buy_time": buy_t,
        "sell_qty": sell_qty,
        "sell_pct": sell_pct,
        "sell_qty_text": sell_qty_text,
        "buy_max_ratio": buy_max_ratio,
        "trend_down_buy_less": trend_down_buy_less,
        "single_stock_must_buyback": single_stock_must_buyback,
        "stocks": stocks,
        "notes": [],
    }
    if not stocks:
        plan["notes"].append("未识别到股票：请写股票名称或 6 位代码")
    if order == "sell_first":
        plan["notes"].append("先高抛后低吸（反T）；默认卖档=%s 买回档=%s" % (sell_t or "—", buy_t or "—"))
    else:
        plan["notes"].append("先低吸后高抛（正T）；默认买档=%s 卖档=%s" % (buy_t or "—", sell_t or "—"))
    plan["notes"].append("数量：卖N=%s，买≤卖（趋势向下时买<卖）；单票当天必须低位接回=%s"
                         % (sell_qty_text or "未指定→按技术默认比例", single_stock_must_buyback))
    return plan


# ── 技术面叠加（参考技术，不是硬闸）───────────────────────────────────
def _tech_for(code, store):
    out = {"code": code}
    try:
        snaps = tp.snaps_of(store, code, 120)
    except Exception:  # noqa: BLE001
        snaps = []
    if len(snaps) < 25:
        out["note"] = "K线不足，按默认中性处理"
        out["bias"] = "neutral"
        return out
    closes = [float(s.get("close") or 0) for s in snaps if float(s.get("close") or 0) > 0]
    if len(closes) < 25:
        out["note"] = "K线不足"
        out["bias"] = "neutral"
        return out
    # MACD(12,26,9)
    def _ema(xs, n):
        k = 2.0 / (n + 1.0)
        e = xs[0]
        o = [e]
        for x in xs[1:]:
            e = x * k + e * (1 - k)
            o.append(e)
        return o
    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    hist = 2.0 * (dif[-1] - dea[-1])
    ma20 = sum(closes[-20:]) / 20.0
    ma20_prev = sum(closes[-25:-5]) / 20.0
    chg5 = (closes[-1] / closes[-6] - 1.0) * 100.0 if len(closes) >= 6 else 0.0
    hi60 = max(closes[-60:]) if len(closes) >= 60 else max(closes)
    lo60 = min(closes[-60:]) if len(closes) >= 60 else min(closes)
    pos60 = (closes[-1] - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
    weak = (closes[-1] < ma20 and ma20 < ma20_prev) or (hist < 0 and chg5 < -1.5)
    strong = (closes[-1] > ma20 and ma20 > ma20_prev and hist > 0)
    bias = "weak" if weak else ("strong" if strong else "neutral")
    out.update({
        "close": round(closes[-1], 3),
        "ma20": round(ma20, 3),
        "ma20_slope": round(ma20 - ma20_prev, 3),
        "chg5": round(chg5, 2),
        "macd_hist": round(hist, 4),
        "macd_state": "red" if hist > 0 else "green",
        "pos60": round(pos60, 3),
        "bias": bias,
    })
    return out


def enrich(plan, store=None):
    """给 plan 的每只票叠加技术面与回补比例（趋势弱→买<N；单票→当天必须接回）。"""
    codes = [s["code"] for s in plan.get("stocks") or []]
    if store is None and codes:
        try:
            store = tp.load_store_slim(codes)
        except Exception:  # noqa: BLE001
            store = {}
    single = len(plan.get("stocks") or []) == 1
    for s in plan.get("stocks") or []:
        tech = _tech_for(s["code"], store or {})
        bias = tech.get("bias", "neutral")
        # 趋势弱 → 买回上限降为 0.5N（买<N）；强/中性 → 可全额接回 N
        cap = 0.5 if (bias == "weak" and plan.get("trend_down_buy_less")) else 1.0
        must = bool(single and plan.get("single_stock_must_buyback"))
        if must and cap < 1.0:
            cap = 0.5   # 单票：至少接回一半，且当天必须接回
        s["mode"] = "tt"
        s["tech"] = tech
        s["buy_cap_ratio"] = cap
        s["must_buyback_today"] = must
        s["sell_time"] = plan.get("sell_time") or ""
        s["buy_time"] = plan.get("buy_time") or ""
        if plan.get("sell_pct") is not None:
            s["sell_pct"] = plan["sell_pct"]
        elif plan.get("sell_qty") is not None:
            s["sell_qty"] = plan["sell_qty"]
        else:
            # 技术默认：先卖比例（弱/绿柱 → 少卖怕飞；强/红柱 → 可多卖）
            s["sell_pct"] = 0.5 if bias == "strong" else (0.3 if bias == "weak" else 0.4)
    return plan


def apply(plan, holdings_path=None, plan_dir=None):
    """把解析结果写入 holdings.json（逐票 mode=tt）并落 data/t_plans/user_<日期>.json。"""
    p = holdings_path or tp.HOLDINGS
    try:
        data = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        data = []
    want = {s["code"][-6:] for s in plan.get("stocks") or []}
    for h in data:
        if str(h.get("code") or "")[-6:] in want:
            h["mode"] = "tt"
    try:
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except OSError:
        pass
    d = plan_dir or PLAN_DIR
    os.makedirs(d, exist_ok=True)
    outp = os.path.join(d, "user_%s.json" % plan.get("date", "unknown"))
    try:
        with open(outp, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
    except OSError:
        outp = ""
    plan["applied_file"] = outp
    return plan


def plan_and_apply(text, today=None, apply_=True):
    pl = enrich(parse_text(text, today=today))
    if apply_:
        apply(pl)
    return pl


def render_text(plan):
    """人读摘要（exe 弹窗/日志用）。"""
    lines = ["📅 %s ｜ 顺序：%s ｜ 卖档 %s ｜ 买回档 %s"
             % (plan.get("date"), "先高抛后低吸" if plan.get("order") == "sell_first" else "先低吸后高抛",
                plan.get("sell_time") or "—", plan.get("buy_time") or "—")]
    qty = plan.get("sell_qty_text") or ("%d股" % plan["sell_qty"] if plan.get("sell_qty") else "按技术比例")
    lines.append("数量：卖 %s ｜ 买≤卖 ｜ 趋势向下买<卖=%s ｜ 单票当天必须接回=%s"
                 % (qty, "是" if plan.get("trend_down_buy_less") else "否",
                    "是" if plan.get("single_stock_must_buyback") else "否"))
    for s in plan.get("stocks") or []:
        t = s.get("tech") or {}
        lines.append("  · %s(%s) mode=%s ｜ 技术=%s MACD=%s ｜ 卖档=%s 买回档=%s ｜ 回补上限=%s ｜ 单票强制接回=%s"
                     % (s.get("name"), s.get("code"), s.get("mode", "tt"),
                        t.get("bias", "?"), t.get("macd_state", "?"),
                        s.get("sell_time") or "—", s.get("buy_time") or "—",
                        ("%.0f%%" % (s.get("buy_cap_ratio", 1.0) * 100)),
                        "是" if s.get("must_buyback_today") else "否"))
    if plan.get("notes"):
        lines.append("说明：" + "；".join(plan.get("notes")))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="自然语言做T计划解析")
    ap.add_argument("text", nargs="?", default="", help="自然语言描述")
    ap.add_argument("--apply", action="store_true", help="写入 holdings.json 与 data/t_plans/")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if not a.text:
        print(__doc__)
        return
    pl = plan_and_apply(a.text, apply_=a.apply)
    if a.json:
        print(json.dumps(pl, ensure_ascii=False, indent=1))
    else:
        print(render_text(pl))


if __name__ == "__main__":
    main()
