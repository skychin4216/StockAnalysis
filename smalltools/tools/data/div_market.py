# -*- coding: utf-8 -*-
"""全市场分红 / 股权融资明细抓取（2026-11-29，长线价值链的单一事实源）。

背景：`div_fin_ratio.py` 只覆盖 `_dividend_watch.POOL_GROUPS` 手工 94 只，
长线闸门在 B 相 268 只候选里实际只筛出 1 只 —— 宇宙太窄，无法用于生产。
本模块把口径扩到**全市场**：

  分红明细 RPT_SHAREBONUS_DET（57203 条，1991 至今）
      → 每条 [除权日, 每股税前派息, 当期总股本]，可按 asof 重放 TTM 股息率
  融资明细 RPTA_APP_IPOAPPLY(IPO) / RPT_SEO_DETAIL(定增) /
            RPT_IPO_ALLOTMENT(配股) / RPT_BOND_CB_LIST(可转债)
      → 每条 [日期, 募资额(亿元), 种类]

落盘（增量缓存，TTL 12h）：
  data/cache/_div_market_cache.json   {code: [[date, dps, shares], ...]}
  data/cache/_fin_market_cache.json   {code: [[date, amt_yi, kind], ...]}

用法：
  python data/div_market.py --refresh      # 联网抓（首次约 4 分钟，之后走缓存）
  python data/div_market.py --check        # 只看缓存现状
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import datetime as dt
import json
import os
import sys
import time
ROOT = _ROOT

DIV_CACHE = os.path.join(ROOT, "data", "cache", "_div_market_cache.json")
FIN_CACHE = os.path.join(ROOT, "data", "cache", "_fin_market_cache.json")
# 带送转比例的分红明细（复权因子重建用，见 _adj_price.py）
XDG_CACHE = os.path.join(ROOT, "data", "cache", "_div_xdg_cache.json")
URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
PAGE = 500
TTL_HOURS = 12

DIV_REPORT = "RPT_SHAREBONUS_DET"
DIV_COLS = ("SECURITY_CODE,SECURITY_NAME_ABBR,EX_DIVIDEND_DATE,REPORT_DATE,"
            "PRETAX_BONUS_RMB,TOTAL_SHARES,BONUS_RATIO,BONUS_IT_RATIO,"
            "IMPL_PLAN_PROFILE")
# 排序固定 → 分页稳定（否则重试时可能漏页/重页）。
# ⚠ 东财要求 sortColumns 的列数与 sortTypes 的个数一致，否则报 9501。
DIV_SORT = ("EX_DIVIDEND_DATE,SECURITY_CODE", "-1,-1")
FIN_REPORTS = (
    ("RPTA_APP_IPOAPPLY", "IPO", "SECURITY_CODE,LISTING_DATE,DEC_SUMFINA,TOTAL_RAISE_FUNDS,"
                                  "ISSUE_NUM,ISSUE_PRICE,NETSUMFINA"),
    ("RPT_SEO_DETAIL", "SEO", "SECURITY_CODE,ISSUE_DATE,TOTAL_RAISE_FUNDS,ISSUE_NUM,"
                               "ISSUE_PRICE"),
    ("RPT_IPO_ALLOTMENT", "ALLOT", "SECURITY_CODE,EQUITY_RECORD_DATE,LISTING_DATE,"
                                    "TOTAL_RAISE_FUNDS,ISSUE_NUM,ISSUE_PRICE"),
    ("RPT_BOND_CB_LIST", "CB", "SECURITY_CODE,CONVERT_STOCK_CODE,BOND_START_DATE,"
                               "ACTUAL_ISSUE_SCALE"),
)


def _num(v):
    try:
        f = float(v)
        return f if f == f and abs(f) != float("inf") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _date(v):
    return str(v or "")[:10]


def _fetch_pages(report, columns, pages_cap=200, retry=4, retry_wait=3.0, sort=None):
    """分页抓整张报表，返回 rows 列表。

    2026-11-29 修：原来任一页失败就 `break` 直接收工，导致 RPT_SHAREBONUS_DET
    在第 46 页网络抖动时只拿到前 23000 行（送转口径仅覆盖 2975/5424 只），
    复权还原因子缺失 → 高分红股真实价还原失真。
    现在单页失败按指数退避重试 `retry` 次；仍失败才放弃该页并继续下一页
    （宁可少数据也不能整表截断），最终返回 rows + 失败页列表。
    """
    import requests
    rows = []
    failed_pages = []
    page = 1
    while page <= pages_cap:
        params = {"reportName": report, "columns": columns, "pageNumber": page,
                  "pageSize": PAGE, "source": "WEB", "client": "WEB"}
        if sort:
            params["sortColumns"] = sort[0]
            params["sortTypes"] = sort[1]
        batch = None
        pages = 0
        for attempt in range(retry):
            try:
                r = requests.get(URL, params=params, headers=HEADERS, timeout=30)
                r.raise_for_status()
                d = r.json()
            except Exception as e:  # noqa: BLE001
                print("  %-22s 第%d页失败(第%d次重试): %s"
                      % (report, page, attempt + 1, str(e)[:100]), flush=True)
                time.sleep(retry_wait * (attempt + 1))
                continue
            res = d.get("result") or {}
            batch = res.get("data") or []
            pages = int(res.get("pages") or 0)
            break
        if batch is None:
            failed_pages.append(page)
            page += 1
            continue
        rows.extend(batch)
        if not batch or page >= pages:
            break
        page += 1
    if failed_pages:
        print("  %-22s 失败页 %d 个: %s" % (report, len(failed_pages), failed_pages), flush=True)
    return rows


def _div_records(rows):
    """{code: [[date, dps_per_share, shares], ...]}"""
    out = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")[-6:]
        if len(code) != 6:
            continue
        dps = _num(r.get("PRETAX_BONUS_RMB")) / 10.0   # 每10股 → 每股
        if dps <= 0:
            continue
        shares = _num(r.get("TOTAL_SHARES"))
        d = _date(r.get("EX_DIVIDEND_DATE")) or _date(r.get("REPORT_DATE"))
        if not d:
            continue
        out.setdefault(code, []).append([d, round(dps, 6), shares])
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


def _xdg_records(rows):
    """{code: [[date, dps_per_share, bonus_ratio], ...]}（含送转比例）。

    送转比例来自 BONUS_RATIO（每10股送转股数），复权因子重建必需
    （见 smalltools/_adj_price.py）。
    """
    out = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")[-6:]
        if len(code) != 6:
            continue
        d = _date(r.get("EX_DIVIDEND_DATE")) or _date(r.get("REPORT_DATE"))
        if not d:
            continue
        dps = _num(r.get("PRETAX_BONUS_RMB")) / 10.0
        ratio = _num(r.get("BONUS_RATIO")) or _num(r.get("BONUS_IT_RATIO"))
        if dps <= 0 and ratio <= 0:
            continue
        out.setdefault(code, []).append([d, round(dps, 6), round(ratio, 4)])
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


def _fin_records():
    """{code: [[date, amt_yi, kind], ...]}"""
    out = {}
    for report, kind, cols in FIN_REPORTS:
        rows = _fetch_pages(report, cols)
        n = 0
        for r in rows:
            code = str(r.get("SECURITY_CODE") or "")[-6:]
            if kind == "CB":
                code = str(r.get("CONVERT_STOCK_CODE") or "")[-6:]
            if len(code) != 6:
                continue
            amt = 0.0
            if kind == "IPO":
                amt = _num(r.get("DEC_SUMFINA")) or _num(r.get("TOTAL_RAISE_FUNDS"))
                if amt <= 0:
                    # ISSUE_NUM(万股) × ISSUE_PRICE(元) = 万元 → 亿元
                    amt = _num(r.get("ISSUE_NUM")) * _num(r.get("ISSUE_PRICE")) / 1e4
                d = _date(r.get("LISTING_DATE"))
            elif kind == "SEO":
                amt = _num(r.get("TOTAL_RAISE_FUNDS"))
                if amt <= 0:
                    amt = _num(r.get("ISSUE_NUM")) * _num(r.get("ISSUE_PRICE")) / 1e4
                d = _date(r.get("ISSUE_DATE"))
            elif kind == "ALLOT":
                amt = _num(r.get("TOTAL_RAISE_FUNDS"))
                if amt <= 0:
                    amt = _num(r.get("ISSUE_NUM")) * _num(r.get("ISSUE_PRICE")) / 1e4
                d = _date(r.get("EQUITY_RECORD_DATE")) or _date(r.get("LISTING_DATE"))
            else:  # CB
                amt = _num(r.get("ACTUAL_ISSUE_SCALE"))
                d = _date(r.get("BOND_START_DATE"))
            if amt <= 0 or not d:
                continue
            out.setdefault(code, []).append([d, round(amt, 4), kind])
            n += 1
        print("  %-22s %d 行 → 记录 %d 条" % (report, len(rows), n), flush=True)
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


def _load(path, ttl_hours=TTL_HOURS):
    """读缓存。ttl_hours=None → 忽略过期直接读；ttl_hours<=0 → 强制判过期。"""
    if not os.path.exists(path):
        return None
    try:
        d = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if ttl_hours is None:
        return d.get("data") or {}
    ts = _num(d.get("_ts"))
    if ts and (time.time() - ts) < ttl_hours * 3600:
        return d.get("data") or {}
    return None


def _save(path, data):
    json.dump({"_ts": time.time(), "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "data": data}, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    print("  已写 %s（%d 只）" % (path, len(data)), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="联网抓（缓存过期自动抓）")
    ap.add_argument("--check", action="store_true", help="只打印缓存现状")
    ap.add_argument("--force", action="store_true", help="忽略 TTL 强制重抓")
    a = ap.parse_args()

    if a.check:
        for p in (DIV_CACHE, FIN_CACHE):
            if not os.path.exists(p):
                print("%s 不存在" % p)
                continue
            d = json.load(open(p, encoding="utf-8"))
            data = d.get("data") or {}
            print("%s：%d 只，%d 条记录，抓取于 %s"
                  % (os.path.basename(p), len(data),
                     sum(len(v) for v in data.values()), d.get("ts")))
        return

    t0 = time.time()
    div = None if a.force else _load(DIV_CACHE)
    if div is None:
        print("抓分红明细 %s …" % DIV_REPORT, flush=True)
        rows = _fetch_pages(DIV_REPORT, DIV_COLS, sort=DIV_SORT)
        div = _div_records(rows)
        print("  %d 行 → %d 只 / %d 条" % (len(rows), len(div),
                                           sum(len(v) for v in div.values())), flush=True)
        _save(DIV_CACHE, div)
        xdg = _xdg_records(rows)
        _save(XDG_CACHE, xdg)
    else:
        print("分红缓存命中 %d 只" % len(div), flush=True)
        # 送转缓存必须**每次重抓**：它是复权还原的唯一输入，且历史上可能因分页失败而残缺。
        # 判「残缺」= 覆盖只数明显少于分红只数（分红口径要求 dps>0，送转口径更宽，
        # 正常应 >= 分红只数）；残缺则强制重抓，不看 TTL。
        xdg_old = _load(XDG_CACHE, ttl_hours=None) or {}
        if len(xdg_old) < len(div):
            print("  送转缓存残缺（%d < %d 只），重抓 …" % (len(xdg_old), len(div)), flush=True)
            rows = _fetch_pages(DIV_REPORT, DIV_COLS, sort=DIV_SORT)
            xdg_new = _xdg_records(rows)
            print("  送转覆盖 %d 只 / %d 条" % (len(xdg_new),
                                              sum(len(v) for v in xdg_new.values())), flush=True)
            _save(XDG_CACHE, xdg_new)
        else:
            print("  送转缓存完整 %d 只" % len(xdg_old), flush=True)

    fin = None if a.force else _load(FIN_CACHE)
    if fin is None:
        print("抓融资明细 …", flush=True)
        fin = _fin_records()
        _save(FIN_CACHE, fin)
    else:
        print("融资缓存命中 %d 只" % len(fin), flush=True)

    print("完成 %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
