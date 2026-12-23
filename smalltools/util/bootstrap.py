# -*- coding: utf-8 -*-
"""脚本引导层：统一仓库根探测 + sys.path 注入（目录搬迁前置兼容层）。

背景：smalltools 脚本原先各自写
    ROOT = os.path.dirname(HERE)
    sys.path.insert(0, HERE)
文件迁入功能子目录后层级变深，固定 ``dirname`` 会把 ROOT 推断错位；裸名 import
也要求目标目录在 ``sys.path``。本模块提供**与目录深度无关**的根探测，并把
smalltools 根及其一级子目录注入 ``sys.path``，使后续分批物理搬迁不断 import、不错位路径。

用法（入口脚本头部，替代手写 HERE/ROOT/sys.path 片段）：
    from util import bootstrap as _bootstrap 
    _bootstrap.setup()
    from util.prod_paths import records_dir
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = TOOLS
_SMALLTOOLS_ROOT = _HERE

# 仓库根标记（任一存在即视为仓库根），与脚本所在层级无关
_REPO_MARKERS = (
    os.path.join("core", "qmt", "WBO.py"),
    os.path.join("app", "src", "main", "assets", "usecases"),
    os.path.join("data", "kline_store.json"),
)


def user_config_path():
    """用户级路径配置（与 ui/paths.py 同一份 %APPDATA%/AutoQuant/paths.json）。"""
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "AutoQuant", "paths.json")


def user_paths():
    import json
    try:
        with open(user_config_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def configured_repo_root():
    r = str(user_paths().get("repo_root") or "").strip()
    if r and os.path.isfile(os.path.join(r, "core", "qmt", "WBO.py")) \
            and os.path.isdir(os.path.join(r, "data")):
        return os.path.normpath(r)
    return ""


def qmt_root():
    """QMT 安装目录：env QMT_HOME/QMT_ROOT > paths.json qmt_dir > D:\\QMT。"""
    for k in ("QMT_HOME", "QMT_ROOT"):
        v = str(os.environ.get(k) or "").strip()
        if v and os.path.isdir(v):
            return os.path.normpath(v)
    v = str(user_paths().get("qmt_dir") or "").strip()
    if v and os.path.isdir(v):
        return os.path.normpath(v)
    return r"D:\QMT"


def repo_root():
    """返回仓库根绝对路径（与本文件目录深度无关）。

    优先级：环境变量 STOCKANALYSIS_ROOT → 用户配置 paths.json 的 repo_root（仅 frozen）→
    frozen exe 向上探测 → 向上探测标记文件 → 回退 smalltools 上一级。
    """
    env = os.environ.get("STOCKANALYSIS_ROOT")
    if env and os.path.isdir(env):
        return os.path.normpath(env)
    # 2026-12-23：exe 与后台进程读同一份 %APPDATA%/AutoQuant/paths.json，
    # 不再仅在 frozen 读 —— 保证 exe、daemon、smalltools 仓库根完全一致。
    cfg = configured_repo_root()
    if cfg:
        return cfg
    if getattr(sys, "frozen", False):
        # 2026-12-12：exe 在 AutoQuant/dist/AutoQuant-GUI，dirname(exe) 不是仓库根；
        # 先向上找真实仓库（core/qmt/WBO.py + data/kline_store.json），否则才回落 exe 目录。
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands = [exe_dir]
        for up in (2, 3, 4, 5):
            cands.append(os.path.abspath(os.path.join(exe_dir, *([".."] * up))))
        cands += [r"E://Android//StockAnalysis", r"D://StockAnalysis"]
        for c in cands:
            if c and os.path.isdir(os.path.join(c, "data")) \
                    and os.path.isfile(os.path.join(c, "core", "qmt", "WBO.py")):
                return c
        return exe_dir
    cur = _SMALLTOOLS_ROOT
    for _ in range(6):
        if any(os.path.isfile(os.path.join(cur, m)) for m in _REPO_MARKERS):
            return cur
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    return os.path.dirname(_SMALLTOOLS_ROOT)


def ensure_path():
    """把 smalltools 根与一级子目录注入 sys.path；返回仓库根。

    ⚠ 2026-12-12 冻结包**绝不**注入源码路径：PyInstaller 已用
    ``--collect-submodules smalltools`` 把全部模块打进 PYZ。若同时把仓库
    ``smalltools`` 加进 sys.path，同名模块会「源码 .py 与 PYZ 混载」
    （两套类/单例并存），实测 exe 首帧渲染即 Qt5Core 0xc0000409。
    """
    root = repo_root()
    _migrate_legacy_data(root)
    if getattr(sys, "frozen", False):
        return root
    candidates = [_SMALLTOOLS_ROOT, os.path.join(root, "smalltools")]
    try:
        for name in os.listdir(_SMALLTOOLS_ROOT):
            sub = os.path.join(_SMALLTOOLS_ROOT, name)
            if os.path.isdir(sub) and not name.startswith("__pycache__"):
                candidates.append(sub)
    except OSError:
        pass
    for p in candidates:
        if p and p not in sys.path:
            sys.path.insert(0, p)
    return root


def _migrate_legacy_data(root):
    """一次性兼容迁移（2026-12-13）：`data/_holdings.json` → `data/holdings.json`。

    命名铁律：新增文件/文件夹不得以下划线开头。老 checkout / 老备份里如果只有
    旧名文件，这里在首次引导时**改名**（同一份内容，不复制），避免各处再写兜底。
    失败静默（只读盘/权限问题不影响主流程）。
    """
    try:
        old = os.path.join(root, 'data', '_holdings.json')
        new = os.path.join(root, 'data', 'holdings.json')
        if os.path.isfile(old) and not os.path.exists(new):
            os.replace(old, new)
    except OSError:
        pass


def setup():
    """一次完成路径引导，返回仓库根。"""
    return ensure_path()


if __name__ == "__main__":
    print("repo_root:", repo_root())
    print("smalltools:", _SMALLTOOLS_ROOT)
    setup()
    print("sys.path 前 6:", sys.path[:6])
