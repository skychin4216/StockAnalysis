# -*- coding: utf-8 -*-
"""统一数据根目录（2026-09-19：让 exe / smalltools / PC 守护共用同一份数据）。

规则（与 `_kline_store.store_path()` 同模式，两者必须保持一致）：
  · 源码态（python 脚本 / 盘段守护）→ 仓库根 `data/`
  · frozen 态（PyInstaller 打包的 exe）→ exe 同级 `data/`
  · 环境变量 `STOCKANALYSIS_DATA_DIR` 可覆盖（自定义部署 / 多实例隔离）

用法：
    from ingest.data_root import data_dir
    path = os.path.join(data_dir(), "daily_intel.json")

背景：此前 `data/` 与仓库根 `data/` 各存一份（其中 `_kline_cybc.json`
39MB 是 K 线源统一后遗留的废弃缓存）。新代码一律走本入口，避免再产生第二份；
`data/` 仅作历史兼容保留。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)


def _register_code_subdirs():
    """自动把 smalltools 一级代码子目录注入 sys.path（搬迁兼容闭环）。

    背景：脚本按功能迁入子目录后，裸名 import 仍需目标目录在 sys.path。
    这里扫描本目录（smalltools/）下一级子目录，凡含 .py 文件即注入；
    纯数据目录（records/data/output 等无 .py）自动跳过。幂等。
    """
    tools = TOOLS
    try:
        names = os.listdir(tools)
    except OSError:
        return
    for name in names:
        if name.startswith("__pycache__"):
            continue
        sub = os.path.join(tools, name)
        if not os.path.isdir(sub):
            continue
        try:
            has_py = any(f.endswith(".py") for f in os.listdir(sub))
        except OSError:
            continue
        if has_py and sub not in sys.path:
            sys.path.insert(0, sub)


_register_code_subdirs()


def data_dir():
    """返回数据目录绝对路径（不存在时自动创建）。"""
    env = os.environ.get("STOCKANALYSIS_DATA_DIR")
    if env:
        d = env
    elif getattr(sys, "frozen", False):
        # 2026-12-22：优先仓库 data/（run_gui 启动已 pin STOCKANALYSIS_ROOT），
        # 避免 exe 内 __file__ 落在 _internal 时读写打包那天的静态 data 副本。
        d = ""
        try:
            from util import bootstrap as _bs_root
            r = _bs_root.repo_root()
            if r and os.path.isfile(os.path.join(r, "core", "qmt", "WBO.py")) \
                    and os.path.isdir(os.path.join(r, "data")):
                d = os.path.join(r, "data")
        except Exception:  # noqa: BLE001
            d = ""
        if not d:
            d = os.path.join(os.path.dirname(sys.executable), "data")
    else:
        d = os.path.join(ROOT, "data")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def data_path(*parts):
    """便捷：data_dir() + 子路径。"""
    return os.path.join(data_dir(), *parts)


if __name__ == "__main__":
    print(data_dir())
