# -*- coding: utf-8 -*-
"""抄底扫描池：ETF持仓池 + 近一年热门板块成分（2026-10-14）。

背景（用户需求）：
  原来「连跌榜 / 抄底」只扫**窄池**（持仓+自选+备选池+AI精选+ETF持仓top），
  导致像东山精密(002384) 这类「无 ETF 持有但属热门板块(CPO/光通信)的超跌票」永远选不到。
  直接把扫描池扩到 kline_store 全池(714只)又会增加扫描负担，
  故改为：**ETF持仓池 ∪ 近一年热门板块成分股**，并标注每只票是否有 ETF 持有。

产出：data/picks/_hot_sector_pool.json
  {"ts": "...", "stocks": {"002281": {"name":"光迅科技","etf_funds":["515880"],
                                     "sectors":["通信ETF"],"hot":true}}}

数据来源（按优先级，缺失自动跳过）：
  ① data/_etf_holdings.json        —— ETF 持仓（含所属基金，可得出 光通信/CPO）
  ② data/_sector*.json             —— 板块热度/成分缓存（PC 守护有落盘时）
  ③ kline_store 近一年成交额 Top  —— 兜底"热门"代理（资金关注度）

用法：
  python data/hot_sector_pool.py            # 重建并打印摘要
  python data/hot_sector_pool.py --top 20   # 打印前20只
"""
import argparse
import json
import os
import sys

import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）      # smalltools/
_ROOT = _os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
ROOT = _ROOT  # 兼容正文原变量名
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "picks", "_hot_sector_pool.json")


def _etf_pool():
    """ETF 持仓池（含所属基金，用于判断 ETF持有/无ETF持有）。"""
    out = {}
    try:
        j = json.load(open(os.path.join(DATA, "_etf_holdings.json"), encoding="utf-8"))
    except Exception:
        return out
    funds = {str(f.get("code")): (f.get("name") or "")
             for f in (j.get("funds") or [])}
    for code, v in (j.get("stocks") or {}).items():
        bare = str(code)[-6:]
        fl = [str(x) for x in (v.get("funds") or [])]
        out[bare] = {
            "name": v.get("name") or "",
            "etf_funds": fl,
            "sectors": [funds.get(f, f) for f in fl],
            "hot": True,
        }
    return out


def _sector_cache_pool():
    """板块热度/成分缓存（若 PC 守护有落盘）。"""
    out = {}
    if not os.path.isdir(DATA):
        return out
    for fn in sorted(os.listdir(DATA)):
        if not (fn.startswith("_sector") and fn.endswith(".json")):
            continue
        try:
            j = json.load(open(os.path.join(DATA, fn), encoding="utf-8"))
        except Exception:
            continue
        secs = j.get("sectors") if isinstance(j, dict) else j
        if isinstance(secs, list):
            for s in secs:
                nm = str(s.get("name") or s.get("sector") or "")
                for c in (s.get("stocks") or s.get("codes") or []):
                    bare = str(c)[-6:]
                    if len(bare) == 6 and bare.isdigit():
                        e = out.setdefault(bare, {"name": "", "etf_funds": [], "sectors": [], "hot": True})
                        if nm and nm not in e["sectors"]:
                            e["sectors"].append(nm)
        elif isinstance(secs, dict):
            for nm, codes in secs.items():
                if not isinstance(codes, list):
                    continue
                for c in codes:
                    bare = str(c)[-6:]
                    if len(bare) == 6 and bare.isdigit():
                        e = out.setdefault(bare, {"name": "", "etf_funds": [], "sectors": [], "hot": True})
                        if nm and nm not in e["sectors"]:
                            e["sectors"].append(nm)
    return out


def _activity_pool(topn=300):
    """兜底：近一年成交额 Top（资金关注度代理）。"""
    out = {}
    try:
        from kline.kline_store import load_store
        store = load_store()
    except Exception:
        return out
    rows = []
    for k, v in store.items():
        bars = v.get("snaps") if isinstance(v, dict) else v
        if not bars or len(bars) < 60:
            continue
        w = bars[-250:] if len(bars) >= 250 else bars
        amt = sum((b.get("volume") or 0) * (b.get("close") or 0) for b in w)
        rows.append((str(k)[-6:], v.get("name", "") if isinstance(v, dict) else "", amt))
    rows.sort(key=lambda x: x[2], reverse=True)
    for bare, nm, _ in rows[:topn]:
        e = out.setdefault(bare, {"name": nm, "etf_funds": [], "sectors": [], "hot": True})
        if not e["name"]:
            e["name"] = nm
    return out


def build_pool(use_activity=True, topn=300):
    """合并三类来源，返回 {code6: {...}}（etf_funds 为空 = 无 ETF 持有）。"""
    pool = {}
    for src in (_etf_pool(), _sector_cache_pool(),
                _activity_pool(topn) if use_activity else {}):
        for bare, e in src.items():
            cur = pool.setdefault(bare, {"name": "", "etf_funds": [], "sectors": [], "hot": True})
            if e.get("name") and not cur["name"]:
                cur["name"] = e["name"]
            for f in e.get("etf_funds") or []:
                if f not in cur["etf_funds"]:
                    cur["etf_funds"].append(f)
            for s in e.get("sectors") or []:
                if s not in cur["sectors"]:
                    cur["sectors"].append(s)
    return pool


def save(pool):
    import datetime as _dt
    obj = {"ts": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "stocks": pool}
    try:
        json.dump(obj, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as e:  # noqa: BLE001
        print("写盘失败:", e)
    return obj


def load_pool():
    try:
        j = json.load(open(OUT, encoding="utf-8"))
        return j.get("stocks") or {}
    except Exception:
        return {}


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=0)
    ap.add_argument("--no-activity", action="store_true")
    a = ap.parse_args()
    pool = build_pool(use_activity=not a.no_activity)
    save(pool)
    with_etf = sum(1 for v in pool.values() if v.get("etf_funds"))
    print("抄底扫描池：%d 只（有ETF持有 %d / 无ETF持有 %d）"
          % (len(pool), with_etf, len(pool) - with_etf))
    for probe in ("002281", "002384"):
        v = pool.get(probe)
        print("  %s: %s" % (probe, ("在池 ETF=%s 板块=%s" % (v["etf_funds"], v["sectors"])) if v else "不在池"))
    if a.top:
        items = sorted(pool.items(), key=lambda kv: -len(kv[1].get("sectors") or []))
        for k, v in items[:a.top]:
            print("   %s %-8s ETF=%s 板块=%s" % (k, v.get("name", ""), v.get("etf_funds"), v.get("sectors")))


if __name__ == "__main__":
    _main()
