# -*- coding: utf-8 -*-
"""长线价值宇宙表（2026-11-29）：PC 算好 → push_latest 下发 → APK 查表。

APK 不能联网抓东财 57203 条分红明细，但长线价值闸必须用**全市场**口径
（94 只手工池实测只能从 268 只候选里筛出 1 只，不够生产用）。
所以由 PC 端算出每只票的判定要素，打包成一张小表下发：

  data/_long_value_table.json
  {
    "asof": "2026-11-29",
    "minDivYield": 4.0, "minDivFinRatio": 1.0,
    "items": {
      "601088": {"name":"中国神华","sector":"煤炭开采","dy":8.1,"r":3.74,"cyc":1,"st":0},
      ...
    }
  }
  dy = TTM 股息率(%)、r = 分红融资比、cyc = 1 表示周期行业、st = 1 表示 ST/退市

APK `LongValueGateNode.kt` 读同一份表 → 两端同口径、同阈值。

用法：
  python smalltools/term/long_value_table.py            # 生成表
  python smalltools/term/long_value_table.py --check    # 只打印统计
"""
from __future__ import print_function
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
# 2026-12-02：smalltools 子目录重构后，裸名 import 需先注册一级子目录
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()
OUT = os.path.join(ROOT, "data", "_long_value_table.json")

MIN_YIELD = 4.0
MIN_RATIO = 1.0


def build(asof=None, min_yield=MIN_YIELD, min_ratio=MIN_RATIO):
    from term import long_value_gate as G 
    div = G._data(G.DIV_MKT)
    fin = G._data(G.FIN_MKT)
    snap = G._snapshot()
    # 2026-11-30：同时算出「TTM 股息率 dy」下发。
    # 理由：APK 的 daily_snapshot 是**按需增量**（DynamicKline 按需拉），
    # 不是全池预同步 → 本机没有某只高息票的日线时，APK 端拿不到价格 → 闸门
    # 会把它误剔（fail-closed），造成 APK 与 PC 选出不同的票。
    # 把 dy（PC 用**真实价**算，与闸门同口径）直接下发，APK 端优先用 dy，
    # 只有 dy 缺失时才回退到「本机价 ÷ 派息」自算。
    prices = _real_prices(asof)
    items = {}
    for code, recs in (div or {}).items():
        if code not in fin:
            continue
        dps, years = G._ttm_dps(code, asof)
        if dps <= 0:
            continue
        ratio, status = G._ratio_at(code, asof)
        if status != "ok" or ratio is None:
            continue
        meta = snap.get(code) or {}
        sector = meta.get("industry") or ""
        name = meta.get("name") or ""
        px = prices.get(code) or 0.0
        dy = round(dps / px * 100.0, 3) if (px > 0 and dps > 0) else 0.0
        items[code] = {
            "n": name,
            "s": sector,
            "d": round(dps, 6),          # TTM 每股派息（APK 端再除以当日收盘价）
            "dy": dy,                   # TTM 股息率(%)，PC 按真实价算（APK 优先用）
            "r": round(ratio, 3),
            "c": 1 if G._is_cyclical(sector) else 0,
            "b": 1 if G._blacklisted(sector) else 0,
            "t": 1 if ("ST" in name.upper() or "退" in name) else 0,
        }
    doc = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "asof": asof or dt.date.today().isoformat(),
        "minDivYield": min_yield,
        "minDivFinRatio": min_ratio,
        "note": "PC 计算全市场口径（div_market.py 抓的分红/融资明细 + 东财行业）；"
                "字段 n=名称 s=行业 d=TTM每股派息 dy=TTM股息率%(真实价算) r=分红融资比 "
                "c=周期 b=建材黑名单 t=ST；"
                "d 的 TTM 窗口 = asof 往前整 12 个月（2026-11-29 修 _year_ago 拼接 bug）；"
                "dy 分母 = 真实价(不复权)，与 PC 闸门同口径；"
                "APK 端优先用 dy，缺失才回退本机价自算",
        "items": items,
    }
    return doc


def _real_prices(asof):
    """{裸码: asof 当日真实价(不复权)}。

    口径与 `_long_value_gate._price_at` 一致：
      ① raw 缓存真实价（最准）→ ② 前复权价 ÷ 复权系数换算 → ③ 前复权价（兜底）。
    取不到就返回 0 → 该票 dy=0 → APK 端回退自算（PC 闸门同样会因无价剔除）。
    """
    out = {}
    try:
        from fund_etf import adj_price as A
    except ImportError:
        return out
    try:
        from kline.kline_store import load_store
        store = load_store()
    except Exception:  # noqa: BLE001
        store = {}
    for code, ent in (store or {}).items():
        snaps = (ent or {}).get("snaps") or []
        if not snaps:
            continue
        sub = [s for s in snaps if not asof or str(s.get("date") or "") <= str(asof)]
        if not sub:
            continue
        last = sub[-1]
        bare = str(code)[-6:]
        if not bare:
            continue
        d = str(last.get("date") or "")
        qcf = float(last.get("close") or 0)
        if qcf <= 0:
            continue
        px = 0.0
        for pref in ("sh", "sz", "bj"):
            px = float(A.raw_price(pref + bare, d) or 0)
            if px > 0:
                break
        if px <= 0:
            px = float(A.true_price(code, qcf, d) or 0)
        if px > 0:
            out[bare] = px
    return out


def main():
    asof = None
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        if not os.path.exists(OUT):
            print("尚无 %s" % OUT)
            return
        d = json.load(open(OUT, encoding="utf-8"))
        it = d.get("items") or {}
        cyc = [v for v in it.values() if v.get("c") and not v.get("b")]
        print("asof=%s 表内 %d 只，其中周期 %d 只，周期且融资比>1: %d"
              % (d.get("asof"), len(it), len(cyc),
                 len([v for v in cyc if (v.get("r") or 0) > MIN_RATIO])))
        return
    doc = build(asof)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    it = doc["items"]
    cyc = [v for v in it.values() if v.get("c") and not v.get("b")]
    print("已写 %s：%d 只（周期 %d 只），%.0fKB"
          % (OUT, len(it), len(cyc), os.path.getsize(OUT) / 1024.0))


if __name__ == "__main__":
    main()
