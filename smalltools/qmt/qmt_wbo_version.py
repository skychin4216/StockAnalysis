# -*- coding: utf-8 -*-
"""QMT WBO 版本台账（2026-12-09）。

## 为什么需要它

`D:/QMT/python/WBO.py` 是 **单行纯 base64 密文**（86KB，无任何 Python 语法），
**不能在里面加 `#` 注释**（QMT 解码会直接失败）。所以版本信息只能放在**伴随文件**里：

  · `D:/QMT/python/WBO.version.json` —— 密文 sha256 / 字节数 / mtime / 来源 commit + 历史
  · `D:/QMT/python/WBO.sha256`       —— 一行 `<sha256>  WBO.py`，可 `sha256sum -c` 校验
  · `D:/QMT/python/WBO_versions/`    —— 每次部署前的密文副本（文件名带时间 + sha 前 8 位）

明文源 `core/qmt/WBO.py` 自身在行头有「WBO 版本台账」注释块（可改），
本脚本会把两边指纹对上，方便判断「QMT 里跑的到底是哪一版」。

用法：
    python smalltools/qmt/qmt_wbo_version.py            # 只打印比对结果
    python smalltools/qmt/qmt_wbo_version.py --write    # 写伴随文件 + 备份密文
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLAIN = os.path.join(ROOT, "core", "qmt", "WBO.py")
ENC = r"D:\QMT\python\WBO.py"
ENC_DIR = os.path.dirname(ENC)
META = os.path.join(ENC_DIR, "WBO.version.json")
SHA_TXT = os.path.join(ENC_DIR, "WBO.sha256")
BACKUP_DIR = os.path.join(ENC_DIR, "WBO_versions")


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "?"


def collect() -> dict:
    out = {"checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    if os.path.isfile(PLAIN):
        raw = open(PLAIN, "rb").read()
        txt = raw.decode("utf-8", errors="replace")
        out["plain"] = {
            "path": os.path.relpath(PLAIN, ROOT),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "lines": raw.count(b"\n") + 1,
            "funcs": len(re.findall(r"^def\s+\w+", txt, re.M)),
            "repo_head": _git_head(),
        }
    if os.path.isfile(ENC):
        out["encrypted"] = {
            "path": ENC,
            "sha256": _sha(ENC),
            "bytes": os.path.getsize(ENC),
            "mtime": datetime.datetime.fromtimestamp(
                os.path.getmtime(ENC)).strftime("%Y-%m-%d %H:%M:%S"),
        }
    else:
        out["encrypted"] = {"path": ENC, "missing": True}
    out["note"] = ("WBO.py 是 base64 密文，不能加注释；版本回溯看本文件 + WBO_versions/。"
                   "与明文 core/qmt/WBO.py 的 sha256 不同即为「QMT 里跑的是另一版」。")
    return out


def write_backup(info: dict) -> str | None:
    enc = info.get("encrypted") or {}
    if enc.get("missing"):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    tag = str(enc.get("mtime") or "").replace("-", "").replace(":", "").replace(" ", "_")[:15]
    name = "WBO_%s_%s.py" % (tag, str(enc.get("sha256") or "")[:8])
    dst = os.path.join(BACKUP_DIR, name)
    if not os.path.exists(dst):
        shutil.copy2(ENC, dst)
    return dst


def main():
    ap = argparse.ArgumentParser(description="QMT WBO 版本台账（密文不可改，信息写伴随文件）")
    ap.add_argument("--write", action="store_true", help="写 WBO.version.json / WBO.sha256 并备份密文")
    ap.add_argument("--no-backup", action="store_true", help="跳过 WBO_versions/ 备份")
    a = ap.parse_args()

    info = collect()
    print(json.dumps(info, ensure_ascii=False, indent=1))
    if not a.write:
        return 0

    old = {}
    if os.path.isfile(META):
        try:
            old = json.load(open(META, encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
    history = list(old.get("history") or [])
    cur = (info.get("encrypted") or {}).get("sha256") or ""
    if not history or history[-1].get("encrypted_sha256") != cur:
        history.append({
            "at": info["checked_at"],
            "encrypted_sha256": cur,
            "encrypted_bytes": (info.get("encrypted") or {}).get("bytes"),
            "plain_sha256": (info.get("plain") or {}).get("sha256"),
            "repo_head": (info.get("plain") or {}).get("repo_head"),
        })
    doc = dict(info)
    doc["history"] = history[-20:]
    os.makedirs(ENC_DIR, exist_ok=True)
    with open(META, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    if cur:
        with open(SHA_TXT, "w", encoding="utf-8") as f:
            f.write("%s  WBO.py\n" % cur)
    bk = None if a.no_backup else write_backup(info)
    print("\n已写 %s\n已写 %s" % (META, SHA_TXT))
    if bk:
        print("密文副本 %s" % bk)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
