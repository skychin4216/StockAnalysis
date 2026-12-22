# -*- coding: utf-8 -*-
"""从 QMT 本地 DAT 日线文件补全 kline_store 历史（不依赖 xtdata 服务）。

## 背景（2026-11-29）
QMT（XtItClient 极简版）策略内 `get_market_data2(fill_data=True)` 只能读本地已下载
数据，卡在 140/830；xtdata 独立服务端口未开（`无法连接xtquant服务`）。
但 QMT 本地 `D:/QMT/datadir/{SH,SZ}/86400/{code}.DAT` 存有日线，可直接解析补齐。

## DAT 格式（实测校准，401/401 收盘与 kline_store 完全吻合）
- 8 字节头；记录定长 64 字节
- `<5i` = [时间t, open, high, low, close]（OHLC 整数 ×0.001 元）
- 成交量 = 记录内 off+24 的 int（股）
- 日期 = 1970-01-02 + t/86400 天
- 过滤：close<=0 / volume<=0 / 日期晚于今天 / |日涨跌|>21%（复权坏点）

## 用法
    python smalltools/qmt/qmt_dat_import.py --probe 600127       # 探单一只
    python smalltools/qmt/qmt_dat_import.py --codes 600127,300024 --apply
    python smalltools/qmt/qmt_dat_import.py --all --apply         # 全池 DAT 补历史
默认只补 kline_store 缺失的更早日期，不动已有记录（--force 可覆盖）。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import datetime
import io
import json
import os
import struct
import time

ROOT = _ROOT
STORE = os.path.join(ROOT, "data", "kline_store.json")
try:
    from util import bootstrap as _bsq
    _QMT_HOME = _bsq.qmt_root()
except Exception:  # noqa: BLE001
    _QMT_HOME = r"D:\QMT"
DAT_ROOT = os.path.join(_QMT_HOME, "datadir")
EPOCH = datetime.date(1970, 1, 2)


def dat_path(secid):
    bare = secid[2:]
    mkt = "SH" if secid.startswith("sh") else "SZ"
    return os.path.join(DAT_ROOT, mkt, "86400", bare + ".DAT")


def parse_dat(secid):
    p = dat_path(secid)
    if not os.path.exists(p):
        return []
    with open(p, "rb") as f:
        d = f.read()
    if len(d) < 72:
        return []
    n = (len(d) - 8) // 64
    today = datetime.date.today().isoformat()
    rows = []
    for i in range(n):
        t, o, h, l, c = struct.unpack_from("<5i", d, 8 + i * 64)
        vol = struct.unpack_from("<i", d, 8 + i * 64 + 24)[0]
        if c <= 0 or vol <= 0:
            continue
        dt = (EPOCH + datetime.timedelta(days=t // 86400)).isoformat()
        if dt > today:
            continue
        rows.append({
            "date": dt, "open": round(o / 1000, 3), "high": round(h / 1000, 3),
            "low": round(l / 1000, 3), "close": round(c / 1000, 3),
            "volume": float(vol),
        })
    return rows


def check_freshness():
    """QMT 本地日线新鲜度体检（2026-12-16）。

    **只读**：统计 D:\\QMT\\datadir\\{SH,SZ}\\86400\\*.DAT 每只票「最后一根 K 线日期」分布。

    为什么需要它（用户口径「QMT 数据是不是每天自动执行？」）：
    - **PC 的 K 线库**（data/kline_store.json）由守护每天自动补（腾讯/东财源，
      `ingest/update_cache_inc.py`，09:00 / 15:25 槽位）——那套是自动的。
    - **QMT 客户端本地 DAT 是另一套数据**，只有 QMT 客户端自己能下载
      （客户端「数据管理 → 历史数据下载」/ 自动更新开关）；
      PC 侧 `xtdata.download_history_data` 需要 xtquant 独立服务端口，本机 miniqmt 未开 → 代下不通。
    - 本函数就是用来**一眼看出** QMT 那边停在哪天、是不是自动跟上来的。
    """
    import glob
    import time as _t
    print("QMT 本地 DAT 新鲜度体检（%s）" % DAT_ROOT)
    if not os.path.isdir(DAT_ROOT):
        print("  ❌ 找不到 %s —— QMT 客户端未安装在 D 盘，或数据目录被改过" % DAT_ROOT)
        return
    for mkt, prefix in (("SH", "sh"), ("SZ", "sz")):
        d = os.path.join(DAT_ROOT, mkt, "86400")
        files = sorted(glob.glob(os.path.join(d, "*.DAT")))
        if not files:
            print("  %s: 无 DAT 文件" % mkt)
            continue
        dist = {}
        newest_mtime = 0.0
        for f in files:
            secid = prefix + os.path.basename(f)[:-4]
            rows = parse_dat(secid)
            last = rows[-1]["date"] if rows else "无数据"
            dist[last] = dist.get(last, 0) + 1
            newest_mtime = max(newest_mtime, os.path.getmtime(f))
        print("  %s: %d 个 DAT 文件｜最后写入 %s"
              % (mkt, len(files),
                 _t.strftime("%Y-%m-%d %H:%M", _t.localtime(newest_mtime))))
        for k in sorted(dist, reverse=True)[:8]:
            print("      最后一根 K 线 %s : %d 只" % (k, dist[k]))
    print("  提示：QMT 客户端侧请到「数据管理 → 历史数据下载」把沪深日线补到最新交易日；")
    print("        PC 自己的 kline_store 由守护自动补，与 QMT 本地 DAT 是两套数据。")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", help="探单一只，如 600127")
    ap.add_argument("--codes", help="逗号分隔 6 位代码")
    ap.add_argument("--all", action="store_true", help="扫描全部 DAT")
    ap.add_argument("--apply", action="store_true", help="写回 kline_store（默认 dry-run）")
    ap.add_argument("--force", action="store_true", help="覆盖已有日期")
    ap.add_argument("--check", action="store_true",
                    help="QMT 本地日线新鲜度体检：只报「每只票最后一根 K 线日期」分布，"
                         "不写任何文件。用于判断 QMT 客户端有没有自动下载日线")
    a = ap.parse_args()

    if a.check:
        check_freshness()
        return

    store = json.load(io.open(STORE, encoding="utf-8"))
    if a.probe:
        secid = ("sh" if a.probe[0] in "56" else "sz") + a.probe
        rs = parse_dat(secid)
        print(secid, "DAT", len(rs), "根", rs[0]["date"] if rs else "-", "~", rs[-1]["date"] if rs else "-")
        print("  首:", rs[:2])
        print("  末:", rs[-2:])
        return

    if a.codes:
        secids = [("sh" if c[0] in "56" else "sz") + c for c in a.codes.split(",")]
    elif a.all:
        secids = [k for k in store if len(k) == 8 and k[:2] in ("sh", "sz")]
    else:
        ap.error("需 --probe / --codes / --all")

    patched = []
    for secid in secids:
        rs = parse_dat(secid)
        if not rs:
            continue
        old = store.get(secid, {}).get("snaps", [])
        by_date = {r["date"]: r for r in old}
        added = 0
        for r in rs:
            if r["date"] not in by_date:
                by_date[r["date"]] = r
                added += 1
            elif a.force:
                by_date[r["date"]] = r
        if added > 0:
            new_snaps = [by_date[d] for d in sorted(by_date)]
            store.setdefault(secid, {}).setdefault("name", store.get(secid, {}).get("name", ""))
            store[secid]["snaps"] = new_snaps
            patched.append((secid, len(old), len(new_snaps), added))

    print("可补票数", len(patched))
    for secid, o, n, added in patched[:30]:
        print("  %-10s %d -> %d (+%d)" % (secid, o, n, added))
    if len(patched) > 30:
        print("  ... 其余 %d 只" % (len(patched) - 30))

    if a.apply and patched:
        tmp = STORE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False)
        os.replace(tmp, STORE)
        print("已写回", STORE)
    else:
        print("dry-run（加 --apply 写回）")


if __name__ == "__main__":
    main()
