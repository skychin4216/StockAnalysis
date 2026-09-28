# -*- coding: utf-8 -*-
"""
从腾讯云 COS 下载手机端上传的数据包，用于 PC 端回溯对比。
========================================================================
用法示例：
    python cloudsync/cloud_download.py --max 7
    python cloudsync/cloud_download.py --max 7 --merge
    python cloudsync/cloud_download.py --params          # 只下载最新参数文件

输出：
    data/cloud_records/<phone_时间戳>/data.json   （解压后的数据包）
    data/cloud_records/merged.json                （--merge 合并全部已下载包）
    data/params/backtest_params.json              （--params）
"""
import argparse
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import cos_utils  # noqa: E402
except ImportError:  # PyInstaller frozen：收集为 cloudsync 包
    from cloudsync import cos_utils  # noqa: E402

# 数据包内 data.json 的字段（与 App CloudSyncManager 打包键一致）
TABLE_KEYS = (
    "strategy_trade_orders",     # 策略订单（卖出记录）
    "t_trade_records",           # 做T记录
    "daily_backtest",            # 每日回溯结果
    "daily_period_selection",    # 每日周期选股
    "fit_params_history",        # App 端拟合参数历史
    "t_trade_recommendations",   # 做T推荐
    "real_holdings",             # 真实持仓
    "holding_returns",           # 持仓收益
)


def list_packages(cfg, prefix=None):
    """列出 COS 下所有 phone_*.zip 对象，按时间倒序（最新在前）。"""
    prefix = prefix or cfg.get("prefix", "")
    params = {"prefix": prefix}
    _, _, body = cos_utils.request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "get", "/", http_params=params)
    text = body.decode("utf-8", errors="replace")
    import xml.etree.ElementTree as ET
    root = ET.fromstring(text)
    if root.tag.rsplit("}", 1)[-1] == "Error":
        code = root.findtext("{http://www.w3.org/2005/08/29}Code") or root.findtext("Code")
        msg = root.findtext("{http://www.w3.org/2005/08/29}Message") or root.findtext("Message")
        raise SystemExit("COS 返回错误 %s: %s" % (code, msg))
    objs = []
    try:
        for c in root.iter():
            tag = c.tag.rsplit("}", 1)[-1]
            if tag != "Contents":
                continue
            key = c.findtext("{http://www.w3.org/2005/08/29}Key") or c.findtext("Key")
            size = c.findtext("{http://www.w3.org/2005/08/29}Size")
            if key is None:
                continue
            objs.append({"Key": key, "Size": int(size or 0),
                         "name": key.rsplit("/", 1)[-1]})
    except Exception:
        print("解析 COS 对象列表失败：")
        print(text[:2000])
        sys.exit(1)
    objs.sort(key=lambda o: o["Key"], reverse=True)
    return objs


def download_object(cfg, key, dest_path, timeout=120):
    """下载单个对象到 dest_path。"""
    os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
    status, _, body = cos_utils.request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "get", "/" + key, timeout=timeout)
    if status != 200:
        print("下载失败 %s -> HTTP %s" % (key, status))
        return False
    with open(dest_path, "wb") as f:
        f.write(body)
    return True


def extract_data_json(zip_path, out_dir):
    """解压 ZIP，把 data.json 写到 out_dir/data.json。"""
    os.makedirs(out_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        if "data.json" in zf.namelist():
            zf.extract("data.json", out_dir)
            return os.path.join(out_dir, "data.json")
        names = [n for n in zf.namelist() if n.endswith(".json")]
        if not names:
            return None
        zf.extract(names[0], out_dir)
        return os.path.join(out_dir, names[0])


def save_package(cfg, obj, records_dir):
    """下载并解压一个数据包，返回 data.json 路径。"""
    name = obj["name"]
    tmp_zip = os.path.join(records_dir, "_tmp_" + name)
    if not download_object(cfg, obj["Key"], tmp_zip):
        if os.path.exists(tmp_zip):
            os.remove(tmp_zip)
        return None
    out_dir = os.path.join(records_dir, name[:-4])  # 去掉 .zip
    data_json = extract_data_json(tmp_zip, out_dir)
    if os.path.exists(tmp_zip):
        os.remove(tmp_zip)
    return data_json


def merge_all(records_dir, out_path):
    """把全部已下载包的 data.json 合并为一个 merged.json（按时间戳升序）。"""
    merged = {}
    for folder in sorted(os.listdir(records_dir)):
        if folder.startswith("_") or not os.path.isdir(os.path.join(records_dir, folder)):
            continue
        dj = os.path.join(records_dir, folder, "data.json")
        if not os.path.exists(dj):
            continue
        with open(dj, encoding="utf-8") as f:
            data = json.load(f)
        for k in TABLE_KEYS:
            items = data.get(k) or []
            if not isinstance(items, list):
                continue
            existing = merged.setdefault(k, {})
            for it in items:
                date = it.get("date") or it.get("tradeDate") or it.get("ts")
                if date:
                    existing[str(date)] = it
                else:
                    existing.setdefault("_extra", []).append(it)
    for k, v in list(merged.items()):
        if isinstance(v, dict):
            extra = v.pop("_extra", [])
            merged[k] = list(v.values()) + extra
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    print("已合并 %d 个字段 -> %s" % (len(merged), out_path))
    return merged


def cmd_download(args, cfg):
    cos_utils.require_config(cfg)
    records_dir = os.path.join(cos_utils.data_dir(), "cloud_records")
    os.makedirs(records_dir, exist_ok=True)

    if args.params:
        key = cfg["params_key"]
        out = args.out or os.path.join(cos_utils.data_dir(), "params", "backtest_params.json")
        if download_object(cfg, key, out):
            print("已下载参数 -> %s" % out)
        else:
            print("参数下载失败（可能尚未上传过）：%s" % key)
        return 0 if os.path.exists(out) else 1

    objs = list_packages(cfg)
    if not objs:
        print("COS 上暂无数据包（prefix=%s）" % cfg["prefix"])
        return 0
    if args.max and args.max > 0:
        objs = objs[:args.max]
    print("发现 %d 个数据包，下载前 %d 个：" % (len(objs), len(objs)))
    for o in objs:
        print("  %s  (%s KB)" % (o["Key"], o["Size"] // 1024))

    saved = 0
    for o in objs:
        if args.dry_run:
            print("[DRY-RUN] 跳过下载 %s" % o["Key"])
            continue
        dj = save_package(cfg, o, records_dir)
        if dj:
            saved += 1
            print("  已解压 -> %s" % dj)
        else:
            print("  下载失败 -> %s" % o["Key"])

    if args.merge and saved:
        merge_all(records_dir, os.path.join(cos_utils.data_dir(), "cloud_records", "merged.json"))
    print("完成：下载 %d 个数据包。" % saved)
    return 0


def main():
    p = argparse.ArgumentParser(description="从腾讯云 COS 下载手机端数据包")
    p.add_argument("--max", type=int, default=0, help="最多下载最近 N 个数据包（默认全部）")
    p.add_argument("--merge", action="store_true", help="下载后合并为 merged.json")
    p.add_argument("--params", action="store_true", help="只下载最新参数文件")
    p.add_argument("--out", default="", help="参数文件输出路径（--params 时生效）")
    p.add_argument("--prefix", default="", help="覆盖 COS 对象前缀")
    p.add_argument("--dry-run", action="store_true", help="只列不下载")
    p.add_argument("--bucket", "--bucket", default="")
    p.add_argument("--region", default="")
    p.add_argument("--secret-id", default="")
    p.add_argument("--secret-key", default="")
    args = p.parse_args()

    cfg = cos_utils.load_cloud_config()
    for k, attr in (("bucket", "bucket"), ("region", "region"),
                    ("secret_id", "secret_id"), ("secret_key", "secret_key")):
        v = getattr(args, attr, "") or getattr(args, attr.replace("_", "-"), "")
        if v:
            cfg[k] = v
    if args.prefix:
        cfg["prefix"] = args.prefix
    sys.exit(cmd_download(args, cfg))


if __name__ == "__main__":
    main()
