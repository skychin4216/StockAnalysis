# -*- coding: utf-8 -*-
"""轻量 K 线缓存（2026-12-08，手册 §162 待办：压掉「每个重进程各载一份全量」）。

## 为什么
`data/kline_store.json` 395MB / 856 只 / 平均 ~1400 根。`json.load` 展开后约 1.4GB，
再经 `load_cache()` 的 `sanitize_snaps()` 复制一份 → **单进程峰值 ~3GB**。
publish / holdings_flow / 每次盘中快照子进程各来一份，就是 12-08 页面文件耗尽（WinError 1455）的主因。

## 做法
离线生成 `data/cache/kline_light_<N>.pkl`（pickle，只保留每只最后 N 根），加载用 pickle
（速度≈pklcache，峰值≈N/1400 × 全量）。**N 必须覆盖最长回看窗口**：
长线价值链用到 `pos750`（750 根）→ 默认 **N=800**，不能按「DAG 只要 250 根」去砍。

## 用法
```
python smalltools/kline/light_cache.py            # 重建 800 根版本
python smalltools/kline/light_cache.py --bars 400
from kline.light_cache import load                 # 自动按 mtime 判断是否需要重建
```
"""
from __future__ import print_function

import os
import pickle
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

N_DEFAULT = 800
CACHE_DIR = os.path.join(_ROOT, "data", "cache")


def path_for(n=N_DEFAULT):
    return os.path.join(CACHE_DIR, "kline_light_%d.pkl" % int(n))


def build(n=N_DEFAULT, log=print):
    """从全量 store 抽最后 N 根 → pickle。返回条数。"""
    from kline.kline_store import load_store, store_path
    try:
        from kline.kline_store import sanitize_snaps as _san
    except Exception:  # noqa: BLE001
        _san = None
    src = store_path()
    t0 = time.time()
    store = load_store()
    out = {}
    for code, ent in (store or {}).items():
        if not isinstance(ent, dict):
            continue
        snaps = ent.get("snaps") or []
        if not snaps:
            continue
        # 只保留有收盘价的有效尾部
        tail = [s for s in snaps if float(s.get("close") or 0) > 0][-int(n):]
        if not tail:
            continue
        if _san is not None:
            # 消毒放在生成期做一次 → 消费端不再复制（省一份 ~600MB）
            tail = _san(tail)
        out[code] = {"name": ent.get("name"), "snaps": tail}
    dst = path_for(n)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump({"bars": int(n), "src": src, "src_mtime": os.path.getmtime(src),
                     "built_at": time.strftime("%Y-%m-%d %H:%M:%S"), "data": out},
                    f, protocol=4)
    os.replace(tmp, dst)
    size = os.path.getsize(dst) / 1048576.0
    log("轻量缓存：%d 只 × ≤%d 根 → %s（%.1fMB，%.1fs）" % (
        len(out), int(n), dst, size, time.time() - t0))
    return len(out)


def load(n=N_DEFAULT, auto_build=True):
    """加载轻量缓存；源文件更新过或缺失时自动重建。"""
    from kline.kline_store import store_path
    p = path_for(n)
    src = store_path()
    try:
        with open(p, "rb") as f:
            blob = pickle.load(f)
        if (os.path.getmtime(src) - float(blob.get("src_mtime") or 0)) <= 1.0:
            return blob.get("data") or {}
    except (OSError, ValueError, pickle.UnpicklingError):
        pass
    if not auto_build:
        return {}
    build(n)
    with open(p, "rb") as f:
        return (pickle.load(f) or {}).get("data") or {}


def main():
    import argparse
    ap = argparse.ArgumentParser(description="轻量 K 线缓存（尾部 N 根）")
    ap.add_argument("--bars", type=int, default=N_DEFAULT)
    a = ap.parse_args()
    build(a.bars)


if __name__ == "__main__":
    main()
