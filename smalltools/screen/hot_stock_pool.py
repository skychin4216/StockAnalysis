# -*- coding: utf-8 -*-
"""累积股票池 hot_stock_pool.json（2026-11-11 新建，用户口径）。

规则（严格按用户要求）：
  1. **新建一个独立股票池** data/picks/hot_stock_pool.json，不从静态 midcap 2617 直接抄。
  2. **只从「龙头 / 行业 / 概念」三个源新增**，不删历史 → 池子会越来越大，
     这正是用户要的（保留"曾经热过"的票，可回溯）。
  3. **短线只用近 N 天热门**：池里每条带 first_seen / last_seen / hit_days，
     按 last_seen 过滤近 N 天；全池永不参与短线扫描。
  4. **中线 / 长线仍从 kline_store + 基金获取**，本模块完全不碰。
  5. **映射到 _small_pool.json**：热门代码拿到池里后，回查 small_pool 补
     industry / mv_total_yi / price / board（small_pool 只有元数据，**没有 K 线**），
     K 线再由 _dynamic_kline / _expand_kstore 按需拉取。

三个源的定义（只此三源）：
  · 龙头 = candidate_universe.leaders 各板块成分 + _auction_leaders 当日/近日竞价龙头
  · 行业 = candidate_universe.etf_top10 各主题 ETF 重仓成分（板块名即行业）
  · 概念 = _sector_flow_strength 的 top/ambush 板块名 + _daily_intel 的 boards，
           板块名映射到成分（来源：_hot_sector_pool.stocks[].sectors 反查 +
           candidate_universe.leaders[].sector 精确匹配）+ 情报 picks 个股

用法：
  python smalltools/screen/hot_stock_pool.py --sync          # 从三源增量并入（只增不减）
  python smalltools/screen/hot_stock_pool.py --recent 5      # 打印近 5 天热门（短线用）
  python smalltools/screen/hot_stock_pool.py --stat          # 池规模 / 来源分布
"""
import argparse
import datetime
import glob
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)
import re

_HERE = TOOLS
_ROOT = os.path.normpath(os.path.join(_HERE, ".."))
DATA = os.path.join(_ROOT, "data")

POOL = os.path.join(DATA, "picks", "hot_stock_pool.json")
SMALL_POOL = os.path.join(DATA, "picks", "_small_pool.json")
CANDIDATE = os.path.join(DATA, "picks", "candidate_universe.json")
AUCTION_DIR = os.path.join(DATA, "_auction_leaders")
SECTOR_STRENGTH = os.path.join(DATA, "sector_flow_strength.json")
DAILY_INTEL = os.path.join(DATA, "daily_intel.json")
HOT_SECTOR = os.path.join(DATA, "picks", "_hot_sector_pool.json")

A_RE = re.compile(r"^(sh|sz)\d{6}$")


def norm_code(code):
    """按裸码规则归一，剔除 ETF/北交/港美股；纠正源数据错前缀。"""
    c = str(code or "").strip().lower()
    bare = c[-6:] if re.fullmatch(r"(sh|sz|bj)?\d{6}", c) else ""
    if not bare or not bare.isdigit():
        return None
    if bare[:2] in ("15", "16", "50", "51", "52", "56", "58") or bare[0] in ("4", "8", "9"):
        return None
    if bare[0] == "6":
        return "sh" + bare
    if bare[0] in ("0", "3"):
        return "sz" + bare
    return None


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or (default if default is not None else {})
    except Exception:
        return default if default is not None else {}


def load_pool():
    j = load_json(POOL, {})
    return j.get("stocks") or {}


def save_pool(stocks):
    obj = {
        "updated": datetime.date.today().isoformat(),
        "note": "只从 龙头/行业/概念 三源新增，永不删除；短线按 last_seen 取近N天。",
        "count": len(stocks),
        "stocks": stocks,
    }
    tmp = POOL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, POOL)


def _small_pool_map():
    """热门代码 → 中小市值元数据（industry/mv/price/board）。

    ⚠️ 2026-11-11 修断路：`data/picks/_small_pool.json` 是清理后的 800 只「池外待补清单」
    （生成时剔除了已在 kline_store 的票），而近 N 天热门 99/101 只在主库里 →
    直接拿它做映射会全部落空。故映射层改为**只按市值的全集**：
      ① 全市场快照 `market_snapshot.json` 里 20~120 亿且非 ST 的票（主来源）
      ② 清理后的 800 只（补充，其字段更规范）
    映射只用于补元数据/圈定中小市值，K 线仍走 kline_store 或按需拉取。
    """
    out = {}
    snap = load_json(os.path.join(DATA, "market_snapshot.json"), {})
    for secid, v in (snap.items() if isinstance(snap, dict) else []):
        c = norm_code(secid)
        if not c:
            continue
        nm = str(v.get("name") or "")
        if any(x in nm for x in ("ST", "退", "*")):
            continue
        mv = v.get("mv_total_yi") or 0
        if not (20.0 <= mv <= 120.0):
            continue
        out[c] = {
            "name": nm,
            "industry": v.get("industry") or "",
            "board": ("科创" if c.startswith("sh688") else
                      "创业" if c[2:5] in ("300", "301") else "主板"),
            "mv_total_yi": round(mv, 1),
            "price": v.get("price"),
            "turnover": v.get("turnover"),
        }
    for e in (load_json(SMALL_POOL, {}).get("pool") or []):
        c = norm_code(e.get("secid"))
        if c and c not in out:
            out[c] = {
                "name": e.get("name") or "",
                "industry": e.get("industry") or "",
                "board": e.get("board") or "",
                "mv_total_yi": e.get("mv_total_yi"),
                "price": e.get("price"),
                "turnover": e.get("turnover"),
            }
    return out


def _anchor_date():
    dates = [os.path.splitext(os.path.basename(f))[0]
             for f in glob.glob(os.path.join(AUCTION_DIR, "20*.jsonl"))]
    dates += [str(load_json(DAILY_INTEL, {}).get("ts") or "")[:10],
              str(load_json(SECTOR_STRENGTH, {}).get("asof") or "")[:10]]
    dates = [d for d in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)]
    return max(dates) if dates else datetime.date.today().isoformat()


def _three_sources(anchor=None):
    """返回 {code: {name, sources, sectors, dated_hits}}，只此三源。

    关键口径：**静态三源只做池成员累积，不产生日期命中**。
    只有带真实日期的动态信号才算「近 N 天热门」：
      · 竞价龙头（asof / 文件日期）
      · 盘前情报 picks（ts）
      · 板块强度命中的概念成分（asof）
    否则 leaders/ETF 成分这些常驻成员每天都会被记成"今天热过"，
    recent(1) 会退化成几乎全池。
    """
    a = anchor or _anchor_date()
    cu = load_json(CANDIDATE, {})
    cu_names = cu.get("names") or {}
    out = {}

    def add(code, name, source, sector, dated=""):
        c = norm_code(code)
        if not c:
            return
        # 2026-12-10：ST/*ST/退 一律不进股池。leaders/ETF 成分常不带 name，
        # 必须回 candidate_universe.names 查，否则 *ST闻泰 这类会漏过。
        nm = (name or cu_names.get(c[-6:]) or "").upper()
        if "ST" in nm or "退" in nm:
            return
        e = out.setdefault(c, {"name": name or "", "sources": set(),
                               "sectors": set(), "dated_hits": set()})
        if name and not e["name"]:
            e["name"] = name
        e["sources"].add(source)
        if sector:
            e["sectors"].add(str(sector))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", dated or ""):
            e["dated_hits"].add(dated)

    # ① 龙头：候选池 leaders 各板块成分（静态基准，不记日期）
    for blk in cu.get("leaders") or []:
        for c in blk.get("codes") or []:
            add(c, "", "龙头", blk.get("sector") or "")
    # ① 龙头：竞价龙头（按文件日期，带 asof → 动态命中）
    for f in sorted(glob.glob(os.path.join(AUCTION_DIR, "20*.jsonl"))):
        day = os.path.splitext(os.path.basename(f))[0]
        try:
            for line in open(f, encoding="utf-8"):
                if line.strip():
                    r = json.loads(line)
                    add(r.get("code"), r.get("name") or "", "龙头",
                        r.get("sector") or "", str(r.get("asof") or day)[:10])
        except Exception:
            pass

    # ② 行业：ETF 主题重仓成分（板块名 = 行业/主题，静态，不记日期）
    for theme, codes in (cu.get("etf_top10") or {}).items():
        for c in codes:
            add(c, "", "行业", theme)

    # ③ 概念：板块强度 top/ambush + 当日情报 boards，板块名映射成分
    concept_names = set()
    ss = load_json(SECTOR_STRENGTH, {})
    ss_day = str(ss.get("asof") or "")[:10]
    for k in ("top", "ambush"):
        for r in ss.get(k) or []:
            if r.get("name"):
                concept_names.add(r["name"])
    intel = load_json(DAILY_INTEL, {})
    intel_day = str(intel.get("ts") or a)[:10]
    for b in intel.get("boards") or []:
        if b.get("board"):
            concept_names.add(re.sub(r"\(.*?\)", "", b["board"]))
    # 映射源 A：热门板块池（stocks[].sectors 反查，按板块强度 asof 记日期）
    hs = load_json(HOT_SECTOR, {}).get("stocks") or {}
    for bare, e in hs.items():
        hit = concept_names & set(e.get("sectors") or [])
        for s in hit:
            add(bare, e.get("name") or "", "概念", s, ss_day)
    # 映射源 B：leaders 板块名精确匹配（静态成员，不记日期）
    for blk in cu.get("leaders") or []:
        s = blk.get("sector") or ""
        if s and any(s in n or n in s for n in concept_names):
            for c in blk.get("codes") or []:
                add(c, "", "概念", s)
    # ③ 概念：情报 picks 个股（按 ts 记日期 → 动态命中）
    for p in intel.get("picks") or []:
        add(p.get("secid") or p.get("code"), p.get("name") or "",
            "概念", p.get("board") or "", intel_day)

    return out, a


def sync(anchor=None):
    """从三源增量并入累积池（只增不减）。返回统计。"""
    src, a = _three_sources(anchor)
    stocks = load_pool()
    sp = _small_pool_map()
    stat = {"source_codes": len(src), "new": 0, "updated": 0,
            "mapped": 0, "hot_today": 0}
    today = a
    for code, e in src.items():
        days = sorted(e["dated_hits"])
        old = stocks.get(code)
        if old is None:
            stocks[code] = {
                "name": e["name"],
                "sources": sorted(e["sources"]),
                "sectors": sorted(e["sectors"]),
                "first_seen": today,
                "last_seen": days[-1] if days else "",
                "hit_days": days[-90:],
                "small_pool": sp.get(code),
            }
            stat["new"] += 1
        else:
            old["sources"] = sorted(set(old.get("sources") or []) | e["sources"])
            old["sectors"] = sorted(set(old.get("sectors") or []) | e["sectors"])
            merged = sorted(set(old.get("hit_days") or []) | set(days))[-90:]
            old["hit_days"] = merged
            old["last_seen"] = merged[-1] if merged else ""
            if e["name"] and not old.get("name"):
                old["name"] = e["name"]
            if not old.get("small_pool") and code in sp:
                old["small_pool"] = sp[code]
            stat["updated"] += 1
        if days and days[-1] == today:
            stat["hot_today"] += 1
    stat["mapped"] = sum(1 for v in stocks.values() if v.get("small_pool"))
    stat["pool_total"] = len(stocks)
    stat["anchor"] = a
    save_pool(stocks)
    return stat


def recent(days=5, anchor=None):
    """近 N 天热门代码（短线用）：按 last_seen 过滤累积池；池为空自动 sync 一次。"""
    stocks = load_pool()
    if not stocks:
        sync(anchor)
        stocks = load_pool()
    a = anchor or _anchor_date()
    try:
        lo = (datetime.date.fromisoformat(a) - datetime.timedelta(days=max(1, days) - 1)).isoformat()
    except Exception:
        lo = a
    return [c for c, v in stocks.items()
            if lo <= (v.get("last_seen") or "") <= a and A_RE.match(c)]


def main():
    ap = argparse.ArgumentParser(description="累积股票池（只从 龙头/行业/概念 三源新增）")
    ap.add_argument("--sync", action="store_true", help="从三源增量并入（只增不减）")
    ap.add_argument("--recent", type=int, default=0, metavar="N", help="打印近 N 天热门代码")
    ap.add_argument("--stat", action="store_true", help="池规模/来源分布")
    ap.add_argument("--days", type=int, default=5, help="短线默认天数")
    args = ap.parse_args()
    if args.sync or not (args.recent or args.stat):
        print("sync:", sync())
    if args.stat:
        p = load_pool()
        from collections import Counter
        c = Counter(s for v in p.values() for s in (v.get("sources") or []))
        print("pool_total", len(p), "sources", dict(c),
              "mapped", sum(1 for v in p.values() if v.get("small_pool")))
    if args.recent or not (args.sync or args.stat):
        n = args.recent or args.days
        codes = recent(n)
        print("recent %d days -> %d 只" % (n, len(codes)))
        print(" ".join(codes[:30]))


if __name__ == "__main__":
    main()
