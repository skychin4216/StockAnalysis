# -*- coding: utf-8 -*-
"""
把拟合后的 App 参数（backtest_params.json）上传到腾讯云 COS params_key，
供手机端「参数同步」下载后直接导入生效（无需重装 APK）。
========================================================================
用法：
    python cloudsync/cloud_upload_params.py
    python cloudsync/cloud_upload_params.py --file data/params/backtest_params.json
    python cloudsync/cloud_upload_params.py --file out.json --key stockanalysis/params/backtest_params.json
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import cos_utils  # noqa: E402
except ImportError:  # PyInstaller frozen：收集为 cloudsync 包
    from cloudsync import cos_utils  # noqa: E402


def upload_params_file(cfg, path, key=None, keep_timestamped=True):
    """上传本地 JSON 到 COS params_key（或指定 key），并保留一份带时间戳的历史副本。

    - 固定 key（params_key）始终指向「最新参数」，App 参数同步下载的就是它；
    - 时间戳副本（如 backtest_params_20260821_013015.json）用于留档追溯。

    Returns:
        (ok: bool, detail: str)
    """
    key = key or cfg["params_key"]
    if not os.path.exists(path):
        return False, "文件不存在: %s" % path
    with open(path, encoding="utf-8") as f:
        body = f.read().encode("utf-8")
    headers = {
        "content-type": "application/json",
        "content-length": str(len(body)),
    }

    def _put(target):
        status, _, resp_body = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + target, http_headers=headers, body=body, timeout=120)
        if status in (200, 204):
            return True, "上传成功: cos://%s/%s (%d bytes)" % (cfg["bucket"], target, len(body))
        return False, "上传失败 HTTP %s: %s" % (status, resp_body[:500].decode("utf-8", "replace"))

    ok, detail = _put(key)
    if not ok:
        return ok, detail
    if keep_timestamped:
        base, ext = os.path.splitext(key)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        ok2, detail2 = _put("%s_%s%s" % (base, ts, ext or ".json"))
        detail += "；历史副本 %s" % detail2
    return True, detail


def main():
    p = argparse.ArgumentParser(description="上传 App 参数到腾讯云 COS")
    p.add_argument("--file", default="", help="待上传 JSON 路径（默认 data/params/backtest_params.json）")
    p.add_argument("--key", default="", help="覆盖 COS 对象 key（默认读配置 params_key）")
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

    path = args.file or os.path.join(cos_utils.data_dir(), "params", "backtest_params.json")
    ok, detail = upload_params_file(cfg, path, args.key or None)
    print(detail)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
