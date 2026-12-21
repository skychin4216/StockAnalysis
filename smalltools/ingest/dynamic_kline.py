# -*- coding: utf-8 -*-
"""短线专用 K 线宇宙：独立库 + 运行时按需拉取（2026-11-11）。

背景：主库 `data/kline_store.json` 是 714 只全样本宇宙，回测 / 中长线 / APK 种子都依赖它。
把 2617 只股池直接塞进主库会让 pickle 缓存、COS 同步与每轮扫描量整体膨胀（用户质疑点）。
故短线单独一个 `data/kline_store_short.json`：

  · 离线批量建库（默认近 5 天热门）：
      python smalltools/ingest/expand_kstore.py --store data/kline_store_short.json --days 5
  · 运行时按需：选股时遇到候选票缺 K 线 → 动态拉取并落独立库（下次直接命中）
  · 只喂给短线链，中 / 长线仍用主库 → 主库体积与行为零变化

「动态」的含义：`dynamic_codes()` 走 `_hot_universe.hot_codes(近N天)`，按日期滚动
读当日竞价龙头 / 龙头历史台账 / 盘前情报 picks / 选股台账，只覆盖"今天或近几天
被资金拉起来的票"（1天≈56只、5天≈105只），而不是静态 midcap 2617 市值池。
可用环境变量 SHORT_HOT_DAYS 调天数，或调用方传 `wanted` 注入额外热点。
缺 K 线就拉，拉到就用；kstore 没有不再等于不选。

安全约束（外网被墙 / 反爬时绝不拖慢选股）：
  · 单票单次请求、3s 超时、不重试；每轮最多 max_codes 只 + 总预算 budget_sec 秒
  · 失败按 code 冷却 ttl_h 小时（data/dynamic_kline_failed.json），避免每轮重复卡网络
  · 名称命中 ST / 退 / 北交 直接丢弃；独立库写入前同样过滤（动态清理垃圾票）
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)
import re
import time

import requests

_HERE = TOOLS
_ROOT = os.path.normpath(os.path.join(_HERE, ".."))
SHORT_STORE = os.path.join(_ROOT, "data", "kline_store_short.json")
CANDIDATE = os.path.join(_ROOT, "data", "picks", "candidate_universe.json")
FAILED_STATE = os.path.join(_ROOT, "data", "dynamic_kline_failed.json")

PROX = {"http": None, "https": None}
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
       "Referer": "https://finance.qq.com/"}
A_RE = re.compile(r"^(sh|sz)\d{6}$")
JUNK = ("ST", "退", "北交")
_PROXY_K = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get"
_QT = "https://qt.gtimg.cn/q="


def load_short_store():
    """独立短线库（不存在视为空库，绝不因此报错）。"""
    try:
        with open(SHORT_STORE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def save_short_store(store):
    tmp = SHORT_STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, SHORT_STORE)


def _load_failed():
    try:
        with open(FAILED_STATE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_failed(state):
    try:
        tmp = FAILED_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, FAILED_STATE)
    except Exception:
        pass


def secid_of(bare):
    return ("sh" if bare.startswith("6") else "sz") + bare


HOT_POOL = os.path.join(_ROOT, "data", "picks", "hot_sector_pool.json")


def dynamic_codes(days=None):
    """运行时候选池 = **累积股票池里的近 N 天热门**（默认 5 天，SHORT_HOT_DAYS 可调）。

    2026-11-11 用户口径：
      · 新建累积池 `data/picks/hot_stock_pool.json`，只从 龙头/行业/概念 三源新增、永不删除；
      · 短线只用该池里近 N 天的热门（按 last_seen），全池不参与扫描；
      · **中线 / 长线仍用 kline_store + 基金**，本函数只被短线链调用。
    单一事实源 = `_hot_stock_pool.recent(days)`；池为空时自动 sync 一次。
    兜底：新装环境三源皆空时回落到 candidate_universe 的静态成分。
    """
    d = int(days or os.environ.get("SHORT_HOT_DAYS", "5"))
    try:
        from screen import hot_stock_pool as P 
        codes = P.recent(d)
        if codes:
            return codes
    except Exception:
        pass
    out = []
    try:
        with open(CANDIDATE, encoding="utf-8") as f:
            cu = json.load(f) or {}
    except Exception:
        cu = {}
    for blk in cu.get("leaders") or []:
        for c in blk.get("codes") or []:
            if A_RE.match(c):
                out.append(c)
    for stocks in (cu.get("etf_top10") or {}).values():
        for c in stocks:
            sc = secid_of(c)
            if A_RE.match(sc):
                out.append(sc)
    return list(dict.fromkeys(out))


def fetch_names(codes):
    """腾讯实时接口批量取名称（1 次请求，2s 超时）。"""
    out = {}
    if not codes:
        return out
    try:
        r = requests.get(_QT + ",".join(codes), timeout=2, headers=HDR, proxies=PROX)
        r.encoding = "gbk"
        for m in re.finditer(r"v_(\w+)=([^,\n]+)", r.text):
            f = m.group(2).strip(chr(34)).split("~")
            if len(f) > 1:
                out[m.group(1)] = f[1]
    except Exception:
        pass
    return out


def fetch_light(code, end):
    """轻量拉 K 线：单源单次、3s 超时、不重试。返回 snaps 或 None。"""
    endpoints = (
        (_PROXY_K, {"param": "%s,day,,,640,qfq" % code}),
        # 2026-12-21：proxy 域名偶发 501/超时 → 回落主站 fqkline（此前实测可用）
        ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
         {"param": "%s,day,,,640,qfq" % code}),
    )
    for url, params in endpoints:
        try:
            r = requests.get(url, params=params, timeout=4, headers=HDR, proxies=PROX)
            if r.status_code != 200:
                continue
            node = (r.json().get("data") or {}).get(code) or {}
            rows = node.get("qfqday") or node.get("day") or []
            if not rows:
                continue
            snaps = []
            for p in rows:
                snaps.append({"date": p[0], "open": float(p[1]), "close": float(p[2]),
                              "high": float(p[3]), "low": float(p[4]), "volume": float(p[5])})
            if snaps:
                return snaps
        except Exception:
            continue
    return None


def hot_holdings_codes():
    """2026-12-21 用户规则3：持仓 / 观察池 / 热门池 / 自选 永远纳入日线宇宙。"""
    out = []

    def add(c):
        try:
            sc = str(c or "").strip().lower()
            if "." in sc:
                a, b = sc.split(".", 1)
                if a.isdigit() and len(a) == 6 and b in ("sh", "sz", "bj"):
                    sc = b + a
            if not sc[:2] in ("sh", "sz", "bj"):
                sc = secid_of(sc[-6:]) if len(sc) >= 6 else ""
            if A_RE.match(sc) and sc not in out:
                out.append(sc)
        except Exception:
            pass

    for p in (os.path.join(_ROOT, "data", "holdings.json"),
              os.path.join(_ROOT, "data", "picks", "watchlist.json")):
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            rows = doc if isinstance(doc, list) else (doc.get("stocks") or list(doc.values()))
            for r in rows:
                if isinstance(r, dict):
                    add(r.get("secid") or r.get("code") or r.get("stock_code"))
                elif isinstance(r, str):
                    add(r)
        except Exception:
            pass
    try:
        hp = os.path.join(_ROOT, "data", "picks", "hot_stock_pool.json")
        with open(hp, encoding="utf-8") as f:
            doc = json.load(f) or {}
        for c in (doc.get("stocks") or {}):
            add(c)
    except Exception:
        pass
    try:
        for c in dynamic_codes():
            add(c)
    except Exception:
        pass
    return out


def ensure_codes(codes, end=None, budget_sec=12.0):
    """确保指定代码在主库之外也有日线：缺的拉腾讯并写入短线独立库（幂等）。"""
    stat = {"want": len(codes or []), "fetched": 0, "failed": 0, "have": 0}
    short = load_short_store()
    from kline import kline_store as _KS
    try:
        main = _KS.load_store_for([c for c in (codes or []) if A_RE.match(str(c))], bars=1)
    except Exception:
        main = {}
    missing = []
    for c in codes or []:
        if not A_RE.match(str(c)):
            continue
        if c in main or len((short.get(c) or {}).get("snaps") or []) >= 20:
            stat["have"] += 1
            continue
        missing.append(c)
    if not missing:
        return stat
    names = fetch_names(missing[:40])
    end = end or time.strftime("%Y%m%d")
    t0 = time.monotonic()
    dirty = False
    for c in missing:
        if time.monotonic() - t0 > budget_sec:
            break
        nm = names.get(c, c)
        if any(x in nm for x in JUNK):
            continue
        sn = fetch_light(c, end)
        if not sn:
            stat["failed"] += 1
            continue
        short[c] = {"name": nm, "industry": "", "snaps": sn, "src": "dynamic"}
        stat["fetched"] += 1
        dirty = True
    if dirty:
        save_short_store(short)
    return stat


def prepare(main_cache, wanted=None, period="short", end=None,
            max_codes=10, budget_sec=8, ttl_h=24):
    """构造本轮选股用 cache：主库 ∪ 独立短线库 ∪ 运行时按需拉取。

    Args:
        main_cache: 主库 714 只（不会被修改，返回浅拷贝）
        wanted: 额外候选 codes（运行时热点，如涨停池/板块龙头）；None=用 dynamic_codes()
        period: 仅 "short" 生效，中/长线原样返回主库
        max_codes / budget_sec: 单轮拉取上限，防止外网异常时拖慢守护
        ttl_h: 失败冷却小时数

    Returns:
        (cache, stat) —— stat 记录 merged / fetched / failed / cooled / junk 便于日志
    """
    stat = {"merged": 0, "tried": 0, "fetched": 0, "failed": 0,
            "cooled": 0, "junk": 0, "budget_hit": 0}
    if period != "short":
        return main_cache, stat

    cache = dict(main_cache)
    short = load_short_store()
    for code, ent in short.items():
        if code not in cache and not any(x in (ent.get("name") or "") for x in JUNK):
            cache[code] = ent
            stat["merged"] += 1

    codes = list(wanted) if wanted is not None else dynamic_codes()
    missing = [c for c in codes if A_RE.match(c) and
               (c not in cache or len((cache[c] or {}).get("snaps") or []) < 20)]
    if not missing:
        return cache, stat

    now = time.time()
    failed = _load_failed()
    expired = [c for c, ts in failed.items() if now - float(ts) > ttl_h * 3600]
    for c in expired:
        failed.pop(c, None)
    # 冷却过滤前置：保证 names 预取集合与循环实际拉取集合完全一致
    # （否则跳过冷却票后继续往后取，后排票会拿不到 name → ST 判断失效）
    pending = [c for c in missing if c not in failed]
    stat["cooled"] = len(missing) - len(pending)
    names = fetch_names(pending[:max_codes])
    t0 = time.monotonic()
    end = end or time.strftime("%Y%m%d")
    dirty = False
    changed_failed = bool(expired)

    for code in pending:
        if stat["tried"] >= max_codes or time.monotonic() - t0 > budget_sec:
            stat["budget_hit"] = 1
            break
        name = names.get(code, code)
        if any(x in name for x in JUNK):
            stat["junk"] += 1
            failed[code] = now
            changed_failed = True
            continue
        stat["tried"] += 1
        snaps = fetch_light(code, end)
        if not snaps:
            stat["failed"] += 1
            failed[code] = now
            changed_failed = True
            continue
        ent = {"name": name, "industry": "", "snaps": snaps, "src": "dynamic"}
        short[code] = ent
        cache[code] = ent
        stat["fetched"] += 1
        dirty = True

    if dirty:
        save_short_store(short)
    if changed_failed:
        _save_failed(failed)
    return cache, stat
