# -*- coding: utf-8 -*-
"""东财涨停池 → 真龙头候选（PC 端计算，更新到远程竞价龙头 2026-12-15）。

用户口径：「开盘就封板且没有炸板就算龙头之一，但还得看 PK 结果（资金趋势）
才知道谁是真龙头。让 PC 端计算并更新到远程竞价龙头（一个领涨板块只有 1~2 个）」。

## 数据源
东财涨停池 `push2ex.eastmoney.com/getTopicZTPool`（免费、无需 key）：
- `fbt` 首次封板时间（HHMMSS，如 92500 = 9:25:00）
- `lbt` 最后封板时间
- `zbc` 炸板次数（0 = 封死不炸）
- `fund` 封单额（元）
- `lbc` 连板数
- `hybk` 行业板块

## 真龙头判据（两阶段）
1. **秒板不炸**：`fbt ≤ 093500`（开盘 5 分钟内首封）且 `zbc == 0`（零炸板）
   —— 这是「开盘就封板且没炸板」的可执行定义（日线拿不到，涨停池直接给）。
2. **板块 PK**：同 `hybk` 行业内按 `封单额 fund` × `连板系数` 排序，
   一个板块只取 top `PER_SECTOR`（默认 2），收录为「真龙头候选」。

⚠ 不宣称「选出必涨真龙头」——这是**启动当日的封板强度排序**，
最终是不是龙头还要看次日资金流趋势（stock_fundflow）与板块持续性。产物里带
`need_pk=true` 标记，APK 只展示不宣称。

用法：
    python smalltools/leader/limitup_dragon.py --date 2026-12-14 --write
    python smalltools/leader/limitup_dragon.py --date 2026-12-14 --dry
产物：data/qmt_bridge/auction_leaders.json 的 `limit_up_leaders` 字段（保留原 QMT leaders）
"""
import argparse
import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "data", "qmt_bridge", "auction_leaders.json")
API = "https://push2ex.eastmoney.com/getTopicZTPool"

MAX_FBT = 93500          # 开盘 5 分钟内首封（92500=9:25:00）
PER_SECTOR = 2           # 一个领涨板块只取 1~2 个（用户口径）

HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}


def fetch_pool(date="", timeout=15):
    """抓涨停池。date='' 取最近交易日（东财自己回 qdate）。"""
    q = urllib.parse.urlencode({
        "ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
        "Pageindex": 0, "pagesize": 300, "sort": "fbt:asc",
        "date": date, "_": 1,
    })
    req = urllib.request.Request(API + "?" + q, headers=HDR)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8", "replace"))
    data = d.get("data") or {}
    return str(data.get("qdate") or date), (data.get("pool") or [])


def _bare(c):
    s = "".join(ch for ch in str(c) if ch.isdigit())
    return s[-6:]


def _code(c):
    s = _bare(c)
    if s.startswith(("60", "68", "9")):
        return "sh" + s
    if s.startswith(("0", "3", "2")):
        return "sz" + s
    return s


def detect(pool, max_fbt=MAX_FBT, per_sector=PER_SECTOR):
    """秒板不炸 → 行业内按封单×连板 PK → 每板块 top N。"""
    cand = []
    for r in pool:
        try:
            fbt = int(r.get("fbt") or 999999)
            zbc = int(r.get("zbc") or 0)
            fund = float(r.get("fund") or 0)
            lbc = int(r.get("lbc") or 1)
            sector = str(r.get("hybk") or "其他")
        except (TypeError, ValueError):
            continue
        if fbt > max_fbt or zbc > 0 or fund <= 0:
            continue
        cand.append({
            "code": _code(r.get("c")), "name": str(r.get("n") or ""),
            "sector": sector,
            "first_seal": str(fbt).zfill(6),
            "last_seal": str(r.get("lbt") or "").zfill(6),
            "broken_count": zbc, "seal_fund": fund,
            "limit_days": lbc,
            "turnover": float(r.get("hs") or 0),
            "pk_score": round(fund / 1e8 * 10 + min(lbc, 5) * 2, 2),
            "need_pk": True,   # 次日仍要看资金趋势确认，不宣称必涨
        })
    # 板块 PK：每行业只留 top N
    by = {}
    for c in cand:
        by.setdefault(c["sector"], []).append(c)
    out = []
    for sector, rows in by.items():
        rows.sort(key=lambda x: -x["pk_score"])
        for r in rows[:per_sector]:
            r["sector_rank"] = rows.index(r) + 1
            r["sector_n"] = len(rows)
            out.append(r)
    out.sort(key=lambda x: -x["pk_score"])
    return out


def write_back(date, leaders, dry=False):
    if dry:
        return
    doc = {}
    if os.path.isfile(OUT):
        try:
            doc = json.load(open(OUT, encoding="utf-8"))
        except Exception:
            doc = {}
    doc["limit_up_leaders"] = leaders
    doc["limit_up_asof"] = date
    doc["limit_up_criteria"] = "fbt<=%d(开盘5分内首封) & zbc==0(零炸板) & 每板块top%d" % (MAX_FBT, PER_SECTOR)
    doc["limit_up_generated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("写入", OUT, "真龙头候选", len(leaders), "只")


def main(argv=None):
    ap = argparse.ArgumentParser(description="东财涨停池 → 秒板不炸真龙头候选")
    ap.add_argument("--date", default="", help="YYYYMMDD，默认最近交易日")
    ap.add_argument("--max-fbt", type=int, default=MAX_FBT)
    ap.add_argument("--per-sector", type=int, default=PER_SECTOR)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    try:
        qdate, pool = fetch_pool(a.date)
    except Exception as e:                                        # noqa: BLE001
        print("✗ 涨停池抓取失败：%s %s" % (type(e).__name__, e))
        return 1
    leaders = detect(pool, a.max_fbt, a.per_sector)
    d = (qdate[:4] + "-" + qdate[4:6] + "-" + qdate[6:8]) if len(qdate) == 8 else qdate
    print("交易日 %s · 涨停 %d 只 → 秒板零炸板候选 %d 只（每板块≤%d）" % (
        d, len(pool), len(leaders), a.per_sector))
    for r in leaders[:12]:
        print("  %-9s %-8s %-10s 首封%s 封单%.2f亿 连%d板 PK%.1f" % (
            r["code"], r["name"], r["sector"], r["first_seal"],
            r["seal_fund"] / 1e8, r["limit_days"], r["pk_score"]))
    if not a.dry:
        write_back(d, leaders)
    return 0


if __name__ == "__main__":
    sys.exit(main())
