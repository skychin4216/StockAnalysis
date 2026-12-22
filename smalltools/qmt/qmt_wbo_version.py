# -*- coding: utf-8 -*-
"""QMT WBO 版本台账（2026-12-09）。

## 为什么需要它

`D:/QMT/python/WBO.py` 与 `D:/QMT/python/WBO_Meta.py` 都是 **单行纯 base64 密文**
（无任何 Python 语法），**不能在里面加 `#` 注释**（QMT 解码会直接失败）。
所以版本信息只能放在**伴随文件**里，每个目标一套：

  · `<名>.version.json` —— 密文 sha256 / 字节数 / mtime / 来源 commit + 历史
  · `<名>.sha256`       —— 一行 `<sha256>  <文件名>`，可 `sha256sum -c` 校验
  · `WBO_versions/`     —— 每次部署前的密文副本（文件名带名字 + 时间 + sha 前 8 位）

明文源 `core/qmt/WBO.py` / `core/qmt/WBO_Meta.py` 自身在行头有「版本台账」注释块（可改），
本脚本会把两边指纹对上，方便判断「QMT 里跑的到底是哪一版」。

⚠ 大小写：D 盘磁盘上的实际文件名是 `WBO_META.py`，Windows 不区分大小写，
本脚本统一按 `WBO_Meta.py`（与仓库明文同名）记录。

用法：
    python smalltools/qmt/qmt_wbo_version.py            # 只打印比对结果
    python smalltools/qmt/qmt_wbo_version.py --write    # 写伴随文件 + 备份密文
    python smalltools/qmt/qmt_wbo_version.py --only WBO_Meta --write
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
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TOOLS_Q = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _TOOLS_Q not in sys.path:
    sys.path.insert(0, _TOOLS_Q)
try:
    from util import bootstrap as _bsq
    ENC_DIR = os.path.join(_bsq.qmt_root(), 'python')
except Exception:  # noqa: BLE001
    ENC_DIR = r'D:\QMT\python'
BACKUP_DIR = os.path.join(ENC_DIR, "WBO_versions")

TARGETS = [
    {
        "tag": "WBO",
        "plain": os.path.join(ROOT, "core", "qmt", "WBO.py"),
        "enc": os.path.join(ENC_DIR, "WBO.py"),
        "note": ("WBO.py 是 base64 密文，不能加注释；版本回溯看本文件 + WBO_versions/。"
                 "与明文 core/qmt/WBO.py 的 sha256 不同即为「QMT 里跑的是另一版」。"),
    },
    {
        "tag": "WBO_Meta",
        "plain": os.path.join(ROOT, "core", "qmt", "WBO_Meta.py"),
        "enc": os.path.join(ENC_DIR, "WBO_Meta.py"),
        "note": ("WBO_Meta.py 是 base64 密文（磁盘实际名 WBO_META.py），不能加注释；"
                 "版本回溯看本文件 + WBO_versions/。与明文 core/qmt/WBO_Meta.py 的 "
                 "sha256 不同即为「QMT 里跑的是另一版」。"),
    },
    {
        "tag": "WBO_CB",
        "plain": os.path.join(ROOT, "core", "qmt", "WBO_CB.py"),
        "enc": os.path.join(ENC_DIR, "WBO_CB.py"),
        "note": ("WBO_CB.py = 可转债 T+0 决策策略，默认观察；密文部署后版本回溯看本文件。"
                 "版本号纪律（2026-12-14 用户口径）：**只有内容真的改了才升版本号**，"
                 "三个策略各自独立记录，不再要求 WBO / WBO_Meta / WBO_CB 三者一致；"
                 "没改动的策略不要为了对齐而硬升版。"),
    },
]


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


def collect(t: dict) -> dict:
    out = {"checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    plain = t["plain"]
    if os.path.isfile(plain):
        raw = open(plain, "rb").read()
        txt = raw.decode("utf-8", errors="replace")
        out["plain"] = {
            "path": os.path.relpath(plain, ROOT).replace("\\", "/"),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "lines": raw.count(b"\n") + (0 if raw.endswith(b"\n") else 1),
            "funcs": len(re.findall(r"^def\s+\w+", txt, re.M)),
            "repo_head": _git_head(),
        }
    else:
        out["plain"] = {"path": os.path.relpath(plain, ROOT).replace("\\", "/"), "missing": True}
    enc = t["enc"]
    if os.path.isfile(enc):
        out["encrypted"] = {
            "path": enc,
            "sha256": _sha(enc),
            "bytes": os.path.getsize(enc),
            "mtime": datetime.datetime.fromtimestamp(
                os.path.getmtime(enc)).strftime("%Y-%m-%d %H:%M:%S"),
        }
    else:
        out["encrypted"] = {"path": enc, "missing": True}
    out["note"] = t["note"]
    return out


def _paths(t: dict) -> tuple[str, str]:
    return (os.path.join(ENC_DIR, t["tag"] + ".version.json"),
            os.path.join(ENC_DIR, t["tag"] + ".sha256"))


def write_backup(t: dict, info: dict) -> str | None:
    enc = info.get("encrypted") or {}
    if enc.get("missing"):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    tag = str(enc.get("mtime") or "").replace("-", "").replace(":", "").replace(" ", "_")[:15]
    name = "%s_%s_%s.py" % (t["tag"], tag, str(enc.get("sha256") or "")[:8])
    dst = os.path.join(BACKUP_DIR, name)
    if not os.path.exists(dst):
        shutil.copy2(t["enc"], dst)
    return dst


def handle(t: dict, write: bool, backup: bool) -> None:
    info = collect(t)
    print("=== %s ===" % t["tag"])
    print(json.dumps(info, ensure_ascii=False, indent=1))
    if not write:
        return

    meta_path, sha_path = _paths(t)
    old = {}
    if os.path.isfile(meta_path):
        try:
            old = json.load(open(meta_path, encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
    history = list(old.get("history") or [])
    cur = (info.get("encrypted") or {}).get("sha256") or ""
    if cur and (not history or history[-1].get("encrypted_sha256") != cur):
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
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    if cur:
        with open(sha_path, "w", encoding="utf-8") as f:
            f.write("%s  %s\n" % (cur, os.path.basename(t["enc"])))
    print("已写 %s" % meta_path)
    print("已写 %s" % sha_path)
    if backup:
        bk = write_backup(t, info)
        if bk:
            print("密文副本 %s" % bk)


def main():
    ap = argparse.ArgumentParser(description="QMT WBO 版本台账（密文不可改，信息写伴随文件）")
    ap.add_argument("--write", action="store_true",
                    help="写 <名>.version.json / <名>.sha256 并备份密文")
    ap.add_argument("--no-backup", action="store_true", help="跳过 WBO_versions/ 备份")
    ap.add_argument("--only", default="", help="只处理指定目标（WBO / WBO_Meta / WBO_CB），默认全部")
    a = ap.parse_args()

    todo = [t for t in TARGETS if not a.only or t["tag"].lower() == a.only.lower()]
    if not todo:
        print("没有匹配的目标：%s（可选 %s）"
              % (a.only, " / ".join(t["tag"] for t in TARGETS)))
        return 2
    for i, t in enumerate(todo):
        if i:
            print()
        handle(t, a.write, not a.no_backup)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
