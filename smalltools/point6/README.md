# `smalltools/point6` — 0.6 分位实验

分位阈值（pos60）相关的小样本验证

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `point6_boost_test.py` | 六维作为「加分项」叠加在折价信号上（2026-11-23 关键测试）。 | `python smalltools/point6/point6_boost_test.py` |
| `point6_by_market.py` | 六维波谷 分市场/分板块 优化（2026-11-23 用户要求）。 | `python smalltools/point6/point6_by_market.py` |
