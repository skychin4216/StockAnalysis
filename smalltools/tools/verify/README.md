# `smalltools/verify` — 验证与自检

E2E、审计、自检、参数一致性验证

- 脚本数：**18**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `audit_leaders.py` | 审计龙头池：剔除 ST/退市/亏损 标的。 | `python smalltools/verify/audit_leaders.py` |
| `audit_usecase_refs.py` | 静态审计：Kotlin 里引用的 usecase 是否都在 assets/usecases 中存在。 | `python smalltools/verify/audit_usecase_refs.py` |
| `crash_playbook_check.py` | 大跌复盘纪录片《2026.10.18 历次大跌复盘与后续展望》结论验证（2026-10-18） | `python smalltools/verify/crash_playbook_check.py` |
| `debug_verify.py` | 调试：打印光模块个股 8/12 前后 K 线明细与 MA，验证复刻逻辑 | —（库模块） |
| `e2e_click_test.py` | exe 真实交互测试（2026-11-29）：非离屏启动 → 真实点击控件 → 截图存 PNG。 | —（库模块） |
| `e2e_profile.py` | exe 启动慢定位（2026-11-29）：monkey-patch 关键函数，逐阶段计时。 | —（库模块） |
| `inspect_market_db.py` | 市场库结构检查工具（由 _tmp_dbschema.py 转正） | `python smalltools/verify/inspect_market_db.py` |
| `rt_quote_check.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `script_usage_audit.py` | smalltools 脚本使用情况审计（2026-12-03）。 | `python smalltools/verify/script_usage_audit.py` |
| `test_em_api.py` | 打印 F10 gdrs 与 sdltgd 完整字段 | —（库模块） |
| `verify_9grid.py` | 12 格 usecase 矩阵（4 周期 × 3 环境）↔ backtest_params.json ↔ sell_rule_for 三端参数一致性验证。 | `python smalltools/verify/verify_9grid.py` |
| `verify_layers.py` | [参考归档] 一次性验证脚本（2026-09-03 用户确认留档，勿删/勿当正式流程运行） | —（库模块） |
| `verify_market_db.py` | 市场库端到端验证（由 _tmp_dbverify.py 转正） | `python smalltools/verify/verify_market_db.py` |
| `verify_parity.py` | app(Kotlin) vs PC(python) 一致性验证 | `python smalltools/verify/verify_parity.py` |
| `verify_regex.py` | 模板表达式解析正则校验（Kotlin UseCaseLoader.evalStepIf 镜像） | `python smalltools/verify/verify_regex.py` |
| `verify_workbench.py` | 无头验证 AutoQuant 工作台（CI/沙箱用）。 | —（库模块） |
| `xml_graph_audit.py` | XML DAG 图静态校验（2026-09-25 用户需求） | `python smalltools/verify/xml_graph_audit.py` |
| `xml_sync_audit.py` | XML DAG 三端同步审计（2026-09-29）。 | `python smalltools/verify/xml_sync_audit.py` |
