# -*- coding: utf-8 -*-
"""全市场 ETF 池（每日更新一次，供 APK「雷达 → ETF」搜索与 PC 侧参考）。

背景（2026-12-30 用户需求）：APK 雷达 ETF 页原来只读 `etf_holdings.json` 的 47 只
预设基金，搜 "588" 只出 3 只、搜 "588080" 完全查不到。本模块抓全市场 ETF 清单
（新浪 `Market_Center.getHQNodeData node=etf_hq_fund`，实测 1767 只），落盘：

  · `data/etf_universe.json`                       PC 事实源
  · `app/src/main/assets/data/etf_universe.json`   APK 内置兜底（新 APK 秒出）
  · `push_bundle.build()` 的 `items["etf_universe"]` 每日随主包下发 APK filesDir 覆盖

用法：
  python smalltools/market/etf_universe.py             # 当日未更新才抓（每日一次）
  python smalltools/market/etf_universe.py --force     # 强制重抓
  python smalltools/market/etf_universe.py --check     # 只看本地池状态
"""
from __future__ import print_function

import argparse
import datetime
import json
import os
import sys

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "etf_universe.json")
ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data", "etf_universe.json")

SINA_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}

# 东财 clist 备用（本机偶发 RemoteDisconnected）
EM_URL = "https://push2delay.eastmoney.com/api/qt/clist/get"
EM_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}


def _atom(path, doc):
    tmp = path + ".tmp"
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _f(v, default=0.0):
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return default


def fetch_sina():
    """分页抓新浪全市场 ETF（每页 100，直到不足一页）。"""
    rows = []
    seen = set()
    for page in range(1, 30):
        params = {"page": page, "num": 100, "sort": "symbol", "asc": 1, "node": "etf_hq_fund"}
        r = requests.get(SINA_URL, params=params, headers=HEADERS, timeout=12)
        r.raise_for_status()
        arr = r.json()
        if not arr:
            break
        for it in arr:
            code = str(it.get("code") or "").strip()
            if len(code) != 6 or not code.isdigit() or code in seen:
                continue
            seen.add(code)
            sym = str(it.get("symbol") or "")
            if not sym:
                sym = ("sh" if code[0] in "569" else "sz") + code
            rows.append({
                "code": code,
                "symbol": sym,
                "name": str(it.get("name") or "").strip(),
                "price": _f(it.get("trade")),
                "pct": _f(it.get("changepercent")),
                "amount_yi": round(_f(it.get("amount")) / 1e8, 3),
            })
        if len(arr) < 100:
            break
    return rows


def fetch_eastmoney():
    """备用：东财 ETF 分类 clist。"""
    params = {
        "pn": 1, "pz": 3000, "po": 1, "np": 1,
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": 2, "invt": 2, "fid": "f6",
        "fs": "b:MK0021+b:MK0022+b:MK0023",
        "fields": "f12,f13,f14,f2,f3,f6",
    }
    r = requests.get(EM_URL, params=params, headers=EM_HEADERS, timeout=12)
    r.raise_for_status()
    diff = ((r.json().get("data") or {}).get("diff") or [])
    out = []
    for it in diff:
        code = str(it.get("f12") or "").strip()
        if len(code) != 6 or not code.isdigit():
            continue
        mkt = str(it.get("f13") or ("1" if code[0] in "569" else "0"))
        out.append({
            "code": code,
            "symbol": ("sh" if mkt == "1" else "sz") + code,
            "name": str(it.get("f14") or "").strip(),
            "price": _f(it.get("f2")),
            "pct": _f(it.get("f3")),
            "amount_yi": round(_f(it.get("f6")) / 1e8, 3),
        })
    return out


def fetch():
    """新浪优先，失败回落东财；按代码排序去重。"""
    err = None
    for fn in (fetch_sina, fetch_eastmoney):
        try:
            rows = fn()
            if len(rows) >= 500:
                rows.sort(key=lambda x: x["code"])
                return rows, fn.__name__
        except Exception as e:  # noqa: BLE001
            err = "%s: %s" % (fn.__name__, str(e)[:100])
    raise RuntimeError("全市场 ETF 抓取失败（%s）" % (err or "无有效行"))


def load():
    try:
        return json.load(open(OUT, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def compact(doc):
    """推送包精简格式：[[code, name, price, pct], ...]，约 55KB。"""
    return [[r["code"], r["name"], r.get("price") or 0, r.get("pct") or 0]
            for r in (doc.get("rows") or [])]


def refresh(force=False, sync_asset=True, quiet=False):
    """当日未更新则直接返回本地池（每日一次）；更新后同步 APK assets 兜底。"""
    today = datetime.date.today().isoformat()
    old = load()
    if not force and old.get("asof") == today and len(old.get("rows") or []) >= 500:
        if not quiet:
            print("[etf_universe] 今日已更新：%s · %d 只（跳过）" % (today, len(old["rows"])))
        return old
    rows, src = fetch()
    doc = {
        "asof": today,
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": src,
        "count": len(rows),
        "rows": rows,
    }
    _atom(OUT, doc)
    if sync_asset:
        try:
            _atom(ASSET, doc)
        except Exception as e:  # noqa: BLE001
            print("[etf_universe] assets 同步跳过: %s" % e)
    if not quiet:
        has = [r for r in rows if r["code"] == "588080"]
        print("[etf_universe] 已更新 %s：%d 只（源 %s）｜588080=%s"
              % (today, len(rows), src, has[0]["name"] if has else "缺失"))
    return doc


def refresh_if_stale(quiet=True):
    """供 push_bundle.build() 每日调用；同日仅读盘不联网，异常不阻塞推送。"""
    try:
        return refresh(force=False, quiet=quiet)
    except Exception as e:  # noqa: BLE001
        if not quiet:
            print("[etf_universe] 更新失败: %s" % e)
        return load()


def main():
    ap = argparse.ArgumentParser(description="全市场 ETF 池（每日更新一次）")
    ap.add_argument("--force", action="store_true", help="强制重抓（忽略当日 asof）")
    ap.add_argument("--check", action="store_true", help="只输出本地池状态")
    ap.add_argument("--no-asset", action="store_true", help="不同步 APK assets")
    a = ap.parse_args()
    if a.check:
        d = load()
        rows = d.get("rows") or []
        print("asof=%s source=%s count=%d 588080=%s" % (
            d.get("asof") or "—", d.get("source") or "—", len(rows),
            next((r["name"] for r in rows if r.get("code") == "588080"), "缺失")))
        return 0
    refresh(force=a.force, sync_asset=not a.no_asset)
    return 0


if __name__ == "__main__":
    sys.exit(main())
