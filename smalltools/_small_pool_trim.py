# -*- coding: utf-8 -*-
"""清理 _small_pool.json 冷门票（2026-11-11，用户口径）。

背景：data/_small_pool.json 是 2026-09-02 的静态快照（2617 只），
字段 = secid/name/price/mv_total_yi/turnover/industry/board，**没有 K 线**，
也没有日期/热度。用户要求：清掉冷门与 ST，保留 1000 只左右甚至更少。

清理规则（优先级从高到低，取 Top N）：
  ① 与 kline_store 交集（有真实全历史 K 线，可直接进选股）→ 优先保留
  ② 与累积热门池 hot_stock_pool / 热门板块池 _hot_sector_pool 交集
     （近期龙头/行业/概念真实热门，即使快照换手率低也不该当冷门删掉）
  ③ 其余按 turnover 降序补足（换手率是本池唯一活跃度代理）

硬过滤：ST/退/*/北交/ETF/港美股/非法码；**只按市值 20~120 亿，不看股价**
（2026-11-11 用户口径：只考虑市值，不考虑股价；旧 price≤40 已废弃）。

同步写回：
  · data/candidate_universe.json 的 midcap
  · app/src/main/assets/data/candidate_universe.json 的 midcap（APK 备选池源）
原文件自动备份到 data/_small_pool_bak_<时间戳>.json，可用 --restore 回滚。

用法：
  python smalltools/_small_pool_trim.py --dry            # 预览构成，不写盘
  python smalltools/_small_pool_trim.py --top 1000      # 实际清理（默认 1000）
  python smalltools/_small_pool_trim.py --top 800        # 更激进
  python smalltools/_small_pool_trim.py --restore        # 从最近备份恢复
"""
import argparse
import datetime
import glob
import json
import os
import re
import shutil
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.normpath(os.path.join(_HERE, ".."))
DATA = os.path.join(_ROOT, "data")
SMALL = os.path.join(DATA, "_small_pool.json")
HOT_POOL = os.path.join(DATA, "hot_stock_pool.json")
HOT_SECTOR = os.path.join(DATA, "_hot_sector_pool.json")
CAND_PC = os.path.join(DATA, "candidate_universe.json")
CAND_APK = os.path.join(_ROOT, "app", "src", "main", "assets", "data",
                        "candidate_universe.json")

A_RE = re.compile(r"^(sh|sz)\d{6}$")
JUNK = ("ST", "退", "*", "北交")


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or (default if default is not None else {})
    except Exception:
        return default if default is not None else {}


def norm(code):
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


def hard_ok(e):
    if not norm(e.get("secid")):
        return False
    name = str(e.get("name") or "")
    if any(x in name for x in JUNK):
        return False
    mv = e.get("mv_total_yi") or 0
    px = e.get("price") or 0
    # 只按市值，不看股价（price 仅用于剔除停牌/异常 0 价）
    return 20.0 <= mv <= 120.0 and px > 0


def priority_sets():
    """真实热门 / 有 K 线的代码集合。"""
    kstore = set()
    try:
        sys.path.insert(0, _HERE)
        from _kline_store import load_store
        kstore = set(load_store().keys())
    except Exception:
        pass
    hot = set(load_json(HOT_POOL, {}).get("stocks") or {})
    sector = set()
    for b in (load_json(HOT_SECTOR, {}).get("stocks") or {}):
        c = norm(b)
        if c:
            sector.add(c)
    return kstore, hot | sector


def build(top, use_store=True, min_turnover=1.0):
    src = load_json(SMALL, {})
    pool = src.get("pool") or []
    kept = [e for e in pool if hard_ok(e)]
    dropped_hard = len(pool) - len(kept)

    # 冷门硬门槛：换手率低于阈值一律剔除，即使有 K 线（避免"有数据但没人交易"的死票
    # 靠优先级混进保留池）。本池只有 2026-09-02 单日 turnover 可作活跃度代理。
    cold = [e for e in kept if (e.get("turnover") or 0) < min_turnover]
    kept = [e for e in kept if (e.get("turnover") or 0) >= min_turnover]

    kstore, hot = priority_sets()
    if not use_store:
        kstore = set()

    def tier(e):
        c = norm(e.get("secid"))
        if c in kstore:
            return 3
        if c in hot:
            return 2
        return 1

    ranked = sorted(kept, key=lambda e: (-tier(e), -(e.get("turnover") or 0),
                                         norm(e["secid"])))
    out = ranked[:top]
    stat = {
        "orig": len(pool),
        "hard_dropped": dropped_hard,
        "cold_dropped": len(cold),
        "eligible": len(kept),
        "keep": len(out),
        "tier_kstore": sum(1 for e in out if tier(e) == 3),
        "tier_hot": sum(1 for e in out if tier(e) == 2),
        "tier_turnover": sum(1 for e in out if tier(e) == 1),
        "turnover_min": round(min((e.get("turnover") or 0) for e in out), 2) if out else 0,
        "mv_range": (round(min(e["mv_total_yi"] for e in out), 1),
                     round(max(e["mv_total_yi"] for e in out), 1)) if out else (0, 0),
        "min_turnover": min_turnover,
    }
    return src, out, stat


def write_all(src, out):
    bak = os.path.join(DATA, "_small_pool_bak_%s.json"
                       % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(SMALL, bak)

    new_small = dict(src)
    new_small["pool"] = out
    new_small["trimmed"] = datetime.date.today().isoformat()
    new_small["trim_note"] = ("清理冷门/ST，按 kline_store>近期热门>换手率 保留；"
                              "原快照 date=%s 不变（仍是行情基准日）" % src.get("date"))
    tmp = SMALL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(new_small, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SMALL)

    codes = [e["secid"] for e in out]
    for p in (CAND_PC, CAND_APK):
        if not os.path.isfile(p):
            continue
        d = load_json(p, {})
        d["midcap"] = codes
        d["updated"] = datetime.date.today().isoformat()
        t = p + ".tmp"
        with open(t, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(t, p)
    return bak


def restore():
    baks = sorted(glob.glob(os.path.join(DATA, "_small_pool_bak_*.json")))
    if not baks:
        print("没有备份可恢复")
        return
    shutil.copy2(baks[-1], SMALL)
    print("已从", baks[-1], "恢复（注意 candidate_universe 需自行重新生成）")


def main():
    ap = argparse.ArgumentParser(description="清理 small_pool 冷门票")
    ap.add_argument("--top", type=int, default=1000)
    ap.add_argument("--min-turnover", type=float, default=1.0,
                    help="冷门硬门槛：换手率%%低于此值一律剔除（默认 1.0，约 q25）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--no-store", action="store_true", help="不加载 kline_store（快速预览）")
    ap.add_argument("--restore", action="store_true")
    args = ap.parse_args()
    if args.restore:
        restore()
        return
    src, out, stat = build(args.top, not args.no_store, args.min_turnover)
    print("orig=%(orig)d 硬过滤(ST/非A股/市值价)=%(hard_dropped)d "
          "冷门(换手<%(min_turnover)s%%)=%(cold_dropped)d "
          "合规=%(eligible)d → 保留=%(keep)d" % stat)
    print("  其中 有K线=%(tier_kstore)d 近期热门=%(tier_hot)d 换手率补足=%(tier_turnover)d"
          % stat)
    print("  保留池换手率下限=%(turnover_min)s  市值区间=%(mv_range)s" % stat)
    print("  全志科技 sz300458 在清理后池中:",
          any(e["secid"] == "sz300458" for e in out))
    if args.dry:
        print("（dry-run，未写盘）")
        print("  样例:", [(e["secid"], e["name"], e["turnover"]) for e in out[:6]])
        return
    bak = write_all(src, out)
    print("已写盘；原文件备份:", bak)
    print("已同步 PC/APK 两份 candidate_universe.json 的 midcap =", len(out))


if __name__ == "__main__":
    main()
