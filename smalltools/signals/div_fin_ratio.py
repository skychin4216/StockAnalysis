# -*- coding: utf-8 -*-
"""历史「分红融资比 = 累计现金分红 / 累计股权融资」>1 硬门槛（2026-11-29）。

单一事实源：PC 从东财 datacenter 抓四类报表，算好后落 `data/_div_fin_ratio.json`；
APK 只消费 push_latest 的顶层 `div_fin_ratio` 段（约 5KB），不独立联网。

口径：
  分子 = Σ 每10股税前派息/10 × 当期总股本（RPT_SHAREBONUS_DET.TOTAL_SHARES）
  分母 = IPO 募资 + 定增/公开增发 + 配股 + 可转债发行额（**不含银行借款/公司债**）
  窗口 = 上市以来（asof 之前），缺失任一必需项 → status=unknown → 长线链 fail-closed 剔除。

用法：
  python smalltools/signals/div_fin_ratio.py --refresh        # 联网重抓（约 1~2 分钟）
  python smalltools/signals/div_fin_ratio.py --check          # 只打印现状
  python smalltools/signals/div_fin_ratio.py --refresh --codes 601088,600036
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUT = os.path.join(ROOT, "data", "_div_fin_ratio.json")
URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
PAGE = 500
REPORTS = ("RPT_SHAREBONUS_DET", "RPTA_APP_IPOAPPLY", "RPT_SEO_DETAIL",
           "RPT_IPO_ALLOTMENT", "RPT_BOND_CB_LIST")


def _num(v):
    try:
        f = float(v)
        return f if f == f and abs(f) != float("inf") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _date(v):
    return str(v or "")[:10]


def target_codes(extra=None):
    """高息池 94 只 + 已有高息扫描行 + 显式指定。"""
    out = set()
    try:
        from dividend import dividend_watch as DW 
        for names in DW.POOL_GROUPS.values():
            out.update(x[-6:] for x in str(names).split() if len(str(x)) >= 6)
    except Exception:
        pass
    for fp in ("data/_dividend_watch.json", "data/_dividend_selection.json"):
        p = os.path.join(ROOT, fp)
        if not os.path.exists(p):
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
            for r in (d.get("rows") or d.get("picks") or []):
                c = str(r.get("code") or "")[-6:]
                if len(c) == 6:
                    out.add(c)
        except Exception:
            pass
    for c in (extra or "").split(","):
        c = c.strip()[-6:]
        if len(c) == 6:
            out.add(c)
    return sorted(out)


def fetch_all(report):
    """分页抓整张报表（columns=ALL），返回 rows。"""
    import requests
    rows = []
    page = 1
    while True:
        params = {"reportName": report, "columns": "ALL", "pageNumber": page,
                  "pageSize": PAGE, "source": "WEB", "client": "WEB"}
        r = requests.get(URL, params=params, headers=HEADERS, timeout=25)
        r.raise_for_status()
        d = r.json()
        res = d.get("result") or {}
        batch = res.get("data") or []
        rows.extend(batch)
        pages = int(res.get("pages") or 0)
        if not batch or page >= pages or page >= 200:
            break
        page += 1
    return rows


def _records(rows, codes):
    """{bare6: {'div':[(date,yuan)], 'fin':[(date,yuan,kind)]}}"""
    out = {c: {"div": [], "fin": [], "div_unknown": 0} for c in codes}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")[-6:]
        if code not in out:
            continue
        rep = r.get("_report")
        if rep == "RPT_SHAREBONUS_DET":
            shares = _num(r.get("TOTAL_SHARES"))
            dps10 = _num(r.get("PRETAX_BONUS_RMB"))
            if shares <= 0 or dps10 <= 0:
                out[code]["div_unknown"] += 1
                continue
            out[code]["div"].append((_date(r.get("EX_DIVIDEND_DATE") or r.get("REPORT_DATE")),
                                     dps10 / 10.0 * shares))
        elif rep == "RPTA_APP_IPOAPPLY":
            amt = _num(r.get("DEC_SUMFINA")) * 1e8
            if amt <= 0:
                amt = _num(r.get("ISSUE_NUM")) * _num(r.get("ISSUE_PRICE")) * 1e4  # 万股×元=万元
            if amt <= 0:
                raw = _num(r.get("TOTAL_RAISE_FUNDS"))
                amt = raw if raw < 1e9 else raw / 1e8  # 元 or 亿元
            if amt > 0:
                out[code]["fin"].append((_date(r.get("LISTING_DATE") or r.get("ONLINE_ISSUE_DATE")),
                                         amt, "IPO"))
        elif rep == "RPT_SEO_DETAIL":
            amt = _num(r.get("TOTAL_RAISE_FUNDS"))
            if amt <= 0:
                amt = _num(r.get("ISSUE_NUM")) * _num(r.get("ISSUE_PRICE"))
            if amt > 0:
                out[code]["fin"].append((_date(r.get("ISSUE_DATE")), amt, "SEO"))
        elif rep == "RPT_IPO_ALLOTMENT":
            amt = _num(r.get("TOTAL_RAISE_FUNDS"))
            if amt <= 0:
                amt = _num(r.get("ISSUE_NUM")) * _num(r.get("ISSUE_PRICE"))
            if amt > 0:
                out[code]["fin"].append((_date(r.get("EQUITY_RECORD_DATE") or r.get("LISTING_DATE")),
                                         amt, "ALLOT"))
        elif rep == "RPT_BOND_CB_LIST":
            u = str(r.get("CONVERT_STOCK_CODE") or "")[-6:]
            if u not in out:
                continue
            amt = _num(r.get("ACTUAL_ISSUE_SCALE")) * 1e8  # 亿元
            if amt > 0:
                out[u]["fin"].append((_date(r.get("BOND_START_DATE")), amt, "CB"))
    return out


def summarize(recs, asof=None):
    asof = asof or dt.date.today().isoformat()
    items = {}
    for code, v in recs.items():
        dv = [(d, a) for d, a in v["div"] if not asof or (d and d <= asof)]
        fn = [(d, a, k) for d, a, k in v["fin"] if not asof or (d and d <= asof)]
        dc = sum(a for _d, a in dv)
        fc = sum(a for _d, a, _k in fn)
        kinds = sorted({k for _d, _a, k in fn})
        # 失败关闭：没有分红或无融资记录（或分红记录有缺字段）都算 unknown
        status = "ok" if dc > 0 and fc > 0 and v["div_unknown"] == 0 else "unknown"
        ratio = round(dc / fc, 3) if fc > 0 else None
        if status == "ok" and ratio is not None and ratio <= 1.0:
            status = "fail"
        items[code] = {
            "r": ratio, "dc_yi": round(dc / 1e8, 3), "fc_yi": round(fc / 1e8, 3),
            "nd": len(dv), "nf": len(fn), "kinds": kinds, "s": status,
            "div_records": [[d, round(a / 1e8, 4)] for d, a in dv],
            "fin_records": [[d, round(a / 1e8, 4), k] for d, a, k in fn],
        }
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="联网重抓四类报表")
    ap.add_argument("--check", action="store_true", help="只打印现状")
    ap.add_argument("--codes", default="", help="追加关注的裸码（逗号分隔）")
    ap.add_argument("--asof", default=None, help="按该日期截断记录（回测用）")
    a = ap.parse_args()

    if a.check or not a.refresh:
        if not os.path.exists(OUT):
            print("尚无 %s，先跑 --refresh" % OUT)
            return
        d = json.load(open(OUT, encoding="utf-8"))
        items = d.get("items") or {}
        cnt = {}
        for v in items.values():
            cnt[v["s"]] = cnt.get(v["s"], 0) + 1
        print("asof=%s 阈值=%.1f 股票数=%d 状态=%s"
              % (d.get("asof"), d.get("threshold", 1.0), len(items), cnt))
        for c in sorted(items)[:12]:
            v = items[c]
            print("  %s r=%s dc=%s亿 fc=%s亿 %s %s"
                  % (c, v["r"], v["dc_yi"], v["fc_yi"], v["s"], ",".join(v["kinds"])))
        return

    codes = target_codes(a.codes)
    print("目标股票 %d 只，开始抓 %d 张报表 …" % (len(codes), len(REPORTS)), flush=True)
    allrows = []
    t0 = time.time()
    for rep in REPORTS:
        try:
            rows = fetch_all(rep)
            for r in rows:
                r["_report"] = rep
            allrows.extend(rows)
            print("  %-22s %d 行" % (rep, len(rows)), flush=True)
        except Exception as e:  # noqa: BLE001
            print("  %-22s 失败: %s" % (rep, str(e)[:120]), flush=True)
    recs = _records(allrows, codes)
    asof = a.asof or dt.date.today().isoformat()
    doc = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "历史分红融资比（>1 为长线必要条件）",
        "asof": asof,
        "window": "listing",
        "threshold": 1.0,
        "formula": "Σ(每10股税前分红/10×当期总股本) / Σ(IPO+定增+配股+可转债发行额)，单位元",
        "sources": list(REPORTS),
        "status_rule": "ok=数据齐且>1；fail=数据齐且<=1；unknown=缺项→长线 fail-closed 剔除",
        "cmd": "python smalltools/signals/div_fin_ratio.py --refresh",
        "items": summarize(recs, asof),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    st = {}
    for v in doc["items"].values():
        st[v["s"]] = st.get(v["s"], 0) + 1
    print("完成 %.0fs，落盘 %s，状态 %s" % (time.time() - t0, OUT, st), flush=True)
    for c in ("601088", "600036", "601398", "600900"):
        if c in doc["items"]:
            v = doc["items"][c]
            print("  %s r=%s dc=%s亿 fc=%s亿 %s" % (c, v["r"], v["dc_yi"], v["fc_yi"], v["s"]))


if __name__ == "__main__":
    main()
