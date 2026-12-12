# `smalltools/arch` — 架构与图表

DAG/架构图生成、节点参数导出（产物 output/diagrams）

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `arch_map.py` | 架构地图生成器（2026-10-25） | `python smalltools/arch/arch_map.py` |
| `gen_env_pipelines.py` | 从 3 个基准周期 pipeline 生成 9 个「周期×环境」专属 pipeline（smalltool usecase_matrix 落地）。 | `python smalltools/arch/gen_env_pipelines.py` |
| `generate_diagrams.py` | StockAnalysis 項目流程圖生成腳本 | `python smalltools/arch/generate_diagrams.py` |
