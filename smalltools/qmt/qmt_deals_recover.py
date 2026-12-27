# -*- coding: utf-8 -*-
"""从 QMT 本地交易库日志恢复历史成交到 data/qmt_bridge/deals_history.json。

背景：QMT 策略内 get_trade_detail_data(...,'deal') 只返回「当日成交」，
次日 n=0 会覆盖 deals_export.json；2026-12-27 前跑的旧版 WBO 未累积
deals_history.json，导致 12-25 的 8 笔成交（含 588170）在 exe「真实成交」页消失。

QMT 客户端在 D:/QMT/userdata/users/<account>/XtTradeData/*.ldb 中记录了
「账号 [xxx] 限价买入成交 名称(代码) 价格元*数量份」+ 时间(HH:MM:SS) 与
Unix 秒时间戳，本脚本按同口径还原并与已有 deals_history 去重合并。

用法：python smalltools/qmt/qmt_deals_recover.py [--dry]
"""
from __future__ import print_function
import argparse
import datetime
import glob
import json
import os
import re
import struct
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_BRIDGE = os.path.join(_ROOT, "data", "qmt_bridge")
_QMT_USERS = r"D:\QMT\userdata\users"

# 「账号 [910900002205] 限价卖出成交 科创半导体ETF华夏(588170) 0.714元*23500份」
# 后跟字段4=HH:MM:SS 与字段16=Unix 秒(double，8 字节高 2 位为 0x0000)
_PAT = re.compile(
    r"账号 \[([0-9]+)\] (限价|市价)(买入|卖出)成交 ([^\x00]{1,80}?)\(([0-9]{6})\)"
    r"\s*([0-9.]+)元\*([0-9]+)(?:份|股)"
    r"\x00\x024\x00\t\x00\x00\x00([0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"\x00\x016\x00\x00\x00(.{6})".encode("utf-8"),
    re.S,
)
_KEY = ("code", "time", "price", "qty", "side", "order_id", "remark")


def dedup_key(d):
    return tuple(str(d.get(k) or "") for k in _KEY)


def parse_ldb(pattern=None):
    """扫描 QMT XtTradeData/*.ldb，返回按时间排序的成交 dict 列表。"""
    pats = glob.glob(os.path.join(_QMT_USERS, "*", "XtTradeData", "*.ldb"))
    if pattern:
        pats = [p for p in pats if pattern in os.path.basename(p)]
    found = {}
    for p in sorted(pats):
        try:
            with open(p, "rb") as f:
                data = f.read()
        except Exception:  # noqa: BLE001
            continue
        for m in _PAT.finditer(data):
            acct, _kind, side, _name, code, px, qty, hm, ts6 = m.groups()
            try:
                ts = struct.unpack("<d", b"\x00\x00" + ts6)[0]
                if not 1600000000 < ts < 2000000000:
                    continue
                dt = datetime.datetime.fromtimestamp(ts)
                # 日志中只有 HH:MM:SS，用同一秒戳对齐日期
                full_time = dt.strftime("%Y-%m-%d ") + hm.decode("ascii")
                if abs(dt.hour * 3600 + dt.minute * 60 + dt.second -
                       sum(int(x) * u for x, u in zip(hm.decode("ascii").split(":"), (3600, 60, 1)))) > 5:
                    continue
            except Exception:  # noqa: BLE001
                continue
            code = code.decode("ascii")
            mkt = "sh" if code.startswith(("5", "6", "9")) else (
                "bj" if code.startswith(("4", "8")) else "sz")
            row = {
                "code": mkt + code,
                "time": full_time,
                "price": round(float(px), 3),
                "qty": int(qty),
                "side": "buy" if side == "买入".encode("utf-8") else "sell",
                "order_id": "",
                "remark": "QMT交易日志恢复",
            }
            found[dedup_key(row)] = row
    return sorted(found.values(), key=lambda r: (r["time"], r["code"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只打印，不写文件")
    ap.add_argument("--pattern", default="", help="仅扫描指定 ldb 文件名片段")
    args = ap.parse_args()

    recovered = parse_ldb(args.pattern)
    hp = os.path.join(_BRIDGE, "deals_history.json")
    try:
        with open(hp, encoding="utf-8") as f:
            old = json.load(f) or {}
    except Exception:  # noqa: BLE001
        old = {}
    deals = list(old.get("deals") or [])
    seen = set(dedup_key(d) for d in deals if isinstance(d, dict))
    added = 0
    for r in recovered:
        k = dedup_key(r)
        if k not in seen:
            seen.add(k)
            deals.append(r)
            added += 1
    deals.sort(key=lambda d: (str(d.get("time") or ""), str(d.get("code") or "")))
    print("QMT XtTradeData 恢复成交 %d 笔，新增 %d 笔，合计 %d 笔" %
          (len(recovered), added, len(deals)))
    for r in recovered:
        print("  %s %s %s %s*%s" % (r["time"], r["code"], r["side"], r["price"], r["qty"]))
    if args.dry:
        return 0
    os.makedirs(_BRIDGE, exist_ok=True)
    doc = {"updated": time.time(), "source": "qmt_ldb_recover", "deals": deals[-2000:]}
    tmp = hp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(tmp, hp)
    print("已写入 %s" % hp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
