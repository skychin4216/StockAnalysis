# -*- coding: utf-8 -*-
"""把远程当日选股推送并入 pc 精选(quant_auto) 持仓。

源：_publish_candidates 每轮写入的 _last_publish.json（含 groups/prepared/asof），
即为远程推送到 APK「PC 候选」Tab 的同一份数据。无需再拉 COS。

动作：以 asof 当日收盘价为成本(avg)、qty=200，写入 _holdings.json 的 quant_auto 账户，
替换原有 quant_auto 条目，保留其他账户。统计 Tab「各账户持仓」随即纳入 pc 精选
（浮盈 = 选出后前向收益，与 by_period 同口径）。

_hook：publish_candidates.py 在 upload_candidates + 写 _last_publish.json 后自动 Popen 调本脚本。
"""
import os, json, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from review.review_tools import _Bars

LAST = os.path.join(TOOLS, "data", "_last_publish.json")
HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
ACCT = "quant_auto"
QTY = 200


def _entry_price(bars, secid, asof):
    try:
        snaps = bars.snaps(secid)
    except Exception:
        return None
    for b in snaps:
        if (b.get("date") or "") >= asof:
            c = b.get("close")
            try:
                return float(c)
            except (TypeError, ValueError):
                return None
    return None


def build_entries(dry=False):
    if not os.path.isfile(LAST):
        print("无 _last_publish.json（远程推送尚未运行），跳过")
        return None
    data = json.load(open(LAST, encoding="utf-8"))
    asof = data.get("asof") or ""
    bars = _Bars()
    entries = []
    seen = set()
    groups = data.get("groups") or {}
    prepared = data.get("prepared") or []

    def add(it, period):
        sid = it.get("secid") or ""
        if not sid or sid in seen:
            return
        code = sid[2:] if sid.startswith(("sh", "sz")) else sid
        price = _entry_price(bars, sid, asof)
        if not price:
            return
        seen.add(sid)
        entries.append({
            "account": ACCT, "code": code, "name": it.get("name") or code,
            "qty": QTY, "avg": round(price, 3), "period": period,
            # 2026-11-11：记录真实建仓日，供 _hold_age 闸门区分 T+0 新仓与老仓
            "buy_date": asof,
            "note": "远程精选@" + asof,
        })

    for gname, items in groups.items():
        for it in items:
            add(it, gname)
    for it in prepared:
        add(it, it.get("period") or "预备队")
    return entries


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只预览不写 _holdings.json")
    args = ap.parse_args()

    entries = build_entries(args.dry)
    if entries is None:
        return
    print("远程精选解析到 %d 只（asof=%s）" % (len(entries),
          json.load(open(LAST, encoding="utf-8")).get("asof")))
    for e in entries[:12]:
        print("  · %s %s %.2f" % (e["name"], e["code"], e["avg"]))
    if len(entries) > 12:
        print("  … 其余 %d 只" % (len(entries) - 12))

    if args.dry:
        print("[dry] 未写入 _holdings.json")
        return
    hs = json.load(open(HOLDINGS, encoding="utf-8")) if os.path.isfile(HOLDINGS) else []
    others = [h for h in hs if (h.get("account") or "") != ACCT]
    # ⚠ 同码续持不能把 buy_date 重置成今天，否则老仓永远被判 T+0、闸门永久生效。
    old_by = {(h.get("account") or "", str(h.get("code") or "")[-6:]): h
              for h in hs if isinstance(h, dict)}
    carried = 0
    for e in entries:
        old = old_by.get((ACCT, str(e["code"])[-6:])) or {}
        if old.get("buy_date"):
            e["buy_date"] = old["buy_date"]
            carried += 1
    merged = others + entries
    json.dump(merged, open(HOLDINGS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("pc精选(quant_auto) 写入 %d 只（沿用原买入日 %d 只）；_holdings.json 总计 %d 条"
          % (len(entries), carried, len(merged)))


if __name__ == "__main__":
    main()
