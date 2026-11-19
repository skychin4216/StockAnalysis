# -*- coding: utf-8 -*-
"""
下载手机上传到腾讯云 COS 的数据包，供 PC 回溯对比 / 拟合优化
========================================================================
手机端 CloudSyncManager 每天把数据库关键表打包为 phone_YYYYMMDD_HHMMSS.zip
上传到 COS 的 {prefix}/ 下。本脚本：

1. 列出现有数据包（ListObjectsV2，签名请求）
2. 下载最新若干 ZIP（默认 1 个，--max 控制，--all 全下）
3. 解压 data.json 到 `_records/cloud/<zip名>/data.json`
4. 打印各表行数摘要；可选 `--merge` 汇总成一个 cloud_export.json

参数回流：`--params` 可同时把 COS 上的 backtest_params.json 下载到
app/src/main/assets/backtest_params.json（PC 拟合结果回流手机的同一份）。

关注板块：`--focus` 可把 APK 上传的 user_focus_sectors.json 下载到
data/user_focus_sectors.json（三段推送「📌 用户重点关注板块·ETF低吸」数据源）。

用法：
  python smalltools/cloud_download.py                  # 下载最新 1 个包
  python smalltools/cloud_download.py --max 7          # 最近 7 天
  python smalltools/cloud_download.py --all --merge    # 全部并汇总
  python smalltools/cloud_download.py --params         # 顺带下载最新参数文件
  python smalltools/cloud_download.py --focus          # 顺带下载用户关注板块
  python smalltools/cloud_download.py --focus-key stockanalysis/focus/user_focus_sectors.json   # 只下载关注板块
  python smalltools/cloud_download.py --prefix 自定义前缀
"""
import argparse
import io
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cos_utils import load_cloud_config, require_config, request  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD_DIR = os.path.join(HERE, "_records", "cloud")
REPO_ROOT = os.path.dirname(HERE)
APP_CONFIG_PATH = os.path.join(REPO_ROOT, "app", "src", "main", "assets", "data", "app_config.json")
# 用户关注板块下载落点（_publish_candidates.py 三段推送「📌 用户重点关注板块·ETF重仓低吸观察」读取）
DATA_DIR = os.path.join(REPO_ROOT, "data")
FOCUS_OUT = os.path.join(DATA_DIR, "user_focus_sectors.json")
DEFAULT_FOCUS_KEY = "stockanalysis/focus/user_focus_sectors.json"
# 2026-11-07：APK 后台自动选股即时上行的固定键（不依赖每日 ZIP）
DEFAULT_APK_PICKS_KEY = "stockanalysis/quant/apk_picks_latest.json"
TABLE_KEYS = [
    "strategy_trade_orders", "t_trade_records", "strategy_trade_backtests",
    "daily_period_result", "strategy_trade_fitting_params",
    "t_trade_recommendations", "real_positions", "period_holding_profit",
    "ai_selected_stock", "user_watchlist",   # 2026-10-23 PC 镜像 自选/AI精选 视图
]


def list_objects(cfg, prefix, suffix=None):
    """ListObjectsV2 列出现有对象，返回 [{Key, Size, LastModified}]。

    suffix: 仅保留指定后缀的对象（如 ".zip"）；None 表示全部（含市场库 .db 等）。
    """
    params = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
    status, headers, body = request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "get", "/", http_params=params)
    if status != 200:
        print("列对象失败 HTTP %s: %s" % (status, body.decode("utf-8", "replace")[:500]))
        return []
    import xml.etree.ElementTree as ET
    root = ET.fromstring(body)
    items = []
    for c in root.iter():
        if c.tag.split("}")[-1] != "Contents":
            continue
        key = next((e.text or "" for e in c if e.tag.split("}")[-1] == "Key"), "")
        size = next((e.text or "0" for e in c if e.tag.split("}")[-1] == "Size"), "0")
        lm = next((e.text or "" for e in c if e.tag.split("}")[-1] == "LastModified"), "")
        if not key:
            continue
        if suffix and not key.endswith(suffix):
            continue
        items.append({"Key": key, "Size": int(size), "LastModified": lm})
    items.sort(key=lambda x: x["Key"], reverse=True)
    return items


def list_all(cfg, prefix):
    """列出桶上全部对象（不限后缀），核对市场库 db 等是否已上传。"""
    params = {"list-type": "2", "max-keys": "1000"}
    status, headers, body = request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "get", "/", http_params=params)
    if status != 200:
        print("列对象失败 HTTP %s: %s" % (status, body.decode("utf-8", "replace")[:500]))
        return
    import xml.etree.ElementTree as ET
    root = ET.fromstring(body)
    items = []
    for c in root.iter():
        if c.tag.split("}")[-1] != "Contents":
            continue
        key = next((e.text or "" for e in c if e.tag.split("}")[-1] == "Key"), "")
        size = next((e.text or "0" for e in c if e.tag.split("}")[-1] == "Size"), "0")
        lm = next((e.text or "" for e in c if e.tag.split("}")[-1] == "LastModified"), "")
        if key:
            items.append({"Key": key, "Size": int(size), "LastModified": lm})
    print("桶内共 %d 个对象:" % len(items))
    for it in sorted(items, key=lambda x: x["Key"]):
        print("  %-64s %8d B  %s" % (it["Key"], it["Size"], it["LastModified"]))
    # 检查关键对象是否存在
    for probe in (cfg.get("params_key"), cfg.get("db_key", "stockanalysis/db/market_data.db")):
        if probe:
            hit = [i for i in items if i["Key"] == probe]
            print("%s: %s" % (probe, "已存在" if hit else "缺失"))


def download_object(cfg, key):
    status, _, body = request(cfg["secret_id"], cfg["secret_key"],
                              cfg["bucket"], cfg["region"], "get", "/" + key)
    if status != 200:
        print("下载失败 %s HTTP %s" % (key, status))
        return None
    return body


def extract_data_json(zip_bytes):
    """从 ZIP 中解出 data.json（手机打包格式）。"""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            names = z.namelist()
            if "data.json" not in names:
                return None, "zip 内无 data.json（含 %s）" % names
            return json.loads(z.read("data.json").decode("utf-8")), None
    except zipfile.BadZipFile as e:
        return None, "BadZipFile: %s" % e


def save_one(cfg, obj, merge_all):
    key = obj["Key"]
    name = os.path.splitext(os.path.basename(key))[0]
    body = download_object(cfg, key)
    if body is None:
        return None
    data, err = extract_data_json(body)
    if err:
        print("跳过 %s：%s" % (key, err))
        return None
    out_dir = os.path.join(RECORD_DIR, name)
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, "data.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    summary = {t: len(data.get(t, [])) for t in TABLE_KEYS}
    print("已保存 %s  (%s KB, %s)" % (out_file,
          obj["Size"] // 1024, obj.get("LastModified", "")))
    print("  各表行数: %s" % ", ".join("%s=%s" % (k, v) for k, v in summary.items()))
    if merge_all is not None:
        merge_all["packages"].append({
            "name": name, "source_key": key, "uploaded": obj.get("LastModified", ""),
            "data": data})
    return data


def download_params(cfg, out_path):
    """下载 COS 上的 backtest_params.json（参数回流）。"""
    status, _, body = request(cfg["secret_id"], cfg["secret_key"],
                              cfg["bucket"], cfg["region"], "get", "/" + cfg["params_key"])
    if status != 200:
        print("参数下载失败 HTTP %s: %s" % (status, body.decode("utf-8", "replace")[:300]))
        return False
    try:
        json.loads(body.decode("utf-8"))
    except ValueError as e:
        print("参数文件不是合法 JSON：%s" % e)
        return False
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(body)
    print("参数已下载 → %s (%s KB)" % (out_path, len(body) // 1024))
    return True


def latest_local_mirror():
    """本地 _records/cloud/ 下最新 phone_* 镜像目录名（无 → None）。"""
    try:
        names = [d for d in os.listdir(RECORD_DIR)
                 if d.startswith("phone_")
                 and os.path.isdir(os.path.join(RECORD_DIR, d))]
        return max(names) if names else None
    except OSError:
        return None


def _positions_of(mirror_name):
    """读指定镜像 data.json 的 real_positions（getAllActive 已过滤 isActive）。"""
    p = os.path.join(RECORD_DIR, mirror_name or "", "data.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        pos = d.get("real_positions") or []
        return pos if isinstance(pos, list) else []
    except (OSError, ValueError):
        return []


def sync_apk_picks_latest(log=print):
    """2026-11-07：同步 APK 后台自动选股即时上行的固定 JSON → PC `data/apk_picks/orders.jsonl`。

    与每日 `phone_*.zip` 解耦：APK 每轮写「APK 精选」后 PUT 固定键，PC 守护每轮
    `sync_holdings_if_changed()` 开头先读它，因此不必等收盘 ZIP 也能进复盘/台账。
    去重仍走 `_apk_picks.DEDUP_KEYS["orders.jsonl"]`，重复读不会重复落账。
    """
    try:
        from cos_utils import configured
        from datetime import datetime
        cfg = load_cloud_config()
        if not configured(cfg):
            return {"status": "skip"}
        key = (cfg.get("apk_picks_key") or DEFAULT_APK_PICKS_KEY).strip("/")
        status, _, body = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "get", "/" + key)
        if status != 200 or not body:
            return {"status": "empty", "key": key}
        doc = json.loads(body.decode("utf-8"))
        items = doc.get("items") or doc.get("list") or []
        if not isinstance(items, list) or not items:
            return {"status": "empty", "key": key}
        import _apk_picks as AP  # noqa: PLC0415
        AP._ensure_out()
        keys = AP.DEDUP_KEYS["orders.jsonl"]
        seen = {tuple(str(r.get(k) or "") for k in keys)
                for r in AP._load_ledger("orders.jsonl")}
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        asof = str(doc.get("asof") or "")
        fresh = []
        for r in items:
            if not isinstance(r, dict):
                continue
            raw_code = str(r.get("stock_code") or r.get("code") or "")
            code = "".join(ch for ch in raw_code if ch.isdigit())[-6:]
            if len(code) < 6:
                continue
            trade_date = str(r.get("trade_date") or r.get("selected_date")
                             or asof or datetime.now().strftime("%Y-%m-%d"))
            period = str(r.get("order_type") or r.get("period")
                         or r.get("source") or "auto").replace("auto_", "")
            sid = str(r.get("strategy_id") or ("apk_" + period))
            try:
                price = float(r.get("buy_price") or r.get("price") or 0)
            except (TypeError, ValueError):
                price = 0.0
            rec = {
                "trade_date": trade_date,
                "stock_code": code,
                "stock_name": str(r.get("stock_name") or r.get("name") or code),
                "strategy_id": sid,
                "order_type": period or "—",
                "buy_price": price,
                "quantity": int(r.get("quantity") or 100),
                "reason": str(r.get("reason") or ""),
                "score_at_buy": r.get("score_at_buy") or r.get("score") or 0,
                "account_id": str(r.get("account_id") or "main"),
                "source": str(r.get("source") or doc.get("source") or "apk_auto_pick"),
                "_from": "apk_picks_latest",
                "_mirror": key,
                "_archived_at": now,
            }
            k = tuple(str(rec.get(x) or "") for x in keys)
            if k in seen:
                continue
            seen.add(k)
            fresh.append(rec)
        if fresh:
            AP._append_ledger("orders.jsonl", fresh)
            if callable(log):
                log("✓ APK 精选即时同步 +%d（%s）" % (len(fresh), asof or now))
        return {"status": "ok", "rows": len(fresh), "total": len(items),
                "asof": asof, "key": key}
    except Exception as e:  # noqa: BLE001
        return {"status": "fail", "error": "%s: %s" % (type(e).__name__, e)}


def sync_apk_postmortem(log=print):
    """2026-11-14：同步 APK 本机自动复盘（COS `postmortem_local.json`）→ PC `data/_postmortem/apk_local.json`。

    APK 每天收盘后跑 `LocalPostmortem`（本机选股/做T台账 → daily_snapshot 补前向收益 →
    分桶/反事实/规则归因），然后把整份 JSON 上行到固定 key（与 PC 自己的 `postmortem.json`
    分两个 key，互不覆盖）。PC 这里只按 `generatedAt` 变化落盘，供 exe 复盘 Tab 展示。
    """
    try:
        from cos_utils import configured
        cfg = load_cloud_config()
        if not configured(cfg):
            return {"status": "skip"}
        key = "postmortem_local.json"
        status, _, body = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "get", "/" + key)
        if status != 200 or not body:
            return {"status": "empty", "key": key}
        doc = json.loads(body.decode("utf-8"))
        out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "data", "_postmortem")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "apk_local.json")
        old_gen = None
        if os.path.exists(out):
            try:
                old_gen = (json.load(open(out, encoding="utf-8")) or {}).get("generatedAt")
            except Exception:  # noqa: BLE001
                old_gen = None
        if old_gen and old_gen == doc.get("generatedAt"):
            return {"status": "same", "generatedAt": old_gen}
        open(out, "w", encoding="utf-8").write(json.dumps(doc, ensure_ascii=False, indent=1))
        if callable(log):
            log("✓ APK 本机复盘同步（%s）" % str(doc.get("tag") or ""))
        return {"status": "ok", "tag": doc.get("tag"),
                "generatedAt": doc.get("generatedAt")}
    except Exception as e:  # noqa: BLE001
        return {"status": "fail", "error": "%s: %s" % (type(e).__name__, e)}


def sync_holdings_if_changed(log=print):
    """检测 COS 最新手机数据包是否比本地镜像新（2026-09-18 用户需求：
    盘中推送前实时查看用户持仓是否变更，变更先同步再分析）。

    调用方：_publish_candidates._do_round 每轮推送前（10 分钟一轮，一次
    ListObjectsV2 轻量探测）。返回 (status, msg)，绝不抛异常：
      synced = 有新包，已下载落镜像，msg 含 real_positions 增/删/改摘要
      same   = 镜像已最新（或 COS 无包）
      skip   = COS 未配置（本地 exe/无密钥环境）
      fail   = 网络/解析失败（沿用旧镜像，不阻塞推送）
    """
    try:
        from cos_utils import configured
        cfg = load_cloud_config()
        if not configured(cfg):
            return "skip", "COS 未配置"
        # 2026-11-07：先消费 APK 后台选股即时上行 JSON，即便没有新 phone_*.zip 也同步。
        apk_stat = {}
        try:
            apk_stat = sync_apk_picks_latest(log=log) or {}
        except Exception:  # noqa: BLE001
            apk_stat = {}
        # 2026-11-14：APK 本机复盘上行（postmortem_local.json → data/_postmortem/apk_local.json）
        try:
            sync_apk_postmortem(log=log)
        except Exception:  # noqa: BLE001
            pass
        # 2026-11-19：APK 用户备选池新增即时上行（watchlist_latest.json → data/_watchlist.json）。
        # 与每日 ZIP 解耦：用户「添加股票」后 APK 立即 PUT 固定键，本轮守护就读到并合并。
        wl_stat = {}
        try:
            from _watchlist_sync import apply_from_cos as _wl_sync
            wl_stat = _wl_sync(cfg=cfg, log=log) or {}
        except Exception:  # noqa: BLE001
            wl_stat = {}
        apk_tail = ""
        if apk_stat.get("rows"):
            apk_tail = "；APK精选即时同步 +%d" % int(apk_stat["rows"])
        if wl_stat.get("status") == "synced":
            apk_tail += "；APK备选池 +%d" % int(wl_stat.get("added", 0))
        prefix = cfg["prefix"].strip("/") + "/"
        objs = [o for o in list_objects(cfg, prefix) if str(o.get("Key", "")).endswith(".zip")]
        if not objs:
            return "same", "COS 无数据包" + apk_tail
        remote = os.path.splitext(os.path.basename(objs[0]["Key"]))[0]
        local = latest_local_mirror()
        if local and remote <= local:
            return "same", "镜像已最新(%s)%s" % (local, apk_tail)
        old = {(str(p.get("account_id") or p.get("account") or "main"), str(p.get("stock_code"))): p for p in _positions_of(local)}
        save_one(cfg, objs[0], None)          # 下载最新包 → _records/cloud/<remote>/
        # 2026-11-06：新包落镜像后立即重建 PC 持仓（含账户分组/删除墓碑）。
        # 此前 sync_holdings_if_changed 只解包镜像，_holdings_sync --apply 无自动调用点，
        # 导致用户在 APK 清空 ID1/ID2 后 PC 的 data/_holdings.json 仍停留在旧包。
        rebuild_msg = ""
        try:
            from _holdings_mirror_apply import apply as _apply_mirror
            _, rebuild_msg = _apply_mirror(log=log)
        except Exception as _e:
            rebuild_msg = "持仓重建失败:" + type(_e).__name__
        # 2026-09-25 用户需求：APK 选股/做T记录一并归档到 data/apk_picks/，
        # 否则「手机选出来的票」永远进不了 PC 复盘。
        pick_stat = {}
        try:
            from _apk_picks import sync as _sync_picks
            pick_stat = _sync_picks() or {}
        except Exception:  # noqa: BLE001
            pick_stat = {}
        new = {(str(p.get("account_id") or p.get("account") or "main"), str(p.get("stock_code"))): p for p in _positions_of(remote)}
        added = [(new[k].get("stock_name") or k[1]) + "@" + k[0] for k in new if k not in old]
        removed = [(old[k].get("stock_name") or k[1]) + "@" + k[0] for k in old if k not in new]
        changed = []
        for k in new:
            if k in old and (new[k].get("quantity") != old[k].get("quantity")
                             or abs(float(new[k].get("avg_buy_price") or 0)
                                    - float(old[k].get("avg_buy_price") or 0)) > 1e-6):
                changed.append((new[k].get("stock_name") or k[1]) + "@" + k[0])
        parts = []
        if added:
            parts.append("新买 " + "、".join(added))
        if removed:
            parts.append("清仓 " + "、".join(removed))
        if changed:
            parts.append("调仓 " + "、".join(changed))
        tail = ("；".join(parts) or "持仓未变(其他表更新)") + apk_tail
        if pick_stat and not pick_stat.get("error"):
            n_o = pick_stat.get("strategy_trade_orders", 0)
            n_t = pick_stat.get("t_trade_records", 0)
            if n_o or n_t:
                tail += "；APK记录归档 选股+%d 做T+%d" % (n_o, n_t)
        msg = "实仓镜像已同步 → %s（%s）" % (remote, tail)
        if rebuild_msg:
            msg += "；" + rebuild_msg
        return "synced", msg
    except Exception as e:  # noqa: BLE001
        return "fail", "%s: %s" % (type(e).__name__, e)


def focus_key_of(cfg):
    """focus_key 解析：cloud_config.json → app_config.json → 默认值。"""
    key = (cfg.get("focus_key") or "").strip()
    if key:
        return key
    try:
        if os.path.exists(APP_CONFIG_PATH):
            with open(APP_CONFIG_PATH, encoding="utf-8") as f:
                key = ((json.load(f).get("cloud_sync") or {}).get("focus_key") or "").strip()
    except (OSError, ValueError):
        pass
    return key or DEFAULT_FOCUS_KEY


def download_focus(cfg, out_path, key_override=None):
    """下载 APK 上传的用户关注板块 JSON → data/user_focus_sectors.json。

    文件 schema：{"asof": "...", "sectors": [...], "stocks": [{"code","name","sector"}]}，
    由 smalltools/_etf_holdings.load_focus_sectors() 消费。
    """
    key = (key_override or focus_key_of(cfg)).strip("/")
    if not key:
        print("focus_key 未配置（--focus-key 可指定）")
        return False
    print("下载用户关注板块: COS %s" % key)
    status, _, body = request(cfg["secret_id"], cfg["secret_key"],
                              cfg["bucket"], cfg["region"], "get", "/" + key)
    if status != 200:
        print("关注板块下载失败 HTTP %s: %s" % (status, body.decode("utf-8", "replace")[:300]))
        return False
    try:
        d = json.loads(body.decode("utf-8"))
    except ValueError as e:
        print("关注板块文件不是合法 JSON：%s" % e)
        return False
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    secs = len(d.get("sectors") or [])
    stocks = len(d.get("stocks") or [])
    print("关注板块已下载 → %s（sectors=%d, stocks=%d, asof=%s）"
          % (out_path, secs, stocks, d.get("asof", "")))
    return True


def main():
    ap = argparse.ArgumentParser(description="下载手机上传的 COS 数据包")
    ap.add_argument("--max", type=int, default=1, help="下载最近 N 个包（默认 1）")
    ap.add_argument("--all", action="store_true", help="下载全部包")
    ap.add_argument("--merge", action="store_true",
                    help="汇总所有包到一个 cloud_export.json")
    ap.add_argument("--params", action="store_true",
                    help="顺带把 COS 上 backtest_params.json 下载回 assets")
    ap.add_argument("--focus", action="store_true",
                    help="下载用户关注板块 JSON 到 data/user_focus_sectors.json")
    ap.add_argument("--focus-key",
                    help="覆盖 focus_key（常与 --focus 组合；单独指定则只下载关注板块）")
    ap.add_argument("--apk-picks", action="store_true",
                    help="只同步 APK 后台选股即时上行的 apk_picks_latest.json")
    ap.add_argument("--prefix")
    ap.add_argument("--bucket")
    ap.add_argument("--region")
    ap.add_argument("--secret-id")
    ap.add_argument("--secret-key")
    ap.add_argument("--list-all", action="store_true",
                    help="列出桶上全部对象（核对市场库 db / 参数文件是否上传）")
    args = ap.parse_args()

    cfg = load_cloud_config()
    for k in ("prefix", "bucket", "region", "secret_id", "secret_key"):
        val = getattr(args, k.replace("_", "-"), None) or getattr(args, k, None)
        if val:
            cfg[k] = val
    require_config(cfg)

    if args.apk_picks:
        print("APK 精选即时同步:", sync_apk_picks_latest())
        sys.exit(0)

    if args.list_all:
        list_all(cfg, cfg.get("prefix", ""))
        sys.exit(0)

    # 仅下载关注板块（--focus-key 且未带 --focus）：不下载数据包
    focus_only = bool(args.focus_key) and not args.focus
    if focus_only:
        download_focus(cfg, FOCUS_OUT, key_override=args.focus_key)
        sys.exit(0)

    prefix = cfg["prefix"].strip("/") + "/"
    print("COS: %s  前缀 %s" % (cfg["bucket"], prefix))
    objs = list_objects(cfg, prefix)
    if not objs:
        print("未在 %s 下找到任何 phone_*.zip（先确认手机端已上传）。" % prefix)
        sys.exit(1)
    print("共 %d 个数据包，最近: %s" % (len(objs), objs[0]["Key"]))

    picked = objs if args.all else objs[:max(args.max, 1)]
    merge_all = {"packages": []} if args.merge else None
    for obj in picked:
        save_one(cfg, obj, merge_all)

    if args.merge and merge_all["packages"]:
        merge_path = os.path.join(RECORD_DIR, "cloud_export.json")
        with open(merge_path, "w", encoding="utf-8") as f:
            json.dump(merge_all, f, ensure_ascii=False, indent=1)
        print("已汇总 %d 个包 → %s" % (len(merge_all["packages"]), merge_path))

    if args.params:
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "app", "src", "main", "assets")
        download_params(cfg, os.path.join(assets_dir, "backtest_params.json"))

    if args.focus:
        download_focus(cfg, FOCUS_OUT, key_override=args.focus_key)


if __name__ == "__main__":
    main()
