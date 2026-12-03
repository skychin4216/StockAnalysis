# `smalltools/tech` — 技术择时

低吸位置、技术信号与位置分位

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `tech_lowpos_bt.py` | tech_lowpos_bt.py —— 「低分 + 低位 pos60≤0.3 + 均线粘合」做T观察清单回测（2026-11-06） | `python smalltools/tech/tech_lowpos_bt.py` |
| `tech_signal.py` | 技术指标多信号打分引擎（Python 镜像） | `python smalltools/tech/tech_signal.py` |
| `tech_signal_bt.py` | 技术指标多信号打分（6 信号 × 20 分）全池前向回测 | `python smalltools/tech/tech_signal_bt.py` |
| `tech_signal_pos.py` | 技术指标评分 x 价格位置 交叉验证（判定 6 信号评分到底能不能用） | `python smalltools/tech/tech_signal_pos.py` |
