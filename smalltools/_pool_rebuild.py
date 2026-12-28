# -*- coding: utf-8 -*-
"""重塑核心股票池：按东财行业分组，每行业取「热门前 N」沪深主板股票。

约束（用户口径）：
- 只保留沪深主板：沪 600/601/603/605，深 000/001/002/003
- 剔除创业板 300/301/302、科创板 688/689、北交所 8xx/4xx、B 股 900/200
- 剔除 ST/退市/停牌/低价/低流动性

热度：行业内按 成交额(f6) 降序，同时保底纳入行业内市值龙头(f20)。
输出：app/src/main/assets/core_stock_pool.json

用法：
  python smalltools/_pool_rebuild.py            # 预览统计，不写文件
  python smalltools/_pool_rebuild.py --write    # 写入 assets
"""
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "app", "src", "main", "assets", "core_stock_pool.json")

API = ("https://push2delay.eastmoney.com/api/qt/clist/get"
       "?po=1&np=1&fltt=2&invt=2&fid=f6&pz=100"
       "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
       "&fields=f12,f14,f2,f6,f9,f20,f23,f100")

TOP_PER_SECTOR = 3          # 每行业热门前 N
MIN_AMOUNT = 1.0e8          # 成交额 ≥ 1 亿
MIN_CAP = 5.0e9             # 总市值 ≥ 50 亿
MIN_PRICE = 2.0
MAX_TOTAL = 380           # 上限（124 行业 × 约 3 只 ≈ 361）


def is_main_board(code6: str) -> bool:
    """沪深主板（可交易，无需创业/科创权限）"""
    return (code6.startswith(("600", "601", "603", "605"))
            or code6.startswith(("000", "001", "002", "003")))


def prefix(code6: str) -> str:
    return ("sh" if code6.startswith("6") else "sz") + code6


def fetch_all():
    rows, page = [], 1
    while True:
        url = API + f"&pn={page}"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
        data = json.load(urllib.request.urlopen(req, timeout=20))["data"]
        if not data or not data.get("diff"):
            break
        diff = data["diff"]
        rows.extend(diff)
        total = data["total"]
        if len(rows) >= total or len(diff) < 100:
            break
        page += 1
        time.sleep(0.12)
    return rows


def main():
    rows = fetch_all()
    print(f"全A抓取 {len(rows)} 只")

    cand, dropped = [], {"非主板": 0, "ST/退": 0, "低价": 0, "低流动": 0, "小市值": 0, "无行业": 0}
    for r in rows:
        code, name = str(r.get("f12", "")), str(r.get("f14", ""))
        if len(code) != 6 or not code.isdigit():
            continue
        if not is_main_board(code):
            dropped["非主板"] += 1; continue
        if ("ST" in name.upper()) or ("退" in name):
            dropped["ST/退"] += 1; continue
        price, amount, cap = r.get("f2"), r.get("f6"), r.get("f20")
        price = price if isinstance(price, (int, float)) else 0
        amount = amount if isinstance(amount, (int, float)) else 0
        cap = cap if isinstance(cap, (int, float)) else 0
        if price < MIN_PRICE:
            dropped["低价"] += 1; continue
        if amount < MIN_AMOUNT:
            dropped["低流动"] += 1; continue
        if 0 < cap < MIN_CAP:
            dropped["小市值"] += 1; continue
        ind = str(r.get("f100") or "").strip()
        if not ind or ind == "-":
            dropped["无行业"] += 1; continue
        cand.append({"code": prefix(code), "name": name, "ind": ind,
                     "amount": amount, "cap": cap, "pe": r.get("f9"), "pb": r.get("f23")})

    print("过滤统计:", dropped, "候选", len(cand))

    by_ind = {}
    for c in cand:
        by_ind.setdefault(c["ind"], []).append(c)

    # ① 每行业热门前 2 + 市值龙头保底（保证 124 个行业全覆盖）
    picked, per_ind = [], {}
    for ind, lst in by_ind.items():
        lst.sort(key=lambda x: -x["amount"])
        take = lst[:TOP_PER_SECTOR]
        leader = max(lst, key=lambda x: x["cap"])
        if leader not in take:
            take.append(leader)
        per_ind[ind] = len(take)
        picked.extend(take)

    uniq = {}
    for c in picked:
        uniq.setdefault(c["code"], c)

    # ② 剩余名额按全市场成交额热度补足（单行业最多 3 只）
    room = MAX_TOTAL - len(uniq)
    if room > 0:
        rest = [c for c in cand if c["code"] not in uniq]
        rest.sort(key=lambda x: -x["amount"])
        for c in rest:
            if room <= 0:
                break
            if per_ind.get(c["ind"], 0) >= 3:
                continue
            uniq[c["code"]] = c
            per_ind[c["ind"]] = per_ind.get(c["ind"], 0) + 1
            room -= 1

    pool = sorted(uniq.keys(), key=lambda x: (x[2:5], x))

    print(f"行业数 {len(by_ind)}，选股 {len(pool)} 只")
    print("行业样本:", list(by_ind.keys())[:12])
    bad = [c for c in pool if not is_main_board(c[2:])]
    print("非主板残留:", bad)

    names = {c["code"]: c for c in uniq.values()}
    print("\n前 20 只：")
    for code in pool[:20]:
        c = names[code]
        print(f"  {code} {c['name']:<6} {c['ind']:<8} 额{c['amount']/1e8:6.1f}亿 市值{c['cap']/1e8:7.0f}亿")

    if "--write" in sys.argv:
        obj = {
            "description": ("CORE_STOCK_POOL - 沪深主板行业热门池（东财行业分组×成交额热度 + 市值龙头保底）。"
                            "已剔除创业板 300/301、科创板 688/689、北交所。"
                            f"共 {len(pool)} 只，覆盖 {len(by_ind)} 个行业。"
                            "重新生成：python smalltools/_pool_rebuild.py --write"),
            "stocks": pool,
        }
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        print(f"\n已写入 {OUT}")
    else:
        print("\n（预览模式，加 --write 写入）")


if __name__ == "__main__":
    main()
