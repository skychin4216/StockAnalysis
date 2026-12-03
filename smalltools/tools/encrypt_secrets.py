# -*- coding: utf-8 -*-
"""从本地明文密钥生成加密密文（可提交 git）。

读取：
  - keystore.properties（本地，含 tencent.secretId/secretKey + secret.masterKey）

输出：
  1. app/src/main/assets/data/secrets.enc
     base64( nonce || AES-GCM(json{"cloud_sync.secret_id":...,"cloud_sync.secret_key":...}) )
     App 端 DataConfig 启动时解密后覆盖 app_config.json 的同名空字段。
  2. AutoQuant/cloud_config.json
     secret_id/secret_key 置空，新增 secret_enc 字段（exe 端解密使用）。

用法：python smalltools/encrypt_secrets.py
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

import json
import os
import sys

ROOT = _ROOT
# 2026-09-20 修复：原为 `sys.path.insert(0, ROOT/AutoQuant)` +
# `from smalltools.util.secrets_util import ...` —— 但 ROOT/AutoQuant 里没有 smalltools 包，
# 直接跑本脚本必报 `ModuleNotFoundError: No module named 'smalltools'`。
# 改为把 `smalltools/` 本身加入 sys.path 并直接 import 模块。
sys.path.insert(0, os.path.join(ROOT, "smalltools"))
from util.secrets_util import encrypt_payload  # noqa: E402
KEYSTORE = os.path.join(ROOT, "keystore.properties")
SECRETS_ENC = os.path.join(ROOT, "app", "src", "main", "assets", "data", "secrets.enc")
EXE_CFG = os.path.join(ROOT, "AutoQuant", "cloud_config.json")


def _load_props(path):
    props = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            props[k.strip()] = v.strip()
    return props


def main():
    props = _load_props(KEYSTORE)
    sid = props.get("tencent.secretId", "").strip()
    sk = props.get("tencent.secretKey", "").strip()
    mk = props.get("secret.masterKey", "").strip()
    if not (sid and sk and mk):
        print("[FAIL] keystore.properties 缺少 tencent.secretId/tencent.secretKey/secret.masterKey")
        sys.exit(1)

    payload = json.dumps({
        "cloud_sync.secret_id": sid,
        "cloud_sync.secret_key": sk,
    }, ensure_ascii=False, separators=(",", ":"))
    enc = encrypt_payload(payload, mk)

    with open(SECRETS_ENC, "w", encoding="ascii") as f:
        f.write(enc)
    print("[OK] App secrets.enc ->", SECRETS_ENC, "len=", len(enc))

    if os.path.exists(EXE_CFG):
        with open(EXE_CFG, encoding="utf-8-sig") as f:
            cfg = json.load(f)
        cs = cfg.setdefault("cloud_sync", {})
        cs["secret_id"] = ""
        cs["secret_key"] = ""
        cs["secret_enc"] = enc
        with open(EXE_CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print("[OK] exe cloud_config.json updated")
    else:
        print("[WARN] not found:", EXE_CFG)
    print("[DONE]")


if __name__ == "__main__":
    main()
