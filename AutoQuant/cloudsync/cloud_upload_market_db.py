# -*- coding: utf-8 -*-
"""
把 PC 端公共市场库（data/market_data.db，K线+公告）上传到腾讯云 COS，
供 App 端「云端同步行情库」下载后用 Room 直接读取，免去逐日联网拉取。
========================================================================
用法：
    python cloudsync/cloud_upload_market_db.py
    python cloudsync/cloud_upload_market_db.py --file ../data/market_data.db
    python cloudsync/cloud_upload_market_db.py --key stockanalysis/db/market_data.db
"""
import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import cos_utils  # noqa: E402
except ImportError:  # PyInstaller frozen：收集为 cloudsync 包
    from cloudsync import cos_utils  # noqa: E402

# 默认 key：与 App 端 CloudSyncManager 的 db_key 保持一致
DEFAULT_DB_KEY = "stockanalysis/db/market_data.db"


def upload_market_db(cfg, path, key=None, keep_timestamped=True):
    """上传本地 market_data.db 到 COS。

    - 固定 key（db_key）始终指向「最新市场库」，App 下载的就是它；
    - 时间戳副本用于留档（文件较大，默认开启，可关闭）。

    Returns:
        (ok: bool, detail: str)
    """
    # 2026-11-15 用户硬口径：>1MB 大文件（行情库 ~170MB）不再上传 COS，上传/下载双向都停。
    # 改用 USB 直连：`python smalltools/push_bigfile.py db`
    return False, (
        "已停用 COS 上传（2026-11-15，>1MB 省钱口径）：请改用 USB 直连 "
        "python smalltools/push_bigfile.py db；APK 下载页已改为只从 push 目录读取")
    key = key or cfg.get("db_key") or DEFAULT_DB_KEY
    if not os.path.exists(path):
        return False, "文件不存在: %s" % path
    with open(path, "rb") as f:
        body = f.read()
    headers = {
        "content-type": "application/octet-stream",
        "content-length": str(len(body)),
    }

    def _put(target):
        status, _, resp_body = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + target, http_headers=headers, body=body, timeout=600)
        if status in (200, 204):
            return True, "上传成功: cos://%s/%s (%.1f MB)" % (
                cfg["bucket"], target, len(body) / 1048576.0)
        return False, "上传失败 HTTP %s: %s" % (status, resp_body[:500].decode("utf-8", "replace"))

    ok, detail = _put(key)
    if not ok:
        return ok, detail
    if keep_timestamped:
        base, ext = os.path.splitext(key)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        ok2, detail2 = _put("%s_%s%s" % (base, ts, ext or ".db"))
        detail += "；历史副本 %s" % detail2
    return True, detail


def default_market_db_path():
    """默认市场库路径：StockAnalysis/data/market_data.db（AutoQuant 上级目录）。"""
    src_root = cos_utils.base_dir()  # AutoQuant 根
    cands = [
        os.path.join(src_root, "data", "market_data.db"),          # AutoQuant/data
        os.path.join(os.path.dirname(src_root), "data", "market_data.db"),  # StockAnalysis/data
    ]
    for p in cands:
        if os.path.exists(p):
            return p
    return cands[0]


def main():
    p = argparse.ArgumentParser(description="上传公共市场库到腾讯云 COS")
    p.add_argument("--file", default="", help="待上传 db 路径（默认自动探测）")
    p.add_argument("--key", default="", help="覆盖 COS 对象 key（默认 stockanalysis/db/market_data.db）")
    p.add_argument("--no-timestamp", action="store_true", help="不保留时间戳历史副本")
    p.add_argument("--bucket", default="")
    p.add_argument("--region", default="")
    p.add_argument("--secret-id", default="")
    p.add_argument("--secret-key", default="")
    args = p.parse_args()

    cfg = cos_utils.load_cloud_config()
    for k, attr in (("bucket", "bucket"), ("region", "region"),
                    ("secret_id", "secret_id"), ("secret_key", "secret_key")):
        v = getattr(args, attr, "")
        if v:
            cfg[k] = v
    cos_utils.require_config(cfg)

    path = args.file or default_market_db_path()
    ok, detail = upload_market_db(cfg, path, args.key or None,
                                  keep_timestamped=not args.no_timestamp)
    print(detail)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
