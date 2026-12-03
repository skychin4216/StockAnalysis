# `smalltools/swing` — 波段

波段底部、指标与信号

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `swing_bottom.py` | 波段底线扫描器（DAG pipeline 版，2026-10-22）：全池扫描找「当前价贴可预测支撑带下沿+支撑上升/走平」的票， | `python smalltools/swing/swing_bottom.py` |
| `swing_indicators.py` | 波段极值指标计算（2026-11-21）—— 用户给的多指标组合买卖点口径。 | `python smalltools/swing/swing_indicators.py` |
| `swing_signal.py` | 波段高低点识别器（2026-11-21）—— 完全按《波段高低点识别手册》重写。 | `python smalltools/swing/swing_signal.py` |
| `swing_signal_bt.py` | 波段组合信号回测（2026-11-21）—— 验证用户瑞芯微总结的买卖点组合条件。 | `python smalltools/swing/swing_signal_bt.py` |
