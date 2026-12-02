"""把自动交易「量化持仓仓库」上传到 COS，供 APK 量化持仓 tab 消费。

PC 写 data/_quant_holdings.json（account=quant_auto，即 APK 的 pc 精选账户，字段与 real_positions 同构）；
APK CloudSyncManager.downloadQuantHoldings 下载并并入 real_positions 的 quant_auto 账户（pc 精选），绕过 refine() 直接 upsert。

key: stockanalysis/quant/quant_holdings.json（覆盖最新一份）。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # core/records -> repo root
_SMALL = os.path.join(_ROOT, "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)

HOLDINGS_FILE = os.path.join(_ROOT, "data", "_quant_holdings.json")
QUANT_KEY = "stockanalysis/quant/quant_holdings.json"


def upload_quant_holdings(path=HOLDINGS_FILE, key=QUANT_KEY):
    if not os.path.exists(path):
        return False, "量化持仓仓库不存在（先跑 auto_trader）"
    from cloud.cos_utils import load_cloud_config, configured, request
    cfg = load_cloud_config()
    if not configured(cfg):
        return False, "COS 未配置（app_config.json cloud_sync 区块缺失 bucket/密钥）"
    body = open(path, "rb").read()
    host = "%s.cos.%s.myqcloud.com" % (cfg["bucket"], cfg["region"])
    st, _hd, bd = request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "put", "/" + key,
        http_headers={"host": host, "content-type": "application/json"},
        body=body)
    if st in (200, 204):
        return True, "已上传量化持仓 %d 字节 (key=%s)" % (len(body), key)
    return False, "COS 上传失败 HTTP %s: %s" % (st, bd[:200].decode("utf-8", "ignore"))
