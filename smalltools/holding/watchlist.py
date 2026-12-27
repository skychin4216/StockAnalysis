# -*- coding: utf-8 -*-
"""观察池（2026-11-14 用户需求）——「看好但还没买，等时机」的票单独放一处。

用户原话：「exe UI 能不能加入哪些持仓股票不能动，可以添加观察哪些股票么？
因为有时候拿到比较准的信息，需要 exe/apk 观察合适的时机买入。」

与持仓的区别（不要混）：
  · 持仓 `data/holdings.json` = 已经买了 → 做T / 解套 / 削仓都在这里；
  · 观察池 `data/picks/watchlist.json` = **还没买** → 只回答「现在能不能买 / 到低吸区没有」。
锁定（`locked`/`core` 字段）只在持仓里生效，表示「这只不许程序动」。

档位口径与持仓做T完全一致：直接调 `_t_range.predict_range`
（20 日振幅中位 + 上行占比，无未来函数），所以观察池说的「低吸区」和做T计划里的低吸区是同一套数。

CLI：
    python smalltools/holding/watchlist.py add 600141 --name 兴发集团 --note "回到27.5再买"
    python smalltools/holding/watchlist.py list
    python smalltools/holding/watchlist.py check          # 现价 vs 低吸区，标「可买/等回踩/别追」
    python smalltools/holding/watchlist.py rm 600141
"""
from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
try:
    from util import bootstrap as _bs_root
    _r = _bs_root.repo_root()
    if _r and os.path.isdir(os.path.join(_r, "data")):
        ROOT = _r
except Exception:  # noqa: BLE001
    pass
PATH = os.path.join(ROOT, "data", "picks", "watchlist.json")

# 距离低吸区多近算「接近」(%)
NEAR_PCT = 2.0


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def load():
    try:
        with io.open(PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save(items):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with io.open(PATH, "w", encoding="utf-8") as f:
        f.write(json.dumps(items, ensure_ascii=False, indent=1))
    return PATH


def _bare(code):
    c = "".join(ch for ch in str(code or "") if ch.isdigit())
    return c[-6:] if len(c) >= 6 else c


def _full(code):
    try:
        from t import t_range as TR 
        return TR.full_code(code)
    except Exception:  # noqa: BLE001
        b = _bare(code)
        if b[:3] in ("600", "601", "603", "605", "688", "689", "900"):
            return "sh" + b
        if b[:1] == "6":
            return "sh" + b
        return "sz" + b


def add(code, name="", note="", target_low=None, target_high=None, source="manual"):
    """加入观察池（同代码则覆盖备注/目标价，不重复）。"""
    b = _bare(code)
    if not b:
        return {"error": "代码为空"}
    # 2026-12-27 用户口径：ST/*ST/PT/退 一律不管理、不进备选池
    try:
        from tools.name_filter import is_excluded_code
        if is_excluded_code(b, name):
            return {"error": "ST/退市股不入备选池：%s %s" % (b, name)}
    except Exception:  # noqa: BLE001
        pass
    items = load()
    for it in items:
        if _bare(it.get("code")) == b:
            if name:
                it["name"] = name
            if note:
                it["note"] = note
            if target_low:
                it["target_low"] = float(target_low)
            if target_high:
                it["target_high"] = float(target_high)
            it["updated"] = _now()
            save(items)
            return {"ok": True, "action": "updated", "code": b}
    items.append({
        "code": b, "name": name or "", "note": note or "",
        "target_low": float(target_low) if target_low else None,
        "target_high": float(target_high) if target_high else None,
        "source": source, "added": _now(), "updated": _now(),
    })
    save(items)
    return {"ok": True, "action": "added", "code": b}


def remove(code):
    b = _bare(code)
    items = [it for it in load() if _bare(it.get("code")) != b]
    save(items)
    return {"ok": True, "removed": b, "left": len(items)}


def _quote_map(codes):
    """批量实时价（腾讯）；失败返回空 dict，绝不拿昨收冒充现价。"""
    out = {}
    if not codes:
        return out
    try:
        from market.rt_quote import rt_quote
        for full, q in (rt_quote([_full(c) for c in codes]) or {}).items():
            price = None
            if isinstance(q, dict):
                for k in ("price", "now", "last", "current"):
                    if q.get(k):
                        try:
                            price = float(q[k])
                        except (TypeError, ValueError):
                            price = None
                        if price:
                            break
            if price:
                d = q if isinstance(q, dict) else {}
                out[_bare(full)] = {"price": price, "name": d.get("name") or "",
                                    "chg_pct": d.get("chg_pct")}
    except Exception:  # noqa: BLE001
        return out
    return out


def status(codes=None, store=None):
    """逐票给出「现价 / 低吸区 / 高抛区 / 该不该买」。

    返回 [{code,name,price,low,high,amp_pct,zone,advice,note,target_low,target_high}]
    zone ∈ 低吸区/接近/中位/高抛区/无数据
    """
    items = load()
    if codes:
        keep = {_bare(c) for c in codes}
        items = [it for it in items if _bare(it.get("code")) in keep]
    if not items:
        return []
    if store is None:
        try:
            from kline import kline_store as _kline_store 
            store = _kline_store.load_store() or {}
        except Exception:  # noqa: BLE001
            store = {}
    qm = _quote_map([it.get("code") for it in items])
    out = []
    for it in items:
        b = _bare(it.get("code"))
        full = _full(b)
        snaps = ((store.get(full) or {}).get("snaps")
                 or (store.get("sh" + b) or {}).get("snaps")
                 or (store.get("sz" + b) or {}).get("snaps") or [])
        row = {"code": b, "name": it.get("name") or (qm.get(b) or {}).get("name") or "",
               "note": it.get("note") or "",
               "target_low": it.get("target_low"), "target_high": it.get("target_high"),
               "price": None, "low": None, "high": None, "amp_pct": None,
               "zone": "无数据", "advice": "无日线，先补行情库"}
        try:
            from t.t_range import predict_range
            rng = predict_range(snaps) if snaps else None
        except Exception:  # noqa: BLE001
            rng = None
        if rng:
            row["low"] = rng.get("pred_low")
            row["high"] = rng.get("pred_high")
            row["amp_pct"] = rng.get("amp_pct")
        px = (qm.get(b) or {}).get("price")
        if not px and snaps:
            try:
                px = float(snaps[-1].get("close") or 0) or None
            except (TypeError, ValueError):
                px = None
        row["price"] = px
        lo, hi, tlo = row["low"], row["high"], row["target_low"]
        if px is None:
            row["zone"] = "无现价"
            row["advice"] = "取不到实时价（不回落昨收），稍后再看"
        elif tlo and px <= float(tlo):
            row["zone"] = "到手价"
            row["advice"] = "✅ 已到你设定的目标价 %.2f，可考虑买" % float(tlo)
        elif lo and px <= float(lo):
            row["zone"] = "低吸区"
            row["advice"] = "✅ 已进低吸区（%.2f 以下），可买；跌破 %.2f 再补一档" % (float(lo), float(lo) * 0.98)
        elif lo and px <= float(lo) * (1 + NEAR_PCT / 100.0):
            row["zone"] = "接近"
            row["advice"] = "⏳ 距低吸区仅 %.1f%%，挂 %.2f 等" % ((px / float(lo) - 1) * 100, float(lo))
        elif hi and px >= float(hi):
            row["zone"] = "高抛区"
            row["advice"] = "⚠ 已冲高抛区（%.2f 以上），别追，等回踩" % float(hi)
        else:
            row["zone"] = "中位"
            row["advice"] = "等回踩低吸区 %.2f（振幅 %.2f%%）" % (
                float(lo) if lo else 0.0, float(row["amp_pct"] or 0))
        out.append(row)
    return out


def render(rows):
    """控制台表格（也供 exe 复用成文本）。"""
    if not rows:
        return "观察池为空（python smalltools/holding/watchlist.py add <代码> --name 名称）"
    lines = ["%-6s %-8s %9s %9s %9s %7s  %s" % ("代码", "名称", "现价", "低吸区", "高抛区", "振幅%", "结论/建议")]
    for r in rows:
        def f(v):
            return ("%.2f" % v) if isinstance(v, (int, float)) and v else "—"
        lines.append("%-6s %-8s %9s %9s %9s %7s  %s" % (
            r["code"], (r["name"] or "")[:8], f(r.get("price")),
            f(r.get("low")), f(r.get("high")),
            ("%.2f" % r["amp_pct"]) if r.get("amp_pct") else "—",
            r.get("advice") or ""))
        if r.get("note"):
            lines.append("        · %s" % r["note"])
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="list",
                    choices=["add", "list", "check", "rm", "path"])
    ap.add_argument("code", nargs="?", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--low", type=float, default=None, help="目标买入价（到手价）")
    ap.add_argument("--high", type=float, default=None, help="目标高抛价")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "add":
        r = add(a.code, a.name, a.note, a.low, a.high)
        print(json.dumps(r, ensure_ascii=False) if a.json else "已加入观察池: %s %s" % (r.get("code"), r.get("action")))
        return
    if a.cmd == "rm":
        print(json.dumps(remove(a.code), ensure_ascii=False) if a.json else "已移除 %s" % _bare(a.code))
        return
    if a.cmd == "path":
        print(PATH)
        return
    if a.cmd == "check":
        rows = status()
        print(json.dumps(rows, ensure_ascii=False, indent=1) if a.json else render(rows))
        return
    items = load()
    if a.json:
        print(json.dumps(items, ensure_ascii=False, indent=1))
    else:
        print("观察池 %d 只（%s）" % (len(items), PATH))
        print(render(status()))


if __name__ == "__main__":
    main()
