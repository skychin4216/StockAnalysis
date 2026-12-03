# `smalltools/_records` — 运行期记录

推送/扫描/回测的中间产物（JSONL 为主），可随时清理不影响代码

- 脚本数：**1**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `_factor_score_bt.py` | 因子综合打分回溯：复刻 APK FactorInsightFragment 的 12 因子打分（近250日分位 -> -1/0/+1）， | `python smalltools/_records/_factor_score_bt.py` |
