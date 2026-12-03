# `smalltools/util` — 通用工具

路径、密钥、标签、对比工具、行业映射

- 脚本数：**19**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `account_labels.py` | PC 侧账户标签单一事实源（2026-11-06）。 | —（库模块） |
| `bootstrap.py` | 脚本引导层：统一仓库根探测 + sys.path 注入（目录搬迁前置兼容层）。 | `python smalltools/util/bootstrap.py` |
| `calendar_season.py` | A 股日历 / 季节律（节假日效应）实证与闸门（2026-09-28 新增） | `python smalltools/util/calendar_season.py` |
| `codeguard.py` | 守护进程「代码新鲜度」守卫（2026-09-22 新增）。 | —（库模块） |
| `commodity_chain.py` | 商品链：期货价格 / 库存线索 -> A股板块（2026-10-07 建，同日按用户《期货和库存》清单修订）。 | `python smalltools/util/commodity_chain.py` |
| `contract_scan.py` | 个股重大合同/负债扫描（2026-09-15 用户需求：通过合同分析前景， | `python smalltools/util/contract_scan.py` |
| `engine_compare.py` | 三引擎 2020→今 回溯对比 + 统一 34 列填表。 | `python smalltools/util/engine_compare.py` |
| `env_hint.py` | 盘前「环境提示」段（2026-10-30）——只做提示，绝不进选股打分。 | `python smalltools/util/env_hint.py` |
| `export_params.py` | 导出固化参数 → app/src/main/assets/backtest_params.json | `python smalltools/util/export_params.py` |
| `filter_compare.py` | 过滤项组合对比实验：定位每个硬过滤的独立效果，避免「矫枉过正」。 | `python smalltools/util/filter_compare.py` |
| `industry_map.py` | 行业映射公共模块：从 AutoQuant CSV 文件名 + 静态补齐表构建 代码→东财行业 映射。 | `python smalltools/util/industry_map.py` |
| `maintain_caliber.py` | 「维持口径」胜率统计（2026-09-27 升级为双档规则）。 | `python smalltools/util/maintain_caliber.py` |
| `netdiag.py` | K 线 / 数据源连通性诊断（读 data/datasources.json 统一配置）。 | `python smalltools/util/netdiag.py` |
| `params_compare.py` | 明牌参数 vs 暗牌参数 —— 真实候选逐月窗口对比（2026-09-06）。 | `python smalltools/util/params_compare.py` |
| `prod_paths.py` | 产物目录统一入口（2026-12-01 路径收口前置，第一批）。 | `python smalltools/util/prod_paths.py` |
| `secrets_util.py` | 密钥加解密工具（AES-256-GCM）。 | —（库模块） |
| `secure_files.py` | 敏感文件「选择性加密入库」工具（2026-09-21 用户需求 · Q3） | `python smalltools/util/secure_files.py` |
| `useful_cols.py` | 选股主表「实用列」单一事实源（2026-11-07 用户定稿，19 列）。 | `python smalltools/util/useful_cols.py` |
| `user_vault.py` | 统一加密用户数据库 UserVault（2026-11-18 用户Q7）。 | `python smalltools/util/user_vault.py` |
