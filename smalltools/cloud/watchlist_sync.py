# -*- coding: utf-8 -*-
"""APK 用户备选池 → PC 备选池 `data/picks/watchlist.json` 单向同步（2026-11-19）。

链路：
  APK 用户新增股票 → CloudSyncManager.autoSyncWatchlistFromUi()
    → COS 固定键 stockanalysis/quant/watchlist_latest.json
    → cloud_download.sync_holdings_if_changed() 每轮守护读固定键
    → 本模块 apply() 合并进 data/picks/watchlist.json

设计要点（防污染、防环路）：
  - 单向：只 APK→PC。绝不把 PC 备选池回写 APK（避免和用户要求的「pc精选不回推」环路冲突）。
  - 只同步用户主动新增的 source（manual/search_add/sector_search/apk），
    程序自动选股写的 midterm/shortterm 等不进备选池。
  - 按裸代码去重，调 _watchlist.add(source="apk") 复用其去重/覆盖逻辑。
  - PC 手工加的票（source != apk）保留不动；APK 已删的票也不从 PC 删（只增不删，避免误删）。
  - 失败不抛异常，返回统计 dict。

CLI:
  python smalltools/_watchlist_sync.py          # 从 COS 拉固定键并合并
  python smalltools/_watchlist_sync.py --file X # 从本地 JSON 文件合并（离线测试）
"""
from __future__ import print_function
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()

DEFAULT_WATCHLIST_KEY = "stockanalysis/quant/watchlist_latest.json"
USER_ADDED_SOURCES = {"manual", "search_add", "sector_search", "apk"}


def _bare(code):
    return "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]


def _load_cos_fixkey(cfg, log):
    """读 COS 固定键 watchlist_latest.json，返回 doc dict 或 None。"""
    try:
        from cloud import cos_utils 
        if not cos_utils.configured(cfg):
            return None
        key = (cfg.get("watchlist_key") or DEFAULT_WATCHLIST_KEY).strip("/")
        status, _, body = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "get", "/" + key)
        if status != 200 or not body:
            return None
        return json.loads(body.decode("utf-8") if isinstance(body, bytes) else body)
    except Exception as e:  # noqa: BLE001
        if log:
            log("[备选池同步] 读固定键失败: %s" % e)
        return None


def apply(doc, log=None):
    """把固定键 doc 里用户主动新增的票合并进 data/picks/watchlist.json。

    doc = {"asof": ..., "items": [{stock_code, stock_name, source, ...}, ...]}
    返回 {"added": n, "updated": n, "skipped": n, "asof": ...}
    """
    from holding import watchlist as W 
    stat = {"added": 0, "updated": 0, "skipped": 0, "asof": str((doc or {}).get("asof") or "")}
    items = (doc or {}).get("items") or []
    if not isinstance(items, list):
        return stat
    existing = {_bare(r.get("code")) for r in W.load()}
    for r in items:
        if not isinstance(r, dict):
            continue
        code = _bare(r.get("stock_code") or r.get("code"))
        if len(code) < 6:
            stat["skipped"] += 1
            continue
        src = str(r.get("source") or "")
        if src not in USER_ADDED_SOURCES:
            stat["skipped"] += 1
            continue
        name = str(r.get("stock_name") or r.get("name") or "")
        note = str(r.get("notes") or "")
        try:
            from tools.name_filter import is_excluded_code
            if is_excluded_code(code, name):
                stat["skipped"] += 1
                continue
        except Exception:  # noqa: BLE001
            pass
        action = "updated" if code in existing else "added"
        try:
            W.add(code, name=name, note=note or ("APK新增:%s" % src),
                  source="apk" if action == "added" else None)
            stat[action] += 1
            existing.add(code)
        except Exception as e:  # noqa: BLE001
            if log:
                log("[备选池同步] 合并 %s 失败: %s" % (code, e))
            stat["skipped"] += 1
    return stat


def apply_from_cos(cfg=None, log=None):
    """读 COS 固定键 → apply()，供 cloud_download 每轮守护调用。"""
    try:
        cfg = cfg or __import__("cloud_download").load_cloud_config()
        doc = _load_cos_fixkey(cfg, log)
        if doc is None:
            return {"status": "empty"}
        stat = apply(doc, log=log)
        if stat["added"] or stat["updated"]:
            if log:
                log("[备选池同步] APK新增合并 +%d 更新%d（asof=%s）" % (
                    stat["added"], stat["updated"], stat["asof"][:19]))
            stat["status"] = "synced"
        else:
            stat["status"] = "same"
        return stat
    except Exception as e:  # noqa: BLE001
        if log:
            log("[备选池同步] 异常(忽略): %s" % e)
        return {"status": "fail", "error": str(e)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="从本地 JSON 文件合并（离线测试）")
    a = ap.parse_args()
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            print(json.dumps(apply(json.load(f)), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(apply_from_cos(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
