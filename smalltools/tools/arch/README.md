# `smalltools/arch` — 架构与图表

DAG/架构图生成、节点参数导出（产物 output/diagrams）

- 脚本数：**11**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `arch_map.py` | 架构地图生成器（2026-10-25） | `python smalltools/arch/arch_map.py` |
| `archetype_fetch.py` | 专题样本库：批量拉取高股息/主板票历史K线（2026-11-21）。 | `python smalltools/arch/archetype_fetch.py` |
| `dag_node_params.py` | AutoQuant 1:1 同步 · 第①步 参数对齐 | —（库模块） |
| `dag_vs_phase_stats.py` | DAG（三态链）vs 四相链 —— 2008-2026 成功率 / 盈亏比 回溯（2026-11-04） | `python smalltools/arch/dag_vs_phase_stats.py` |
| `export_dag_params.py` | AutoQuant 1:1 同步 · 第①步 参数对齐 | `python smalltools/arch/export_dag_params.py` |
| `gen_env_pipelines.py` | 从 3 个基准周期 pipeline 生成 9 个「周期×环境」专属 pipeline（smalltool usecase_matrix 落地）。 | `python smalltools/arch/gen_env_pipelines.py` |
| `generate_cs_architecture.py` | 生成 C/S 远程控制架构图（APK 客户端 → PC 服务端 → 执行器）SVG+PNG。 | `python smalltools/arch/generate_cs_architecture.py` |
| `generate_diagrams.py` | StockAnalysis 項目流程圖生成腳本 | `python smalltools/arch/generate_diagrams.py` |
| `generate_full_architecture.py` | 生成 exe / smalltool / apk 全链路架构图（SVG + Mermaid）。 | `python smalltools/arch/generate_full_architecture.py` |
| `svg_info.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `svg_to_png.py` | 轻量 SVG → PNG 光栅化器（针对 pipeline_visualizer 生成的架构图）。 | `python smalltools/arch/svg_to_png.py` |
