# -*- coding: utf-8 -*-
"""📡 雷达 TOP5 —— 多路聚合打分（2026-11-05）

对齐 APK「策略 → 📡 雷达」页（`AmbushFragment`，`buildTop5View()` 读 `filesDir/ambush_top5.json`）：
把已经落盘的几路结果 —— **抄底 / ETF 持仓低位 / 高息 / ETF 低吸** —— 去重合并、统一打分、取前 5，
输出 `data/_ambush_top5.json`。PC GUI「📡 雷达」页读它展示；守护经 COS 下发到手机
`filesDir/ambush_top5.json` 后，APK 雷达页自动显示（APK 只展示不自算，保证两端同口径）。

⚠ 本模块是**纯展示层排序**：不参与、也不改动任何选股链路（四相 / 三态 DAG 完全不受影响），
   只把已有候选按可解释规则加权重排，权重写在 `score_of()` 里，改权重不影响选股结果。

⚠ 技术指标（6 信号 × 20 分）是「单票打分」工具（APK 指标页 / PC「📈 K线趋势」），
   不做全池扫描，因此不并入本排行 —— 雷达页仍保留跳转入口。

用法:
    python smalltools/_ambush_rank.py              # 打印前 5
    python smalltools/_ambush_rank.py --save       # 落盘 data/_ambush_top5.json
    python smalltools/_ambush_rank.py --save --top 8
"""
from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "_ambush_top5.json")


def _read(name):
    p = os.path.join(DATA, name)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _f(v, d=0.0):
    try:
        return float(v)
    except Exception:  # noqa: BLE001
        return d


def _bare(code):
    c = str(code or "")
    return c[-6:] if len(c) > 6 else c


def _price_map():
    """ETF 持仓那一路没有现价，用 kline_store 最新收盘兜底（有 pickle 缓存，秒级）。"""
    try:
        sys.path.insert(0, HERE)
        import _kline_store  # type: ignore

        store = _kline_store.load_store() or {}
        out = {}
        for k, v in store.items():
            rows = (v or {}).get("rows") or (v or {}).get("bars") or []
            if rows:
                try:
                    out[_bare(k)] = float(rows[-1].get("close"))
                except Exception:  # noqa: BLE001
                    pass
        return out
    except Exception:  # noqa: BLE001
        return {}


def collect():
    """四路候选 → {code: row}；row 里带 hits[(来源, 依据, 加分)]。"""
    pool = {}

    def add(code, name, source, reason, bonus, price=None):
        k = _bare(code)
        if not k:
            return
        r = pool.setdefault(k, {
            "code": str(code or k), "name": name or "", "price": None,
            "hits": [], "sources": [],
        })
        if name and not r["name"]:
            r["name"] = name
        if price:
            r["price"] = _f(price)
        if source not in r["sources"]:
            r["sources"].append(source)
        r["hits"].append((source, reason, bonus))

    # ① 抄底（_dip_rebound_pick.json，跌透反弹候选）
    j = _read("_dip_rebound_pick.json") or {}
    for r in (j.get("rows") or []):
        chg20, streak, rsi6 = _f(r.get("chg20")), _f(r.get("streak")), _f(r.get("rsi6"))
        bonus, why = 10.0, "5日%.1f%% 20日%.1f%%" % (_f(r.get("chg5")), chg20)
        if chg20 <= -25:
            bonus += 18
        elif chg20 <= -15:
            bonus += 12
        if streak >= 5:
            bonus += 5
            why += " 连跌%d" % int(streak)
        if 0 < rsi6 <= 10:
            bonus += 5
            why += " RSI6=%.0f" % rsi6
        add(r.get("code"), r.get("name"), "抄底", why, bonus, r.get("price") or r.get("close"))

    # ② ETF 持仓低位（_etf_holdings.json → stocks[code] = {name,pos60,n,sum_ratio}）
    j = _read("_etf_holdings.json") or {}
    for code, v in (j.get("stocks") or {}).items():
        pos60 = _f(v.get("pos60"))
        if pos60 > -25:
            continue
        n = int(_f(v.get("n")))
        bonus, why = (20.0 if pos60 <= -35 else 14.0), "距60高%.1f%%" % pos60
        if n >= 2:
            bonus += 6
            why += " %d只ETF共持" % n
        add(code, v.get("name"), "ETF持仓", why, bonus)

    # ③ 高息（_dividend_watch.json，S/A 或入场区）
    j = _read("_dividend_watch.json") or {}
    for r in (j.get("rows") or []):
        g, st = str(r.get("grade") or ""), str(r.get("state") or "")
        if g not in ("S", "A") and "入场" not in st:
            continue
        dy = _f(r.get("div_yield"))
        bonus = {"S": 25.0, "A": 18.0}.get(g, 10.0)
        why = "股息%.2f%% %s" % (dy, st or g)
        if dy >= 5:
            bonus += 5
        add(r.get("code"), r.get("name"), "高息", why, bonus, r.get("price"))

    # ④ ETF 低吸（_etf_live_picks.json，缺失则跳过）
    j = _read("_etf_live_picks.json") or {}
    for r in (j.get("signal_today") or []):
        add(r.get("code"), r.get("name"), "ETF低吸",
            "回撤60日%.1f%% RSI6=%.1f" % (_f(r.get("dd60")), _f(r.get("rsi6"))), 22.0,
            r.get("close"))
    for r in (j.get("approach") or [])[:15]:
        add(r.get("code"), r.get("name"), "ETF低吸",
            "接近低吸区 回撤%.1f%%" % _f(r.get("dd60")), 10.0, r.get("close"))

    return pool


def score_of(row):
    """打分（可解释，改这里就是改权重，不影响任何选股链）。"""
    score = 50.0 + sum(h[2] for h in row["hits"])
    extra = len(row["sources"]) - 1           # 多路共振
    if extra > 0:
        score += 8.0 * extra
    return min(score, 99.0)


def rank(top=5):
    pool = collect()
    prices = _price_map()
    rows = []
    for k, r in pool.items():
        price = r["price"] or prices.get(k)
        rows.append({
            "code": r["code"] if len(r["code"]) > 6 else k,
            "name": r["name"] or k,
            "score": round(score_of(r), 1),
            "price": round(price, 2) if price else 0.0,
            "zone": ("%.2f~%.2f" % (price * 0.98, price * 1.02)) if price else "—",
            "reason": " · ".join("%s(%s)" % (src, why) for src, why, _b in r["hits"]),
            "sources": r["sources"],
        })
    rows.sort(key=lambda x: (-x["score"], len(x["sources"]) * -1, x["code"]))
    return rows[:max(1, int(top))]


def build(top=5):
    items = rank(top)
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "四路聚合（抄底/ETF持仓/高息/ETF低吸）展示层排序；技术指标为单票工具不参与",
        "total": len(items),
        "items": items,
    }


UPLOAD_KEY = "stockanalysis/quant/ambush_top5.json"


def upload(log=print):
    """把 data/_ambush_top5.json PUT 到 COS，供手机「📡 远程 → 下载 → 雷达TOP5」拉取。

    与 `_dividend_watch.upload()` 同套路：先用 configured() 判，避免 require_config()
    的 sys.exit(2) 把调用方（守护/GUI）打死。
    """
    log = log or (lambda s: None)
    if not os.path.exists(OUT):
        log("  雷达名单不存在（先 --save）")
        return False
    try:
        from cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        log("  cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        log("  云端未配置（跳过上传，本地文件已保留）")
        return False
    try:
        body = open(OUT, "rb").read()
        key = (cfg.get("ambush_top5_key") or UPLOAD_KEY).lstrip("/")
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key,
            http_headers={"content-type": "application/json"}, body=body)
    except Exception as e:  # noqa: BLE001
        log("  上传异常: %s %s" % (type(e).__name__, e))
        return False
    if status == 200:
        log("  雷达名单已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
        return True
    log("  上传失败 HTTP %s: %s" % (status, resp.decode("utf-8", "replace")[:300]))
    return False


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    top = 5
    if "--top" in argv:
        try:
            top = int(argv[argv.index("--top") + 1])
        except Exception:  # noqa: BLE001
            top = 5
    data = build(top)
    if "--save" in argv or "--upload" in argv:
        os.makedirs(DATA, exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        print("已写入 %s（%d 条）" % (OUT, data["total"]))
    if "--upload" in argv:
        print("上传%s" % ("成功" if upload() else "跳过/失败"))
    for i, r in enumerate(data["items"], 1):
        print("%d. %-6s %-8s 分%.0f 现价%.2f 买区%s | %s"
              % (i, r["code"], r["name"], r["score"], r["price"], r["zone"], r["reason"]))
    if not data["items"]:
        print("（无可聚合候选：先跑抄底/ETF持仓/高息任一脚本）")
    return data


if __name__ == "__main__":
    main()
