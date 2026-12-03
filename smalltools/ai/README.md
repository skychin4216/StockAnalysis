# `smalltools/ai` — AI 与机器学习

因子打分（alpha158/LGB 排序）、Agent 评分层、模型导出与多 Agent 深度复盘

- 脚本数：**12**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `agent_score_calib.py` | 题材维度打分 —— 权重校准（步骤 2）。 | `python smalltools/ai/agent_score_calib.py` |
| `agent_score_calib_nightly.py` | 全量题材感知打分校准 · 夜间定时任务（2026-10-05）。 | `python smalltools/ai/agent_score_calib_nightly.py` |
| `agent_score_layer.py` | 题材维度打分原型（agent-as-scorer，两阶段：题材候选 → 维度专家打分 → 加权排序）。 | `python smalltools/ai/agent_score_layer.py` |
| `ai_position_sizer.py` | AI 仓位管理（2026-11-23）—— 按市场状态 + 信号强度动态定仓位。 | `python smalltools/ai/ai_position_sizer.py` |
| `alpha158.py` | Qlib Alpha158 的滚动窗口（默认集合，与 Alpha158DL 一致） | `python smalltools/ai/alpha158.py` |
| `export_ml_model.py` | 导出长线 KNN 模型 → app/assets/ml_knn_long.json | `python smalltools/ai/export_ml_model.py` |
| `factor_snap_log.py` | 商品链 / 港股板块 快照落库（2026-10-07 新增）。 | `python smalltools/ai/factor_snap_log.py` |
| `lgb_rank.py` | 多因子 ML 排序选股（LightGBM）+ TopkDropout 组合回测 —— 出处：Qlib | `python smalltools/ai/lgb_rank.py` |
| `ml_3y.py` | 三年数据训练实验：更多训练数据是否提高命中率？ | `python smalltools/ai/ml_3y.py` |
| `ml_ensemble.py` | LightGBM 实验性集成（因子→收益预测，walkforward 感知） | `python smalltools/ai/ml_ensemble.py` |
| `ml_predict.py` | PC 端 ML 选股模型：KNN + XGBoost | `python smalltools/ai/ml_predict.py` |
| `postmortem_agents.py` | 多 Agent 深度复盘（quant-agent-deep-postmortem-framework v3 的 MVP 落地）。 | `python smalltools/ai/postmortem_agents.py` |
