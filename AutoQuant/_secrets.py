#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_secrets.py — AutoQuant 仓库机密文件的「加密入库」工具

背景
----
ai_keys.properties / cloud_config.json 内含真实凭证（腾讯云 secret_id/secret_key、
COS secret_master_key、豆包 api_key 等）。明文直接入库会随仓库泄露（本仓库 remote
是 GitHub，一次误推就永久留在历史里），但不入库又会导致换机器/重装后配置全丢。

做法
----
明文继续留在工作区（程序运行时直接读，**不受任何影响**），只把密文提交入库：

    ai_keys.properties   ->  ai_keys.properties.enc
    cloud_config.json    ->  cloud_config.json.enc

- 密文：AES-256-GCM（AEAD，自带完整性校验，篡改/文件互换都会被检测）
- 派生：scrypt(口令) -> 32B key，每个文件独立随机 salt/nonce
- 口令：优先环境变量 AQ_SECRET_PASSPHRASE，否则读 .secret_pass（已 gitignore）
        首次运行自动生成 32B 随机口令写入 .secret_pass
- AAD：绑定文件名，防止用 A 的密文冒充 B

用法
----
    python _secrets.py status     # 明文/密文状态一览
    python _secrets.py encrypt    # 明文 -> 密文（改过凭证后跑这个，再 git add *.enc）
    python _secrets.py decrypt    # 密文 -> 明文（换机器/重装后先跑这个）
    python _secrets.py check      # 校验密文可解密、且与当前明文一致

⚠️ .secret_pass 必须离线备份（密码管理器/私密笔记）。丢失后密文无法恢复，
    只能重新去腾讯云/火山控制台补发凭证。

依赖：cryptography（已在 requirements-ai.txt）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

ROOT = Path(__file__).resolve().parent
MAGIC = "AQ-SECRETS-1"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 16384, 8, 1
PASS_FILE = ROOT / ".secret_pass"
ENV_PASS = "AQ_SECRET_PASSPHRASE"

# 受管文件清单（新增机密文件时往这里加一行即可）
MANAGED = ("ai_keys.properties", "cloud_config.json")


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _derive(passphrase: bytes, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase)


def load_passphrase(create: bool = True) -> bytes:
    """取口令：环境变量 > .secret_pass；都没有时（create=True）自动生成。"""
    env = os.environ.get(ENV_PASS)
    if env:
        return env.encode("utf-8")
    if PASS_FILE.exists():
        return PASS_FILE.read_text(encoding="utf-8").strip().encode("utf-8")
    if not create:
        raise SystemExit(
            "缺少口令：未设置环境变量 %s，也不存在 %s" % (ENV_PASS, PASS_FILE.name)
        )
    pw = _b64e(os.urandom(32))
    PASS_FILE.write_text(pw + "\n", encoding="utf-8")
    try:
        os.chmod(PASS_FILE, 0o600)
    except OSError:
        pass
    print("[secrets] 已生成新口令 -> %s" % PASS_FILE.name)
    print("          ⚠️ 请离线备份该文件；丢失后密文不可恢复，只能重新补发凭证。")
    return pw.encode("utf-8")


def encrypt_file(name: str, passphrase: bytes) -> str:
    src = ROOT / name
    if not src.exists():
        return "skip(无明文)"
    data = src.read_bytes()
    salt, nonce = os.urandom(16), os.urandom(12)
    key = _derive(passphrase, salt)
    ct = AESGCM(key).encrypt(nonce, data, name.encode("utf-8"))
    env = {
        "magic": MAGIC,
        "algorithm": "AES-256-GCM",
        "kdf": {"name": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": _b64e(salt)},
        "nonce": _b64e(nonce),
        "name": name,
        "plain_bytes": len(data),
        # HMAC(派生key, 明文)：只有持口令者能校验，不泄露明文任何信息
        "plain_hmac": hmac.new(key, data, hashlib.sha256).hexdigest(),
        "ciphertext": _b64e(ct),
    }
    out = ROOT / (name + ".enc")
    out.write_text(json.dumps(env, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return "ok(%d B)" % len(data)


def decrypt_file(name: str, passphrase: bytes, write: bool = True) -> bytes:
    enc = ROOT / (name + ".enc")
    if not enc.exists():
        raise SystemExit("缺少密文 %s，无法解密" % enc.name)
    env = json.loads(enc.read_text(encoding="utf-8"))
    if env.get("magic") != MAGIC:
        raise SystemExit("%s 不是本工具生成的密文（magic=%r）" % (enc.name, env.get("magic")))
    if env.get("name") != name:
        raise SystemExit("%s 内记录的文件名是 %r（疑似文件被互换）" % (enc.name, env.get("name")))
    kdf = env["kdf"]
    key = Scrypt(
        salt=_b64d(kdf["salt"]), length=32, n=kdf["n"], r=kdf["r"], p=kdf["p"]
    ).derive(passphrase)
    try:
        data = AESGCM(key).decrypt(_b64d(env["nonce"]), _b64d(env["ciphertext"]), name.encode("utf-8"))
    except Exception as exc:  # InvalidTag
        raise SystemExit("解密失败（口令不对或密文被篡改）：%s: %s" % (enc.name, exc))
    if hmac.new(key, data, hashlib.sha256).hexdigest() != env.get("plain_hmac"):
        raise SystemExit("完整性校验失败：%s 内容与入库时不一致" % enc.name)
    if write:
        (ROOT / name).write_bytes(data)
    return data


def _status() -> None:
    print("仓库: %s" % ROOT)
    print("口令: 环境变量%s / 口令文件%s" % (
        "已设置" if os.environ.get(ENV_PASS) else "未设置",
        "存在" if PASS_FILE.exists() else "缺失",
    ))
    print("-" * 62)
    for name in MANAGED:
        plain, enc = ROOT / name, ROOT / (name + ".enc")
        pinfo = "%7d B  %s" % (plain.stat().st_size, _ts(plain)) if plain.exists() else "   --    (无明文)"
        einfo = "%7d B  %s" % (enc.stat().st_size, _ts(enc)) if enc.exists() else "   --    (无密文)"
        print("%-24s 明文 %s" % (name, pinfo))
        print("%-24s 密文 %s" % ("", einfo))


def _ts(p: Path) -> str:
    import datetime

    return datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")


def main(argv: list) -> int:
    cmd = (argv[1] if len(argv) > 1 else "status").lower()
    if cmd == "status":
        _status()
        return 0
    if cmd in ("encrypt", "enc"):
        pw = load_passphrase()
        for name in MANAGED:
            print("  %-24s -> %s.enc  %s" % (name, name, encrypt_file(name, pw)))
        return 0
    if cmd in ("decrypt", "dec"):
        pw = load_passphrase(create=False)
        for name in MANAGED:
            data = decrypt_file(name, pw)
            print("  %-24s <- %s.enc  ok(%d B，已还原明文)" % (name, name, len(data)))
        return 0
    if cmd == "check":
        pw = load_passphrase(create=False)
        bad = 0
        for name in MANAGED:
            plain = ROOT / name
            if not plain.exists():
                print("  %-24s 跳过（本地无明文）" % name)
                continue
            got = decrypt_file(name, pw, write=False)
            same = got == plain.read_bytes()
            print("  %-24s %s" % (name, "一致 ✓" if same else "不一致 ✗（本地明文已被改动，需重跑 encrypt）"))
            bad += 0 if same else 1
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
