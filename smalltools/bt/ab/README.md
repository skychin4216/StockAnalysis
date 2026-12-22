# `smalltools/ab` — A/B 对照回测

开关/参数改动的对照实验（单变量、证伪、回滚）

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `algo_ab_bt.py` | 算法级 A/B：同一批走势样本，分别跑 持有 / 趋势跟随 / 倒金字塔减仓 / 只做T / 恐慌反弹 / 路由 / 空仓（2026-11-14）。 | `python smalltools/ab/algo_ab_bt.py` |
| `resonance_hold_vs_t.py` | 指标共振「做T vs 持有」回测（2026-11-16 用户需求）。 | `python smalltools/ab/resonance_hold_vs_t.py` |
