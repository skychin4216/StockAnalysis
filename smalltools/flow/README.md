# `smalltools/flow` — 资金流回测

主力资金流（mf）权重/焦点/落库口径的对照实验

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `mf_dump_backtest.py` | DUMP（主力出货）信号回测 —— 回答「见 DUMP 该不该全抛」 | `python smalltools/flow/mf_dump_backtest.py` |
| `mf_focus_backtest.py` | 主力建仓 + 机构资金 直达命中 短线回溯（近一年，离线无未来函数）。 | —（库模块） |
| `mf_weight_backtest.py` | 主力建仓+机构资金「加权流进所有 node」命中率对照回溯（离线无未来函数）。 | —（库模块） |
