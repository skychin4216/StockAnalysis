"""路径解析工具：兼容 PyInstaller onefile(frozen) 与源码运行两种模式。

- resource_path(): 只读资源（data/ 等），frozen 时位于 _MEIPASS 解压目录
- app_path():      运行时读写文件（holdings.csv/journal/日志等），frozen 时位于 exe 同级目录
"""
import os
import sys

# 源码模式下的项目根目录（AutoQuant/）
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _frozen_base() -> bool:
    return bool(getattr(sys, 'frozen', False))


def resource_path(rel: str = "") -> str:
    """只读资源目录（打包进 exe 的数据文件）。"""
    if _frozen_base():
        base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(sys.executable)))
    else:
        base = _PROJECT_ROOT
    return os.path.join(base, rel) if rel else base


def app_path(rel: str = "") -> str:
    """应用数据目录（exe 同级，运行时生成/可编辑的文件）。"""
    if _frozen_base():
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = _PROJECT_ROOT
    return os.path.join(base, rel) if rel else base
