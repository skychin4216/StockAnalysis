# `smalltools/highyield_t` — 高股息做T

高股息标的的做T 与持有周期对照

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `highyield_cycle_bt.py` | 高息+周期+提前埋伏 组合回测（2026-11-26 用户定稿中长线方向）。 | `python smalltools/highyield_t/highyield_cycle_bt.py` |
| `highyield_intraday_t.py` | 日内分时做T回测（2026-11-26 用户口径：用分时参数做T，数据时效性）。 | `python smalltools/highyield_t/highyield_intraday_t.py` |
| `highyield_t_bt.py` | 高息底仓 + WBO做T 回测（2026-11-26 用户定稿）。 | `python smalltools/highyield_t/highyield_t_bt.py` |
| `highyield_t_bt2.py` | 高息底仓 + 做T 回测 v2（严格无未来函数，2026-11-26）。 | `python smalltools/highyield_t/highyield_t_bt2.py` |
| `highyield_t_bt3.py` | ⚠️ 统计口径有缺陷，结果仅作参考不可当结论（2026-11-26 审查发现）： | `python smalltools/highyield_t/highyield_t_bt3.py` |
