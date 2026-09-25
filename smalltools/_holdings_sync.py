# -*- coding: utf-8 -*-
"""## 实仓同步：APK 云端镜像 real_positions → data/_holdings.json（2026-09-25）

### 起因（踩坑）
`data/_holdings.json` 是 PC 侧手工维护的持仓名单，2026-09-16 录入后**一直没更新**：
5 只里 4 只 `qty=0`（隆平高科、海南橡胶、兖矿、晋控），且缺了 APK 上真实持有的
中国巨石/锡业股份/赤峰黄金/招金黄金。于是 PC 侧所有按「持仓」口径跑的东西
（做T批量计划 `_t_range --batch`、持仓资金流守护 `_holdings_flow_daemon`、
推送实仓 `_push_holdings`）都把 **qty=0 的票当持仓** → 用户在「持仓 / 板块监控」
里看到并不持有的隆平高科。

### 单一事实源
**APK 上用户自己维护的 `real_positions`**（经 CloudSyncManager 上传到 COS，
PC 侧由 `cloud_download` 镜像到 `smalltools/_records/cloud/phone_*/data.json`）。
本脚本以最新镜像为准重建 `_holdings.json`：
- 数量/成本 **以镜像覆盖**（真实）；
- 原有的 `note` / `thresholds` / `path` / `sector` **按代码保留**（人工沉淀，不丢）；
- 镜像里没有的旧条目 **移出**（qty 归零 = 已清仓，或本就是没填数量的观察名单）；
- 新出现的票补默认骨架，`sector` 尽量从 `kline_store` 的 industry 字段带出。

### 用法
  python smalltools/_holdings_sync.py           # 预览（不写盘）
  python smalltools/_holdings_sync.py --apply   # 写盘（自动备份 _holdings.json.bak_YYYYmmddHHMMSS）
  python smalltools/_holdings_sync.py --apply --no-backup
"""
import os
import re
import sys
import json
import glob
import shutil
import argparse
import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
CLOUD_DIR = os.path.join(ROOT, "smalltools", "_records", "cloud")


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


def read_mirror(path):
    """→ [(code6, name, qty, avg)]"""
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
        out.append((c6, r.get("stock_name") or "", qty, avg))
    return out


def industry_map():
    try:
        import _kline_store as ks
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写盘（默认只预览）")
    ap.add_argument("--no-backup", action="store_true")
    a = ap.parse_args()

    mir = latest_mirror()
    if not mir:
        print("❌ 没有找到 APK 云端镜像（smalltools/_records/cloud/phone_*/data.json）")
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

    inds = industry_map()
    out = []
    for c6, name, qty, avg in rows:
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
        }
        out.append(item)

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
    return 0


if __name__ == "__main__":
    sys.exit(main())
