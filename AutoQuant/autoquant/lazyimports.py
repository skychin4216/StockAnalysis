# -*- coding: utf-8 -*-
"""惰性 import 代理（2026-11-05，exe 启动提速）。

## 为什么

实测本机 `import autoquant.gui.app` = **3.76s**，其中：

| 模块 | 耗时 |
|---|---|
| pandas | 1.00s（含 numpy 0.26s） |
| matplotlib + figure + backend_qt5agg | 0.90s |
| autoquant.analyzer / strategy / data / backtest | 0.35s（都会连带 import pandas） |

冻结成 exe 后更贵：这些库的几十个 `.pyd` 都要被 Windows/杀软逐个扫一遍，
实测「双击 → 窗口出现」可达 20~125s（日志显示连 `run_gui` 的 logger 初始化都没到）。

## 怎么用

```python
from autoquant.lazyimports import pd, np

pd.DataFrame(...)      # 第一次用到才真正 import pandas
pd.Timestamp.today()   # 属性链同样惰性
```

⚠ 只适合**函数体/运行时**使用。不要拿它做 `isinstance(x, pd.DataFrame)`
（拿到的是代理对象不是类型），也不要放进 `pyqtSignal(...)` 的类型参数
（换成 `object`）。类注解请配合 `from __future__ import annotations`（注解不求值）。
"""
from __future__ import annotations

import importlib


class LazyModule:
    """模块代理：任何属性访问/调用时才 import 真模块。"""

    __slots__ = ("_name", "_mod")

    def __init__(self, name: str):
        self._name = name
        self._mod = None

    # 真模块
    def _load(self):
        if self._mod is None:
            self._mod = importlib.import_module(self._name)
        return self._mod

    def __getattr__(self, item):
        return getattr(self._load(), item)

    def __call__(self, *args, **kwargs):
        return self._load()(*args, **kwargs)

    def __repr__(self):
        return "<lazy module %r>" % self._name

    # 布尔判断不要触发 import（`if pd:` 这种写法极少，但别误触发）
    def __bool__(self):
        return True


pd = LazyModule("pandas")
np = LazyModule("numpy")
