"""路径解析工具：兼容 PyInstaller onefile(frozen) 与源码运行两种模式。

- resource_path(): 只读资源（data/ 等），frozen 时位于 _MEIPASS 解压目录
- app_path():      运行时读写文件（holdings.csv/journal/日志等），frozen 时位于 exe 同级目录
"""
import json
import os
import sys

# 源码模式下的项目根目录（AutoQuant/）
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _frozen_base() -> bool:
    return bool(getattr(sys, 'frozen', False))


def user_config_path() -> str:
    """用户级路径配置（换电脑/重打包都保留；与 smalltools.util.bootstrap 同一份）。"""
    base = os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base, 'AutoQuant', 'paths.json')


def load_user_paths() -> dict:
    try:
        with open(user_config_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_user_paths(patch: dict) -> str:
    p = user_config_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        d = load_user_paths()
        for k, v in (patch or {}).items():
            v = str(v or '').strip()
            if v:
                d[k] = os.path.normpath(v)
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass
    return p


def _looks_like_repo_root(p) -> bool:
    """仓库根判定（2026-12-26）：缺 core 时用 smalltools+data+AutoQuant 兜底。"""
    if not p or not os.path.isdir(p):
        return False
    if os.path.isfile(os.path.join(p, 'core', 'qmt', 'WBO.py')):
        return True
    return (os.path.isdir(os.path.join(p, 'smalltools'))
            and os.path.isdir(os.path.join(p, 'data'))
            and os.path.isdir(os.path.join(p, 'AutoQuant')))


def configured_repo_root() -> str:
    """配置里保存的仓库根（含 core/qmt/WBO.py 或兜底三目录）。"""
    r = str(load_user_paths().get('repo_root') or '').strip()
    if _looks_like_repo_root(r):
        return os.path.normpath(r)
    return ''


def qmt_root() -> str:
    """QMT 安装目录：env QMT_HOME/QMT_ROOT > paths.json qmt_dir > D:\\QMT。"""
    for k in ('QMT_HOME', 'QMT_ROOT'):
        v = str(os.environ.get(k) or '').strip()
        if v and os.path.isdir(v):
            return os.path.normpath(v)
    v = str(load_user_paths().get('qmt_dir') or '').strip()
    if v and os.path.isdir(v):
        return os.path.normpath(v)
    return r'D:\QMT'


def resource_path(rel: str = "") -> str:
    """只读资源目录（打包进 exe 的数据文件）。"""
    if _frozen_base():
        base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(sys.executable)))
    else:
        base = _PROJECT_ROOT
    return os.path.join(base, rel) if rel else base


def app_path(rel: str = "") -> str:
    """应用数据目录（exe 时优先仓库 AutoQuant/ 与源码模式一致，避免每次重打包丢 auto_jobs 等设置）。"""
    if _frozen_base():
        root = _find_repo_root()
        if root and os.path.isdir(os.path.join(root, 'AutoQuant')):
            base = os.path.join(root, 'AutoQuant')
        else:
            base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = _PROJECT_ROOT
    return os.path.join(base, rel) if rel else base


def _find_repo_root() -> str:
    """定位仓库根（含 core/qmt/WBO.py 的目录）：env > 用户配置 paths.json > 自动探测。"""
    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), configured_repo_root()]
    here = os.path.dirname(os.path.abspath(__file__))
    cur = here
    for _ in range(7):
        cands.append(cur)
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cur = exe_dir
    for _ in range(7):
        cands.append(cur)
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    cands += [r'E:\Android\StockAnalysis', r'D:\StockAnalysis']
    for root in cands:
        if _looks_like_repo_root(root):
            return os.path.normpath(root)
    return ''


def repo_data_dir(rel: str = "") -> str:
    """2026-11-29：统一数据根 —— 优先仓库 data/（唯一事实源，857MB），
    找不到仓库才回退 exe 同级/data。避免 exe 另建 dist/data 与仓库割裂成两份。"""
    root = _find_repo_root()
    if root:
        base = os.path.join(root, 'data')
    else:
        base = app_path('data')
    return os.path.join(base, rel) if rel else base
