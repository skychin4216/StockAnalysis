# -*- coding: utf-8 -*-
"""## 实仓同步：APK 云端镜像 real_positions → data/holdings.json（2026-09-25）

### 起因（踩坑）
`data/holdings.json` 是 PC 侧手工维护的持仓名单，2026-09-16 录入后**一直没更新**：
5 只里 4 只 `qty=0`（隆平高科、海南橡胶、兖矿、晋控），且缺了 APK 上真实持有的
中国巨石/锡业股份/赤峰黄金/招金黄金。于是 PC 侧所有按「持仓」口径跑的东西
（做T批量计划 `_t_range --batch`、持仓资金流守护 `_holdings_flow_daemon`、
推送实仓 `_push_holdings`）都把 **qty=0 的票当持仓** → 用户在「持仓 / 板块监控」
里看到并不持有的隆平高科。

### 单一事实源
**APK 上用户自己维护的 `real_positions`**（经 CloudSyncManager 上传到 COS，
PC 侧由 `cloud_download` 镜像到 `smalltools/records/cloud/phone_*/data.json`）。
本脚本以最新镜像为准重建 `_holdings.json`：
- 数量/成本 **以镜像覆盖**（真实）；
- 原有的 `note` / `thresholds` / `path` / `sector` **按代码保留**（人工沉淀，不丢）；
- 镜像里没有的旧条目 **移出**（qty 归零 = 已清仓，或本就是没填数量的观察名单）；
- 新出现的票补默认骨架，`sector` 尽量从 `kline_store` 的 industry 字段带出。

### 用法
  python smalltools/holding/holdings_sync.py           # 预览（不写盘）
  python smalltools/holding/holdings_sync.py --apply   # 写盘（自动备份 _holdings.json.bak_YYYYmmddHHMMSS）
  python smalltools/holding/holdings_sync.py --apply --no-backup
"""
import os
import re
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import glob
import shutil
import argparse
import datetime

ROOT = ROOT
sys.path.insert(0, TOOLS)

HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
# 2026-09-28：按账户（「工作台-持仓」各 tab）分组的持仓，供分批分析
ACCOUNTS = os.path.join(ROOT, "data", "holdings_accounts.json")
# 2026-11-18 冗余清理：账户标签统一走 _account_labels（FALLBACK 保持 main/quant_auto 同值，
# 账本分组键不变，无需迁移历史 records.jsonl）。
try:
    from util import account_labels as _ACCT_LABELS 
    ACCOUNT_LABELS = dict(_ACCT_LABELS.FALLBACK)
except Exception:  # noqa: BLE001
    ACCOUNT_LABELS = {"main": "apk 精选", "quant_auto": "pc 精选"}


def acct_key(account_id, account_name=""):
    """稳定账户标识（2026-09-28 用户建议：名字多、ID 多时用 hash，别用顺序编号）。

    - 有真实显示名（`account_name`，APK 后续打包会带）→ 直接用它；
    - 没有 → 对 account_id 取 md5 前 6 位：**同一账户跨日/跨包恒定不变**，
      既比原始 `acc_1790186079061` 短，也不会像「账户1/账户2」那样随出现顺序乱跳。
    """
    name = (account_name or "").strip()
    if name:
        return name
    known = ACCOUNT_LABELS.get(str(account_id or "").strip())
    if known:
        return known
    try:
        import hashlib
        return "账户%s" % hashlib.md5(
            str(account_id or "").encode("utf-8")).hexdigest()[:6].upper()
    except Exception:  # noqa: BLE001
        return str(account_id or "main")
CLOUD_DIR = os.path.join(ROOT, "smalltools", "records", "cloud")
# 本地排除清单：已在 APK 卖出、但云端镜像还是旧快照时，避免被同步"复活"
EXCLUDE = os.path.join(ROOT, "data", "holdings_exclude.json")


def load_exclude():
    try:
        with open(EXCLUDE, encoding="utf-8") as f:
            d = json.load(f)
        return set(code6(c) for c in (d.get("codes") or []))
    except (OSError, ValueError):
        return set()


def save_exclude(codes):
    cur = load_exclude() | set(code6(c) for c in codes)
    with open(EXCLUDE, "w", encoding="utf-8") as f:
        json.dump({"codes": sorted(cur),
                   "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
                  f, ensure_ascii=False, indent=2)
    return sorted(cur)


def code6(code):
    c = str(code or "").strip().lower()
    m = re.search(r"(\d{6})", c)
    return m.group(1) if m else ""


def secid_of(c6):
    if not c6:
        return ""
    return ("1." if c6[0] in "69" else "0.") + c6


def latest_mirror():
    dirs = sorted(glob.glob(os.path.join(CLOUD_DIR, "phone_*")))
    for d in reversed(dirs):
        p = os.path.join(d, "data.json")
        if os.path.exists(p):
            return p
    return None


def mirror_buy_dates(path):
    """从手机镜像 real_positions 取真实买入日：{(code6, account): buy_date}。

    2026-12-25：此前重建 holdings.json 时把 buy_date 丢掉，short_t_exit 只能把
    「首次见到该票的日期」写成 entered_date（实测全部变 12-23）→ hold5 持有天数从
    第2日起算，12-16 买入的票到第6日仍未触发到期卖出。这里读回真实 buy_date。
    """
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError):
        return out
    for r in (j.get("real_positions") or []):
        if not isinstance(r, dict):
            continue
        c6 = code6(r.get("stock_code"))
        bd = str(r.get("buy_date") or r.get("buyDate") or r.get("entered_date") or "").strip()
        if c6 and len(bd) >= 10:
            acct = str(r.get("account_id") or r.get("account") or "main").strip() or "main"
            out[(c6, acct)] = bd[:10]
            out.setdefault((c6, ""), bd[:10])
    return out


def read_mirror(path):
    """→ [(code6, name, qty, avg, account)]

    2026-09-28：APK `CloudSyncManager.queryRealPositions()` 已带 `account_id`
    （main=apk精选 / quant_auto=pc精选 / ID1…）。老镜像无该字段时兜底归 "main"，
    旧包仍能正常同步（只是先归到 apk 精选，APK 重打包上传后即自动分组）。
    """
    try:
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError) as e:
        print("镜像读取失败:", type(e).__name__, e)
        return []
    rows = j.get("real_positions") or []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        c6 = code6(r.get("stock_code"))
        if not c6:
            continue
        qty = r.get("quantity") if r.get("quantity") is not None else r.get("qty")
        avg = r.get("avg_buy_price") if r.get("avg_buy_price") is not None else r.get("avg")
        try:
            qty = int(float(qty or 0))
        except (TypeError, ValueError):
            qty = 0
        try:
            avg = round(float(avg or 0), 3)
        except (TypeError, ValueError):
            avg = 0.0
        if qty <= 0:
            continue
        acct = str(r.get("account_id") or r.get("account") or "main").strip() or "main"
        # 2026-11-18 用户Q2：切断环路——quant_auto(pc精选)是 PC 推送给 APK 的虚拟账户，
        # 不能再当作 APK 实仓镜像回写 PC（否则 PC→APK→PC 循环，持仓被污染）。
        if acct == "quant_auto":
            continue
        out.append((c6, r.get("stock_name") or "", qty, avg, acct))
    return out


def industry_map():
    try:
        from kline import kline_store as ks 
        store = ks.load_store()
    except Exception:
        return {}
    m = {}
    for k, v in (store or {}).items():
        c6 = code6(k)
        ind = (v or {}).get("industry") if isinstance(v, dict) else None
        if c6 and ind:
            m.setdefault(c6, ind)
    return m


def fill_kline(codes, min_bars=60, log=print):
    """持仓票 K 线不足 → 强制补拉全历史（2026-09-26 用户需求）。

    典型场景：次新股/池外票（如招金黄金 sz000506）在 kline_store 里只有几根甚至没有，
    做T计划会报「K线不足（需 22+ 日）」。这里统一按 `_cybc_pool.fetch_pool_history(
    codes=..., force=True)` 补拉（腾讯 ifzq fqkline 分段到 2008 年）。
    """
    try:
        from kline import kline_store as ks 
        store = ks.load_store()
    except Exception as e:  # noqa: BLE001
        log("kline_store 不可用，跳过补拉: %s" % e)
        return []
    need = []
    for c in codes:
        sec = ("sh" if c[0] in "69" else "sz") + c
        n = len(((store.get(sec) or {}).get("snaps")) or [])
        if n < min_bars:
            need.append(c)
    if not need:
        log("K线齐全（均 ≥ %d 根），无需补拉" % min_bars)
        return []
    log("\n⚠️ K线不足(< %d 根) %d 只 → 强制补拉全历史: %s" % (min_bars, len(need), "、".join(need)))
    try:
        from ingest import cybc_pool as _cybc_pool 
        _cybc_pool.fetch_pool_history(codes=need, force=True)
    except Exception as e:  # noqa: BLE001
        log("补拉失败: %s" % e)
        return need
    return need


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写盘（默认只预览）")
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--min-bars", type=int, default=60,
                    help="同步后检查持仓票 K 线根数，少于此值强制补拉全历史（默认60）")
    ap.add_argument("--exclude", default="",
                    help="加入本地排除清单（逗号分隔代码）：已卖出但云端镜像还是旧快照时用")
    ap.add_argument("--clear-exclude", action="store_true", help="清空排除清单")
    a = ap.parse_args()

    if a.clear_exclude and os.path.isfile(EXCLUDE):
        os.remove(EXCLUDE)
        print("已清空排除清单")
    if a.exclude:
        codes = [c for c in a.exclude.replace(" ", "").split(",") if c]
        print("已加入排除清单: %s" % save_exclude(codes))

    mir = latest_mirror()
    if not mir:
        print("❌ 没有找到 APK 云端镜像（smalltools/records/cloud/phone_*/data.json）")
        return 2
    print("镜像: %s" % os.path.relpath(mir, ROOT))

    cur = []
    if os.path.isfile(HOLDINGS):
        try:
            with open(HOLDINGS, encoding="utf-8") as f:
                cur = json.load(f)
        except (OSError, ValueError):
            cur = []
    by_code = {code6(h.get("code")): h for h in cur if isinstance(h, dict)}

    rows = read_mirror(mir)
    if not rows:
        print("❌ 镜像里没有 qty>0 的持仓，放弃同步（避免把持仓清成空）")
        return 2
    ex = load_exclude()
    if ex:
        skipped = [r for r in rows if r[0] in ex]
        rows = [r for r in rows if r[0] not in ex]
        if skipped:
            print(" 本地排除（已卖出/不再跟踪）: %s"
                  % "、".join("%s %s" % (c, n) for c, n, _, _, _ in skipped))

    inds = industry_map()
    buy_dates = mirror_buy_dates(mir)
    # 2026-11-22：同(code,account)去重并合并qty（镜像重复行曾导致159915出现两条，
    # 熔断清仓重复处理）。不同账户的同一票是合法分仓，保留。
    merged = {}
    order = []
    for c6, name, qty, avg, acct in rows:
        key = (c6, acct)
        if key in merged:
            prev = merged[key]
            prev[2] += qty
            prev[3] = max(prev[3], avg)
        else:
            merged[key] = [c6, name, qty, avg, acct]
            order.append(key)
    rows = [merged[k] for k in order]
    out = []
    for c6, name, qty, avg, acct in rows:
        old = by_code.get(c6) or {}
        item = {
            "code": c6,
            "name": name or old.get("name") or c6,
            "secid": old.get("secid") or secid_of(c6),
            "qty": qty,
            "avg": avg or old.get("avg") or 0,
            "path": old.get("path") or "",
            "sector": old.get("sector") or inds.get(c6) or "",
            "note": old.get("note") or "",
            "thresholds": old.get("thresholds") or [],
            # 2026-09-28：账户归属（apk精选=main / pc精选=quant_auto / IDx），
            # 消费端不识该字段时忽略即可，不影响原有平铺口径
            "account": acct,
        }
        _bd = buy_dates.get((c6, acct)) or buy_dates.get((c6, "")) or old.get("entered_date")
        if _bd:
            item["entered_date"] = _bd
        out.append(item)

    # ── 按账户分组（2026-09-28 用户需求：各 tab 是不同实仓镜像，须分批分析）──
    groups = {}
    for c6, name, qty, avg, acct in rows:
        g = groups.setdefault(acct, {"label": acct_key(acct), "positions": []})
        g["positions"].append({"code": c6, "name": name, "qty": qty, "avg": avg})
    acc_doc = {"updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "mirror": os.path.basename(os.path.dirname(mir)),
               "accounts": groups}

    # ── 差异报告 ──
    old_codes = {code6(h.get("code")) for h in cur if isinstance(h, dict)}
    new_codes = {i["code"] for i in out}
    print("\n新清单 %d 只（原 %d 只）:" % (len(out), len(old_codes)))
    for i in out:
        flag = "新增" if i["code"] not in old_codes else "保留"
        oldq = (by_code.get(i["code"]) or {}).get("qty")
        chg = "" if oldq == i["qty"] else "  (原 qty=%s)" % oldq
        print("  [%s] %s %s  qty=%s avg=%s  sector=%s%s"
              % (flag, i["code"], i["name"], i["qty"], i["avg"], i["sector"] or "—", chg))
    gone = old_codes - new_codes
    if gone:
        print("\n移出（镜像中已无持仓 / qty=0 僵尸条目）:")
        for c in sorted(gone):
            h = by_code.get(c) or {}
            print("  ✗ %s %s  qty=%s  ← %s" % (c, h.get("name") or "?", h.get("qty"),
                                                (h.get("note") or "")[:40]))

    print("\n账户分组（工作台-持仓各 tab）:")
    for k, g in groups.items():
        print("  [%s] %-8s %d 只: %s" % (
            k, g["label"], len(g["positions"]),
            "、".join("%s(%s)" % (p["name"] or p["code"], p["code"])
                      for p in g["positions"])))
    if not a.apply:
        print("\n（预览模式，未写盘。加 --apply 生效）")
        return 0

    if not a.no_backup and os.path.isfile(HOLDINGS):
        bak = HOLDINGS + ".bak_" + datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        shutil.copy2(HOLDINGS, bak)
        print("\n已备份: %s" % os.path.relpath(bak, ROOT))
    with open(HOLDINGS, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("✅ 已写入 %s（%d 只）" % (os.path.relpath(HOLDINGS, ROOT), len(out)))
    with open(ACCOUNTS, "w", encoding="utf-8") as f:
        json.dump(acc_doc, f, ensure_ascii=False, indent=2)
    print("✅ 已写入 %s（%d 个账户）" % (os.path.relpath(ACCOUNTS, ROOT), len(groups)))
    fill_kline([i["code"] for i in out], min_bars=a.min_bars)
    return 0


if __name__ == "__main__":
    sys.exit(main())
