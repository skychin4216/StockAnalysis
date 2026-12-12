# `smalltools/regime` — 大盘与周期

牛熊/周期/风格/板块轮动的分档回测

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `regime_coef_bt.py` | regime 系数闸门的**排序有效性**回测（2026-10-31）。 | `python smalltools/regime/regime_coef_bt.py` |
| `regime_exit_bt.py` | 大盘环境感知出场回测（2026-09-29）。 | `python smalltools/regime/regime_exit_bt.py` |
