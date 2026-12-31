# -*- coding: utf-8 -*-
"""QMT 历史日线融合进腾讯主库（2026-12-28 用户定稿「融合方案」）。

设计（避免双源混乱、且为后续硬切 QMT 留好接口）：
  · 唯一权威基座 = data/kline_store.json（2008 起长历史、921 只）；
  · QMT 独占写 data/qmt_bridge/qmt_kline_store.json，PC 只读它；
  · 融合规则：QMT 末 N 个交易日（默认 20，可用 --overwrite-days / 环境变量
    QMT_MERGE_OVERWRITE_DAYS 调）同日覆盖主库；更早的 QMT bar 只在主库缺该日时补入。
    → 做T/选股自动吃到 QMT 最新数据，又不破坏腾讯前复权长历史口径。
  · 融合后 kline_store.save_store() 自动刷新 data/kline_shards 与 .pklcache；
    同时预建 data/qmt_bridge/kline_shards/，日后设 DATA_SOURCE=QMT 即可硬切。

用法：
  python smalltools/qmt/qmt_kline_merge.py --check              # 只查是否需要融合
  python smalltools/qmt/qmt_kline_merge.py --dry                # 只看将合并多少、不写
  python smalltools/qmt/qmt_kline_merge.py                     # 真实融合 + 刷两套分片
  python smalltools/qmt/qmt_kline_merge.py --overwrite-days 60 # 加宽 QMT 覆盖窗口
  python smalltools/qmt/qmt_kline_merge.py --no-qmt-shards     # 不预建 QMT 分片
"""
from __future__ import print_function
import argparse
import json
import os
import shutil
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
_ENV_ROOT = (os.environ.get("STOCKANALYSIS_ROOT") or "").strip()
if _ENV_ROOT and os.path.isdir(os.path.join(_ENV_ROOT, "data")):
    _ROOT = _ENV_ROOT
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as KS  # noqa: E402

STORE = os.path.join(_ROOT, "data", "kline_store.json")
QSTORE = os.path.join(_ROOT, "data", "qmt_bridge", "qmt_kline_store.json")
REQ = os.path.join(_ROOT, "data", "qmt_bridge", "kline_history_request.json")
FLAG = os.path.join(_ROOT, "data", "records", "qmt_kline_merge.flag")
MAX_DAY_CHG = KS.MAX_DAY_CHG


def _clean_qmt_bars(rows):
    """QMT bars → 标准 snaps，按日期去重排序，过滤复权/占位脏点。"""
    snaps = {}
    for r in rows or []:
        d = str(r.get("date") or "")
        if len(d) == 8:
            d = d[:4] + "-" + d[4:6] + "-" + d[6:8]
        if len(d) != 10:
            continue
        px = float(r.get("close") or 0)
        if px <= 0:
            continue
        snaps[d] = {"date": d,
                    "open": float(r.get("open") or px),
                    "high": float(r.get("high") or px),
                    "low": float(r.get("low") or px),
                    "close": px,
                    "volume": float(r.get("volume") or 0)}
    out = []
    for d in sorted(snaps):
        if out:
            prev = out[-1]["close"]
            if prev > 0 and abs(snaps[d]["close"] / prev - 1) > MAX_DAY_CHG:
                continue
        out.append(snaps[d])
    return out


def _qmt_map():
    with open(QSTORE, encoding="utf-8") as f:
        doc = json.load(f)
    bars = doc.get("bars") or {}
    out = {}
    for code, rows in bars.items():
        snaps = _clean_qmt_bars(rows)
        if snaps:
            out[_KS_code(code)] = snaps
    return out


def _KS_code(code):
    """QMT 600000.SH / sh600000 → sh600000（与 kline_store 键统一）。"""
    c = str(code or "").strip()
    bare = "".join(ch for ch in c if ch.isdigit())[-6:]
    if not bare:
        return ""
    if bare.startswith(("6", "5", "9")):
        return "sh" + bare
    if bare.startswith(("4", "8")):
        return "bj" + bare
    return "sz" + bare


def _need_merge():
    """供守护/命令表轻量判断：QMT 下载比上次融合新，或尚未融合过。"""
    if not os.path.isfile(QSTORE):
        return False, "qmt_kline_store.json 不存在"
    q_mtime = os.path.getmtime(QSTORE)
    if os.path.isfile(FLAG):
        try:
            with open(FLAG, encoding="utf-8") as f:
                old = json.load(f)
            if float(old.get("qmt_mtime") or 0) >= q_mtime:
                return False, "已是最新（QMT 下载未更新）"
        except Exception:  # noqa: BLE001
            pass
    status = "unknown"
    if os.path.isfile(REQ):
        try:
            with open(REQ, encoding="utf-8") as f:
                r = json.load(f)
            status = "%s %s/%s" % (r.get("status"), r.get("done", r.get("n", 0)),
                                   len(r.get("codes") or []))
        except Exception:  # noqa: BLE001
            pass
    return True, "QMT 下载有更新（%s），可融合" % status


def merge(overwrite_days=20, dry=False, build_qmt_shards=True, log=print):
    if not os.path.isfile(QSTORE):
        log("qmt_kline_store.json 不存在，跳过融合")
        return {"ok": False, "reason": "no_qstore"}
    if not os.path.isfile(STORE):
        log("data/kline_store.json 不存在，跳过融合")
        return {"ok": False, "reason": "no_store"}

    qmap = _qmt_map()
    with open(STORE, encoding="utf-8") as f:
        base = json.load(f)
    now = time.time()
    stat = {"qmt_codes": len(qmap), "changed_codes": 0, "added_codes": 0,
            "overwritten_bars": 0, "added_bars": 0, "skipped_discontinuity": 0,
            "qmt_last_date": "", "overwrite_days": int(overwrite_days),
            "dry": bool(dry)}

    for code, qsnaps in qmap.items():
        cutoff = qsnaps[-min(overwrite_days, len(qsnaps))]["date"]
        stat["qmt_last_date"] = max(stat["qmt_last_date"], qsnaps[-1]["date"])
        item = base.get(code)
        if not isinstance(item, dict) or not isinstance(item.get("snaps"), list):
            base[code] = {"name": code[2:], "src": "qmt", "snaps": list(qsnaps)}
            stat["added_codes"] += 1
            stat["changed_codes"] += 1
            stat["added_bars"] += len(qsnaps)
            continue
        old = {}
        for s in item["snaps"]:
            d = str(s.get("date") or "")
            if d:
                old[d] = s
        # 复权口径保护：若 QMT 覆盖窗首日与前一日腾讯收盘跳变>21%，
        # 说明两者复权/除权口径不一致，整只票放弃覆盖（只补腾讯缺失日期）。
        prev_dates = [d for d in sorted(old) if d < cutoff]
        allow_overwrite = True
        if prev_dates:
            prev_close = float(old[prev_dates[-1]].get("close") or 0)
            q_first = next((q["close"] for q in qsnaps if q["date"] >= cutoff), 0)
            if prev_close > 0 and q_first > 0 and abs(q_first / prev_close - 1) > MAX_DAY_CHG:
                allow_overwrite = False
                stat["skipped_discontinuity"] += 1
        n_over = n_add = 0
        for q in qsnaps:
            d = q["date"]
            if allow_overwrite and d >= cutoff and d in old:
                old[d] = q
                n_over += 1
            elif d not in old:
                old[d] = q
                n_add += 1
        if n_over or n_add:
            item["snaps"] = [old[d] for d in sorted(old)]
            item["qmt_merged"] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                  "until": qsnaps[-1]["date"],
                                  "overwrite_from": cutoff}
            stat["changed_codes"] += 1
            stat["overwritten_bars"] += n_over
            stat["added_bars"] += n_add

    log("QMT 融合%s：QMT %d 只 | 改动 %d 只(新增票 %d) | 覆盖末段 %d 根 | 补历史 %d 根 | 复权跳变跳过 %d 只 | 每票末%d日 | QMT末根 %s"
        % ("(预览)" if dry else "", stat["qmt_codes"], stat["changed_codes"],
           stat["added_codes"], stat["overwritten_bars"], stat["added_bars"],
           stat["skipped_discontinuity"], stat["overwrite_days"], stat["qmt_last_date"]))
    if dry:
        return stat

    changed = stat["changed_codes"] + stat["added_codes"]
    if not changed and not build_qmt_shards:
        log("无新增/覆盖，跳过写盘")
        return stat

    if changed:
        # 备份原库（原子写失败也不会损坏；空间<2GB 时跳过备份仅靠原子写保护）
        try:
            free = shutil.disk_usage(os.path.dirname(STORE)).free
            if free > 2 * 1024 ** 3:
                bak = STORE + ".bak_merge_" + time.strftime("%Y%m%d_%H%M%S")
                shutil.copy2(STORE, bak)
                log("已备份原库 → %s" % os.path.basename(bak))
            else:
                log("⚠ 剩余空间<2GB，跳过 .bak 备份（仍走原子写）")
        except OSError as e:
            log("⚠ 备份失败（仍走原子写）：%s" % e)
        # save_store() 在 DATA_SOURCE=QMT 下会拒绝写回，这里显式锁 OFFLINE
        old_env = os.environ.get("DATA_SOURCE")
        os.environ["DATA_SOURCE"] = "OFFLINE"
        try:
            KS.save_store(base)     # 原子写 + .pklcache + refresh_shards(data/kline_shards)
        finally:
            if old_env is None:
                os.environ.pop("DATA_SOURCE", None)
            else:
                os.environ["DATA_SOURCE"] = old_env
        log("已写回主库并刷新 data/kline_shards")

    if build_qmt_shards:
        # 为后续 DATA_SOURCE=QMT 硬切预建分片（与 QMT 库同级，互不干扰）
        try:
            r = KS.build_shards(KS._adapt_qmt_bars(json.load(open(QSTORE, encoding="utf-8"))),
                                src=QSTORE, log=None)
            log("已预建 QMT 分片 data/qmt_bridge/kline_shards：%s 只" % r.get("codes"))
        except Exception as e:  # noqa: BLE001
            log("⚠ 预建 QMT 分片失败（不影响融合）：%s" % e)

    stat["ts"] = now
    stat["qmt_mtime"] = os.path.getmtime(QSTORE)
    try:
        os.makedirs(os.path.dirname(FLAG), exist_ok=True)
        tmp = FLAG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(stat, f, ensure_ascii=False, indent=1)
        os.replace(tmp, FLAG)
    except OSError as e:
        log("⚠ 写融合标记失败：%s" % e)
    return stat


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="QMT 历史日线融合进腾讯主库")
    ap.add_argument("--check", action="store_true", help="只查是否需要融合")
    ap.add_argument("--dry", action="store_true", help="只统计，不写盘")
    ap.add_argument("--overwrite-days", type=int,
                    default=int(os.environ.get("QMT_MERGE_OVERWRITE_DAYS") or 20),
                    help="QMT 同日覆盖末段窗口（交易日，默认 20）")
    ap.add_argument("--no-qmt-shards", action="store_true", help="不预建 QMT 硬切分片")
    a = ap.parse_args()
    if a.check:
        need, msg = _need_merge()
        print(("需要融合" if need else "无需融合") + "：" + msg)
        raise SystemExit(0 if need else 1)
    merge(overwrite_days=a.overwrite_days, dry=a.dry,
          build_qmt_shards=not a.no_qmt_shards)
