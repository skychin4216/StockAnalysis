# -*- coding: utf-8 -*-
"""上传拟合参数到 COS（2026-11-23）。

上传内容：
1. data/params/wave_profiles/**（板块/走势/全局参数）
2. data/_stats/deep_final_bt.json（深度回测结果）
3. data/_stats/wave_sector_atr_fit.json（板块ATR参数）
4. data/_stats/kechuang_gate_verify.json（科创50闸门验证）
5. data/_stats/exit_rules_bt.json（卖出规则对比）

COS key 前缀：quant_params/20261123/
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()

from cloud import cos_utils 

PREFIX = 'quant_params/20261123/'
FILES = [
    ('data/params/wave_profiles/index.json', 'wave_profiles_index.json'),
    ('data/_stats/deep_final_bt.json', 'deep_final_bt.json'),
    ('data/_stats/wave_sector_atr_fit.json', 'wave_sector_atr_fit.json'),
    ('data/_stats/kechuang_gate_verify.json', 'kechuang_gate_verify.json'),
    ('data/_stats/exit_rules_bt.json', 'exit_rules_bt.json'),
]


def _put_bytes(cfg, key, body, ctype='application/json'):
    # 2026-11-23：key 含中文（板块名）必须 RFC3986 编码，否则 urllib putrequest 抛 ascii 错
    uri = '/' + cos_utils._url_encode(key.lstrip('/'), keep_slash=True)
    status, headers, resp = cos_utils.request(
        cfg['secret_id'], cfg['secret_key'], cfg['bucket'], cfg['region'],
        'put', uri,
        http_headers={'content-type': ctype, 'content-length': str(len(body))},
        body=body)
    ok = 200 <= int(status) < 300
    print('  %s %s (%d 字节) status=%s' % ('✅' if ok else '❌', key, len(body), status))
    if not ok:
        try:
            print('     resp:', resp.decode('utf-8', 'replace')[:200])
        except Exception:
            pass
    return ok


def main():
    cfg = cos_utils.load_cloud_config()
    if not cos_utils.configured(cfg):
        print('❌ COS 未配置（bucket/secret_id/secret_key 缺失），跳过上传')
        return False
    print('COS bucket=%s region=%s' % (cfg.get('bucket'), cfg.get('region')))
    n_ok = 0
    n_all = 0
    # ① 单文件
    for rel, remote in FILES:
        fp = os.path.join(ROOT, rel)
        if not os.path.exists(fp):
            print('  ⚠️ 跳过（不存在）%s' % rel)
            continue
        n_all += 1
        body = open(fp, 'rb').read()
        if _put_bytes(cfg, PREFIX + remote, body):
            n_ok += 1
    # (2) wave_profiles dir
    name_map = {}
    pdir = os.path.join(ROOT, 'data', 'params', 'wave_profiles')
    for sub in ('sector', 'style'):
        d = os.path.join(pdir, sub)
        if not os.path.isdir(d):
            continue
        for idx, fn in enumerate(sorted(os.listdir(d))):
            if not fn.endswith('.json'):
                continue
            fp = os.path.join(d, fn)
            key = 'profile_%s_%02d.json' % (sub, idx)
            name_map[key] = '%s/%s' % (sub, fn)
            n_all += 1
            body = open(fp, 'rb').read()
            if _put_bytes(cfg, PREFIX + key, body):
                n_ok += 1
    # ③ 上传清单（供APK按图索骥）
    manifest = {'updated': '2026-11-23', 'prefix': PREFIX,
                'files': [r for _, r in FILES], 'profile_map': name_map}
    body = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
    n_all += 1
    if _put_bytes(cfg, PREFIX + 'manifest.json', body):
        n_ok += 1

    print('\n上传完成 %d/%d' % (n_ok, n_all))
    return n_ok == n_all


if __name__ == '__main__':
    main()
